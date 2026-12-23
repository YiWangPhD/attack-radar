"""Generate or verify matched, independently modelled Attack Radar DEMO rides."""

from __future__ import annotations

import argparse
import json
import math
import random
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from pathlib import Path


@dataclass(frozen=True)
class Scenario:
    name: str
    course: str
    move: str
    impairment: str = ""


# Each entry specifies a shared background and ONE optional intervention.
SCENARIOS = (
    Scenario("relay", "rotation", "solo"),
    Scenario("short_turns", "rotation", "solo", "bursts"),
    Scenario("long_turns", "rotation", "response"),
    Scenario("two_off_front", "rotation", "joint", "cadence_loss"),
    Scenario("blind_cadence", "rotation", "solo", "power_only"),
    Scenario("broken_relay", "rotation", "response", "gap"),
    Scenario("steep", "climb", "solo"),
    Scenario("crest", "summit", "response", "bursts"),
    Scenario("switchback", "downhill", "solo"),
    Scenario("hairpin", "uphill", "joint"),
    Scenario("accordion", "waves", "response", "cadence_loss"),
    Scenario("finish", "sprint", "joint", "gap"),
    Scenario("torque", "climb", "joint", "power_only"),
    Scenario("resume", "downhill", "response", "restart"),
    Scenario("blackout", "waves", "solo", "blackout"),
)
ME = 1  # Private slot. Never a remote source.
FILES = ("observations.jsonl", "labels.jsonl", "manifest.json")


@dataclass(frozen=True)
class Rider:
    cruise_w: int
    rpm: int
    load: float
    lag_s: int
    phase: float


@dataclass(frozen=True)
class Section:
    kind: str
    start_s: int
    end_s: int


@dataclass(frozen=True)
class Effort:
    source_id: int
    start_s: int
    end_s: int
    watts: int
    rpm: int


@dataclass(frozen=True)
class Fault:
    kind: str
    start_s: int
    end_s: int
    source_id: int | None = None


@dataclass(frozen=True)
class Ride:
    seed: int
    session_id: int
    scenario: Scenario
    seconds: int
    seq_start: int
    noise_w: int
    drop_rate: float
    riders: dict[int, Rider]
    sections: list[Section]
    pulls: list[Effort]
    moves: list[Effort]
    faults: list[Fault]

    def rng(self, purpose):
        # Deliberately omit the arm, session ID and all other pairs.
        return random.Random(f"challenge/{self.seed}/{self.scenario.name}/{purpose}")


def _course(spec, rng, order):
    """Return background sections, individual turns, move onset and first actor."""
    cursor = rng.randint(68, 98)
    sections, pulls = [], []

    def section(kind, low, high):
        nonlocal cursor
        start = cursor
        cursor += rng.randint(low, high)
        sections.append(Section(kind, start, cursor - 1))
        return start

    if spec.course == "rotation":
        lo, hi = {"short_turns": (4, 8), "long_turns": (12, 20)}.get(spec.name, (7, 14))
        # Leave three subsequent turns even for a short, fast relay.
        line = order * 2
        index = rng.randint(1, len(line) - 4)
        start = cursor
        for sid in line:
            width = rng.randint(lo, hi)
            pulls.append(Effort(sid, cursor, cursor + width - 1,
                                rng.randint(65, 147), rng.randint(1, 10)))
            cursor += width
        sections.append(Section("rotation", start, cursor - 1))
        turn = pulls[index]
        onset = rng.randint(turn.start_s + 2, turn.end_s - 1)
        return sections, pulls, onset, turn.source_id

    if spec.course == "climb":
        onset = section("climb", 43, 62) + rng.randint(10, 24)
    elif spec.course == "summit":
        section("climb", 46, 63)
        onset = cursor - rng.randint(16, 21)
        cursor += 6  # light spinning down the far side before freewheeling
        section("coast", 7, 13)
        section("corner", 22, 27)
    elif spec.course == "downhill":
        section("coast", 8, 16)
        onset = section("corner", 25, 32) + rng.randint(9, 11)
    elif spec.course == "uphill":
        section("corner", 16, 21)
        onset = section("climb", 35, 48) + rng.randint(2, 6)
    elif spec.course == "waves":
        section("group", 12, 18)
        cursor += rng.randint(9, 20)
        onset = section("group", 24, 32) + rng.randint(3, 8)
    elif spec.course == "sprint":
        onset = section("sprint", 16, 22) + rng.randint(2, 4)
    else:
        raise ValueError(f"unknown course: {spec.course}")
    return sections, pulls, onset, order[0]


