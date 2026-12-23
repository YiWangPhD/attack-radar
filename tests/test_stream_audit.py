"""Black-box stream audit. Failures are visible, independently runnable oracles.

Only public calls and returned data are used. Every synthetic t starts at 1.
Run from the supplied project root, e.g. python -m unittest
tests.test_stream_audit.TestContinuity.test_group_delayed_gap -v
"""
import gc
import json
import math
import random
import time
import tracemalloc
import unittest
from collections import Counter
from copy import deepcopy
from statistics import mean

from radar.attack import Detector
from radar.attack_v2 import DetectorV2
from radar.edge import Edge, SelfSample
from radar.group_attack import GroupDetector
from radar.pipeline import Pipeline, analyze_rows
from radar.replay import run
from radar.ride_sim import generate
from radar.rider_profile import RiderProfiler
from radar.wire import Snapshot, Status


KEYS = ("v1", "individual", "group", "changes", "profiles")
MOD = 65536


def peer(i, w=200, rpm=80, n=1):
    """None is missing, including when the independent cache looks fresh."""
    return dict(source_id=i, role="peer", visible=True,
                sums=[0 if w is None else w*n, 0 if rpm is None else rpm*n, -45],
                counts=[0 if w is None else n, 0 if rpm is None else n, 1],
                power_w=450 if w is None else w, cadence_rpm=96 if rpm is None else rpm,
                ages=[1, 1, 1, 1])


def frame(t, *rows, **overrides):
    obs = dict(session_id=7, mode="demo", seq=t % MOD, edge_tick_ms=t*1000,
               state="ok", complete=True, scan_ok=True, truncated=False,
               seq_gap=0, self_binding="confirmed", aligned=False,
               self=None, sources=list(rows))
    obs.update(overrides)
    return obs


def hole(t, seq=None, **overrides):
    obs = frame(t, state="gap", seq=seq, complete=False, scan_ok=False, seq_gap=None)
    obs.update(overrides)
    return obs


def wave(t):
    """Three leader/follower pairs, one stable rider, two simultaneous starters."""
    rows = []
    for i, first in ((2, 61), (3, 66), (4, 200), (5, 200), (6, 1000)):
        high = t >= first and (t-first) % 50 < 4 and t < first+150
        rows.append(peer(i, 400 if high else 200, 96 if high else 80, 1+t % 3))
    return frame(t, *rows)


def trace(obs_stream):
    p = Pipeline()
    return [p.update(obs) for obs in obs_stream]


def encoded(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, ensure_ascii=False)


def ids(rows):
    return [r["source_id"] for r in rows]


def remap(signals, inverse):
    """Only undo a bijection, including nested group data. Preserve episode IDs."""
    out = deepcopy(signals)
    for name in ("v1", "individual", "changes", "profiles"):
        for item in out[name]:
            item["source_id"] = inverse[item["source_id"]]
        out[name].sort(key=lambda r: r["source_id"])
    for event in out["group"]:
        for key in ("leaders", "responders", "eligible_ids"):
            event[key] = sorted(inverse[i] for i in event[key])
        for row in event["evidence"]:
            row["source_id"] = inverse[row["source_id"]]
        event["evidence"].sort(key=lambda r: r["source_id"])
    return out


def corrupt(obj):
    """Simulate a consumer mutating both nested and top-level containers."""
    if isinstance(obj, (dict, list)):
        for child in list(obj.values() if isinstance(obj, dict) else obj):
            corrupt(child)
        obj.clear()


class Audit(unittest.TestCase):
    def check_signals(self, s, t, allowed):
        self.assertEqual(set(s), set(KEYS), t)
        encoded(s)
        for key, rows in s.items():
            self.assertIsInstance(rows, list, (key, t))
            if key != "group":
                self.assertEqual(ids(rows), sorted(set(ids(rows))), (key, t))
                self.assertTrue(set(ids(rows)) <= allowed, (key, t))
        for e in s["individual"]:
            self.assertIn(e["type"], ("attack_hint", "attack"))
            self.assertGreater(e["episode_id"], 0)
        for e in s["group"]:
            self.assertIn(e["type"], ("solo", "joint", "group", "response", "uncertain"))
            for a in (e["leaders"], e["responders"], e["eligible_ids"], ids(e["evidence"])):
                self.assertEqual(a, sorted(set(a)), t)
                self.assertTrue(set(a) <= allowed, t)
            self.assertFalse(set(e["leaders"]) & set(e["responders"]))


