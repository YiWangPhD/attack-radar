"""Two-stage per-peer power surge detector. Standard library, one closed frame per call.

The optional hint only affects notification delivery. A confirmation always
requires three measured seconds. See docs/attack_v2.md for the stream contract.
"""

from collections import deque
from dataclasses import dataclass, field
from math import ceil, fsum, isfinite
from statistics import median


@dataclass(frozen=True, slots=True)
class _Config:
    enable_hints: bool = True
    hint_s: int = 2
    baseline_s: int = 60  # minimum history before the tested effort
    max_gap_s: int = 2
    plateau_s: int = 45   # zero disables plateau rearming
    plateau_spread: float = 0.12
    # Coverage in valid one-second buckets. Published short-window power needs 3/3.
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
    # Require cooldown plus either recovery or a stable new plateau.
    release_fraction: float = 0.25
    release_s: int = 5
    cooldown_s: int = 15

    def __post_init__(self):
        if type(self.enable_hints) is not bool:
            raise ValueError("enable_hints must be boolean")
        for key, lo, hi in (
            ("hint_s", 1, 2), ("baseline_s", 15, 60), ("max_gap_s", 0, 10),
            ("plateau_s", 0, 60),
            ("min_p60", 1, 60), ("min_c60", 1, 60), ("min_c3", 1, 3),
            ("max_idle_s", 0, 60), ("release_s", 1, None), ("cooldown_s", 0, None),
        ):
            v = getattr(self, key)
            if type(v) is not int or v < lo or (hi is not None and v > hi):
                raise ValueError(f"invalid {key}: {v!r}")
        if 0 < self.plateau_s < 15:
            raise ValueError("plateau_s must be zero or 15..60")
        for key in ("plateau_spread", "min_baseline_w", "idle_w", "jump_w", "jump_rel",
                    "sample_fraction", "cadence_gain_rpm", "release_fraction"):
            v = getattr(self, key)
            if not _finite_number(v) or v <= 0:
                raise ValueError(f"{key} must be finite and positive")
        if not self.release_fraction < self.sample_fraction <= 1:
            raise ValueError("require 0 < release_fraction < sample_fraction <= 1")


@dataclass(slots=True)
class _Peer:
    # Sixty baseline slots and up to nine slots for a decaying opening effort.
    # The public power/cadence features still read at most the most recent 63 slots.
    samples: deque = field(default_factory=lambda: deque(maxlen=69))
    latest: dict | None = None
    episode: int | None = None
    confirmed: bool = False
    release_w: float = 0.0
    low_run: int = 0
    elapsed: int = 0
    # A confirmed plateau may be followed by one distinct, higher effort.
    step_level: float | None = None
    step_hint: bool = False
    source_run: int = 0
    dropout_hint: bool = False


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


def _empty_power_bucket(source):
    """Distinguish an explicitly empty power bucket from a malformed row."""
    try:
        total, count = source["sums"][0], source["counts"][0]
    except (KeyError, TypeError, IndexError):
        return False
    return type(count) is int and count == 0 and _finite_number(total) and total == 0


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


def _need(n, full):
    # In a partial window require the same fraction of valid slots.
    return max(1, ceil(n * full / 60))


def _features(p, c, cfg):
    n = len(p) - 3
    p3, p60, dp, rp, np3, np60 = _metric(p, 3, _need(n, cfg.min_p60))
    c3, c60, dc, rc, nc3, nc60 = _metric(c, cfg.min_c3, _need(n, cfg.min_c60))
    return {
        "p1_w": p[-1], "p3_w": p3, "p60_w": p60, "dp_w": dp, "dp_rel": rp,
        "c1_rpm": c[-1], "c3_rpm": c3, "c60_rpm": c60, "dc_rpm": dc, "dc_rel": rc,
        "p3_n": np3, "p60_n": np60, "c3_n": nc3, "c60_n": nc60,
    }


def _jump(ref, cfg):
    return max(cfg.jump_w, cfg.jump_rel * ref)


