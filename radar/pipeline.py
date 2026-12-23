"""Offline joint replay. Use --alerts to show unified rider alerts."""
import argparse
import json
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path

from .attack import Detector
from .attack_v2 import DetectorV2
from .group_attack import GroupDetector
from .rider_profile import RiderProfiler
from .ride_sim import DURATION, generate



class Pipeline:
    """One instance per ride. Feed each closed observation exactly once."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.v1 = Detector()
        self.v2 = DetectorV2()
        self.group = GroupDetector()
        self.profile = RiderProfiler()

    def update(self, obs):
        return dict(v1=self.v1.update(obs), individual=self.v2.update(obs),
                    group=self.group.update(obs), changes=self.profile.update(obs),
                    profiles=self.profile.snapshot())


def analyze_rows(rows):
    """Yield a detached snapshot per second, even when the producer reuses its buffers."""
    pipe = Pipeline()
    for second, row in enumerate(rows, 1):
        if row["second"] != second:
            raise ValueError(f"Expected second {second}; provide explicit gap rows")
        obs = row["observation"]
        if obs.get("mode") not in ("demo", None):
            raise ValueError("Only DEMO traces supported")
        yield dict(second=second, observation=deepcopy(obs), signals=pipe.update(obs))


def alert_rows(rows):
    """Apply the evaluator's session, gap and duplicate rules to the same stream."""
    from itertools import tee
    from .evaluate import _replay
    from .decision import DecisionEngine
    from .rotation import RotationDetector

    # Keep only the current input. The evaluator emits one frame per scheduled row.
    inputs, originals = tee(rows)
    frames = _replay(inputs, DecisionEngine, RotationDetector, Pipeline)
    for frame, original in zip(frames, originals, strict=True):
        yield dict(second=frame.second, observation=deepcopy(original["observation"]), signals=frame.signals,
                   rotation=frame.rotation, alerts=frame.alerts)


def observations(path):
    with path.open(encoding="utf-8-sig") as stream:
        yield from map(json.loads, stream)


def main():
    from .replay import replay, attack_demo
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--scenario", choices=DURATION)
    src.add_argument("--read", type=Path, help="Verify and replay original wire JSONL")
    src.add_argument("--observations", type=Path, help="Simulator observation JSONL")
    src.add_argument("--attack-demo", action="store_true")
    parser.add_argument("--peers", type=int)
    parser.add_argument("--alerts", action="store_true",
                        help="Print unified alerts and export decisions with evidence")
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--jsonl", type=Path, help="New file for per-second evidence")
    args = parser.parse_args()
    config = {k: v for k, v in vars(args).items() if k in ("peers", "seconds") and v is not None}
    if args.scenario:
        rows, _ = generate(dict(config, scenario=args.scenario), 42 if args.seed is None else args.seed)
    elif config or args.seed is not None:
        parser.error("Simulation parameters require --scenario")
    elif args.read:
        rows = replay(args.read)
    elif args.observations:
        rows = observations(args.observations)
    else:
        rows = attack_demo()
    totals = dict.fromkeys(("v1", "individual", "group", "changes"), 0)
    if args.alerts:
        totals = {"alerts": 0}
    count = 0
    with args.jsonl.open("x", encoding="utf-8") if args.jsonl else nullcontext() as out:
        for row in (alert_rows(rows) if args.alerts else analyze_rows(rows)):
            count += 1
            channels = row if args.alerts else row["signals"]
            for name in totals:
                for event in channels[name]:
                    totals[name] += 1
                    print(count, name, json.dumps(event, allow_nan=False))
            if out:
                print(json.dumps(row, allow_nan=False, ensure_ascii=False), file=out)
    if not count:
        raise ValueError("Empty replay")
    print("DEMO", count, totals)


if __name__ == "__main__":
    main()
