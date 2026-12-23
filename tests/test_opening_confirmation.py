"""Power-only confirmation checks on independent opening efforts."""

from collections import deque
from dataclasses import replace
import unittest

from radar.challenge_rides import Effort, rides
from radar.decision import _Candidate, _Opening, _Peer, _opening_fade
from tests.test_no_cadence_guards import missing_cadence, window


class OpeningConfirmationTests(unittest.TestCase):
    def test_late_measured_fade_with_no_shared_rise(self):
        pending = _Opening(_Candidate(1, False), 72, 79, 200.0, 320.0)
        own = [200, 311, 323, 320, 316, 315, 305, 300, 301, 303]
        peers = {2: _Peer(power=deque(own), cadence=deque([None] * len(own)))}
        for sid in (3, 4, 5):
            peers[sid] = _Peer(power=deque([200] * len(own)))
        self.assertTrue(_opening_fade(2, peers, pending, 6))
        peers[2].cadence[1] = 88
        self.assertFalse(_opening_fade(2, peers, pending, 6))
        peers[2].cadence[1] = None
        for sid in (3, 4, 5):
            peers[sid].power = deque([200] * 6 + [180] * 4)
        self.assertFalse(_opening_fade(2, peers, pending, 6))

    def test_independent_openings_after_provisional_v2_and_paired_negatives(self):
        for seed, scenario, watts, delay in (
            (350, "two_off_front", 135, 9),
            (350, "two_off_front", 165, 9),
        ):
            with self.subTest(seed=seed, scenario=scenario, watts=watts):
                original, _ = rides(seed, scenario)
                control = missing_cadence(original)
                first = control.pulls[0]
                start, end = first.start_s, first.start_s + 11
                effort = Effort(first.source_id, start, end, watts, 0)
                sample = replace(control, pulls=control.pulls[1:], moves=[effort])
                self.assertEqual(window(sample, start, end),
                                 [(delay, "solo", (first.source_id,))])
                self.assertEqual(window(control, start, first.end_s), [])
