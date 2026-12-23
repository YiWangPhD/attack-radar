"""Causal, per-peer power-surge detector for closed one-second observations.

One Detector per ride. Feed only the newest observation, including status frames.
An event describes a power surge, not intent, position or an actual overtake.
"""

from collections import deque
from dataclasses import dataclass, field
from math import fsum, isfinite
from statistics import median


@dataclass(frozen=True, slots=True)
class _Config:
    # Coverage in valid one-second buckets. Power always requires 3/3.
    min_p60: int = 54
    min_c60: int = 45
    min_c3: int = 2
    # Conditions on pre-effort riding.
    min_baseline_w: float = 80.0
    idle_w: float = 35.0
    max_idle_s: int = 10
    # A surge must clear both an absolute and a relative threshold.
    jump_w: float = 90.0
    jump_rel: float = 0.40
    sample_fraction: float = 0.70
    cadence_gain_rpm: float = 8.0
    # Rearm only after BOTH cooldown and consecutive low samples.
    release_fraction: float = 0.25
    release_s: int = 5
    cooldown_s: int = 15

    def __post_init__(self):
        for key, lo, hi in (
            ("min_p60", 1, 60), ("min_c60", 1, 60), ("min_c3", 1, 3),
            ("max_idle_s", 0, 60), ("release_s", 1, None), ("cooldown_s", 0, None),
        ):
            v = getattr(self, key)
            if type(v) is not int or v < lo or (hi is not None and v > hi):
                raise ValueError(f"invalid {key}: {v!r}")
        for key in ("min_baseline_w", "idle_w", "jump_w", "jump_rel",
                    "sample_fraction", "cadence_gain_rpm", "release_fraction"):
            v = getattr(self, key)
            if not _finite_number(v) or v <= 0:
                raise ValueError(f"{key} must be finite and positive")
        if not self.release_fraction < self.sample_fraction <= 1:
            raise ValueError("require 0 < release_fraction < sample_fraction <= 1")


@dataclass(slots=True)
class _Peer:
    samples: deque = field(default_factory=lambda: deque(maxlen=63))
    latest: dict | None = None
    release_w: float | None = None  # None = armed. Frozen until recovery.
    remaining: int = 0
    low_run: int = 0


def _finite_number(v):
    try:
        return type(v) in (int, float) and isfinite(v)
    except OverflowError:
        return False


def _bucket(source, i):
    """Independent metrics. Neither ages nor cached last values fill gaps."""
    try:
        total, count = source["sums"][i], source["counts"][i]
    except (KeyError, IndexError, TypeError):
        return None
    if type(count) is not int or count <= 0 or not _finite_number(total) or total < 0:
        return None
    try:
        return total / count
    except OverflowError:
        return None


def _mean(values, required):
    valid = [x for x in values if x is not None]
    n = len(valid)
    if n < required:
        return None, n
    try:
        return fsum(valid) / n, n
    except OverflowError:
        # Finite but unusually large inputs can overflow the unscaled sum.
        scale = max(valid)
        return scale * (fsum(x / scale for x in valid) / n), n


def _metric(values, need3, need60):
    short, n3 = _mean(values[-3:], need3)
    base, n60 = _mean(values[:-3], need60)
    delta = rel = None
    if short is not None and base is not None:
        delta = short - base
        if base > 0:
            ratio = delta / base
            if isfinite(ratio):
                rel = ratio
    return short, base, delta, rel, n3, n60


def _features(p, c, cfg):
    p3, p60, dp, rp, np3, np60 = _metric(p, 3, cfg.min_p60)
    c3, c60, dc, rc, nc3, nc60 = _metric(c, cfg.min_c3, cfg.min_c60)
    return {
        "p1_w": p[-1], "p3_w": p3, "p60_w": p60, "dp_w": dp, "dp_rel": rp,
        "c1_rpm": c[-1], "c3_rpm": c3, "c60_rpm": c60, "dc_rpm": dc, "dc_rel": rc,
        "p3_n": np3, "p60_n": np60, "c3_n": nc3, "c60_n": nc60,
    }


def _jump(ref, cfg):
    return max(cfg.jump_w, cfg.jump_rel * ref)


def _surge_reference(p, f, cfg):
    """Return the pre-effort reference for a qualifying surge, else None."""
    base = f["p60_w"]
    if base is None or base < cfg.min_baseline_w or f["p3_w"] is None:
        return None
    # The last five seconds of the long window guard against a slow climb
    # or restarting. A missing second is not a measured idle second.
    recent = [x for x in p[-8:-3] if x is not None]
    if len(recent) < 4 or min(recent) < cfg.idle_w:
        return None
    local = median(recent)
    if local < cfg.min_baseline_w or not isfinite(local):
        return None
    if sum(x is not None and x < cfg.idle_w for x in p[:-3]) > cfg.max_idle_s:
        return None

    ref = max(base, local)
    jump = _jump(ref, cfg)
    short = p[-3:]  # 3/3 valid. Never count overlapping means as evidence.
    if (f["p3_w"] >= ref + jump
            and median(short) >= ref + jump
            and min(short) >= ref + cfg.sample_fraction * jump):
        return ref
    return None


