"""Deterministic synthetic fixtures. No devices, network or private ride data."""

import copy
import json
import math
import random
import unittest

from radar.attack import Detector


def _proto_peer(sid=2, p=200, c=80, np=2, nc=2, **changes):
    # 最新读数故意与桶均值不同。计数为零时，这两个字段依旧存在。
    peer = dict(source_id=sid, role="peer", visible=True, power_w=410, cadence_rpm=98,
                ages=(1, 1, 1, 1), sums=(int(p * np), int(c * nc), -84), counts=(np, nc, 2))
    peer.update(changes)
    return peer


def _proto_frame(t, *peers, **changes):
    obs = dict(edge_tick_ms=t * 1000, session_id=42, mode="demo", seq=t % 65536,
               seq_gap=0, state="ok", complete=True, scan_ok=True, truncated=False,
               self_binding="confirmed", sources=peers, extra="ignored")
    obs.update(changes)
    return obs


class ProtocolTests(unittest.TestCase):
    def _proto_warm(self, detector, n=60, **changes):
        for t in range(1, n + 1):
            self.assertEqual(detector.update(_proto_frame(t, _proto_peer(), **changes)), [])

    def test_exact_features_63_64_and_snapshots(self):
        expected = dict(p1_w=400, p3_w=400, p60_w=200, dp_w=200, dp_rel=1.0,
                        c1_rpm=96, c3_rpm=96, c60_rpm=80, dc_rpm=16, dc_rel=0.2,
                        p3_n=3, p60_n=60, c3_n=3, c60_n=60)
        for varied in (False, True):
            d = Detector()
            for t in range(1, 65):
                p, c = (200, 80) if t <= 60 else (400, 96)
                np, nc = (1 + t % 5, 1 + t % 3) if varied else (2, 2)
                obs = _proto_frame(t, _proto_peer(2, p, c, np, nc))
                if varied:
                    obs = json.loads(json.dumps(obs))  # 同时验证列表和元组
                before = copy.deepcopy(obs)
                events = d.update(obs)
                self.assertEqual(obs, before)
                if t < 63:
                    self.assertIsNone(d.features(2))
                if t != 63:
                    self.assertEqual(events, [])
                    continue
                self.assertEqual(len(events), 1)
                event = events[0]
                self.assertEqual(event["features"], expected)
                self.assertEqual(d.features(2), expected)
                self.assertEqual((event["type"], event["mode"], event["session_id"],
                                  event["source_id"], event["edge_tick_ms"], event["seq"]),
                                 ("attack", "demo", 42, 2, 63000, 63))
                self.assertIn("power_surge", event["reasons"])
                json.dumps(events, allow_nan=False)
                d.features(2)["p1_w"] = -1
                event["features"]["dp_w"] = -2
                self.assertEqual(d.features(2), expected)
            self.assertAlmostEqual(d.features(2)["p60_w"], (59 * 200 + 400) / 60)
            self.assertAlmostEqual(d.features(2)["c60_rpm"], (59 * 80 + 96) / 60)

    def test_fractional_second_means_have_equal_weight(self):
        d = Detector()
        for t in range(1, 64):
            peer = (_proto_peer(p=200.5, c=80.25, np=2, nc=4) if t % 2
                    else _proto_peer(p=210, c=88, np=9, nc=1))
            self.assertEqual(d.update(_proto_frame(t, peer)), [])
        f = d.features(2)
        self.assertEqual((f["p1_w"], f["c1_rpm"]), (200.5, 80.25))
        self.assertAlmostEqual(f["p3_w"], (2 * 200.5 + 210) / 3)
        self.assertAlmostEqual(f["c3_rpm"], (2 * 80.25 + 88) / 3)
        self.assertAlmostEqual(f["p60_w"], 205.25)
        self.assertAlmostEqual(f["c60_rpm"], 84.125)

    def test_missing_seconds_and_independent_coverage_limits(self):
        for np, nc in [(54, 45), (53, 44)]:
            d = Detector()
            for t in range(1, 61):
                peer = _proto_peer(np=int(t <= np), nc=int(t <= nc))
                self.assertEqual(d.update(_proto_frame(t, peer)), [])
            for t in (61, 62, 63):
                peer = _proto_peer(p=400, c=96, np=int(t != 63), nc=int(t != 61))
                self.assertEqual(d.update(_proto_frame(t, peer)), [])
            f = d.features(2)
            self.assertEqual((f["p60_n"], f["c60_n"], f["p3_n"], f["c3_n"]), (np, nc, 2, 2))
            self.assertIsNone(f["p1_w"])
            self.assertIsNone(f["p3_w"])
            self.assertIsNone(f["dp_w"])
            self.assertIsNone(f["dp_rel"])
            self.assertEqual(f["c3_rpm"], 96)
            self.assertEqual(f["p60_w"], 200 if np == 54 else None)
            self.assertEqual(f["c60_rpm"], 80 if nc == 45 else None)
            self.assertEqual(f["dc_rpm"], 16 if nc == 45 else None)
            self.assertEqual(f["dc_rel"], 0.2 if nc == 45 else None)
            for t in (64, 65):
                self.assertEqual(d.update(_proto_frame(t, _proto_peer(nc=0))), [])
            f = d.features(2)
            self.assertEqual(f["c3_n"], 1)
            self.assertIsNone(f["c1_rpm"])
            self.assertIsNone(f["c3_rpm"])
            json.dumps(f, allow_nan=False)

    def test_zero_is_measured_and_zero_denominator_is_null(self):
        d = Detector()
        for t in range(1, 64):
            self.assertEqual(d.update(_proto_frame(t, _proto_peer(p=0, c=0))), [])
        f = d.features(2)
        for key in ("p1_w", "p3_w", "p60_w", "dp_w", "c1_rpm", "c3_rpm", "c60_rpm", "dc_rpm"):
            self.assertEqual(f[key], 0)
        self.assertEqual((f["p60_n"], f["c60_n"], f["p3_n"], f["c3_n"]), (60, 60, 3, 3))
        self.assertIsNone(f["dp_rel"])
        self.assertIsNone(f["dc_rel"])
        json.dumps(f, allow_nan=False)

    def test_wrap_jitter_and_replay_do_not_advance(self):
        d = Detector()
        for t in range(1, 64):
            seq = (t - 63) % 65536
            peer = _proto_peer(p=400 if t > 60 else 200, nc=0)
            obs = _proto_frame(t, peer, seq=seq, edge_tick_ms=t * 1000 + (-1)**t * 380)
            events = d.update(obs)
            self.assertEqual(len(events), int(t == 63))
            if t == 63:
                self.assertEqual((events[0]["seq"], events[0]["edge_tick_ms"]), (0, 62620))
            if t >= 61:
                self.assertEqual(d.update(obs), [])
                for delta in (0, -1, 32768):
                    replay = _proto_frame(t, seq=(seq + delta) % 65536)
                    self.assertEqual(d.update(replay), [])
                self.assertEqual(d.features(2) is None, t < 63)
        self.assertEqual(d.features(2)["p3_w"], 400)

    def test_gap_starts_new_window_with_current_second(self):
        for delta, reported in [(2, 0), (1, 1), (4, 3), (32767, 0)]:
            d = Detector()
            self._proto_warm(d, 63)
            for n in range(1, 64):
                peer = _proto_peer(p=400 if n > 60 else 200)
                obs = _proto_frame(63 + delta + n - 1, peer, seq_gap=reported if n == 1 else 0)
                self.assertEqual(len(d.update(obs)), int(n == 63))
                self.assertEqual(d.features(2) is None, n < 63)

    def test_health_filter_and_reconnection(self):
        invalid = [dict(state=s, seq=None, seq_gap=None, session_id=None, mode=None,
                        scan_ok=None, truncated=None, sources=[])
                   for s in ("gap", "paused", "expired", "disconnected", "degraded", "other")]
        invalid += [dict(complete=False), dict(scan_ok=False), dict(truncated=True),
                    dict(self_binding="unknown")]
        for change in invalid:
            with self.subTest(change=change):
                d = Detector()
                self._proto_warm(d, 63)
                self.assertIsNotNone(d.features(2))
                self.assertEqual(d.update(_proto_frame(64, _proto_peer(), **change)), [])
                self.assertIsNone(d.features(2))
                self._proto_warm(d, 62)
                self.assertIsNone(d.features(2))
                self.assertEqual(d.update(_proto_frame(63, _proto_peer())), [])
                self.assertIsNotNone(d.features(2))

    def test_session_mode_or_explicit_reset_allows_id_and_seq_reuse(self):
        for change in (dict(session_id=43), dict(mode="live"), {}):
            d = Detector()
            self._proto_warm(d, 63)
            if not change:
                d.reset()
                self.assertIsNone(d.features(2))
            self._proto_warm(d, 60, **change)
            for t in (61, 62, 63):
                events = d.update(_proto_frame(t, _proto_peer(p=400), **change))
                self.assertEqual(len(events), int(t == 63))
            self.assertEqual(events[0]["mode"], change.get("mode", "demo"))
            self.assertEqual(events[0]["session_id"], change.get("session_id", 42))

    def test_source_filter_reordering_and_local_reset(self):
        d = Detector()
        for t in range(1, 67):
            p = 200 if t <= 63 else 400
            peers = [_proto_peer(i, p) for i in range(1, 21)]
            peers[0]["role"], peers[1]["role"] = "self", "unknown"
            if t == 64:
                peers[2]["visible"] = False
                peers[3]["role"] = "unknown"
                del peers[4]
            if t % 2 == 0:
                peers.reverse()
            events = d.update(_proto_frame(t, *peers))
            self.assertEqual([e["source_id"] for e in events], list(range(6, 21)) if t == 66 else [])
            for sid in (1, 2):
                self.assertIsNone(d.features(sid))
            if t >= 63:
                for sid in (3, 4, 5):
                    self.assertEqual(d.features(sid) is None, t >= 64)
                self.assertIsNotNone(d.features(6))
        json.dumps(events, allow_nan=False)

    def test_below_power_coverage_cannot_alert_despite_full_recent_data(self):
        d = Detector()
        for t in range(1, 64):
            peer = _proto_peer(p=200 if t <= 60 else 400, np=int(t > 7), nc=0,
                               power_w=None, cadence_rpm=None, ages=(1, 1, None, None))
            self.assertEqual(d.update(_proto_frame(t, peer)), [])
        f = d.features(2)
        self.assertEqual((f["p60_n"], f["p3_n"], f["p3_w"]), (53, 3, 400))
        self.assertIsNone(f["p60_w"])
        self.assertIsNone(f["dp_rel"])
        self.assertEqual((f["c60_n"], f["c3_n"]), (0, 0))

    def test_replay_with_reported_gap_does_not_clear_or_age_the_lock(self):
        d = Detector()
        curve = [(60, 200, 80), (3, 400, 96), (8, 200, 80), (4, 420, 96)]
        hits = []
        for obs in _stream(curve):
            hits.extend(d.update(obs))
            if obs["seq"] == 71:
                before = d.features(2)
                for _ in range(15):
                    for seq in (71, 69):
                        self.assertEqual(d.update(_proto_frame(71, seq=seq, seq_gap=2)), [])
                self.assertEqual(d.features(2), before)
        self.assertEqual([e["seq"] for e in hits], [63])
        self.assertEqual(d.features(2)["p3_w"], 420)

    def test_rewarm_after_truncation_even_with_same_id_and_high_reading(self):
        d = Detector()
        hits = []
        for t in range(1, 126):
            p = 400 if t in (61, 62) or t >= 123 else 200
            hits.extend(d.update(_proto_frame(t, _proto_peer(p=p), truncated=t == 62)))
            if t <= 124:
                self.assertIsNone(d.features(2))
        self.assertEqual([e["seq"] for e in hits], [125])

    def test_seeded_rolling_reference(self):
        # Recompute from timestamped raw samples without sharing detector logic.
        rng = random.Random(840)
        d, raw = Detector(), {}
        for t in range(1, 401):
            counts = (rng.randrange(12), rng.randrange(5))
            sums = tuple(rng.randrange(120 if i else 520) * n + n // 2
                         for i, n in enumerate(counts))
            raw[t] = (sums, counts)
            e = d.update(_proto_frame(t, _proto_peer(sums=sums, counts=counts)))
            json.dumps(e, allow_nan=False)
            if t < 63:
                continue
            f = d.features(2)
            for i, prefix, unit, minima in [(0, "p", "w", (3, 54)), (1, "c", "rpm", (2, 45))]:
                for n, end, minimum in [(3, t, minima[0]), (60, t - 3, minima[1])]:
                    values = [raw[j][0][i] / raw[j][1][i] for j in range(end - n + 1, end + 1)
                              if raw[j][1][i] > 0]
                    self.assertEqual(f[f"{prefix}{n}_n"], len(values))
                    value = f[f"{prefix}{n}_{unit}"]
                    if len(values) < minimum:
                        self.assertIsNone(value)
                    else:
                        self.assertAlmostEqual(value, sum(values) / len(values), places=10)


