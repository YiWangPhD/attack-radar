import json
import tempfile
import unittest
from pathlib import Path

from radar.replay import attack_demo, replay, run


class AttackReplayTest(unittest.TestCase):
    def test_wire_round_trip_and_opt_in(self):
        rows = list(attack_demo())
        self.assertEqual([r["second"] for r in rows for _ in r["events"]], [63])
        event = rows[62]["events"][0]
        self.assertEqual(event["source_id"], 2)
        self.assertEqual(event["features"]["dp_rel"], 1.0)
        self.assertEqual(event["features"]["dc_rel"], 0.2)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "demo.jsonl"
            for row in rows:
                row["events"] = [{"type": "untrusted"}]
            path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            self.assertFalse(any(r["events"] for r in replay(path)))
            self.assertEqual([(r["second"], r["events"]) for r in replay(path, attack=True)
                              if r["events"]], [(63, [event])])

    def test_default_rides_have_no_false_alerts(self):
        for n in (0, 1, 2, 20):
            self.assertFalse(any(r["events"] for r in run(n, attack=True)))