class TestDifferential(Audit):
    def test_id_bijection_and_shuffle(self):
        rename = dict(zip(range(2, 7), (254, 19, 97, 1, 88)))
        inverse = {v: k for k, v in rename.items()}
        rng = random.Random(3)
        a, b, c = Pipeline(), Pipeline(), Pipeline()
        seen = set()
        for t in range(1, 216):
            obs = wave(t)
            if t == 191:
                obs["sources"].pop(1)  # remove a titled follower, then reuse its ID
            ref = a.update(obs)
            self.check_signals(ref, t, set(rename))
            rng.shuffle(obs["sources"])
            self.assertEqual(b.update(obs), ref, ("shuffle", t))
            for r in obs["sources"]:
                r["source_id"] = rename[r["source_id"]]
            alt = c.update(obs)
            self.check_signals(alt, t, set(inverse))
            self.assertEqual(remap(alt, inverse), ref, ("bijection", t))
            seen.update(e["type"] for e in ref["group"])
            seen.update(e["title"] for e in ref["changes"])
        self.assertTrue({"solo", "response", "joint", "丧彪", "回声", "节奏王", None} <= seen)

    def test_wrap_and_clock(self):
        rng = random.Random(4)
        a, b = Pipeline(), Pipeline()
        for t in range(1, 211):
            obs = wave(t)
            ref = a.update(obs)
            seq, tick = (t-63) % MOD, t*1000+rng.randint(-475, 475)
            alt = b.update(dict(obs, seq=seq, edge_tick_ms=tick))
            for rows in ref.values():
                for r in rows:
                    self.assertEqual((r["seq"], r["edge_tick_ms"]), (t, t*1000))
                    r.update(seq=seq, edge_tick_ms=tick)
            self.assertEqual(alt, ref, t)
            if t == 63:
                self.assertEqual(alt["individual"][0]["seq"], 0)
                self.assertEqual(alt["group"][0]["seq"], 0)
        self.assertTrue(alt["profiles"][0]["title"])

    def test_reject_old_half_turn_and_duplicates(self):
        a, b = Pipeline(), Pipeline()
        for t in range(1, 216):
            obs = dict(wave(t), seq=(t-63) % MOD)
            ref = a.update(obs)
            self.assertEqual(b.update(obs), ref, t)
            if t in (1, 60, 62, 63, 68, 110, 187, 201, 202):
                for d in (0, -1, -19, 32768, 32769):
                    # If consumed, this valid envelope would evict every source.
                    bad = frame(t+1, seq=(obs["seq"]+d) % MOD, seq_gap=100)
                    self.assertEqual(b.update(bad), dict(v1=[], individual=[], group=[],
                                                         changes=[], profiles=ref["profiles"]),
                                     (t, d))
        self.assertTrue(ref["profiles"][0]["title"])

    def test_simulator_prefix_and_envelope(self):
        # A gate catches read-ahead even if the future happens not to change output.
        rows, _ = generate(dict(scenario="response", peers=4, seconds=205,
                                faults=[dict(kind="gap", start_s=55)]), 5)
        other = deepcopy(rows)
        for row in other:
            row.update(action="unrelated", labels=[999], scenario="steady", seed=999)
            if row["second"] > 67:
                row["observation"] = frame(row["second"], peer(99, 0))
        limit = 0

        def gated():
            for row in rows:
                self.assertLessEqual(row["second"], limit, "read past requested second")
                yield row

        play = analyze_rows(gated())
        retained, before = [], []
        for limit in range(1, len(rows)+1):
            s = next(play)["signals"]
            retained.append(s)
            before.append(encoded(s))
        self.assertEqual(list(play), [])
        self.assertEqual(list(map(encoded, retained)), before)
        self.assertTrue(retained[62]["individual"])
        alt = [r["signals"] for r in analyze_rows(other)]
        self.assertEqual(alt[:67], retained[:67])
        self.assertNotEqual(alt[67], retained[67])
        self.assertEqual(trace(r["observation"] for r in rows[:67]), retained[:67])

    def test_interleaved_identical_namespaces(self):
        # Same session/seq/IDs, different signals. Reset only the second pipeline.
        left = [wave(t) for t in range(1, 216)]
        right = [frame(t, peer(2, 420 if t > 142 else 160), peer(3, 170))
                 for t in range(1, 216)]
        ref_a = trace(left)
        ref_b = trace(right[:80]) + trace(right[80:])
        self.assertTrue(ref_b[144]["individual"])
        a, b = Pipeline(), Pipeline()
        for j, (x, y) in enumerate(zip(left, right)):
            if j == 80:
                b.reset()
            self.assertEqual(b.update(y), ref_b[j], j+1)
            self.assertEqual(a.update(x), ref_a[j], j+1)

    def test_read_only_detached_and_component_parity(self):
        a, b = Pipeline(), Pipeline()
        v1, v2, g, rp = Detector(), DetectorV2(), GroupDetector(), RiderProfiler()
        saved, copies = [], []
        counts = Counter()
        for t in range(1, 216):
            obs = wave(t)
            original = deepcopy(obs)
            ref = a.update(obs)
            pieces = {}
            for key, module in zip(KEYS, (v1, v2, g, rp)):
                pieces[key] = module.update(obs)
                self.assertEqual(obs, original, (key, t))
            pieces["profiles"] = rp.snapshot()
            self.assertEqual(pieces, ref, t)
            candidate = b.update(obs)
            self.assertEqual(candidate, ref, t)
            self.assertEqual(obs, original, t)
            counts.update({key: len(events) for key, events in ref.items()})
            if t in (62, 63, 68, 187, 202):
                saved.append(ref)
                copies.append(deepcopy(ref))
            corrupt(obs)
            corrupt(candidate)
            corrupt(pieces["changes"])
            self.assertEqual(pieces["profiles"], ref["profiles"])
            corrupt(pieces)
            self.assertEqual(rp.snapshot(), ref["profiles"])
            for det in (v1, v2):
                if t >= 63:
                    old = det.features(2)
                    self.assertIsNotNone(old)
                    expected = deepcopy(old)
                    corrupt(old)
                    self.assertEqual(det.features(2), expected)
        a.reset()
        self.assertEqual(saved, copies)
        self.assertTrue(all(counts[k] for k in KEYS))

    def test_v2_numbering_and_single_source_projection(self):
        combined, only = Pipeline(), Pipeline()
        episodes = {i: [] for i in (2, 3)}
        for t in range(1, 146):
            w = 410 if 61 <= t <= 64 or 141 <= t else 200
            rows = [peer(2, w), peer(3, 430 if t >= 141 else 180)]
            if t == 70:
                rows.pop(0)
            a = combined.update(frame(t, *rows))
            b = only.update(frame(t, *(r for r in rows if r["source_id"] == 2)))
            for key in ("v1", "individual"):
                self.assertEqual([r for r in a[key] if r["source_id"] == 2], b[key], t)
            for e in a["individual"]:
                episodes[e["source_id"]].append((t, e["type"], e["episode_id"]))
        self.assertEqual(episodes[2], [(62, "attack_hint", 1), (63, "attack", 1),
                                       (142, "attack_hint", 2), (143, "attack", 2)])
        self.assertEqual(episodes[3], [(142, "attack_hint", 1), (143, "attack", 1)])


