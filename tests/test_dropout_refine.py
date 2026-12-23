"""Calibrated packet-loss contrasts made from development seeds 40–49."""

import unittest

from radar.attack_v2 import DetectorV2
from radar.challenge_rides import frames, rides


def _source(obs, source_id):
    return next(row for row in obs["sources"] if row["source_id"] == source_id)


def _bucket(source, index):
    count = source["counts"][index]
    return source["sums"][index] / count if count else None


def _measure(source, channel, value):
    """Change the packet average and keep the original packet count."""
    count = source["counts"][channel]
    if count:
        source["sums"][channel] = count * value


def _empty(source, channel):
    source["counts"][channel] = 0
    source["sums"][channel] = 0


def _replay(seed, case, *, projected=False, enable_hints=True):
    control, attack = rides(seed, "short_turns")
    onset = attack.moves[0].start_s
    rider = attack.moves[0].source_id
    detector = DetectorV2({"enable_hints": enable_hints})
    records, prior, prior_cadence = [], [], []
    original_attack = case != "control"
    for row, _ in frames(attack if original_attack else control):
        t, obs = row["second"], row["observation"]
        if t > onset + 6:
            break
        src = _source(obs, rider)
        if t in (onset - 2, onset - 1):
            prior.append(_bucket(src, 0))
            prior_cadence.append(_bucket(src, 1))
        if original_attack and onset + 3 <= t <= onset + 4:
            if case != "strong_power":
                # Keep a low, measured surplus over the previous turn.
                # The ratios are small relative to the original observed jump.
                power = max(prior)
                _measure(src, 0, power + max(8, .027 * power))
            if case == "spike":
                _measure(src, 0, max(prior))
            if case == "two_measurements" and t == onset + 4:
                _empty(src, 0)
        if t >= onset - 2 and case in ("no_cadence", "strong_power"):
            # Cached cadence must not count as a measurement.
            src["cadence_rpm"] = 145
            _empty(src, 1)
        if t == onset and case == "flat_cadence":
            _measure(src, 1, max(prior_cadence))
        if onset + 3 <= t <= onset + 4 and case == "cadence_back_to_cruise":
            _measure(src, 1, 78)
        if case == "global_gap" and t == onset + 1:
            obs.update(state="gap", complete=False, scan_ok=False, sources=[])
        elif projected:
            obs["sources"] = [src]
        events = detector.update(obs)
        for event in events:
            if event["source_id"] == rider and "dropout_recovery" in event["reasons"]:
                records.append((t - onset, event["type"], event["episode_id"]))
    return records


class DropoutRefinementTests(unittest.TestCase):
    def test_weak_recovery_with_cadence_and_matched_ordinary_turn(self):
        # These development seeds get a clean new leader before the first
        # recovery bucket. Only the attack retains a high start and elevated rpm.
        for seed in (40, 42, 44, 47, 49):
            with self.subTest(seed=seed):
                events = _replay(seed, "weak")
                self.assertEqual([(t, kind) for t, kind, _ in events],
                                 [(3, "attack_hint"), (4, "attack")])
                self.assertEqual(events[0][2], events[1][2])
                self.assertEqual(_replay(seed, "control"), [])

    def test_missing_or_cached_cadence_cannot_promote_weak_recovery(self):
        self.assertEqual(_replay(40, "no_cadence"), [])

    def test_weak_recovery_requires_cadence_at_both_ends_of_the_gap(self):
        for case in ("flat_cadence", "cadence_back_to_cruise"):
            with self.subTest(case=case):
                self.assertEqual(_replay(40, case), [])

    def test_strong_power_recovery_does_not_require_cadence(self):
        events = _replay(40, "strong_power")
        self.assertEqual([(t, kind) for t, kind, _ in events],
                         [(3, "attack_hint"), (4, "attack")])

    def test_an_isolated_power_spike_cannot_confirm_against_previous_plateau(self):
        self.assertEqual(_replay(42, "spike"), [])

    def test_cadence_does_not_override_the_cruise_power_floor(self):
        self.assertEqual(_replay(46, "weak"), [])

    def test_two_measured_attack_buckets_can_only_issue_hint(self):
        events = _replay(42, "two_measurements")
        self.assertEqual([(t, kind) for t, kind, _ in events], [(3, "attack_hint")])

    def test_full_link_interrupt_cannot_be_used_as_source_dropout(self):
        self.assertEqual(_replay(40, "global_gap"), [])

    def test_weak_recovery_uses_only_the_same_rider_history(self):
        self.assertEqual(_replay(42, "weak", projected=True), _replay(42, "weak"))

    def test_weak_recovery_confirms_even_with_hints_disabled(self):
        events = _replay(40, "weak", enable_hints=False)
        self.assertEqual([(t, kind) for t, kind, _ in events], [(4, "attack")])
