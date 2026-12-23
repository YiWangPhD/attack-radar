"""Checks for isolated, no-cadence openings with a measured prolonged fade."""
from collections import deque
from dataclasses import replace
from itertools import islice
import unittest

from radar.challenge_rides import Effort, Fault, frames, rides
from radar.decision import (
    DecisionEngine, _Candidate, _Opening, _Peer, _opening_trend, _opening_trend_active,
)
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector


def replay_case(plan, source, onset, end):
    pipeline, decision, rotation = Pipeline(), DecisionEngine(), RotationDetector()
    candidates, alerts = [], []
    for row, _ in islice(frames(plan), end):
        obs = row['observation']
        signals = pipeline.update(obs)
        evidence = rotation.update(obs, signals)
        results = decision.update(obs, signals, evidence)
        if row['second'] < onset:
            continue
        delay = row['second'] - onset
        candidates.extend(delay for event in signals['individual']
                          if event['type'] == 'attack' and event['source_id'] == source)
        alerts.extend(delay for event in results
                      if event['type'] in ('solo', 'joint') and source in event['source_ids'])
    return candidates, alerts


class LateOpeningTrendTests(unittest.TestCase):
    def test_recover_light_after_its_sustained_gain_reaches_below_old_floor(self):
        control, _ = rides(421, 'two_off_front')
        control = replace(control, faults=[*control.faults,
                          Fault('missing_cadence', 1, control.seconds)])
        first = control.pulls[0]
        opening = Effort(first.source_id, first.start_s, first.start_s + 11, 106, 0)
        attack = replace(control, pulls=control.pulls[1:], moves=[opening])
        self.assertEqual(replay_case(attack, opening.source_id, opening.start_s, opening.end_s),
                         ([2], [8]))
        self.assertEqual(replay_case(control, first.source_id, first.start_s, first.end_s)[1], [])

    def test_trend_discounts_shared_slowdown_and_requires_same_three_measured_peers(self):
        elapsed = 8
        own = [210, 329, 328, 327, 321, 320, 320, 316, 308, 307, 300, 296]
        pending = _Opening(_Candidate(1, False), 2, 9, 210, 328)
        wearer = _Peer(power=deque(own), cadence=deque([None] * len(own)))
        peers = {1: wearer, **{sid: _Peer(power=deque([210] * len(own))) for sid in (2, 3, 4)}}
        self.assertTrue(_opening_trend_active(wearer, pending, elapsed))
        self.assertTrue(_opening_trend(1, peers, pending, elapsed))
        common = [210, 210, 210, 210, 202, 202, 202, 198, 192, 191, 183, 179]
        for sid in (2, 3, 4):
            peers[sid].power = deque(common)
        self.assertFalse(_opening_trend(1, peers, pending, elapsed))
        peers[2].power = deque([210] * len(own))
        peers[3].power = deque([210] * len(own))
        peers[4].power[7] = None
        self.assertFalse(_opening_trend(1, peers, pending, elapsed))

    def test_extension_requires_the_first_bucket_to_reach_the_opening_peak(self):
        pending = _Opening(_Candidate(1, False), 2, 9, 210, 328)
        samples = [210, 327, 329, 328, 321, 320, 320, 316, 308, 307, 300, 296]
        peer = _Peer(power=deque(samples[:-1]), cadence=deque([None] * (len(samples) - 1)))
        self.assertTrue(_opening_trend_active(peer, pending, 7))
        peer.power.append(samples[-1])
        peer.cadence.append(None)
        self.assertFalse(_opening_trend_active(peer, pending, 8))
        peer.power[1] = 329
        self.assertTrue(_opening_trend_active(peer, pending, 8))

    def test_a_gap_or_a_real_cadence_bucket_disables_extended_hold(self):
        elapsed = 8
        own = [210, 329, 328, 327, 321, 320, 320, 316, 308, 307, 300, 296]
        pending = _Opening(_Candidate(1, False), 2, 9, 210, 328)
        peer = _Peer(power=deque(own), cadence=deque([None] * len(own)))
        for field, update in (('power', None), ('cadence', 89)):
            with self.subTest(field=field):
                values = getattr(peer, field)
                before = values[5]
                values[5] = update
                self.assertFalse(_opening_trend_active(peer, pending, elapsed))
                values[5] = before


if __name__ == '__main__':
    unittest.main()
