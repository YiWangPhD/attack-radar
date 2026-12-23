"""Self-contained fixtures and reproducible comparisons. No files are written."""

import copy
import json
import math
import unittest
from statistics import median

from radar.attack_v2 import DetectorV2


def peer(key=2, p=200, c=80, n=2, k=2, **extra):
    # Intentionally misleading cached readings cannot fill an empty bucket.
    row = dict(source_id=key, role="peer", visible=True, power_w=970, cadence_rpm=141,
               ages=(1, 90, 90, 1), sums=((p or 0) * n, (c or 0) * k, -84),
               counts=(0 if p is None else n, 0 if c is None else k, 2))
    row.update(extra)
    return row


def frame(t, *sources, **changes):
    row = dict(seq=t % 65536, seq_gap=0, edge_tick_ms=t * 1000, session_id=42,
               mode="demo", state="ok", complete=True, scan_ok=True, truncated=False,
               self_binding="confirmed", sources=sources, other="ignored")
    row.update(changes)
    return row


def gap(seq=None):
    return dict(state="gap", sources=[], seq=seq, seq_gap=None, session_id=None, mode=None)


def stream(curve, missing=()):
    pending = t = 0
    for length, watts, rpm in curve:
        for _ in range(length):
            t += 1
            if t in missing:
                pending += 1
                yield gap()
            else:
                yield frame(t, peer(2, watts, rpm), seq_gap=pending)
                pending = 0


def run(rows, **config):
    d = DetectorV2(config)
    events = []
    for obs in rows:
        events.extend(d.update(obs))
    json.dumps(events, allow_nan=False)
    return events


def trace(events):
    return [(e["source_id"], e["type"], e["seq"], e["episode_id"]) for e in events]


PUBLIC = ((60, 200, 80), (10, 400, 96), (20, 200, 80))
BASE = (
    ("A", PUBLIC, ((61, 70),), ()),
    ("B", PUBLIC, ((61, 70),), (55,)),
    ("C", PUBLIC, ((61, 70),), (54, 55)),
    ("D", PUBLIC, ((61, 70),), (63,)),
    ("E", ((60, 200, 80), (1, 400, 96), (1, None, 96), (8, 400, 96),
           (20, 200, 80)), ((61, 70),), ()),
    ("F", ((90, 420, 96),), (), ()),
    ("G", ((63, 200, 80), (1, 1100, 85), (26, 200, 80)), (), ()),
    ("I", ((58, 200, 80), (2, 0, 0), (10, 370, 95), (20, 200, 80)), (), ()),
    ("J", tuple((1, 140 + t * 3, 80) for t in range(110)), (), ()),
    ("K", ((65, 245, 80), (2, 395, 106), (23, 235, 95)), (), ()),
    ("L", ((60, 260, 90), (10, 465, 64), (20, 250, 84)), ((61, 70),), ()),
    ("N", ((60, 200, 80), (75, 350, 84), (8, 560, 85),
           (20, 220, 80)), ((61, 135), (136, 143)), ()),
    ("O", PUBLIC, ((61, 70),), (53, 54, 55)),
    ("P", ((37, 210, 90), (8, 412, 81), (45, 220, 85)), ((38, 45),), ()),
    ("Q", ((60, 185, 81), (8, 394, 98), (20, 184, 80), (8, 443, 74),
           (20, 180, 79)), ((61, 68), (89, 96)), (73, 74)),
    ("R", ((65, 220, 80), (12, 235, 110), (13, 215, 80)), (), ()),
    ("S", ((40, 200, 81), (13, 0, 0), (37, 225, 85)), (), ()),
    ("T", ((60, 200, 80), (10, 400, 96), (20, 200, 80)), ((61, 70),), (63, 64)),
)

# Independent input batch. Frozen before the V2 implementation.
# Name, ((duration, W, rpm), ...), inclusive positive intervals, absent slots.
UNSEEN = (
    ("H1", ((83, 155, None), (8, 347, None), (30, 150, None)), ((84, 91),), (49, 78)),
    ("H2", ((65, 275, 92), (12, 478, 72), (25, 290, 82)), ((66, 77),), (67,)),
    ("H3", ((91, 237, 88), (2, 459, 99), (24, 233, 86)), (), (33,)),
    ("H4", ((77, 186, 83), (10, 356, 78), (25, 207, 85)), (), ()),
    ("H5", ((42, 189, 76), (7, 395, 94), (48, 192, 77)), ((43, 49),), ()),
    ("H6", ((82, 310, 87), (21, 334, 96), (15, 306, 86)), (), (46, 47)),
)


