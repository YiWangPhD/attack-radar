"""Public-stream regressions for late gap numbers and long numbered outages."""
import unittest

from radar.attack_v2 import DetectorV2
from radar.group_attack import GroupDetector


def sample(t, seq, watts=200, follower=200, lost=0):
    rows = [dict(source_id=sid, role="peer", visible=True, power_w=p,
                 cadence_rpm=80, sums=[p, 80, -40], counts=[1, 1, 1])
            for sid, p in ((2, watts), (3, follower), (4, 200))]
    return dict(session_id=7, mode="demo", state="ok", complete=True,
                scan_ok=True, truncated=False, self_binding="confirmed",
                seq=seq % 65536, edge_tick_ms=1000*t, seq_gap=lost, sources=rows)


def gap(t, seq=None):
    return dict(session_id=7, mode="demo", state="gap", edge_tick_ms=1000*t,
                seq=None if seq is None else seq % 65536, sources=[])


def follow(markers, lag, offset=0, reported=2):
    """Two missing seconds after #64. Some markers are extra late notifications."""
    detector = GroupDetector()
    events = []
    for t in range(1, 64 + lag):
        if t == 65:
            for seq in markers:
                marker = gap(t, None if seq is None else seq+offset)
                events.extend(detector.update(marker))
        if t not in (65, 66):
            events.extend(detector.update(sample(
                t, t+offset, 400 if 61 <= t <= 63 else 200,
                400 if t >= 61+lag else 200, reported if t == 67 else 0)))
    return events


class TestGapAccounting(unittest.TestCase):
    def test_delayed_number_preserves_unmatched_slots(self):
        for offset in (0, 65535-64):
            for lag in (9, 10, 11):
                reference = follow((), lag, offset)
                self.assertEqual(len(reference), 2)
                final = reference[-1]
                expected = ("response", 1, [2], [3], lag) if lag <= 10 else ("solo", 2, [3], [], 0)
                self.assertEqual((final["type"], final["episode_id"], final["leaders"],
                                  final["responders"], final["evidence"][0]["lag_s"]), expected)
                for markers in ((None, 65), (None, None, 65), (None, None, 65, 66),
                                (None, 65, 65, 64), (65, None, 66), (None, 66, 65)):
                    for lost in (0, 2):
                        with self.subTest(offset=offset, markers=markers, lag=lag, lost=lost):
                            self.assertEqual(follow(markers, lag, offset, lost), reference)

    def test_larger_report_still_uses_full_loss(self):
        event = follow((None, 65), 9, reported=3)[-1]
        self.assertEqual((event["type"], event["evidence"][0]["lag_s"]), ("response", 10))
        self.assertEqual(follow((None, 65), 10, reported=3)[-1]["type"], "solo")


class TestNumberedOutage(unittest.TestCase):
    def check_tail(self, detector, seq, episode, lost):
        events = []
        for k in range(1, 64):
            o = sample(lost+63+k, seq+k, 400 if k > 60 else 200, lost=lost if k == 1 else 0)
            events.extend((k, e["type"], e["episode_id"]) for e in detector.update(o))
            if k < 63:
                self.assertIsNone(detector.features(2))
        self.assertEqual(events, [(62, "attack_hint", episode), (63, "attack", episode)])
        self.assertEqual(detector.features(2)["p60_n"], 60)

    def test_half_range_and_wrap_preserve_episode_counters(self):
        for count in (32766, 32767, 32768, 65537):
            with self.subTest(count=count):
                d = DetectorV2()
                for t in range(1, 64):
                    emitted = d.update(sample(t, t-64, 400 if t > 60 else 200))
                self.assertEqual(emitted[0]["episode_id"], 1)
                for j in range(count):
                    d.update(gap(64+j, j))
                self.check_tail(d, count-1, 2, count)

    def test_jump_then_old_duplicate_and_ambiguous_numbers(self):
        d = DetectorV2()
        d.update(sample(1, 1))
        d.update(gap(32768, 32768))
        for seq in (32768, 32767, 0, 1):
            self.assertEqual(d.update(gap(32768, seq)), [])
            self.assertEqual(d.update(sample(32768, seq, 500)), [])
        self.check_tail(d, 32768, 1, 32767)

    def test_anonymous_slots_do_not_invent_sequence_numbers(self):
        d = DetectorV2()
        d.update(sample(1, 1))
        d.update(gap(2, 2))
        d.update(gap(3))
        d.update(gap(4))
        # Only #2 is verified. An exact half-turn from it must still be ignored.
        self.assertEqual(d.update(sample(5, 32770)), [])
        self.check_tail(d, 2, 1, 3)

    def test_short_gap_does_not_shift_the_healthy_anchor(self):
        d = DetectorV2()
        events = []
        for t in range(1, 64):
            if t == 55:
                d.update(gap(t, t))
                d.update(sample(t, 54+32768))  # ambiguous relative to healthy #54
                continue
            events.extend(d.update(sample(t, t, 400 if t > 60 else 200, lost=int(t == 56))))
        self.assertEqual([e["type"] for e in events], ["attack_hint", "attack"])
        self.assertEqual(events[-1]["features"]["p60_n"], 59)
