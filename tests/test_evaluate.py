"""Generated fixtures for the offline evaluator. No sibling plugins required."""

import csv
import io
import json
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr
from copy import deepcopy
from itertools import combinations_with_replacement, permutations
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from radar import evaluate as ev
from radar.pipeline import Pipeline
from radar.replay import FIXTURE, attack_demo, run
from radar.ride_sim import generate, write_run


def ride(n=10, peers=2, seed=0, **kwargs):
    return generate(dict(scenario="steady", seconds=n, peers=peers, **kwargs), seed)[0]


def label(start=1, end=10, sources=(2,), session=0, kind="solo", **kwargs):
    return dict(session_id=session, start_s=start, end_s=end, kind=kind,
                attack_ids=list(sources), **kwargs)


def alert(obs, kind, ids, eid=1):
    return dict(type=kind, session_id=obs["session_id"], mode="demo", seq=obs["seq"],
                edge_tick_ms=obs["edge_tick_ms"], source_ids=ids, alert_id=eid, reasons=[])


def decision(schedule):
    class Decision:
        def update(self, obs, signals, rotation):
            action = schedule.get(obs["edge_tick_ms"] // 1000)
            return [alert(obs, *action)] if action else []
    return Decision


def rotation(state, *sources):
    return dict(state=state, score=None if state == "unknown" else .8,
                source_ids=list(sources), reasons=[])


def score(rows, labels, **kwargs):
    return ev.evaluate_ride(rows, labels, **kwargs).summary()


class EventTests(unittest.TestCase):
    def test_overlapping_earliest_deadline_and_stable_order(self):
        windows = [ev.Window.parse(i, lab) for i, lab in enumerate(
            [label(1, 8), label(2, 3), label(2, 3)], 1)]
        events = [ev.Prediction(t, 0, 2, "attack", n)
                  for n, t in enumerate([8, 3, 2, 3, 9])]
        targets, hits, extra = ev.match(windows, events)
        self.assertEqual(len(targets), 3)
        self.assertEqual({key: e.event_id for key, e in hits.items()},
                         {(2, 2): 2, (3, 2): 1, (1, 2): 3})
        self.assertEqual([e.second for e in extra], [8, 9])

    def test_overlaps_exhaustive_three_seconds(self):
        # All multisets of three intervals and three predictions over 1..3.
        # Exhaustive assignments give a reference independent of the heap.
        times = (1, 2, 3)
        windows = list(combinations_with_replacement(times, 2))
        for intervals in combinations_with_replacement(windows, 3):
            truth = [ev.Window.parse(i, label(a, b)) for i, (a, b) in enumerate(intervals)]
            for seconds in combinations_with_replacement(times, 3):
                best = max(sum(a <= t <= b for (a, b), t in zip(intervals, order))
                           for order in permutations(seconds))
                events = [ev.Prediction(t, 0, 2, "attack") for t in seconds]
                _, hits, extras = ev.match(truth, events)
                self.assertEqual((len(hits), len(extras)), (best, 3 - best))

    def test_inclusive_bounds_wrong_source_early_late_duplicate(self):
        plan = {1: ("solo", [2]), 2: ("joint", [2, 3]), 3: ("solo", [2]),
                4: ("solo", [4]), 5: ("solo", [3]), 8: ("solo", [2])}
        labels = [label(2, 4, (2, 3), kind="joint"), label(4, 4, (5,)), label(7, 8)]
        result = score(ride(peers=4), labels, decision_factory=decision(plan))
        f = result["models"]["decision"]["all"]["formal"]
        self.assertEqual((f["tp"], f["fp"], f["fn"]), (3, 4, 1))
        self.assertEqual(f["fp_context"]["duplicate"], 1)
        self.assertEqual(f["delay"], dict(n=3, median_s=0, p95_s=1))
        self.assertEqual(f["precision"], 3 / 7)
        self.assertEqual(f["recall"], .75)
        self.assertEqual(f["fp_per_ride_hour"], 4 * 3600 / 10)
        self.assertEqual(result["raw"]["decision"]["joint"], 1)

    def test_hint_upgrade_and_non_attacks(self):
        plan = {1: ("hint", [2]), 2: ("solo", [2]), 3: ("group", [2, 3]),
                4: ("response", [3]), 6: ("hint", [3], 2), 7: ("cancel", [], 2)}
        labels = [label(1, 4), label(5, 8, (3,))]
        out = []
        result = score(ride(), labels, decision_factory=decision(plan), emit=out.append)
        d = result["models"]["decision"]["all"]
        self.assertEqual(d["hint"]["tp"], 2)
        self.assertEqual(d["formal"]["tp"], 1)
        self.assertEqual(d["formal"]["fp"], 0)
        self.assertEqual(d["formal"]["fn"], 1)
        self.assertEqual(d["formal"]["delay"]["median_s"], 1)
        self.assertEqual(d["first_delay"], dict(n=2, median_s=.5, p95_s=1))
        formal = [e for e in out if e["level"] == "formal" and e["model"] == "decision"]
        self.assertEqual([(e["first_delay_s"], e["delay_s"]) for e in formal], [(0, 1), (1, None)])
        self.assertEqual([e["kind"] for e in out if e["level"] == "other"],
                         ["group", "response", "cancel"])

    def test_session_and_outer_second(self):
        rows = ride()
        for row in rows[3:]:
            row["observation"]["session_id"] = "new"
        rows[4]["observation"]["edge_tick_ms"] = 77000
        plan = {4: ("solo", [2]), 77: ("solo", [3])}
        labels = [label(4, 6), label(5, 5, (3,), session="new")]
        m = score(rows, labels, decision_factory=decision(plan))["models"]["decision"]
        f = m["all"]["formal"]
        self.assertEqual((f["tp"], f["fp"], f["fn"]), (1, 1, 1))
        self.assertEqual(f["delay"]["median_s"], 0)
        self.assertEqual(m["observable"]["formal"]["targets"], 1)

    def test_alert_with_old_session_is_extra(self):
        class Wrong:
            def update(self, obs, signals, rot):
                return [dict(alert(obs, "solo", [2]), session_id=1)]
        f = score(ride(1), [label(1, 1, session=1)], decision_factory=Wrong)
        d = f["models"]["decision"]["all"]["formal"]
        self.assertEqual((d["tp"], d["fp"], d["fn"]), (0, 1, 1))
        self.assertEqual(d["fp_context"]["wrong_session"], 1)

    def test_no_targets_undefined_and_true_zero(self):
        m = score(ride(), [])["models"]["v2"]["all"]
        self.assertIsNone(m["formal"]["precision"])
        self.assertIsNone(m["formal"]["recall"])
        self.assertIsNone(m["first_delay"]["p95_s"])
        self.assertEqual(m["formal"]["fp_per_ride_hour"], 0)
        d = score(ride(), [], decision_factory=decision({1: ("solo", [2])}))
        result = d["models"]["decision"]["all"]["formal"]
        self.assertEqual(result["precision"], 0)
        self.assertIsNone(result["recall"])
        json.dumps(d, allow_nan=False)

    def test_p95_and_micro_aggregation(self):
        self.assertEqual(ev.delays(range(1, 21)), dict(n=20, median_s=10.5, p95_s=19))
        all_runs = ev.Totals(decision=True)
        for n, plan in [(10, {2: ("joint", [2, 3])}), (20, {10: ("solo", [3])})]:
            all_runs.merge(ev.evaluate_ride(ride(n), [label(1, 10, (2, 3))],
                                            decision_factory=decision(plan)))
        f = all_runs.summary()["models"]["decision"]["all"]["formal"]
        self.assertEqual(f["delay"], dict(n=3, median_s=1, p95_s=9))
        self.assertEqual(f["recall"], .75)

    def test_raw_counts_independent_of_matching(self):
        class Repeating(Pipeline):
            def update(self, obs):
                sig = super().update(obs)
                sig["individual"] = [dict(type="attack", source_id=2, session_id=0)]
                return sig
        result = score(ride(3), [label(1, 2)], pipeline_factory=Repeating)
        self.assertEqual(result["raw"]["v2_inside"], 2)
        self.assertEqual(result["raw"]["v2_other"], 1)
        f = result["models"]["v2"]["all"]["formal"]
        self.assertEqual((f["tp"], f["fp"], f["fn"]), (1, 2, 0))


class ReplayTests(unittest.TestCase):
    def test_protocol_demo_and_real_drop(self):
        spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
        spec.update(seconds=90, events={str(t): "surge" if 61 <= t <= 70 else "cruise"
                                        for t in range(1, 91)})
        spec["events"]["55"] = "drop"
        for missed, rows in enumerate((attack_demo(), run(2, spec, attack=True))):
            details = []
            m = score(rows, [label(61, 70, session=spec["start_session"])], emit=details.append)
            self.assertEqual(m["coverage"]["frame_unavailable_s"], missed)
            self.assertEqual(m["models"]["v1"]["all"]["formal"]["fn"], missed)
            self.assertEqual(m["raw"]["group"]["uncertain"], 1)
            found = {(e["model"], e["level"]): e["second"] for e in details}
            self.assertEqual(found["v1", "formal"], None if missed else 63)
            self.assertEqual(found["v2", "hint"], 62)
            self.assertEqual(found["v2", "formal"], 63)

    def test_same_episode_number_across_two_sources_and_wrap(self):
        rows, labels = generate(dict(scenario="joint", seq_start=65474, seconds=120), 0)
        self.assertEqual([r["observation"]["seq"] for r in rows[61:63]], [65535, 0])
        events = []
        result = score(rows, labels, emit=events.append)
        hits = [e for e in events if e["model"] == "v2" and e["level"] == "formal"]
        self.assertEqual([(e["source_id"], e["event_id"], e["second"]) for e in hits],
                         [(2, 1, 63), (3, 1, 63)])
        self.assertEqual(result["coverage"]["ignored_seq_s"], 0)
        self.assertEqual(result["coverage"]["v2"]["cold_peer_s"], 62 * 4)
        self.assertEqual(result["coverage"]["v2_hint"]["cold_peer_s"], 61 * 4)

    def test_repeated_and_late_frames_do_not_count_as_samples(self):
        rows = ride(6, seq_start=65534)
        for row, seq in zip(rows, [65534, 65535, 65535, 65534, 0, 1]):
            row["observation"]["seq"] = seq
        d = score(rows, [label(3, 4)], decision_factory=decision(
            {3: ("solo", [2]), 4: ("solo", [2])}))
        self.assertEqual(d["coverage"]["ignored_seq_s"], 2)
        self.assertEqual(d["coverage"]["valid_power_peer_s"], 8)
        self.assertEqual(d["raw"]["decision"]["solo"], 0)
        self.assertEqual(d["models"]["decision"]["observable"]["formal"]["targets"], 0)

    def test_cache_missing_zero_and_invalid_peers(self):
        rows = ride(7, peers=1, faults=[
            dict(kind=k, start_s=i) for i, k in enumerate(
                ("drop", "stale", "zero", "offline"), 2)])
        self.assertIsNotNone(rows[1]["observation"]["sources"][0]["power_w"])
        rows[5]["observation"]["sources"] *= 2
        rows[6]["observation"]["sources"][0]["role"] = "self"
        labels = [label(i, i) for i in range(1, 8)]
        out = []
        m = score(rows, labels, emit=out.append)
        self.assertEqual([e["observed_s"] for e in out if e["model"] == "v1"],
                         [1, 0, 0, 1, 0, 0, 0])
        self.assertEqual(m["coverage"]["missing_power_peer_s"], 5)
        self.assertEqual(m["coverage"]["v1"]["cold_peer_s"], 2)
        self.assertEqual(m["models"]["v2"]["all"]["formal"]["fn"], 7)
        self.assertEqual(m["models"]["v2"]["observable"]["formal"]["fn"], 2)

    def test_all_effort_hidden_and_no_data(self):
        for fault in ("offline", "stale", "drop", "reconnect"):
            with self.subTest(fault=fault):
                rows, labs = generate(dict(public=True, peers=1, faults=[
                    dict(kind=fault, start_s=61, end_s=70)]), 42)
                m = score(rows, labs)["models"]["v2"]
                self.assertEqual(m["all"]["formal"]["fn"], 1)
                self.assertIsNone(m["observable"]["formal"]["recall"])
        c = score(ride(2, faults=[dict(kind="gap", start_s=1, end_s=2)]), [],
                  roster=(2, 3))["coverage"]
        self.assertEqual(c["frame_unavailable_peer_s"], 4)
        self.assertEqual(c["v1"]["cold_peer_s"], 0)
        self.assertIsNone(c["v1"]["cold_fraction_of_valid"])

    def test_gap_vs_disconnect_and_pause(self):
        for fault, cold, expected in [("gap", 61, 1), ("reconnect", 89, 0), ("pause", 89, 0)]:
            rows, labs = generate(dict(public=True, peers=1, faults=[
                dict(kind=fault, start_s=55)]), 42)
            m = score(rows, labs)
            c = m["coverage"]
            self.assertEqual((c["frame_unavailable_s"], c["valid_power_peer_s"]), (1, 89))
            self.assertEqual(c["v1"]["cold_peer_s"], 89)
            self.assertEqual(c["v2"]["cold_peer_s"], cold)
            self.assertEqual(c["v2"]["cold_fraction"], cold / 90)
            self.assertEqual(m["raw"]["v2_inside"], expected)

    def test_model_inputs_order_snapshots_and_resets(self):
        log = []

        class Rot:
            def reset(self):
                log.append("reset-r")

            def update(self, obs, signals):
                self_test.assertFalse(set(obs) & {"seed", "action", "labels", "second", "scenario"})
                self_test.assertEqual(set(signals), {"v1", "individual", "profiles", "group", "changes"})
                self_test.assertTrue(all(isinstance(v, list) for v in signals.values()))
                log.append("r-" + obs["state"])
                return rotation("possible", 2)

        class Engine:
            def reset(self):
                log.append("reset-d")

            def update(self, obs, signals, rot):
                self_test.assertEqual(rot, rotation("possible", 2))
                log.append("d-" + obs["state"])
                return []

        self_test = self
        rows = ride(6, faults=[dict(kind=k, start_s=i) for i, k in enumerate(
            ["gap", "pause", "reconnect"], 2)])
        rows[-1]["observation"]["session_id"] = 1
        rows[0].update(action="private", labels=[label()], seed=44, scenario="solo")
        original = deepcopy(rows)
        result = score(rows, [], decision_factory=Engine, rotation_factory=Rot)
        self.assertEqual(rows, original)
        self.assertEqual(log, ["r-ok", "d-ok", "r-gap", "d-gap", "r-paused", "d-paused",
                               "r-disconnected", "d-disconnected", "reset-r", "reset-d",
                               "r-ok", "d-ok", "reset-r", "reset-d", "r-ok", "d-ok"])
        self.assertEqual(result["rotation"]["nonrotation_flagged_s"], 6)

    def test_rotation_interval_delay_and_misdirected_suppression(self):
        class Rot:
            def update(self, obs, signals):
                t = obs["edge_tick_ms"] // 1000
                if t in (2, 6, 7):
                    return rotation("likely", 2)
                if t in (3, 5, 9):
                    return rotation("possible", 3)
                return rotation("unknown")

        labels = [label(1, 3), label(4, 7, (), kind="rotation"),
                  label(9, 10, (), kind="rotation")]
        out = []
        r = score(ride(), labels, rotation_factory=Rot, emit=out.append)["rotation"]
        self.assertEqual((r["intervals"], r["detected"], r["missed"]), (2, 1, 1))
        self.assertEqual(r["delay"], dict(n=1, median_s=2, p95_s=2))
        self.assertEqual(r["false_likely_s"], 1)
        self.assertEqual(r["flagged_fraction"], 2 / 4)
        self.assertEqual(r["attack_risk_fraction"], 1 / 3)
        self.assertEqual(r["flagged_interval_fraction"], 1)
        self.assertEqual([e["second"] for e in out if e["level"] == "interval"], [6, None])

    def test_invalid_rotation_rejected(self):
        class Broken:
            def update(self, obs, signals):
                return dict(rotation("likely"), score=float("nan"))
        with self.assertRaises(ValueError):
            score(ride(), [], rotation_factory=Broken)

    def test_reject_bad_ticks_trace_and_labels(self):
        bad = ride()
        bad[0]["observation"]["mode"] = "live"
        for rows, truth in [([], []), (ride()[1:], []), (bad, []),
                            (ride(), [label(5, 4)]), (ride(), [label(1, 11)]),
                            (ride(), [label(sources=(2, 2))])]:
            with self.assertRaises(ValueError):
                score(rows, truth)


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"

    def cli(self, *args):
        return ev.main(["--out", str(self.out), *map(str, args)])

    def error(self, *args):
        output = io.StringIO()
        with redirect_stderr(output), self.assertRaises(SystemExit) as exc:
            self.cli(*args)
        self.assertEqual(exc.exception.code, 2)
        return output.getvalue()

    def test_full_regression_original_counts_and_artifact_consistency(self):
        expected = {
            "steady": (0, 0, {}),
            "solo": (10, 0, dict(solo=10)),
            "joint": (20, 0, dict(joint=10)),
            "group": (0, 31, dict(group=10)),
            "climb": (0, 1, dict(group=4, joint=6, response=10)),
            "corner": (0, 0, dict(solo=3, joint=5, group=2, response=16)),
            "coast": (0, 0, dict(group=9, joint=1, response=4)),
            "rotation": (0, 43, dict(solo=29, response=40)),
            "sprint": (0, 40, dict(group=10)),
            "response": (10, 30, dict(solo=10, response=28)),
        }
        result = self.cli("--seeds", "0:10", "--seconds", 120, "--peers", 4)
        summary = json.loads((self.out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(result, summary)
        self.assertEqual(set(summary["splits"]), {"regression"})
        self.assertEqual(summary["versions"]["interface"], 1)
        self.assertEqual(len(summary["versions"]["sha256"]["radar.evaluate"]), 64)
        split = result["splits"]["regression"]
        self.assertEqual(split["ride_seconds"], 12000)
        self.assertEqual(set(split["raw_by_scenario"]), set(expected))
        for scenario, (inside, other, group) in expected.items():
            row = split["raw_by_scenario"][scenario]
            self.assertEqual((row["v2_inside"], row["v2_other"]), (inside, other), scenario)
            self.assertEqual({k: v for k, v in row["group"].items() if v}, group, scenario)
        self.assertEqual({p.name for p in self.out.iterdir()},
                         {"report.md", "summary.json", "rides.csv", "matches.jsonl"})
        with (self.out / "rides.csv").open(encoding="utf-8", newline="") as stream:
            table = list(csv.DictReader(stream))
        self.assertEqual(len(table), 100)
        self.assertEqual(len(set(r["ride_id"] for r in table)), 100)
        self.assertEqual(table[0]["models.v1.all.formal.precision"], "null")
        details = [json.loads(s) for s in
                   (self.out / "matches.jsonl").read_text(encoding="utf-8").splitlines()]
        for model in ("v1", "v2"):
            formal = split["models"][model]["all"]["formal"]
            counts = Counter(e["result"] for e in details
                             if e["model"] == model and e["level"] == "formal")
            for key in ("tp", "fp", "fn"):
                self.assertEqual(formal[key], counts[key.upper()])
                self.assertEqual(formal[key], sum(int(r[f"models.{model}.all.formal.{key}"])
                                                  for r in table))
            self.assertEqual(formal["tp"], 40)
            self.assertEqual(formal["fp_context"]["responder"], 30)
            self.assertEqual(formal["fp_context"]["group"], 31)
        self.assertIn("首警", (self.out / "report.md").read_text(encoding="utf-8"))

    def test_split_seeds_mixed_range_not_pooled(self):
        result = self.cli("--scenario", "steady", "--seconds", 1, "--seeds", "9:101")
        self.assertEqual({k: v["rides"] for k, v in result["splits"].items()},
                         dict(regression=1, exploratory=90, holdout=1))

    def test_external_rides_never_share_truth_or_warmup(self):
        a, b = self.root / "a", self.root / "b"
        write_run(dict(public=True, peers=1), 42, a)
        write_run(dict(scenario="steady", peers=1, seconds=90), 42, b)
        (a / "labels.jsonl").rename(b / "new.jsonl")
        (b / "new.jsonl").replace(b / "labels.jsonl")
        (a / "labels.jsonl").write_text("", encoding="utf-8")
        before = [p.read_bytes() for p in (a / "observations.jsonl", b / "labels.jsonl")]
        data = self.cli("--input", a, "--external", b)
        self.assertEqual(set(data["splits"]), {"external"})
        self.assertEqual(len(data["config"]["input_sha256"]), 2)
        split = data["splits"]["external"]
        self.assertEqual(split["coverage"]["v2"]["cold_peer_s"], 124)
        f = split["models"]["v2"]["all"]["formal"]
        self.assertEqual((f["tp"], f["fp"], f["fn"]), (0, 1, 1))
        self.assertEqual(before, [p.read_bytes() for p in
                                  (a / "observations.jsonl", b / "labels.jsonl")])

    def test_no_overwrite_even_empty_directory_or_file(self):
        self.out.mkdir()
        self.assertIn("overwrite", self.error())
        self.assertEqual(list(self.out.iterdir()), [])
        self.out = self.root / "file"
        self.out.write_bytes(b"original")
        self.assertIn("overwrite", self.error("--decision"))
        self.assertEqual(self.out.read_bytes(), b"original")

    def test_invalid_input_no_partial_output(self):
        for seeds in ["a", "1:1", "-1:2", "5:3", "0:4294967297"]:
            self.assertIn("seeds", self.error("--seeds", seeds))
        self.assertIn("simulation", self.error("--input", self.root, "--seconds", 9))
        self.assertIn("observations", self.error("--input", self.root))
        for invalid in ("NaN", "Infinity", "1e9999"):
            (self.root / "observations.jsonl").write_text('{"second":' + invalid + '}\n',
                                                        encoding="utf-8")
            (self.root / "labels.jsonl").write_bytes(b"")
            self.assertIn("non-finite", self.error("--input", self.root))
        self.assertFalse(self.out.exists())

    def test_missing_plugins_only_on_request(self):
        missing = {f"radar.{k}": None for k in
                   ("decision", "decision_engine", "rotation", "rotation_detector")}
        with patch.dict(sys.modules, missing):
            for flag in ("--decision", "--rotation"):
                self.assertIn(f"{flag} requires", self.error(flag))
                self.assertFalse(self.out.exists())
            result = self.cli("--seeds", "0:1", "--seconds", 1)
            self.assertEqual(set(result["splits"]["regression"]["models"]), {"v1", "v2"})

    def test_cli_plugin_injection_and_new_instance_per_ride(self):
        instances = []
        states = []

        class Engine:
            def __init__(self):
                instances.append(self)

            def update(self, obs, sig, rot):
                states.append(rot["state"])
                return [alert(obs, "joint", [2, 3])] if obs["seq"] == 1 else []

        class Detector:
            def update(self, obs, sig):
                return rotation("likely", 2)

        d, r = ModuleType("radar.decision"), ModuleType("radar.rotation")
        d.DecisionEngine, r.RotationDetector = Engine, Detector
        with patch.dict(sys.modules, {"radar.decision": d, "radar.rotation": r}):
            args = ["--scenario", "steady", "--seeds", "0:2", "--seconds", 2]
            result = self.cli("--decision", *args)
            self.assertEqual(states, ["unknown"] * 4)
            self.assertEqual(len(instances), 2)
            self.assertNotIn("rotation", result["splits"]["regression"])
            self.out = self.root / "both"
            data = self.cli("--decision", "--rotation", *args)["splits"]["regression"]
            self.assertEqual(states[4:], ["likely"] * 4)
            self.assertEqual(data["rotation"]["false_likely_s"], 4)
            self.assertIsNone(data["rotation"]["delay"]["median_s"])
            self.assertEqual(data["models"]["decision"]["all"]["formal"]["fp"], 4)
            self.out = self.root / "rot"
            result = self.cli("--rotation", *args)
            self.assertNotIn("decision", result["splits"]["regression"]["models"])
            self.assertEqual(len(instances), 4)


if __name__ == "__main__":
    unittest.main()