def scenarios(held=False):
    for name, curve, intervals, gaps in (UNSEEN if held else BASE):
        yield name, list(stream(curve, gaps)), (2,), [(2, a, b) for a, b in intervals]
    if not held:
        rows = []
        for t in range(1, 91):
            sources = [peer(2, 400 if 61 <= t <= 70 else 200),
                       peer(3, 450 if 65 <= t <= 74 else 240, None), peer(4)]
            rows.append(frame(t, *sources[::1 if t % 2 else -1]))
        yield "M", rows, (2, 3, 4), [(2, 61, 70), (3, 65, 74)]


def match(labels, alarms):
    """One-to-one, within this ride, by source and inclusive labelled interval."""
    remaining = sorted(labels, key=lambda x: x[2])
    delays, false = [], 0
    for t, key in sorted(alarms):
        hit = next((x for x in remaining if key == x[0] and x[1] <= t <= x[2]), None)
        if hit is None:
            false += 1
        else:
            remaining.remove(hit)
            delays.append(t - hit[1])
    return delays, false, len(remaining)


def replay(detector, rows, ids, level="attack", warmup=None):
    alerts, cold, age, missing = [], 0, 0, 0
    for t, obs in enumerate(rows, 1):
        events = detector.update(obs)
        json.dumps(events, allow_nan=False)
        alerts.extend((t, e["source_id"]) for e in events if e["type"] == level)
        if warmup is None:
            cold += sum(detector.features(sid) is None for sid in ids)
        else:
            # The evaluation batches have stationary rosters and explicit gap rows.
            missing = missing + 1 if obs["state"] == "gap" else 0
            age = 0 if missing > 2 else age + 1
            cold += len(ids) * (age < warmup)
    return alerts, cold


# Frozen result from the supplied V1, keyed by fixture. Values are
# (alarms as (second, source_id), planned peer-seconds not warmed up).
V1_TRACE = {
    "A": ([(63, 2)], 62),
    "B": ([], 90),
    "C": ([], 90),
    "D": ([], 90),
    "E": ([(65, 2)], 62),
    "F": ([], 62),
    "G": ([], 62),
    "I": ([], 62),
    "J": ([], 62),
    "K": ([], 62),
    "L": ([(63, 2)], 62),
    "N": ([(63, 2)], 62),
    "O": ([], 90),
    "P": ([], 62),
    "Q": ([(63, 2)], 106),
    "R": ([], 62),
    "S": ([], 62),
    "T": ([], 90),
    "M": ([(63, 2), (67, 3)], 186),
    "H1": ([], 121),
    "H2": ([], 98),
    "H3": ([], 95),
    "H4": ([(80, 2)], 62),
    "H5": ([], 62),
    "H6": ([], 109),
}


def evaluate(held=False, live_v1=None):
    """Return detailed timelines and pooled same-source interval scores."""
    batches = list(scenarios(held))
    stats, detail = {}, {}
    for name, rows, ids, truth in batches:
        baseline = V1_TRACE[name]
        if live_v1 is not None:
            actual = replay(live_v1(), rows, ids)
            if actual != baseline:
                raise AssertionError((name, actual, baseline))
            baseline = actual
        results = {"V1": baseline}
        for length in (60, 30):
            for h in (1, 2, 3):
                cfg = {"baseline_s": length, "hint_s": min(h, 2)}
                stage = "attack" if h == 3 else "attack_hint"
                results[f"{length}/{h}"] = replay(DetectorV2(cfg), rows, ids, stage,
                                                None if h == 3 else length + h)
        detail[name] = {}
        for method, (alarms, cold) in results.items():
            delays, fp, fn = match(truth, alarms)
            acc = stats.setdefault(method, dict(slots=0, labels=0, cold=0, delays=[], fp=0, fn=0))
            acc["slots"] += len(rows) * len(ids)
            acc["labels"] += len(truth)
            acc["cold"] += cold
            acc["fp"] += fp
            acc["fn"] += fn
            acc["delays"].extend(delays)
            detail[name][method] = alarms
    return stats, detail


