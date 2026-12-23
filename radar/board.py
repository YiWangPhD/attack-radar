"""Board reference model. Inputs are decoded ANT fields, never radio traffic."""
from collections import deque
from dataclasses import dataclass
from .wire import (Record, Snapshot, BAD_RPM, BAD_W, DUP, LATE, OFFLINE,
                   UNSUPPORTED, CONFLICT, OVERFLOW, ROLES, check)


@dataclass(frozen=True, order=True)
class Key:
    device_number: int
    device_type: int
    transmission_type: int


@dataclass(frozen=True)
class Packet:
    key: Key | None
    rx_ms: int
    page: int
    event_count: int | None = None
    power_w: int | None = None
    cadence_rpm: int | None = None
    rssi_dbm: int | None = None


class Source:
    def __init__(self, ident, role):
        self.ident, self.role = ident, role
        self.reset()

    def reset(self):
        self.stamps = [None]*4
        self.values = [None]*3
        self.event = self.page = self.page_event = None
        self.clear_bucket()

    def clear_bucket(self):
        self.rx = self.samples = self.quality = 0
        self.sums = [0]*3
        self.counts = [0]*3

    def add(self, i, value, ms):
        self.stamps[i+1] = ms
        self.values[i] = value
        self.sums[i] += value
        self.counts[i] += 1

    def receive(self, p, rssi, window):
        if self.rx == 255:
            self.quality |= OVERFLOW
            return
        if self.stamps[0] is not None and p.rx_ms-self.stamps[0] >= window:
            self.event = None
        self.rx += 1
        self.stamps[0] = p.rx_ms
        self.page, self.page_event = p.page, p.event_count
        if rssi and p.rssi_dbm is not None and -128 <= p.rssi_dbm <= 127:
            self.add(2, p.rssi_dbm, p.rx_ms)
        if p.page != 16 or p.event_count is None:
            self.quality |= UNSUPPORTED
            return
        if self.event is not None:
            delta = (p.event_count-self.event) % 256
            if not 0 < delta < 128:
                self.quality |= DUP if delta == 0 else LATE
                return
        self.event = p.event_count
        accepted = False
        for i, (value, limit, bad) in enumerate(((p.power_w, 65535, BAD_W),
                                                  (p.cadence_rpm, 255, BAD_RPM))):
            if value is None:
                continue
            if not 0 <= value < limit:
                self.quality |= bad
                continue
            self.add(i, value, p.rx_ms)
            accepted = True
        self.samples += int(accepted)

    def finish(self, end, window, ttl):
        ages = tuple(None if t is None else end-t for t in self.stamps)
        visible = ages[0] < window
        values = [v if visible and age is not None and age < limit else None
                  for age, limit, v in zip(ages[1:], ttl, self.values)]
        record = Record(self.ident, self.role, visible, *values,
                        tuple(None if a is None else min(254, a//100) for a in ages),
                        self.quality | (0 if visible else OFFLINE),
                        tuple(self.sums), tuple(self.counts), self.rx, self.samples,
                        self.page, self.page_event, self.stamps[2] is not None)
        self.clear_bucket()
        return record


class Board:
    def __init__(self, status, roster, *, start=0, seq=0, window=3000,
                 ttl=(3000, 3000, 3000)):
        status.encode()
        check(len(roster) <= 254 and all(role in ROLES for role in roster.values()))
        check(all(isinstance(k, Key) and 0 < k.device_number <= 65535 and
                  0 <= k.device_type <= 255 and 0 <= k.transmission_type <= 255 for k in roster))
        check(sum(r == "self" for r in roster.values()) == int(status.bound))
        check(0 < window <= 65535 and len(ttl) == 3 and min(ttl) > 0)
        self.status, self.roster = status, dict(roster)
        self.sources = {}
        self.start, self.seq, self.window, self.ttl = start, seq, window, ttl
        self.history = deque(maxlen=63)

    def tick(self, packets, *, healthy=True, paused=False, disconnected=False):
        end = self.start + 1000
        quality = 0
        if not healthy or not self.status.scan or paused or disconnected:
            for source in self.sources.values():
                source.reset()
            self.history.append(None)
            records = []
        else:
            for p in sorted(packets, key=lambda p: p.rx_ms):
                if p.key is None:
                    quality |= CONFLICT
                    continue
                if p.key not in self.roster:
                    continue
                check(self.start <= p.rx_ms < end and 0 <= p.page <= 255)
                check(p.event_count is None or 0 <= p.event_count <= 255)
                if p.key not in self.sources:
                    self.sources[p.key] = Source(len(self.sources)+1, self.roster[p.key])
                self.sources[p.key].receive(p, self.status.rssi, self.window)
            records = [s.finish(end, self.window, self.ttl) for s in self.sources.values()
                       if s.stamps[0] is not None]
            if any(r.quality & OVERFLOW for r in records) or len(records) > self.status.capacity:
                quality |= OVERFLOW
            self.history.append(tuple(records) if not quality else None)
        rows = sorted(records, key=lambda r: (not r.visible, r.source_id))[:self.status.capacity]
        frame = Snapshot(self.seq, end % 2**32, tuple(sorted(rows, key=lambda r: r.source_id)),
                         healthy and not disconnected and self.status.scan,
                         bool(quality & OVERFLOW), paused, quality, self.window)
        self.start, self.seq = end, (self.seq+1) % 65536
        return frame
