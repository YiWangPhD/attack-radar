"""Black-box checks for the ride generator and its on-disk replay format."""

import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from radar.ride_sim import Config, Fault, generate, write_run


ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = "steady solo joint group climb corner coast rotation sprint response".split()


def obs(rows, second):
    return rows[second - 1]["observation"]


def peer(rows, second, sid=2):
    return next(p for p in obs(rows, second)["sources"] if p["source_id"] == sid)


def mean_power(rows, start, end, sid=2):
    seconds = [peer(rows, s, sid) for s in range(start, end + 1)]
    return sum(p["sums"][0] / p["counts"][0] for p in seconds) / len(seconds)


def run_cli(out, *args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "radar.ride_sim", *args, "--out", str(out)],
        cwd=ROOT, capture_output=True, text=True, check=False)


def load_bytes(out):
    return {p.name: p.read_bytes() for p in out.iterdir()}


class RideTests(unittest.TestCase):
    def test_public(self):
        rows, labels = generate(dict(public=True, peers=1), 42)
        self.assertEqual(len(rows), 90)
        self.assertEqual(labels, [dict(session_id=42, episode_id=1, kind="solo",
                                       start_s=61, end_s=70, leaders=[2],
                                       responders=[], attack_ids=[2])])
        for s in range(1, 91):
            o, p = obs(rows, s), peer(rows, s)
            w, rpm = (400, 96) if 61 <= s <= 70 else (200, 80)
            self.assertEqual((o["state"], o["seq"], o["seq_gap"]), ("ok", s, 0))
            self.assertEqual((p["power_w"], p["cadence_rpm"]), (w, rpm))
            self.assertEqual(p["sums"], [2 * w, 2 * rpm, -84])
            self.assertEqual(p["counts"], [2, 2, 2])
            self.assertEqual(p["ages"], [1] * 4)
        past, now = mean_power(rows, 1, 60), mean_power(rows, 61, 63)
        self.assertEqual((past, now, (now - past) / past), (200, 400, 1.0))

    def test_all_scenarios_and_event_bounds(self):
        for kind in SCENARIOS:
            for seconds, peers in ((1, 1), (90, 4), (362, 3)):
                with self.subTest(kind=kind, seconds=seconds, peers=peers):
                    rows, labels = generate(Config(kind, peers, seconds), 19)
                    self.assertEqual(len(rows), seconds)
                    self.assertTrue(labels)
                    previous = 0
                    for i, e in enumerate(labels, 1):
                        self.assertEqual((e["kind"], e["episode_id"], e["session_id"]),
                                         (kind, i, 19))
                        self.assertTrue(previous < e["start_s"] <= e["end_s"] <= seconds)
                        previous = e["end_s"]
                        for key in ("leaders", "responders", "attack_ids"):
                            ids = e[key]
                            self.assertEqual(len(ids), len(set(ids)))
                            self.assertTrue(set(ids) <= set(range(2, peers + 2)))
                        self.assertFalse(set(e["leaders"]) & set(e["responders"]))
                        if kind in ("solo", "joint", "response"):
                            self.assertEqual(e["attack_ids"], e["leaders"])
                            self.assertTrue(e["leaders"])
                        else:
                            self.assertEqual(e["attack_ids"], [])
                        if peers == 4 and kind == "joint":
                            self.assertEqual(e["leaders"], [2, 3])
                        if peers == 4 and kind == "response":
                            self.assertEqual(e["responders"], [3, 4, 5])

    def test_physical_actions_and_delays(self):
        def ride(name, peers=4):
            return generate(Config(name, peers, 120), 42)[0]
        steady = ride("steady")
        for name in SCENARIOS[1:]:
            with self.subTest(name=name):
                self.assertNotEqual(ride(name)[60:68], steady[60:68])
        response = ride("response")
        self.assertGreater(mean_power(response, 61, 61), mean_power(steady, 61, 61))
        self.assertEqual(peer(response, 61, 3), peer(steady, 61, 3))
        self.assertGreater(mean_power(response, 67, 67, 3), mean_power(steady, 67, 67, 3))
        coast = peer(ride("coast"), 61)
        self.assertEqual((coast["sums"][:2], coast["counts"][:2]), ([0, 0], [2, 2]))
        joint = ride("joint", 1)
        self.assertGreater(obs(joint, 61)["self"]["power_w"], obs(steady, 61)["self"]["power_w"])
        self.assertEqual(len(obs(joint, 61)["sources"]), 1)

    def test_input_unchanged_and_no_truth_in_obs(self):
        c = {"faults": [dict(kind="stale", start_s=2, source_id=2)]}
        old = copy.deepcopy(c)
        rows, _ = generate(c, 14)
        self.assertEqual(c, old)
        json.dumps(rows, allow_nan=False)
        for s, row in enumerate(rows, 1):
            self.assertEqual(set(row), {"second", "observation"})
            self.assertEqual(row["second"], s)
            o = row["observation"]
            self.assertEqual(set(o), set("edge_tick_ms session_id mode seq seq_gap state complete "
                                         "scan_ok truncated self_binding aligned self sources".split()))
            self.assertEqual(o["edge_tick_ms"], 1000 * s)
            self.assertEqual(set(o["self"]), {"edge_ms", "timer_state", "power_w", "cadence_rpm"})
            self.assertTrue(o["aligned"] and o["scan_ok"] and o["complete"])
            self.assertEqual((o["truncated"], o["self_binding"]), (False, "confirmed"))
            for p in o["sources"]:
                self.assertEqual(set(p), set("source_id role visible power_w cadence_rpm "
                                             "ages sums counts".split()))
                self.assertEqual((p["role"], p["visible"]), ("peer", True))

    def test_seed_dependence_and_fault_independence(self):
        c = dict(scenario="response", peers=4, seconds=120)
        rows, labels = generate(c, 42)
        self.assertNotEqual(peer(rows, 1), peer(generate(c, 41)[0], 1))
        windows = [Fault("drop", 3, 32, 2), Fault("offline", 35, 38, 3),
                   Fault("reconnect", 40, 41), Fault("pause", 50),
                   Fault("gap", 61, 80)]
        broken, truth = generate(dict(c, faults=windows), 42)
        self.assertEqual(truth, labels)
        self.assertEqual(broken[81:], rows[81:])
        for s in range(61, 81):
            self.assertEqual(obs(broken, s)["sources"], [])
        for s in range(3, 33):
            self.assertEqual(peer(broken, s, 3), peer(rows, s, 3))
        for rate in (.45, 1.):
            damaged, truth = generate(dict(c, drop_rate=rate), 42)
            self.assertEqual(truth, labels)
            for a, b in zip(rows, damaged):
                self.assertEqual(a["observation"]["self"], b["observation"]["self"])
                for healthy, noisy in zip(a["observation"]["sources"], b["observation"]["sources"]):
                    if noisy["counts"][0] == 2:
                        self.assertEqual(healthy, noisy)
                    if rate == 1.:
                        self.assertEqual(noisy["counts"], [0] * 3)

    def test_cache_zero_duplicate_and_offline(self):
        faults = (Fault("zero", 2, source_id=2), Fault("missing_cadence", 3),
                  Fault("stale", 4), Fault("drop", 5), Fault("duplicate", 6),
                  Fault("offline", 7, 8, 2), Fault("drop", 9, source_id=2))
        rows, _ = generate(Config(public=True, peers=2, faults=faults), 42)
        self.assertEqual(peer(rows, 2)["sums"][:2], [0, 160])
        self.assertEqual(peer(rows, 2)["counts"], [2, 2, 2])
        self.assertEqual(peer(rows, 2, 3)["power_w"], 200)
        self.assertEqual(peer(rows, 3)["counts"], [2, 0, 2])
        self.assertEqual(peer(rows, 3)["cadence_rpm"], 80)
        self.assertEqual(peer(rows, 4)["ages"], [1, 11, 21, 1])
        self.assertEqual(peer(rows, 4)["counts"], [0, 0, 2])
        self.assertEqual(peer(rows, 5)["ages"], [11, 21, 31, 11])
        self.assertEqual(peer(rows, 5)["counts"], [0] * 3)
        self.assertEqual(peer(rows, 5)["power_w"], 200)
        self.assertEqual(peer(rows, 6)["counts"], [1, 1, 1])
        self.assertEqual(peer(rows, 6)["sums"], [200, 80, -42])
        self.assertEqual(peer(rows, 6)["ages"], [1, 6, 6, 6])
        for s in (7, 8):
            self.assertEqual([p["source_id"] for p in obs(rows, s)["sources"]], [3])
        self.assertIsNone(peer(rows, 9)["power_w"])
        self.assertEqual(peer(rows, 9)["ages"], [255] * 4)
        self.assertEqual(peer(rows, 10)["power_w"], 200)

    def test_gap_pause_reconnect_and_wrap(self):
        faults = [Fault("gap", 2, 3), Fault("pause", 5), Fault("reconnect", 6, 7)]
        rows, _ = generate(dict(seconds=10, seq_start=65534, faults=faults), 42)
        self.assertEqual([r["second"] for r in rows], list(range(1, 11)))
        self.assertEqual([obs(rows, s).get("seq") for s in range(1, 11)],
                         [65534, None, None, 1, 2, None, None, 5, 6, 7])
        for s in (2, 3, 5, 6, 7):
            o = obs(rows, s)
            self.assertFalse(o["complete"] or o["aligned"] or o["scan_ok"])
            self.assertEqual(o["sources"], [])
        self.assertEqual(obs(rows, 2)["state"], "gap")
        self.assertEqual(obs(rows, 5)["self"]["timer_state"], "paused")
        self.assertEqual(obs(rows, 6)["state"], "disconnected")
        self.assertEqual([obs(rows, s)["seq_gap"] for s in (4, 8, 9)], [2, 2, 0])
        self.assertEqual(obs(rows, 8)["state"], "ok")
        clean, _ = generate(dict(seconds=3, seq_start=65535), 42)
        self.assertEqual([r["observation"]["seq"] for r in clean], [65535, 0, 1])

    def test_public_gap_preserves_binding(self):
        rows, _ = generate(dict(public=True, faults=[Fault("gap", 55)]), 42)
        gap = obs(rows, 55)
        self.assertIsNone(gap["seq"])
        self.assertEqual((gap["state"], gap["self_binding"]), ("gap", "confirmed"))
        self.assertEqual([obs(rows, t)["seq_gap"] for t in (54, 55, 56, 57)], [0, 1, 1, 0])
        self.assertEqual(obs(rows, 56)["seq"], 56)

    def test_random_loss_manifest_matches_packets(self):
        with TemporaryDirectory(dir=ROOT) as tmp:
            c = Config(peers=3, seconds=100, drop_rate=.35)
            for name, seed in (("one", 42), ("two", 42), ("three", 43)):
                write_run(c, seed, Path(tmp) / name)
            a = load_bytes(Path(tmp) / "one")
            self.assertEqual(a, load_bytes(Path(tmp) / "two"))
            self.assertNotEqual(a["observations.jsonl"],
                                load_bytes(Path(tmp) / "three")["observations.jsonl"])
            log = json.loads(a["manifest.json"])["faults"]
            missing = {(e["second"], e["source_id"]): e["packets"] for e in log}
            self.assertTrue(missing)
            rows = list(map(json.loads, a["observations.jsonl"].splitlines()))
            for s in range(1, 101):
                for i in range(2, 5):
                    dropped = missing.get((s, i), [])
                    self.assertTrue(set(dropped) <= {1, 2})
                    self.assertEqual(peer(rows, s, i)["counts"], [2 - len(dropped)] * 3)

    def test_bounds_and_bad_inputs(self):
        for c in (dict(peers=0), dict(peers=21), dict(peers=True), dict(seconds=0),
                  dict(scenario="unknown"), dict(drop_rate=1.1), dict(drop_rate=float("nan")),
                  dict(seq_start=65536), dict(public=True, seconds=300), dict(faults=[
                      Fault("zero", 2, 1)]), dict(faults=[Fault("pause", 1, source_id=2)]),
                  dict(faults=[Fault("offline", 1, 1, 1)]), dict(faults=[Fault("none", 1)])):
            with self.subTest(c=c), self.assertRaises(ValueError):
                generate(c, 42)

    def test_cli_byte_repeatability_manifest_and_refusal(self):
        args = "--scenario solo --peers 4 --seconds 300 --seed 42 --seq-start 65535".split()
        specs = ("zero:2:2", "missing_cadence:3:2", "stale:4:2", "duplicate:5:2",
                 "drop:6:2", "offline:7-8:2", "pause:9", "reconnect:10", "gap:61-70")
        for spec in specs:
            args += ["--fault", spec]
        with TemporaryDirectory(dir=ROOT) as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            for path in (a, b):
                result = run_cli(path, *args)
                self.assertEqual(result.returncode, 0, result.stderr)
            files = load_bytes(a)
            self.assertEqual(files, load_bytes(b))
            self.assertEqual(set(files), {"observations.jsonl", "labels.jsonl", "manifest.json"})
            manifest = json.loads(files["manifest.json"])
            self.assertEqual({x["kind"] for x in manifest["faults"]},
                             {s.split(":")[0] for s in specs} | {"wrap", "link_restored"})
            self.assertIn(dict(second=5, source_id=2, kind="duplicate", discarded=2),
                          manifest["faults"])
            replay, truth = generate(manifest["config"], manifest["seed"])
            self.assertEqual(replay, list(map(json.loads, files["observations.jsonl"].splitlines())))
            self.assertEqual(truth, list(map(json.loads, files["labels.jsonl"].splitlines())))
            clean = generate(dict(), 42)[1]
            self.assertEqual(clean, truth)
            self.assertNotEqual(run_cli(a, "--seed", "12").returncode, 0)
            self.assertEqual(files, load_bytes(a))
            with self.assertRaises(FileExistsError):
                write_run({}, 42, tmp)

    def test_long_20_peers_integer_buckets(self):
        rows, labels = generate(Config("solo", 20, 3600, drop_rate=.23), 73)
        self.assertEqual((len(rows), len(labels)), (3600, 12))
        self.assertEqual(labels[-1]["leaders"], [13])
        frequencies = [0, 0, 0]
        for s, row in enumerate(rows, 1):
            self.assertEqual(row["second"], s)
            sources = row["observation"]["sources"]
            self.assertEqual([p["source_id"] for p in sources], list(range(2, 22)))
            for p in sources:
                n = p["counts"][0]
                self.assertIn(n, (0, 1, 2))
                frequencies[n] += 1
                self.assertEqual(p["counts"], [n, n, n])
                self.assertEqual(len(p["ages"]), 4)
                self.assertTrue(all(type(x) is int for x in p["sums"] + p["counts"] + p["ages"]))
                self.assertTrue(all(0 <= x <= 255 for x in p["ages"]))
                self.assertTrue(all(x is None or type(x) is int
                                    for x in (p["power_w"], p["cadence_rpm"])))
                w, rpm, rssi = p["sums"]
                self.assertTrue(0 <= w <= 1000 * n and 0 <= rpm <= 200 * n)
                self.assertTrue(-100 * n <= rssi <= 0)
        self.assertTrue(all(frequencies))


if __name__ == "__main__":
    unittest.main()
