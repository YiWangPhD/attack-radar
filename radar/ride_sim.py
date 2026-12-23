"""Deterministic, per-second Attack Radar fixtures. See docs/ride_sim.md."""

from __future__ import annotations

import argparse
import json
import random
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path

# Durations describe the riders' actions, independently of any detection rule.
DURATION = dict(steady=0, solo=10, joint=15, group=24, climb=65,
                corner=16, coast=18, rotation=40, sprint=8, response=20)
LINK = ("reconnect", "pause", "gap")  # highest priority first
PEER = ("offline", "drop", "stale", "zero", "missing_cadence", "duplicate")
ME = 1  # internal index only, never a source or a label ID


@dataclass(frozen=True)
class Fault:
    kind: str
    start_s: int
    end_s: int | None = None
    source_id: int | None = None


@dataclass(frozen=True)
class Config:
    scenario: str = "solo"
    peers: int = 4
    seconds: int | None = None
    public: bool = False
    drop_rate: float = 0.0
    seq_start: int = 1
    faults: tuple[Fault, ...] = ()


def _integer(name, value, lo, hi=None):
    if type(value) is not int or value < lo or (hi is not None and value > hi):
        raise ValueError(f"invalid {name}: {value!r}")


def _normalize(config, seed):
    c = Config(**config) if isinstance(config, Mapping) else config
    if not isinstance(c, Config):
        raise TypeError("config must be a Config or mapping")
    if c.scenario not in DURATION or type(c.public) is not bool:
        raise ValueError("invalid scenario or public switch")
    seconds = c.seconds if c.seconds is not None else (90 if c.public else 300)
    if c.public and (c.scenario != "solo" or seconds != 90):
        raise ValueError("--public requires solo and 90 seconds")
    _integer("seed", seed, 0, 2**32 - 1)
    _integer("peers", c.peers, 1, 20)
    _integer("seconds", seconds, 1)
    _integer("seq_start", c.seq_start, 0, 65535)
    if type(c.drop_rate) not in (float, int) or not 0 <= c.drop_rate <= 1:
        raise ValueError("drop_rate must be finite and in [0,1]")
    windows = []
    for w in c.faults:
        w = Fault(**w) if isinstance(w, Mapping) else w
        if not isinstance(w, Fault) or w.kind not in LINK + PEER:
            raise ValueError(f"invalid fault: {w!r}")
        _integer("start_s", w.start_s, 1, seconds)
        end = w.start_s if w.end_s is None else w.end_s
        _integer("end_s", end, w.start_s, seconds)
        if w.source_id is not None:
            if w.kind in LINK:
                raise ValueError(f"{w.kind} affects the whole link")
            _integer("source_id", w.source_id, 2, c.peers + 1)
        windows.append(replace(w, end_s=end))
    return replace(c, seconds=seconds, faults=tuple(windows))


@dataclass(frozen=True)
class _Rider:
    cruise: int
    peak: int
    cadence: int
    fatigue: float
    delay: int


def _profile(seed, sid):
    rng = random.Random(f"profile/{seed}/{sid}")
    return _Rider(rng.randint(145, 240), rng.randint(410, 630),
                  rng.randint(72, 95), rng.uniform(.08, .28), rng.randint(2, 6))


