"""Session-local, causal rider profiles over one-second observation buckets."""

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from math import isfinite


EDGE_SHORT_NAMES = {
    "丧彪": "丧彪", "回声": "回声", "炸弹": "炸弹", "柴油机": "柴油", "节奏王": "节奏"
}
_REASON = {
    "丧彪": "frequent_first_move", "回声": "repeated_delayed_rise",
    "炸弹": "repeated_short_burst", "柴油机": "sustained_relative_power",
    "节奏王": "steady_power_and_cadence",
}
_SOCIAL = ("丧彪", "回声")
# Defaults, minimums, maximums. Integer seconds unless named otherwise.
_OPTIONS = {
    "evidence_s": (480, 240, 3600),
    "min_events": (3, 2, 12),
    "confirm_s": (8, 1, 60),
    "hold_s": (45, 0, 300),
    "revoke_s": (20, 1, 120),
}


def _config(config):
    values = {key: spec[0] for key, spec in _OPTIONS.items()}
    if config is not None:
        for key, value in config.items():
            if key not in _OPTIONS:
                raise ValueError(f"unknown option {key!r}")
            _, lo, hi = _OPTIONS[key]
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError(f"{key} must be an integer in [{lo}, {hi}]")
            values[key] = value
    return values


def _gap_cursor(obs, previous):
    """Return (deliver gap, new sequence) for this session and mode."""
    seq = obs.get("seq")
    if type(seq) is not int or not 0 <= seq < 65536:
        return True, previous
    if previous is None or 1 <= (seq - previous) % 65536 <= 32767:
        return True, seq
    # A stale number cannot move the cursor. Explicit loss of trust still
    # invalidates the profile, even when the same slot was already closed.
    distrust = (obs.get("truncated") is True
                or obs.get("self_binding") not in (None, "confirmed"))
    return distrust, previous


def _metric(row, i):
    """Only this bucket's sum and count, never the cached latest values."""
    try:
        total, count = row["sums"][i], row["counts"][i]
        if type(count) is not int or count <= 0 or type(total) not in (int, float):
            return None
        value = total / count
        return value if isfinite(value) and value >= 0 else None
    except (KeyError, TypeError, IndexError, OverflowError):
        return None


def _mean(valid):
    if valid:
        value = sum(valid) / len(valid)
        if isfinite(value):
            return value
    return None


def _ratio(num, den):
    if num is not None and den:
        ratio = num / den
        if isfinite(ratio):
            return ratio
    return None


def _cv(valid):
    mean = _mean(valid)
    if not mean:
        return None
    return (sum((v / mean - 1) ** 2 for v in valid) / len(valid)) ** 0.5


def _valid(values):
    return [v for v in values if v is not None]


def _rounded(value):
    return round(value, 6) if isinstance(value, float) else value


@dataclass
class _Group:
    # A single candidate episode, finalized only after its response window closes.
    start: int
    leader: int | None
    eligible: set
    followers: set
    ambiguous: bool