def report(live_v1=None):
    """Render the document's score and timeline tables. Pass V1 for direct replay."""
    for held in (False, True):
        stats, detail = evaluate(held, live_v1)
        print("|基线/级别|命中|漏报|误报|误报/骑手小时|延迟中位数与范围 (s)|预热不可用|")
        print("|---|---:|---:|---:|---:|---|---|")
        for method, a in stats.items():
            ds, n = a["delays"], a["slots"]
            latency = f"{median(ds):g} [{min(ds)}, {max(ds)}]" if ds else "—"
            print(f'|{method}|{len(ds)}/{a["labels"]}|{a["fn"]}|{a["fp"]}|'
                  f'{3600 * a["fp"] / n:.2f}|{latency}|'
                  f'{a["cold"]}/{n} ({a["cold"]/n:.1%})|')
        print()
        print("|输入|" + "|".join(stats) + "|")
        print("|---|" + "---|" * len(stats))
        for name, runs in detail.items():
            cells = ["、".join(f"{t}@{key}" for t, key in alarms) or "—" for alarms in runs.values()]
            print("|" + name + "|" + "|".join(cells) + "|")
        print()


class AttackV2Test(unittest.TestCase):
    def test_public_features_immutability_and_hint_link(self):
        d = DetectorV2()
        for t in range(1, 65):
            hot = t > 60
            src = peer(2, 400 if hot else 200, 96 if hot else 80, 1 + t % 7, 1 + t % 3)
            row = json.loads(json.dumps(frame(t, src)))
            before = copy.deepcopy(row)
            events = d.update(row)
            self.assertEqual(row, before)
            if t < 63:
                self.assertIsNone(d.features(2))
            if t == 62:
                self.assertEqual(trace(events), [(2, "attack_hint", 62, 1)])
            elif t == 63:
                self.assertEqual(trace(events), [(2, "attack", 63, 1)])
                e, = events
                self.assertEqual((e["mode"], e["session_id"], e["edge_tick_ms"]), ("demo", 42, 63000))
                f = dict(p1_w=400, p3_w=400, p60_w=200, dp_w=200, dp_rel=1,
                         c1_rpm=96, c3_rpm=96, c60_rpm=80, dc_rpm=16, dc_rel=0.2,
                         p3_n=3, c3_n=3, p60_n=60, c60_n=60)
                self.assertEqual(e["features"], f)
                e["features"].clear()
                d.features(2).clear()
                self.assertEqual(d.features(2), f)
                self.assertIn("cadence_rise", e["reasons"])
            else:
                self.assertEqual(events, [])
        self.assertAlmostEqual(d.features(2)["p60_w"], 12200 / 60)

    def test_gap_rows_seq_jump_and_reported_count_do_not_add(self):
        for missing in ((55,), (54, 55)):
            rows = list(stream(PUBLIC, missing))
            explicit = copy.deepcopy(rows)
            for t in missing:
                explicit[t-1] = gap(t)
            variants = [rows, explicit, [r for r in rows if r["state"] == "ok"],
                        [dict(r, seq_gap=0) for r in rows if r["state"] == "ok"]]
            for variant in variants:
                events = run(variant)
                self.assertEqual(trace(events), [(2, "attack_hint", 62, 1), (2, "attack", 63, 1)])
                f = events[-1]["features"]
                self.assertEqual((f["p60_n"], f["p60_w"]), (60 - len(missing), 200))
        self.assertEqual(run(stream(PUBLIC, (55,)), max_gap_s=0), [])
        self.assertEqual(run(stream(PUBLIC, (53, 54, 55))), [])

    def test_exact_generated_slots_with_sloping_baseline(self):
        for mode in ("explicit", "implicit", "reported"):
            d = DetectorV2()
            for t in range(1, 64):
                if t == 51:
                    if mode == "explicit":
                        d.update(gap())
                    continue
                seq = t - int(mode == "reported" and t >= 52)
                d.update(frame(t, peer(p=t+100), seq=seq, seq_gap=int(t == 52 and mode != "implicit")))
            f = d.features(2)
            self.assertAlmostEqual(f["p60_w"], (sum(range(101, 161)) - 151) / 59)
            self.assertEqual(f["p3_w"], 162)

    def test_gap_or_empty_bucket_during_effort(self):
        for missing in ((61,), (62,), (63,), (63, 64)):
            events = run(stream(PUBLIC, missing))
            self.assertEqual([e["seq"] for e in events if e["type"] == "attack"], [max(missing)+3])
            self.assertEqual(len({e["episode_id"] for e in events}), 1)
            empty = list(stream(PUBLIC))
            for t in missing:
                empty[t-1] = frame(t, peer(p=None, c=96))
            other = run(empty)
            self.assertEqual(trace(other), trace(events))
            self.assertEqual(other[-1]["features"]["c60_n"], 60)
            self.assertEqual(other[-1]["features"]["p3_n"], 3)

    def test_replay_wrap_jitter_and_numbered_gap(self):
        d = DetectorV2()
        hits = []
        for t in range(1, 91):
            seq = (t - 63) % 65536
            if t == 55:
                for row in (gap(seq), gap(seq), frame(t, seq=seq)):
                    self.assertEqual(d.update(row), [])
                continue
            row = frame(t, peer(p=400 if 61 <= t <= 70 else 200), seq=seq,
                        edge_tick_ms=1000*t+(-1)**t*417, seq_gap=int(t==56))
            hits.extend(d.update(row))
            for back in (0, 1, 32768):
                self.assertEqual(d.update(frame(t, seq=(seq-back)%65536, seq_gap=5)), [])
        self.assertEqual(trace(hits), [(2, "attack_hint", 65535, 1), (2, "attack", 0, 1)])
        self.assertEqual((hits[-1]["edge_tick_ms"], hits[-1]["features"]["p60_n"]), (62583, 59))

    def test_missing_zeros_and_coverage(self):
        for n in (6, 7):
            d = DetectorV2()
            for t in range(1, 64):
                src = peer(p=None if t <= n else (400 if t > 60 else 200), c=None)
                events = d.update(frame(t, src))
            f = d.features(2)
            self.assertEqual((f["p60_n"], f["c60_n"]), (60 - n, 0))
            self.assertEqual(f["p60_w"], 200 if n == 6 else None)
            self.assertEqual(len(events), int(n == 6))
            self.assertIsNone(f["dc_rel"])
        for row in stream(((60, 0, 0), (3, 405, 90))):
            if row["seq"] == 1:
                d.reset()
            self.assertEqual(d.update(row), [])
        f = d.features(2)
        self.assertEqual((f["p60_w"], f["p60_n"], f["dp_w"], f["dp_rel"]), (0, 60, 405, None))
        d.update(frame(64, peer(p=math.inf, c=math.nan)))
        self.assertIsNone(d.features(2)["p1_w"])
        json.dumps(d.features(2), allow_nan=False)

    def test_no_cadence_and_disabled_hints(self):
        for held in (False, True):
            for name, rows, _, _ in scenarios(held):
                with self.subTest(name=name):
                    want = [e for e in run(rows) if e["type"] == "attack"]
                    self.assertEqual(run(rows, enable_hints=False), want)
        e, = run(stream(((60, 200, None), (9, 400, None))), enable_hints=False)
        self.assertEqual(e["seq"], 63)
        self.assertIsNone(e["features"]["c3_rpm"])
        # No pair qualifies for a hint, but the three-second rule succeeds.
        curve = ((60, 200, 80), (1, 320, 80), (1, 270, 80), (1, 320, 80))
        self.assertEqual(trace(run(stream(curve))), [(2, "attack", 63, 1)])

    def test_cooldown_missing_is_not_recovery(self):
        for missing, seconds in [((73, 74), (63, 91)), ((86,), (63,))]:
            # The second effort follows five recovery slots at t=84..88.
            curve = ((60, 200, 80), (23, 400, 90), (5, 200, 80), (8, 505, 92))
            events = run(stream(curve, missing))
            self.assertEqual(tuple(e["seq"] for e in events if e["type"] == "attack"), seconds)
        curve = ((60, 200, 80), (3, 400, 90), (15, 200, 80), (10, 420, 90))
        events = run(stream(curve, (68, 69)))
        self.assertEqual([e["seq"] for e in events if e["type"] == "attack"], [63, 81])

    def test_plateau_rearms_without_repeating(self):
        curve = ((60, 200, 80), (300, 370, 80), (100, 600, 90))
        events = run(stream(curve))
        self.assertEqual(trace(events), [(2, "attack_hint", 62, 1), (2, "attack", 63, 1),
                                         (2, "attack_hint", 362, 2), (2, "attack", 363, 2)])
        self.assertEqual(len(run(stream(curve), plateau_s=0)), 2)

    def test_untrusted_and_interrupted_frames(self):
        faults = [dict(state=s) for s in ("disconnected","paused","expired","degraded","other")]
        faults += [dict(complete=False), dict(truncated=True), dict(scan_ok=False),
                   dict(self_binding="unknown"), dict(state="gap", self_binding="unknown")]
        for changes in faults:
            d = DetectorV2()
            for obs in stream(PUBLIC):
                d.update(obs)
            self.assertEqual(d.update(frame(91, **changes)), [])
            self.assertIsNone(d.features(2))
            for t in range(92,154):
                self.assertEqual(d.update(frame(t, peer())), [])
            self.assertIsNone(d.features(2))

    def test_session_mode_reset_and_local_source_loss(self):
        for change in ({"mode":"live"}, {"session_id":7}, {}):
            d = DetectorV2()
            for row in stream(PUBLIC):
                d.update(row)
            if not change:
                d.reset()
            hits = []
            for t, row in enumerate(stream(PUBLIC), 1):
                hits.extend(d.update(dict(row, **change)))
                if t < 63:
                    self.assertIsNone(d.features(2))
            self.assertEqual([e["seq"] for e in hits], [62, 63])
            self.assertEqual(hits[-1]["mode"], change.get("mode", "demo"))
        rows = []
        for t in range(1,91):
            peers = [peer(i, 400 if 61 <= t <= 70 else 200) for i in range(1,21)]
            peers[0]["role"], peers[1]["role"] = "self", "unknown"
            if t == 55:
                peers[2]["visible"] = False
                peers.pop(3)
            rows.append(frame(t, *peers[::1 if t%2 else -1]))
        self.assertEqual([e["source_id"] for e in run(rows)], list(range(5,21))*2)

    def test_invalid_config_and_id(self):
        for opts in ({"baseline_s":14},{"hint_s":3},{"max_gap_s":-1},{"jump_w":math.inf},
                     {"plateau_s":1},{"enable_hints":1}):
            with self.assertRaises(ValueError):
                DetectorV2(opts)
        d = DetectorV2()
        for t in range(1,64):
            self.assertEqual(d.update(frame(t, peer(0), peer(255), peer(2), peer(2))), [])
        for key in (0, 255, 2):
            self.assertIsNone(d.features(key))

    def test_matcher_never_double_counts_or_crosses_ids(self):
        self.assertEqual(match([(2,61,70),(3,61,70)],[(62,2),(63,2),(64,4)]), ([1],2,1))

    def test_frozen_reference_and_independent_scores(self):
        for held in (False, True):
            stats, detail = evaluate(held)
            self.assertTrue(all(a["labels"] == a["fn"] + len(a["delays"]) for a in stats.values()))
            if held:
                self.assertEqual(detail["H4"]["60/3"], [(80,2)])
                self.assertEqual((stats["60/3"]["fp"], stats["60/3"]["fn"]), (1,1))
            else:
                self.assertEqual(detail["A"]["V1"], [(63,2)])
                self.assertEqual(detail["B"]["V1"], [])
                self.assertEqual(detail["B"]["60/3"], [(63,2)])
                self.assertEqual(detail["P"]["30/3"], [(40,2)])
                for name in ("F","G","I","J","K","R","S"):
                    self.assertEqual(detail[name]["60/3"], [])


if __name__ == "__main__":
    unittest.main()
