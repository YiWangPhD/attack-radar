"""Replay ownership and profile trust precedence at the public interfaces."""
from copy import deepcopy
import unittest

from radar.pipeline import analyze_rows
from radar.rider_profile import RiderProfiler
from tests.test_gap_recovery import gap, sample


def frame(t, seq):
    obs = sample(t, seq)
    obs["sources"] = obs["sources"][:1]
    obs["self"] = dict(edge_ms=1000*t, timer_state="running", power_w=175)
    obs["visible_ids"] = [2]
    return obs


class TestReplayOwnership(unittest.TestCase):
    def test_generator_reuses_nested_buffers(self):
        obs = frame(1, 65535)
        row = dict(second=1, observation=obs)
        saved = deepcopy(obs)

        def recycle():
            yield row
            row["second"] = 2
            obs.update(seq=0, edge_tick_ms=2000)
            obs["self"]["power_w"] = 350
            sensor = obs["sources"][0]
            sensor["sums"][0], sensor["counts"][0] = 800, 2
            sensor["power_w"] = 400
            yield row
            obs["sources"].clear()
            obs["visible_ids"].clear()

        a, b = analyze_rows(recycle())
        self.assertEqual(a["observation"], saved)
        self.assertEqual(b["observation"]["self"]["power_w"], 350)
        self.assertEqual(b["observation"]["sources"][0]["sums"][0], 800)
        self.assertEqual(b["observation"]["sources"][0]["counts"][0], 2)
        self.assertEqual(b["observation"]["visible_ids"], [2])
        for item in (a, b):
            self.assertEqual(item["signals"]["profiles"][0]["seq"], item["observation"]["seq"])

    def test_consumer_edits_cannot_reach_input_or_other_rows(self):
        obs = frame(1, 1)
        original = deepcopy(obs)
        result = list(analyze_rows(dict(second=t, observation=obs) for t in (1, 2)))
        retained = deepcopy(result[1])
        first = result[0]["observation"]
        first["self"].clear()
        first["sources"][0]["sums"].clear()
        first["sources"][0]["counts"][0] = 0
        first["visible_ids"].append(7)
        first["sources"].pop()
        self.assertEqual(obs, original)
        self.assertEqual(result[1], retained)
        self.assertEqual(result[0]["signals"]["profiles"][0]["valid_s"], 1)

    def test_one_row_at_a_time_even_on_gaps(self):
        calls = []
        missing = gap(1)
        missing["self"] = {"timer_state": "running", "power_w": 120}

        def rows():
            calls.append(1)
            yield dict(second=1, observation=missing)
            calls.append(2)
            yield dict(second=2, observation=frame(2, 5))

        stream = analyze_rows(rows())
        first = next(stream)
        self.assertEqual(calls, [1])
        missing["self"]["power_w"] = 0
        self.assertEqual(first["observation"]["self"]["power_w"], 120)
        self.assertEqual(next(stream)["second"], 2)
        self.assertEqual(calls, [1, 2])


class TestProfileGapPriority(unittest.TestCase):
    def warmed(self, last=187, multiple=False):
        p = RiderProfiler()
        for t in range(1, 188):
            obs = (sample if multiple else frame)(t, last-187+t)
            p.update(obs)
        self.assertEqual([r["title"] for r in p.snapshot()], ["节奏王"] * (3 if multiple else 1))
        return p

    def test_ordinary_replays_do_not_withdraw_or_advance(self):
        p = self.warmed()
        original = p.snapshot()
        for seq in (187, 186, 187+32768):
            for marker in (gap(188, seq), dict(gap(188, seq), truncated=None,
                           complete=False, scan_ok=False, self_binding=None),
                           dict(gap(188, seq), truncated=False), frame(188, seq)):
                self.assertEqual(p.update(marker), [])
                self.assertEqual(p.snapshot(), original)
        p.update(frame(189, 188))
        self.assertEqual(p.snapshot()[0]["valid_s"], 188)

    def test_explicit_loss_retracts_each_title_once(self):
        p = self.warmed(multiple=True)
        marker = dict(gap(188, 187), truncated=True)
        changes = p.update(marker)
        self.assertEqual([(c["source_id"], c["title"], c["seq"], c["edge_tick_ms"])
                          for c in changes], [(i, None, 187, 188000) for i in (2, 3, 4)])
        self.assertEqual(p.snapshot(), [])
        self.assertEqual(p.update(marker), [])
        self.assertEqual(p.update(frame(189, 187)), [])
        self.assertEqual(p.snapshot(), [])
        # A fresh title needs the full 180 s of evidence and 8 confirmations.
        for k in range(1, 187):
            self.assertEqual(p.update(frame(189+k, 187+k)), [])
            self.assertEqual(p.snapshot()[0]["valid_s"], k)
        self.assertEqual(p.update(frame(376, 374))[0]["title"], "节奏王")

    def test_distrust_never_rewinds_or_forgets_cursor(self):
        for flags in (dict(truncated=True), dict(self_binding="unknown"),
                      dict(truncated=True, self_binding="unknown")):
            for seq in (187, 186, 187+32768, None):
                with self.subTest(flags=flags, seq=seq):
                    p = RiderProfiler()
                    p.update(frame(1, 187))
                    p.update(dict(gap(2, seq), **flags))
                    self.assertEqual(p.snapshot(), [])
                    for stale in (186, 187, 187+32768):
                        p.update(frame(3, stale))
                        self.assertEqual(p.snapshot(), [])
                    p.update(frame(4, 188))
                    self.assertEqual(p.snapshot()[0]["valid_s"], 1)

    def test_truncated_forward_number_closes_slot_across_wrap(self):
        p = self.warmed(last=65535)
        marker = dict(gap(188, 0), truncated=True)
        self.assertEqual([r["source_id"] for r in p.update(marker)], [2])
        self.assertEqual(p.update(marker), [])
        for seq in (65535, 0):
            p.update(frame(189, seq))
            self.assertEqual(p.snapshot(), [])
        p.update(frame(190, 1))
        self.assertEqual(p.snapshot()[0]["valid_s"], 1)

    def test_ordinary_forward_gap_and_new_session(self):
        p = self.warmed()
        self.assertEqual([r["source_id"] for r in p.update(gap(188, 188))], [2])
        self.assertEqual(p.update(gap(189, 188)), [])
        p.update(frame(190, 188))
        self.assertEqual(p.snapshot(), [])
        p.update(dict(frame(191, 188), session_id=8))
        profile, = p.snapshot()
        self.assertEqual((profile["session_id"], profile["valid_s"]), (8, 1))
