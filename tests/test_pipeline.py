import json
import tempfile
import unittest
from pathlib import Path

from radar.pipeline import Pipeline, analyze_rows, observations
from radar.replay import attack_demo, replay
from radar.ride_sim import generate, write_run


class PipelineTest(unittest.TestCase):
    def test_wire(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wire.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in attack_demo()), encoding="utf8")
            rows = list(analyze_rows(replay(path)))
        self.assertEqual([(r["second"], e["type"]) for r in rows
                          for e in r["signals"]["individual"]], [(62, "attack_hint"), (63, "attack")])
        self.assertEqual(rows[62]["signals"]["group"][0]["type"], "uncertain")
        self.assertEqual(rows[62]["signals"]["v1"][0]["source_id"], 2)

    def test_simulator(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data"
            cfg = dict(scenario="steady", seconds=300)
            write_run(cfg, 42, path)
            actual = list(analyze_rows(observations(path / "observations.jsonl")))
        expected = list(analyze_rows(generate(cfg, 42)[0]))
        self.assertEqual(json.loads(json.dumps(expected, allow_nan=False)), actual)
        self.assertTrue(any(r["signals"]["changes"] for r in actual))
        self.assertFalse(any(r["signals"]["individual"] for r in actual))
        self.assertEqual(len(actual[-1]["signals"]["profiles"]), 4)

    def test_group_and_reset(self):
        pipe = Pipeline()
        rows, _ = generate(dict(scenario="group"), 42)
        for r in rows[:63]:
            s = pipe.update(r["observation"])
        self.assertEqual(s["group"][0]["type"], "group")
        self.assertTrue(s["individual"])
        pipe.reset()
        self.assertFalse(pipe.update(rows[63]["observation"])["individual"])

    def test_reject_missing_tick_and_live(self):
        for second, mode in [(2, "demo"), (1, "live")]:
            with self.assertRaises(ValueError):
                list(analyze_rows([dict(second=second, observation=dict(mode=mode))]))
