"""Public pipeline guards on new independent paired observations."""

import unittest

from radar.challenge_rides import SCENARIOS, frames, rides
from radar.decision import DecisionEngine
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector
from tests.test_decision import play
from tests.test_opening_handoff import formal
from tests.test_second_effort import frame


def concurrent_efforts(*, full_link_gap=False):
    """Place the recovery and an independent two-rider effort at the same report tick."""
    pipeline, rotation, decision = Pipeline(), RotationDetector(), DecisionEngine()
    source_effort = {
        91: (315, 85), 92: (315, 85), 93: (315, 85), 94: (500, 112),
        95: (None, None), 96: (None, None), 97: (339, 100), 98: (337, 100),
    }
    v2, alerts = [], []
    for t in range(1, 101):
        # Earlier higher power inflates the long mean. Thirteen stable local
        # slots provide a sustained cruise reference before the rider pulls.
        cruise_power = 275 if t <= 73 else 225
        power, cadence = source_effort.get(t, (cruise_power, 80))
        joint_power = 450 if t >= 96 else 200
        obs = frame(t, power, joint_power, joint_power, 200, 200,
                    seq_gap=int(full_link_gap and t == 96))
        if full_link_gap and t == 95:
            obs.update(state="gap", complete=False, scan_ok=False, sources=[])
        elif cadence is not None:
            obs["sources"][0]["counts"][1] = 1
            obs["sources"][0]["sums"][1] = cadence
        signals = pipeline.update(obs)
        evidence = rotation.update(obs, signals)
        v2.extend((t, e["source_id"], e["reasons"]) for e in signals["individual"]
                  if e["type"] == "attack")
        alerts.extend((t, e) for e in decision.update(obs, signals, evidence))
    return v2, formal(alerts)


class ReviewRound(unittest.TestCase):
    def test_rotation_openers_do_not_gain_false_confirmations(self):
        # Record the established exceptions by public seed, without allowing a
        # new rider or tick to enter the false-positive set.
        baseline_offsets = {
            (73, "long_turns"): {2},
            (73, "two_off_front"): {2},
            (73, "blind_cadence"): {8},
            (73, "broken_relay"): {2},
            (75, "broken_relay"): {2},
            (76, "broken_relay"): {2},
        }
        for seed in range(70, 80):
            for scenario in SCENARIOS:
                if scenario.course != "rotation":
                    continue
                control, _ = rides(seed, scenario.name)
                first = control.pulls[0]
                rows = (row for row, _ in frames(control) if row["second"] <= first.end_s)
                with self.subTest(seed=seed, scenario=scenario.name):
                    alerts = formal(play(rows, RotationDetector()))
                    offsets = {t - first.start_s for t, _, members in alerts
                               if first.start_s <= t and first.source_id in members}
                    self.assertLessEqual(offsets, baseline_offsets.get((seed, scenario.name), set()))

    def test_joint_rotation_keeps_members_and_timing(self):
        # These three positive arms have useful partial baselines. Maintain
        # their existing confirmations and allow additional true targets.
        partial_baseline = {72: {5}, 73: set(), 76: {2, 5}}
        for seed in range(70, 80):
            control, positive = rides(seed, "two_off_front")
            onset = min(move.start_s for move in positive.moves)
            end = max(move.end_s for move in positive.moves)
            targets = {move.source_id for move in positive.moves if move.start_s == onset}
            retained = partial_baseline.get(seed, targets)
            for plan in (control, positive):
                with self.subTest(seed=seed, positive=bool(plan.moves)):
                    alerts = formal(play((row for row, _ in frames(plan)), RotationDetector()))
                    scored = [(t, kind, set(ids)) for t, kind, ids in alerts if onset <= t <= end]
                    if plan is control:
                        self.assertEqual(scored, [])
                        continue
                    self.assertLessEqual(len(scored), 1)
                    if retained:
                        self.assertTrue(scored)
                    if scored:
                        second, kind, members = scored[0]
                        self.assertLessEqual(retained, members)
                        self.assertLessEqual(members, targets)
                        self.assertEqual(kind, "joint" if len(members) > 1 else "solo")
                        if retained:
                            self.assertEqual(second, onset + 2)

    def test_recovered_source_cannot_join_unrelated_intact_pair(self):
        v2, alerts = concurrent_efforts()
        same_tick = {source: reasons for t, source, reasons in v2 if t == 98}
        self.assertEqual(set(same_tick), {2, 3, 4})
        self.assertIn("dropout_recovery", same_tick[2])
        self.assertEqual(alerts, [(98, "joint", (3, 4))])

    def test_full_link_gap_blocks_recovery_without_blocking_pair(self):
        v2, alerts = concurrent_efforts(full_link_gap=True)
        self.assertEqual({(t, source) for t, source, _ in v2}, {(98, 3), (98, 4)})
        self.assertEqual(alerts, [(98, "joint", (3, 4))])