def _moves(spec, rng, order, first, onset, end):
    others = [sid for sid in order if sid != first]
    rng.shuffle(others)
    starts = [(first, onset)]
    if spec.move == "joint":
        starts.extend((i, onset) for i in others[:rng.randint(1, 2)])
    elif spec.move == "response":
        delays = sorted(rng.sample(range(2, 8), rng.randint(1, 3)))
        starts.extend((i, onset + d) for i, d in zip(others, delays))
    moves = []
    for sid, start in starts:
        watts = rng.randint(135, 245) if start == onset else rng.randint(105, 200)
        rpm = rng.randint(-6, 2) if spec.name == "torque" else rng.randint(7, 21)
        moves.append(Effort(sid, start, end, watts, rpm))
    return moves


def _faults(spec, seconds, first, onset, end, start):
    # Both arms use the same observation mask, even when there is no move.
    kind = spec.impairment
    if kind == "power_only":
        return [Fault("missing_cadence", 1, seconds)]
    if kind == "cadence_loss":
        return [Fault("missing_cadence", onset - 5, end + 3, first)]
    if kind == "bursts":
        return [Fault("drop", onset + 1, onset + 2, first)]
    if kind == "gap":
        return [Fault("gap", onset, onset + 1)]
    if kind == "restart":
        return [Fault("pause", start - 20, start - 18),
                Fault("reconnect", start - 7, start - 5), Fault("gap", onset + 2, onset + 2)]
    if kind == "blackout":
        return [Fault("gap", onset - 2, end + 2)]
    return []


def rides(seed: int, pair: str | None = None):
    """Yield complete plans. Selecting a pair preserves its full-suite identities."""
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("seed must be an unsigned 32-bit integer")
    if pair is not None and pair not in {s.name for s in SCENARIOS}:
        raise ValueError(f"unknown pair: {pair}")
    sessions = iter(random.Random(f"sessions/{seed}").sample(range(1, 65536), 2 * len(SCENARIOS)))
    for spec in SCENARIOS:
        negative, positive = next(sessions), next(sessions)
        if pair is not None and pair != spec.name:
            continue
        rng = random.Random(f"plan/{seed}/{spec.name}")
        order = list(range(2, 2 + rng.randint(4, 7)))
        riders = {i: Rider(rng.randint(138, 265), rng.randint(70, 99),
                           round(rng.uniform(.78, 1.23), 3), rng.randint(0, 3),
                           round(rng.uniform(0, math.tau), 4)) for i in [ME, *order]}
        rng.shuffle(order)
        sections, pulls, onset, first = _course(spec, rng, order)
        end = min(onset + rng.randint(9, 14), sections[-1].end_s)
        moves = _moves(spec, rng, order, first, onset, end)
        start = sections[0].start_s
        seconds = sections[-1].end_s + rng.randint(22, 40)
        seq_start = (65536 - rng.randint(10, 55) if spec.course == "rotation"
                     else rng.randint(1, 64000))
        control = Ride(seed, negative, spec, seconds, seq_start, rng.randint(3, 12),
                       .08 if spec.impairment == "bursts" else 0., riders, sections, pulls, [],
                       _faults(spec, seconds, first, onset, end, start))
        # A caller may retain or edit a plan's containers between yields.
        yield deepcopy(control)
        yield replace(control, session_id=positive, moves=moves)


