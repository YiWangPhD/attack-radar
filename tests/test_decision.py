"""Generated streams, integration checks and reproducible source-level scoring."""

import json
import sys
import unittest
from collections import Counter
from copy import deepcopy

from radar.decision import DecisionEngine
from radar.pipeline import Pipeline
from radar.replay import FIXTURE, attack_demo, run
from radar.ride_sim import DURATION, generate


def frame(t, ids=(2, 3, 4, 5), **overrides):
    rows = [dict(source_id=s, visible=True, role="peer", sums=[320], counts=[1],
                 power_w=999) for s in ids]
    return dict(state="ok", session_id=7, mode="demo", seq=t % 65536, seq_gap=0,
                edge_tick_ms=t * 1000, self_binding="confirmed", truncated=False,
                complete=True, scan_ok=True, sources=rows) | overrides


def v2(s=2, ep=1, hint=False, gain=120, **extra):
    return dict(type="attack_hint" if hint else "attack", source_id=s, episode_id=ep,
                features=dict(dp_w=gain, dp_rel=gain / 200, p60_w=200, p1_w=200 + gain),
                **extra)


def context(kind, leaders, followers=()):
    return dict(type=kind, leaders=list(leaders), responders=list(followers), episode_id=88)


def signals(individual=(), group=()):
    return dict(individual=list(individual), group=list(group), v1=[], changes=[], profiles=[])


def rot(ids=(2,), state="likely", score=.9):
    return dict(state=state, source_ids=list(ids), score=score, reasons=["handoff"])


def step(engine, t, individual=(), group=(), rotation=None, **kwargs):
    return engine.update(frame(t, **kwargs), signals(individual, group), rotation)


def brief(out):
    return [(e["type"], e["source_ids"], e["alert_id"]) for e in out]


class RotationStub:
    """Test script only. Recognize a fixed four-peer handoff prefix, once per run."""

    def __init__(self):
        self.opener = None
        self.elapsed = 0
        self.matched = 0

    def update(self, obs, streams):
        self.elapsed += 1
        if obs["state"] != "ok":
            self.opener = None
            self.matched = 0
            return rot((), "unknown", None)
        for event in streams["group"]:
            if self.opener is None and event["type"] == "solo" and event["leaders"] == [2]:
                self.opener = self.elapsed
                self.matched = 1
                continue
            if self.opener and 1 <= self.matched <= 3:
                # A hand-written script, not a general-purpose rotation detector.
                kind, sid = (("response", 3), ("response", 4), ("solo", 5))[self.matched - 1]
                new = [r["source_id"] for r in event["evidence"]]
                if (self.elapsed - self.opener == 5 * self.matched
                        and event["type"] == kind and new == [sid]):
                    self.matched += 1
        if self.opener is not None:
            # First rise is assumed two buckets before the group verdict.
            age = self.elapsed - self.opener + 2
            if 25 <= age < 40 and self.matched == 4:
                return rot((2, 3, 4, 5))
            if age < 25 and self.matched >= 2:
                return rot((2, 3, 4, 5), "possible", .55)
        return rot((), "unknown", None)


def play(rows, stub=None, use_group=True):
    pipe, engine = Pipeline(), DecisionEngine()
    trace = []
    for row in rows:
        obs = row["observation"]
        ev = pipe.update(obs)
        if not use_group:
            ev["group"] = []
        evidence = stub.update(obs, ev) if stub else None
        alerts = engine.update(obs, ev, evidence)
        assert len(alerts) <= 1
        trace.extend((row["second"], a) for a in alerts)
    return trace


def timeline(trace):
    return [(t, a["type"], a["source_ids"], a["alert_id"]) for t, a in trace]


def burst(rows, start, sid):
    trial = deepcopy(rows)
    for row in trial[start - 1:start + 4]:
        peer = row["observation"]["sources"][sid - 2]
        peer["sums"][0] = 550 * peer["counts"][0]
        peer["power_w"] = 550
    return trial


