"""One causal rider notification per closed observation, using V2 candidates only."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from statistics import median

from .attack_v2 import _bucket, _dropout_edge, _opening_power_shape


@dataclass(frozen=True, slots=True)
class _Config:
    cooldown_s: int = 15
    hint_ttl_s: int = 3
    rotation_score: float = 0.75
    strong_w: float = 180
    strong_rel: float = 0.65

    def __post_init__(self):
        for name, low in (("cooldown_s", 0), ("hint_ttl_s", 1)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= 3600:
                raise ValueError(f"invalid {name}")
        for name in ("rotation_score", "strong_w", "strong_rel"):
            value = getattr(self, name)
            if not _number(value) or value <= 0:
                raise ValueError(f"invalid {name}")
        if self.rotation_score > 1:
            raise ValueError("rotation_score must not exceed 1")


def _number(x):
    return type(x) in (int, float) and -1e100 <= x <= 1e100


def _source_id(x):
    return type(x) is int and 1 <= x <= 254


def _ids(values):
    return {x for x in values if _source_id(x)} if isinstance(values, (list, tuple)) else set()


def _peers(rows):
    """Return unique visible peers and power and cadence from measured buckets."""
    seen, peers, power, cadence = set(), set(), {}, {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        sid = row.get("source_id")
        if not _source_id(sid):
            continue
        if sid in seen:
            peers.discard(sid)
            power.pop(sid, None)
            cadence.pop(sid, None)
            continue
        seen.add(sid)
        if row.get("role") != "peer" or row.get("visible") is not True:
            continue
        peers.add(sid)
        rpm = _bucket(row, 1)
        if rpm is not None and 0 <= rpm <= 254:
            cadence[sid] = rpm
        try:
            total, count = row["sums"][0], row["counts"][0]
        except (KeyError, TypeError, IndexError):
            continue
        if _number(total) and total >= 0 and type(count) is int and 0 < count <= 1e100:
            power[sid] = total / count
    return peers, power, cadence


def _current(event, obs):
    # GroupDetector may defer its verdict but stamps it with the delivery frame.
    return isinstance(event, dict) and all(
        k not in event or event[k] == obs[k]
        for k in ("session_id", "mode", "seq", "edge_tick_ms")
    )


def _strong(event, cfg):
    f = event.get("features")
    if not isinstance(f, dict):
        return False
    # A hint's 3-second mean still includes one pre-effort slot.
    p1, base = f.get("p1_w"), f.get("p60_w")
    if event["type"] == "attack_hint" and _number(p1) and _number(base) and base > 0:
        return p1 - base >= max(cfg.strong_w, cfg.strong_rel * base)
    delta, ratio = f.get("dp_w"), f.get("dp_rel")
    return (_number(delta) and _number(ratio)
            and delta >= cfg.strong_w and ratio >= cfg.strong_rel)


@dataclass(slots=True)
class _Peer:
    episode: int = 0
    confirmed: bool = False
    hint_number: int | None = None
    cool_until: int = 0
    veto: str = ""
    veto_until: int = 0
    power: deque = field(default_factory=lambda: deque(maxlen=48))
    # Five recent slots including dropout, plus pre-pull cadence context.
    cadence: deque = field(default_factory=lambda: deque(maxlen=25))
    launch_until: int = 0
    launch_floor: float = 0.0
    opening: _Opening | None = None
    present_s: int = 0


@dataclass(frozen=True, slots=True)
class _Candidate:
    episode: int
    strong: bool
    second: bool = False
    independent: bool = False
    selective: bool = False
    dropout: bool = False
    opening_power_only: bool = False


@dataclass(slots=True)
class _Opening:
    candidate: _Candidate
    checked_at: int
    until: int
    cruise: float
    level: float


@dataclass(slots=True)
class _Notice:
    number: int
    at: int
    members: dict[int, _Candidate]


def _overlap(notice, candidates):
    return any(s in candidates and candidates[s].episode == c.episode
               for s, c in notice.members.items())


def _broad(members, measured):
    return len(members) >= 3 and 3 * len(members) >= 2 * len(measured)


def _formal(members):
    return "joint" if len(members) > 1 else "solo"


def _edge(samples, width):
    """A measured rise at the start of this V2 window, and a prior elevated pull."""
    if len(samples) < width + 3:
        return False, False
    recent = samples[-width:]
    before = [x for x in samples[-width-5:-width] if x is not None][-3:]
    if len(before) < 3 or None in recent:
        return False, False
    level = median(before)
    rise = recent[0] - before[-1]
    if (level < 50 or rise < max(60, .25 * level)
            or median(recent) - level < max(70, .25 * level)):
        return False, False
    history = [x for x in samples[:-width-2] if x is not None]
    if len(history) < 8:
        return True, False
    base = median(history)
    return True, (min(before[-2:]) >= base + max(40, .18 * base)
                  and rise >= 90 and recent[0] - base >= 180)


def _handoff(sid, tracks, width):
    """A steady incoming pull matched to another rider actually stepping down."""
    data = tracks[sid]
    if len(data) < width + 3 or None in data[-width:]:
        return False
    # A gradual ramp can meet V2's threshold a few seconds after the exchange.
    for age in range(max(2, width - 1), width + 4):
        if len(data) < age + 3 or None in data[-age-3:]:
            continue
        base = median(data[-age-3:-age])
        high = data[-age:]
        if (base < 50 or high[0] - base < max(40, .18 * base)
                or max(high) - min(high) > max(65, .27 * min(high))):
            continue
        for other, values in tracks.items():
            if (sid == other or len(values) < age + 3
                    or None in values[-age-3:]):
                continue
            fall = values[-age:]
            plateau = values[-age-3:-age]
            low = median(fall)
            if (min(fall) < 50 or median(plateau) - low < max(40, .18 * low)
                    or plateau[-1] - fall[0] < 40 or min(plateau) <= max(fall)):
                continue
            # Falling partway from a sprint is not a return to cruising.
            prior = sorted(p for p in values[:-age-3] if p is not None and p >= 50)
            if len(prior) >= 8:
                cruise = prior[len(prior) // 4]
                if low <= cruise + max(40, .18 * cruise):
                    return True
    return False


def _opening_launch(samples, cruise):
    """Separate a front-loaded surge from settling into a higher pace."""
    previous, peak, second, third = samples[-4:]
    if previous is None:
        return False
    gain = peak - cruise
    # Require a fresh rise from cruising and corroborating decay in both
    # following measured buckets, rather than one low bucket or a peak
    # anywhere within an already sustained pull.
    return (previous <= cruise + .35 * gain
            and peak - max(second, third) >= max(8, .06 * gain)
            and peak - min(second, third) >= max(12, .09 * gain))


def _opening_group_rise(changes, gain):
    """A modest rise shared by the same continuously measured peers."""
    if len(changes) < 3:
        return 0
    common_rise = -median(changes)
    if (8 <= common_rise <= max(20, .20 * gain)
            and 5 * sum(change <= -8 for change in changes) >= 3 * len(changes)):
        return common_rise
    return 0


def _opening_early_fade(sid, peers, pending, elapsed):
    """Corroborate a brief measured launch before a partial rebound masks it."""
    if elapsed != 3:
        return False
    own = peers[sid]
    samples = list(own.power)[-7:]
    cadence = list(own.cadence)[-7:]
    if (len(samples) != 7 or None in samples
            or len(cadence) != 7 or any(v is not None for v in cadence)):
        return False

    before, first, second, third, fourth, fifth, sixth = samples
    gain = pending.level - pending.cruise
    floor = pending.cruise + max(40, .18 * pending.cruise)
    early = min(first, second)
    if (before > pending.cruise + .35 * gain or early - before < max(65, .70 * gain)
            or min(samples[3:]) < floor or max(fifth, sixth) > max(first, second) + max(4, .03 * gain)):
        return False

    fade = early - max(third, fourth)
    minimum = max(11, .10 * gain)
    if fade < minimum:
        return False
    group_fades = []
    for other, peer in peers.items():
        if sid == other or len(peer.power) < 7:
            continue
        power = list(peer.power)[-6:]
        if None not in power:
            group_fades.append(median(power[:2]) - median(power[2:4]))
    return len(group_fades) >= 3 and fade - max(0, median(group_fades)) >= minimum


def _opening_fade(sid, peers, pending, elapsed):
    """Confirm a weaker launch by comparing earlier and later measured power."""
    if elapsed < 3:
        return False
    span = elapsed + 4
    samples = list(peers[sid].power)[-span:]
    if len(samples) != span or None in samples:
        return False
    before, first, second, third = samples[:4]
    gain = pending.level - pending.cruise
    if before > pending.cruise + .35 * gain:
        return False
    tolerance = max(6, .04 * gain)
    near_peak = first + tolerance >= max(second, third)
    rising_into_plateau = first < second < third
    # The first measured bucket can include part of the preceding cruise.
    # Require most of the initial gain immediately and no orderly ramp.
    observed_jump = first >= pending.level - .10 * gain and not rising_into_plateau
    if not (near_peak or observed_jump):
        return False
    tail = samples[-3:]
    floor = pending.cruise + max(40, .18 * pending.cruise)
    spread = max(24, .20 * gain)
    if min(tail) < floor or max(tail) - min(tail) > spread:
        return False

    # Use the same peers at both ends so a missing observation cannot
    # manufacture a change in the group's power.
    changes, previous_changes = [], []
    for other, peer in peers.items():
        if other == sid or len(peer.power) < span:
            continue
        power = list(peer.power)[-span:]
        if None not in power[1:]:
            early = median(power[1:4])
            changes.append(early - median(power[-3:]))
            previous_changes.append(early - median(power[-4:-1]))
    if len(changes) < 2:
        return False
    late = median(tail)
    rider_fade = pending.level - late
    required = max(12, .09 * gain)
    if near_peak and rider_fade - max(0, median(changes)) >= required:
        return True

    # Only power can corroborate the opening when the rider has no measured
    # cadence throughout this interval. Preserve the prior near-peak route.
    cadence = list(peers[sid].cadence)[-span:]
    if len(cadence) != span or any(v is not None for v in cadence):
        return False
    common_rise = _opening_group_rise(changes, gain)
    plateau_tolerance = max(3, .03 * gain)
    near_plateau = (first + plateau_tolerance >= max(pending.level, late)
                    and not rising_into_plateau)
    if (elapsed >= 4 and near_peak and near_plateau and common_rise
            and rider_fade >= -plateau_tolerance
            and rider_fade + common_rise >= required):
        return True

    # A less distinct first bucket needs confirmation in two consecutive
    # three-bucket windows. Both need a rider drop and shared peer rise.
    if elapsed < 5 or not observed_jump:
        return False
    previous_rise = _opening_group_rise(previous_changes, gain)
    previous_late = median(samples[-4:-1])
    sustained_fade = min(rider_fade, pending.level - previous_late)
    if min(samples[-4:]) < floor or max(samples[-4:]) - min(samples[-4:]) > spread:
        return False
    if (common_rise and previous_rise and max(late, previous_late) <= first + tolerance
            and sustained_fade >= max(3, .025 * gain)
            and min(rider_fade + common_rise,
                    pending.level - previous_late + previous_rise) >= required):
        return True

    # A front-loaded launch can fade while the group holds its pace. Require
    # a larger sustained drop than in the shared-rise route. Discount the
    # greatest measured group fade before comparing with that threshold.
    group_fade = max(0, median(changes), median(previous_changes))
    return (elapsed >= 6 and len(changes) >= 3
            and first - max(late, previous_late) >= max(5, .03 * gain)
            and sustained_fade - group_fade >= max(14, .12 * gain))


def _opening_trend_floor(cruise, gain):
    return cruise + max(28, .35 * gain)


def _opening_trend_active(peer, pending, elapsed):
    """Only keep a late opening alive with contiguous measured power and no cadence."""
    span = elapsed + 4
    power = list(peer.power)[-span:]
    cadence = list(peer.cadence)[-span:]
    gain = pending.level - pending.cruise
    return (len(power) == len(cadence) == span and None not in power
            and all(value is None for value in cadence)
            and power[0] <= pending.cruise + .35 * gain
            and power[1] >= pending.level - max(6, .06 * gain)
            and not power[1] < power[2] < power[3]
            and (elapsed <= pending.until - pending.checked_at
                 or power[1] >= max(power[2:4]))
            and all(watts >= _opening_trend_floor(pending.cruise, gain)
                    for watts in power[1:]))


def _opening_trend(sid, peers, pending, elapsed):
    """Follow a measured fade through early, middle, and late effort windows."""
    if elapsed < 6:
        return False
    span = elapsed + 3
    power = list(peers[sid].power)[-span:]
    mid = median(power[3:6])
    settled = power[-3:]
    late = median(settled)
    gain = pending.level - pending.cruise
    if (max(settled) - min(settled) > max(30, .22 * gain)
            or power[0] - late < max(16, .13 * gain)):
        return False
    mid_fades, late_fades = [], []
    for source, peer in peers.items():
        samples = list(peer.power)[-span:]
        if source != sid and len(samples) == span and None not in samples:
            reference = median(samples[:3])
            mid_fades.append(reference - median(samples[3:6]))
            late_fades.append(reference - median(samples[-3:]))
    if len(mid_fades) < 3:
        return False
    corrected_mid = mid + max(0, median(mid_fades))
    corrected_late = late + max(0, median(late_fades))
    return (pending.level - corrected_mid >= max(3, .03 * gain)
            and corrected_mid - corrected_late >= max(3, .025 * gain)
            and pending.level - corrected_late >= max(10, .085 * gain))


def _steady_opening(sid, peers):
    """Bounded evidence for an isolated plateau after steady riding."""
    samples = list(peers[sid].power)
    if len(samples) < 20 or None in samples[-3:]:
        return None
    before = [v for v in samples[-20:-6] if v is not None]
    if len(before) < 11:
        return None
    cruise = median(before)
    if cruise < 80 or any(abs(v - cruise) > max(40, .20 * cruise) for v in before):
        return None
    current = samples[-3:]
    level = median(current)
    gain = level - cruise
    if gain < 60 or max(current) - min(current) > max(35, .25 * gain):
        return None
    # A surge with a clear falling edge within its first measured window can
    # be distinguished from settling into a constant pull.
    if (current[0] - current[-1] >= max(22, .18 * gain)
            or _opening_launch(samples, cruise)):
        return None
    steady = count = 0
    for other, peer in peers.items():
        if other == sid:
            continue
        history = list(peer.power)[-9:]
        valid = [v for v in history if v is not None]
        count += 1
        if len(valid) >= 7:
            middle = median(valid)
            if middle >= 80 and max(valid) - min(valid) <= max(46, .22 * middle):
                steady += 1
    if steady >= 2 and 3 * steady >= 2 * count:
        return cruise, level
    return None


class DecisionEngine:
    """Feed the inner observation and this tick's signals, once per second."""

    def __init__(self, config=None):
        if config is not None and not isinstance(config, dict):
            raise TypeError("config must be a dict or None")
        self._cfg = _Config(**(config or {}))
        self.reset()

    def reset(self):
        self._serial = 0
        self._key = self._seq = None
        self._gaps = self._numbered = 0
        self._time = 0
        self._clear()

    def _clear(self):
        self._peers = {}
        self._hint = None
        self._held = {}
        self._recent = []
        self._leaders = set()
        self._guard_until = 0
        self._baseline = {}
        self._quiet = 0
        self._group_episode = None

    def _stop(self):
        self._clear()
        self._key = self._seq = None
        self._gaps = self._numbered = 0

    def _accept(self, obs):
        state, seq = obs.get("state"), obs.get("seq")
        session, mode, tick = obs.get("session_id"), obs.get("mode"), obs.get("edge_tick_ms")
        numbered = type(seq) is int and 0 <= seq < 65536
        if state == "gap":
            if (self._key is None or session not in (None, self._key[0])
                    or mode not in (None, self._key[1]) or obs.get("truncated") is True
                    or obs.get("self_binding") not in (None, "confirmed")):
                self._stop()
            elif seq is None:
                self._gaps = min(3, self._gaps + 1)
            elif numbered:
                distance = (seq - self._seq) % 65536
                if self._numbered < distance <= 32767:
                    self._numbered = distance
                    self._gaps = min(3, max(self._gaps, distance))
            else:
                self._stop()
            # Once a fresh window is required, keep the last verified number
            # as the cursor. Do not infer a sequence number from an empty tick.
            if self._gaps > 2 and self._numbered:
                self._seq = (self._seq + self._numbered) % 65536
                self._numbered = 0
            return False

        lost = obs.get("seq_gap", 0)
        if not (state == "ok" and obs.get("complete") is True and obs.get("scan_ok") is True
                and obs.get("truncated") is False and obs.get("self_binding") == "confirmed"
                and numbered and type(lost) is int and lost >= 0 and _number(tick)
                and (type(session) is int or (type(session) is str and session))
                and type(mode) is str and mode and isinstance(obs.get("sources"), (list, tuple))):
            self._stop()
            return False

        key = (session, mode)
        if key != self._key:
            self._clear()
            missing = 0
        else:
            distance = (seq - self._seq) % 65536
            if not self._numbered < distance <= 32767:
                return False
            # A placeholder, a sequence jump and seq_gap can describe the same loss.
            missing = max(self._gaps, distance - 1, lost)
            if missing:
                self._held.clear()
                for peer in self._peers.values():
                    peer.power.extend([None] * min(missing, 3))
                    peer.cadence.extend([None] * min(missing, 3))
                    peer.launch_until = 0
                    peer.opening = None
                    peer.present_s = 0
                self._quiet = 0
            if missing > 2:
                self._clear()
        self._key, self._seq = key, seq
        self._gaps = self._numbered = 0
        self._time += 1 + min(missing, 3)
        return True

    def _recovered(self, power, rotating):
        # A response is defined by elapsed time alone. Only reconsider it when
        # *all* original leaders are known, in the rotation and back near baseline.
        if (self._time <= self._guard_until and self._leaders
                and self._leaders == self._baseline.keys()
                and all(s in power and power[s] <= 1.10 * b for s, b in self._baseline.items())):
            self._quiet = min(2, self._quiet + 1)
        else:
            self._quiet = 0
        return self._quiet == 2 and self._leaders <= rotating

    def _context(self, obs, events, power, rotating):
        """Only named group members and followers get a short confirmation veto."""
        measured = power.keys()
        recovered = self._recovered(power, rotating)
        group, followers, leaders, released = set(), set(), set(), set()
        prior_leaders = set()
        bases, episode = {}, None
        for event in events:
            if not _current(event, obs):
                continue
            kind = event.get("type")
            named = _ids(event.get("leaders")) & self._peers.keys()
            if kind == "group":
                group.update(named & measured)
            elif kind in ("solo", "joint"):
                leaders.update(named & measured)
                episode = event.get("episode_id")
                for item in event.get("evidence", ()):
                    if not isinstance(item, dict):
                        continue
                    sid, base = item.get("source_id"), item.get("baseline_w")
                    if _source_id(sid) and _number(base) and base > 0:
                        bases[sid] = base
            elif kind == "response":
                # These lists are cumulative. Reaffirm the veto, never emit
                # another notification for the arrival of a new follower.
                prior_leaders.update(named)
                others = (_ids(event.get("responders")) - named) & measured
                followers.update(others)
                if (recovered and named == self._leaders and self._group_episode is not None
                        and event.get("episode_id") == self._group_episode):
                    released.update(others & rotating)
        if leaders:
            self._baseline, self._group_episode = bases, episode
            self._quiet, recovered = 0, False
            self._leaders = leaders
            self._guard_until = self._time + 10
        for sid in group | followers:
            peer = self._peers[sid]
            peer.veto = "later_onset"
            if sid in group:
                peer.veto = "broad_sync"
            elif sid in released:
                peer.veto = "handoff"
            peer.veto_until = self._time + 3
        return group, leaders | prior_leaders, recovered

    def _candidates(self, obs, events, measured):
        # Keep the highest V2 episode and stage per source, independent of list order.
        latest = {}
        for e in events:
            if not _current(e, obs) or e.get("type") not in ("attack_hint", "attack"):
                continue
            sid, ep = e.get("source_id"), e.get("episode_id")
            if not _source_id(sid) or sid not in measured or type(ep) is not int or ep <= 0:
                continue
            reasons = e.get("reasons")
            second = isinstance(reasons, (tuple, list)) and "second_step" in reasons
            dropout = second and "dropout_recovery" in reasons
            formal = e["type"] == "attack"
            opening_power_only = (formal and not second and isinstance(reasons, (tuple, list))
                                  and "opening_power_only" in reasons)
            if opening_power_only:
                if any(k not in e for k in ("seq", "session_id", "mode", "edge_tick_ms")):
                    continue
                peer = self._peers[sid]
                power, cadence = list(peer.power), list(peer.cadence)
                if not any(_opening_power_shape(power[-width:])
                           for width in range(9, min(len(power), 12) + 1)
                           if all(v is None for v in cadence[-width:])):
                    continue
            if dropout:
                peer = self._peers[sid]
                geometry = _dropout_edge(list(peer.power), 3 if formal else 2, list(peer.cadence))
                if (geometry is None or peer.present_s < geometry[0] + 2
                        or any(k not in e for k in ("seq", "session_id", "mode", "edge_tick_ms"))):
                    continue
            rank = (ep, formal, not opening_power_only, _strong(e, self._cfg), second, dropout)
            if sid not in latest or rank > latest[sid]:
                latest[sid] = rank
        hints, confirmed = {}, {}
        for sid, (ep, formal, ordinary, strong, second, dropout) in latest.items():
            p = self._peers[sid]
            if ep < p.episode or (ep == p.episode and (p.confirmed or not formal)):
                continue
            if ep != p.episode:
                p.hint_number = None
            p.episode, p.confirmed = ep, formal
            # Only a new, independently measured second plateau may pierce the lock.
            second = second and (dropout or _edge(list(p.power), 3 if formal else 2)[0])
            if self._time >= p.cool_until or second:
                (confirmed if formal else hints)[sid] = _Candidate(
                    ep, strong and ordinary, second, dropout=dropout, opening_power_only=not ordinary)
        return hints, confirmed

    def _resolve(self, candidates, width, leaders):
        """Use raw, synchronous edges to disambiguate the group onset clock."""
        if not candidates:
            return {}
        tracks = {sid: list(p.power) for sid, p in self._peers.items()}
        edges = {sid: _edge(v, width) for sid, v in tracks.items()}
        rising = {sid for sid, (rise, _) in edges.items() if rise}
        measured = {sid for sid, v in tracks.items() if v[-1] is not None}
        # Missing leading edges cannot prove simultaneous onset.
        together = {s for s in rising.intersection(candidates)
                    if tracks[s][-width-1] is not None}
        renewed = {s for s in candidates if candidates[s].second or edges[s][1]}
        # Only a distinct subset can break away from a shared acceleration.
        broad = _broad(rising, measured)
        following = any(self._peers[s].veto == "later_onset"
                        and self._time <= self._peers[s].veto_until for s in together)
        if broad and ((renewed and rising == measured) or (not renewed and following)):
            return {s: c for s, c in candidates.items() if s not in rising}
        # A small, distinctly stronger subset may attack on top of a shared
        # acceleration. A broad, simultaneous sprint keeps its group veto.
        selective = (len(together) >= 2 and not broad
                     and len(measured - rising) >= 2
                     and all(tracks[s][-width] - tracks[s][-width-1] >= 90 for s in together)
                     and all(candidates[s].strong for s in together)
                     and any(s in measured - rising and p.veto == "broad_sync"
                             and self._time <= p.veto_until for s, p in self._peers.items()))
        common = len(together) >= 2 and (selective or bool(together & (leaders | renewed)))
        # Protect the first measured break against a staggered chase. A gap
        # cannot establish that one rider started later than another.
        live = {s for s, p in self._peers.items() if self._time <= p.launch_until}
        result = {}
        for sid, c in candidates.items():
            if live and sid not in live and sid in together and not (common and together & renewed):
                continue
            independent = sid in renewed or (common and sid in together)
            if not independent and not c.strong and len(rising) <= 1 and _handoff(sid, tracks, width):
                continue
            result[sid] = replace(c, independent=independent, selective=selective and sid in together)
        return result

    def _openings(self, attacks, hints, rotation, rotating):
        """Hold the first steady pull provisionally until its power distinguishes it."""
        now = self._time
        unlinked = (isinstance(rotation, dict)
                    and rotation.get("state") == "none"
                    and rotation.get("reasons") in (["no_handoff"], ("no_handoff",)))
        for sid, peer in self._peers.items():
            pending = peer.opening
            if pending is None:
                continue
            elapsed = now - pending.checked_at
            power = list(peer.power)
            floor = pending.cruise + max(40, .18 * pending.cruise)
            standard = (now <= pending.until
                        and all(watts is not None and watts >= floor for watts in power[-elapsed:]))
            trend = (unlinked and now <= pending.until + 2
                     and _opening_trend_active(peer, pending, elapsed))
            if (sid in attacks or None in power[-2:]
                    or peer.episode != pending.candidate.episode
                    or self._block(sid, pending.candidate, rotating)
                    or not (standard or trend)):
                peer.opening = None
                continue
            if attacks or any(other != sid for other in hints):
                continue
            gain = pending.level - pending.cruise
            clear_fade = pending.level - max(power[-2:]) >= max(18, .15 * gain)
            near_term = standard and (
                clear_fade or (unlinked and (
                    _opening_fade(sid, self._peers, pending, elapsed)
                    or _opening_early_fade(sid, self._peers, pending, elapsed))))
            if near_term or (trend and _opening_trend(sid, self._peers, pending, elapsed)):
                attacks[sid] = pending.candidate
                peer.opening = None
                return attacks

        if len(attacks) != 1 or not unlinked:
            return attacks
        sid, c = next(iter(attacks.items()))
        if (c.strong or c.independent or c.opening_power_only or sid in rotating
                or any(other != sid for other in hints)
                or any(other != sid for other in self._held)
                or (self._hint and any(other != sid for other in self._hint.members))
                or self._block(sid, c, rotating)):
            return attacks
        context = _steady_opening(sid, self._peers)
        if context is None:
            return attacks
        cruise, level = context
        self._peers[sid].opening = _Opening(c, now, now + 7, cruise, level)
        return {}

    def _rotation(self, evidence):
        if isinstance(evidence, dict) and evidence.get("state") == "likely":
            score = evidence.get("score")
            if _number(score) and self._cfg.rotation_score <= score <= 1:
                return _ids(evidence.get("source_ids")) & self._peers.keys()
        return set()

    def _block(self, sid, candidate, rotating):
        p = self._peers.get(sid)
        if p is None or p.episode != candidate.episode:
            return "source_lost"
        if self._time <= p.veto_until:
            exempt = ((p.veto == "broad_sync" and candidate.selective)
                      or (p.veto in ("later_onset", "handoff") and candidate.independent)
                      or (p.veto == "handoff" and sid in rotating and candidate.strong))
            if not exempt:
                return p.veto
        if sid in rotating and not candidate.strong:
            return "likely_rotation"
        return None

    def _review(self, rotating):
        """Revoke an unconfirmed hint or correct a recently announced verdict."""
        now = self._time
        if self._hint:
            h = self._hint
            blocked = {self._block(s, c, rotating) for s, c in h.members.items()}
            if None not in blocked or now - h.at >= self._cfg.hint_ttl_s:
                self._hint = None
                reasons = ["hint_timeout"] if None in blocked else sorted(blocked)
                return "cancel", h.number, h.members, reasons

        for notice in self._recent:
            # A late group verdict can correct a confirmed attack. Neither loss
            # of visibility nor a later rotation prediction disproves it.
            rejected = set()
            for s, c in notice.members.items():
                veto = self._block(s, c, ())
                if veto in ("broad_sync", "later_onset") or (veto == "handoff" and not c.strong):
                    rejected.add(s)
            if rejected:
                for sid in rejected:
                    self._peers[sid].launch_until = 0
                kept = {s: c for s, c in notice.members.items() if s not in rejected}
                reasons = ["late_context"] + sorted({self._peers[s].veto for s in rejected})
                if kept:
                    notice.members = kept
                    return _formal(kept), notice.number, kept, reasons
                self._recent.remove(notice)
                return "cancel", notice.number, notice.members, reasons
        return None

    def _new_id(self):
        self._serial += 1
        return self._serial

    def _confirm(self, attacks, held, rotating):
        now = self._time
        reasons = ["power_surge"]
        if any(c.dropout for c in attacks.values()):
            reasons.append("dropout_recovery")
        else:
            reasons.append("sustained_3s")
        if held.keys() & attacks.keys():
            reasons.append("sync_wait")
        if any(c.second for c in attacks.values()):
            reasons.append("second_step")
        if any(c.opening_power_only for c in attacks.values()):
            reasons.append("opening_power_only")
        if any(c.independent for c in attacks.values()):
            reasons.append("measured_onset")
        if rotating.intersection(attacks):
            reasons.append("strong_override")
            if any(self._peers[s].veto == "handoff" and now <= self._peers[s].veto_until
                   for s in attacks):
                reasons.append("opener_recovered")
        if self._hint and _overlap(self._hint, attacks):
            number = self._hint.number
            self._hint = None
        else:
            # Even if a short hint timed out, V2 can still confirm its
            # episode later. Reuse its ID once, without reviving siblings.
            prior = [self._peers[s].hint_number for s in attacks]
            number = max(filter(None, prior), default=None) or self._new_id()
        for p in self._peers.values():
            if p.hint_number == number:
                p.hint_number = None
        for sid, c in attacks.items():
            peer = self._peers[sid]
            peer.cool_until = now + self._cfg.cooldown_s
            if c.independent:
                peer.launch_until = now + 10
                recent = list(peer.power)
                cruise = median([v for v in recent[:-3] if v is not None] or recent[-3:])
                peer.launch_floor = max(1.10 * cruise, .60 * peer.power[-1])
        self._recent.append(_Notice(number, now, attacks))
        return _formal(attacks), number, attacks, reasons

    def _decide(self, obs, signals, rotation):
        now = self._time
        visible, power, cadence = _peers(obs["sources"])
        measured = power.keys()
        self._peers = {s: self._peers[s] if s in self._peers else _Peer() for s in visible}
        for sid, peer in self._peers.items():
            watt = power.get(sid)
            peer.power.append(watt)
            peer.cadence.append(cadence.get(sid))
            peer.present_s = min(peer.present_s + 1, 7)
            if watt is None or watt <= peer.launch_floor:
                peer.launch_until = 0
        self._recent = [n for n in self._recent if now - n.at <= 2]
        self._leaders.intersection_update(visible)
        rotating = self._rotation(rotation)
        group, leaders, recovered = self._context(obs, signals.get("group", ()), power, rotating)
        hints, attacks = self._candidates(obs, signals.get("individual", ()), measured)
        hints = self._resolve(hints, 2, leaders)
        # A delayed, lower-threshold V2 nomination describes a single
        # unlinked opening. It is never a follower or evidence for a joint.
        if any(c.opening_power_only for c in attacks.values()):
            sole_opening = (len(attacks) == 1 and not hints and not self._held
                            and self._leaders <= attacks.keys()
                            and (self._hint is None or self._hint.members.keys() <= attacks.keys())
                            and not rotating and isinstance(rotation, dict)
                            and rotation.get("state") == "none"
                            and rotation.get("reasons") in (["no_handoff"], ("no_handoff",)))
            if not sole_opening:
                attacks = {sid: c for sid, c in attacks.items() if not c.opening_power_only}
        attacks = self._resolve(attacks, 3, leaders)
        attacks = self._openings(attacks, hints, rotation, rotating)
        held, self._held = self._held, {}
        # A held source must still be measured when the decision is delivered.
        held = {s: c for s, c in held.items() if s in measured}
        attacks = {**held, **attacks}
        grouped = group.intersection(attacks)
        attacks = {s: c for s, c in attacks.items() if not self._block(s, c, rotating)}
        hints = {s: c for s, c in hints.items() if not self._block(s, c, rotating)}

        # A known opener wins a tie. A trailing hint and an undecided opener
        # can be the two halves of GroupDetector's one-second sync window.
        if leaders.intersection(attacks):
            attacks = {s: c for s, c in attacks.items() if s in leaders or c.independent}
        elif attacks and not held:
            partial = (self._hint and _overlap(self._hint, attacks) and any(
                s not in attacks and not self._block(s, c, rotating)
                for s, c in self._hint.members.items()
            ))
            if hints or partial or _broad(attacks, measured):
                self._held = attacks
                return None

        if attacks:
            # A recovery verifies one rider, without estimating simultaneous
            # onset for another. Never merge it into a regular joint.
            intact = {sid: c for sid, c in attacks.items() if not c.dropout}
            if len(intact) != len(attacks):
                if len(intact) >= 2 or any(c.independent for c in intact.values()):
                    attacks = intact
                else:
                    sid = min(s for s, c in attacks.items() if c.dropout)
                    attacks = {sid: attacks[sid]}
            return self._confirm(attacks, held, rotating)

        revision = self._review(rotating)
        if revision:
            return revision
        if grouped:
            return "group", self._new_id(), group, ["broad_sync"]
        if self._hint or not hints or _broad(hints, measured):
            return None
        if self._leaders and now <= self._guard_until:
            # Only quiet the speculative stage. A later V2 confirmation still
            # stands on its own if no response evidence actually arrives.
            hints = {s: c for s, c in hints.items() if s in self._leaders or c.independent
                     or (recovered and s in rotating and c.strong)}
        if not hints:
            return None
        self._hint = _Notice(self._new_id(), now, hints)
        for s in hints:
            self._peers[s].hint_number = self._hint.number
        reasons = ["power_surge", "provisional"]
        if any(c.dropout for c in hints.values()):
            reasons.append("dropout_recovery")
        if any(c.second for c in hints.values()):
            reasons.append("second_step")
        if rotating.intersection(hints):
            reasons.append("strong_override")
        return "hint", self._hint.number, hints, reasons

    def update(self, obs, signals, rotation=None) -> list[dict]:
        if not self._accept(obs):
            return []
        result = self._decide(obs, signals, rotation)
        if not result:
            return []
        kind, number, members, reasons = result
        return [dict(type=kind, session_id=obs["session_id"], mode=obs["mode"],
                     seq=obs["seq"], edge_tick_ms=obs["edge_tick_ms"],
                     source_ids=sorted(members), alert_id=number, reasons=reasons)]