def _reference(p, width, cfg):
    """Reference before the last width slots, with no overlap or lookahead."""
    if len(p) < cfg.baseline_s + width:
        return None
    history = p[-60-width:-width]
    base, _ = _mean(history, _need(len(history), cfg.min_p60))
    if base is None or base < cfg.min_baseline_w:
        return None
    # A missing first/third attack slot can otherwise make two effort
    # samples half of a four-value median. Only the local guard looks
    # back up to two extra slots. Published 3/60 windows never slide.
    local = [x for x in history[-7:] if x is not None][-5:]
    if len(local) < 5 or min(local) < cfg.idle_w:
        return None
    near = median(local)
    if not isfinite(near) or near < cfg.min_baseline_w:
        return None
    idle = sum(x is not None and x < cfg.idle_w for x in history)
    if idle * 60 > cfg.max_idle_s * len(history):
        return None
    return max(base, near)


def _candidate(p, width, cfg):
    short = p[-width:]
    if any(x is None for x in short):
        return None
    ref = _reference(p, width, cfg)
    if ref is None:
        return None
    jump = _jump(ref, cfg)
    if width == 3:
        # Check three distinct raw seconds, not three overlapping averages.
        avg, _ = _mean(short, 3)
        if (avg >= ref + jump and median(short) >= ref + jump
                and min(short) >= ref + cfg.sample_fraction * jump):
            return ref
    elif min(short) >= ref + jump * (1.3 if width == 1 else 1.0):
        return ref
    return None


def _opening_power_shape(history):
    """Return an abrupt measured launch and its maintained fade, if present."""
    before, effort = history[:3], history[3:]
    if len(effort) < 6 or None in history:
        return None
    first, second, third = effort[:3]
    cruise = median(before)
    level = median(effort[:3])
    gain = level - cruise
    if (gain <= 0 or first < level - max(6, .06 * gain)
            or first < second < third or first - max(before) < max(90, .80 * gain)):
        return None

    # Check two adjacent windows. A single low bucket cannot establish a fade.
    settled = effort[-4:]
    if (min(settled) < cruise + max(40, .45 * gain)
            or max(settled) - min(settled) > max(35, .30 * gain)):
        return None
    late = max(median(settled[:3]), median(settled[1:]))
    # The original surge need not have a pronounced peak in all three
    # buckets. The drop from the first-second excess still needs to persist across both windows.
    if max(level, first - .08 * gain) - late < max(12, .12 * gain):
        return None
    return effort[:3]


def _opening_power(p, cadence, cfg):
    """Nominate a near-threshold opening with power corroboration and no cadence."""
    for width in range(6, 10):
        if len(p) < cfg.baseline_s + width:
            break
        if any(v is not None for v in cadence[-width-3:]):
            break
        high = _opening_power_shape(p[-width-3:])
        if high is None:
            continue
        ref = _reference(p, width, cfg)
        if ref is None:
            continue
        jump = _jump(ref, cfg)
        average, _ = _mean(high, 3)
        if (high[0] >= ref + .90 * jump
                and min(average, median(high)) >= ref + .88 * jump
                and min(high) >= ref + cfg.sample_fraction * jump):
            return ref
    return None


def _transition(p, ref, cfg):
    """Do not mix a normal elevated pull and the next sharp step in one vote."""
    for lag in (1, 2):
        # The higher effort still needs its own third measured sample.
        before = p[-lag-2:-lag]
        if None in before:
            continue
        if (min(before) >= ref + cfg.sample_fraction * _jump(ref, cfg)
                and p[-lag] - max(before) >= _jump(max(before), cfg)):
            return True
    return False


def _second_step(peer, p, base, cfg, width):
    """An early indication requires two fresh highs, confirmation always three."""
    if base is None or peer.step_level is None or peer.elapsed < width or None in p[-width:]:
        return False
    before = [v for v in p[-width-5:-width] if v is not None][-3:]
    if len(before) < 3 or min(before) < cfg.min_baseline_w:
        return False
    high = p[-width:]
    if high[0] - max(before) < cfg.sample_fraction * _jump(max(before), cfg):
        return False
    ref = _reference(p, width, cfg)
    if ref is None:
        return False
    if max(before) <= peer.release_w:
        # A rider who has just pulled off must clear the old high as well.
        return (None not in p[-width-3:-width] and min(high) >= peer.step_level + max(40, .18 * peer.step_level)
                and _candidate(p, width, cfg) is not None)
    if min(before) <= peer.release_w:
        return False
    # Apply the usual jump size relative to cruising power on top of the
    # measured plateau. Recovery still uses the original lower threshold.
    level = max(peer.step_level, median(before))
    jump = _jump(base, cfg)
    if width == 2:
        return min(high) >= max(level, ref) + jump
    avg, _ = _mean(high, 3)
    return (min(high) >= max(level, ref) + cfg.sample_fraction * jump
            and min(avg, median(high)) >= level + jump)