def labels(ride):
    """Truth is a projection of intent. Visibility plays no part in it."""
    result = []

    def add(kind, start, end, leaders=(), followers=(), attacks=()):
        result.append(dict(session_id=ride.session_id,
                           kind=kind, start_s=start, end_s=end, leaders=sorted(set(leaders)),
                           responders=sorted(followers), attack_ids=sorted(attacks)))

    for segment in ride.sections:
        leaders = [p.source_id for p in ride.pulls] if segment.kind == "rotation" else []
        add(segment.kind, segment.start_s, segment.end_s, leaders)
    if ride.moves:
        start = min(m.start_s for m in ride.moves)
        first = [m.source_id for m in ride.moves if m.start_s == start]
        later = [m.source_id for m in ride.moves if m.start_s > start]
        add(ride.scenario.move, start, max(m.end_s for m in ride.moves), first, later, first)
    result.sort(key=lambda e: e["start_s"])
    for n, event in enumerate(result, 1):
        event["episode_id"] = n
    return result


def _drift(rng, spacing, amplitude):
    """Smooth interpolation of independent random knots, one draw per knot."""
    left = rng.uniform(-amplitude, amplitude)
    while True:
        right = rng.uniform(-amplitude, amplitude)
        for step in range(spacing):
            x = step / spacing
            yield left + (right - left) * x * x * (3 - 2 * x)
        left = right


def _terrain(section, second, lag):
    """Shared load (W), cadence offset and coasting. Delay the exit, never the clock."""
    if section is None or section.kind == "rotation":
        return 0, 0, False
    t = second - section.start_s
    left = section.end_s - second
    if section.kind == "coast":
        return 0, 0, True
    if section.kind == "climb":
        grade = min(1., max(0., (t - lag + 1) / 9), (left + 2) / 7)
        return (108 + 17 * math.sin(t / 5)) * grade, -12 * grade, False
    if section.kind == "corner":
        exit_s = t - 4 - lag
        if exit_s < 0:
            return 0, 0, True
        return 176 * math.exp(-exit_s / 7), 16 * math.exp(-exit_s / 9), False
    if section.kind == "sprint":
        return 280 - 7 * t, 23 - .5 * t, False
    if section.kind != "group":
        raise ValueError(f"unknown section: {section.kind}")
    wave = min(1., max(0., (t - lag + 1) / 3), (left + 1) / 5)
    return 129 * wave, 10 * wave, False


def latent(ride):
    """Yield all riders' physical values before packet sampling, including lost seconds."""
    coast_start = next((s.start_s for s in ride.sections if s.kind == "coast"), None)
    wind = _drift(ride.rng("wind"), 11, 18)
    jitter = {i: _drift(ride.rng(f"drift/{i}"), 5, ride.noise_w * 1.7) for i in ride.riders}
    noise = {i: ride.rng(f"noise/{i}") for i in ride.riders}
    for second in range(1, ride.seconds + 1):
        section = next((s for s in ride.sections if s.start_s <= second <= s.end_s), None)
        pull = next((p for p in ride.pulls if p.start_s <= second <= p.end_s), None)
        shared = next(wind)
        values = {}
        for i, r in ride.riders.items():
            load, cadence, coast = _terrain(section, second, r.lag_s)
            w = (r.cruise_w + shared + next(jitter[i]) + load * r.load
                 + noise[i].uniform(-ride.noise_w, ride.noise_w))
            c = r.rpm + cadence + 3 * math.sin(second / 9 + r.phase) + noise[i].uniform(-2, 2)
            if coast_start and 1 <= coast_start - second <= 6:
                downhill = (7 - (coast_start - second)) / 6
                w *= 1 - .75 * downhill
                c += 12 * downhill
            if pull and pull.source_id == i:
                w += pull.watts * (.83 if second == pull.start_s else 1.)
                c += pull.rpm
            for move in ride.moves:
                if move.source_id == i and move.start_s <= second <= move.end_s:
                    t = second - move.start_s
                    factor = .98 + .24 * math.exp(-t / 2) - .22 * t / (move.end_s - move.start_s)
                    w += move.watts * factor
                    c += move.rpm * factor
            values[i] = (0, 0) if coast else (round(w), round(c))
        yield second, values


