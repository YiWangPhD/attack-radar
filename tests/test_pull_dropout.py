"""Counterexamples for a late pull surge with missing source measurements."""

import unittest

from radar.attack_v2 import DetectorV2
from radar.challenge_rides import frames, rides
from radar.decision import DecisionEngine
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector


def observation(second, watts, session=1):
    source = dict(source_id=2, visible=True, role="peer", power_w=540,
                  sums=[0 if watts is None else watts, 0],
                  counts=[0 if watts is None else 1, 0])
    return dict(state="ok", seq=second % 65536, seq_gap=0,
                session_id=session, mode="demo", edge_tick_ms=second * 1000,
                complete=True, scan_ok=True, truncated=False, self_binding="confirmed",
                sources=[source])


def exercise(tail, config=None, change=None):
    detector = DetectorV2(config)
    events = []
    for second, watts in enumerate([200] * 65 + tail, 1):
        row = observation(second, watts)
        if change is not None:
            change(second, row)
        events.extend(detector.update(row))
    return [event for event in events if "dropout_recovery" in event["reasons"]]


class PullDropout(unittest.TestCase):
    def test_visible_source_recovers_across_one_or_two_empty_buckets(self):
        for lead in (2, 5):
            for missing in (1, 2):
                with self.subTest(lead=lead, missing=missing):
                    events = exercise([320] * lead + [540] + [None] * missing + [400, 385])
                    first = 67 + lead + missing
                    self.assertEqual([(e["seq"], e["type"]) for e in events],
                                     [(first, "attack_hint"), (first + 1, "attack")])
                    self.assertEqual(events[0]["episode_id"], events[1]["episode_id"])
                    self.assertTrue(all("second_step" in e["reasons"] for e in events))
                    self.assertEqual(events[1]["features"]["p3_n"], 2)
                    self.assertIsNone(events[1]["features"]["p3_w"])

    def test_confirmation_still_works_without_hints(self):
        events = exercise([320] * 2 + [540, None, None, 400, 385], {"enable_hints": False})
        self.assertEqual([(e["seq"], e["type"]) for e in events], [(72, "attack")])

    def test_two_measured_buckets_produce_no_confirmation(self):
        events = exercise([320] * 2 + [540, None, None, 400, 200])
        self.assertEqual([(e["seq"], e["type"]) for e in events], [(71, "attack_hint")])

    def test_no_bridge_for_an_ordinary_pull_spike_or_long_hole(self):
        tails = ([321, None, None, 320, 320], [540, None, None, 320, 321],
                 [540, None, None, None, 405, 395], [540, None, 0, 395, 400])
        for tail in tails:
            with self.subTest(tail=tail):
                self.assertEqual(exercise([320] * 2 + list(tail)), [])
        self.assertEqual(exercise([200] * 2 + [540, None, None, 400, 385]), [])

    def test_no_bridge_across_availability_or_session_break(self):
        for kind in ("frame_gap", "source_absent", "session_change", "malformed"):
            def change(t, row):
                if kind == "session_change" and t >= 70:
                    row["session_id"] = 2
                if t != 69:
                    return
                if kind == "frame_gap":
                    row.update(state="gap", complete=False, scan_ok=False)
                elif kind == "source_absent":
                    row["sources"] = []
                elif kind == "malformed":
                    row["sources"][0]["sums"][0] = -1
            with self.subTest(kind=kind):
                self.assertEqual(exercise([320] * 2 + [540, None, None, 400, 385], change=change), [])

    def test_existing_gap_limit_is_respected(self):
        self.assertEqual(exercise([320] * 2 + [540, None, None, 400, 385], {"max_gap_s": 1}), [])

    def test_independent_development_pairs(self):
        for seed in (20, 26, 29):
            control, positive = tuple(rides(seed, "short_turns"))
            move = positive.moves[0]
            for ride, expected in ((control, []), (positive, [move.start_s + 4])):
                with self.subTest(seed=seed, case=ride.session_id):
                    detector = DetectorV2()
                    matches = []
                    for row, _ in frames(ride):
                        for event in detector.update(row["observation"]):
                            if (event["source_id"] == move.source_id and event["type"] == "attack"
                                    and "dropout_recovery" in event["reasons"]):
                                matches.append(row["second"])
                    self.assertEqual(matches, expected)

    def test_pipeline_recovers_attack_without_promoting_an_ordinary_pull(self):
        for seed in (20, 26, 29):
            control, positive = tuple(rides(seed, "short_turns"))
            move = positive.moves[0]
            for ride in (control, positive):
                with self.subTest(seed=seed, case=ride.session_id):
                    pipeline, rotation, decision = Pipeline(), RotationDetector(), DecisionEngine()
                    matches = []
                    for row, _ in frames(ride):
                        obs = row["observation"]
                        signals = pipeline.update(obs)
                        evidence = rotation.update(obs, signals)
                        for alert in decision.update(obs, signals, evidence):
                            if (move.start_s + 2 <= row["second"] <= move.end_s
                                    and alert["type"] in ("solo", "joint")
                                    and move.source_id in alert["source_ids"]):
                                matches.append((row["second"], alert["type"], alert["source_ids"]))
                    expected = [] if ride is control else [(move.start_s + 4, "solo", [move.source_id])]
                    self.assertEqual(matches, expected)