def hour_flow():
    rng = random.Random(7)
    for t in range(1, 3601):
        rows = []
        cycle, slot = divmod(t-1, 120)
        for j in range(20):
            base = 160+4*j
            start = {0: 60, 1: 65}.get((j-cycle) % 20)
            high = start is not None and start <= slot < start+4
            w = base*(2 if high else 1)+rng.randint(-2, 2)
            rpm = None if (t+j) % 41 == 0 else 80+j % 10
            rows.append(peer(j+2, w, rpm, 1+(t+j) % 3))
        rng.shuffle(rows)
        yield frame(t, *rows, seq=(t-1201) % MOD,
                    edge_tick_ms=t*1000+rng.randint(-300, 300))


def run_hour(measure=True):
    """Only the last observation/result and six checkpoints survive the loop."""
    own_trace = measure and not tracemalloc.is_tracing()
    if own_trace:
        tracemalloc.start(1)
    try:
        samples, totals = [], Counter()
        t0 = time.perf_counter()
        p = Pipeline()
        for t, obs in enumerate(hour_flow(), 1):
            s = p.update(obs)
            if len(s["profiles"]) != 20 or any(
                    r["valid_s"] != min(t, 480) for r in s["profiles"]):
                raise AssertionError(("profile horizon", t))
            totals.update({key: len(rows) for key, rows in s.items()})
            if t % 600 == 0:
                encoded(s)
                if measure:
                    gc.collect()
                    samples.append((t, *tracemalloc.get_traced_memory()))
        result = dict(seconds=t, elapsed_s=round(time.perf_counter()-t0, 4),
                      totals=dict(totals), current_peak_bytes=samples)
        print("hour", result, flush=True)
        return result
    finally:
        if own_trace:
            tracemalloc.stop()


class TestEndurance(unittest.TestCase):
    def test_twenty_peers_one_hour(self):
        report = run_hour()
        self.assertEqual(report["seconds"], 3600)
        self.assertEqual(report["totals"]["profiles"], 72000)
        self.assertTrue(all(report["totals"].get(k) for k in KEYS))
        live = [size for _, size, _ in report["current_peak_bytes"]]
        self.assertEqual(len(live), 6)
        # Coarse regression alarm for this fixture, not a production memory limit.
        self.assertLess(max(live)-min(live), 512*1024, live)


def reply_stream(gaps, start=71):
    """2 starts at 61, 3 at start. Two scheduled holes at 65/66, total repeated at 67."""
    for t in range(1, 74):
        if t in (65, 66):
            yield hole(t, gaps[t-65])
        else:
            yield frame(t, peer(2, 400 if 61 <= t <= 63 else 200),
                        peer(3, 400 if t >= start else 200), peer(4),
                        seq_gap=2 if t == 67 else 0)


def gap_case(size, kind):
    """Represent the same lost baseline seconds by markers, numbers or jump only."""
    for t in range(1, 67):
        if 55 <= t < 55+size:
            if kind == "jump":
                continue
            yield hole(t, t if kind == "number" else None)
        else:
            yield frame(t, peer(2, 400 if t >= 61 else 200), peer(3),
                        seq_gap=size if t == 55+size and kind != "jump" else 0)


