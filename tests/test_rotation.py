"""Offline fixtures and reproducible measurements. No recordings required."""

import copy
import json
import random
import sys
import unittest
from collections import Counter
from statistics import median

from radar.pipeline import Pipeline
from radar.ride_sim import generate
from radar.replay import attack_demo
from radar.rotation import RotationDetector


def _blank():
    return dict(v1=[], individual=[], group=[], changes=[], profiles=[])


def _plan(order, lengths, space=0, first=61):
    """Intervals are inclusive. Negative space gives intentional overlap."""
    pulls = []
    t = first
    for i, rider in enumerate(order):
        duration = lengths if isinstance(lengths, int) else lengths[i]
        pulls.append((rider, t, t + duration - 1))
        t += duration + space
    return pulls


def _make(seed, riders, pulls, attacks=(), *, ramp=False):
    """An independent generator. None denotes aligned native self; add a spectator."""
    rng = random.Random(seed)
    peers = [k for k in riders if k is not None]
    spectator = next(i for i in range(254, 0, -1) if i not in peers)
    peers.append(spectator)
    profile = {k: (rng.randint(145, 255), rng.randint(65, 130), rng.randint(70, 95))
               for k in peers + [None]}
    common = 0
    rows = []
    end = max(b for _, _, b in list(pulls) + list(attacks)) + 12
    for second in range(1, end + 1):
        common = .88 * common + rng.gauss(0, 2)
        obs = dict(session_id="custom", mode="demo", edge_tick_ms=1000 * second,
                   seq=second, seq_gap=0, state="ok", complete=True, scan_ok=True,
                   truncated=False, self_binding="confirmed", aligned=True, sources=[])
        for key, (base, effort, cadence) in profile.items():
            power = base + common + rng.gauss(0, 4)
            rpm = cadence + rng.gauss(0, 1)
            for rider, a, b in pulls:
                if key == rider and a <= second <= b:
                    fraction = .55 if ramp and second in (a, b) else 1
                    power += fraction * effort + rng.gauss(0, 3)
                    rpm += 6
            for rider, a, b in attacks:
                if key == rider and a <= second <= b:
                    power, rpm = base + 235 + rng.gauss(0, 6), cadence + 18
            p, c = round(power), round(rpm)
            if key is None:
                obs["self"] = dict(power_w=p, cadence_rpm=c, timer_state="running",
                                   edge_ms=1000 * second)
            else:
                obs["sources"].append(dict(source_id=key, visible=True, role="peer",
                                           sums=[p * 2, c * 2, -94], counts=[2, 2, 2],
                                           power_w=p + 2, cadence_rpm=c + 1))
        rng.shuffle(obs["sources"])
        rows.append(dict(second=second, observation=obs))
    return rows


def _source(row, key):
    return next(z for z in row["observation"]["sources"] if z["source_id"] == key)


def _run(rows, pipeline=False, config=None):
    d = RotationDetector(config)
    pipe = Pipeline() if pipeline else None
    answers, formal = {}, []
    for row in rows:
        t, obs = row["second"], row["observation"]
        sig = pipe.update(obs) if pipe else _blank()
        answers[t] = d.update(obs, sig)
        formal.extend((t, e["source_id"]) for e in sig["individual"] if e["type"] == "attack")
    return answers, formal


def _pairs(intervals):
    return {(s, k) for k, a, b in intervals if k is not None for s in range(a, b + 1)}


def _listed(answers):
    return {(t, k) for t, x in answers.items() for k in x["source_ids"]}