def _step(peer, source, cfg):
    peer.samples.append((_bucket(source, 0), _bucket(source, 1)))
    if len(peer.samples) < 63:
        return None

    p, c = zip(*peer.samples)
    f = peer.latest = _features(p, c, cfg)
    if peer.release_w is not None:
        peer.remaining = max(0, peer.remaining - 1)
        low = p[-1] is not None and p[-1] <= peer.release_w
        peer.low_run = min(peer.low_run + 1, cfg.release_s) if low else 0
        if peer.remaining == 0 and peer.low_run >= cfg.release_s:
            peer.release_w = None
            peer.low_run = 0
        return None

    ref = _surge_reference(p, f, cfg)
    if ref is None:
        return None

    # Freeze the original cruising reference. The rolling mean will rise
    # during a long effort and must not by itself rearm the detector.
    peer.release_w = ref + cfg.release_fraction * _jump(ref, cfg)
    peer.remaining = cfg.cooldown_s
    reasons = ["power_surge", "sustained_3s"]
    if f["dc_rpm"] is not None and f["c60_rpm"] > 0 and f["dc_rpm"] >= cfg.cadence_gain_rpm:
        reasons.append("cadence_rise")
    return reasons


def _healthy(obs):
    seq, gap = obs.get("seq"), obs.get("seq_gap")
    sid, mode = obs.get("session_id"), obs.get("mode")
    return (
        obs.get("state") == "ok" and obs.get("complete") is True
        and obs.get("scan_ok") is True and obs.get("truncated") is False
        and obs.get("self_binding") == "confirmed"
        and type(seq) is int and 0 <= seq < 65536
        and type(gap) is int and gap >= 0
        and (type(sid) is int or (type(sid) is str and len(sid) > 0))
        and type(mode) is str and len(mode) > 0
        and _finite_number(obs.get("edge_tick_ms"))
        and isinstance(obs.get("sources"), (tuple, list))
    )


def _visible_peers(sources):
    # A conflicting or repeated ID must never contribute two seconds.
    peers, seen = {}, set()
    for src in sources:
        if not isinstance(src, dict):
            continue
        key = src.get("source_id")
        if type(key) is not int or key < 0:
            continue
        if key in seen:
            peers.pop(key, None)
        elif src.get("role") == "peer" and src.get("visible") is True:
            peers[key] = src
        seen.add(key)
    return peers


class Detector:
    """Streaming detector. Configuration keys and units are in docs/attack_algorithm.md."""

    def __init__(self, config=None):
        if config is not None and not isinstance(config, dict):
            raise TypeError("config must be a dict or None")
        self._cfg = _Config(**({} if config is None else config))
        self.reset()

    def reset(self):
        """Forget all sources, sequence numbers, alerts and recovery timers."""
        self._context = None
        self._seq = None
        self._peers = {}

    def features(self, source_id):
        """Return a detached snapshot after warmup, or None for an absent/cold peer."""
        peer = self._peers.get(source_id)
        if peer is None or peer.latest is None:
            return None
        return peer.latest.copy()

    def update(self, obs):
        """Consume one closed observation and return only newly raised events."""
        if not _healthy(obs):
            self.reset()
            return []

        context = (obs["session_id"], obs["mode"])
        seq = obs["seq"]
        if context != self._context:
            self.reset()
            self._context = context
        elif self._seq is not None:
            distance = (seq - self._seq) % 65536
            if not 1 <= distance <= 32767:
                return []
            if distance != 1 or obs["seq_gap"] > 0:
                self._peers.clear()  # Keep the current good frame as second 1.
        self._seq = seq

        sources = _visible_peers(obs["sources"])
        for key in self._peers.keys() - sources.keys():
            del self._peers[key]

        events = []
        for key in sorted(sources):
            if key not in self._peers:
                self._peers[key] = _Peer()
            peer = self._peers[key]
            reasons = _step(peer, sources[key], self._cfg)
            if reasons is not None:
                events.append({
                    "type": "attack", "mode": obs["mode"], "session_id": obs["session_id"],
                    "source_id": key, "edge_tick_ms": obs["edge_tick_ms"], "seq": seq,
                    "reasons": reasons, "features": peer.latest.copy(),
                })
        return events