def _cadence_recovery(cadence, span, recovered):
    """Require an observed spin-up and continued cadence above pre-pull cruise."""
    if cadence is None or len(cadence) < span + 15:
        return False
    leading = cadence[-span-2:-span]
    lift = cadence[-span]
    tail = cadence[-recovered:]
    if any(v is None or not 0 < v <= 254 for v in (*leading, lift, *tail)):
        return False
    before = [v for v in cadence[-span-20:-span-7] if v is not None and 0 < v <= 254]
    if len(before) < 7:
        return False
    cruise = median(before)
    return (lift >= max(leading) + 6
            and min(tail) >= cruise + 5)


def _dropout_edge(power, measured, cadence=None):
    """Return a measured reacceleration across a source dropout."""
    recovered = measured - 1
    if len(power) < measured + 3 or power[-measured] is not None or None in power[-recovered:]:
        return None
    for gap in (1, 2):
        span = measured + gap
        if len(power) < span + 2:
            continue
        prior = power[-span-2:-span]
        first = power[-span]
        if None in prior or first is None or any(w is not None for w in power[-span+1:-recovered]):
            continue
        pull = max(prior)
        if min(prior) < 50 or pull - min(prior) > max(35, .18 * pull):
            continue
        if first < pull + max(90, .32 * pull):
            continue
        following = power[-recovered:]
        lowest = min(following)
        if lowest < pull + max(20, .07 * pull) and (
            lowest < pull + max(6, .02 * pull)
            or not _cadence_recovery(cadence, span, recovered)
        ):
            continue
        return span, min(prior), (first, *following)
    return None


def _prepull_cruise(history, cfg):
    """Find steady power before the pull, outside its recent high buckets."""
    samples = [w for w in history[-20:-7] if w is not None]
    if len(samples) < 10 or min(samples) < cfg.idle_w:
        return None
    level = median(samples)
    # Demand persistent cruising across the interval; a single favorable
    # trough or a lower slope does not substitute for the long baseline.
    if level < cfg.min_baseline_w or sum(
        abs(w - level) <= cfg.plateau_spread * level for w in samples
    ) < 10:
        return None
    return level


def _dropout_effort(peer, power, cadence, cfg, measured):
    found = _dropout_edge(power, measured, cadence)
    if found is None:
        return None
    span, pull, high = found
    if span - measured > cfg.max_gap_s or peer.source_run < span + 2:
        return None
    if _reference(power, span, cfg) is None:
        return None
    history = power[-60-span:-span]
    cruise, _ = _mean(history, 1)
    if pull < cruise + max(40, .18 * cruise):
        return None
    gain = _jump(cruise, cfg)
    lowest = min(high)
    if lowest < cruise + gain:
        # The long average can include earlier pulls. Below its full jump
        # threshold, require the usual minimum per-bucket gain to it,
        # the full gain over steady pre-pull power, and measured cadence
        # corroborating both the launch and the recovery.
        if (lowest < cruise + cfg.sample_fraction * gain
                or not _cadence_recovery(cadence, span, measured - 1)):
            return None
        local = _prepull_cruise(history, cfg)
        if local is None or lowest < local + _jump(local, cfg):
            return None
    return cruise


def _settled(peer, cfg):
    n = cfg.plateau_s
    if not n or peer.elapsed < n:
        return False
    block = [x for x, _ in list(peer.samples)[-n:]]
    if None in block or min(block) < cfg.min_baseline_w:
        return False
    middle = median(block)
    return isfinite(middle) and max(block) - min(block) <= middle * cfg.plateau_spread