class _Rider:
    def __init__(self, cfg):
        self.cfg = cfg
        self.power = deque(maxlen=cfg["evidence_s"])
        self.cadence = deque(maxlen=180)
        self.surges = deque()
        self.bursts = deque()
        self.missing_power = self.missing_cadence = 0
        self.recovery = 0
        self.lock_base = self.burst_start = self.high_ref = None
        self.title = self.pending = None
        self.awarded = self.pending_s = 0
        self.evidence = {}
        self.comparable = self.steady = self.high = self.ready = False

    def _detect(self, now, p, base, recent, gain):
        # The onset is backdated by 2 s only inside this detector. No output
        # is emitted for an earlier bucket. Lock the original recovery level.
        if self.lock_base is not None:
            self.recovery = (self.recovery + 1 if p is not None
                             and p <= 1.12 * self.lock_base else 0)
            if self.burst_start is not None:
                if p is None or now - self.burst_start >= 12:
                    self.burst_start = None
                elif self.recovery >= 2:
                    self.bursts.append(now)
                    self.burst_start = None
            if self.recovery >= 10 and now - self.lock_time >= 24:
                self.lock_base = None
            return False
        if gain is None or gain < 1.50 or min(recent) < 1.25 * base:
            return False
        self.surges.append(now)
        self.lock_time, self.lock_base, self.recovery = now, base, 0
        if gain >= 1.75:
            self.burst_start = now - 2
        return True

    def _sustained(self, now, power):
        before = _valid(power[-240:-120])
        recent = _valid(power[-120:])
        if self.high_ref and now - self.high_ref[0] >= self.cfg["evidence_s"]:
            self.high_ref = None
        if self.high_ref:
            base = self.high_ref[1]
        else:
            base = _mean(before) if len(power) >= 240 and len(before) >= 108 else None
        ratio = _ratio(_mean(recent), base)
        share = (sum(x >= 1.18 * base for x in recent) / len(recent)
                 if base and recent else None)
        self.high = (len(recent) >= 108 and ratio is not None
                     and ratio >= 1.24 and share >= .85)
        if self.high:
            if self.high_ref is None:
                self.high_ref = (now, base)
        else:
            self.high_ref = None
        return base, ratio, share

    def observe(self, now, p, c):
        self.power.append(p)
        self.cadence.append(c)
        self.missing_power = self.missing_power + 1 if p is None else 0
        self.missing_cadence = self.missing_cadence + 1 if c is None else 0
        power = list(self.power)
        before, recent = _valid(power[-63:-3]), _valid(power[-3:])
        base = _mean(before) if len(power) >= 63 and len(before) >= 54 else None
        fast = _mean(recent) if len(recent) == 3 else None
        gain = _ratio(fast, base)
        self.comparable = gain is not None
        surge = self._detect(now, p, base, recent, gain)
        for events in (self.surges, self.bursts):
            while events and now - events[0] >= self.cfg["evidence_s"]:
                events.popleft()

        self.ready = len(power) >= 120 and len(_valid(power[-120:])) >= 108
        ref, ratio, share = self._sustained(now, power)
        watts, rpm = _valid(power[-180:]), _valid(self.cadence)
        p_cv, c_cv = _cv(watts), _cv(rpm)
        self.steady = (len(power) >= 180 and min(len(watts), len(rpm)) >= 162
                       and self.missing_cadence < 15
                       and p_cv is not None and p_cv <= .05
                       and c_cv is not None and c_cv <= .04)
        self.valid_s = len(_valid(power))
        self.evidence = {
            "window_s": len(power), "surges": len(self.surges),
            "bursts": len(self.bursts), "power_3s_w": fast, "power_60s_w": base,
            "gain_pct": (gain - 1) * 100 if gain is not None and gain < 1e305 else None,
            "baseline_valid_s": len(before), "power_180s_valid_s": len(watts),
            "cadence_180s_valid_s": len(rpm), "power_cv": p_cv, "cadence_cv": c_cv,
            "sustained_base_w": ref, "sustained_ratio": ratio,
            "high_share": share,
        }
        return surge

    def _candidate(self, leads, responses):
        if not self.ready:
            return None
        needed = self.cfg["min_events"]
        if max(leads, responses) >= needed:
            return "丧彪" if leads >= responses else "回声"
        if len(self.bursts) >= needed:
            return "炸弹"
        if self.high:
            return "柴油机"
        if self.steady:
            return "节奏王"
        return None

    def decide(self, now, leads, responses, lost_power):
        self.evidence.update(first_moves=leads, responses=responses)
        target = self._candidate(leads, responses)
        # Loss of applicable evidence can override minimum hold.
        forced = None
        if lost_power:
            forced = "power_timeout"
        elif self.title == "节奏王" and self.missing_cadence >= 15:
            forced = "cadence_timeout"
        elif ((self.title == "丧彪" and not leads)
              or (self.title == "回声" and not responses)):
            forced = "no_active_comparison"
        if forced:
            self.title = self.pending = None
            self.pending_s = 0
            return [forced]
        if target == self.title:
            self.pending_s = 0
            self.pending = None
        else:
            self.pending_s = self.pending_s + 1 if self.pending == target else 1
            self.pending = target
            delay = self.cfg["confirm_s" if target else "revoke_s"]
            if (self.pending_s >= delay and
                    (not self.title or now - self.awarded >= self.cfg["hold_s"])):
                self.title, self.awarded = target, now
                self.pending, self.pending_s = None, 0
                return [_REASON[target] if target else "evidence_faded"]
        if self.title:
            return [_REASON[self.title]] + (["holding"] if target != self.title else [])
        return ["confirming" if target else "insufficient_evidence"]