# (name, segments of (seconds, watts, rpm), labelled onsets, expected detector output).
# Labels represent the intended scenario, not a mask that suppresses inconvenient hits.
# The exact output column is a regression check and can include false positives.
_CASES = (
    ("手算延长", ((60, 200, 80), (4, 400, 96)), (61,), (63,)),
    ("平稳巡航", ((180, 185, 84),), (), ()),
    ("高瓦稳定", ((180, 495, 90),), (), ()),
    ("缓慢爬升", tuple((1, 140 + 3 * i, 80) for i in range(160)), (), ()),
    ("单秒尖峰", ((65, 200, 80), (1, 1100, 95), (8, 200, 80)), (), ()),
    ("仅踏频跃升", ((65, 200, 75), (20, 200, 115)), (), ()),
    ("滑行复踩", ((50, 225, 85), (18, 0, 0), (30, 235, 86)), (), ()),
    ("短滑后用力复踩", ((58, 200, 80), (2, 0, 0), (12, 380, 95)), (), ()),
    ("低负荷复踩", ((20, 200, 80), (40, 35, 55), (12, 200, 80)), (), ()),
    ("低基线真冲刺", ((60, 70, 65), (10, 320, 95)), (61,), ()),
    ("绝对增量不足", ((65, 125, 75), (10, 200, 95)), (), ()),
    ("相对增幅不足", ((65, 350, 86), (10, 465, 91)), (), ()),
    ("无踏频猛增", ((75, 240, None), (15, 425, None)), (76,), (78,)),
    ("降踏频猛增", ((70, 260, 92), (15, 440, 68)), (71,), (73,)),
    ("长发力中再加瓦", ((60, 200, 80), (100, 400, 94), (80, 680, 100)), (61,), (63,)),
    ("恢复后二次进攻", ((60, 200, 80), (12, 400, 96), (24, 200, 80),
                   (8, 425, 93), (10, 200, 80)), (61, 97), (63, 99)),
    ("巡航台阶后再攻", ((40, 100, 80), (20, 200, 80), (3, 400, 90),
                    (80, 200, 80), (3, 400, 90)), (61, 144), (63, 146)),
    ("首秒偏弱", ((60, 200, 80), (1, 235, 85), (1, 316, 92),
               (1, 345, 90), (8, 385, 90)), (61,), (64,)),
    ("高功率缺一秒", ((60, 200, 80), (1, 400, 96), (1, None, 96),
                 (5, 400, 96)), (61,), (65,)),
    ("两秒后回落", ((60, 200, 80), (2, 550, 105), (12, 200, 80)), (), ()),
    ("冷却内再攻", ((60, 200, 80), (3, 400, 96), (7, 200, 80),
                (5, 450, 98), (20, 200, 80)), (61, 71), (63,)),
)

