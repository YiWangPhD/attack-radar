"""Paired synthetic opening pulls through V2, RotationDetector, and DecisionEngine."""

import random
import unittest

from radar.decision import DecisionEngine
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector


PEERS = (7, 19, 43, 67, 101)
START = 71
HANDOFF = START + 8


def ride(efforts, *, seed, cadence=True, gap=None, pass_rotation=True):
    """Efforts are inclusive (rider, start, stop, additional watts, additional rpm)."""
    noise = random.Random(seed)
    pipe, rotation, engine = Pipeline(), RotationDetector(), DecisionEngine()
    v2_confirmations, alerts = [], []
    for second in range(1, START + 29):
        rows = []
        for rider in PEERS:
            watts = 200 + noise.randint(-3, 3)
            rpm = 84 + noise.randint(-1, 1)
            for source, start, stop, watts_delta, rpm_delta in efforts:
                if rider == source and start <= second <= stop:
                    watts += watts_delta
                    rpm += rpm_delta
            rows.append(dict(source_id=rider, role="peer", visible=True,
                             counts=[2, 2 if cadence else 0, 2],
                             sums=[watts * 2, rpm * 2 if cadence else 0, -104],
                             power_w=watts, cadence_rpm=rpm if cadence else None))
        obs = dict(session_id=23, mode="demo", state="ok", seq=second,
                   edge_tick_ms=second * 1000, seq_gap=int(gap == second - 1),
                   complete=True, scan_ok=True, truncated=False, self_binding="confirmed",
                   aligned=True, sources=rows,
                   self=dict(power_w=200, cadence_rpm=84 if cadence else None,
                             edge_ms=second * 1000, timer_state="running"))
        if second == gap:
            obs.update(state="gap", seq=None, complete=False, scan_ok=False, sources=[])
        signals = pipe.update(obs)
        v2_confirmations.extend((second, event["source_id"])
                                for event in signals["individual"]
                                if event["type"] == "attack")
        evidence = rotation.update(obs, signals) if pass_rotation else None
        alerts.extend((second, a) for a in engine.update(obs, signals, evidence))
    return v2_confirmations, alerts


def formal(alerts):
    return [(second, a["type"], tuple(a["source_ids"])) for second, a in alerts
            if a["type"] in ("solo", "joint")]


class OpeningHandoff(unittest.TestCase):
    def test_first_ordinary_turn_then_clean_handoff(self):
        efforts = ((7, START, HANDOFF - 1, 115, 5),
                   (19, HANDOFF, HANDOFF + 7, 115, 5),
                   (43, HANDOFF + 8, HANDOFF + 15, 115, 5))
        for seed, cadence in ((31, True), (73, False)):
            with self.subTest(seed=seed, cadence=cadence):
                v2, alerts = ride(efforts, seed=seed, cadence=cadence)
                # Check that V2 really would have supplied the opening attack.
                self.assertIn((START + 2, 7), v2)
                self.assertTrue(any(
                    t < HANDOFF and a["type"] == "hint" and a["source_ids"] == [7]
                    for t, a in alerts
                ), alerts)
                self.assertEqual(formal(alerts), [])

    def test_clear_solo_attack_at_opening_still_confirms(self):
        _, alerts = ride(((7, START, START + 7, 240, 18),), seed=41)
        self.assertEqual(formal(alerts), [(START + 2, "solo", (7,))])

    def test_synchronous_joint_attack_at_opening_still_confirms(self):
        efforts = ((7, START, START + 7, 240, 16),
                   (19, START, START + 7, 230, 18))
        _, alerts = ride(efforts, seed=53)
        self.assertEqual(formal(alerts), [(START + 2, "joint", (7, 19))])

    def test_synchronous_moderate_pair_at_opening_is_preserved(self):
        efforts = ((7, START, START + 7, 135, 5),
                   (19, START, START + 7, 140, 6))
        _, alerts = ride(efforts, seed=57)
        confirmations = formal(alerts)
        self.assertEqual([(typ, ids) for _, typ, ids in confirmations], [("joint", (7, 19))])
        second, _, _ = confirmations[0]
        self.assertIn(second, (START + 2, START + 3))

    def test_one_second_stagger_at_opening_still_confirms_joint(self):
        for seed, watts_a, watts_b in ((71, 240, 230), (73, 135, 140)):
            with self.subTest(seed=seed, watts=(watts_a, watts_b)):
                efforts = ((7, START, START + 7, watts_a, 5),
                           (19, START + 1, START + 8, watts_b, 6))
                _, alerts = ride(efforts, seed=seed)
                self.assertEqual(formal(alerts), [(START + 3, "joint", (7, 19))])

    def test_moderate_solo_with_confirmed_decay(self):
        efforts = ((7, START, START + 2, 140, 5),
                   (7, START + 3, START + 9, 99, 5))
        v2, alerts = ride(efforts, seed=59)
        self.assertEqual(v2, [(START + 2, 7)])
        self.assertEqual(formal(alerts), [(START + 4, "solo", (7,))])

    def test_later_frame_cannot_confirm_a_held_candidate_across_gap(self):
        # The same decay confirms with a continuous stream. When there is a
        # gap it must not revive the candidate from before that gap.
        efforts = ((7, START, START + 5, 155, 5),
                   (7, START + 6, START + 18, 104, 5))
        for gap, expected in ((None, [(START + 7, "solo", (7,))]), (START + 4, [])):
            with self.subTest(gap=gap):
                v2, alerts = ride(efforts, seed=59, gap=gap)
                self.assertEqual(v2, [(START + 2, 7)])
                self.assertEqual(formal(alerts), expected)

    def test_no_rotation_input_preserves_existing_opening_behavior(self):
        _, alerts = ride(((7, START, START + 7, 115, 5),), seed=67, pass_rotation=False)
        self.assertEqual(formal(alerts), [(START + 2, "solo", (7,))])
