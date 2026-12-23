"""Protect joint timing across opening holds, source dropout and clean handoffs."""

import unittest

from radar.challenge_rides import frames, rides
from radar.decision import DecisionEngine
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector
from tests.test_decision import play
from tests.test_opening_handoff import START, formal, ride
from tests.test_second_effort import frame


def overlapping_confirmations(other_riders, other_start, *, weak=False):
    """Give a returning power stream and intact peers independent onsets."""
    pipeline, rotation, engine = Pipeline(), RotationDetector(), DecisionEngine()
    recovery = ((540, None, None, 340, 331, 330, 327, 325) if weak
                else (540, None, None, 400, 385, 375, 367, 360))
    individual, alerts = [], []
    for t in range(1, 84):
        puller = 320 if 65 <= t < 70 else 200
        if 70 <= t < 70 + len(recovery):
            puller = recovery[t - 70]
        peers = [450 if sid in other_riders and other_start <= t <= 80 else 200
                 for sid in range(3, 7)]
        obs = frame(t, puller, *peers)
        if weak and puller is not None:
            # Cadence increases at the actual launch and remains above cruise
            # after the missing power buckets. Only measured cadence is used.
            cadence = 80 if t < 65 or t > 77 else (86 if t < 70 else 96)
            source = obs["sources"][0]
            source["counts"][1] = 1
            source["sums"][1] = cadence
        signals = pipeline.update(obs)
        evidence = rotation.update(obs, signals)
        individual.extend((t, e["source_id"], e["reasons"])
                          for e in signals["individual"] if e["type"] == "attack")
        alerts.extend((t, e) for e in engine.update(obs, signals, evidence))
    return individual, alerts


class JointIntegrity(unittest.TestCase):
    def test_opening_pair_survives_decaying_effort_and_one_second_stagger(self):
        for seed, watts_a, watts_b, cadence in ((40, 135, 140, False), (49, 240, 230, True)):
            for stagger in (0, 1):
                with self.subTest(seed=seed, cadence=cadence, stagger=stagger):
                    later = START + stagger
                    efforts = ((7, START, START + 1, watts_a, 5),
                               (7, START + 2, START + 8, watts_a - 16, 5),
                               (19, later, later + 1, watts_b, 6),
                               (19, later + 2, later + 8, watts_b - 20, 6))
                    _, alerts = ride(efforts, seed=seed, cadence=cadence)
                    self.assertEqual(formal(alerts), [(later + 2, "joint", (7, 19))])

    def test_rotation_pairs_keep_confirmed_members_and_quiet_controls(self):
        for seed in range(40, 50):
            control, positive = tuple(rides(seed, "two_off_front"))
            start = positive.moves[0].start_s
            end = max(m.end_s for m in positive.moves)
            actual = {m.source_id for m in positive.moves if m.start_s == start}
            # Seed 41 has three simultaneous movers. The established two
            # confirmations must survive. The third is allowed if recovered.
            established = {4, 6} if seed == 41 else actual
            with self.subTest(seed=seed):
                for plan in (control, positive):
                    alerts = play((row for row, _ in frames(plan)), RotationDetector())
                    confirmations = [(t, kind, set(ids)) for t, kind, ids in formal(alerts)
                                     if start <= t <= end]
                    if plan is control:
                        self.assertEqual(confirmations, [])
                    else:
                        self.assertEqual(len(confirmations), 1)
                        t, kind, sources = confirmations[0]
                        self.assertEqual((t, kind), (start + 2, "joint"))
                        self.assertLessEqual(established, sources)
                        self.assertLessEqual(sources, actual)

    def test_coincident_output_does_not_make_source_dropout_a_joint(self):
        for weak in (False, True):
            with self.subTest(weak=weak):
                v2, alerts = overlapping_confirmations((3,), 72, weak=weak)
                # Both reach V2 confirmation on tick 74. Rider 2 surged two
                # ticks before rider 3 and missed both intervening ticks.
                same_tick = {source: reasons for t, source, reasons in v2 if t == 74}
                self.assertEqual(set(same_tick), {2, 3})
                self.assertIn("dropout_recovery", same_tick[2])
                self.assertNotIn("dropout_recovery", same_tick[3])
                self.assertEqual(formal(alerts), [(74, "solo", (2,))])

    def test_clean_joint_wins_its_tie_with_an_unrelated_dropout(self):
        v2, alerts = overlapping_confirmations((3, 4), 72)
        self.assertEqual({source for t, source, _ in v2 if t == 74}, {2, 3, 4})
        self.assertEqual(formal(alerts), [(74, "joint", (3, 4))])

    def test_existing_joint_is_untouched_by_followup_source_recovery(self):
        v2, alerts = overlapping_confirmations((3, 4), 71)
        self.assertIn((74, 2), [(tick, source) for tick, source, _ in v2])
        self.assertEqual(formal(alerts), [(73, "joint", (3, 4)), (74, "solo", (2,))])
        identifiers = [e["alert_id"] for _, e in alerts if e["type"] in ("joint", "solo")]
        self.assertEqual(len(set(identifiers)), 2)