def _advance_episode(peer, power, cfg):
    """Every physical slot consumes cooldown. Missing is never recovery."""
    if peer.episode is None:
        return
    peer.elapsed = min(peer.elapsed + 1, max(cfg.cooldown_s, cfg.plateau_s))
    low = power is not None and power <= peer.release_w
    peer.low_run = min(peer.low_run + 1, cfg.release_s) if low else 0
    if peer.confirmed and peer.elapsed < cfg.cooldown_s:
        return
    if peer.low_run >= cfg.release_s or _settled(peer, cfg):
        peer.episode = None
        peer.confirmed = False
        peer.elapsed = peer.low_run = 0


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
        if type(key) is not int or not 1 <= key <= 254:
            continue
        if key in seen:
            peers.pop(key, None)
        elif src.get("role") == "peer" and src.get("visible") is True:
            peers[key] = src
        seen.add(key)
    return peers


def _gap_allowed(obs, context):
    # gap rows normally omit the healthy-frame flags. Explicit loss of trust,
    # truncation or a changed known identity must still break the segment.
    if context is None or obs.get("truncated") is True:
        return False
    if obs.get("self_binding") not in (None, "confirmed"):
        return False
    return (obs.get("session_id") in (None, context[0])
            and obs.get("mode") in (None, context[1]))


