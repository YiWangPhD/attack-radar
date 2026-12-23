"""Self-contained replay fixtures, unit tests and an optional printable benchmark."""

import copy
from dataclasses import dataclass
import json
import math
from pathlib import Path
import random
import statistics
import sys
import unittest

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from radar.group_attack import GroupDetector


def _row(sid, w, count=2):
    rpm = 96 if w >= 400 else 80
    return {"source_id": sid, "role": "peer", "visible": True, "power_w": 210,
            "cadence_rpm": 84, "ages": [1, 1, 1, 1], "sums": [w * count, rpm * count, -84],
            "counts": [count, count, 2]}


def _obs(t, powers=None, native=180):
    if powers is None:
        powers = dict.fromkeys(range(2, 6), 200)
    own = None if native is None else {"edge_ms": t * 1000, "timer_state": "running",
                                       "power_w": native, "cadence_rpm": 82}
    return {"edge_tick_ms": t * 1000, "seq": t % 65536, "seq_gap": 0,
            "session_id": 42, "mode": "demo", "state": "ok", "complete": True,
            "scan_ok": True, "truncated": False, "self_binding": "confirmed",
            "aligned": True, "self": own, "sources": [_row(i, w) for i, w in powers.items()]}


def _replay(frames, cfg=None):
    d = GroupDetector(cfg)
    return [(t, e) for t, f in enumerate(frames, 1) for e in d.update(f)]


@dataclass
class _Case:
    name: str
    frames: list
    # (start, type, newly rising remote IDs). "response" lists only newcomers.
    truth: tuple


def _make(name, bursts=(), truth=(), n=4, baseline=None, own="missing", drop=None):
    base = baseline or dict.fromkeys(range(2, n + 2), 200)
    frames = []
    for t in range(1, 91):
        p = base.copy()
        for ids, start, watts in bursts:
            if start <= t < start + 10:
                for i in ids:
                    p[i] = watts
        if drop is not None and t >= 63:
            del p[drop]
        self_w = 340 if own == "rise" and 61 <= t <= 70 else 200
        f = _obs(t, p, None if own == "missing" else self_w)
        frames.append(f)
    return _Case(name, frames, truth)


def _cases():
    one = ((2,), 61, 400)
    pair = ((2, 3), 61, 400)
    platoon = ((2, 3, 4, 5), 61, 340)
    triple = ((2, 3, 4), 61, 340)
    second = ((3,), 65, 400)
    solo = (61, "solo", (2,))
    joint = (61, "joint", (2, 3))
    group = (61, "group", (2, 3, 4, 5))
    follower = (65, "response", (3,))
    yield _make("solo", (one,), (solo,), own="steady")
    yield _make("joint", (pair,), (joint,))
    yield _make("group", (platoon,), (group,))
    yield _make("response", (one, second), (solo, follower))
    yield _make("chain", (one, second, ((4,), 69, 400)),
                (solo, follower, (69, "response", (4,))))
    yield _make("stagger", (one, ((3,), 62, 400)), (joint,))
    base = {2: 120, 3: 170, 4: 260, 5: 360}
    yield _make("uneven", tuple(((i,), 61, w * 1.5) for i, w in base.items()),
                (group,), baseline=base)
    rotation = _make("rotation")
    for t, f in enumerate(rotation.frames, 1):
        for i, s in enumerate((61, 68, 75)):
            if s <= t < s + 6:
                f["sources"][i] = _row(2 + i, 340)
    yield rotation
    slope = _make("slope")
    for t, f in enumerate(slope.frames, 1):
        f["sources"] = [_row(i, 200 + max(0, t - 60) * 3) for i in range(2, 6)]
    yield slope
    yield _make("quiet")
    yield _make("drop", (triple,), ((61, "group", (2, 3, 4)),), n=5, drop=6)
    yield _make("no_self", (one,), (solo,))
    rng = random.Random(840)
    shuffled = _make("shuffle", (one,), (solo,))
    for f in shuffled.frames:
        rng.shuffle(f["sources"])
        f["edge_tick_ms"] += rng.randint(-180, 180)
    yield shuffled
    ids = tuple(range(2, 22))
    yield _make("solo20", (((21,), 61, 400),), ((61, "solo", (21,)),), n=20)
    yield _make("group20", ((ids, 61, 340),), ((61, "group", ids),), n=20)
    yield _make("one_peer", (one,), ((61, "uncertain", (2,)),), n=1, own="rise")
    yield _make("weak", (((2,), 61, 245),), (solo,))
    yield _make("contrast", (((2,), 61, 270), ((3, 4, 5), 61, 244)), (solo,))
    # Intended group labels are identical for the two self-ablation fixtures.
    yield _make("self_rise", (triple,), ((61, "group", (2, 3, 4)),), n=5, own="rise")
    yield _make("self_idle", (platoon,), (group,), n=6, own="steady")
    # Same watts as "group", but the writer of the script intended an attack by 2.
    yield _make("hidden", (platoon,), (solo,))


