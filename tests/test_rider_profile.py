"""Deterministic fixtures and metric reproduction for the session profiler."""

import copy
import json
import random
import unittest
from collections import Counter
from itertools import groupby

from radar.rider_profile import EDGE_SHORT_NAMES, RiderProfiler


def peer(i, power=200, cadence=80, n=2, **extras):
    # Deliberately misleading cached readings. The two counts differ.
    row = dict(source_id=i, role="peer", visible=True,
               power_w=987, cadence_rpm=155, ages=[7, 99, 99, 0],
               sums=[(power or 0)*n, (cadence or 0)*(n+1), -73],
               counts=[n if power is not None else 0,
                       n+1 if cadence is not None else 0, 1])
    row.update(extras)
    return row


def obs(t, *peers, **extras):
    frame = dict(session_id=42, mode="demo", seq=t % 65536, seq_gap=0,
                 edge_tick_ms=t*1000, state="ok", complete=True, scan_ok=True,
                 truncated=False, aligned=True, self_binding="confirmed",
                 self={"timer_state": "running", "power_w": 185, "cadence_rpm": 80},
                 sources=list(peers))
    frame.update(extras)
    return frame


def by_id(profiler):
    return {row["source_id"]: row for row in profiler.snapshot()}


def steady_until(profiler, end=200, ids=(2,)):
    changes = []
    for t in range(1, end+1):
        changes += profiler.update(obs(t, *(peer(i) for i in ids)))
    return changes


def in_block(t, starts, length):
    return any(0 <= t-start < length for start in starts)


def pair_row(i, t, offset=0, cadence=None):
    p = 390 if in_block(t-offset, (90, 200, 310, 420), 16) else 200
    return peer(i, p, cadence)


BASES = {2: 160, 3: 200, 4: 240, 5: 280, 6: 200, 7: 160, 8: 240}
NEW_BASES = {2: 320, 3: 120, 4: 160, 5: 200, 6: 320, 7: 280, 8: 120}


CADENCE_SCALE = {2: 1.25, 3: .875, 4: 1.125, 5: 1.25, 6: .75, 7: 1, 8: .875}


