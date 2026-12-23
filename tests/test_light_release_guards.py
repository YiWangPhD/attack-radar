"""Protect established alerts on the independent rotation plans 220–229."""
from dataclasses import replace
import unittest

from radar.challenge_rides import Effort, SCENARIOS, labels, rides
from tests.test_no_cadence_guards import missing_cadence, window


SEEDS = range(220, 230)
FIRST_PULL_ALERTS = {
    (220, "short_turns"): (2, 3),
    (221, "blind_cadence"): (2, 7),
    (224, "long_turns"): (2, 7),
    (224, "two_off_front"): (2, 8),
    (227, "relay"): (2, 3),
    (228, "broken_relay"): (2, 7),
}
MEDIUM_LATER_DELAYS = {
    (221, "blind_cadence"): 4,
    (222, "short_turns"): 5,
    (224, "blind_cadence"): 5,
    (224, "long_turns"): 4,
    (224, "two_off_front"): 4,
    (226, "long_turns"): 5,
    (227, "relay"): 6,
    (228, "broken_relay"): 5,
}
SHORT_CONFIRMED = {
    220: (5, (5,)), 221: (4, (5,)), 222: (5, (4,)), 223: (4, (8,)),
    224: (4, (2,)), 225: (4, (4,)), 226: (4, (3,)), 227: (4, (5,)),
    228: (4, (5,)), 229: (4, (2,)),
}
JOINT_CONFIRMED = {
    220: (3, (5,)), 221: (2, (4, 6)), 222: (2, (5, 6, 7)), 223: (2, (5, 7)),
    224: (2, (6, 8)), 225: (2, (2, 3, 4)), 226: (2, (4, 6)), 227: (2, (2, 3, 6)),
    228: (2, (2, 3)), 229: (2, (2, 7)),
}


def rotation_controls():
    for seed in SEEDS:
        for spec in SCENARIOS:
            if spec.course == "rotation":
                control, _ = rides(seed, spec.name)
                yield seed, spec.name, control


class LightReleaseGuards(unittest.TestCase):
    def test_no_new_first_pull_false_alarms_with_or_without_measured_cadence(self):
        for seed, scenario, control in rotation_controls():
            first = control.pulls[0]
            expected = FIRST_PULL_ALERTS.get((seed, scenario))
            for mask, plan in (
                ("original", control),
                ("field_missing", missing_cadence(control)),
                ("opener_missing", missing_cadence(control, first.source_id)),
            ):
                with self.subTest(seed=seed, scenario=scenario, mask=mask):
                    baseline = expected
                    if (seed, scenario, mask) == (228, "short_turns", "original"):
                        baseline = (2, 4)
                    permitted = {baseline} if baseline is not None else set()
                    events = window(plan, first.start_s, first.end_s)
                    actual = {(delay, sid) for delay, _, riders in events for sid in riders}
                    self.assertLessEqual(actual, permitted)

    def test_measured_power_keeps_medium_opening_confirmations_without_cadence(self):
        for seed, scenario, control in rotation_controls():
            first = control.pulls[0]
            masked = missing_cadence(control)
            end = min(first.start_s + 11, control.pulls[-1].end_s)
            attack = Effort(first.source_id, first.start_s, end, 135, 0)
            plan = replace(masked, pulls=control.pulls[1:], moves=[attack])
            with self.subTest(seed=seed, scenario=scenario):
                delay = MEDIUM_LATER_DELAYS.get((seed, scenario), 2)
                self.assertEqual(window(plan, attack.start_s, attack.end_s),
                                 [(delay, "solo", (first.source_id,))])

    def assert_rotation_retained(self, scenario, baseline):
        for seed in SEEDS:
            control, attack = rides(seed, scenario)
            label = next(item for item in labels(attack) if item["attack_ids"])
            start, end = label["start_s"], label["end_s"]
            targets = set(label["attack_ids"])
            delay, known = baseline[seed]
            with self.subTest(seed=seed, scenario=scenario):
                self.assertEqual(window(control, start, end), [])
                events = window(attack, start, end)
                self.assertTrue(any(t == delay and set(known) <= set(riders)
                                    for t, _, riders in events))
                for _, kind, riders in events:
                    self.assertLessEqual(set(riders), targets)
                    self.assertEqual(kind, "joint" if len(riders) > 1 else "solo")

    def test_short_turn_packet_loss_retains_recovered_riders_and_seconds(self):
        self.assert_rotation_retained("short_turns", SHORT_CONFIRMED)

    def test_joint_rotation_retains_members_and_confirmation_seconds(self):
        self.assert_rotation_retained("two_off_front", JOINT_CONFIRMED)