class PipelineChecks(unittest.TestCase):
    expected = [(62, "hint", [2], 1), (63, "solo", [2], 1)]

    def test_two_source_protocol_with_and_without_fragment_loss(self):
        spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
        actions = {str(s): "surge" if 61 <= s <= 70 else "cruise" for s in range(1, 91)}
        actions["55"] = "drop"
        spec.update(seconds=90, events=actions)
        damaged = list(run(2, spec, attack=True))
        self.assertEqual(damaged[54]["observation"]["state"], "gap")
        for rows in (list(attack_demo()), damaged):
            self.assertEqual(timeline(play(rows)), self.expected)
            self.assertEqual(timeline(play(rows, use_group=False)), self.expected)

    def test_public_simulator_single_or_multiple_peers_wrap(self):
        for count in (1, 2, 4, 20):
            rows, _ = generate(dict(public=True, peers=count, seq_start=65474), 1)
            out = play(rows)
            self.assertEqual(timeline(out), self.expected)
            self.assertEqual([a["seq"] for _, a in out], [65535, 0])

    def test_unmeasured_effort_and_recovery(self):
        for kind in ("stale", "drop", "gap", "pause", "reconnect", "offline"):
            rows, _ = generate(dict(public=True, peers=1,
                                    faults=[dict(kind=kind, start_s=61, end_s=70)]), 1)
            with self.subTest(kind=kind):
                self.assertFalse(play(rows))
        rows, _ = generate(dict(public=True, peers=1, faults=[dict(kind="gap", start_s=63)]), 1)
        self.assertEqual(timeline(play(rows)), [(62, "hint", [2], 1), (65, "cancel", [2], 1),
                                                (66, "solo", [2], 1)])

    def test_cancel_sparse_early_hint_or_quiet_broad_hint(self):
        for seed, expected in ((3, [(62, "hint", [2], 1), (63, "cancel", [2], 1)]),
                               (0, [(63, "group", [2, 3, 4, 5], 1)])):
            rows, _ = generate(dict(scenario="group", seconds=120), seed)
            self.assertEqual(timeline(play(rows)), expected)

    def test_real_staggered_joint_waits_one_tick(self):
        rows, _ = generate(dict(public=True, peers=4), 1)
        for row in rows[61:71]:
            peer = row["observation"]["sources"][1]
            peer["sums"][0] = 400 * peer["counts"][0]
        self.assertEqual(timeline(play(rows)), [(62, "hint", [2], 1), (64, "joint", [2, 3], 1)])

    def test_followers_never_replace_opener(self):
        for seed in range(10):
            rows, _ = generate(dict(scenario="response", seconds=120), seed)
            self.assertEqual(timeline(play(rows)), self.expected)

    def test_rotation_first_cycle_and_superimposed_attack(self):
        rows, _ = generate(dict(scenario="rotation", seconds=120), 0)
        plain, with_stub = play(rows), play(rows, RotationStub())
        self.assertEqual([a for a in plain if a[0] < 86], [a for a in with_stub if a[0] < 86])
        self.assertTrue(any(t < 86 and a["type"] == "solo" for t, a in with_stub))
        self.assertFalse(any(t >= 86 for t, a in with_stub))
        for start, sid in ((86, 2), (91, 3), (96, 4)):
            trial = burst(rows, start, sid)
            late = [(t, a) for t, a in play(trial, RotationStub()) if t >= 86]
            self.assertEqual([(t, a["type"], a["source_ids"]) for t, a in late],
                             [(start + 1, "hint", [sid]), (start + 2, "solo", [sid])])
            self.assertTrue(all("strong_override" in a["reasons"] for _, a in late))
            self.assertEqual(late[0][1]["alert_id"], late[1][1]["alert_id"])
            if start != 91:
                self.assertIn("opener_recovered", late[1][1]["reasons"])

    def test_rotation_does_not_steal_from_a_sustained_opener(self):
        for first, second, episode in ((400, 400, 88), (400, 200, 88),
                                       (200, None, 88), (200, 200, 89)):
            d = DecisionEngine()
            opener = context("solo", [2])
            opener["evidence"] = [dict(source_id=2, baseline_w=200)]
            self.assertEqual(brief(step(d, 1, [v2()], [opener])), [("solo", [2], 1)])
            for t, value in ((2, first), (3, second)):
                obs = frame(t)
                peer = obs["sources"][0]
                peer.update(sums=[value or 0], counts=[int(value is not None)], power_w=180)
                response = context("response", [2], [3]) | dict(episode_id=episode)
                sig = signals([v2(3, gain=350)], [response]) if t == 3 else signals()
                self.assertFalse(d.update(obs, sig, rot([2, 3])))