class TestContinuity(Audit):
    def test_gap_baseline_single_charge(self):
        for size in (1, 2, 3):
            by_form = []
            for kind in ("number", "anonymous", "jump"):
                output = trace(gap_case(size, kind))
                s = output[-4]  # t=63
                with self.subTest(size=size, kind=kind):
                    self.assertFalse(s["v1"])
                    self.assertEqual(s["profiles"][0]["valid_s"], 9-size)
                    self.assertEqual(s["group"][0]["type"], "solo")
                    if size <= 2:
                        self.assertEqual(output[-5]["individual"][0]["type"], "attack_hint")
                        e = s["individual"][0]
                        self.assertEqual((e["type"], e["features"]["p60_n"],
                                          e["features"]["p60_w"]), ("attack", 60-size, 200))
                    else:
                        self.assertFalse(s["individual"])
                by_form.append(output[-9:])
            self.assertEqual(by_form[0], by_form[1], size)
            self.assertEqual(by_form[1], by_form[2], size)

    def test_mixed_gap_at_response_deadline(self):
        ref = trace(reply_stream((None, None)))
        e = ref[-1]["group"][0]
        self.assertEqual((e["type"], e["leaders"], e["responders"],
                          e["evidence"][0]["lag_s"]), ("response", [2], [3], 10))
        self.assertEqual(ref[-1]["individual"][0]["features"]["p60_n"], 58)
        for pair in ((65, 66), (None, 66), (65, None), (65, 65)):
            result = trace(reply_stream(pair))
            self.assertEqual(result, ref, pair)

    def test_group_delayed_gap(self):
        # Two physical slots. #65 is reported late during slot 66.
        def summary(s):
            e, = s["group"]
            return e["type"], e["episode_id"], e["evidence"][0]["lag_s"]

        actual = []
        for start in (70, 71):
            normal = trace(reply_stream((None, 66), start))
            late = trace(reply_stream((None, 65), start))
            # Confirmation is at t=start+2. Compare all earlier signals as well.
            j = start+1
            self.assertEqual(late[:j], normal[:j])
            self.assertEqual(late[j]["individual"], normal[j]["individual"])
            self.assertEqual(summary(normal[j]), ("response", 1, start-61))
            actual.append(summary(late[j]))
        self.assertEqual(actual, [("response", 1, 9), ("response", 1, 10)])

    def test_ordinary_old_numbered_gap_policy(self):
        p = Pipeline()
        for t in range(1, 63):
            p.update(wave(t))
        p.update(hole(63, 61))  # extra delayed message, not a new measurement
        out = p.update(wave(63))
        # Documented V1 exception: any gap breaks the segment before seq filtering.
        self.assertFalse(out["v1"])
        self.assertEqual(out["individual"][0]["type"], "attack")
        self.assertEqual(out["group"][0]["type"], "solo")
        self.assertEqual(out["profiles"][0]["valid_s"], 63)

    def test_pending_group_requires_next_good_second(self):
        for interrupt in (False, True):
            g = GroupDetector()
            for t in range(1, 66):
                obs = frame(t, peer(2, 400 if t >= 61 else 200),
                            peer(3, 400 if t >= 62 else 200), peer(4))
                if interrupt and t == 64:
                    obs = hole(t)
                if interrupt and t == 65:
                    obs["seq_gap"] = 1
                events = g.update(obs)
                if not interrupt and t == 64:
                    self.assertEqual(events[0]["leaders"], [2, 3])
                    self.assertEqual([r["lag_s"] for r in events[0]["evidence"]], [0, 1])
                else:
                    self.assertFalse(events, (t, interrupt))

    def test_numbered_hole_closes_slot(self):
        for factory in (DetectorV2, GroupDetector, RiderProfiler):
            with self.subTest(module=factory.__name__):
                a, b = factory(), factory()
                for t in range(1, 75):
                    obs = hole(t, 0) if t == 55 else dict(
                        wave(t), seq=(t-55) % MOD, seq_gap=int(t == 56))
                    self.assertEqual(a.update(obs), b.update(obs), t)
                    if t == 55:
                        for old in (hole(t, 0), hole(t, 65535),
                                    frame(t, peer(99), seq=0, seq_gap=500)):
                            self.assertEqual(b.update(old), [])
                    if factory is DetectorV2:
                        self.assertEqual(a.features(2), b.features(2), t)
                    if factory is RiderProfiler:
                        self.assertEqual(a.snapshot(), b.snapshot(), t)

    def test_v2_recovery_after_numbered_outage(self):
        # The whole path is consecutive modulo 65536. Even allow one full
        # revolution of good frames before checking for a fresh attack.
        d = DetectorV2()
        d.update(frame(1, peer(2)))
        for t in range(2, 32769):
            d.update(hole(t, t))
        for t in range(32769, 32769+MOD):
            d.update(frame(t, peer(2)))
        tail = [frame(t, peer(2, 400 if t > 32768+MOD+60 else 200))
                for t in range(32769+MOD, 32769+MOD+63)]
        clean = DetectorV2()
        expected = [e["type"] for obs in tail for e in clean.update(obs)]
        self.assertEqual(expected, ["attack_hint", "attack"])
        self.assertEqual([e["type"] for obs in tail for e in d.update(obs)], expected)

    def test_effort_hole_does_not_count_as_power(self):
        for t_missing in (61, 62, 63):
            p = Pipeline()
            for t in range(1, 64):
                obs = hole(t) if t == t_missing else frame(
                    t, peer(2, 400 if t >= 61 else 200), peer(3),
                    seq_gap=int(t == t_missing+1))
                s = p.update(obs)
                self.assertFalse(s["group"] or s["v1"], (t_missing, t))
                self.assertNotIn("attack", [e["type"] for e in s["individual"]])

    def test_v2_gap_cooldown_and_recovery(self):
        # A short outage consumes cooldown but cannot be a measured low.
        for missing, expected in ((70, [63, 81]), (76, [63])):
            d = DetectorV2()
            hits = []
            for t in range(1, 82):
                w = 400 if 61 <= t <= 63 or t >= 79 else 200
                obs = hole(t) if t == missing else frame(
                    t, peer(2, w), seq_gap=int(t == missing+1))
                hits.extend(t for e in d.update(obs) if e["type"] == "attack")
            self.assertEqual(hits, expected, missing)

    def test_large_forward_jump_and_half_turn(self):
        a = Pipeline()
        for t in range(1, 64):
            a.update(wave(t))
        self.assertEqual(a.update(frame(64, peer(88), seq=63+32768))["profiles"][0]["valid_s"], 63)
        seq = 63+32767
        for t in range(64, 127):
            s = a.update(frame(t, peer(2, 400 if t >= 124 else 200),
                               seq=seq+t-64, seq_gap=32766 if t == 64 else 0))
            self.assertEqual(s["profiles"][0]["valid_s"], t-63)
            if t < 125:
                self.assertFalse(s["individual"] or s["group"] or s["v1"])
        self.assertEqual(s["individual"][0]["episode_id"], 2)
        self.assertEqual(s["group"][0]["type"], "uncertain")


