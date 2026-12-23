"""Hand-built, paired one-second rides, exercised through all three real stages."""

import unittest

from radar.decision import DecisionEngine
from radar.pipeline import Pipeline
from radar.rotation import RotationDetector


LINE = (11, 23, 37, 48)
PEERS = LINE + (54, 72)
START = 71
TURN = 12
# The fourth rider has held 320 W for five seconds before any extra surge.
RISE = START + 3 * TURN + 5
END = START + 4 * TURN - 1


def _ride(*bursts, laps=1, cadence=True):
    """Each burst adds (watts, rpm) to a specified rider for an inclusive interval."""
    pipe, rotation, engine = Pipeline(), RotationDetector(), DecisionEngine()
    alerts = []
    for t in range(1, START + laps * len(LINE) * TURN):
        puller = LINE[((t - START) // TURN) % len(LINE)] if t >= START else None
        rows = []
        for sid in PEERS:
            w, rpm = (320, 89) if sid == puller else (200, 84)
            for rider, start, stop, extra_w, extra_rpm in bursts:
                if sid == rider and start <= t <= stop:
                    w += extra_w
                    rpm += extra_rpm
            rows.append(dict(source_id=sid, visible=True, role="peer",
                             counts=[2, 2 if cadence else 0, 2],
                             sums=[w * 2, rpm * 2 if cadence else 0, -104],
                             power_w=w, cadence_rpm=rpm if cadence else None))
        obs = dict(state="ok", session_id=17, mode="demo", seq=t, seq_gap=0,
                   edge_tick_ms=t * 1000, self_binding="confirmed", truncated=False,
                   complete=True, scan_ok=True, aligned=True, sources=rows,
                   self=dict(power_w=200, cadence_rpm=84 if cadence else None,
                             edge_ms=t * 1000, timer_state="running"))
        signals = pipe.update(obs)
        evidence = rotation.update(obs, signals)
        alerts.extend((t, event) for event in engine.update(obs, signals, evidence))
    return alerts


def _confirmed(alerts, start=RISE):
    # Count every issued confirmation, including a later retracted one.
    return [(a["type"], a["source_ids"]) for t, a in alerts
            if t >= start and a["type"] in ("solo", "joint")]


class RelayCases(unittest.TestCase):
    def test_ordinary_handoffs_are_quiet_after_two_observed_pulls(self):
        # No penalty for the ambiguous opening. Include new and returning riders.
        self.assertEqual(_confirmed(_ride(laps=2), START + 2 * TURN), [])

    def test_second_sustained_step_by_same_puller(self):
        for cadence in (True, False):
            with self.subTest(cadence=cadence):
                alerts = _ride((48, RISE, END, 230, 16), cadence=cadence)
                self.assertEqual(_confirmed(alerts), [("solo", [48])])

    def test_real_surge_at_handoff_is_not_suppressed(self):
        # The same third turn, now with a distinct 550 W effort at takeover.
        start = START + 2 * TURN
        alerts = _ride((37, start, start + TURN - 1, 230, 16))
        target = [(t, a) for t, a in alerts if start <= t < start + TURN]
        self.assertEqual(_confirmed(target, start), [("solo", [37])])

    def test_later_lap_puller_can_attack(self):
        shift = len(LINE) * TURN
        alerts = _ride((48, RISE + shift, END + shift, 230, 16), laps=2)
        self.assertEqual(_confirmed(alerts, RISE + shift), [("solo", [48])])

    def test_joint_includes_rider_already_pulling(self):
        alerts = _ride((48, RISE, END, 230, 16), (54, RISE, END, 210, 17),
                       (72, RISE, END, 210, 17))
        self.assertEqual(_confirmed(alerts), [("joint", [48, 54, 72])])

    def test_late_follower_is_not_a_co_initiator(self):
        alerts = _ride((48, RISE, END, 230, 16), (54, RISE + 4, END, 210, 17))
        self.assertEqual(_confirmed(alerts), [("solo", [48])])

    def test_synchronous_pack_sprint_is_not_a_breakaway(self):
        alerts = _ride(*[(sid, RISE, END, 230, 16) for sid in PEERS])
        self.assertEqual(_confirmed(alerts), [])

    def test_short_spike_above_pull_does_not_confirm(self):
        for duration in (1, 2):
            with self.subTest(duration=duration):
                alerts = _ride((48, RISE, RISE + duration - 1, 230, 16))
                self.assertEqual(_confirmed(alerts), [])
