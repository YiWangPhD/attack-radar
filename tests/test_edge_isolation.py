"""Ownership and connection boundaries of the Edge reference model."""
from copy import deepcopy
import unittest

from radar.board import Board, Key, Packet
from radar.edge import Edge, SelfSample
from radar.wire import Snapshot, Status


class TestEdgeIsolation(unittest.TestCase):
    def setUp(self):
        self.status = Status(1, bound=False)
        self.edge = Edge(self.status.board_id)
        self.edge.connect(self.status.encode())

    def test_output_and_history_own_their_nested_data(self):
        key = Key(1002, 11, 1)
        board = Board(self.status, {key: "peer"})
        edge = self.edge
        edge.sample(SelfSample(1000, "running", power_w=200), None)
        frame = board.tick([Packet(key, 900, 16, 1, 250, 80)])
        out = edge.tick(1000, frame.packets(self.status))
        saved = edge.history[-1]
        expected = deepcopy(out)
        out["self"].update(timer_state="paused", power_w=999)
        out["sources"][0]["power_w"] = 900
        out["visible_ids"].clear()
        out["state"] = "paused"
        self.assertEqual(saved, expected)

        again = edge.tick(2000, board.tick([]).packets(self.status))
        self.assertEqual(again["state"], "ok")
        self.assertEqual(again["self"], expected["self"])
        edited = deepcopy(out)
        saved["self"].update(timer_state="paused", power_w=777)
        saved["sources"].clear()
        saved["visible_ids"].append(42)
        self.assertEqual(out, edited)
        self.assertEqual(again["self"], expected["self"])
        self.assertEqual(edge.history[-1]["self"], expected["self"])
        self.assertEqual(edge.tick(3000, [])["self"], expected["self"])

    def test_aligned_older_sample_and_gap_fallback(self):
        edge = self.edge
        edge.tick(1000, Snapshot(1, 1000, ()).packets(self.status))
        edge.sample(SelfSample(2000, "running", power_w=210), None)
        edge.sample(SelfSample(2600, "running", power_w=260), None)
        aligned = edge.tick(2800, Snapshot(2, 2000, ()).packets(self.status))
        self.assertEqual(aligned["self"]["power_w"], 210)
        aligned["self"]["edge_ms"] = 0
        edge.history[-1]["self"]["power_w"] = 999

        gap = edge.tick(2900, [])
        self.assertEqual((gap["state"], gap["self"]["power_w"]), ("gap", 260))
        gap["self"]["timer_state"] = "paused"
        edge.history[-1]["self"]["power_w"] = 777
        for seq, now, board_ms, power in ((3, 3000, 2200, 210), (4, 3600, 2800, 260)):
            obs = edge.tick(now, Snapshot(seq, board_ms, ()).packets(self.status))
            self.assertEqual((obs["state"], obs["aligned"], obs["self"]["power_w"]),
                             ("ok", True, power))

    def test_disconnect_and_reuse_of_same_session(self):
        edge = self.edge
        edge.sample(SelfSample(1000, "paused", power_w=123), None)
        packets = Snapshot(7, 1000, ()).packets(self.status)
        old = edge.tick(1000, packets)
        edge.disconnect()
        self.assertIsNone(edge.tick(2000, [])["self"])
        # Samples submitted while offline are local to that interval.
        edge.sample(SelfSample(3000, "paused", power_w=333), None)
        self.assertEqual(edge.tick(3000, [])["self"]["power_w"], 333)
        edge.connect(self.status.encode())
        current = edge.tick(4000, packets)
        self.assertEqual((current["state"], current["self"], current["aligned"]),
                         ("ok", None, False))
        self.assertEqual((old["state"], old["self"]["power_w"]), ("paused", 123))

    def test_direct_connection_switch_matches_fresh_edge(self):
        edge = self.edge
        edge.sample(SelfSample(1000, "running", power_w=150), None)
        edge.tick(1000, Snapshot(7, 1000, ()).packets(self.status))
        new = Status(2)
        fresh = Edge(new.board_id)
        edge.connect(new.encode())
        fresh.connect(new.encode())
        packets = Snapshot(7, 500, ()).packets(new)
        self.assertEqual(edge.tick(1500, packets), fresh.tick(1500, packets))
        for instance in (edge, fresh):
            instance.sample(SelfSample(2500, "running", power_w=200), None)
        packets = Snapshot(8, 1500, ()).packets(new)
        self.assertEqual(edge.tick(2500, packets), fresh.tick(2500, packets))