# Six independently specified intent labels, fixed before running the detector.
_HOLDOUT = (
    ("无踏频的加速突围", ((74, 142, None), (5, 312, None), (8, 275, None),
                    (25, 150, None)), (75,), (77,)),
    ("重档起身进攻", ((81, 288, 91), (9, 495, 72), (23, 285, 89)), (82,), (84,)),
    ("重档进入陡坡", ((81, 288, 91), (9, 495, 72), (23, 285, 89)), (), (84,)),
    ("平路换挡提转", ((71, 234, 76), (6, 256, 104), (17, 240, 97), (19, 227, 88)), (), ()),
    ("过弯短促补踩", ((69, 182, 83), (2, 435, 107), (18, 178, 84)), (), ()),
    ("逐级提速后维持", ((77, 216, 85), (1, 305, 90), (2, 377, 97),
                   (7, 426, 102), (18, 221, 84)), (78,), (80,)),
)


def _stream(segments):
    t = 0
    for seconds, watts, rpm in segments:
        for _ in range(seconds):
            t += 1
            peer = _proto_peer(p=watts or 0, c=rpm or 0, np=int(watts is not None),
                               nc=int(rpm is not None))
            yield _proto_frame(t, peer)


def _run(segments, config=None):
    detector = Detector(config)
    events = []
    for obs in _stream(segments):
        events.extend(detector.update(obs))
    json.dumps(events, allow_nan=False)
    return events


