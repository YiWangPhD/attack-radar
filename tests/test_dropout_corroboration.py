"""Independent source-only dropout controls using measured buckets."""

import unittest

from radar.attack_v2 import DetectorV2
from radar.challenge_rides import frames, rides


# Controlled attenuation of the post-gap power for each same-seed pair.
# Each value lies below the full jump over its 60-second mean.
RECOVERED_POWER = {70: 226, 71: 233, 74: 303, 76: 244, 77: 264}


def _observations(seed, arm, disturbance=None):
    quiet, attack = rides(seed, "short_turns")
    effort = attack.moves[0]
    rider = effort.source_id
    onset = effort.start_s
    ride = attack if arm == "attack" else quiet
    for row, _ in frames(ride):
        second = row["second"]
        if second > onset + 4:
            break
        observation = row["observation"]
        source = next(s for s in observation["sources"] if s["source_id"] == rider)
        if onset + 3 <= second <= onset + 4:
            # Keep the original sampling mask, including all missing readings.
            source["sums"][0] = source["counts"][0] * RECOVERED_POWER[seed]
        if disturbance == "unstable" and onset - 20 <= second < onset - 7:
            # Same time window and cadence, but it is a variable ramp set
            # and supplies no sustained cruise observation.
            change = 37 if second % 2 else -37
            source["sums"][0] += source["counts"][0] * change
        if disturbance == "cached_cadence" and second >= onset - 2:
            source["cadence_rpm"] = 180
            source["counts"][1] = 0
            source["sums"][1] = 0
        if disturbance == "full_gap" and second == onset + 1:
            observation.update(state="gap", complete=False, scan_ok=False, sources=[])
        if disturbance == "second_bucket_missing" and second == onset + 4:
            source["counts"][0] = 0
            source["sums"][0] = 0
        if disturbance == "source_only":
            observation["sources"] = [source]
        yield second - onset, rider, observation


def _recovery(seed, arm="attack", disturbance=None, *, enable_hints=True):
    detector = DetectorV2({"enable_hints": enable_hints})
    result = []
    for time, rider, observation in _observations(seed, arm, disturbance):
        result.extend((time, alert["type"], alert["episode_id"])
                      for alert in detector.update(observation)
                      if alert["source_id"] == rider and "dropout_recovery" in alert["reasons"])
    return result


class DropoutCruiseCorroboration(unittest.TestCase):
    def test_source_loss_with_steady_cruise_recovers_in_five_pairs(self):
        for seed in RECOVERED_POWER:
            with self.subTest(seed=seed):
                attack = _recovery(seed)
                stages = [(second, stage) for second, stage, _ in attack]
                self.assertEqual(stages, [(3, "attack_hint"), (4, "attack")])
                self.assertEqual(attack[0][2], attack[1][2])
                self.assertEqual(_recovery(seed, "quiet"), [])

    def test_variability_in_pre_pull_power_cannot_justify_lower_reference(self):
        self.assertEqual(_recovery(70, disturbance="unstable"), [])

    def test_cached_cadence_and_full_link_loss_cannot_corroborate(self):
        for disturbance in ("cached_cadence", "full_gap"):
            with self.subTest(disturbance=disturbance):
                self.assertEqual(_recovery(70, disturbance=disturbance), [])

    def test_requires_three_independent_measured_power_buckets(self):
        result = _recovery(70, disturbance="second_bucket_missing")
        self.assertEqual([(second, stage) for second, stage, _ in result],
                         [(3, "attack_hint")])

    def test_weak_recovery_is_source_local_and_hint_independent(self):
        self.assertEqual(_recovery(70, disturbance="source_only"), _recovery(70))
        result = _recovery(70, enable_hints=False)
        self.assertEqual([(second, stage) for second, stage, _ in result], [(4, "attack")])
