"""End-to-end stability checks on independent seed pairs 170–179."""
from dataclasses import replace
from itertools import takewhile
import unittest

from radar.challenge_rides import Fault, SCENARIOS, frames, labels, rides
from radar.rotation import RotationDetector
from tests.test_decision import play, timeline
from tests.test_opening_handoff import formal


DEVELOPMENT_SEEDS = range(170, 180)

# Established confirmations, relative to the first pull or labelled attack.
FIRST_PULL_FALSE_POSITIVES = {
    (172, "long_turns"): {(2, 6)},
    (172, "two_off_front"): {(2, 2)},
    (177, "two_off_front"): {(2, 4)},
    (179, "short_turns"): {(2, 2)},
    (179, "two_off_front"): {(2, 7)},
}
SHORT_CONFIRMED = {
    170: (4, "solo", (5,)),
    172: (4, "solo", (7,)),
    173: (4, "solo", (6,)),
    174: (4, "solo", (4,)),
    175: (4, "solo", (5,)),
    176: (5, "solo", (5,)),
    177: (4, "solo", (3,)),
    178: (5, "solo", (7,)),
    179: (4, "solo", (5,)),
}
JOINT_CONFIRMED = {
    170: (2, "joint", (2, 3, 6)),
    171: (2, "joint", (5, 8)),
    172: (2, "joint", (2, 5)),
    173: (2, "joint", (2, 4)),
    174: (2, "solo", (5,)),
    175: (2, "joint", (3, 5)),
    176: (2, "joint", (3, 5, 6)),
    177: (3, "solo", (4,)),
    178: (2, "joint", (3, 7)),
    179: (2, "joint", (6, 7)),
}


def missing_cadence(plan, source=None):
    """Mask measured cadence for a single rider or the whole field."""
    fault = Fault("missing_cadence", 1, plan.seconds, source)
    return replace(plan, faults=[*plan.faults, fault])


def observations(plan, stop, *, stale_cadence=None):
    rows = takewhile(lambda row: row["second"] <= stop,
                     (row for row, _ in frames(plan)))
    for row in rows:
        if stale_cadence is not None:
            for source in row["observation"]["sources"]:
                if not source["counts"][1]:
                    # Deliberately stale values with zero measured buckets.
                    source["cadence_rpm"] = stale_cadence
        yield row


def replay(plan, stop, *, stale_cadence=None):
    return play(observations(plan, stop, stale_cadence=stale_cadence), RotationDetector())


def window(plan, start, stop):
    return [(second - start, kind, riders)
            for second, kind, riders in formal(replay(plan, stop)) if second >= start]


class NoCadenceGuards(unittest.TestCase):
    def test_first_pull_gains_no_false_confirmations_with_each_cadence_mask(self):
        for seed in DEVELOPMENT_SEEDS:
            for spec in SCENARIOS:
                if spec.course != "rotation":
                    continue
                control, _ = rides(seed, spec.name)
                first = control.pulls[0]
                plans = (
                    ("original", control),
                    ("all_missing", missing_cadence(control)),
                    ("opener_missing", missing_cadence(control, first.source_id)),
                )
                expected = FIRST_PULL_FALSE_POSITIVES.get((seed, spec.name), set())
                for mask, plan in plans:
                    with self.subTest(seed=seed, scenario=spec.name, mask=mask):
                        events = window(plan, first.start_s, first.end_s)
                        actual = {(delay, sid) for delay, _, riders in events for sid in riders}
                        self.assertLessEqual(actual, expected)

    def test_empty_cadence_bucket_does_not_accept_a_cached_value(self):
        for seed, scenario in ((170, "relay"), (172, "long_turns")):
            control, _ = rides(seed, scenario)
            first = control.pulls[0]
            no_cadence = missing_cadence(control, first.source_id)
            with self.subTest(seed=seed, scenario=scenario):
                expected = timeline(replay(no_cadence, first.end_s))
                stale = timeline(replay(no_cadence, first.end_s, stale_cadence=160))
                self.assertEqual(stale, expected)

    def test_short_turns_keep_known_sources_and_confirmation_seconds(self):
        quiet_baseline = {175: {(4, 7)}, 177: {(4, 2)}}
        for seed in DEVELOPMENT_SEEDS:
            control, attack = rides(seed, "short_turns")
            label = next(item for item in labels(attack) if item["attack_ids"])
            start, stop = label["start_s"], label["end_s"]
            with self.subTest(seed=seed):
                negative = {(t, sid) for t, _, riders in window(control, start, stop)
                            for sid in riders}
                self.assertLessEqual(negative, quiet_baseline.get(seed, set()))
                positive = window(attack, start, stop)
                if seed in SHORT_CONFIRMED:
                    self.assertIn(SHORT_CONFIRMED[seed], positive)
                targets = set(label["attack_ids"])
                self.assertTrue(all(set(riders) <= targets for _, _, riders in positive))

    def test_rotation_joint_preserves_known_members_at_the_same_time(self):
        for seed in DEVELOPMENT_SEEDS:
            control, attack = rides(seed, "two_off_front")
            label = next(item for item in labels(attack) if item["attack_ids"])
            start, stop = label["start_s"], label["end_s"]
            targets = set(label["attack_ids"])
            with self.subTest(seed=seed):
                self.assertEqual(window(control, start, stop), [])
                positive = window(attack, start, stop)
                second, kind, known = JOINT_CONFIRMED[seed]
                if kind == "joint":
                    self.assertIn((second, kind, known), positive)
                else:
                    # Two seeds had partial solo results. Keep the prior
                    # source/tick and allow newly recovered co-attackers.
                    self.assertTrue(any(t == second and set(known) <= set(riders)
                                        for t, _, riders in positive))
                extras = {(t, sid) for t, _, riders in positive for sid in riders
                          if sid not in targets}
                self.assertLessEqual(extras, {(9, 4)} if seed == 174 else set())