class TestIsolation(Audit):
    def test_connection_reset_with_reused_ids_and_cursor(self):
        p = Pipeline()
        for t in range(1, 188):
            p.update(wave(t))
        p.update(frame(188, state="disconnected", session_id=None, mode=None, seq=None))
        p.reset()
        # No new identifier or changed sequence to help distinguish the rides.
        new = [frame(t, peer(2, 500 if t > 60 else 150), peer(3, 350))
               for t in range(1, 66)]
        actual = [p.update(x) for x in new]
        self.assertEqual(actual, trace(new))
        self.assertEqual(actual[62]["individual"][0]["episode_id"], 1)
        self.assertEqual(actual[62]["group"][0]["episode_id"], 1)
        self.assertEqual(actual[62]["v1"][0]["features"]["p60_w"], 150)
        self.assertEqual(actual[0]["profiles"][0]["valid_s"], 1)

    def test_reset_while_live_and_withdrawal(self):
        p, rp = Pipeline(), RiderProfiler()
        for t in range(1, 188):
            obs = wave(t)
            out = p.update(obs)
            rp.update(obs)
        before = deepcopy(out)
        p.reset()
        revoked = rp.reset()
        self.assertEqual(ids(revoked), [2, 3, 4, 5, 6])
        for r in revoked:
            self.assertEqual((r["title"], r["reasons"], r["seq"]), (None, ["reset"], 187))
        self.assertEqual((rp.reset(), rp.snapshot()), ([], []))
        self.assertEqual(out, before)
        for t, ref in enumerate(trace(wave(i) for i in range(1, 70)), 1):
            self.assertEqual(p.update(wave(t)), ref, t)

    def test_changed_context_same_seq(self):
        for new in (dict(session_id=8), dict(mode="second_mode")):
            p = Pipeline()
            for t in range(1, 188):
                p.update(wave(t))
            for t in range(1, 64):
                obs = frame(t, peer(2, 380 if t > 60 else 180), seq=186+t, **new)
                s = p.update(obs)
                self.assertEqual(s["profiles"][0]["valid_s"], t)
                if t == 1:
                    self.assertEqual(ids(s["changes"]), [2, 3, 4, 5, 6])
                    for r in s["changes"]:
                        self.assertEqual((r["session_id"], r["mode"], r["title"],
                                          r["reasons"]), (7, "demo", None, ["scope_changed"]))
                if t < 62:
                    self.assertFalse(s["v1"] or s["individual"] or s["group"])
            self.assertEqual(s["v1"][0]["features"]["p60_w"], 180)
            self.assertEqual(s["individual"][0]["episode_id"], 1)
            # Group serials are instance-local, reset only by explicit reset.
            self.assertGreater(s["group"][0]["episode_id"], 1)

    def test_interrupt_even_when_seq_repeats(self):
        cases = [dict(state=k) for k in ("paused", "disconnected", "expired", "degraded")]
        cases += [dict(truncated=True), dict(scan_ok=False), dict(complete=False),
                  dict(self_binding="unknown")]
        for status in cases:
            with self.subTest(status=status):
                p = Pipeline()
                for t in range(1, 188):
                    p.update(frame(t, peer(2)))
                stop = frame(188, peer(2, 500), seq=187, **status)
                out = p.update(stop)
                self.assertEqual(out["profiles"], [])
                self.assertEqual(ids(out["changes"]), [2])
                self.assertIsNone(out["changes"][0]["title"])
                self.assertFalse(p.update(stop)["changes"])
                for t in range(1, 4):
                    s = p.update(frame(t, peer(2, 400)))
                    self.assertFalse(s["v1"] or s["individual"] or s["group"])
                    self.assertEqual(s["profiles"][0]["valid_s"], t)

    def test_source_disappears_or_becomes_ambiguous(self):
        for replacement in ([], [dict(peer(2), visible=False)], [dict(peer(2), role="self")],
                            [dict(peer(2), role="unknown")], [peer(2), peer(2, 400)],
                            [peer(2, 400), dict(peer(2), role="self")]):
            with self.subTest(replacement=replacement):
                p = Pipeline()
                for t in range(1, 64):
                    w = 400 if t >= 61 else 200
                    rows = replacement if t == 60 else [peer(2, w)]
                    s = p.update(frame(t, *rows, peer(3, w), peer(4)))
                    if t == 60:
                        self.assertEqual(ids(s["profiles"]), [3, 4])
                self.assertEqual(ids(s["v1"]), [3])
                self.assertEqual(ids(s["individual"]), [3])
                self.assertEqual(s["group"][0]["eligible_ids"], [3, 4])
                self.assertEqual([r["valid_s"] for r in s["profiles"]], [3, 63, 63])

    def test_social_links_do_not_return_with_reused_id(self):
        rp = RiderProfiler()
        for t in range(1, 188):
            rp.update(wave(t))
        a, b = rp.snapshot()[:2]
        self.assertEqual((a["title"], b["title"]), ("丧彪", "回声"))
        change = rp.update(frame(188, peer(2), peer(4), peer(5), peer(6)))
        self.assertEqual([(r["source_id"], r["title"]) for r in change], [(2, None), (3, None)])
        rp.update(wave(189))
        a, b = rp.snapshot()[:2]
        self.assertEqual((a["valid_s"], b["valid_s"]), (189, 1))
        self.assertEqual((a["evidence"]["first_moves"], b["evidence"]["responses"]), (0, 0))

    def test_group_member_loss_closes_episode(self):
        g = GroupDetector()
        for t in range(1, 69):
            obs = wave(t)
            if t == 65:
                obs["sources"].pop(0)
            out = g.update(obs)
            if t == 63:
                self.assertEqual(out[0]["leaders"], [2])
        self.assertEqual((out[0]["type"], out[0]["leaders"], out[0]["responders"]),
                         ("solo", [3], []))

    def test_optional_aligned_self_has_no_peer_id(self):
        for use, aligned, kind in ((True, True, "group"), (True, False, "joint"),
                                   (False, True, "joint")):
            g = GroupDetector(dict(include_self=use))
            for t in range(1, 64):
                w = 400 if t > 60 else 200
                rows = [peer(i, w if i <= 4 else 200) for i in range(2, 7)]
                rows.append(dict(peer(1, w), role="self"))
                out = g.update(frame(t, *rows, aligned=aligned,
                                     self=dict(timer_state="running", power_w=w)))
            e = out[0]
            self.assertEqual((e["type"], e["self_used"], e["self_sync"]),
                             (kind, use and aligned, use and aligned))
            self.assertEqual(e["eligible_ids"], [2, 3, 4, 5, 6])
            self.assertEqual(e["leaders"], [2, 3, 4])