def _regular(seed, kind):
    """The test plan is hidden from the detector. The first lap is defined here."""
    if kind == "original":
        rows, labels = generate(dict(scenario="rotation", peers=4, seconds=120), seed)
        event = labels[0]
        line = event["leaders"] + [None]
        # Ground truth follows ride_sim._action, including its final partial cycle.
        pulls = [(k, s, min(s + 4, event["end_s"]))
                 for k, s, _ in _plan(line * 2, 5, first=event["start_s"])
                 if s <= event["end_s"]]
        return rows, pulls, pulls[:len(line)]

    n, duration = {"short": (2, 3), "medium": (4, 11), "long": (8, 30),
                   "mixed": (8, 12)}.get(kind, (4, 8))
    rng = random.Random(seed)
    line = rng.sample(range(1, 240), n)
    if kind == "native":
        line[1] = None
    order = line * 4
    if kind == "reorder":
        order[6], order[7] = order[7], order[6]
    if kind == "skip":
        del order[9]
    if kind == "tempo":
        duration = [4] * 8 + [15] * 4 + [6] * 4
    if kind == "mixed":
        duration = [rng.randint(3, 30) for _ in order]
    space = {"overlap": -2, "interval": 2}.get(kind, 0)
    pulls = _plan(order, duration, space)
    rows = _make(seed, line, pulls, ramp=kind == "mixed")
    if kind == "outage":
        key, a, _ = pulls[8]
        for row in rows[a:a + 4]:
            row["observation"]["sources"].remove(_source(row, key))
    return rows, pulls, pulls[:n]


def _counter(seed, kind):
    """Attack intervals mark intent, independently of the observed power."""
    line = random.Random(seed).sample(range(1, 240), 4)
    pulls = _plan(line * 4, 8)
    key, a, b = pulls[8]
    if kind == "mid":
        attacks = [(key, a + 3, b + 3)]
    elif kind == "entry":
        attacks = [(key, a, b)]
    elif kind == "other":
        attacks = [(line[2], a + 2, b + 3)]
    elif kind == "chase":
        attacks = [(k, 61 + i * 3, 78 + i * 3) for i, k in enumerate(line)]
        return _make(seed, line, attacks), attacks
    elif kind == "one_pass":
        attacks = _plan(line, 7)
        return _make(seed, line, attacks), attacks
    elif kind == "same":
        # Same readings as the planned turn, opposite latent intention.
        attacks = [(key, a, b)]
        return _make(seed, line, pulls), attacks
    elif kind == "longer":
        attacks = [(key, a, b + 12)]
        return _make(seed, line, pulls[:8] + attacks), attacks
    elif kind in ("second_step", "mild"):
        attacks = [(key, a + 3, b)]
        rows = _make(seed, line, pulls)
        for t in range(a + 3, b + 1):
            src = _source(rows[t - 1], key)
            src["sums"][0] += 2 * (68 if kind == "second_step" else 35)
            src["counts"][1] = 0
        return rows, attacks
    else:
        raise ValueError(kind)
    return _make(seed, line, pulls, attacks), attacks


