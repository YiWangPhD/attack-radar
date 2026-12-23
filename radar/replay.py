"""Deterministic 1 Hz simulation. No hardware, files or network on import."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from .board import Board, Key, Packet
from .wire import Status
from .edge import Edge, SelfSample
from .analysis import analyze
from .attack import Detector
from .presentation import LABELS, line

FIXTURE = Path(__file__).resolve().parents[1] / "tests/fixtures/rides.json"


def key(i):
    return Key(1000+i, 11, 1)


def inputs(n, sec, action, event, start):
    # Devices 2 and 3 take turns in the two-source ride.
    for i in range(1, n+1):
        if i == n and action == "quiet":
            continue
        k = key(3 if n == 2 and i == 2 and action == "replace" else i)
        w, rpm, dbm = 175 + (7*i+sec) % 55, 80+i % 10, -40-i
        t = start + 850 + i
        if i == 2 and action in ("cruise", "surge"):
            w, rpm = (200, 80) if action == "cruise" else (400, 96)
        if i == n and action in ("information", "no_measurement"):
            if action == "information":
                yield Packet(k, t, 80, rssi_dbm=dbm)
            continue
        if i == n and action == "zero":
            w = rpm = 0
        if i == n and action == "invalid_cadence":
            rpm = 255
        yield Packet(k, t, 16, event, w, rpm, dbm)
        if action in ("repeat_measurement", "late"):
            e = event if action == "repeat_measurement" else (event-1) % 256
            yield Packet(k, t+50, 16, e, w, rpm, dbm-1)
    if action == "unconfirmed":
        yield Packet(key(99), start+950, 16, event, 999, 99, -1)


def attack_demo():
    """A clean 60 s baseline, 10 s effort and 20 s recovery."""
    spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
    spec.update(seconds=90, events={str(s): "surge" if 61 <= s <= 70 else "cruise"
                                    for s in range(1, 91)})
    return run(2, spec, attack=True)


def run(n, spec=None, *, attack=False):
    detector = Detector() if attack else None
    if spec is None:
        spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if n not in spec["profiles"]:
        raise ValueError("Unsupported demo profile")
    # The self binding is known even in a room with zero visible sources.
    roster = {key(1): "self", **{key(i): "peer" for i in range(2, n+1)}}
    if n == 2:
        roster[key(3)] = "peer"
    session = spec["start_session"]
    edge = Edge(0x01020304)
    for sec in range(1, spec["seconds"]+1):
        action = spec["events"].get(str(sec), "normal")
        if sec == 1 or action == "reboot":
            if sec > 1:
                session += 1
            status = Status(session, scope=int(n >= 2))
            board = Board(status, roster, seq=spec["start_seq"] if sec == 1 else 0)
            edge.connect(status.encode())
        offline, paused = action == "disconnect", action == "paused"
        if offline:
            edge.disconnect()
        elif edge.status is None:
            edge.connect(status.encode())
        t = sec*1000 + spec["edge_offset_ms"]
        sample = SelfSample(t, "paused" if paused else "running",
                            0 if paused else 8.5, None if action == "no_hr" else 145,
                            0 if paused else 175+(7+sec) % 55, 0 if paused else 81)
        edge.sample(sample, spec["zones"])
        event = (spec["start_event"]+sec-1) % 256
        data = inputs(n, sec, action, event, board.start)
        snap = board.tick(data, healthy=action != "scan_stopped", paused=paused,
                          disconnected=offline)
        packets = [] if offline else snap.packets(status)
        if action == "reverse":
            packets.reverse()
        elif action == "retransmit":
            packets = [p for p in packets for _ in range(2)]
        elif action == "drop":
            packets.pop()
        now = t + (650 if action == "queue" else 15)
        obs = edge.tick(now, packets)
        events = detector.update(obs) if detector else analyze(edge.history)
        yield dict(second=sec, action=action, observation=obs, events=events,
                   native=vars(sample), zones=spec["zones"], arrival=now, profile=n,
                   status=None if offline else status.encode().hex(),
                   notifications=[p.hex() for p in packets])


def replay(path, *, attack=False):
    """Reconstruct observations independently from recorded synthetic inputs."""
    edge = Edge(0x01020304)
    detector = Detector() if attack else None
    with path.open(encoding="utf-8") as stream:
        for expected, raw in enumerate(stream, 1):
            item = json.loads(raw)
            if item["second"] != expected:
                raise ValueError(f"Missing or reordered tick {expected}")
            if item["status"] is None:
                edge.disconnect()
            else:
                data = bytes.fromhex(item["status"])
                status = Status.read(data)
                if not status.demo:
                    raise ValueError("Only DEMO traces supported")
                if status != edge.status:
                    edge.connect(data)
                    if detector:
                        detector.reset()
            edge.sample(SelfSample(**item["native"]), item["zones"])
            obs = edge.tick(item["arrival"], map(bytes.fromhex, item["notifications"]))
            if json.loads(json.dumps(obs)) != item["observation"]:
                raise ValueError(f"Observation mismatch at second {expected}")
            events = detector.update(obs) if detector else analyze(edge.history)
            yield {**item, "observation": obs, "events": events}


def viewer(output):
    """Embed only built-in synthetic values. Never import HTML from a trace."""
    template = (FIXTURE.parents[2]/"tools/replay-view.html").read_text(encoding="utf-8")
    data = {n: [[x["action"], len(x["notifications"]), x["observation"]] for x in run(n)]
            for n in (0, 1, 2, 20)}
    with output.open("x", encoding="utf-8") as stream:
        stream.write(template.replace("__DEMO_DATA__", json.dumps(data, separators=(",", ":"))))


def main():
    if sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sources", type=int, choices=(0, 1, 2, 20), default=2)
    group.add_argument("--read", type=Path, help="Rebuild and verify an exported JSONL")
    group.add_argument("--viewer", type=Path, help="New offline HTML for all four profiles")
    group.add_argument("--attack-demo", action="store_true", help="Run a two-source surge example")
    parser.add_argument("--attack", action="store_true", help="Compute experimental peer surge events")
    parser.add_argument("--lang", choices=LABELS, default="zh")
    parser.add_argument("--jsonl", type=Path, help="New file for synthetic observations and wire bytes")
    parser.add_argument("--all", action="store_true", help="Show every second")
    args = parser.parse_args()
    if args.viewer:
        if args.jsonl or args.attack:
            parser.error("Use --viewer separately from --jsonl and --attack")
        viewer(args.viewer)
        return
    labels = LABELS[args.lang]
    if args.attack_demo:
        rows = attack_demo()
    elif args.read:
        rows = replay(args.read, attack=args.attack)
    else:
        rows = run(args.sources, attack=args.attack)
    counts = Counter()
    stream = args.jsonl.open("x", encoding="utf-8") if args.jsonl else None
    try:
        previous = None
        for row in rows:
            if previous is None:
                print("DEMO", row["profile"], " | ".join(labels[:5]), labels[5]+"("+labels[7]+")",
                      labels[6]+"("+labels[8]+")")
            obs = row["observation"]
            counts[obs["state"]] += 1
            signature = obs["state"], obs["visible_ids"], obs["power_valid_count"]
            if args.all or signature != previous or row["action"] != "normal":
                print(f"{row['second']:3}", line(obs, args.lang), row["action"])
            previous = signature
            for event in row["events"]:
                print(row["second"], json.dumps(event, allow_nan=False))
            if stream:
                print(json.dumps(row, separators=(",", ":")), file=stream)
    finally:
        if stream:
            stream.close()
    if not counts:
        raise ValueError("Empty replay")
    print("DEMO", dict(counts))


if __name__ == "__main__":
    main()