def window_oracle(history):
    """Independent 63-slot arithmetic on pre-aggregation values, no detector calls."""
    result = {}
    for column, letter, unit, min_short, min_base in (
            (0, "p", "w", 3, 54), (1, "c", "rpm", 2, 45)):
        data = [pair[column] for pair in history[-63:]]
        short = [x for x in data[-3:] if x is not None]
        base = [x for x in data[:-3] if x is not None]
        r = mean(short) if len(short) >= min_short else None
        b = mean(base) if len(base) >= min_base else None
        diff = r-b if r is not None and b is not None else None
        result.update({f"{letter}1_{unit}": data[-1], f"{letter}3_{unit}": r,
                       f"{letter}60_{unit}": b, f"d{letter}_{unit}": diff,
                       f"d{letter}_rel": diff/b if diff is not None and b else None,
                       f"{letter}3_n": len(short), f"{letter}60_n": len(base)})
    return result


class TestBuckets(Audit):
    def test_independent_arithmetic(self):
        a, b, rp = Detector(), DetectorV2(), RiderProfiler()
        rng = random.Random(6)
        history = []
        for t in range(1, 401):
            w = rng.choice([None, 0] + [rng.randint(90, 310)]*9)
            rpm = rng.choice([None, 0, 75, 88, 95])
            history.append((w, rpm))
            r = peer(2, w, rpm, rng.randint(1, 6))
            r.update(power_w=33, cadence_rpm=11)
            obs = frame(t, r)
            for module in (a, b, rp):
                module.update(obs)
            if t < 63:
                self.assertIsNone(a.features(2))
                self.assertIsNone(b.features(2))
                continue
            target = window_oracle(history)
            for d in (a, b):
                actual = d.features(2)
                self.assertEqual(set(actual), set(target))
                for k, v in target.items():
                    self.assertAlmostEqual(actual[k], v, places=9, msg=(t, k, type(d)))
            row = rp.snapshot()[0]
            ev = row["evidence"]
            self.assertEqual(row["valid_s"], sum(p is not None for p, _ in history))
            self.assertEqual(ev["baseline_valid_s"], target["p60_n"])
            self.assertEqual(ev["cadence_180s_valid_s"],
                             sum(c is not None for _, c in history[-180:]))
            for k, key in (("power_3s_w", "p3_w"), ("power_60s_w", "p60_w")):
                x = target[key]
                self.assertEqual(ev[k], None if x is None else round(x, 6), (t, k))

    def test_zero_missing_and_cache_differential(self):
        a, b = Pipeline(), Pipeline()
        for t in range(1, 64):
            w = 400 if t > 60 else 200
            rows = [peer(2, 0 if t == 10 else w, 0),
                    peer(3, None if t == 10 else w, None),
                    peer(4, None if t == 62 else w, 95)]
            obs = frame(t, *rows)
            ref = a.update(obs)
            for r in rows:
                r.update(power_w=1, cadence_rpm=199, ages=[20, 20, 20, 20])
            self.assertEqual(b.update(obs), ref, t)
        for key in ("v1", "individual"):
            self.assertEqual(ids(ref[key]), [2, 3])
            x, y = [e["features"] for e in ref[key]]
            self.assertAlmostEqual(x["p60_w"], 200*59/60)
            self.assertEqual((x["p60_n"], x["c3_n"], x["c3_rpm"], x["dc_rel"]),
                             (60, 3, 0, None))
            self.assertEqual((y["p60_n"], y["p60_w"], y["c3_n"], y["c3_rpm"]),
                             (59, 200, 0, None))
        e = ref["group"][0]
        self.assertEqual(e["eligible_ids"], [2, 3])
        self.assertAlmostEqual(e["evidence"][0]["baseline_w"], 200*59/60)
        self.assertEqual(e["evidence"][1]["baseline_w"], 200)
        self.assertEqual([r["valid_s"] for r in ref["profiles"]], [63, 62, 62])
        self.assertIsNone(ref["profiles"][2]["evidence"]["power_3s_w"])

    def test_nonfinite_sensor_is_missing(self):
        for value in (math.inf, -math.inf, math.nan):
            p = Pipeline()
            for t in range(1, 64):
                out = p.update(frame(t, peer(2, value if t == 61 else 200,
                                             value if t == 62 else 80)))
                encoded(out)
            evidence = out["profiles"][0]["evidence"]
            self.assertEqual(evidence["cadence_180s_valid_s"], 62)
            self.assertIsNone(evidence["power_3s_w"])
            self.assertEqual(out["profiles"][0]["valid_s"], 62)

    def test_profile_timeouts(self):
        rp = RiderProfiler()
        for t in range(1, 203):
            w, c = (200, 80) if t <= 187 else (None, None)
            changes = rp.update(frame(t, peer(2, 200, c), peer(3, w, 80)))
            if t == 187:
                self.assertEqual([r["title"] for r in changes], ["节奏王"]*2)
            if 187 < t < 202:
                self.assertFalse(changes)
        self.assertEqual([r["reasons"] for r in changes],
                         [["cadence_timeout"], ["power_timeout"]])
        a, b = rp.snapshot()
        self.assertEqual((a["valid_s"], b["valid_s"], b["evidence"]["window_s"]), (202, 0, 1))

    def test_wire_buckets_and_retransmission(self):
        spec = dict(profiles=[2], start_session=7, start_seq=65530, start_event=250,
                    seconds=64, edge_offset_ms=39000, zones=[95, 115, 135, 155, 175, 195],
                    events={str(t): "surge" if t > 60 else "cruise" for t in range(1, 65)})
        spec["events"].update({"3": "reverse", "4": "retransmit", "5": "repeat_measurement",
                               "6": "late", "9": "zero", "10": "invalid_cadence",
                               "11": "information", "55": "drop", "60": "queue"})
        rows = list(run(2, spec))
        obs = [row["observation"] for row in rows]
        self.assertEqual([o["seq"] for o in obs[5:7]], [65535, 0])
        for t in (3, 4, 5, 6, 7):
            self.assertEqual(obs[t-1]["sources"][1]["counts"][:2], (1, 1))
        self.assertEqual(obs[8]["sources"][1]["sums"][:2], (0, 0))
        self.assertEqual(obs[8]["sources"][1]["counts"][:2], (1, 1))
        self.assertEqual(obs[9]["sources"][1]["counts"][:2], (1, 0))
        self.assertEqual(obs[10]["sources"][1]["counts"][:2], (0, 0))
        self.assertEqual((obs[54]["state"], obs[55]["seq_gap"]), ("gap", 1))
        result = trace(obs)
        self.assertFalse(result[62]["v1"])
        self.assertEqual([(t, e["type"]) for t, s in enumerate(result, 1)
                          for e in s["individual"]], [(62, "attack_hint"), (63, "attack")])
        f = result[62]["individual"][0]["features"]
        self.assertEqual((f["p60_n"], f["c60_n"]), (58, 57))