class _Receiver:
    """A two-packet receiver. Cached values survive empty buckets, never their counts."""

    def __init__(self, ride, sid):
        self.sid = sid
        self.loss = ride.rng(f"loss/{sid}")
        self.meter = ride.rng(f"meter/{sid}")
        self.reset()

    def reset(self):
        self.last = [None, None]
        self.ages = [255] * 4

    def bucket(self, second, values, rate, active, log):
        masks = {f.kind for f in active if f.source_id in (None, self.sid)}
        self.ages = [min(255, age + 10) for age in self.ages]
        sums = [0, 0, 0]
        counts = [0, 0, 0]
        lost = []
        for packet, age in ((1, 6), (2, 1)):
            # Consume the same draws for coast, missing sensors and lost packets.
            dw, dc = self.meter.randint(-5, 5), self.meter.randint(-2, 2)
            signal = self.meter.randint(-79, -36)
            if self.loss.random() < rate or "drop" in masks:
                lost.append(packet)
                continue
            self.ages[0] = age
            watts, rpm = values
            samples = [watts + dw if watts else 0, rpm + dc if rpm else 0, signal]
            for channel, sample in enumerate(samples):
                if channel == 1 and "missing_cadence" in masks:
                    continue
                sums[channel] += sample
                counts[channel] += 1
                self.ages[channel + 1] = age
                if channel < 2:
                    self.last[channel] = sample
        if lost:
            log.append(dict(second=second, source_id=self.sid, kind="drop", packets=lost))
        if counts[0] and not counts[1]:
            log.append(dict(second=second, source_id=self.sid, kind="missing_cadence"))
        return dict(source_id=self.sid, role="peer", visible=True, power_w=self.last[0],
                    cadence_rpm=self.last[1], ages=self.ages.copy(), sums=sums, counts=counts)


def frames(ride):
    """Yield (observation row, actual fault records) without reading any labels."""
    receivers = [_Receiver(ride, i) for i in ride.riders if i != ME]
    skipped = 0
    restore = False
    states = {"pause": "paused", "reconnect": "disconnected", "gap": "gap"}
    for second, values in latent(ride):
        seq = (ride.seq_start + second - 1) % 65536
        active = [f for f in ride.faults if f.start_s <= second <= f.end_s]
        link = next((f.kind for f in active if f.kind in states), None)
        log = []
        if second > 1 and seq == 0:
            log.append(dict(second=second, kind="wrap"))
        if link:
            log.append(dict(second=second, kind=link))
            restore |= link == "reconnect"
        elif restore:
            log.append(dict(second=second, kind="link_restored"))
            restore = False

        ok = link is None
        tick = second * 1000
        numbered = ok or link == "pause"
        native = None
        if numbered:
            w, c = values[ME]
            no_cadence = any(f.kind == "missing_cadence" and f.source_id is None for f in active)
            native = dict(edge_ms=tick, timer_state="running" if ok else "paused",
                          power_w=w if ok else None,
                          cadence_rpm=c if ok and not no_cadence else None)
        sources = []
        for receiver in receivers:
            row = receiver.bucket(second, values[receiver.sid], ride.drop_rate, active,
                                  log if ok else [])
            if ok:
                sources.append(row)
            else:
                receiver.reset()
        obs = dict(session_id=ride.session_id, mode="demo", edge_tick_ms=tick,
                   seq=seq if numbered else None, seq_gap=skipped if numbered else 1,
                   state=states.get(link, "ok"), complete=ok, aligned=ok, scan_ok=ok,
                   truncated=False, self_binding="confirmed" if ok or link == "gap" else "unknown",
                   self=native, sources=sources)
        skipped = 0 if numbered else skipped + 1
        yield dict(second=second, observation=obs), log


