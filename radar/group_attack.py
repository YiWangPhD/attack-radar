"""Causal, one-second group power detector. Python 3.10+, no project imports."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, fields
import math
from statistics import median


@dataclass(frozen=True)
class _Config:
    min_w: float = 50.0
    min_ratio: float = 0.25
    outlier: float = 0.15
    group_share: float = 2 / 3
    response_s: int = 10
    cooldown_s: int = 15
    include_self: bool = False
    sync_s: int = 1

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name == "include_self":
                if type(value) is not bool:
                    raise ValueError("include_self must be boolean")
            elif f.name.endswith("_s"):
                if type(value) is not int or value < 0:
                    raise ValueError(f"{f.name} must be a nonnegative integer")
            elif not _valid_number(value) or value <= 0:
                raise ValueError(f"{f.name} must be positive and finite")
        if self.sync_s > 1 or self.response_s <= self.sync_s or self.group_share > 1:
            raise ValueError("invalid sync_s, response_s or group_share")


def _valid_number(x):
    # Exclude booleans, NaN, infinity and values that could overflow averaging.
    return type(x) in (int, float) and 0 <= x <= 1e100


def _watts(row):
    sums, counts = row.get("sums"), row.get("counts")
    if not (isinstance(sums, (list, tuple)) and sums
            and isinstance(counts, (list, tuple)) and counts):
        return None
    if not (type(counts[0]) is int and 0 < counts[0] <= 1e100 and _valid_number(sums[0])):
        return None
    return sums[0] / counts[0]


def _sources(rows):
    """Ambiguous duplicate IDs within a bucket cannot get two votes."""
    peers, seen = {}, set()
    for row in rows if isinstance(rows, (tuple, list)) else ():
        if not isinstance(row, dict):
            continue
        sid = row.get("source_id")
        if type(sid) is not int or not 1 <= sid <= 254:
            continue
        if sid in seen:
            peers.pop(sid, None)
        elif row.get("role") == "peer" and row.get("visible") is True:
            peers[sid] = _watts(row)
        seen.add(sid)
    # IDs determine the fallback order even on an out-of-contract oversized list.
    return {sid: peers[sid] for sid in sorted(peers)[:20]}


@dataclass(frozen=True)
class _Score:
    recent: float
    base: float
    ratio: float
    ready: bool
    near: bool


class _Track:
    def __init__(self):
        self.samples = deque(maxlen=63)
        self.armed = True
        self.quiet = 0
        self.last = None

    def skip(self, seconds):
        self.samples.extend([None] * min(seconds, 63))
        self.quiet = 0

    def step(self, t, w, cfg):
        self.samples.append(w)
        score = self._score(cfg)
        if score is None:
            self.quiet = 0
            return None, False
        if score.ratio <= 0.10:
            self.quiet = min(5, self.quiet + 1)
            if self.quiet >= 5:
                self.armed = True
        else:
            self.quiet = 0
        hit = False
        if self.armed and score.ready:
            self.armed = False
            if self.last is None or t - self.last >= cfg.cooldown_s:
                self.last = t
                hit = True
        return score, hit

    def _score(self, cfg):
        if len(self.samples) != 63:
            return None
        v = list(self.samples)
        base = [p for p in v[:60] if p is not None]
        prior = [p for p in v[55:60] if p is not None]
        if len(base) < 54 or len(prior) < 3 or None in v[-3:]:
            return None
        recent = sum(v[-3:]) / 3
        b = sum(base) / len(base)
        ratio = (recent - b) / max(100.0, b)
        step = max(30.0, 0.15 * b)
        high = b + step
        ready = (recent - b >= cfg.min_w and ratio >= cfg.min_ratio
                 and min(v[-3:]) >= high and recent - sum(prior) / len(prior) >= step)
        near = v[-3] < high <= min(v[-2:])
        return _Score(recent, b, ratio, ready, near)


@dataclass
class _Episode:
    number: int
    start: int
    leaders: tuple[int, ...]
    responders: set[int]


class GroupDetector:
    """Call update with each inner observation, in arrival order.

    Config is a dict with any subset of _Config fields. All durations are in
    closed one-second buckets. No output object is kept or edited by the detector.
    """

    def __init__(self, config=None):
        self.cfg = _Config(**({} if config is None else config))
        self.reset()

    def reset(self):
        self._key = None
        self._serial = 0
        self._clear_segment()

    def _clear_segment(self):
        self._seq = None
        self._explicit = 0  # Advanced holes not yet covered by a sequence number.
        self._gap_run = 0   # Holes already advanced since the last healthy packet.
        self._t = 0
        self._peers = {}
        self._self = None
        self._episode = None
        self._pending = None

    def _skip(self, n):
        if n <= 0:
            return
        self._t += n
        self._gap_run += n
        self._pending = None
        if n >= 63 or self._gap_run >= 63:
            self._peers.clear()
            self._self = None
            self._episode = None
        else:
            for track in self._peers.values():
                track.skip(n)
            if self._self is not None:
                self._self.skip(n)

    def _accept(self, obs):
        """Advance missing seconds once, using sequence and the reported total."""
        is_gap = obs.get("state") == "gap"
        session, mode = obs.get("session_id"), obs.get("mode")
        if is_gap and self._key is not None:
            session = self._key[0] if session is None else session
            mode = self._key[1] if mode is None else mode
        key = (session, mode)
        if key != self._key:
            self._clear_segment()
            self._key = key
        seq = obs.get("seq")
        numbered = type(seq) is int and 0 <= seq <= 65535
        # A stop or an explicit loss of trust must also invalidate a repeated
        # sequence. Gap metadata can be omitted, but must not contradict trust.
        if is_gap:
            valid = (obs.get("self_binding") in (None, "confirmed")
                     and obs.get("truncated") in (None, False))
        else:
            valid = (numbered and type(session) in (int, str) and isinstance(mode, str)
                     and _valid_number(obs.get("edge_tick_ms"))
                     and obs.get("state") == "ok" and obs.get("complete") is True
                     and obs.get("scan_ok") is True and obs.get("truncated") is False
                     and obs.get("self_binding") == "confirmed")
        if not valid:
            self._clear_segment()
            return False
        diff = None
        if numbered and self._seq is not None:
            diff = (seq - self._seq) % 65536
            if not 1 <= diff <= 32767:
                return False
        if is_gap:
            if numbered:
                # A late number can describe a slot already advanced. Keep any
                # remaining anonymous slots for the next gap or healthy frame.
                if diff is None:
                    n, self._explicit = 1, 0
                else:
                    covered = min(diff, self._explicit)
                    n = diff - covered
                    self._explicit -= covered
                self._seq = seq
            else:
                n = 1
                self._explicit += 1
            self._skip(n)
            return False

        lost = obs.get("seq_gap", 0)
        reported = lost if type(lost) is int and lost >= 0 else 0
        implied = 0 if diff is None else diff - 1 - self._explicit
        self._skip(max(0, implied, reported - self._gap_run))
        self._seq = seq
        self._explicit = self._gap_run = 0
        self._t += 1
        return True

    def _native(self, obs):
        native = obs.get("self")
        if not (self.cfg.include_self and obs.get("aligned") is True
                and isinstance(native, dict) and native.get("timer_state") == "running"):
            self._self = None
            return None
        if self._self is None:
            self._self = _Track()
        w = native.get("power_w")
        score, _ = self._self.step(self._t, w if _valid_number(w) else None, self.cfg)
        return score

    def update(self, obs) -> list[dict]:
        if not self._accept(obs):
            return []
        rows = _sources(obs.get("sources"))
        t, cfg = self._t, self.cfg
        for sid in self._peers.keys() - rows.keys():
            del self._peers[sid]
        scores, starts = {}, {}
        for sid, w in rows.items():
            if sid not in self._peers:
                self._peers[sid] = _Track()
            score, hit = self._peers[sid].step(t, w, cfg)
            if score is not None:
                scores[sid] = score
            if hit:
                starts[sid] = t
        native = self._native(obs)

        ep = self._episode
        if ep and (t - ep.start > cfg.response_s
                   or not set(ep.leaders).union(ep.responders).issubset(rows)):
            self._episode = ep = None
        if self._pending is not None:
            # A held opener can only survive the very next healthy bucket.
            for sid, onset in self._pending.items():
                if sid in scores:
                    starts[sid] = onset
            self._pending = None
        if not starts:
            return []

        if ep and (len(scores) < 2 or not any(i in scores for i in ep.leaders)):
            self._episode = ep = None
        if ep:
            new_ids = set(starts).difference(ep.leaders, ep.responders)
            if not new_ids:
                return []
            ep.responders.update(new_ids)
            return [self._event(obs, scores, native, ep, {i: t for i in new_ids}, True)]

        first = min(starts.values())
        if cfg.sync_s and t == first and len(scores) >= 2:
            # Wait only when there is already an observed two-second rise.
            near_peer = any(s.near and self._peers[i].armed for i, s in scores.items())
            near_self = native and native.near and self._self.armed
            if near_peer or near_self:
                self._pending = starts
                return []

        self._serial += 1
        ep = _Episode(self._serial, first, tuple(sorted(starts)), set())
        event = self._event(obs, scores, native, ep, starts, False)
        self._episode = ep if event["type"] != "uncertain" else None
        return [event]

    def _event(self, obs, scores, native, ep, starts, response):
        cfg = self.cfg
        shared = native is not None
        onset = min(starts.values())
        co_self = bool(shared and self._self.last is not None
                       and abs(self._self.last - onset) <= cfg.sync_s)
        total = len(scores) + int(shared)
        active = len(starts) + int(co_self)
        fraction = active / total
        contrasts, evidence = {}, []
        for sid in sorted(starts):
            others = [s.ratio for i, s in scores.items() if i != sid]
            if shared:
                others.append(native.ratio)
            m = median(others) if others else None
            contrasts[sid] = m
            s = scores[sid]
            evidence.append({"source_id": sid, "lag_s": starts[sid] - ep.start,
                             "recent_w": s.recent, "baseline_w": s.base,
                             "ratio": s.ratio, "peer_median": m})
        if response:
            kind, reasons = "response", ["later_onset"]
        elif len(scores) == 1:
            kind, reasons = "uncertain", ["one_peer"]
        elif (len(starts) >= 3 and fraction >= cfg.group_share
              and min(contrasts.values()) >= 0.20):
            kind, reasons = "group", ["broad_sync", "peer_median"]
        elif len(starts) >= 2:
            kind, reasons = "joint", ["joint_onset"]
        else:
            i = ep.leaders[0]
            if scores[i].ratio - contrasts[i] >= cfg.outlier:
                kind, reasons = "solo", ["peer_outlier"]
            else:
                kind, reasons = "uncertain", ["weak_contrast"]
        return {
            "type": kind, "session_id": obs["session_id"], "mode": obs["mode"],
            "seq": obs["seq"], "edge_tick_ms": obs["edge_tick_ms"],
            "episode_id": ep.number, "leaders": list(ep.leaders),
            "responders": sorted(ep.responders), "eligible_ids": sorted(scores),
            "reasons": reasons, "sync_count": active, "eligible_count": total,
            "sync_share": fraction, "self_used": shared, "self_sync": co_self,
            "evidence": evidence,
        }