class TestBoundaries(unittest.TestCase):
    """Separate upstream/adapter probes and status precedence from signal ownership."""

    def test_edge_native_snapshot(self):
        def consume(edit):
            status = Status(1)
            e = Edge(status.board_id)
            e.connect(status.encode())
            e.sample(SelfSample(1000, "running", power_w=200), None)
            one = e.tick(1000, Snapshot(1, 1000, ()).packets(status))
            if edit:
                one["self"].update(timer_state="paused", power_w=999)
            two = e.tick(2000, Snapshot(2, 2000, ()).packets(status))
            return two["state"], two["self"]["power_w"]

        self.assertEqual(consume(False), ("ok", 200))
        self.assertEqual(consume(True), consume(False))

    def test_edge_reconnect_without_new_native(self):
        # Fresh Edge is the reference for the first packet of a different ride.
        old, new = Status(1), Status(2)
        a, b = Edge(old.board_id), Edge(new.board_id)
        a.connect(old.encode())
        a.sample(SelfSample(1000, "paused", power_w=123), None)
        a.tick(1000, Snapshot(7, 1000, ()).packets(old))
        a.disconnect()
        results = []
        for e in (a, b):
            e.connect(new.encode())
            out = e.tick(2000, Snapshot(7, 1000, ()).packets(new))
            results.append((out["state"], out["self"] and out["self"]["power_w"]))
        self.assertEqual(results[1], ("ok", None))
        self.assertEqual(results[0], results[1])

    def test_replay_observation_retention(self):
        # An input iterator may recycle a dict after its yield has been consumed.
        def recycle():
            obs = frame(1, peer(2, 200))
            yield dict(second=1, observation=obs)
            obs.update(frame(2, peer(2, 400)))
            yield dict(second=2, observation=obs)

        first, second = analyze_rows(recycle())
        self.assertEqual(first["signals"]["profiles"][0]["seq"], 1)
        self.assertEqual(second["observation"]["seq"], 2)
        self.assertEqual((first["observation"]["seq"],
                          first["observation"]["sources"][0]["power_w"]), (1, 200))

    def test_duplicate_gap_explicitly_truncated(self):
        # Robustness policy under conflicting flags: explicit distrust wins.
        rp = RiderProfiler()
        for t in range(1, 188):
            rp.update(frame(t, peer(2)))
        self.assertEqual(rp.snapshot()[0]["title"], "节奏王")
        self.assertEqual(rp.update(hole(188, 187)), [])
        self.assertEqual(rp.snapshot()[0]["title"], "节奏王")
        changes = rp.update(hole(189, 187, truncated=True))
        self.assertEqual((ids(changes), ids(rp.snapshot())), ([2], []))


