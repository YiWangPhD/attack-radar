"""The evaluation denominator must exclude replays after loss of trust."""
import unittest

from radar.evaluate import evaluate_ride
from tests.test_gap_recovery import gap
from tests.test_stream_boundaries import frame


class TestEvaluationGapPriority(unittest.TestCase):
    def coverage(self, marker):
        inputs = [frame(1, 187), marker, frame(3, 187), frame(4, 188), frame(5, 189)]
        rows = (dict(second=i, observation=obs) for i, obs in enumerate(inputs, 1))
        stats = evaluate_ride(rows, []).summary()["coverage"]
        return stats["ignored_seq_s"], stats["valid_power_peer_s"]

    def test_distrusted_gap_delivered_but_retransmissions_excluded(self):
        for flags in (dict(truncated=True), dict(self_binding="unknown")):
            for seq in (187, 186, 187+32768, None, 188):
                with self.subTest(seq=seq, flags=flags):
                    result = self.coverage(dict(gap(2, seq), **flags))
                    self.assertEqual(result, (2, 2) if seq == 188 else (1, 3))

    def test_ordinary_duplicate_gap_and_measurement_both_ignored(self):
        self.assertEqual(self.coverage(gap(2, 187)), (2, 3))