def _times(segments, config=None):
    return tuple(e["seq"] for e in _run(segments, config))


def _score(starts, actual):
    # Offline scoring only. Matching never feeds back into Detector.
    remaining = list(actual)
    delays = []
    for start in starts:
        hit = next((t for t in remaining if start <= t <= start + 5), None)
        delays.append(None if hit is None else hit - start)
        if hit is not None:
            remaining.remove(hit)
    return delays, len(remaining), delays.count(None)


def print_report():
    """Emit the two scenario tables in Markdown, using fresh detector outputs."""
    for cases in (_CASES, _HOLDOUT):
        print("|场景|输入曲线|标注首秒|实际触发秒|延迟 s|误报|漏报|")
        print("|---|---|---|---|---|---|---|")
        for name, segments, starts, _ in cases:
            actual = _times(segments)
            delays, fp, fn = _score(starts, actual)
            curve = " → ".join(f"{n}×{p if p is not None else '∅'}/{c if c is not None else '∅'}"
                               for n, p, c in segments)
            if name == "缓慢爬升":
                curve = "160 秒，P=140+3(t−1)，C=80"
            def fmt(values):
                return "、".join("漏" if v is None else str(v) for v in values) or "—"
            print(f"|{name}|{curve}|{fmt(starts)}|{fmt(actual)}|{fmt(delays)}|{fp}|{fn}|")
        print()


