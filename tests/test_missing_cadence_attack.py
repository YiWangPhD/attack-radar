"""First efforts with measured power and unavailable cadence."""

from collections import deque
from dataclasses import replace
from itertools import islice
import unittest

from radar.challenge_rides import Effort, Fault, frames, rides
from radar.decision import DecisionEngine, _Candidate, _Opening, _Peer, _opening_fade
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector


def replay(plan, effort):
    pipeline, rotation, decision = Pipeline(), RotationDetector(), DecisionEngine()
    notices = []
    for row, _ in islice(frames(plan), effort.end_s):
        observation = row["observation"]
        signals = pipeline.update(observation)
        state = rotation.update(observation, signals)
        for notice in decision.update(observation, signals, state):
            if (row["second"] >= effort.start_s
                    and effort.source_id in notice["source_ids"]):
                notices.append((row["second"] - effort.start_s, notice["type"]))
    return notices


class MissingCadenceOpening(unittest.TestCase):
    def test_generated_first_efforts_confirm_on_later_power_contrast(self):
        control, _ = rides(179, "two_off_front")
        opener = control.pulls[0]
        control = replace(control, faults=[*control.faults,
                                            Fault("missing_cadence", 1, control.seconds)])
        # The ordinary arm already has an early false positive. Require its
        # precise time to stay unchanged as the two paired true arms recover.
        self.assertEqual(replay(control, opener), [(2, "solo")])
        for watts in (106, 135):
            with self.subTest(watts=watts):
                move = Effort(opener.source_id, opener.start_s, opener.start_s + 11,
                              watts, 0)
                effort = replace(control, pulls=control.pulls[1:], moves=[move])
                self.assertEqual(
                    [item for item in replay(effort, move) if item[1] != "cancel"],
                    [(1, "hint"), (6, "solo")],
                )

    def evidence(self, own=None, gains=(17, 15, 16, 19), cadence=None, broken=False):
        pending = _Opening(_Candidate(1, False), 72, 79, 200.0, 320.0)
        own = own if own is not None else [200, 324, 320, 318, 322, 319, 319, 321]
        cadence = cadence if cadence is not None else [None] * len(own)
        peers = {7: _Peer(power=deque(own), cadence=deque(cadence))}
        for index, gain in enumerate(gains):
            power = [200] * 5 + [200 + gain] * 3
            if broken and index < 2:
                power[4] = None
            peers[10 + index] = _Peer(power=deque(power))
        return _opening_fade(7, peers, pending, 4)

    def test_relative_fade_uses_same_three_or_more_measured_peers(self):
        self.assertTrue(self.evidence())
        self.assertFalse(self.evidence(gains=(17, 15)))
        self.assertFalse(self.evidence(broken=True))

    def test_single_chaser_or_pack_sprint_does_not_corroborate(self):
        self.assertFalse(self.evidence(gains=(20, 0, 0, 0)))
        self.assertFalse(self.evidence(gains=(50, 46, 48, 52)))
        self.assertFalse(self.evidence(own=[200, 324, 320, 318, 325, 336, 336, 337]))

    def test_small_bucket_phase_shift_does_not_hide_launch(self):
        self.assertTrue(self.evidence(own=[200, 318, 323, 320, 322, 319, 319, 321]))

    def test_ramped_ordinary_pull_does_not_gain_a_confirmation(self):
        # The first effort grows into the plateau, even though the group
        # subsequently rises and the last three rider buckets are stable.
        self.assertFalse(self.evidence(own=[200, 317, 320, 322, 321, 317, 317, 319]))

    def test_existing_cadence_still_uses_the_existing_path(self):
        self.assertFalse(self.evidence(cadence=[None, 85, None, None, None, None, None, None]))