class RotationTest(unittest.TestCase):
    def test_rotation_matrix(self):
        for n in (2, 4, 8):
            for length in (3, 7, 16, 30):
                with self.subTest(n=n, length=length):
                    line = random.Random(0).sample(range(1, 255), n)
                    pulls = _plan(line * 3, length)
                    answers, _ = _run(_make(0, line, pulls))
                    self.assertEqual(_listed(answers), _pairs(pulls[n:]))
                    self.assertFalse(any(x["state"] in ("possible", "likely")
                                         for s, x in answers.items() if s < pulls[2][1]))
                    self.assertIn("stable_period", answers[pulls[-1][2]]["reasons"])
                    self.assertEqual(answers[pulls[-1][2] + 1]["state"], "none")

    def test_one_exchange_and_isolated_spikes(self):
        line = [1, 62]
        for pulls in (_plan(line, 9), _plan(line * 6, 2), _plan(line * 4, 6, 4),
                      _plan([1] * 6, 8, 1)):
            ans, _ = _run(_make(3, line, pulls))
            self.assertTrue(all(x["state"] in ("none", "unknown") for x in ans.values()))

    def test_disruptions_recover(self):
        for kind in ("interval", "overlap", "tempo", "skip", "reorder", "outage"):
            with self.subTest(kind=kind):
                rows, pulls, _ = _regular(3, kind)
                ans, _ = _run(rows)
                listed = _listed(ans)
                self.assertTrue(listed <= _pairs(pulls))
                self.assertTrue(listed & _pairs(pulls[-2:]))
                if kind in ("skip", "reorder"):
                    self.assertIn(["handoff", "order_change"], [x["reasons"] for x in ans.values()])
                if kind == "outage":
                    key, a, _ = pulls[8]
                    self.assertEqual(ans[a + 1]["state"], "unknown")
                    self.assertFalse(any(key in ans[t]["source_ids"] for t in range(a + 1, a + 5)))
                if kind == "tempo":
                    self.assertIn("overdue", ans[pulls[8][2]]["reasons"])

    def test_me_and_unaligned(self):
        line = [1, None]
        turns = _plan(line * 4, 6)
        rows = _make(1, line, turns)
        for row in rows:
            obs = row["observation"]
            obs["sources"] = [_source(row, 1), dict(_source(row, 1), role="self", source_id=32)]
        ans, _ = _run(rows)
        self.assertEqual(_listed(ans), _pairs(turns[2:]))
        self.assertIn("self_pull", ans[turns[3][1]]["reasons"])
        for row in rows:
            row["observation"]["aligned"] = False
        self.assertEqual({x["state"] for x in _run(rows)[0].values()}, {"unknown"})

    def test_spectator_and_native_not_required(self):
        line = [254, 1]
        pulls = _plan(line * 5, 6)
        rows = _make(5, line, pulls)
        for r in rows:
            r["observation"].update(aligned=False, self=None)
            for src in r["observation"]["sources"]:
                src["counts"][1] = 0
        self.assertEqual(_listed(_run(rows)[0]), _pairs(pulls[2:]))

    def test_original_and_pipeline_immutability(self):
        rows, pulls, lap = _regular(42, "original")
        snapshot = copy.deepcopy(rows)
        detector, pipe = RotationDetector(), Pipeline()
        saved, answers = [], {}
        for r in rows:
            obs = r["observation"]
            signals = pipe.update(obs)
            before = copy.deepcopy(signals)
            x = detector.update(obs, signals)
            self.assertEqual(signals, before)
            self.assertEqual(set(x), {"state", "score", "source_ids", "reasons"})
            self.assertEqual(x["source_ids"], sorted(set(x["source_ids"])))
            if x["state"] == "unknown":
                self.assertIsNone(x["score"])
            else:
                self.assertTrue(0 <= x["score"] <= 1)
            answers[r["second"]] = x
            saved.append(copy.deepcopy(x))
        self.assertEqual(rows, snapshot)
        self.assertEqual(list(answers.values()), saved)
        self.assertEqual(_listed(answers), _pairs(pulls) - _pairs(lap))
        self.assertEqual(answers, _run(rows)[0])
        json.dumps(answers, allow_nan=False)

    def test_held_output_cannot_influence_future(self):
        rows, _, _ = _regular(2, "short")
        expected, _ = _run(rows)
        d = RotationDetector()
        for r in rows:
            ans = d.update(r["observation"], _blank())
            self.assertEqual(ans, expected[r["second"]])
            ans["reasons"].clear()
            ans["source_ids"].append(12)

    def test_wrap_duplicates_and_late(self):
        rows, _, _ = _regular(1, "medium")
        expected, _ = _run(rows)
        d = RotationDetector()
        for i, r in enumerate(rows):
            obs = r["observation"]
            obs["seq"] = (65536 - 108 + i) % 65536
            self.assertEqual(d.update(obs, _blank()), expected[i + 1])
            for old in (obs, rows[max(0, i - 3)]["observation"]):
                self.assertEqual(d.update(old, _blank())["state"], "unknown")

    def test_explicit_implicit_gap_once(self):
        rows, pulls, _ = _regular(0, "medium")
        key, a, _ = pulls[5]
        for numbered in (True, False):
            for explicit in (True, False):
                d = RotationDetector()
                for row in rows[:a]:
                    d.update(row["observation"], _blank())
                if explicit:
                    gap = dict(state="gap", seq=a + 1 if numbered else None,
                               edge_tick_ms=(a + 1) * 1000)
                    self.assertEqual(d.update(gap, _blank())["state"], "unknown")
                    self.assertEqual(d.update(gap, _blank())["reasons"], ["out_of_order"])
                    if numbered:
                        self.assertEqual(d.update(rows[a]["observation"], _blank())["state"], "unknown")
                after = dict(rows[a + 1]["observation"], seq_gap=1)
                self.assertEqual(d.update(after, _blank())["source_ids"], [key])
                after.update(seq=after["seq"] + 3, seq_gap=2)
                self.assertEqual(d.update(after, _blank())["state"], "unknown")

    def test_reset_session_trust_and_pause(self):
        rows, pulls, _ = _regular(0, "short")
        t = pulls[4][1]
        for patch in (dict(session_id="different"), dict(mode="live"), dict(state="paused"),
                      dict(state="disconnected", seq=None), dict(self_binding="unknown"),
                      dict(complete=False), dict(scan_ok=False), dict(truncated=True), None):
            d = RotationDetector()
            for row in rows[:t]:
                x = d.update(row["observation"], _blank())
            self.assertEqual(x["state"], "likely")
            if patch is None:
                d.reset()
            else:
                bad = dict(rows[t]["observation"], **patch)
                self.assertEqual(d.update(bad, _blank())["state"], "unknown")
            self.assertEqual(d.update(rows[t + 1]["observation"], _blank())["state"], "unknown")

    def test_missing_cached_nonfinite_duplicate_and_zero(self):
        rows, turns, _ = _regular(2, "medium")
        key, t, _ = turns[5]
        for issue in ("empty", "nan", "inf", "duplicate", "hidden", "zero", "missing"):
            obs = copy.deepcopy(rows[t]["observation"])
            src = _source({"observation": obs}, key)
            if issue == "empty":
                src["counts"][0] = 0
            elif issue == "duplicate":
                obs["sources"].append(dict(src))
            elif issue == "zero":
                src["sums"][0] = 0
            elif issue == "hidden":
                src["visible"] = False
            elif issue == "missing":
                obs["sources"].clear()
            else:
                src["sums"][0] = float(issue)
            d = RotationDetector()
            for row in rows[:t]:
                d.update(row["observation"], _blank())
            x = d.update(obs, _blank())
            json.dumps(x, allow_nan=False)
            self.assertFalse(x["source_ids"])
            self.assertEqual(x["state"], "none" if issue == "zero" else "unknown")

    def test_attack_release(self):
        for kind in ("mid", "entry", "other", "second_step", "chase", "one_pass"):
            with self.subTest(kind=kind):
                rows, attacks = _counter(0, kind)
                ans, _ = _run(rows, pipeline=True)
                self.assertFalse(_listed(ans) & _pairs(attacks))
                k, a, _ = attacks[0]
                if kind in ("mid", "second_step"):
                    self.assertIn(k, ans[a - 1]["source_ids"])
                    self.assertIn("power_outlier", ans[a]["reasons"])
                if kind in ("mid", "entry", "other"):
                    self.assertTrue(any(t > attacks[-1][2] for t, _ in _listed(ans)))

    def test_observational_equivalence_and_overrun(self):
        rows, attacks = _counter(0, "same")
        key, a, b = attacks[0]
        self.assertTrue(_pairs(attacks) <= _listed(_run(rows)[0]))
        rows, attacks = _counter(0, "longer")
        ans, _ = _run(rows)
        self.assertEqual(ans[a]["source_ids"], [key])
        self.assertEqual(ans[b + 2]["source_ids"], [key])
        self.assertEqual(ans[b + 3]["reasons"], ["overdue"])
        self.assertFalse(ans[b + 3]["source_ids"])

    def test_simulator_counterexamples(self):
        for kind in ("steady", "solo", "joint", "response", "climb", "sprint",
                     "coast", "corner", "group"):
            with self.subTest(kind=kind):
                rows, _ = generate(dict(scenario=kind, seconds=135), 4)
                ans, _ = _run(rows, pipeline=True)
                self.assertFalse(any(x["state"] in ("possible", "likely") for x in ans.values()))

    def test_wire_and_late_joiner(self):
        ans, events = _run(attack_demo(), pipeline=True)
        self.assertFalse(_listed(ans))
        self.assertEqual(events, [(63, 2)])
        rows, pulls, _ = _regular(2, "medium")
        k, a, b = pulls[8]
        for r in rows[:a - 1]:
            r["observation"]["sources"].remove(_source(r, k))
        ans, _ = _run(rows)
        self.assertFalse(_listed(ans) & _pairs([(k, a, b)]))

    def test_group_onset_during_rotation_and_new_cruise(self):
        line = [82, 183]
        turns = _plan(line * 3, 7) + _plan(line * 4, 7, first=185)
        rows = _make(3, line, turns)
        for r in rows[92:]:
            for k in line:
                _source(r, k)["sums"][0] += 2 * 85
        ans, _ = _run(rows)
        self.assertTrue(ans[92]["source_ids"])
        self.assertFalse(any(ans[t]["source_ids"] for t in range(93, 185)))
        self.assertTrue(_pairs(turns[-2:]) <= _listed(ans))

    def test_bounded_long_ride(self):
        line = [1, 224, 76]
        turns = _plan(line * 110, 4)
        detector = RotationDetector()
        for r in _make(3, line, turns):
            detector.update(r["observation"], _blank())
        self.assertLessEqual(len(detector._turns), 64)
        self.assertLessEqual(len(detector._tracks), len(line) + 2)
        self.assertTrue(all(len(x.cruise) <= 60 and len(x.gains) <= 42
                            for x in detector._tracks.values()))

    def test_config(self):
        for cfg in (dict(handoff_s=-1), dict(baseline_s=True), dict(rise_w=float("nan")),
                    dict(rise_ratio=float("inf")), dict(min_turn_s=20, max_turn_s=10)):
            with self.assertRaises(ValueError):
                RotationDetector(cfg)
        rows, _, _ = _regular(3, "interval")
        self.assertFalse(_listed(_run(rows, config=dict(handoff_s=1))[0]))