class DecisionChecks(unittest.TestCase):
    def setUp(self):
        self.d = DecisionEngine()

    def test_non_candidates_and_unknown_sources(self):
        ev = signals([], [context("solo", [2]), context("joint", [2, 3])])
        ev.update(v1=[v2()], changes=[v2()], profiles=[v2()])
        self.assertEqual(self.d.update(frame(1), ev), [])
        self.assertEqual(step(self.d, 2, [v2(4)], [context("uncertain", [4])])[0]["type"], "solo")
        self.assertEqual(step(self.d, 3, [v2(1), v2(9), v2(300)]), [])

    def test_source_scoped_ids_coalescing_and_order(self):
        for reverse in (False, True):
            self.d.reset()
            hints = [v2(3, hint=True), v2(2, hint=True), v2(3, hint=True)]
            attacks = [v2(2), v2(3), v2(3), v2(2, hint=True)]
            if reverse:
                hints.reverse()
                attacks.reverse()
            self.assertEqual(brief(step(self.d, 1, hints)), [("hint", [2, 3], 1)])
            self.assertEqual(brief(step(self.d, 2, attacks, [context("joint", [3, 2, 4])])),
                             [("joint", [2, 3], 1)])
            self.assertEqual(step(self.d, 3, attacks), [])

    def test_cooldown_is_local_and_replayed_episode_stays_consumed(self):
        for t in range(1, 20):
            out = step(self.d, t, {1: [v2()], 2: [v2(3)], 15: [v2(ep=2)],
                                   16: [v2(ep=3)], 17: [v2(ep=1)]}.get(t, []))
            if t in (1, 2, 16):
                self.assertEqual(out[0]["source_ids"], [3 if t == 2 else 2])
            else:
                self.assertEqual(out, [])

    def test_response_and_new_confirmation_win_over_noise(self):
        step(self.d, 10, [v2(5, hint=True)])
        events = [v2(2, gain=350), v2(5), v2(3, hint=True)]
        group = [context("response", [5], [2, 3])]
        self.assertEqual(brief(step(self.d, 11, events, group)), [("solo", [5], 1)])
        self.assertEqual(step(self.d, 12, [v2(3)], [context("response", [5], [2, 3])]), [])
        self.assertEqual(brief(step(self.d, 13, [v2(4)])), [("solo", [4], 2)])

    def test_joint_hint_resolves_to_opener_without_extra_wait(self):
        self.assertEqual(brief(step(self.d, 1, [v2(2, hint=True), v2(5, hint=True)])),
                         [("hint", [2, 5], 1)])
        self.assertEqual(brief(step(self.d, 2, [v2(2), v2(5)], [context("response", [5], [2])])),
                         [("solo", [5], 1)])
        self.assertEqual(step(self.d, 3), [])

    def test_independent_attack_precedes_cancel(self):
        step(self.d, 1, [v2(2, hint=True)])
        group = [context("group", [2, 3, 4])]
        self.assertEqual(brief(step(self.d, 2, [v2(2), v2(5)], group)), [("solo", [5], 2)])
        self.assertEqual(brief(step(self.d, 3)), [("cancel", [2], 1)])

    def test_early_group_context_expires_and_does_not_spread(self):
        self.assertEqual(step(self.d, 1, [], [context("group", [2, 3, 4])]), [])
        self.assertEqual(brief(step(self.d, 2, [v2(2), v2(5)])), [("solo", [5], 1)])
        for t in (3, 4):
            self.assertFalse(step(self.d, t))
        self.assertEqual(brief(step(self.d, 5, [v2(3)])), [("solo", [3], 2)])

    def test_delayed_group_cancels_confirmed_with_original_id(self):
        step(self.d, 1, [v2(hint=True)])
        self.assertEqual(brief(step(self.d, 2, [v2()])), [("solo", [2], 1)])
        group = [context("group", [2, 3, 4, 5])]
        self.assertEqual(brief(step(self.d, 3, [], group)), [("cancel", [2], 1)])
        self.assertFalse(step(self.d, 4, [], group))

    def test_delayed_response_narrows_joint(self):
        self.assertEqual(brief(step(self.d, 1, [v2(5), v2(2)])), [("joint", [2, 5], 1)])
        group = [context("response", [5], [2])]
        self.assertEqual(brief(step(self.d, 2, [], group)), [("solo", [5], 1)])
        self.assertFalse(step(self.d, 3, [], group))

    def test_sync_wait_has_fallback_and_short_circuit(self):
        for group, kind in (([], "joint"), ([context("group", [2, 3, 4])], "group")):
            self.d.reset()
            self.assertFalse(step(self.d, 1, [v2(4), v2(2), v2(3)]))
            self.assertEqual(brief(step(self.d, 2, [], group)), [(kind, [2, 3, 4], 1)])
        self.d.reset()
        self.assertEqual(brief(step(self.d, 10, [v2(4, hint=True), v2(2)],
                                    [context("solo", [2])])), [("solo", [2], 1)])

    def test_timeout_no_repeat_and_two_second_spike(self):
        self.assertEqual(brief(step(self.d, 1, [v2(hint=True)])), [("hint", [2], 1)])
        for t in (2, 3):
            self.assertFalse(step(self.d, t, [v2(hint=True)]))
        self.assertEqual(brief(step(self.d, 4)), [("cancel", [2], 1)])
        self.assertEqual(step(self.d, 5), [])
        rows, _ = generate(dict(public=True, faults=[dict(kind="zero", start_s=63,
                                                          end_s=70)]), 0)
        self.assertEqual(timeline(play(rows)), [(62, "hint", [2], 1), (65, "cancel", [2], 1)])

    def test_rotation_is_per_tick_and_requires_quality(self):
        for evidence in (None, rot((), "unknown", None), rot(state="none"), rot(state="possible"),
                         rot(score=.74), rot(score=float("nan")), rot(score=2), rot((3,))):
            self.d.reset()
            self.assertEqual(brief(step(self.d, 1, [v2()], rotation=evidence)), [("solo", [2], 1)])
        self.d.reset()
        self.assertFalse(step(self.d, 1, [v2(hint=True)], rotation=rot()))
        self.assertEqual(brief(step(self.d, 2, [v2()])), [("solo", [2], 1)])

    def test_likely_rotation_cancels_hint_and_keeps_other_source(self):
        step(self.d, 1, [v2(hint=True)])
        self.assertEqual(brief(step(self.d, 2, [v2()], rotation=rot())), [("cancel", [2], 1)])
        self.assertEqual(brief(step(self.d, 3, [v2(3), v2(4)], rotation=rot([3]))),
                         [("solo", [4], 2)])

    def test_strong_exception_does_not_turn_sprint_into_attack(self):
        self.assertFalse(step(self.d, 1, [v2(gain=179)], rotation=rot()))
        self.assertEqual(brief(step(self.d, 2, [v2(3, gain=180)], rotation=rot([3]))),
                         [("solo", [3], 1)])
        group = [context("group", [2, 4, 5])]
        self.assertEqual(brief(step(self.d, 3, [v2(4, gain=400)], group, rot([4]))),
                         [("group", [2, 4, 5], 2)])

    def test_duplicate_old_packet_wrap_and_stale_signal(self):
        step(self.d, 65535, [v2(hint=True)])
        for t in (65535, 65534, 32767):
            self.assertEqual(step(self.d, t, [v2()], seq_gap=40), [])
        self.assertEqual(brief(step(self.d, 65536, [v2()])), [("solo", [2], 1)])
        self.assertFalse(step(self.d, 65537, [v2(3, seq=0), v2(4, mode="live"),
                                              v2(5, session_id=8)]))

    def test_gap_counted_once_and_no_held_result_across_loss(self):
        for gap in ({"state": "gap"}, {"state": "gap", "seq": 11}):
            self.d.reset()
            step(self.d, 10, [v2(hint=True)])
            self.assertFalse(self.d.update(gap, signals([v2()])))
            if "seq" in gap:
                self.assertFalse(self.d.update(gap, signals()))
                self.assertFalse(step(self.d, 11, [v2()]))
            self.assertFalse(step(self.d, 12, seq_gap=1))
            self.assertEqual(brief(step(self.d, 13)), [("cancel", [2], 1)])
        self.assertFalse(step(self.d, 14, [v2(2, ep=2), v2(3), v2(4)]))
        self.assertFalse(step(self.d, 16, seq_gap=1))

    def test_breaks_sessions_modes_and_reset(self):
        for change in (dict(state="paused"), dict(state="degraded"), dict(state="disconnected"),
                       dict(state="expired"), dict(truncated=True), dict(scan_ok=False),
                       dict(self_binding="unknown"), dict(edge_tick_ms=float("inf"))):
            self.d.reset()
            step(self.d, 1, [v2(hint=True)])
            self.assertFalse(step(self.d, 2, [v2()], **change))
            self.assertEqual(brief(step(self.d, 3, [v2()])), [("solo", [2], 2)])
        self.assertEqual(brief(step(self.d, 1, [v2()], session_id="new")), [("solo", [2], 3)])
        self.assertEqual(brief(step(self.d, 1, [v2()], session_id="new", mode="live")),
                         [("solo", [2], 4)])
        self.d.reset()
        self.assertEqual(brief(step(self.d, 1, [v2()])), [("solo", [2], 1)])

    def test_ambiguous_self_invisible_and_cached_bucket_are_ignored(self):
        obs = frame(1, ids=(1, 2, 2, 3, 4, 5))
        obs["sources"][0]["role"] = "self"
        obs["sources"][3]["visible"] = False
        obs["sources"][4]["counts"] = [0]
        obs["sources"][5]["sums"] = [float("nan")]
        self.assertEqual(self.d.update(obs, signals([v2(i) for i in range(1, 6)])), [])
        step(self.d, 2, [v2(hint=True)])
        self.assertEqual(brief(step(self.d, 3, ids=(3,))), [("cancel", [2], 1)])

    def test_input_and_output_ownership(self):
        args = frame(1), signals([v2(hint=True)]), rot((3,))
        before = deepcopy(args)
        out = self.d.update(*args)
        self.assertEqual(args, before)
        out[0]["source_ids"].append(40)
        out[0]["reasons"].clear()
        args[1]["individual"][0].clear()
        second = step(self.d, 2, [v2()])
        self.assertEqual(brief(second), [("solo", [2], 1)])
        snapshot = deepcopy(second)
        step(self.d, 3, [], [context("group", [2, 3, 4])])
        self.assertEqual(second, snapshot)
        json.dumps(second, allow_nan=False)

    def test_long_stream_churn_and_reset_after_large_gap(self):
        d = DecisionEngine({"cooldown_s": 0})
        for t in range(65500, 69500):
            sid = 2 + t % 250
            out = step(d, t, [v2(sid, ep=t)], ids=(sid,))
            self.assertEqual(brief(out), [("solo", [sid], t - 65499)])
            self.assertLessEqual(len(d._recent), 3)
            self.assertEqual(len(d._peers), 1)
        step(d, 69500, [v2(hint=True)])
        self.assertEqual(brief(step(d, 69504, [v2()], seq_gap=3)), [("solo", [2], 4002)])

    def test_config(self):
        for bad in (dict(cooldown_s=-1), dict(hint_ttl_s=0), dict(rotation_score=1.1),
                    dict(strong_w=True), dict(strong_rel=float("nan"))):
            with self.assertRaises(ValueError):
                DecisionEngine(bad)
        with self.assertRaises(TypeError):
            DecisionEngine([])
        d = DecisionEngine({"hint_ttl_s": 1})
        step(d, 1, [v2(hint=True)])
        self.assertEqual(brief(step(d, 2)), [("cancel", [2], 1)])


