"""Version 1 wire types, validation and notification reassembly."""
from dataclasses import dataclass
from struct import Struct

SERVICE, STATUS_UUID, SNAPSHOT_UUID = (
    f"2fe8932{i}-f44c-49d1-9a7d-b84970d97812" for i in "456"
)
STATUS = Struct("<BBIHBBBB")
FRAGMENT = Struct("<HHBB")
HEADER = Struct("<BBIBBBBHH")
SOURCE = Struct("<BBHBbBBBBHIHhBBBBBBBB")
ROLES = ("unknown", "self", "peer")
UNSUPPORTED, BAD_RPM, BAD_W, DUP, LATE, OFFLINE, CONFLICT, OVERFLOW = (
    1 << i for i in range(8)
)


def check(ok, message="Invalid v1 data"):
    if not ok:
        raise ValueError(message)


@dataclass(frozen=True)
class Status:
    session_id: int
    board_id: int = 0x01020304
    demo: bool = True
    scope: int = 0
    capacity: int = 20
    scan: bool = True
    rssi: bool = True
    bound: bool = True

    def encode(self):
        check(0 < self.session_id <= 65535 and 1 <= self.capacity <= 20)
        check(self.scope in (0, 1) and self.demo in (False, True))
        caps = self.scan | self.rssi << 1 | self.bound << 2
        return STATUS.pack(1, self.demo, self.board_id, self.session_id,
                           self.scope, self.capacity, caps, 0)

    @classmethod
    def read(cls, data):
        check(len(data) == STATUS.size)
        v, mode, board, sid, scope, cap, bits, pad = STATUS.unpack(data)
        s = cls(sid, board, bool(mode), scope, cap, bool(bits & 1),
                bool(bits & 2), bool(bits & 4))
        check(s.encode() == data)
        return s


@dataclass(frozen=True)
class Record:
    source_id: int
    role: str
    visible: bool
    power_w: int | None
    cadence_rpm: int | None
    rssi_dbm: int | None
    ages: tuple  # 100 ms ticks, None = never
    quality: int
    sums: tuple
    counts: tuple
    rx_count: int
    sample_count: int
    page: int
    event_count: int | None
    cadence_from_page16: bool

    def encode(self):
        vals = (self.power_w, self.cadence_rpm, self.rssi_dbm)
        flags = ROLES.index(self.role) | self.visible << 2
        flags |= sum((x is not None) << (i+3) for i, x in enumerate(vals))
        meta = (self.event_count is not None) | self.cadence_from_page16 << 1
        return SOURCE.pack(self.source_id, flags, *(v or 0 for v in vals),
                           *(255 if a is None else a for a in self.ages),
                           self.quality, *self.sums, *self.counts,
                           self.rx_count, self.sample_count, self.page,
                           self.event_count or 0, meta)

    @classmethod
    def read(cls, data):
        ident, f, w, rpm, dbm, *x = SOURCE.unpack(data)
        check(0 < ident < 255 and f & 3 != 3 and x[4] <= 255)
        values = [v if f & (8 << i) else None for i, v in enumerate((w, rpm, dbm))]
        r = cls(ident, ROLES[f & 3], bool(f & 4), *values,
                tuple(None if a == 255 else a for a in x[:4]), x[4],
                tuple(x[5:8]), tuple(x[8:11]), x[11], x[12], x[13],
                x[14] if x[15] & 1 else None, bool(x[15] & 2))
        check(r.encode() == data and r.sample_count <= r.rx_count)
        check(r.visible != bool(r.quality & OFFLINE) and r.ages[0] is not None)
        check(all(v is None or (r.visible and a is not None)
                  for v, a in zip(values, r.ages[1:])))
        check(r.cadence_rpm != 255 and r.power_w != 65535)
        check(r.cadence_from_page16 == (r.ages[2] is not None))
        check(max(r.counts[:2]) <= r.sample_count and r.counts[2] <= r.rx_count)
        for n, total, low, high in zip(r.counts, r.sums, (0, 0, -128), (65534, 254, 127)):
            check(low*n <= total <= high*n)
        return r


