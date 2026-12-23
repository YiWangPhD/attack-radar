"""Independent end-to-end controls for a burst at the start of a pull."""

import unittest

from tests.test_opening_handoff import HANDOFF, START, formal, ride


class OpeningLaunch(unittest.TestCase):
    def test_two_high_buckets_corroborate_a_modest_opening_burst(self):
        # None of the later buckets falls far enough below the middle of
        # the V2 confirmation window to satisfy the old provisional rule.
        efforts = ((7, START, START, 124, 0),
                   (7, START + 1, START + 1, 111, 0),
                   (7, START + 2, START + 2, 106, 0),
                   (7, START + 3, START + 10, 110, 0))
        for cadence in (True, False):
            with self.subTest(cadence=cadence):
                candidates, alerts = ride(efforts, seed=44, cadence=cadence)
                self.assertIn((START + 2, 7), candidates)
                self.assertEqual(formal(alerts), [(START + 2, "solo", (7,))])

    def test_ordinary_ramp_then_handoff_has_no_opening_burst(self):
        efforts = ((7, START, START, 105, 4),
                   (7, START + 1, HANDOFF - 1, 120, 4),
                   (19, HANDOFF, HANDOFF + 7, 118, 4))
        candidates, alerts = ride(efforts, seed=47, cadence=False)
        self.assertIn((START + 2, 7), candidates)
        self.assertEqual(formal(alerts), [])

    def test_single_low_bucket_after_peak_cannot_confirm_opening_burst(self):
        efforts = ((7, START, START, 120, 3),
                   (7, START + 1, START + 1, 105, 3),
                   (7, START + 2, HANDOFF - 1, 119, 3),
                   (19, HANDOFF, HANDOFF + 7, 118, 3))
        candidates, alerts = ride(efforts, seed=43)
        self.assertIn((START + 2, 7), candidates)
        self.assertEqual(formal(alerts), [])