def _episodes(c, seed, riders):
    """Define the intent and participants before generating any measurements."""
    kind = c.scenario
    ids = list(range(2, c.peers + 2))
    if kind == "steady":
        yield dict(session_id=seed, episode_id=1, kind=kind, start_s=1,
                   end_s=c.seconds, leaders=[], responders=[], attack_ids=[])
        return
    first = 61 if c.seconds >= 70 else c.seconds // 3 + 1
    for n, start in enumerate(range(first, c.seconds + 1, 300)):
        end = min(c.seconds, start + DURATION[kind] - 1)
        offset = n % c.peers
        order = ids[offset:] + ids[:offset]
        leaders, followers = [], []
        if kind in ("solo", "joint", "response"):
            leaders = order[:2 if kind == "joint" else 1]
        if kind == "response":
            followers = [i for i in order[1:4] if start + riders[i].delay <= end]
        if kind == "rotation":
            leaders = order[:1 + (end - start) // 5]
        yield dict(session_id=seed, episode_id=n + 1, kind=kind, start_s=start,
                   end_s=end, leaders=leaders, responders=followers,
                   attack_ids=[] if kind == "rotation" else leaders.copy())


def _action(event, second, sid, rider):
    """Fraction of available reserve and change in cadence. None means coasting."""
    if event is None:
        return 0., 0
    k = event["kind"]
    t = second - event["start_s"]
    leads = sid in event["leaders"]
    if k == "solo" and leads:
        return .73, 16
    if k == "joint" and (leads or (sid == ME and len(event["leaders"]) == 1)):
        return .67, 13
    if k == "response":
        if leads:
            return .71, 16
        if (sid == ME or sid in event["responders"]) and t >= rider.delay:
            return .56, 12
    if k == "group":
        return .40, 9
    if k == "climb":
        return .36 * min(1., (t + 1) / 8), -12
    if k == "corner":
        return None if t < 3 + rider.delay else (.52, 11)
    if k == "coast":
        return None
    if k == "rotation":
        line = event["leaders"] + [ME]
        if sid == line[(t // 5) % len(line)]:
            return .34, 7
    if k == "sprint":
        return .98 - .025 * t, 26
    return 0., 0


def _plan(c, seed):
    """Stream one whole latent second at a time. Never consult radio state."""
    ids = range(ME, c.peers + 2)
    riders = {i: _profile(seed, i) for i in ids}
    fluctuations = {i: random.Random(f"rider/{seed}/{i}") for i in ids}
    local = dict.fromkeys(ids, 0.)
    common = random.Random(f"group/{seed}")
    shared = 0.
    events = _episodes(c, seed, riders)
    event = next(events, None)
    for s in range(1, c.seconds + 1):
        if event and s > event["end_s"]:
            event = next(events, None)
        active = event if event and s >= event["start_s"] else None
        label = active if active and s == active["start_s"] else None
        shared = .90 * shared + common.gauss(0, 2.3)
        curve = {}
        for i, r in riders.items():
            if c.public:
                if i == ME:
                    curve[i] = (180, 82)
                else:
                    curve[i] = (400, 96) if i == 2 and active else (200, 80)
                continue
            rng = fluctuations[i]
            local[i] = .72 * local[i] + rng.gauss(0, 4)
            cadence_noise = rng.gauss(0, 1.2)
            action = _action(active, s, i, r)
            if action is None:
                curve[i] = (0, 0)
                continue
            reserve, delta = action
            fatigue = 1 - r.fatigue * s / (3600 + s)
            watts = (r.cruise + reserve * (r.peak - r.cruise)) * fatigue
            curve[i] = (max(1, round(watts + shared + local[i])),
                        max(1, round(r.cadence + delta + cadence_noise)))
        yield s, label, curve


class _Peer:
    """A two-notification bucket with an independent last-value cache."""

    def __init__(self, seed, sid):
        self.sid = sid
        self.loss = random.Random(f"loss/{seed}/{sid}")
        self.noise = random.Random(f"sensor/{seed}/{sid}")
        self.clear()

    def clear(self):
        self.latest = [None, None]
        self.ages = [255] * 4

    def bucket(self, s, values, c, kinds, log):
        # Consume exactly two loss draws even when a peer or the link is offline.
        lost = [j for j in (1, 2) if self.loss.random() < c.drop_rate or "drop" in kinds]
        dw = 0 if c.public else self.noise.randint(-3, 3)
        dc = 0 if c.public else self.noise.randint(-1, 1)
        rssi = -42 if c.public else self.noise.randint(-75, -35)

        def record(kind, **details):
            log.append(dict(second=s, source_id=self.sid, kind=kind, **details))

        if "offline" in kinds:
            record("offline")
            self.clear()
            return None
        if lost:
            record("drop", packets=lost)
        self.ages = [min(255, a + 10) for a in self.ages]
        sums, counts = [0] * 3, [0] * 3
        seen = set()
        for packet, age in ((1, 6), (2, 1)):
            if packet in lost:
                continue
            self.ages[0] = age  # a repeat is still a received packet
            measurement = 1 if "duplicate" in kinds else packet
            if measurement in seen:
                record("duplicate", discarded=packet)
                continue
            seen.add(measurement)
            sign = -1 if measurement == 1 else 1
            watts, rpm = values
            sample = [max(0, watts + sign * dw) if watts else 0,
                      max(0, rpm + sign * dc) if rpm else 0, rssi]
            if "zero" in kinds:
                sample[0] = 0
            if "missing_cadence" in kinds:
                sample[1] = None
            if "stale" in kinds:
                sample[:2] = [None, None]
            for j, value in enumerate(sample):
                if value is not None:
                    sums[j] += value
                    counts[j] += 1
                    self.ages[j + 1] = age
                    if j < 2:
                        self.latest[j] = value
        if seen:
            if "stale" in kinds:
                record("stale")
            else:
                for k in ("zero", "missing_cadence"):
                    if k in kinds:
                        record(k)
        return dict(source_id=self.sid, role="peer", visible=True,
                    power_w=self.latest[0], cadence_rpm=self.latest[1],
                    ages=self.ages.copy(), sums=sums, counts=counts)


def _frames(c, seed):
    peers = [_Peer(seed, i) for i in range(2, c.peers + 2)]
    skipped = 0
    reconnecting = False
    for s, label, curve in _plan(c, seed):
        seq = (c.seq_start + s - 1) % 65536
        active = [w for w in c.faults if w.start_s <= s <= w.end_s]
        whole = {w.kind for w in active if w.source_id is None}
        link = next((k for k in LINK if k in whole), None)
        state = {"reconnect": "disconnected", "pause": "paused",
                 "gap": "gap", None: "ok"}[link]
        log = []
        if s > 1 and seq == 0:
            log.append(dict(second=s, kind="wrap"))
        if link:
            log.append(dict(second=s, kind=link))
        if link == "reconnect":
            reconnecting = True
        elif not link and reconnecting:
            log.append(dict(second=s, kind="link_restored"))
            reconnecting = False
        ok = link is None
        obs = dict(edge_tick_ms=s * 1000, session_id=seed, mode="demo",
                   seq=None, seq_gap=1, state=state, complete=ok, scan_ok=ok, truncated=False,
                   self_binding="confirmed" if ok or link == "gap" else "unknown",
                   aligned=ok,
                   self=None, sources=[])
        if link in ("reconnect", "gap"):
            skipped += 1
        else:
            obs.update(seq=seq, seq_gap=skipped)
            skipped = 0
            watts, cadence = curve[ME]
            obs["self"] = dict(edge_ms=s * 1000, timer_state="running" if ok else "paused",
                               power_w=watts if ok else None,
                               cadence_rpm=cadence if ok else None)
        for peer in peers:
            kinds = whole | {w.kind for w in active if w.source_id == peer.sid}
            # Keep random draws aligned across outages without exposing those samples.
            source = peer.bucket(s, curve[peer.sid], c, kinds, log if ok else [])
            if ok and source is not None:
                obs["sources"].append(source)
            if not ok:
                peer.clear()
        yield dict(second=s, observation=obs), label, log


def generate(config, seed) -> tuple[list[dict], list[dict]]:
    """Return rows and truth labels. Accept a Config or equivalent mapping."""
    rows, labels = [], []
    for row, label, _ in _frames(_normalize(config, seed), seed):
        rows.append(row)
        if label is not None:
            labels.append(label)
    return rows, labels


def _json(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":"))


def write_run(config, seed, out):
    """Stream directly to a newly created directory. Existing paths are refused."""
    c = _normalize(config, seed)
    root = Path(out)
    root.mkdir(parents=True, exist_ok=False)
    with (
        (root / "observations.jsonl").open("x", encoding="utf-8", newline="\n") as rows,
        (root / "labels.jsonl").open("x", encoding="utf-8", newline="\n") as labels,
        (root / "manifest.json").open("x", encoding="utf-8", newline="\n") as manifest,
    ):
        head = dict(format_version=1, seed=seed, config=asdict(c))
        manifest.write(_json(head)[:-1] + ',"faults":[')
        sep = ""
        for row, label, log in _frames(c, seed):
            rows.write(_json(row) + "\n")
            if label is not None:
                labels.write(_json(label) + "\n")
            for fault in log:
                manifest.write(sep + _json(fault))
                sep = ","
        manifest.write("]}\n")


def _parse_fault(text):
    try:
        kind, interval, *rest = text.split(":")
        part = interval.split("-")
        if len(part) > 2 or len(rest) > 1:
            raise ValueError
        return Fault(kind, int(part[0]), int(part[-1]), int(rest[0]) if rest else None)
    except ValueError:
        raise argparse.ArgumentTypeError("expected KIND:START[-END][:SOURCE]") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=tuple(DURATION), default="solo")
    parser.add_argument("--peers", type=int, default=4)
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--public", action="store_true", help="90 s noiseless solo fixture")
    parser.add_argument("--seq-start", type=int, default=1)
    parser.add_argument("--drop-rate", type=float, default=0., help="probability per packet")
    parser.add_argument("--fault", dest="faults", action="append", type=_parse_fault,
                        default=[], metavar="KIND:START[-END][:ID]", help=", ".join(LINK + PEER))
    parser.add_argument("--out", type=Path, required=True)
    args = vars(parser.parse_args(argv))
    out, seed = args.pop("out"), args.pop("seed")
    try:
        write_run(args, seed, out)
    except FileExistsError as exc:
        parser.error(f"refusing to overwrite: {exc.filename}")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
