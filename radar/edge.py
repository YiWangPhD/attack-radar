"""Edge reference model. Host time is monotonic milliseconds, not wall time."""
from collections import deque
from dataclasses import asdict, dataclass
from .wire import Receiver, Status, check


@dataclass(frozen=True)
class SelfSample:
    edge_ms: int
    timer_state: str
    speed_mps: float | None = None
    hr_bpm: int | None = None
    power_w: int | None = None
    cadence_rpm: int | None = None

    def local(self, zones):
        hr = self.hr_bpm
        zone = None
        if hr is None:
            state = "missing_hr"
        elif (not isinstance(zones, (list, tuple)) or len(zones) != 6
              or any(type(v) is not int or v <= 0 for v in zones)
              or any(a >= b for a, b in zip(zones, zones[1:]))):
            state = "missing_zones"
        elif hr < zones[0]:
            state = "below"
        elif hr > zones[-1]:
            state = "above"
        else:
            state = "ok"
            zone = next(i for i in range(1, 6) if hr <= zones[i])
        return dict(asdict(self), hr_zone=zone, zone_status=state)


class Clock:
    def __init__(self):
        self.last = None

    def project(self, raw, arrival):
        reason = "initial"
        if self.last is not None:
            delta = (raw-self.last) % 2**32
            elapsed = arrival-self.arrival
            if 0 < delta < 2**31 and elapsed >= 0 and abs(delta-elapsed) <= 2000:
                self.extended += delta
                reason = None
            else:
                reason = "jump"
        if reason:
            self.extended = raw
            self.offset = arrival-raw
        self.last, self.arrival = raw, arrival
        target = self.extended+self.offset
        return target, arrival-target, reason


class Edge:
    def __init__(self, board_id, tolerance=1000, timeout=3000):
        self.board_id, self.tolerance, self.timeout = board_id, tolerance, timeout
        self.history = deque(maxlen=63)
        self.samples = deque(maxlen=64)
        self.status = self.receiver = self.last_rx = self.last_sample = None
        self.clock = Clock()

    def connect(self, data):
        status = Status.read(data)
        check(status.board_id == self.board_id, "Unconfirmed board")
        self.disconnect()
        self.status = status
        self.receiver = Receiver(status)

    def disconnect(self):
        self.status = self.receiver = self.last_rx = self.last_sample = None
        self.clock = Clock()
        self.samples.clear()

    def sample(self, info, zones):
        if self.last_sample is not None and (
            info.edge_ms < self.last_sample["edge_ms"] or
            info.timer_state != self.last_sample["timer_state"]
        ):
            self.clock = Clock()
            self.samples.clear()
        self.last_sample = info.local(zones)
        self.samples.append(self.last_sample)

    def tick(self, now, packets):
        """Close one scheduled second; emit even when no notification arrived."""
        s = self.status
        expired = self.last_rx is not None and now-self.last_rx >= self.timeout
        if expired:
            self.receiver.expire()
            self.clock = Clock()
            # Keep native samples from this second; never borrow across the outage.
            while self.samples and self.samples[0]["edge_ms"] <= now-1000:
                self.samples.popleft()
        frame = None
        if s:
            for p in packets:
                complete = self.receiver.push(p)
                if complete:
                    frame = complete
        obs = dict(edge_tick_ms=now, edge_rx_ms=None, session_id=s.session_id if s else None,
                   mode=("demo" if s.demo else "live") if s else None,
                   scope=("roster" if s.scope else "fixed") if s else None,
                   self_binding=("confirmed" if s.bound else "unknown") if s else "unknown",
                   seq=None, board_ms=None, complete=False, scan_ok=None, truncated=None,
                   quality=None, visible_ids=None, visible_count=None, peer_count=None,
                   power_valid_count=None, sources=[], aligned=False, alignment_error_ms=None,
                   offset_ms=None, residual_ms=None, clock_reset=None, seq_gap=None,
                   age_ms=None if self.last_rx is None else now-self.last_rx,
                   state="disconnected" if not s else "expired" if expired else "gap",
                   **{"self": self.last_sample})
        if frame:
            self.last_rx = now
            paused = frame.paused or bool(self.last_sample and
                                          self.last_sample["timer_state"] != "running")
            counts = frame.counts(s) if not paused else (None,)*3
            obs.update(edge_rx_ms=now, age_ms=0, seq=frame.seq, board_ms=frame.board_ms,
                       complete=True, scan_ok=frame.scan_ok, truncated=frame.truncated,
                       quality=frame.quality, visible_count=counts[0], peer_count=counts[1],
                       power_valid_count=counts[2], seq_gap=self.receiver.gap,
                       state="paused" if paused else "ok" if counts[0] is not None else "degraded")
            if paused:
                self.samples.clear()
                self.clock = Clock()
            else:
                target, residual, reason = self.clock.project(frame.board_ms, now)
                obs.update(residual_ms=residual, offset_ms=self.clock.offset, clock_reset=reason)
                if reason == "jump":
                    self.samples.clear()
                    if self.last_sample:
                        self.samples.append(self.last_sample)
                if self.samples:
                    nearest = min(self.samples, key=lambda x: abs(x["edge_ms"]-target))
                    error = nearest["edge_ms"]-target
                    obs["alignment_error_ms"] = error
                    if abs(error) <= self.tolerance:
                        obs["aligned"] = True
                        obs["self"] = nearest
                if frame.scan_ok:
                    obs["sources"] = [asdict(r) for r in frame.sources]
                    if counts[0] is not None:
                        obs["visible_ids"] = [r.source_id for r in frame.sources if r.visible]
        # The selected native sample can be reused on later ticks. Give the
        # caller and history separate copies, both detached from that sample.
        entry = obs.copy()
        native = obs["self"]
        if native is not None:
            obs["self"] = native.copy()
            entry["self"] = native.copy()
        # V1 source fields are scalars or tuples of scalars.
        entry["sources"] = [source.copy() for source in obs["sources"]]
        if obs["visible_ids"] is not None:
            entry["visible_ids"] = obs["visible_ids"].copy()
        self.history.append(entry)
        return obs
