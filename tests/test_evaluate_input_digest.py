"""The reported identity of external JSONL inputs follows the parsed bytes."""

import codecs
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from radar import evaluate
from radar.ride_sim import write_run


INPUT_FILES = ("observations.jsonl", "labels.jsonl")


class TestExternalInputIdentity(unittest.TestCase):
    def test_recorded_digest_identifies_bytes_used_for_scoring(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            active, scored, later = (root / name for name in ("active", "scored", "later"))
            write_run({"scenario": "steady"}, 531, active)
            write_run({"scenario": "solo"}, 532, scored)
            write_run({"scenario": "joint"}, 533, later)
            expected = {
                name: hashlib.sha256((scored / name).read_bytes()).hexdigest()
                for name in INPUT_FILES
            }
            run = evaluate.evaluate_ride

            def edit_around_replay(*args, **kwargs):
                for name in INPUT_FILES:
                    (active / name).write_bytes((scored / name).read_bytes())
                result = run(*args, **kwargs)
                for name in INPUT_FILES:
                    (later / name).replace(active / name)
                return result

            with patch.object(evaluate, "evaluate_ride", side_effect=edit_around_replay):
                summary = evaluate.main(["--out", str(root / "out"), "--input", str(active)])
            scores = summary["splits"]["external"]["models"]["v2"]["all"]["formal"]
            self.assertEqual((scores["tp"], scores["targets"]), (1, 1))
            self.assertEqual(summary["config"]["input_sha256"], [expected])

    def test_digest_covers_bom_mixed_line_endings_and_unterminated_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ride = root / "ride"
            write_run({"scenario": "joint"}, 534, ride)
            expected = {}
            for name in INPUT_FILES:
                path = ride / name
                lines = path.read_bytes().splitlines()
                encoded = bytearray(codecs.BOM_UTF8)
                endings = (b"\r\n", b"\r", b"\n")
                for index, line in enumerate(lines):
                    encoded.extend(line)
                    if index < len(lines) - 1:
                        encoded.extend(endings[index % len(endings)])
                path.write_bytes(encoded)
                expected[name] = hashlib.sha256(encoded).hexdigest()

            summary = evaluate.main(["--out", str(root / "out"), "--input", str(ride)])
            scores = summary["splits"]["external"]["models"]["v2"]["all"]["formal"]
            self.assertEqual((scores["tp"], scores["targets"]), (2, 2))
            self.assertEqual(summary["config"]["input_sha256"], [expected])