def _ids(e):
    return tuple(x["source_id"] for x in e["evidence"])


def _isolated(frames):
    # Rerun each peer in isolation. The only reported label can be uncertain.
    ids = {p["source_id"] for f in frames for p in f["sources"]}
    for i in sorted(ids):
        d = GroupDetector({"sync_s": 0})
        for t, f in enumerate(frames, 1):
            rows = [r for r in f["sources"] if r["source_id"] == i]
            for e in d.update(dict(f, sources=rows)):
                assert e["type"] == "uncertain" and e["leaders"] == [i]
                yield t, i


def _match_alerts(truth, alerts):
    remaining = set(truth)
    extra = 0
    for t, i in sorted(alerts):
        item = next((a for a in sorted(remaining) if a[1] == i and 0 <= t - a[0] <= 4), None)
        if item is None:
            extra += 1
        else:
            remaining.remove(item)
    return [len(truth) - len(remaining), extra, len(remaining)], remaining


LABELS = ("solo", "joint", "group", "response", "uncertain", "none")


def _evaluate(use_self=False, display=False):
    matrix = {a: dict.fromkeys(LABELS, 0) for a in LABELS}
    leaders = [0, 0]
    delay = []
    raw, filtered = [0] * 3, [0] * 3
    extra_fn = 0
    for case in _cases():
        output = _replay(case.frames, {"include_self": use_self})
        if display:
            steps = []
            for t, e in output:
                steps.append(f"{t} {e['type']} #{e['episode_id']} L{e['leaders']} "
                             f"R{e['responders']} {e['sync_count']}/{e['eligible_count']}")
            print(f"{case.name:12s}", " | ".join(steps) or "[]")
        remaining = output.copy()
        for onset, target, ids in case.truth:
            matched = next(((t, e) for t, e in remaining
                            if 0 <= t - onset <= 4 and set(ids).intersection(_ids(e))), None)
            pred = "none"
            if matched:
                remaining.remove(matched)
                t, e = matched
                pred = e["type"]
                if pred == target and _ids(e) == ids:
                    delay.append(t - onset)
            matrix[target][pred] += 1
            if target in ("solo", "joint"):
                leaders[1] += 1
                if pred in ("solo", "joint") and tuple(e["leaders"]) == ids:
                    leaders[0] += 1
        for _, e in remaining:
            matrix["none"][e["type"]] += 1
        if not case.truth and not output:
            matrix["none"]["none"] += 1
        if any(kind == "uncertain" for _, kind, _ in case.truth):
            continue
        true_ids = {(s, i) for s, k, ids in case.truth if k in ("solo", "joint") for i in ids}
        alerts = [(t, i) for t, e in output if e["type"] in ("solo", "joint")
                  for i in e["leaders"]]
        before, old = _match_alerts(true_ids, _isolated(case.frames))
        after, new = _match_alerts(true_ids, alerts)
        extra_fn += len(new - old)
        for j in range(3):
            raw[j] += before[j]
            filtered[j] += after[j]
    if display:
        print("truth/pred", *LABELS)
        for k, row in matrix.items():
            print(k, *row.values())
        print("leaders", *leaders)
        print("delay n, mean, p50, p95, max", len(delay), statistics.mean(delay),
              statistics.median(delay), sorted(delay)[math.ceil(.95 * len(delay)) - 1], max(delay))
        print("TP,FP,FN raw", raw, "filtered", filtered, "new FN", extra_fn)
    return matrix, leaders, delay, raw, filtered, extra_fn


def _per_second():
    """Machine-readable complete timeline. No observations or derived results stored."""
    for case in _cases():
        d = GroupDetector()
        for t, f in enumerate(case.frames, 1):
            print(json.dumps({"case": case.name, "second": t, "events": d.update(f)},
                             allow_nan=False, ensure_ascii=False))