class RiderProfiler:
    """Use one instance per stream. Feed inner observations, never JSONL envelopes."""

    def __init__(self, config=None):
        self._cfg = _config(config)
        self._profiles = {}
        self.reset()

    def _clear(self, reason, seq, tick):
        changes = [self._withdraw(i, reason, seq, tick)
                   for i, row in self._profiles.items() if row["title"]]
        self._riders = {}
        self._profiles = {}
        self._matches = deque()
        self._group = None
        self._now = 0
        return changes

    def reset(self):
        """Forget even the stream cursor. Return any withdrawals at last-seen time."""
        changes = self._clear("reset", None, None)
        self._scope = self._seq = None
        return changes

    def snapshot(self):
        """All currently visible peer profiles, including unassigned ones."""
        return deepcopy(list(self._profiles.values()))

    def _withdraw(self, i, reason, seq, tick):
        previous = self._profiles[i]
        return {**previous, "title": None, "reasons": [reason],
                "evidence": previous["evidence"].copy(),
                "seq": previous["seq"] if reason == "reset" else seq,
                "edge_tick_ms": previous["edge_tick_ms"] if reason == "reset" else tick}

    def _compare(self, now, onsets, comparable):
        # Only a unique first onset followed 3..8 s later is interpretable.
        # Keep at most one cohort open so a chain cannot count twice.
        if self._group is None and onsets:
            leader = next(iter(onsets)) if len(onsets) == 1 else None
            self._group = _Group(now, leader, comparable.copy(), set(), leader is None)
        group = self._group
        if group is None:
            return
        group.eligible.intersection_update(comparable)
        delay = now - group.start
        if delay in (1, 2) and onsets:
            group.ambiguous = True
        if delay >= 3:
            group.followers.update(onsets)
        if delay == 8:
            followers = group.followers & group.eligible
            if not group.ambiguous and group.leader in group.eligible and followers:
                self._matches.append((now, group.leader, followers))
            self._group = None

    def _support(self, now, active):
        leads = dict.fromkeys(self._riders, 0)
        responses = leads.copy()
        while self._matches and now - self._matches[0][0] >= self._cfg["evidence_s"]:
            self._matches.popleft()
        for _, leader, followers in self._matches:
            available = followers & active
            if leader in active and available:
                leads[leader] += 1
                for i in available:
                    responses[i] += 1
        return leads, responses

    def _drop_links(self, removed):
        if not removed:
            return
        if self._group:
            self._group.eligible.difference_update(removed)
        self._matches = deque((t, leader, followers - removed)
                              for t, leader, followers in self._matches
                              if leader not in removed and followers - removed)

    @staticmethod
    def _peers(rows):
        # A duplicate short ID is ambiguous even when only one copy says peer.
        seen, peers = set(), {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            i = row.get("source_id")
            if type(i) is not int or not 1 <= i <= 254:
                continue
            if i in seen:
                peers.pop(i, None)
            elif row.get("role") == "peer" and row.get("visible") is True:
                peers[i] = row
            seen.add(i)
        return peers

    def update(self, obs):
        """Return sorted changes only. A null title revokes a prior label."""
        sid, mode = obs.get("session_id"), obs.get("mode")
        seq, tick = obs.get("seq"), obs.get("edge_tick_ms")
        seq = seq if type(seq) is int and 0 <= seq < 65536 else None
        tick = tick if type(tick) is int else None
        changes = []
        scope_ok = type(sid) in (int, str) and isinstance(mode, str) and bool(mode)
        if scope_ok and self._scope != (sid, mode):
            changes = self._clear("scope_changed", seq, tick)
            self._scope, self._seq = (sid, mode), None
        state = obs.get("state")
        native = obs.get("self")
        if (obs.get("aligned") is True and isinstance(native, dict)
                and native.get("timer_state") in ("paused", "expired", "disconnected",
                                                  "degraded")):
            state = native["timer_state"]
        rows = obs.get("sources")
        gap = obs.get("seq_gap", 0)
        healthy = (scope_ok and state == "ok" and seq is not None and tick is not None
                   and obs.get("complete") is True and obs.get("scan_ok") is True
                   and obs.get("truncated") is False and obs.get("self_binding") == "confirmed"
                   and isinstance(rows, (list, tuple)) and type(gap) is int and gap >= 0)
        if not healthy:
            reason = state if state in ("paused", "gap", "expired", "disconnected",
                                        "degraded") else "untrusted_frame"
            # A connection status may reuse the last packet's seq. Never
            # suppress an explicit interruption as a duplicate measurement.
            if reason == "gap":
                deliver, self._seq = _gap_cursor(obs, self._seq)
                if not deliver:
                    return changes
            else:
                self._seq = None
            return changes + self._clear(reason, seq, tick)
        delta = None if self._seq is None else (seq - self._seq) % 65536
        if delta is not None and not 1 <= delta <= 32767:
            return changes
        self._seq = seq
        if gap or (delta is not None and delta > 1):
            # Gap markers and reported sequence gaps both break continuity;
            # neither injects artificial seconds or resurrects old evidence.
            changes += self._clear("gap", seq, tick)
        peers = self._peers(rows)
        if len(peers) > 20:
            return changes + self._clear("too_many_peers", seq, tick)
        self._now += 1
        now = self._now
        removed = self._riders.keys() - peers.keys()
        for i in removed:
            if self._riders.pop(i).title:
                changes.append(self._withdraw(i, "offline", seq, tick))
            del self._profiles[i]
        onsets, comparable, active, expired = set(), set(), set(), set()
        for i, row in peers.items():
            p, c = _metric(row, 0), _metric(row, 1)
            if i not in self._riders:
                self._riders[i] = _Rider(self._cfg)
            if p is None and self._riders[i].missing_power == 14:
                self._riders[i] = _Rider(self._cfg)
                expired.add(i)
            rider = self._riders[i]
            if rider.observe(now, p, c):
                onsets.add(i)
            if rider.comparable:
                comparable.add(i)
            if p is not None:
                active.add(i)
        self._drop_links(removed | expired)
        self._compare(now, onsets, comparable)
        leads, responses = self._support(now, active)
        profiles = {}
        for i in sorted(peers):
            rider = self._riders[i]
            old = self._profiles.get(i, {}).get("title")
            reasons = rider.decide(now, leads[i], responses[i], i in expired)
            profiles[i] = {
                "session_id": sid, "mode": mode, "seq": seq, "edge_tick_ms": tick,
                "source_id": i, "title": rider.title, "valid_s": rider.valid_s,
                "evidence": {k: _rounded(v) for k, v in rider.evidence.items()},
                "reasons": reasons,
            }
            if rider.title != old:
                changes.append(deepcopy(profiles[i]))
        self._profiles = profiles
        return sorted(changes, key=lambda row: row["source_id"])
