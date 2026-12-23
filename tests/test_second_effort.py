"""Independent counterexamples for the onset, recovery and source guards."""
import unittest

from radar.attack_v2 import DetectorV2
from radar.decision import DecisionEngine


def frame(t, *watts, **extra):
    peers = [dict(source_id=i, visible=True, role="peer", power_w=999,
                  sums=[w or 0, 0], counts=[int(w is not None), 0])
             for i, w in enumerate(watts, 2)]
    return dict(session_id=1, mode="demo", state="ok", seq=t % 65536,
                edge_tick_ms=t * 1000, seq_gap=0, complete=True, scan_ok=True,
                truncated=False, self_binding="confirmed", sources=peers) | extra


def events(tail):
    d = DetectorV2()
    return [(i, e["episode_id"], e["reasons"][-1]) for i, w in
            enumerate([200] * 60 + tail, 1) for e in d.update(frame(i, w))
            if e["type"] == "attack"]


def event(sid, ep=1, hint=False, second=False):
    return dict(type="attack_hint" if hint else "attack", source_id=sid,
                episode_id=ep, reasons=["second_step"] if second else [],
                features=dict(dp_w=120, dp_rel=.60))


def feed(d, t, watts, *items, group=(), rotation=None, **kw):
    return d.update(frame(t, *watts, **kw), dict(individual=items, group=list(group)), rotation)


class SustainedEffort(unittest.TestCase):
    def test_rapid_second_step_is_a_fresh_episode_at_most_once(self):
        self.assertEqual(events([320]*5 + [510]*4 + [780]*5),
                         [(63, 1, "sustained_3s"), (68, 2, "second_step")])

    def test_early_upgrade_id_and_confirmation_are_independent_of_hint_setting(self):
        for enabled in (True, False):
            v = DetectorV2(dict(enable_hints=enabled))
            seq = [(t, e["type"], e["episode_id"]) for t, w in
                   enumerate([200]*60 + [320]*5 + [510]*6, 1)
                   for e in v.update(frame(t, w)) if t > 65]
            hint = [(67, "attack_hint", 2)] if enabled else []
            self.assertEqual(seq, hint + [(68, "attack", 2)])

    def test_failed_hint_does_not_release_prior_cooldown(self):
        d, v = DecisionEngine(), DetectorV2()
        out = []
        for t, w in enumerate([200]*60 + [320]*5 + [510]*2 + [320]*5, 1):
            obs = frame(t, w)
            sig = dict(individual=v.update(obs), group=[])
            out.extend((t, a["type"], a["alert_id"]) for a in d.update(obs, sig) if t > 65)
        self.assertEqual(out, [(67, "hint", 2), (70, "cancel", 2)])

    def test_two_levels_cannot_share_confirmation_samples(self):
        self.assertEqual(events([320]*2 + [550]*4), [(65, 1, "sustained_3s")])

    def test_equal_rebound_noise_and_short_spikes_do_not_rearm(self):
        for tail in ([315, 340, 328, 330], [200]*4 + [320]*5,
                     [550, 550, None, 320], [540, 320, 320], [550, None, 550, 320]):
            with self.subTest(tail=tail):
                self.assertEqual(events([320]*5 + tail), [(63, 1, "sustained_3s")])

    def test_only_stronger_reentry_after_leaving_the_front(self):
        e = events([320]*5 + [200]*3 + [450]*3)
        self.assertEqual(e[-1], (71, 2, "second_step"))

    def test_no_reuse_after_session_change_or_pause(self):
        for change in (dict(state="paused"), dict(session_id=2), dict(truncated=True)):
            d = DetectorV2()
            for t in range(1, 66):
                d.update(frame(t, 200 if t <= 60 else 320))
            self.assertFalse(d.update(frame(66, 560, **change)))
            for t in range(67, 73):
                self.assertFalse(d.update(frame(t, 560)))

    def test_v2_and_decision_both_pierce_cooldown_once(self):
        d, v = DecisionEngine(), DetectorV2()
        out = []
        for i, w in enumerate([200]*60 + [320]*6 + [550]*6, 1):
            obs = frame(i, w)
            sig = dict(individual=v.update(obs), group=[])
            out.extend((i, a["alert_id"]) for a in d.update(obs, sig) if a["type"] == "solo")
            self.assertFalse(d.update(obs, sig))
        self.assertEqual(out, [(63, 1), (69, 2)])


class DecisionGuards(unittest.TestCase):
    def test_tag_without_measured_step_cannot_pierce_cooldown(self):
        d = DecisionEngine()
        for i in range(1, 15):
            feed(d, i, [320])
        self.assertTrue(feed(d, 15, [320], event(2)))
        self.assertFalse(feed(d, 16, [320], event(2, ep=2, second=True)))

    def test_drop_must_be_measured_and_return_near_cruise(self):
        for endpoint, expected in [(200, False), (380, True), (None, True), (0, True)]:
            d = DecisionEngine()
            for t in range(1, 18):
                feed(d, t, [200, 200 if t < 13 else 500])
            for t in (18, 19):
                feed(d, t, [320, endpoint])
            out = feed(d, 20, [320, endpoint], event(2))
            self.assertEqual(bool(out), expected)

    def test_waiting_for_sync_does_not_issue_a_missing_source(self):
        d = DecisionEngine()
        for t in range(1, 18):
            feed(d, t, [200 if t < 13 else 320, 200])
        for t in (18, 19):
            feed(d, t, [550, 200])
        self.assertFalse(feed(d, 20, [550, 320], event(2, second=True), event(3, hint=True)))
        self.assertFalse(feed(d, 21, [None, 320]))

    def test_response_exception_does_not_bypass_current_rotation(self):
        d = DecisionEngine()
        for t in range(1, 15):
            feed(d, t, [200, 200, 200, 200])
        for t in (15, 16):
            feed(d, t, [320, 320, 200, 200])
        response = dict(type="response", leaders=[2], responders=[3])
        rot = dict(state="likely", score=.90, source_ids=[3])
        out = feed(d, 17, [320, 320, 200, 200], event(2), event(3),
                   group=[response], rotation=rot)
        self.assertEqual([(a["type"], a["source_ids"]) for a in out], [("solo", [2])])

    def test_history_is_bounded_and_isolated(self):
        d = DecisionEngine()
        for t in range(1, 400):
            feed(d, t, [250, 200])
        self.assertLessEqual(len(d._peers[2].power), 48)
        feed(d, 400, [200, 300], session_id=8)
        self.assertEqual(list(d._peers[2].power), [200])