@dataclass(frozen=True)
class Snapshot:
    seq: int
    board_ms: int
    sources: tuple
    scan_ok: bool = True
    truncated: bool = False
    paused: bool = False
    quality: int = 0
    visibility_ms: int = 3000

    def counts(self, status):
        if not self.scan_ok or self.truncated or self.paused or self.quality & CONFLICT:
            return (None,)*3
        seen = [r for r in self.sources if r.visible]
        peers = None
        if status.bound and all(r.role != "unknown" for r in seen):
            peers = sum(r.role == "peer" for r in seen)
        return len(seen), peers, sum(r.power_w is not None for r in seen)

    def packets(self, status):
        ids = [r.source_id for r in self.sources]
        check(ids == sorted(set(ids)) and len(ids) <= status.capacity)
        check(self.visibility_ms > 0 and self.quality & ~(CONFLICT | OVERFLOW) == 0)
        check(not self.quality & OVERFLOW or self.truncated)
        check(not any(r.quality & OVERFLOW for r in self.sources) or self.truncated)
        check(not self.scan_ok or status.scan)
        check(sum(r.role == "self" for r in self.sources) <= int(status.bound))
        check(status.rssi or all(r.rssi_dbm is None and not r.counts[2] and r.ages[3] is None
                                 for r in self.sources))
        flags = self.scan_ok | self.truncated << 1 | self.paused << 2
        head = HEADER.pack(1, flags, self.board_ms, len(ids),
                           *(255 if c is None else c for c in self.counts(status)),
                           self.quality, self.visibility_ms)
        body = head + b"".join(r.encode() for r in self.sources)
        total = 1 + len(ids)*2
        return [FRAGMENT.pack(status.session_id, self.seq, i, total)
                + body[i*14:i*14+14] for i in range(total)]

    @classmethod
    def read(cls, status, seq, body):
        check(len(body) >= HEADER.size)
        v, f, ms, n, vis, peer, valid, q, window = HEADER.unpack_from(body)
        check(v == 1 and f < 8 and len(body) == 14 + n*28)
        rows = tuple(Record.read(body[i:i+28]) for i in range(14, len(body), 28))
        frame = cls(seq, ms, rows, bool(f & 1), bool(f & 2), bool(f & 4), q, window)
        check(frame.packets(status)[0][6:] == body[:14], "Header/count mismatch")
        return frame


def newer(a, b):
    return 0 < (a-b) % 65536 < 32768


class Receiver:
    """Two adjacent sequences, no partial commits. Recreate on connection change."""
    def __init__(self, status):
        self.status = status
        self.last = self.high = None
        self.pending = {}
        self.gap = 0
        self.errors = 0

    def expire(self):
        # Retain the rejected sequence numbers, never their old fragment bytes.
        self.pending = dict.fromkeys(self.pending)

    def push(self, data):
        if len(data) != 20:
            self.errors += 1
            return
        sid, seq, idx, total = FRAGMENT.unpack_from(data)
        if sid != self.status.session_id or (self.last is not None and not newer(seq, self.last)):
            return
        if self.high is None or newer(seq, self.high):
            self.high = seq
            self.pending = {s: p for s, p in self.pending.items() if (seq-s) % 65536 == 1}
        if (self.high-seq) % 65536 > 1:
            return
        parts = self.pending.setdefault(seq, {})
        if parts is None:
            return
        try:
            check(idx < total <= 1 + 2*self.status.capacity and total % 2)
            check(not parts or next(iter(parts.values()))[5] == total)
            check(idx not in parts or parts[idx] == data)
            parts[idx] = data
            if len(parts) != total:
                return
            body = b"".join(parts[i][6:] for i in range(total))
            frame = Snapshot.read(self.status, seq, body)
        except ValueError:
            self.errors += 1
            self.pending[seq] = None
            return
        self.gap = ((seq-self.last-1) % 65536 if self.last is not None
                    else int((seq-1) % 65536 in self.pending))
        self.last = seq
        self.pending = {s: p for s, p in self.pending.items() if newer(s, seq)}
        return frame