class TestHoldout(Audit):
    def test_seed_grid(self):
        # Paired perturbation on held-out seeds. No truth labels enter Pipeline.
        kinds, totals = Counter(), Counter()
        for scenario in ("steady", "solo", "joint", "group", "climb", "corner",
                         "coast", "rotation", "sprint", "response"):
            for seed in range(100, 110):
                with self.subTest(scenario=scenario, seed=seed):
                    rows, _ = generate(dict(scenario=scenario, peers=4, seconds=120), seed)
                    rng = random.Random(seed)
                    target = rng.sample(range(2, 255), 4)
                    rename = dict(zip(range(2, 6), target))
                    inverse = {v: k for k, v in rename.items()}
                    a, b = Pipeline(), Pipeline()
                    for row in rows:
                        t, obs = row["second"], row["observation"]
                        ref = a.update(obs)
                        altered = deepcopy(obs)
                        for r in altered["sources"]:
                            r["source_id"] = rename[r["source_id"]]
                        rng.shuffle(altered["sources"])
                        out = b.update(altered)
                        self.check_signals(out, t, set(target))
                        self.assertEqual(remap(out, inverse), ref, (scenario, seed, t))
                        kinds.update(e["type"] for e in ref["group"])
                        totals.update({k: len(ref[k]) for k in KEYS})
        print("holdout", dict(totals), dict(kinds), flush=True)
        self.assertEqual(totals["profiles"], 48000)
        self.assertTrue({"solo", "joint", "response", "group"} <= set(kinds))


if __name__ == "__main__":
    unittest.main()
