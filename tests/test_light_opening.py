"""Pressure checks for a partially observed lead bucket without cadence."""

from collections import deque
from dataclasses import replace
from itertools import islice
import unittest

from radar.challenge_rides import Effort, Fault, frames, rides
from radar.decision import DecisionEngine, _Candidate, _Opening, _Peer, _opening_fade
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector


def _opening_notices(plan, effort, first_power_bias):
    pipeline = Pipeline()
    rotation = RotationDetector()
    decision = DecisionEngine()
    notices = []
    for row, _ in islice(frames(plan), effort.end_s):
        obs = row["observation"]
        second = row["second"]
        if second == effort.start_s:
            for source in obs["sources"]:
                if source["source_id"] == effort.source_id and source["counts"][0]:
                    source["sums"][0] += source["counts"][0] * first_power_bias
                    source["power_w"] += first_power_bias
        signals = pipeline.update(obs)
        state = rotation.update(obs, signals)
        notices.extend(
            (second - effort.start_s, alert["type"])
            for alert in decision.update(obs, signals, state)
            if second >= effort.start_s and effort.source_id in alert["source_ids"]
        )
    return [(delay, kind) for delay, kind in notices if kind != "cancel"]


def _fade(own, peer_power, cadence=None):
    pending = _Opening(_Candidate(1, False), 72, 79, 200.0, 320.0)
    rider = _Peer(power=deque(own), cadence=deque(cadence or [None] * len(own)))
    peers = {7: rider}
    for sid, power in enumerate(peer_power, 10):
        peers[sid] = _Peer(power=deque(power))
    return _opening_fade(7, peers, pending, len(own) - 4)


class LightOpeningTests(unittest.TestCase):
    def test_partial_first_bucket_confirms_with_measured_peer_context(self):
        for seed, scenario, expected in (
            (220, "long_turns", 8),
            (220, "broken_relay", 7),
            (221, "broken_relay", 9),
            (228, "long_turns", 9),
        ):
            with self.subTest(seed=seed, scenario=scenario):
                control, _ = rides(seed, scenario)
                opener = control.pulls[0]
                control = replace(control, faults=[
                    *control.faults, Fault("missing_cadence", 1, control.seconds),
                ])
                effort = Effort(opener.source_id, opener.start_s, opener.start_s + 11, 106, 0)
                attack = replace(control, moves=[effort], pulls=control.pulls[1:])
                # The first measured average includes part of the preceding
                # cruise. The ordinary arm's first bucket reaches its plateau
                # immediately, making it a stronger negative than a slow ramp.
                self.assertEqual(_opening_notices(attack, effort, -15),
                                 [(1, "hint"), (expected, "solo")])
                open_bias = round(.17 * opener.watts)
                ordinary = _opening_notices(control, opener, open_bias)
                self.assertTrue(all(kind == "hint" for _, kind in ordinary))

    def test_persists_across_two_neighboring_windows(self):
        peer = [200] * 5 + [217] * 4
        sustained = [200, 311, 323, 320, 318, 316, 317, 315, 316]
        isolated_fade = [200, 311, 323, 320, 319, 320, 318, 313, 312]
        self.assertTrue(_fade(sustained, [peer] * 4))
        self.assertFalse(_fade(isolated_fade, [peer] * 4))
        # This peer rise only reaches the last three-bucket window.
        last_window_only = [200] * 7 + [217] * 2
        self.assertFalse(_fade(sustained, [last_window_only] * 4))

    def test_rejects_a_progressive_opening_and_a_quick_turn_without_fade(self):
        peer = [200] * 5 + [217] * 4
        for power in ([200, 306, 313, 320, 319, 311, 310, 313, 312],
                      [200, 311, 323, 320, 318, 319, 320, 322, 324]):
            with self.subTest(power=power):
                self.assertFalse(_fade(power, [peer] * 4))

    def test_requires_same_measured_peers_and_unavailable_cadence(self):
        peer = [200] * 5 + [217] * 4
        missing = [200, 200, 200, 200, None] + [217] * 4
        own = [200, 311, 323, 320, 318, 316, 317, 315, 316]
        self.assertFalse(_fade(own, [peer, peer, missing, missing]))
        self.assertFalse(_fade(own, [peer] * 4,
                               cadence=[None, 86, None, None, None, None, None, None, None]))