if __name__ == "__main__" and "--report" in sys.argv:
    for opt in (False, True):
        print("include_self =", opt)
        _evaluate(opt, display=True)
    sys.exit()
if __name__ == "__main__" and "--timeline" in sys.argv:
    _per_second()
    sys.exit()


class GroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {c.name: c.frames for c in _cases()}

    def events(self, name, cfg=None):
        return _replay(self.cases[name], cfg)

    def test_four_acceptance_cases(self):
        for name, ids in (("solo", [2]), ("joint", [2, 3]), ("group", [2, 3, 4, 5])):
            with self.subTest(name=name):
                (t, e), = self.events(name)
                self.assertEqual((t, e["type"], e["leaders"]), (63, name, ids))
                self.assertEqual(e["responders"], [])
                self.assertEqual(e["eligible_ids"], [2, 3, 4, 5])
                self.assertEqual((e["seq"], e["edge_tick_ms"]), (63, 63000))
                self.assertEqual((e["session_id"], e["mode"]), (42, "demo"))
        (t, e), (u, r) = self.events("response")
        self.assertEqual((t, u, e["type"], r["type"]), (63, 67, "solo", "response"))
        self.assertEqual((e["episode_id"], r["episode_id"]), (1, 1))
        self.assertEqual((r["leaders"], r["responders"]), ([2], [3]))
        self.assertEqual(r["evidence"][0]["lag_s"], 4)

    def test_public_arithmetic_and_loo(self):
        e = self.events("solo")[0][1]
        self.assertEqual(e["evidence"], [{"source_id": 2, "lag_s": 0, "recent_w": 400,
                                          "baseline_w": 200, "ratio": 1, "peer_median": 0}])
        e = self.events("group")[0][1]
        self.assertAlmostEqual(e["evidence"][0]["peer_median"], .7)
        c = _make("two", (((2,), 61, 400),), n=2)
        self.assertEqual(_replay(c.frames)[0][1]["evidence"][0]["peer_median"], 0)

    def test_equal_seconds_zero_missing_and_held_cache(self):
        frames = copy.deepcopy(self.cases["solo"])
        for t, f in enumerate(frames[:60], 1):
            f["sources"][0] = _row(2, 0 if t % 2 else 400, 1 if t % 2 else 10)
        frames[0]["sources"][0] = _row(2, 0, 0)
        frames[1]["sources"][0] = _row(2, 400, 0)
        for f in frames:
            r = f["sources"][0]
            r.update(power_w=1300, ages=[500] * 4)
            r["sums"][1:] = [-9999, 9999]
        e = _replay(frames)[0][1]
        self.assertEqual(e["evidence"][0]["baseline_w"], 200)
        for f in frames[60:70]:
            f["sources"][0] = dict(_row(2, 400, 0), power_w=400)
        self.assertEqual(_replay(frames), [])
        for f in frames[:60]:
            f["sources"][0] = _row(2, 0)
        for f in frames[60:63]:
            f["sources"][0] = _row(2, 200)
        self.assertEqual(_replay(frames)[0][1]["evidence"][0]["ratio"], 2)

    def test_history_and_recent_coverage(self):
        for missing, expected in ((6, True), (7, False)):
            frames = copy.deepcopy(self.cases["solo"][:63])
            for f in frames[40:40+missing]:
                f["sources"][0] = _row(2, 400, 0)
            self.assertEqual(bool(_replay(frames)), expected)
        for positions in ((61,), (62,), (63,), (56, 57, 58)):
            frames = copy.deepcopy(self.cases["solo"][:63])
            for s in positions:
                frames[s - 1]["sources"][0] = _row(2, 400, 0)
            self.assertEqual(_replay(frames), [])

    def test_no_late_rewrite_or_output_alias(self):
        frames = self.cases["chain"]
        d = GroupDetector()
        first = [e for f in frames[:63] for e in d.update(f)][0]
        frozen = copy.deepcopy(first)
        later = [(t, e) for t, f in enumerate(frames[63:], 64) for e in d.update(f)]
        self.assertEqual(first, frozen)
        self.assertEqual([(t, e["episode_id"], e["leaders"], e["responders"])
                          for t, e in later], [(67, 1, [2], [3]), (71, 1, [2], [3, 4])])
        d.reset()
        first = [e for f in frames[:63] for e in d.update(f)][0]
        first["leaders"].append(254)
        first["responders"].append(1)
        self.assertEqual([e for f in frames[63:67] for e in d.update(f)][0], later[0][1])

    def test_staggered_merge_and_expiry(self):
        (t, e), = self.events("stagger")
        self.assertEqual((t, e["type"], e["leaders"]), (64, "joint", [2, 3]))
        self.assertEqual([v["lag_s"] for v in e["evidence"]], [0, 1])
        self.assertEqual([e["type"] for _, e in self.events("stagger", {"sync_s": 0})],
                         ["solo", "response"])
        for lag, target, number in ((2, "response", 1), (10, "response", 1), (11, "solo", 2)):
            f = _make("edge", (((2,), 61, 400), ((3,), 61 + lag, 400))).frames
            (_, first), (u, last) = _replay(f)
            self.assertEqual(first["type"], "solo")
            self.assertEqual((u, last["type"], last["episode_id"]), (63 + lag, target, number))

    def test_merge_lost_candidate_and_false_hint(self):
        f = copy.deepcopy(self.cases["stagger"][:64])
        f[-1]["sources"][1] = _row(3, 200)
        self.assertEqual(_replay(f)[0][1]["type"], "solo")
        f[-1]["sources"][0]["visible"] = False
        self.assertEqual(_replay(f), [])
        f[-1].update(state="gap", sources=[], seq=None)
        self.assertEqual(_replay(f), [])

    def test_cooldown_and_plateau(self):
        for lag, expected in ((13, [63]), (16, [63, 79])):
            frames = [_obs(t, {2: 400 if 61 <= t <= 64 or t >= 61 + lag else 200,
                               3: 200}) for t in range(1, 150)]
            self.assertEqual([t for t, _ in _replay(frames)], expected)
        plateau = [_obs(t, {2: 200 if t <= 60 else 400, 3: 200}) for t in range(1, 241)]
        self.assertEqual([t for t, _ in _replay(plateau)], [63])

    def test_different_baselines_and_slope(self):
        e = self.events("uneven")[0][1]
        self.assertEqual(e["type"], "group")
        self.assertEqual([s["ratio"] for s in e["evidence"]], [.5] * 4)
        self.assertEqual(self.events("slope"), [])
        self.assertEqual(self.events("quiet"), [])
        self.assertEqual(self.events("contrast")[0][1]["type"], "uncertain")
        self.assertEqual([e["type"] for t, e in self.events("rotation")],
                         ["solo", "response", "solo"])

    def test_dropout_denominator_and_rewarm(self):
        e = self.events("drop")[0][1]
        f = self.events("self_rise")[0][1]
        self.assertEqual((e["eligible_ids"], e["type"]), ([2, 3, 4, 5], "group"))
        self.assertEqual((f["eligible_count"], f["type"]), (5, "joint"))
        for change in ("missing", "invisible", "unknown", "self"):
            frames = copy.deepcopy(self.cases["solo"])
            row = frames[20]["sources"][0]
            if change == "missing":
                del frames[20]["sources"][0]
            elif change == "invisible":
                row["visible"] = False
            else:
                row["role"] = change
            self.assertEqual(_replay(frames), [])
        frames = copy.deepcopy(self.cases["response"])
        del frames[63]["sources"][0]
        self.assertEqual([(e["type"], e["episode_id"]) for _, e in _replay(frames)],
                         [("solo", 1), ("solo", 2)])

    def test_self_missing_paused_unaligned_and_single_peer(self):
        config = {"include_self": True}
        e = self.events("one_peer", config)[0][1]
        self.assertEqual((e["type"], e["eligible_ids"], e["leaders"]), ("uncertain", [2], [2]))
        self.assertTrue(e["self_used"])
        self.assertEqual(self.events("no_self", config), self.events("no_self"))
        for change in ("paused", "unaligned", "invalid"):
            f = copy.deepcopy(self.cases["self_rise"])
            for obs in f:
                if change == "paused":
                    obs["self"]["timer_state"] = "paused"
                elif change == "unaligned":
                    obs["aligned"] = False
                else:
                    obs["self"]["power_w"] = float("nan")
                obs["sources"].append(dict(_row(1, 340), role="self"))
            e = _replay(f, config)[0][1]
            self.assertEqual((e["type"], e["self_used"]), ("joint", False))
        self.assertEqual(self.events("self_rise", config)[0][1]["type"], "group")
        self.assertEqual(self.events("self_idle", config)[0][1]["type"], "joint")

    def test_twenty_sources_order_jitter_and_space(self):
        e = self.events("shuffle")[0][1].copy()
        self.assertEqual(e.pop("edge_tick_ms"), self.cases["shuffle"][62]["edge_tick_ms"])
        self.assertEqual(dict(e, edge_tick_ms=63000), self.events("solo")[0][1])
        for k in ("group20", "solo20"):
            frames = copy.deepcopy(self.cases[k])
            for f in frames:
                f["sources"].reverse()
            self.assertEqual(_replay(frames), self.events(k))
        self.assertEqual(self.events("group20")[0][1]["leaders"], list(range(2, 22)))
        self.assertEqual(self.events("solo20")[0][1]["leaders"], [21])
        d = GroupDetector()
        for t in range(1, 1001):
            d.update(_obs(t, {(t + i) % 254 + 1: 210 for i in range(20)}))
            self.assertLessEqual(len(d._peers), 20)
            self.assertTrue(all(len(tr.samples) <= 63 for tr in d._peers.values()))

    def test_boundary_ids_and_duplicates(self):
        frames = copy.deepcopy(self.cases["solo"])
        for f in frames:
            f["sources"][0]["source_id"] = 254
            f["sources"][1]["source_id"] = 1
            f["sources"].extend([_row(0, 300), _row(255, 300), _row(4, 200)])
        e = _replay(frames)[0][1]
        self.assertEqual((e["eligible_ids"], e["leaders"]), ([1, 5, 254], [254]))

    def test_seq_wrap_duplicate_late_half_range(self):
        frames = copy.deepcopy(self.cases["solo"])
        for t, f in enumerate(frames, 1):
            f["seq"] = (65536 - 62 + t) % 65536
        actual = []
        d = GroupDetector()
        for f in frames:
            actual.extend(d.update(f))
            for offset in (0, -1, -2, 32768):
                bad = dict(f, seq=(f["seq"] + offset) % 65536, sources=[])
                self.assertEqual(d.update(bad), [])
        e, = actual
        self.assertEqual((e["seq"], e["type"]), (1, "solo"))
        self.assertEqual(actual, [e for _, e in _replay(frames)])

    def test_gap_dedup_explicit_numbered_and_implied(self):
        # Removing six earlier seconds is just on the 54-of-60 boundary.
        for form in ("bare", "numbered", "implied", "mixed", "report_only"):
            with self.subTest(form=form):
                frames = copy.deepcopy(self.cases["solo"][:63])
                for f in frames[19:25]:
                    f.update(state="gap", sources=[])
                    if form == "bare" or (form == "mixed" and f["seq"] % 2):
                        del f["seq"]
                frames[25]["seq_gap"] = 6
                if form in ("implied", "report_only"):
                    del frames[19:25]
                    if form == "report_only":
                        for f in frames[19:]:
                            f["seq"] -= 6
                e, = [e for t, e in _replay(frames)]
                self.assertEqual(e["evidence"][0]["baseline_w"], 200)
                self.assertEqual(e["edge_tick_ms"], 63000)

    def test_gaps_advance_response_clock_once(self):
        frames = _make("edge", (((2,), 61, 400), ((3,), 71, 400))).frames
        frames[63] = {"state": "gap"}
        frames[64]["seq_gap"] = 1
        self.assertEqual([(t, e["type"]) for t, e in _replay(frames)],
                         [(63, "solo"), (73, "response")])
        frames = copy.deepcopy(self.cases["solo"][:63])
        frames[61] = {"state": "gap"}
        self.assertEqual(_replay(frames), [])
        frames = copy.deepcopy(self.cases["solo"][:63])
        frames[55]["seq_gap"] = 1000000
        self.assertEqual(_replay(frames), [])

    def test_segment_reset_and_invalid_frames(self):
        for change in ([{"state": s} for s in ("paused", "expired", "disconnected", "degraded")]
                       + [{"complete": False}, {"scan_ok": False}, {"truncated": True},
                          {"self_binding": "unknown"}, {"mode": "live"}, {"session_id": 9}]):
            with self.subTest(change=change):
                frames = copy.deepcopy(self.cases["solo"])
                frames[59].update(change)
                self.assertEqual(_replay(frames), [])
        d = GroupDetector()
        frames = self.cases["solo"]
        a = [e for f in frames for e in d.update(f)]
        d.reset()
        self.assertEqual(a, [e for f in frames for e in d.update(f)])

    def test_read_only_serializable_and_causal(self):
        for frames in self.cases.values():
            snapshot = copy.deepcopy(frames)
            out = _replay(frames)
            self.assertEqual(frames, snapshot)
            json.dumps(out, allow_nan=False)
            self.assertEqual(_replay(frames[:64]), [(t, e) for t, e in out if t <= 64])
        frames = copy.deepcopy(self.cases["solo"])
        frames[5]["sources"][0]["sums"][0] = float("inf")
        frames[6]["sources"][0]["counts"][0] = -1
        e = _replay(frames)[0][1]
        json.dumps(e, allow_nan=False)

    def test_invalid_configuration(self):
        for config in ({"sync_s": 2}, {"min_w": float("nan")}, {"response_s": 0},
                       {"group_share": 1.1}, {"include_self": 1}, {"cooldown_s": -1}):
            with self.assertRaises(ValueError):
                GroupDetector(config)

    def test_noisy_twenty_reordered_relay_at_steady_state(self):
        rng = random.Random(840)
        frames = []
        for t in range(1, 151):
            powers = {i: 120 + 12 * i + rng.randint(-8, 8) for i in range(2, 22)}
            for i, onset in ((20, 98), (3, 102), (8, 106)):
                if onset <= t < onset + 10:
                    powers[i] += 180
            f = _obs(t, powers)
            rng.shuffle(f["sources"])
            f["edge_tick_ms"] += rng.uniform(-300, 300)
            frames.append(f)
        self.assertEqual([(t, e["leaders"], e["responders"], e["episode_id"])
                          for t, e in _replay(frames)],
                         [(100, [20], [], 1), (104, [20], [3], 1), (108, [20], [3, 8], 1)])

    def test_response_link_ignores_missing_report_duplication(self):
        f = _make("edge", (((2,), 61, 400), ((3,), 71, 400))).frames
        f[63] = {"state": "gap", "mode": "demo"}
        f[64] = {"state": "gap", "seq": 65, "session_id": 42}
        f[65]["seq_gap"] = 2
        result = [(t, e["type"], e["episode_id"]) for t, e in _replay(f)]
        self.assertEqual(result, [(63, "solo", 1), (73, "response", 1)])

    def test_hard_stop_precedes_seq_dedup(self):
        for change in ({"state": "paused"}, {"state": "disconnected"},
                       {"self_binding": "unknown"}, {"truncated": True},
                       {"state": "gap", "self_binding": "unknown"},
                       {"state": "gap", "truncated": True}):
            with self.subTest(change=change):
                frames = self.cases["solo"]
                bad = dict(frames[59], **change)
                self.assertEqual(_replay(frames[:60] + [bad] + frames[60:]), [])
        # A healthy retransmission with no peers must still be ignored.
        f = self.cases["solo"]
        replay = f[:60] + [dict(f[59], sources=[])] + f[60:]
        self.assertEqual([e for _, e in _replay(replay)], [e for _, e in _replay(f)])

    def test_null_gap_identity_keeps_segment(self):
        frames = copy.deepcopy(self.cases["solo"])
        frames[19] = {"state": "gap", "session_id": None, "mode": None, "seq": None,
                      "self_binding": None, "truncated": None, "sources": []}
        frames[20]["seq_gap"] = 1
        self.assertEqual(_replay(frames), self.events("solo"))

    def test_report_reproducible(self):
        matrix, leaders, delay, raw, filtered, extra = _evaluate()
        self.assertEqual([list(row.values()) for row in matrix.values()], [
            [6, 0, 1, 0, 1, 1], [0, 2, 0, 0, 0, 0], [0, 1, 5, 0, 0, 0],
            [0, 0, 0, 3, 0, 0], [0, 0, 0, 0, 1, 0], [2, 0, 0, 1, 0, 2]])
        self.assertEqual(leaders, [8, 11])
        self.assertEqual(sorted(delay), [2] * 16 + [3])
        self.assertEqual((raw, filtered, extra), ([12, 47, 1], [10, 5, 3], 2))
        self.assertEqual(_evaluate(True)[4], [10, 6, 3])


if __name__ == "__main__":
    unittest.main()