def compare(rows):
    """Share one upstream run, keep the two decision engines independent."""
    pipe, basic, extra, stub = Pipeline(), DecisionEngine(), DecisionEngine(), RotationStub()
    traces = dict(v2=[], group=[], stub=[])
    likely = False
    for row in rows:
        obs, t = row["observation"], row["second"]
        ev = pipe.update(obs)
        evidence = stub.update(obs, ev)
        likely |= evidence["state"] == "likely"
        for e in ev["individual"]:
            kind = "solo" if e["type"] == "attack" else "hint"
            traces["v2"].append((t, dict(type=kind, source_ids=[e["source_id"]])))
        for key, alerts in (("group", basic.update(obs, ev)),
                            ("stub", extra.update(obs, ev, evidence))):
            assert len(alerts) <= 1
            json.dumps(alerts, allow_nan=False)
            for a in alerts:
                assert a["source_ids"] == sorted(set(a["source_ids"]))
                traces[key].append((t, a))
    return traces, likely


def score(trace, label):
    """One specified interval per 120 s fixture, score displays before any correction."""
    start, end = label["start_s"], label["end_s"]
    targets = set(label["attack_ids"])
    seen, first, hit = set(), set(), set()
    stats = Counter()
    for t, a in trace:
        kind = a["type"]
        stats["messages"] += 1
        stats[kind] += 1
        if kind not in ("hint", "solo", "joint"):
            continue
        for sid in a["source_ids"]:
            valid = start <= t <= end and sid in targets
            if valid and sid not in first:
                first.add(sid)
                stats[f"first+{t-start}"] += 1
            if kind == "hint":
                stats["good_hint" if valid else "false_hint"] += 1
                continue
            if sid in seen:
                stats["repeat"] += 1
            seen.add(sid)
            if valid and sid not in hit:
                stats["tp"] += 1
                stats[f"confirm+{t-start}"] += 1
                hit.add(sid)
            else:
                stats["fp"] += 1
            if label["kind"] == "rotation":
                stats["round1" if t < start + 25 else "later"] += 1
    stats["fn"] += len(targets - hit)
    return stats


