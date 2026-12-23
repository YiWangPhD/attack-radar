"""Causal evidence for alternating pulls. No event writes or lookahead."""

from collections import deque
from dataclasses import dataclass
from statistics import median


@dataclass(frozen=True, slots=True)
class _Config:
    baseline_s: int = 12
    min_turn_s: int = 3
    max_turn_s: int = 42
    handoff_s: int = 2
    rise_w: float = 40
    rise_ratio: float = .18

    def __post_init__(self):
        for value, lo, hi in ((self.baseline_s, 4, 60), (self.min_turn_s, 2, 30),
                              (self.max_turn_s, self.min_turn_s, 120),
                              (self.handoff_s, 0, 6)):
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError("invalid duration")
        for value in (self.rise_w, self.rise_ratio):
            if type(value) not in (int, float) or not 0 < value < 65535:
                raise ValueError("invalid rise threshold")


def _output(reason, state="none", score=0., ids=(), extra=()):
    return dict(state=state, score=score, source_ids=list(ids), reasons=[reason, *extra])


def _unknown(reason):
    return _output(reason, "unknown", None)


def _valid(x, limit):
    return type(x) in (int, float) and 0 <= x <= limit


def _mean(row, channel, limit):
    try:
        n, total = row["counts"][channel], row["sums"][channel]
    except (TypeError, IndexError, KeyError):
        return None
    if type(n) is int and 0 < n <= 255 and _valid(total, limit * n):
        return total / n
    return None


# None is the native rider, disjoint from every wire ID (including 1).
def _samples(obs):
    values, seen = {}, set()
    native = obs.get("self")
    if isinstance(native, dict):
        me = native.get("source_id")
        if type(me) is int:
            seen.add(me)
        if obs.get("aligned") is True and native.get("timer_state") == "running":
            p, c = native.get("power_w"), native.get("cadence_rpm")
            values[None] = (p if _valid(p, 65534) else None,
                            c if _valid(c, 254) else None)
    for row in obs["sources"]:
        if not isinstance(row, dict):
            continue
        key = row.get("source_id")
        if type(key) is not int or not 1 <= key <= 254:
            continue
        if key in seen:
            values.pop(key, None)
        elif row.get("visible") is True and row.get("role") == "peer":
            values[key] = (_mean(row, 0, 65534), _mean(row, 1, 254))
        seen.add(key)
    return values


@dataclass(frozen=True, slots=True)
class _Turn:
    rider: int | None
    start: int
    stop: int  # first measured low second
    gain: float

    @property
    def length(self):
        return self.stop - self.start


