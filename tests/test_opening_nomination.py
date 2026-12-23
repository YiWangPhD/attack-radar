"""Stream-level positive and negative examples for opening power corroboration."""

import random
import unittest

from radar.decision import DecisionEngine
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector


RIDER = 7
PEERS = (RIDER, 19, 43, 67, 101)
LIGHT = (358, 345, 344, 330, 322, 323, 324, 325, 324)
ORDINARY = (358, 345, 344, 345, 344, 345, 344, 345, 344)


def replay(opening, *, start=71, cadence_offset=None, gap_offset=None, untrusted_offset=None):
    """Replay the same noisy background and replace only the opening rider's effort."""
    noise = random.Random(361)
    pipeline, rotation, decision = Pipeline(), RotationDetector(), DecisionEngine()
    nominations, confirmations = [], []
    for second in range(1, start + len(opening) + 4):
        offset = second - start
        rows = []
        for rider in PEERS:
            watts = 250 + noise.randint(-2, 2)
            if rider == RIDER and 0 <= offset < len(opening):
                watts = opening[offset]
            measured = rider == RIDER and offset == cadence_offset
            rows.append(dict(
                source_id=rider, role="peer", visible=True, power_w=watts,
                cadence_rpm=84 if measured else None,
                counts=[2, 2 if measured else 0, 2],
                sums=[watts * 2, 168 if measured else 0, -104],
            ))
        obs = dict(
            session_id=23, mode="demo", state="ok", seq=second,
            edge_tick_ms=second * 1000, seq_gap=int(gap_offset == offset - 1),
            complete=True, scan_ok=True, truncated=offset == untrusted_offset,
            self_binding="confirmed", aligned=True, sources=rows,
            self=dict(power_w=250, cadence_rpm=None,
                      edge_ms=second * 1000, timer_state="running"),
        )
        if offset == gap_offset:
            obs.update(state="gap", seq=None, complete=False, scan_ok=False, sources=[])
        signals = pipeline.update(obs)
        state = rotation.update(obs, signals)
        nominations.extend((offset, event) for event in signals["individual"]
                           if event["source_id"] == RIDER and event["type"] == "attack")
        confirmations.extend((offset, alert) for alert in decision.update(obs, signals, state)
                             if RIDER in alert["source_ids"] and alert["type"] in ("solo", "joint"))
    return nominations, confirmations


class OpeningPowerNomination(unittest.TestCase):
    def test_abrupt_near_threshold_light_effort_nominates_and_confirms(self):
        nominations, confirmations = replay(LIGHT)
        self.assertEqual(len(nominations), 1)
        self.assertEqual(len(confirmations), 1)
        v2_delay, nomination = nominations[0]
        decision_delay, confirmation = confirmations[0]
        self.assertGreaterEqual(v2_delay, 5)
        self.assertLess(v2_delay, len(LIGHT))
        self.assertEqual(decision_delay, v2_delay)
        self.assertIn("opening_power_only", nomination["reasons"])
        self.assertEqual((confirmation["type"], confirmation["source_ids"]), ("solo", [RIDER]))
        self.assertIn("opening_power_only", confirmation["reasons"])

    def test_quick_ordinary_opening_without_sustained_decay_stays_quiet(self):
        self.assertEqual(replay(ORDINARY), ([], []))

    def test_requires_warmup_contiguous_trusted_power_and_unavailable_cadence(self):
        for options in (dict(start=42), dict(cadence_offset=0),
                        dict(gap_offset=3), dict(untrusted_offset=3)):
            with self.subTest(**options):
                self.assertEqual(replay(LIGHT, **options), ([], []))