def stress(seeds):
    for start, sid in ((86, 2), (91, 3), (96, 4)):
        summary = Counter()
        for seed in seeds:
            rows, _ = generate(dict(scenario="rotation", seconds=120), seed)
            traces, active = compare(burst(rows, start, sid))
            summary["likely"] += active
            for key, trace in traces.items():
                kinds = {a["type"] for t, a in trace if start <= t < start + 5
                         and sid in a["source_ids"]}
                summary[key + "_hit"] += bool(kinds & {"solo", "joint"})
                summary[key + "_hint"] += "hint" in kinds
                if active:
                    summary[key + "_hit_likely"] += bool(kinds & {"solo", "joint"})
        print("burst", start, sid, json.dumps(summary, sort_keys=True))


def report():
    for split, seeds in (("dev", range(10)), ("holdout", range(100, 110))):
        totals = {k: Counter() for k in ("v2", "group", "stub")}
        for scenario in DURATION:
            counts = {k: Counter() for k in totals}
            activated = []
            for seed in seeds:
                rows, labels = generate(dict(scenario=scenario, seconds=120, peers=4), seed)
                traces, likely = compare(rows)
                if likely:
                    activated.append(seed)
                label, = labels
                for k, trace in traces.items():
                    counts[k].update(score(trace, label))
            for k in totals:
                totals[k].update(counts[k])
            print(split, scenario, "fp/false_hint/fn", *[
                (k, c["fp"], c["false_hint"], c["fn"]) for k, c in counts.items()
            ])
            if activated or scenario == "rotation":
                print("likely", activated, "round1/later", *[
                    (k, c["round1"], c["later"]) for k, c in counts.items()
                ])
        for k, c in totals.items():
            print(split, k, json.dumps(c, sort_keys=True))
        stress(seeds)


if __name__ == "__main__":
    if sys.argv[1:] == ["--report"]:
        report()
    else:
        unittest.main()
