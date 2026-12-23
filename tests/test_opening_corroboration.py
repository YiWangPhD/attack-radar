"""Check evidence for a held opening effort against matched pulls and gaps."""

from collections import deque
import unittest

from radar.decision import _Candidate, _Opening, _Peer, _opening_fade
from tests.test_opening_handoff import HANDOFF, START, formal, ride


def _effort(watts):
    buckets = [(7, START + i, START + i, w, 4) for i, w in enumerate(watts)]
    buckets.append((7, START + len(watts), HANDOFF - 1, watts[-1], 4))
    buckets.append((19, HANDOFF, HANDOFF + 7, 115, 4))
    return buckets


class OpeningCorroboration(unittest.TestCase):
    def test_sustained_small_fade_confirms_a_sharp_launch_without_cadence(self):
        positive = _effort([120, 122, 109, 108, 109, 107])
        ordinary = _effort([105, 125, 123, 108, 109, 107])
        for variant, expected in ((positive, [(START + 5, "solo", (7,))]), (ordinary, [])):
            with self.subTest(confirmed=bool(expected)):
                v2, alerts = ride(variant, seed=70, cadence=False)
                self.assertIn((START + 2, 7), v2)
                self.assertEqual(formal(alerts), expected)

    def test_a_frame_gap_cancels_the_held_launch(self):
        v2, alerts = ride(_effort([120, 122, 109, 108, 109, 107]),
                          seed=70, cadence=False, gap=START + 3)
        self.assertIn((START + 2, 7), v2)
        self.assertEqual(formal(alerts), [])

    def test_cohort_fade_and_incomplete_peer_history_cannot_corroborate(self):
        pending = _Opening(_Candidate(1, False), 72, 79, 200.0, 320.0)
        own = [200, 320, 320, 310, 309, 306, 305]
        stage = [200] * len(own)
        drifting = [200, 200, 200, 200, 188, 187, 185]
        with_a_missing_bucket = [200, 200, None, 200, 200, 200, 200]
        for peer_b, peer_c, expected in (
            (stage, stage, True),
            (drifting, drifting, False),
            (stage, with_a_missing_bucket, False),
            (stage, [200, 200, 200], False),
        ):
            with self.subTest(expected=expected, tail=peer_c):
                peers = {sid: _Peer(power=deque(samples, maxlen=48))
                         for sid, samples in ((7, own), (19, peer_b), (43, peer_c))}
                self.assertEqual(_opening_fade(7, peers, pending, 3), expected)

    def test_one_low_late_bucket_is_not_a_sustained_fade(self):
        pending = _Opening(_Candidate(1, False), 72, 79, 200.0, 320.0)
        own = [200, 320, 320, 310, 304, 319, 321]
        peers = {sid: _Peer(power=deque(own if sid == 7 else [200] * len(own), maxlen=48))
                 for sid in (7, 19, 43)}
        self.assertFalse(_opening_fade(7, peers, pending, 3))