def _manifest(ride, faults):
    config = dict(scenario=ride.scenario.name, peers=len(ride.riders) - 1,
                  seconds=ride.seconds, public=False, seq_start=ride.seq_start,
                  drop_rate=ride.drop_rate, faults=[asdict(f) for f in ride.faults],
                  session_id=ride.session_id, variant="positive" if ride.moves else "negative",
                  noise_w=ride.noise_w, riders={str(i): asdict(r) for i, r in ride.riders.items()},
                  sections=[asdict(s) for s in ride.sections], pulls=[asdict(p) for p in ride.pulls],
                  moves=[asdict(m) for m in ride.moves])
    return dict(format_version=1, seed=ride.seed, config=config, faults=faults)


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _directory(ride):
    return f"ride-{ride.session_id:05d}"


def write_suite(seed, out, pair=None):
    plans = list(rides(seed, pair))
    root = Path(out)
    root.mkdir(parents=True, exist_ok=False)
    for ride in sorted(plans, key=_directory):
        directory = root / _directory(ride)
        directory.mkdir()
        faults = []
        with (directory / FILES[0]).open("x", encoding="utf-8", newline="\n") as obs:
            for row, log in frames(ride):
                obs.write(_json(row) + "\n")
                faults.extend(log)
        with (directory / FILES[1]).open("x", encoding="utf-8", newline="\n") as truth:
            for event in labels(ride):
                truth.write(_json(event) + "\n")
        with (directory / FILES[2]).open("x", encoding="utf-8", newline="\n") as manifest:
            manifest.write(_json(_manifest(ride, faults)) + "\n")
    return len(plans)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _unique(items):
    obj = dict(items)
    _require(len(obj) == len(items), "duplicate JSON key")
    return obj


def _parse(text, where):
    try:
        obj = json.loads(text, object_pairs_hook=_unique)
        _require(type(obj) is dict, "expected an object")
        return obj
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from exc


def _match(actual, expected, where):
    """Compare typed fields, ignoring JSON whitespace and dictionary order."""
    _require(type(actual) is type(expected), f"{where}: wrong type")
    if isinstance(expected, dict):
        if actual.keys() != expected.keys():
            raise ValueError(f"{where}: unexpected or missing keys {actual.keys() ^ expected.keys()}")
        for key, value in expected.items():
            _match(actual[key], value, f"{where}.{key}")
    elif isinstance(expected, list):
        _require(len(actual) == len(expected), f"{where}: wrong length")
        for i, value in enumerate(expected):
            _match(actual[i], value, f"{where}[{i}]")
    else:
        _require(actual == expected, f"{where}: value differs from plan")


def _check_observation(row, where):
    # Explicit allowlists keep blind data clean even if generation changes.
    obs = row["observation"]
    _require(row.keys() == {"second", "observation"}, f"{where}: outer fields")
    _require(obs.keys() == {"session_id", "mode", "edge_tick_ms", "seq", "seq_gap", "state",
                            "complete", "aligned", "scan_ok", "truncated", "self_binding",
                            "self", "sources"}, f"{where}: observation fields")
    if obs["self"] is not None:
        _require(obs["self"].keys() == {"edge_ms", "timer_state", "power_w", "cadence_rpm"},
                 f"{where}: self fields")
    ids = [p["source_id"] for p in obs["sources"]]
    _require(ids == sorted(set(ids)) and ME not in ids, f"{where}: invalid peers")
    for p in obs["sources"]:
        _require(p.keys() == {"source_id", "role", "visible", "power_w", "cadence_rpm",
                              "ages", "sums", "counts"}, f"{where}: peer fields")
        _require(len(p["ages"]) == 4 and all(0 <= a <= 255 for a in p["ages"]),
                 f"{where}: invalid ages")
        limits = [(0, 65534), (0, 254), (-128, 127)]
        for count, total, (low, high) in zip(p["counts"], p["sums"], limits, strict=True):
            _require(0 <= count <= 2 and low * count <= total <= high * count,
                     f"{where}: inconsistent sums/counts")