class _Track:
    """Rolling cruise reference, frozen during a high interval."""

    def __init__(self):
        self.cruise = deque(maxlen=60)
        self.last = self.start = None
        self.on_bike = False
        self.gains = []
        self.veto = None

    def step(self, key, t, p, rpm, cfg):
        """Return a completed pull, or a reason to break the exchange chain."""
        contiguous = self.last == t - 1 and self.on_bike
        self.last, self.on_bike = t, p >= 50
        if len(self.cruise) >= cfg.baseline_s:
            base = median(w for w, _ in self.cruise)
            gain = p - base
            threshold = max(cfg.rise_w, cfg.rise_ratio * base)
            high = gain >= threshold * (1 if self.start is None else .6)
            if high:
                if self.start is None:
                    self.start = t
                    if not contiguous:
                        self.veto = "uncertain_start"
                if t - self.start >= cfg.max_turn_s:
                    # A permanent change of pace must not block future exchanges.
                    self.start = self.veto = None
                    self.gains.clear()
                    self.cruise.clear()
                    self.cruise.append((p, rpm))
                    return None, "too_long"
                if not self.veto:
                    cadences = [c for _, c in self.cruise if c is not None]
                    surge = (gain > max(175, .8 * base) or
                             (gain > 100 and rpm is not None and
                              len(cadences) >= cfg.baseline_s // 2 and
                              rpm - median(cadences) >= 14))
                    if len(self.gains) >= 3:
                        # A second step above all recent samples is stronger
                        # evidence than a high reading relative to another lap.
                        peak = max(self.gains[-3:])
                        surge |= gain > peak + max(22, .2 * peak)
                        surge |= _excess(gain, median(self.gains))
                    if surge:
                        self.veto = "power_outlier"
                    self.gains.append(gain)
                return None, self.veto

        turn = error = None
        if self.start is not None:
            if (self.veto or not contiguous or not self.on_bike or
                    len(self.gains) < cfg.min_turn_s):
                error = self.veto or "incomplete_pull"
            else:
                # Trim the softer edges of a ramp without relying on a single peak.
                gains = sorted(self.gains)
                turn = _Turn(key, self.start, t, median(gains[len(gains) // 3:]))
            self.start, self.veto = None, None
            self.gains.clear()
        if self.on_bike:
            self.cruise.append((p, rpm))
        return turn, error


def _excess(gain, reference):
    return gain > reference + max(38, .4 * reference)


class RotationDetector:
    """One instance per ride. Call with inner observation and pipeline signals."""

    def __init__(self, config=None):
        if config is not None and not isinstance(config, dict):
            raise TypeError("config must be a dict or None")
        self._cfg = _Config(**(config or {}))
        self.reset()

    def reset(self):
        self._context = self._seq = self._tick = None
        self._holes = self._numbered = self._t = 0
        self._tracks = {}
        # More than two full cycles at the wire capacity, independent of ride length.
        self._turns = deque(maxlen=64)

    def _accept(self, obs):
        """Defer gap accounting until the next good frame reports its distance."""
        gap = obs.get("state") == "gap"
        session, mode = obs.get("session_id"), obs.get("mode")
        if gap and self._context is not None:
            session = self._context[0] if session is None else session
            mode = self._context[1] if mode is None else mode
        context = session, mode
        if context != self._context:
            self.reset()
            self._context = context
        seq, tick = obs.get("seq"), obs.get("edge_tick_ms")
        numbered = type(seq) is int and 0 <= seq < 65536
        distance = 0
        if self._seq is not None and numbered and (gap or obs.get("state") == "ok"):
            distance = (seq - self._seq) % 65536
            if not self._numbered < distance < 32768:
                return "out_of_order"
        if (gap and (seq is None or numbered) and obs.get("truncated") in (False, None)
                and obs.get("self_binding") in (None, "confirmed")):
            if _valid(tick, 1e100):
                if not numbered and self._tick is not None and tick <= self._tick:
                    return "out_of_order"
                self._tick = tick
            if numbered and self._seq is not None:
                self._numbered = distance
                self._holes = max(self._holes, distance)
            else:
                self._holes = min(32768, self._holes + 1)
            # When continuity is already lost, roll the cursor forward using
            # verified gap numbers. Preserve the missing count for rewarm-up.
            if self._holes > 1 and self._numbered:
                self._seq = (self._seq + self._numbered) % 65536
                self._numbered = 0
            return "gap"
        lost = obs.get("seq_gap", 0)
        if not (obs.get("state") == "ok" and numbered and type(lost) is int and lost >= 0
                and (type(session) is int or (type(session) is str and session))
                and type(mode) is str and mode and _valid(tick, 1e100)
                and obs.get("complete") is True and obs.get("scan_ok") is True
                and obs.get("truncated") is False and obs.get("self_binding") == "confirmed"
                and isinstance(obs.get("sources"), (tuple, list))):
            self.reset()
            return "untrusted_frame"
        missing = max(self._holes, distance - 1, lost)
        if missing > 1:
            self._tracks.clear()
            self._turns.clear()
        self._t += 1 + min(missing, 2)
        self._holes = self._numbered = 0
        self._seq, self._tick = seq, tick
        return None

    def _linked(self, key, start):
        if not self._turns:
            return False
        tail = self._turns[-1]
        return (tail.rider != key and start > tail.start and
                abs(start - tail.stop) <= self._cfg.handoff_s)

    def _forget(self, key):
        if key not in self._tracks:
            return
        if self._tracks.pop(key).start is not None:
            self._turns.clear()
        # No evidence may cross an identity that went offline.
        suffix = next((i for i, x in enumerate(reversed(self._turns)) if x.rider == key), None)
        if suffix is not None:
            while len(self._turns) > suffix:
                self._turns.popleft()

    def update(self, obs, signals):
        # Pipeline events also fire on normal pulls. They are deliberately
        # neither required nor consumed as labels, and never edited.
        if not isinstance(obs, dict):
            self.reset()
            return _unknown("untrusted_frame")
        error = self._accept(obs)
        if error:
            return _unknown(error)
        t, cfg = self._t, self._cfg
        samples = _samples(obs)
        missing_lead = False
        for key in self._tracks.keys() - samples.keys():
            missing_lead |= self._tracks[key].start is not None
            self._forget(key)
        ended, active = [], []
        ready = 0
        peer_ready = False
        for key, (p, rpm) in samples.items():
            track = self._tracks.get(key)
            if track and t - track.last > 2:
                self._forget(key)
                track = None
            if p is None:
                missing_lead |= track is not None and track.start is not None
                continue
            if track is None:
                track = self._tracks[key] = _Track()
            if len(track.cruise) >= cfg.baseline_s:
                ready += 1
                peer_ready |= key is not None
            turn, problem = track.step(key, t, p, rpm, cfg)
            if turn:
                ended.append(turn)
            if problem:
                error = problem
            if track.start is not None:
                active.append(key)

        # Wait for a real fall. A short overlap may leave the outgoing
        # rider eligible, but the new rider cannot inherit that evidence.
        active.sort(key=lambda k: self._tracks[k].start)
        joint = False
        if len(active) > 1:
            a, b = (self._tracks[k].start for k in active[:2])
            if len(active) > 2 or a == b or t - b >= cfg.handoff_s:
                joint = True
                error = "joint_effort"
        if len(ended) > 1:
            error = "joint_release"
        if error:
            self._turns.clear()
            if joint:
                for key in active:
                    self._tracks[key].veto = error
        elif ended:
            turn = ended[0]
            if not self._linked(turn.rider, turn.start):
                self._turns.clear()
            self._turns.append(turn)

        if not peer_ready or ready < 2 or missing_lead:
            return _unknown("insufficient_power")
        if error:
            return _output(error)
        if not active:
            if self._turns and t - self._turns[-1].stop > cfg.handoff_s:
                self._turns.clear()
            return _output("no_pull")
        return self._evidence(active[0])

    def _evidence(self, key):
        current = self._tracks[key]
        if not self._linked(key, current.start):
            self._turns.clear()
            return _output("no_handoff")
        if len(self._turns) < 2:
            return _output("single_handoff")
        history = list(self._turns)
        previous = [x for x in history if x.rider == key]
        if not previous:
            if len(current.gains) < 2:
                return _output("awaiting_pull")
            return _output("handoff", "possible", .45, extra=["first_pass"])

        last = previous[-1]
        if _excess(max(current.gains), last.gain):
            current.veto = "power_outlier"
            self._turns.clear()
            return _output(current.veto)
        limit = last.length * 1.5 + 1
        if len(previous) >= 2 and abs(last.length - previous[-2].length) <= 1:
            limit = max(last.length, previous[-2].length) + self._cfg.handoff_s
        if self._t - current.start + 1 > limit:
            return _output("overdue")
        if current.gains[-1] < .55 * last.gain:
            return _output("weak_pull")

        # A single skipped pull should not erase the preceding regular order.
        incoming = history[-1].rider
        successors = [b.rider for a, b in zip(history, history[1:]) if a.rider == incoming]
        predecessors = [a.rider for a, b in zip(history, history[1:]) if b.rider == key]
        if ((successors and key not in successors[-2:]) or
                (predecessors and incoming not in predecessors[-2:])):
            return _output("handoff", "possible", .55, extra=["order_change"])
        reasons = ["return", "similar_power"]
        score = .78
        if successors:
            if successors[-1] == key and predecessors[-1] == incoming:
                reasons.append("same_order")
                score += .08
            else:
                reasons.append("order_restored")
        if len(previous) >= 2:
            period = last.start - previous[-2].start
            if abs(current.start - last.start - period) <= max(2, period * .25):
                reasons.append("stable_period")
                score += .09
            else:
                reasons.append("tempo_change")
                score -= .07
        ids = () if key is None else (key,)
        if key is None:
            reasons.append("self_pull")
        return _output("handoff", "likely", round(score, 2), ids, reasons)
