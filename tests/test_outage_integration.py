"""Real Pipeline, rotation and decision instances on both sides of the half-turn."""
import unittest

from radar.decision import DecisionEngine
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector
from tests.test_gap_recovery import gap, sample


class TestOutageIntegration(unittest.TestCase):
    def test_numbered_loss_then_solo(self):
        for size in (32766, 32767, 32768):
            with self.subTest(count=size):
                p, rot, dec = Pipeline(), RotationDetector(), DecisionEngine()

                def step(obs):
                    signals = p.update(obs)
                    evidence = rot.update(obs, signals)
                    return evidence, dec.update(obs, signals, evidence)

                step(sample(1, 65535))
                for j in range(size):
                    step(gap(j+2, j))
                results = []
                for k in range(1, 64):
                    evidence, alerts = step(sample(size+1+k, size-1+k,
                                                   400 if k > 60 else 200,
                                                   lost=size if k == 1 else 0))
                    self.assertNotIn("out_of_order", evidence["reasons"])
                    if k == 60:
                        self.assertEqual(evidence["state"], "none")
                    results.extend((k, a["type"], a["source_ids"], a["alert_id"]) for a in alerts)
                self.assertEqual(results, [(62, "hint", [2], 1), (63, "solo", [2], 1)])
