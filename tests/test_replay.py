import copy
import json
import tempfile
import unittest
from pathlib import Path

from radar.edge import Clock, Edge, SelfSample
from radar.analysis import analyze
from radar.presentation import line
from radar.replay import replay, run
from radar.wire import Snapshot, Status

S = Status(7)
ZONES = [95, 115, 135, 155, 175, 195]


class AlignmentTests(unittest.TestCase):
    def test_expired_fragments_cannot_return(self):
        e = Edge(S.board_id)
        e.connect(S.encode())
        rows = list(run(2))
        def packets(i):
            return list(map(bytes.fromhex, rows[i]["notifications"]))
        e.tick(1000, packets(0))
        e.tick(2000, packets(1)[:2])
        self.assertEqual(e.tick(4000, packets(1)[2:])["state"], "expired")
        self.assertFalse(e.tick(4010, packets(1))["complete"])
        self.assertTrue(e.tick(5000, packets(4))["complete"])

    def test_clock_wrap_queue_jump(self):
        c = Clock()
        self.assertEqual(c.project(2**32-500, 5000), (5000, 0, "initial"))
        self.assertEqual(c.project(500, 6150), (6000, 150, None))
        self.assertEqual(c.project(1, 7000), (7000, 0, "jump"))

    def test_nearest_and_tolerance(self):
        e = Edge(S.board_id)
        e.connect(S.encode())
        e.sample(SelfSample(39000, "running", power_w=200), None)
        e.sample(SelfSample(39900, "running", power_w=220), None)
        o = e.tick(40000, Snapshot(0, 0, ()).packets(S))
        self.assertTrue(o["aligned"])
        self.assertEqual(o["self"]["power_w"], 220)
        o = e.tick(41000, Snapshot(1, 1000, ()).packets(S))
        self.assertFalse(o["aligned"])
        self.assertEqual(o["alignment_error_ms"], -1100)
        e.sample(SelfSample(41000, "running"), None)
        self.assertTrue(e.tick(42000, Snapshot(2, 2000, ()).packets(S))["aligned"])

    def test_zones(self):
        for hr, expected in [(94, None), (95, 1), (115, 1), (116, 2), (135, 2),
                             (145, 3), (175, 4), (195, 5), (196, None)]:
            self.assertEqual(SelfSample(0, "running", hr_bpm=hr).local(ZONES)["hr_zone"], expected)
        for hr, zones, state in [(None, ZONES, "missing_hr"), (145, [], "missing_zones"),
                                 (145, [90]*6, "missing_zones"), (70, ZONES, "below"),
                                 (200, ZONES, "above")]:
            self.assertEqual(SelfSample(0, "running", hr_bpm=hr).local(zones)["zone_status"], state)

    def test_history_and_reconnect(self):
        e = Edge(S.board_id)
        e.connect(S.encode())
        for i in range(90):
            e.sample(SelfSample(i*1000, "running"), None)
            e.tick(i*1000, Snapshot(i, i*1000, ()).packets(S))
        self.assertEqual(len(e.history), 63)
        self.assertEqual(e.history[0]["seq"], 27)
        e.disconnect()
        self.assertIsNone(e.tick(90000, [])["visible_count"])
        e.connect(S.encode())
        o = e.tick(91000, Snapshot(91, 91000, ()).packets(S))
        self.assertEqual(o["clock_reset"], "initial")
        self.assertFalse(o["aligned"])


class RideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = {x["second"]: x["observation"] for x in run(2)}

    def test_member_change(self):
        r = self.r
        self.assertEqual(r[17]["visible_ids"], [1])
        self.assertEqual(r[19]["visible_ids"], [1, 2])
        self.assertEqual(r[23]["visible_ids"], [1, 2, 3])
        self.assertEqual(r[25]["visible_ids"], [1, 3])
        self.assertEqual(r[33]["visible_ids"], [1, 2])
        self.assertEqual(r[25]["peer_count"], 1)
        self.assertEqual(r[9]["sources"][1]["power_w"], 0)
        self.assertEqual(r[13]["power_valid_count"], 1)

    def test_no_stale_data_or_imputation(self):
        r = self.r
        for sec in (35, 36, 37, 41, 42, 48, 49, 50, 56):
            self.assertEqual(r[sec]["sources"], [])
            for key in ("visible_count", "peer_count", "power_valid_count", "visible_ids"):
                self.assertIsNone(r[sec][key])
            self.assertIsNotNone(r[sec]["self"]["power_w"])
        self.assertEqual(r[37]["state"], "expired")
        self.assertEqual(r[38]["seq_gap"], 3)
        self.assertTrue(r[38]["aligned"])
        for sec in (38, 43, 51, 70):
            self.assertEqual(r[sec]["clock_reset"], "initial")
        self.assertEqual(r[60]["residual_ms"], 635)
        self.assertEqual(r[64]["self"]["zone_status"], "missing_hr")
        self.assertNotEqual(r[69]["session_id"], r[70]["session_id"])

    def test_language_and_analysis_are_pure(self):
        original = copy.deepcopy(self.r)
        self.assertEqual(analyze(list(self.r.values())), [])
        self.assertNotEqual(line(self.r[1], "zh"), line(self.r[1], "en"))
        self.assertEqual(original, self.r)

    def test_all_profiles_and_export(self):
        with tempfile.TemporaryDirectory(dir=".") as directory:
            path = Path(directory)/"ride.jsonl"
            for n in (0, 1, 2, 20):
                rows = list(run(n))
                self.assertEqual(len(rows), 100)
                self.assertEqual(rows, list(run(n)))
                path.write_text("".join(json.dumps(row)+"\n" for row in rows), encoding="utf-8")
                self.assertEqual([x["observation"] for x in replay(path)],
                                 [x["observation"] for x in rows])
                o = rows[0]["observation"]
                self.assertEqual((o["visible_count"], o["peer_count"], o["power_valid_count"]),
                                 (n, max(0, n-1), n))
                for row in rows:
                    self.assertEqual(row["events"], [])
                    if row["observation"]["state"] == "ok":
                        self.assertTrue(row["observation"]["aligned"])
            rows[0]["notifications"].pop()
            path.write_text(json.dumps(rows[0]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "mismatch"):
                list(replay(path))
