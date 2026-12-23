"""Synthetic tests only. Do not consume the held-out or blind seeds here."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from radar import challenge_rides as cr
from radar.pipeline import analyze_rows, observations


def pair(name, seed=0):
    negative, positive = cr.rides(seed, name)
    return negative, positive


def by_second(ride):
    return {row["second"]: row["observation"] for row, _ in cr.frames(ride)}


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class PlansTest(unittest.TestCase):
    def test_matched_arms_and_diversity(self):
        starts, widths, actors, orders, bases, noise = (set() for _ in range(6))
        for seed in range(10):
            plans = list(cr.rides(seed))
            self.assertGreaterEqual(len(plans), 24)
            self.assertEqual(len({r.session_id for r in plans}), len(plans))
            self.assertGreaterEqual(len({r.scenario.name for r in plans}), 12)
            for neg, pos in zip(plans[::2], plans[1::2], strict=True):
                self.assertEqual(replace(pos, session_id=neg.session_id, moves=[]), neg)
                self.assertTrue(pos.moves)
                self.assertTrue(all(not e["attack_ids"] for e in cr.labels(neg)))
                self.assertEqual(sum(bool(e["attack_ids"]) for e in cr.labels(pos)), 1)
                if pos.pulls:
                    starts.add(pos.pulls[0].start_s)
                    widths.update(p.end_s - p.start_s + 1 for p in pos.pulls)
                    actors.add(pos.moves[0].source_id)
                    orders.add(tuple(p.source_id for p in pos.pulls))
                    bases.add(pos.riders[2].cruise_w)
                    noise.add(pos.noise_w)
        for feature in (starts, widths, actors, orders, bases, noise):
            self.assertGreater(len(feature), 3)

    def test_pair_generation_owns_its_snapshots(self):
        stream = cr.rides(1, "short_turns")
        control = next(stream)
        control.sections.clear()
        control.riders.clear()
        control.pulls.clear()
        control.faults.clear()
        treatment = next(stream)
        self.assertEqual(treatment, pair("short_turns", 1)[1])
        self.assertIn(treatment, list(cr.rides(1)))

    def test_rotation_and_mid_pull_attack_are_distinct_intervals(self):
        for seed in range(10):
            for ride in cr.rides(seed):
                if not ride.pulls or not ride.moves:
                    continue
                rotation, attack = cr.labels(ride)
                self.assertEqual(rotation["kind"], "rotation")
                self.assertEqual(rotation["attack_ids"], [])
                self.assertEqual(rotation["leaders"], sorted({p.source_id for p in ride.pulls}))
                start = attack["start_s"]
                self.assertLess(rotation["start_s"], start)
                self.assertLessEqual(attack["end_s"], rotation["end_s"])
                current, = [p for p in ride.pulls if p.start_s <= start <= p.end_s]
                self.assertIn(current.source_id, attack["attack_ids"])
                self.assertLess(current.start_s, start)
                self.assertLess(start, current.end_s)
                for a, b in zip(ride.pulls, ride.pulls[1:]):
                    self.assertEqual(a.end_s + 1, b.start_s)
                    self.assertNotEqual(a.source_id, b.source_id)

    def test_truth_matches_changes_in_latent_power_including_both_endpoints(self):
        # Reconstruct actual individual onsets from paired power, without using the move list.
        kinds = set()
        plans = list(cr.rides(3))
        for neg, pos in zip(plans[::2], plans[1::2], strict=True):
            changed = {}
            for (t, a), (u, b) in zip(cr.latent(neg), cr.latent(pos), strict=True):
                self.assertEqual(t, u)
                for sid in a:
                    if a[sid] != b[sid]:
                        self.assertGreater(b[sid][0], a[sid][0])
                        changed.setdefault(sid, []).append(t)
            self.assertNotIn(1, changed)
            attack, = [e for e in cr.labels(pos) if e["attack_ids"]]
            start = min(times[0] for times in changed.values())
            self.assertEqual(attack["start_s"], start)
            self.assertEqual(attack["leaders"], attack["attack_ids"])
            self.assertEqual(attack["attack_ids"], sorted(i for i in changed if changed[i][0] == start))
            self.assertEqual(attack["responders"], sorted(i for i in changed if changed[i][0] > start))
            for times in changed.values():
                self.assertEqual(times, list(range(times[0], attack["end_s"] + 1)))
            self.assertEqual(len(attack["attack_ids"]) > 1, attack["kind"] == "joint")
            self.assertEqual(bool(attack["responders"]), attack["kind"] == "response")
            kinds.add(attack["kind"])
        self.assertEqual(kinds, {"solo", "response", "joint"})

    def test_grade_coasting_and_staggered_corner_exit(self):
        neg, _ = pair("crest")
        climb, coast, corner = cr.labels(neg)
        self.assertEqual([e["kind"] for e in (climb, coast, corner)], ["climb", "coast", "corner"])
        values = dict(cr.latent(neg))
        for sid, rider in neg.riders.items():
            self.assertLess(values[climb["start_s"] + 14][sid][1], rider.rpm)
            self.assertLess(values[coast["start_s"] - 1][sid][0], rider.cruise_w // 2)
            exit_s = corner["start_s"] + 4 + rider.lag_s
            for s in range(coast["start_s"], exit_s):
                self.assertEqual(values[s][sid], (0, 0))
            self.assertGreater(values[exit_s][sid][0], rider.cruise_w)
        for ride in (neg, replace(neg, drop_rate=0.)):
            row, log = next((r, f) for r, f in cr.frames(ride) if r["second"] == coast["start_s"])
            lost = {f["source_id"]: len(f["packets"]) for f in log if f["kind"] == "drop"}
            for src in row["observation"]["sources"]:
                n = 2 - lost.get(src["source_id"], 0)
                self.assertEqual(src["counts"][:2], [n, n])
                self.assertEqual(src["sums"][:2], [0, 0])
                if not ride.drop_rate:
                    self.assertEqual((n, src["power_w"], src["cadence_rpm"]), (2, 0, 0))


class ObservationTest(unittest.TestCase):
    def test_no_move_or_fault_feedback_to_unaffected_channels(self):
        for spec in cr.SCENARIOS:
            neg, pos = pair(spec.name)
            clean = replace(pos, faults=[], drop_rate=0.)
            self.assertEqual(cr.labels(pos), cr.labels(clean))
            self.assertEqual(list(cr.latent(pos)), list(cr.latent(clean)))
            differences = set()
            for (a, alog), (b, blog) in zip(cr.frames(neg), cr.frames(pos), strict=True):
                self.assertEqual(alog, blog)
                x, y = a["observation"], b["observation"]
                left, right = x.pop("sources"), y.pop("sources")
                x.pop("session_id")
                y.pop("session_id")
                self.assertEqual(x, y)
                for p, q in zip(left, right, strict=True):
                    for key in ("source_id", "ages", "counts"):
                        self.assertEqual(p[key], q[key])
                    self.assertEqual(p["sums"][2], q["sums"][2])
                    if p != q:
                        differences.add(p["source_id"])
            expected = set() if spec.name == "blackout" else {m.source_id for m in pos.moves}
            self.assertEqual(differences, expected)

    def test_full_occlusion_does_not_destroy_truth(self):
        control, ride = pair("blackout")
        attack, = [e for e in cr.labels(ride) if e["attack_ids"]]
        self.assertFalse(any(e["attack_ids"] for e in cr.labels(control)))
        rows = by_second(ride)
        for s in range(attack["start_s"], attack["end_s"] + 1):
            self.assertEqual(rows[s]["state"], "gap")
            self.assertEqual(rows[s]["sources"], [])
        self.assertNotEqual(list(cr.latent(control)), list(cr.latent(ride)))

    def test_wrap_gap_pause_reconnect_and_sequence_recovery(self):
        states = set()
        for name in ("resume", "broken_relay"):
            ride = pair(name)[1]
            gap = next(f for f in ride.faults if f.kind == "gap")
            ride = replace(ride, seq_start=(65537 - gap.start_s) % 65536)
            skipped = 0
            log = []
            for row, faults in cr.frames(ride):
                log.extend(faults)
                t, obs = row["second"], row["observation"]
                state = obs["state"]
                states.add(state)
                self.assertEqual(obs["edge_tick_ms"], 1000 * t)
                self.assertEqual(obs["session_id"], ride.session_id)
                for flag in ("complete", "scan_ok", "aligned"):
                    self.assertIs(obs[flag], state == "ok")
                if state != "ok":
                    self.assertEqual(obs["sources"], [])
                if state in ("gap", "disconnected"):
                    self.assertIsNone(obs["seq"])
                    self.assertIsNone(obs["self"])
                    self.assertEqual(obs["seq_gap"], 1)
                    skipped += 1
                else:
                    self.assertEqual(obs["seq"], (ride.seq_start + t - 1) % 65536)
                    self.assertEqual(obs["seq_gap"], skipped)
                    skipped = 0
                    if state == "paused":
                        self.assertEqual(obs["self"]["timer_state"], "paused")
                        self.assertIsNone(obs["self"]["power_w"])
            self.assertIn(dict(second=gap.start_s, kind="wrap"), log)
            self.assertEqual(sum(f["kind"] == "link_restored" for f in log), int(name == "resume"))
        self.assertEqual(states, {"gap", "paused", "disconnected", "ok"})

    def test_no_cadence_and_cache_age(self):
        for obs in by_second(pair("blind_cadence")[1]).values():
            self.assertIsNone(obs["self"]["cadence_rpm"])
            for peer in obs["sources"]:
                self.assertEqual(peer["counts"], [2, 0, 2])
                self.assertEqual(peer["sums"][1], 0)
                self.assertEqual(peer["ages"][2], 255)
                self.assertIsNone(peer["cadence_rpm"])
        ride = pair("two_off_front")[1]
        fault, = ride.faults
        rows = by_second(ride)
        before, during = [rows[t]["sources"][fault.source_id - 2]
                          for t in (fault.start_s - 1, fault.start_s)]
        self.assertIsNotNone(before["cadence_rpm"])
        self.assertEqual(during["cadence_rpm"], before["cadence_rpm"])
        self.assertEqual(during["counts"], [2, 0, 2])
        self.assertEqual(during["ages"][2], before["ages"][2] + 10)

    def test_loss_log_and_cache_never_fill_a_bucket(self):
        ride = pair("short_turns")[1]
        previous = {}
        seen = set()
        for row, log in cr.frames(ride):
            dropped = {e["source_id"]: e["packets"] for e in log if e["kind"] == "drop"}
            for src in row["observation"]["sources"]:
                sid = src["source_id"]
                lost = dropped.get(sid, [])
                count = 2 - len(lost)
                seen.add(count)
                self.assertEqual(src["counts"], [count] * 3)
                if count == 0:
                    self.assertEqual(src["sums"], [0, 0, 0])
                    self.assertEqual(src["power_w"], previous.get(sid, {}).get("power_w"))
                elif count == 1:
                    self.assertEqual(src["sums"][0], src["power_w"])
                    self.assertEqual(src["ages"][0], 6 if lost == [2] else 1)
                previous[sid] = src
        self.assertEqual(seen, {0, 1, 2})

    def test_rows_are_independent_and_loss_resets_cache(self):
        ride = pair("relay")[1]
        ride = replace(ride, faults=[cr.Fault("gap", 2, 2), cr.Fault("drop", 3, 3, 2)])
        rows = by_second(ride)
        peer = rows[3]["sources"][0]
        self.assertIsNone(peer["power_w"])
        self.assertEqual(peer["ages"], [255] * 4)
        rows[1]["sources"][0]["ages"][0] = 255
        self.assertEqual(rows[4]["sources"][0]["ages"][0], 1)
        events = cr.labels(ride)
        events[1]["leaders"].clear()
        self.assertTrue(events[1]["attack_ids"])
        self.assertTrue(cr.labels(ride)[1]["leaders"])


class FilesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "cases"

    def test_full_suite_cli_replay_and_isolation(self):
        with redirect_stdout(io.StringIO()), patch("radar.ride_sim.generate", side_effect=AssertionError), \
                patch("radar.ride_sim._plan", side_effect=AssertionError), \
                patch("radar.pipeline.Pipeline.update", side_effect=AssertionError):
            cr.main(["--seed", "0", "--out", str(self.root)])
            cr.main(["--check", str(self.root)])
        directories = sorted(self.root.iterdir())
        self.assertEqual(len(directories), 2 * len(cr.SCENARIOS))
        groups = {}
        for directory in directories:
            self.assertEqual({p.name for p in directory.iterdir()},
                             {"labels.jsonl", "observations.jsonl", "manifest.json"})
            manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(set(manifest), {"format_version", "seed", "config", "faults"})
            config = manifest["config"]
            groups.setdefault(config["scenario"], []).append(config["variant"])
            truth = read_lines(directory / "labels.jsonl")
            self.assertEqual([e["episode_id"] for e in truth], list(range(1, len(truth) + 1)))
            for e in truth:
                self.assertEqual(e["session_id"], config["session_id"])
                self.assertEqual(set(e), {"session_id", "episode_id", "kind", "start_s", "end_s",
                                          "leaders", "responders", "attack_ids"})
            path = directory / "observations.jsonl"
            for t, row in enumerate(observations(path), 1):
                self.assertEqual(set(row), {"second", "observation"})
                self.assertEqual(row["second"], t)
                self.assertEqual(row["observation"]["session_id"], config["session_id"])
            self.assertEqual(t, config["seconds"])
            if config["scenario"] == "resume" and config["variant"] == "positive":
                rows = list(observations(path))
                copy = deepcopy(rows)
                evidence = list(analyze_rows(rows))
                self.assertEqual(len(evidence), config["seconds"])
                self.assertEqual(rows, copy)
                json.dumps(evidence, allow_nan=False)
        for variants in groups.values():
            self.assertCountEqual(variants, ["positive", "negative"])

    def test_reproducible_bytes_and_refuse_existing_output(self):
        other = self.root.parent / "again"
        cr.write_suite(1, self.root, "relay")
        cr.write_suite(1, other, "relay")
        self.assertEqual(cr.validate(other, "relay"), 2)
        for f in self.root.glob("*/*"):
            self.assertEqual(f.read_bytes(), (other / f.relative_to(self.root)).read_bytes())
        with self.assertRaises(FileExistsError):
            cr.write_suite(0, self.root)
        self.assertEqual(cr.validate(self.root, "relay"), 2)
        with self.assertRaisesRegex(ValueError, "membership"):
            cr.validate(self.root)
        self.assertNotEqual(next(cr.frames(pair("relay", 1)[0]))[0]["observation"]["sources"],
                            next(cr.frames(pair("relay", 2)[0]))[0]["observation"]["sources"])

    def test_bad_seeds_cli_and_pair_rejected_before_creating_output(self):
        for seed in (-1, 2**32, True, None, 0.0):
            with self.assertRaises(ValueError):
                cr.write_suite(seed, self.root)
        for args in (["--seed", "-1", "--out", str(self.root)], ["--seed", "0"],
                     ["--seed", "0", "--pair", "no_pair", "--out", str(self.root)],
                     ["--check", str(self.root), "--out", str(self.root)]):
            with self.assertRaises(SystemExit) as error, redirect_stderr(io.StringIO()):
                cr.main(args)
            self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.root.exists())

    def test_validator_catches_leaks_and_corruption(self):
        cr.write_suite(0, self.root, "long_turns")
        folder = next(d for d in self.root.iterdir()
                      if any(e["attack_ids"] for e in read_lines(d / "labels.jsonl")))
        self.assertEqual(cr.validate(folder), 1)

        def reject(file, *variants):
            path = folder / file
            saved = path.read_text(encoding="utf-8")
            for name, variant in variants:
                with self.subTest(name=name):
                    path.write_text(variant, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        cr.validate(folder)
            path.write_text(saved, encoding="utf-8")

        rows = (folder / "observations.jsonl").read_text(encoding="utf-8")
        first, rest = rows.split("\n", 1)
        bad = []
        for key, value in (("seq", 65536), ("session_id", 0), ("action", "solo"),
                           ("seed", 0), ("complete", 1), ("seq_gap", float("nan"))):
            row = json.loads(first)
            row["observation"][key] = value
            bad.append((key, json.dumps(row) + "\n" + rest))
        for key, value in (("source_id", 1), ("counts", [0, 0, 0]), ("sums", [1, 2]),
                           ("ages", [-1, 1, 1, 1]), ("attack_ids", [])):
            row = json.loads(first)
            row["observation"]["sources"][0][key] = value
            bad.append((key, json.dumps(row) + "\n" + rest))
        reject("observations.jsonl", *bad, ("duplicate key", '{"second":1,' + rows[1:]),
               ("missing second", rest), ("duplicate row", first + "\n" + rows),
               ("extra line", rows + "\n"), ("truncated", first))
        events = read_lines(folder / "labels.jsonl")
        rotation, response = events
        mistakes = [("follower credited", dict(response, attack_ids=response["responders"])),
                    ("self", dict(response, leaders=[1])), ("bad interval", dict(response, end_s=1)),
                    ("wrong session", dict(response, session_id=0))]
        reject("labels.jsonl", *((name, json.dumps(rotation) + "\n" + json.dumps(e))
                                 for name, e in mistakes),
               ("merged intervals", json.dumps(response)))
        m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        reject("manifest.json", ("wrong seed", json.dumps(dict(m, seed=1))),
               ("fictitious faults", json.dumps(dict(m, faults=[{}]))))
        self.assertEqual(cr.validate(folder), 1)


if __name__ == "__main__":
    unittest.main()