class DetectionTests(unittest.TestCase):
    def test_synthetic_curves_and_onsets(self):
        for name, curve, starts, regression in _CASES:
            with self.subTest(name=name):
                actual = _times(curve)
                self.assertEqual(actual, regression)
                delays, fp, fn = _score(starts, actual)
                self.assertEqual(fp, 0)
                self.assertEqual(fn, int(name in ("低基线真冲刺", "冷却内再攻")))
                self.assertTrue(all(d is None or 2 <= d <= 4 for d in delays))

    def test_independent_curves_and_indistinguishable_hill(self):
        for name, curve, starts, regression in _HOLDOUT:
            with self.subTest(name=name):
                actual = _times(curve)
                self.assertEqual(actual, regression)
                self.assertEqual(_score(starts, actual),
                                 ([2] * len(starts), int(name == "重档进入陡坡"), 0))
        self.assertEqual(_run(_HOLDOUT[1][1]), _run(_HOLDOUT[2][1]))

    def test_single_spike_inflates_three_overlapping_means(self):
        d = Detector()
        means = []
        for obs in _stream(((65, 200, 80), (1, 1100, 100), (2, 200, 80))):
            self.assertEqual(d.update(obs), [])
            if obs["seq"] >= 66:
                means.append(d.features(2)["p3_w"])
        self.assertEqual(means, [500, 500, 500])

    def test_jump_floor_median_and_mean_are_distinct_checks(self):
        for power, hit in [((290, 290, 290), True), ((289, 289, 289), False),
                           ((263, 290, 317), True), ((262, 300, 400), False),
                           ((285, 285, 500), False), ((263, 290, 290), False)]:
            segments = [(60, 200, 80)] + [(1, p, 80) for p in power]
            self.assertEqual(_times(segments), (63,) if hit else (), power)

    def test_cadence_is_optional_evidence_not_a_gate(self):
        for recent, corroborated in [((88, 88, None), True), ((100, None, None), False),
                                     ((75, 75, 75), False), ((87, 87, 87), False)]:
            segments = [(60, 200, 80)] + [(1, 400, c) for c in recent]
            event, = _run(segments)
            expected = ["power_surge", "sustained_3s"]
            if corroborated:
                expected.append("cadence_rise")
            self.assertEqual(event["reasons"], expected)
            self.assertEqual(event["features"]["c3_n"], sum(c is not None for c in recent))

    def test_local_and_long_coverage_and_coasting(self):
        for history, hit in [
            ([(6, None), (54, 200)], True),
            ([(55, 200), (1, None), (4, 200)], True),
            ([(55, 200), (2, None), (3, 200)], False),
            ([(10, 0), (50, 200)], True), ([(11, 0), (49, 200)], False),
            ([(59, 200), (1, 0)], False),
        ]:
            segments = [(n, p, 80) for n, p in history] + [(3, 400, 95)]
            self.assertEqual(_times(segments), (63,) if hit else (), history)

    def test_recovery_requires_an_unbroken_run_and_cooldown(self):
        lead = [(60, 200, 80), (20, 400, 90)]
        for middle, recovered in [(None, False), (223, False), (222.5, True)]:
            curve = lead + [(2, 200, 80), (1, middle, 75), (2, 200, 80), (5, 500, 95)]
            self.assertEqual(_times(curve), (63, 88) if recovered else (63,), middle)
        # Zero counts as recovery, but would also veto immediate re-pedalling.
        # The 250 W bridge puts it outside the five-second local window without
        # adding a fifth recovery sample if the first sample was missing.
        for first in (0, None):
            curve = lead + [(1, first, 80), (4, 200, 80), (1, 250, 85), (5, 500, 95)]
            self.assertEqual(_times(curve), (63, 89) if first == 0 else (63,))
        for n in (14, 15):
            curve = [(60, 200, 80), (3, 400, 90), (n, 200, 80), (5, 450, 95)]
            self.assertEqual(_times(curve), (63, 81) if n == 15 else (63,))

    def test_two_independent_riders_different_start_times(self):
        d = Detector()
        timeline = []
        for t in range(1, 101):
            peers = [_proto_peer(8, p=450 if t >= 61 else 230),
                     _proto_peer(3, p=340 if t >= 73 else 170)]
            if t == 72:
                peers.pop(0)
            if t % 2:
                peers.reverse()
            timeline.extend((e["source_id"], e["seq"]) for e in d.update(_proto_frame(t, *peers)))
        self.assertEqual(timeline, [(8, 63), (3, 75)])

    def test_duplicates_in_one_frame_drop_only_the_ambiguous_id(self):
        d = Detector()
        for t in range(1, 65):
            peers = [_proto_peer(i, 200 if t < 62 else 400) for i in (1, 2)]
            if t == 62:
                peers.append(_proto_peer(2, role="self"))
            events = d.update(_proto_frame(t, *peers))
            self.assertEqual([e["source_id"] for e in events], [1] if t == 64 else [])
        self.assertIsNone(d.features(2))

    def test_nonfinite_numbers_stale_values_and_malformed_buckets(self):
        d = Detector()
        for obs in _stream(((60, 200, 80), (3, 400, 96))):
            if obs["seq"] >= 61:
                src = obs["sources"][0]
                src["sums"] = {61: (math.nan, math.inf), 62: (None,), 63: (-1, 0)}[obs["seq"]]
            self.assertEqual(d.update(obs), [])
        f = d.features(2)
        self.assertEqual((f["p3_n"], f["c3_n"], f["c1_rpm"]), (0, 1, 0))
        self.assertIsNone(f["p3_w"])
        json.dumps(f, allow_nan=False)
        events = _run(((60, 200, 1e-310), (3, 400, 100)))
        self.assertIsNone(events[0]["features"]["dc_rel"])

    def test_custom_config_is_isolated_validated_and_effective(self):
        config = {"jump_w": 140, "min_c3": 3}
        d = Detector(config)
        config["jump_w"] = 1
        other = Detector()
        for obs in _stream(((60, 200, 80), (2, 320, 95), (1, 320, None))):
            self.assertEqual(d.update(obs), [])
            events = other.update(obs)
        self.assertEqual(len(events), 1)
        self.assertIsNone(d.features(2)["c3_rpm"])
        self.assertEqual(other.features(2)["c3_rpm"], 95)
        for bad in ({"min_c3": 4}, {"jump_w": math.nan}, {"min_p60": 0},
                    {"sample_fraction": 0.25}, {"release_s": True}, {"cooldown_s": -1}):
            with self.assertRaises(ValueError):
                Detector(bad)
        with self.assertRaises(TypeError):
            Detector({"typo": 1})


if __name__ == "__main__":
    unittest.main()