class DetectorV2:
    """One instance per ride. Feed the inner observation, never an entire deque."""

    def __init__(self, config=None):
        if config is not None and not isinstance(config, dict):
            raise TypeError("config must be a dict or None")
        self._cfg = _Config(**(config or {}))
        self.reset()

    def reset(self):
        """Clear all history and episode numbers. Configuration stays in force."""
        self._numbers = {}
        self._namespace = None
        self._break_stream()

    def _break_stream(self):
        self._context = None
        self._last = None             # healthy anchor, then numbered cursor after a long gap
        self._pending = 0             # inserted slots, capped at max_gap_s + 1
        self._numbered = 0            # last explicitly closed gap relative to _last
        self._peers = {}

    def features(self, source_id):
        """Detached V1 snapshot after formal warmup, even during cooldown."""
        peer = self._peers.get(source_id)
        return None if peer is None or peer.latest is None else peer.latest.copy()

    def _miss(self, slots):
        # Accept the total number of missing slots since the last good frame,
        # never the sum of placeholder, seq_gap and the sequence distance.
        if slots <= self._pending:
            return
        if slots > self._cfg.max_gap_s:
            self._peers.clear()
        else:
            for peer in self._peers.values():
                for _ in range(slots - self._pending):
                    self._step(peer, (None, None), source_bucket=False)
        self._pending = min(slots, self._cfg.max_gap_s + 1)

    def _gap(self, obs):
        if not _gap_allowed(obs, self._context):
            self._break_stream()
            return
        seq = obs.get("seq")
        if seq is None:
            self._miss(self._pending + 1)
        elif type(seq) is int and 0 <= seq < 65536:
            distance = (seq - self._last) % 65536
            if self._numbered < distance <= 32767:
                self._numbered = distance
                self._miss(distance)
        else:
            self._break_stream()
            return

        # No power history survives a long gap. Continue validating sequence
        # numbers against the last accepted one, even across multiple wraps.
        # Anonymous slots alone never advance the sequence cursor.
        if self._pending > self._cfg.max_gap_s and self._numbered:
            self._last = (self._last + self._numbered) % 65536
            self._numbered = 0

    def _step(self, peer, sample, source_bucket=True):
        cfg = self._cfg
        peer.samples.append(sample)
        peer.source_run = min(peer.source_run + 1, 7) if source_bucket else 0
        had_dropout_hint = peer.dropout_hint
        peer.dropout_hint = False
        was_locked = peer.confirmed
        _advance_episode(peer, sample[0], cfg)
        if len(peer.samples) <= cfg.baseline_s:
            return None
        powers, cadences = zip(*peer.samples)
        p, c = powers[-63:], cadences[-63:]
        f = _features(p, c, cfg)
        if len(p) >= cfg.baseline_s + 3:
            peer.latest = f
        if (p[-1] is not None and peer.source_run >= 5
                and (not was_locked or (peer.confirmed and peer.step_level is not None))):
            ref = _dropout_effort(peer, powers, cadences, cfg, 3)
            if ref is not None:
                # Three measured efforts are independent of the earlier pull.
                if not had_dropout_hint:
                    peer.episode = None
                if not was_locked:
                    peer.release_w = ref + cfg.release_fraction * _jump(ref, cfg)
                peer.confirmed = True
                peer.step_level = None
                peer.step_hint = False
                peer.elapsed = peer.low_run = 0
                return "attack", ["power_surge", "second_step", "dropout_recovery"], f.copy()
            if (cfg.enable_hints and (not was_locked or not peer.step_hint)
                    and _dropout_effort(peer, powers, cadences, cfg, 2) is not None):
                peer.episode = None
                peer.dropout_hint = True
                if was_locked:
                    peer.step_hint = True
                return "attack_hint", ["power_surge", "second_step", "dropout_recovery"], f.copy()
        if was_locked:
            if not peer.confirmed:
                return None
            # Keep the original lock and recovery threshold through a speculative
            # hint. Allocate one new ID and never chain repeated upgrades.
            if _second_step(peer, p, f["p60_w"], cfg, 3):
                if not peer.step_hint:
                    peer.episode = None
                peer.step_level = None
                peer.elapsed = peer.low_run = 0
                return "attack", ["power_surge", "sustained_3s", "second_step"], f.copy()
            if (cfg.enable_hints and not peer.step_hint
                    and _second_step(peer, p, f["p60_w"], cfg, 2)):
                peer.episode = None
                peer.step_hint = True
                return "attack_hint", ["power_surge", "early_2s", "second_step"], f.copy()
            return None
        if p[-1] is None:
            return None

        # Confirmation never depends on a hint. If both tests first qualify
        # now, emit only the stronger signal.
        ref = _candidate(p, 3, cfg)
        if ref is not None:
            if _transition(p, ref, cfg):
                return None
            kind = "attack"
            reasons = ["power_surge", "sustained_3s"]
            if (f["dc_rpm"] is not None and f["c60_rpm"] > 0
                    and f["dc_rpm"] >= cfg.cadence_gain_rpm):
                reasons.append("cadence_rise")
        elif c[-1] is None and (ref := _opening_power(powers, cadences, cfg)) is not None:
            kind = "attack"
            reasons = ["power_surge", "sustained_3s", "opening_power_only"]
        elif peer.episode is None and f["p60_w"] is not None:
            ref = _candidate(p, cfg.hint_s, cfg)
            if ref is None:
                return None
            kind = "attack_hint"
            reasons = ["power_surge", f"early_{cfg.hint_s}s"]
        else:
            return None
        if len(p) < 63:
            reasons.append("partial_window")
        peer.release_w = ref + cfg.release_fraction * _jump(ref, cfg)
        peer.confirmed = kind == "attack"
        peer.step_level = f["p3_w"] if peer.confirmed else None
        peer.step_hint = False
        peer.elapsed = peer.low_run = 0
        return kind, reasons, f.copy()

    def update(self, obs):
        """Return new alerts in ascending source order. Status rows are inputs too."""
        if obs.get("state") == "gap":
            self._gap(obs)
            return []
        if not _healthy(obs):
            self._break_stream()
            return []
        context = (obs["session_id"], obs["mode"])
        seq = obs["seq"]
        if context != self._context:
            self._break_stream()
            self._context = context
            if context != self._namespace:
                self._numbers.clear()
                self._namespace = context
        else:
            distance = (seq - self._last) % 65536
            if not self._numbered < distance <= 32767:
                return []
            self._miss(max(distance - 1, obs["seq_gap"]))
        self._last, self._pending, self._numbered = seq, 0, 0
        sources = _visible_peers(obs["sources"])
        for key in self._peers.keys() - sources.keys():
            del self._peers[key]
        events = []
        for key in sorted(sources):
            if key not in self._peers:
                self._peers[key] = _Peer()
            peer, src = self._peers[key], sources[key]
            power = _bucket(src, 0)
            result = self._step(peer, (power, _bucket(src, 1)),
                                source_bucket=power is not None or _empty_power_bucket(src))
            if result is None:
                continue
            kind, reasons, f = result
            if peer.episode is None:
                self._numbers[key] = self._numbers.get(key, 0) + 1
                peer.episode = self._numbers[key]
            if kind == "attack_hint" and not self._cfg.enable_hints:
                continue
            events.append({
                "type": kind, "mode": obs["mode"], "session_id": obs["session_id"],
                "source_id": key, "episode_id": peer.episode,
                "edge_tick_ms": obs["edge_tick_ms"], "seq": seq,
                "reasons": reasons, "features": f,
            })
        return events