def ride(bases=BASES, shuffle=True):
    """Thirty minutes, seven anonymous peers. No external replay required."""
    rng = random.Random(840)
    early = (100, 220, 340, 460, 580, 700)
    late = (1000, 1120, 1240, 1360, 1480, 1600, 1720)
    bombs = (150, 270, 390, 510, 630, 750, 1050, 1170, 1290, 1410, 1530, 1650)
    for t in range(1, 1801):
        rows = []
        for i, base in bases.items():
            sign = 1 if (t//4 + i) % 2 else -1
            factor, rpm = 40 + 4*sign, 80 + 8*sign
            if i in (2, 3):
                if (in_block(t - (5 if i == 3 else 0), early, 16)
                        or in_block(t - (5 if i == 2 else 0), late, 16)):
                    factor = 76
            elif i == 4 and in_block(t, bombs, 5):
                factor = 88
            elif i == 5 and (161 <= t <= 600 or 1090 <= t <= 1500):
                factor = 56 + 2*sign
            elif i == 6:
                factor, rpm = 40 + sign, 84 if not 740 <= t <= 920 else None
            elif i == 7:
                rpm = None
            elif i == 8 and in_block(t-6, early[:3], 16):
                # Independently programmed intervals, coincidentally delayed.
                factor = 76
            if 810 <= t <= 889:
                factor = 72
            p = None if i == 7 and t % 41 == 0 else base * factor // 40
            if bases == NEW_BASES and rpm is not None:
                rpm = int(rpm * CADENCE_SCALE[i])
            rows.append(peer(i, p, rpm, n=1+t%4))
        if shuffle:
            rng.shuffle(rows)
        yield obs(t, *rows, edge_tick_ms=t*1000 + (t%5-2)*41)


def replay(bases=BASES, shuffle=True):
    profiler = RiderProfiler()
    tracks = {i: [] for i in bases}
    changes = []
    last = {}
    for t, frame in enumerate(ride(bases, shuffle), 1):
        delta = profiler.update(frame)
        current = profiler.snapshot()
        if [r["source_id"] for r in current] != sorted(bases):
            raise AssertionError(f"inventory/order at {t}")
        expected = [r for r in current if last.get(r["source_id"]) != r["title"]]
        if delta != expected:
            raise AssertionError(f"change mismatch at {t}")
        json.dumps(current, allow_nan=False)
        for row in current:
            i = row["source_id"]
            last[i] = row["title"]
            tracks[i].append(row["title"])
        changes.extend((t, row["source_id"], row["title"]) for row in delta)
    return tracks, changes


def summarize(tracks):
    first, stats = {}, {}
    for i, seq in tracks.items():
        transitions = [title for title, _ in groupby(seq)]
        known = [name for name in transitions if name is not None]
        switches = sum(a != b for a, b in zip(known, known[1:]))
        for name in known:
            first[name] = min(first.get(name, len(seq)), seq.index(name)+1)
        stats[i] = dict(unknown=seq.count(None), switches=switches,
                        transitions=len(transitions)-1, seconds=dict(Counter(seq)))
    return first, stats


class Frames(unittest.TestCase):
    def test_hand_computed_means_and_single_surge(self):
        profiler = RiderProfiler()
        for t in range(1, 91):
            high = 61 <= t <= 70
            self.assertEqual(profiler.update(obs(t, peer(
                2, 400 if high else 200, 96 if high else 80))), [])
            if t == 63:
                e = profiler.snapshot()[0]["evidence"]
                self.assertEqual((e["power_3s_w"], e["power_60s_w"], e["gain_pct"]),
                                 (400, 200, 100))
        row = profiler.snapshot()[0]
        self.assertEqual(row["evidence"]["surges"], 1)
        self.assertIsNone(row["title"])

    def test_only_visible_unambiguous_peers(self):
        p = RiderProfiler()
        rows = [peer(1, role="self"), peer(2, role="unknown"), peer(3, visible=False),
                peer(4), peer(4, role="self"), peer(254), peer(0), peer(255),
                peer(7), peer(True), peer(8), peer(8)]
        p.update(obs(1, *rows))
        self.assertEqual(list(by_id(p)), [7, 254])
        p.update(obs(2, peer(7), self=None, aligned=False))
        self.assertEqual(list(by_id(p)), [7])
        p.update(obs(3, *(peer(i) for i in range(1, 21))))
        self.assertEqual(len(p.snapshot()), 20)
        p.update(obs(4, *(peer(i) for i in range(1, 22))))
        self.assertEqual(p.snapshot(), [])

    def test_unweighted_seconds_zero_and_bad_measurements(self):
        p = RiderProfiler()
        for t in range(1, 64):
            power = 0 if t == 1 else 200 if t <= 60 else (100, 200, 300)[t-61]
            p.update(obs(t, peer(2, power, 0, n=t)))
        e = p.snapshot()[0]["evidence"]
        self.assertAlmostEqual(e["power_60s_w"], 200*59/60, places=5)
        self.assertEqual(e["power_3s_w"], 200)
        self.assertEqual(e["cadence_180s_valid_s"], 63)
        self.assertIsNone(e["cadence_cv"])
        for t, v in enumerate((None, float("nan"), float("inf"), -1, 10**500), 64):
            p.update(obs(t, peer(2, v, None)))
            row = p.snapshot()[0]
            self.assertEqual(row["valid_s"], 63)
            self.assertIsNone(row["evidence"]["power_3s_w"])
            json.dumps(row, allow_nan=False)

    def test_gap_duplicate_late_wrap_and_jitter(self):
        p = RiderProfiler()
        for t in (65534, 65535, 65536, 65537):
            p.update(obs(t, peer(2), edge_tick_ms=t*1000+(-1)**t*170))
        old = p.snapshot()
        self.assertEqual(old[0]["valid_s"], 4)
        for seq in (1, 0, 32769):
            self.assertEqual(p.update(obs(seq, peer(3))), [])
            self.assertEqual(old, p.snapshot())
        p.update(obs(32768, peer(2)))
        self.assertEqual(p.snapshot()[0]["valid_s"], 1)
        p.reset()
        steady_until(p)
        gap = obs(201, state="gap")
        gap.pop("seq")
        self.assertIsNone(p.update(gap)[0]["title"])
        self.assertEqual(p.snapshot(), [])
        self.assertEqual(p.update(obs(202, peer(2), seq_gap=1)), [])
        self.assertEqual(p.snapshot()[0]["valid_s"], 1)
        p.update(obs(203, peer(2), seq_gap=7))
        self.assertEqual(p.snapshot()[0]["valid_s"], 1)

    def test_interruptions_and_untrusted_frames(self):
        for patch in ([dict(state=s) for s in ("paused", "expired", "degraded",
                                              "disconnected", "gap")]
                      + [dict(complete=False), dict(scan_ok=False), dict(truncated=True),
                         dict(self_binding="unknown"), {"self": {"timer_state": "paused"}}]):
            with self.subTest(patch=patch):
                p = RiderProfiler()
                steady_until(p)
                changes = p.update(obs(201, peer(2), **patch))
                self.assertEqual([r["title"] for r in changes], [None])
                self.assertEqual(p.snapshot(), [])
                self.assertEqual(p.update(obs(202, peer(2))), [])
                self.assertEqual(p.snapshot()[0]["valid_s"], 1)

    def test_status_with_last_seq_and_reconnect_with_new_counter(self):
        p = RiderProfiler()
        steady_until(p, end=200)
        self.assertEqual(p.snapshot()[0]["title"], "节奏王")
        event, = p.update(obs(200, state="disconnected"))
        self.assertEqual((event["title"], event["reasons"]), (None, ["disconnected"]))
        self.assertEqual(p.snapshot(), [])
        row = obs(1, peer(2))
        row["sources"] = tuple(row["sources"])
        self.assertEqual(p.update(row), [])
        self.assertEqual(p.snapshot()[0]["valid_s"], 1)
        self.assertIsNone(p.snapshot()[0]["title"])

    def test_session_mode_and_short_id_reuse(self):
        for patch in (dict(session_id=43), dict(mode="live")):
            p = RiderProfiler()
            steady_until(p)
            change, = p.update(obs(1, peer(2), **patch))
            self.assertIsNone(change["title"])
            self.assertEqual((change["mode"], change["session_id"]), ("demo", 42))
            self.assertEqual(p.snapshot()[0]["valid_s"], 1)
        for departed in ([], [peer(2, visible=False)], [peer(2, role="unknown")]):
            p = RiderProfiler()
            steady_until(p)
            change, = p.update(obs(201, *departed))
            self.assertIsNone(change["title"])
            self.assertEqual(p.snapshot(), [])
            self.assertEqual(p.update(obs(202, peer(2, 500))), [])
            self.assertEqual(p.snapshot()[0]["evidence"]["surges"], 0)
            self.assertEqual(p.snapshot()[0]["valid_s"], 1)

    def test_copy_isolation_sorted_delta_and_reset(self):
        p = RiderProfiler()
        frame = obs(1, peer(5), peer(2))
        before = copy.deepcopy(frame)
        p.update(frame)
        self.assertEqual(frame, before)
        frame["sources"][0]["sums"][0] = 0
        changes = []
        for t in range(2, 188):
            changes += p.update(obs(t, peer(5), peer(2)))
        self.assertEqual([r["source_id"] for r in changes], [2, 5])
        self.assertEqual([r["title"] for r in changes], ["节奏王", "节奏王"])
        snapshot = p.snapshot()
        for rows in (snapshot, changes):
            rows[0]["evidence"]["surges"] = 500
            rows[0]["reasons"].clear()
            rows[0]["title"] = "changed"
        row = p.snapshot()[0]
        self.assertEqual(row["evidence"]["surges"], 0)
        self.assertTrue(row["reasons"])
        self.assertEqual(row["title"], "节奏王")
        self.assertEqual(p.update(obs(188, peer(5), peer(2))), [])
        self.assertEqual([r["title"] for r in p.reset()], [None, None])
        self.assertEqual(p.reset(), [])
        self.assertEqual(p.snapshot(), [])
        p.update(obs(1, peer(2)))
        self.assertEqual(p.snapshot()[0]["valid_s"], 1)


class Behavior(unittest.TestCase):
    def test_sustained_is_one_event_and_diesel_expires(self):
        p = RiderProfiler()
        for t in range(1, 801):
            p.update(obs(t, peer(2, 200 if t <= 120 else 400, None)))
            if t == 300:
                row = p.snapshot()[0]
                self.assertEqual(row["evidence"]["surges"], 1)
                self.assertEqual(row["evidence"]["bursts"], 0)
                self.assertEqual(row["title"], "柴油机")
        self.assertIsNone(p.snapshot()[0]["title"])
        self.assertEqual(p.snapshot()[0]["valid_s"], 480)

    def test_cadence_and_power_loss(self):
        p = RiderProfiler()
        steady_until(p, 200, (2, 3))
        for t in range(201, 216):
            changes = p.update(obs(t, peer(2, 200, None), peer(3, None, 80)))
        self.assertEqual([r["reasons"][0] for r in changes],
                         ["cadence_timeout", "power_timeout"])
        for t in range(216, 501):
            p.update(obs(t, peer(2, 200, None), peer(3, None, 80)))
        self.assertEqual([row["title"] for row in p.snapshot()], [None, None])
        self.assertEqual(by_id(p)[3]["valid_s"], 0)

    def test_solo_and_synchronous_climbs(self):
        for offsets in ((0,), (0, 0), (0, 2), (0, 9), (0, 1, 6)):
            p = RiderProfiler()
            for t in range(1, 461):
                rows = [pair_row(i, t, offset) for i, offset in enumerate(offsets, 2)]
                p.update(obs(t, *rows))
            for row in p.snapshot():
                e = row["evidence"]
                self.assertEqual(e["surges"], 4)
                self.assertEqual((e["first_moves"], e["responses"]), (0, 0))
                self.assertIsNone(row["title"])

    def test_no_evidence_from_absent_or_unobserved_companion(self):
        p = RiderProfiler()
        for t in range(1, 380):
            second = pair_row(3, t, 5)
            if t in (93, 203, 313):
                second = peer(3, None, None)
            p.update(obs(t, pair_row(2, t), second))
        for row in p.snapshot():
            self.assertEqual(row["evidence"]["first_moves"], 0)
            self.assertEqual(row["evidence"]["responses"], 0)
        for offset in (3, 8):
            p.reset()
            for t in range(1, 351):
                p.update(obs(t, pair_row(2, t), pair_row(3, t, offset)))
            self.assertEqual([r["title"] for r in p.snapshot()], ["丧彪", "回声"])
            delta = p.update(obs(351, peer(2, 200, None)))
            self.assertEqual([(r["source_id"], r["title"]) for r in delta],
                             [(2, None), (3, None)])
            p.update(obs(352, peer(2), peer(3)))
            self.assertEqual(by_id(p)[2]["evidence"]["first_moves"], 0)

    def test_multiple_followers_one_lead_and_priority(self):
        p = RiderProfiler()
        for t in range(1, 355):
            rows = [peer(i, 420 if in_block(t-lag, (90, 200, 310), 5) else 200)
                    for i, lag in ((8, 0), (4, 4), (2, 7))]
            p.update(obs(t, *rows))
        profiles = by_id(p)
        self.assertEqual(profiles[8]["evidence"]["bursts"], 3)
        self.assertEqual(profiles[8]["evidence"]["first_moves"], 3)
        self.assertEqual(profiles[8]["title"], "丧彪")
        self.assertEqual(profiles[2]["title"], profiles[4]["title"])
        self.assertEqual(profiles[4]["title"], "回声")

    def test_confirm_hold_and_revoke_only_once(self):
        p = RiderProfiler({"confirm_s": 3, "hold_s": 45, "revoke_s": 5})
        changes = steady_until(p, 182)
        self.assertEqual([row["seq"] for row in changes], [182])
        for t in range(183, 241):
            changes += p.update(obs(t, peer(2, 220 if t % 2 else 180, 120)))
            if t == 200:
                self.assertIn("holding", p.snapshot()[0]["reasons"])
        self.assertEqual([(r["seq"], r["title"]) for r in changes],
                         [(182, "节奏王"), (227, None)])

    def test_coverage_and_no_zero_filling(self):
        for missing in (6, 7):
            p = RiderProfiler()
            for t in range(1, 64):
                w = None if t <= missing else (200 if t <= 60 else 400)
                p.update(obs(t, peer(2, w, 80)))
            e = p.snapshot()[0]["evidence"]
            self.assertEqual(e["power_60s_w"], 200 if missing == 6 else None)
            self.assertEqual(e["surges"], int(missing == 6))
        p.reset()
        for t in range(1, 300):
            p.update(obs(t, peer(2, 0, 0)))
        self.assertIsNone(p.snapshot()[0]["title"])
        self.assertEqual(p.snapshot()[0]["valid_s"], 299)

    def test_id_permutation_preserves_behavior(self):
        p, q = RiderProfiler(), RiderProfiler()
        for t in range(1, 361):
            p.update(obs(t, pair_row(2, t), pair_row(3, t, 6)))
            q.update(obs(t, pair_row(4, t, 6), pair_row(231, t)))
            a, b = by_id(p), by_id(q)
            for first, second in ((2, 231), (3, 4)):
                self.assertEqual(a[first]["title"], b[second]["title"])
                self.assertEqual(a[first]["evidence"], b[second]["evidence"])

    def test_config_decay_and_names(self):
        for bad in ({"min_events": 1}, {"x": 8}, {"confirm_s": True}):
            with self.assertRaises(ValueError):
                RiderProfiler(bad)
        self.assertTrue(all(len(v) == 2 for v in EDGE_SHORT_NAMES.values()))
        p = RiderProfiler({"evidence_s": 240, "min_events": 2})
        labels = []
        for t in range(1, 501):
            labels += p.update(obs(t, peer(2, 410 if in_block(t, (90, 200), 5)
                                           else 200, None)))
        self.assertEqual([r["title"] for r in labels], ["炸弹", None])
        self.assertEqual(labels[1]["reasons"], ["evidence_faded"])

    def test_thirty_minutes_and_baseline_invariance(self):
        tracks, changes = replay()
        self.assertEqual((tracks, changes), replay(NEW_BASES))
        self.assertEqual((tracks, changes), replay(shuffle=False))
        first, stats = summarize(tracks)
        self.assertEqual(set(first), set(EDGE_SHORT_NAMES))
        self.assertEqual(stats[7]["unknown"], 1800)
        self.assertEqual((tracks[2][499], tracks[2][-1]), ("丧彪", "回声"))
        self.assertEqual((tracks[3][499], tracks[3][-1]), ("回声", "丧彪"))
        self.assertEqual(tracks[8][499], "回声")  # Known coincidence failure.
        self.assertTrue(all(label is None for label in tracks[6][780:920]))


if __name__ == "__main__":
    tracks, changes = replay()
    first, stats = summarize(tracks)
    print("first", first)
    print("changes", changes)
    for i, data in stats.items():
        print(i, data)
    for name, other in [("scaled", replay(NEW_BASES)), ("sorted", replay(shuffle=False))]:
        print(name, "mismatched labels",
              sum(a != b for i in tracks for a, b in zip(tracks[i], other[0][i])),
              "same changes", changes == other[1])
