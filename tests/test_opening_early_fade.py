"""Brief no-cadence surges with two measured low buckets before a rebound."""

import unittest

from tests.test_opening_handoff import PEERS, START, formal, ride


RIDER = PEERS[0]
LIGHT = (124, 121, 106, 104, 119, 118, 119, 119, 120, 120, 118, 120)
MEDIUM = (152, 149, 128, 129, 147, 149, 147, 147, 147, 145, 147, 147)
ORDINARY = (124, 121, 122, 119, 119, 118, 119, 119, 120, 120, 118, 120)
SINGLE_DIP = (124, 121, 106, 120, 119, 118, 119, 119, 120, 120, 118, 120)


def replay(profile, seed, *, group_fade=False, cadence=False, gap=None):
    efforts = tuple((RIDER, START + step, START + step, watts, 0)
                    for step, watts in enumerate(profile))
    if group_fade:
        efforts += tuple((peer, START + 2, START + 3, -19, 0)
                         for peer in PEERS if peer != RIDER)
    nominations, alerts = ride(efforts, seed=seed, cadence=cadence, gap=gap)
    return nominations, formal(alerts)


class EarlyOpeningFade(unittest.TestCase):
    def test_brief_surge_confirms_after_v2_even_with_rebound(self):
        for profile in (LIGHT, MEDIUM):
            for seed in (432, 436, 438):
                with self.subTest(seed=seed, initial_watts=profile[0]):
                    nominations, alerts = replay(profile, seed)
                    self.assertEqual(nominations, [(START + 2, RIDER)])
                    self.assertEqual(alerts, [(START + 5, "solo", (RIDER,))])

    def test_ordinary_quick_turn_and_single_dip_remain_pending(self):
        for profile in (ORDINARY, SINGLE_DIP):
            for seed in (432, 436, 438):
                with self.subTest(seed=seed, third_bucket_watts=profile[2]):
                    nominations, alerts = replay(profile, seed)
                    self.assertEqual(nominations, [(START + 2, RIDER)])
                    self.assertEqual(alerts, [])

    def test_common_fade_measured_cadence_and_gap_cannot_promote(self):
        for settings in (dict(group_fade=True), dict(cadence=True), dict(gap=START + 4)):
            with self.subTest(**settings):
                nominations, alerts = replay(LIGHT, 432, **settings)
                self.assertEqual(nominations, [(START + 2, RIDER)])
                self.assertEqual(alerts, [])