def _range(values):
    found = [v for v in values if v is not None]
    return (min(found), median(found), max(found), len(found)) if found else ()


def _report(seeds):
    """Print raw totals so the report can be recomputed with just this ZIP."""
    for kind in ("original", "short", "medium", "long", "native", "overlap",
                 "interval", "reorder", "skip", "outage", "tempo", "mixed"):
        total = Counter()
        first, likely = [], []
        for seed in seeds:
            rows, pulls, lap = _regular(seed, kind)
            answers, events = _run(rows, pipeline=True)
            listed, target, early = _listed(answers), _pairs(pulls), _pairs(lap)
            active = {t for _, a, b in pulls for t in range(a, b + 1)}
            evidence = {s for s, x in answers.items() if x["state"] in ("possible", "likely")}
            first.append(min(active & evidence, default=None))
            likely.append(min((s for s in active if answers[s]["state"] == "likely"), default=None))
            event_set = set(events) & target
            total.update(hit=len(target & listed), planned=len(target), wrong=len(listed - target),
                         lap_miss=len(early - listed), lap=len(early), v2=len(event_set),
                         v2_hit=len(event_set & listed), evidence=len(active & evidence),
                         active=len(active), after=len(evidence - active))
        print(kind, _range(first), _range(likely), dict(total), flush=True)

    for kind in ("solo", "joint", "response", "steady", "group", "climb", "sprint", "corner",
                 "coast", "mid", "entry", "other", "second_step", "chase", "one_pass",
                 "mild", "same", "longer"):
        counts, release = Counter(), []
        for seed in seeds:
            if kind in ("mid", "entry", "other", "second_step", "chase", "one_pass",
                        "mild", "same", "longer"):
                rows, attacks = _counter(seed, kind)
            else:
                rows, labels = generate(dict(scenario=kind, seconds=135), seed)
                attacks = [(k, ev["start_s"], ev["end_s"])
                           for ev in labels for k in ev["attack_ids"]]
            ans, events = _run(rows, pipeline=True)
            listed, target = _listed(ans), _pairs(attacks)
            overlap = listed & target
            active = [x for x in ans.values() if x["state"] in ("possible", "likely")]
            counts.update(mislisted=len(overlap), planned=len(target), episodes=len(attacks),
                          any_evidence=len(active), any_id=len(listed),
                          v2=len(target & set(events)), v2_mislisted=len(overlap & set(events)))
            for k, a, b in attacks:
                times = [s for s in range(a, b + 1) if (s, k) in overlap]
                counts["affected"] += bool(times)
                counts["prior"] += (a - 1, k) in listed
                counts["censored"] += b in times
                if b not in times:
                    release.append(times[-1] - a + 1 if times else 0)
        print(kind, dict(counts), "release", _range(release), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--train"]:
        _report(range(10))
    elif sys.argv[1:] == ["--holdout"]:
        _report(range(100, 110))
    else:
        unittest.main()