def _check_lines(path, expected):
    with path.open(encoding="utf-8") as stream:
        for n, record in enumerate(expected, 1):
            where = f"{path}:{n}"
            line = stream.readline()
            _require(line, f"{where}: missing record")
            actual = _parse(line, where)
            _match(actual, record, where)
            if path.name == FILES[0]:
                _check_observation(actual, where)
        _require(not stream.readline(), f"{path}: extra record")


def _check_contract(ride):
    """Check invariants independently of replay equality."""
    peers = set(ride.riders) - {ME}
    for e in labels(ride):
        _require(1 <= e["start_s"] <= e["end_s"] <= ride.seconds, "bad label interval")
        for key in ("leaders", "responders", "attack_ids"):
            ids = e[key]
            _require(ids == sorted(set(ids)) and set(ids) <= peers, f"bad {key}")
        attacks = e["attack_ids"]
        _require(not set(e["responders"]).intersection(e["leaders"]), "role collision")
        if e["kind"] in ("solo", "response", "joint"):
            _require(attacks and attacks == e["leaders"], "bad initiator set")
            _require((len(attacks) > 1) == (e["kind"] == "joint"), "bad joint size")
            _require(bool(e["responders"]) == (e["kind"] == "response"), "bad followers")
        else:
            _require(not attacks and not e["responders"], "background has attack")
    if ride.pulls and ride.moves:
        start = ride.moves[0].start_s
        _require(any(p.start_s < start <= p.end_s and p.source_id == ride.moves[0].source_id
                     for p in ride.pulls), "initiator is not pulling")
        _require(ride.moves[0].end_s <= ride.pulls[-1].end_s, "attack outside relay")


def _check_run(directory, ride):
    _require({p.name for p in directory.iterdir()} == set(FILES), f"{directory}: wrong file set")
    _check_contract(ride)
    faults = []

    def observations():
        for row, log in frames(ride):
            faults.extend(log)
            yield row

    _check_lines(directory / FILES[0], observations())
    _check_lines(directory / FILES[1], labels(ride))
    path = directory / FILES[2]
    _match(_parse(path.read_text(encoding="utf-8"), path), _manifest(ride, faults), str(path))


def validate(path, pair=None):
    """Verify a suite or one ride against its declared seed. Raise ValueError on mismatch."""
    root = Path(path)
    single = (root / FILES[2]).is_file()
    dirs = [root] if single else sorted(root.iterdir())
    _require(dirs and all(p.is_dir() for p in dirs), f"{root}: expected ride directories")
    manifest = dirs[0] / FILES[2]
    head = _parse(manifest.read_text(encoding="utf-8"), manifest)
    plans = list(rides(head.get("seed"), pair))
    if single:
        config = head.get("config")
        _require(isinstance(config, dict), "invalid config")
        plans = [r for r in plans if r.session_id == config.get("session_id")]
        _require(len(plans) == 1, "unknown session_id")
        _check_run(root, plans[0])
    else:
        _require({p.name for p in dirs} == {_directory(r) for r in plans},
                 f"{root}: wrong suite membership (use --pair for a sample)")
        for ride in plans:
            _check_run(root / _directory(ride), ride)
    return len(plans)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--seed", type=int, help="generate a suite with this unsigned 32-bit seed")
    action.add_argument("--check", type=Path, help="validate a generated suite or one ride")
    parser.add_argument("--out", type=Path, help="new output directory")
    parser.add_argument("--pair", choices=[s.name for s in SCENARIOS], help="select one matched pair")
    args = parser.parse_args(argv)
    try:
        if args.check is not None:
            if args.out is not None:
                parser.error("--out cannot be used with --check")
            print(f"verified {validate(args.check, args.pair)} rides")
        else:
            if args.out is None:
                parser.error("--seed requires --out")
            print(f"wrote {write_suite(args.seed, args.out, args.pair)} rides")
    except FileExistsError as exc:
        parser.error(f"refusing to overwrite: {exc.filename}")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
