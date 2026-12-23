"""Offline, source-level Attack Radar regression and blind-trace evaluation."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import math
import platform
import shutil
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from heapq import heappop, heappush
from io import BufferedReader, RawIOBase, TextIOWrapper
from pathlib import Path
from statistics import median

from .attack_v2 import _bucket, _healthy, _visible_peers
from .pipeline import Pipeline
from .ride_sim import DURATION, generate
from .rider_profile import _gap_cursor

VERSION = "1.0.0"
GROUP_TYPES = ("solo", "joint", "group", "response", "uncertain")
ALERT_TYPES = ("hint", "solo", "joint", "group", "response", "cancel")
STATES = ("unknown", "none", "possible", "likely")


def ratio(n, d):
    return n / d if d else None


def delays(samples):
    values = sorted(samples)
    n = len(values)
    return dict(n=n, median_s=median(values) if n else None,
                p95_s=values[math.ceil(.95 * n) - 1] if n else None)


def _session(value):
    if type(value) is int or (isinstance(value, str) and value):
        return value
    raise ValueError("invalid session_id")


def _ids(values):
    if (not isinstance(values, list)
            or any(type(i) is not int or not 1 <= i <= 254 for i in values)
            or len(set(values)) != len(values)):
        raise ValueError("expected unique peer IDs in 1..254")
    return sorted(values)


@dataclass(frozen=True)
class Window:
    index: int
    session_id: int | str
    start_s: int
    end_s: int
    kind: str
    attack_ids: list
    responders: list
    leaders: list

    @classmethod
    def parse(cls, index, label):
        start, end = label["start_s"], label["end_s"]
        if type(start) is not int or type(end) is not int or not 1 <= start <= end:
            raise ValueError(f"invalid interval in label {index}")
        kind = label.get("kind", "unspecified")
        if not isinstance(kind, str):
            raise ValueError("invalid kind")
        return cls(index, _session(label["session_id"]), start, end, kind,
                   _ids(label["attack_ids"]), _ids(label.get("responders", [])),
                   _ids(label.get("leaders", [])))

    def context(self):
        return dict(label_index=self.index, session_id=self.session_id,
                    start_s=self.start_s, end_s=self.end_s, kind=self.kind)


@dataclass(frozen=True)
class Prediction:
    second: int
    session_id: int | str
    source_id: int
    kind: str
    event_id: int | str | None = None
    context_ok: bool = True
    context: str = "other"


def match(labels, predictions):
    """Match one ride, model and level. Earliest deadline wins overlapping ties."""
    waiting = defaultdict(list)
    targets = {}
    for label in labels:
        for source in label.attack_ids:
            targets[label.index, source] = label
            waiting[label.session_id, source].append(label)
    for queue in waiting.values():
        queue.sort(key=lambda w: w.start_s, reverse=True)

    active = defaultdict(list)
    hits, extras = {}, []
    for event in sorted(predictions, key=lambda e: e.second):
        key = event.session_id, event.source_id
        queue, eligible = waiting[key], active[key]
        while queue and queue[-1].start_s <= event.second:
            window = queue.pop()
            heappush(eligible, (window.end_s, window.start_s, window.index))
        while eligible and eligible[0][0] < event.second:
            heappop(eligible)
        if eligible and event.context_ok:
            index = heappop(eligible)[2]
            hits[index, event.source_id] = event
        else:
            extras.append(event)
    return targets, hits, extras


def _reset(module, factory):
    if hasattr(module, "reset"):
        module.reset()
        return module
    return factory()


def _rotation(value, obs):
    state, score = value["state"], value["score"]
    if state not in STATES or (state == "unknown" and score is not None) or (
            state != "unknown" and (type(score) not in (float, int) or not 0 <= score <= 1)):
        raise ValueError("invalid rotation state/score")
    sources = _ids(value["source_ids"])
    if any(s.get("role") == "self" and s.get("source_id") in sources
           for s in obs.get("sources", []) if isinstance(s, dict)):
        raise ValueError("rotation includes self")
    return value


@dataclass
class Frame:
    second: int
    session: int | str | None
    healthy: bool
    peers: dict = field(default_factory=dict)
    signals: dict | None = None
    rotation: dict | None = None
    alerts: list = field(default_factory=list)
    cold: Counter = field(default_factory=Counter)
    valid: set = field(default_factory=set)

    def measure(self, pipe):
        """Count only usable power buckets in the warmup denominator."""
        self.valid = {i for i, src in self.peers.items() if _bucket(src, 0) is not None}
        for source in self.valid:
            self.cold["cold_v1"] += pipe.v1.features(source) is None
            self.cold["cold_v2"] += pipe.v2.features(source) is None
            # No public hint readiness snapshot. Read actual retained slots
            # so short gaps and history resets match the running detector.
            cfg = pipe.v2._cfg
            peer = pipe.v2._peers.get(source)
            slots = len(peer.samples) if peer else 0
            self.cold["cold_v2_hint"] += slots < cfg.baseline_s + cfg.hint_s


def _replay(rows, decision_factory, rotation_factory, pipeline_factory):
    """Only this layer calls the online modules. It has no access to the truth."""
    pipe = pipeline_factory()
    rotation = rotation_factory() if rotation_factory else None
    decision = decision_factory() if decision_factory else None
    session = last_seq = None
    disconnected = False
    for second, row in enumerate(rows, 1):
        if type(row["second"]) is not int or row["second"] != second:
            raise ValueError(f"expected second {second}, provide explicit gap rows")
        obs = row["observation"]
        if not isinstance(obs, dict) or obs.get("mode") not in ("demo", None):
            raise ValueError("expected a DEMO observation")
        state = obs["state"]
        current = obs.get("session_id")
        if current is not None:
            _session(current)
        if state == "ok" and (current is None or obs.get("mode") != "demo"):
            raise ValueError("healthy rows require session_id and mode=demo")
        if ((session is not None and current is not None and session != current)
                or (disconnected and state != "disconnected")):
            pipe = _reset(pipe, pipeline_factory)
            if rotation is not None:
                rotation = _reset(rotation, rotation_factory)
            if decision is not None:
                decision = _reset(decision, decision_factory)
            last_seq = None
        disconnected = state == "disconnected"
        if current is not None:
            session = current

        healthy = _healthy(obs)
        seq = obs.get("seq")
        if state == "gap":
            deliver, last_seq = _gap_cursor(obs, last_seq)
        elif healthy:
            deliver = last_seq is None or 1 <= (seq - last_seq) % 65536 <= 32767
            if deliver:
                last_seq = seq
        else:
            deliver = True
            last_seq = None
        if not deliver:
            # Count the scheduled second, never advance any module twice.
            yield Frame(second, session, False)
            continue
        signals = pipe.update(obs)
        rot = (_rotation(rotation.update(obs, signals), obs) if rotation is not None
               else dict(state="unknown", source_ids=[], score=None, reasons=[]))
        alerts = decision.update(obs, signals, rot) if decision is not None else []
        if not isinstance(alerts, list) or len(alerts) > 1:
            raise ValueError("decision must return [] or one alert")
        peers = _visible_peers(obs["sources"]) if healthy else {}
        frame = Frame(second, session, healthy, peers, signals, rot, alerts)
        frame.measure(pipe)
        yield frame


@dataclass
class Score:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    latency: list = field(default_factory=list)
    fp_context: Counter = field(default_factory=Counter)

    def merge(self, other):
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn
        self.latency.extend(other.latency)
        self.fp_context.update(other.fp_context)

    def summary(self, seconds):
        return dict(tp=self.tp, fp=self.fp, fn=self.fn, targets=self.tp + self.fn,
                    predictions=self.tp + self.fp, precision=ratio(self.tp, self.tp + self.fp),
                    recall=ratio(self.tp, self.tp + self.fn),
                    fp_per_ride_hour=ratio(self.fp * 3600, seconds), delay=delays(self.latency),
                    fp_context={k: self.fp_context[k] for k in
                                ("duplicate", "wrong_session", "responder", "group", "other")})


class Totals:
    """Merge counts and raw delay samples, never ratios or ride percentiles."""

    def __init__(self, decision=False, rotation=False):
        self.models = ["v1", "v2"] + (["decision"] if decision else [])
        self.rotation = rotation
        self.count = Counter()
        self.raw = Counter()
        self.states = Counter()
        self.rot_delays = []
        self.first = defaultdict(list)
        self.scores = defaultdict(Score)

    def merge(self, other):
        self.count.update(other.count)
        self.raw.update(other.raw)
        self.states.update(other.states)
        self.rot_delays.extend(other.rot_delays)
        for k, samples in other.first.items():
            self.first[k].extend(samples)
        for k, score in other.scores.items():
            self.scores[k].merge(score)

    def raw_summary(self):
        result = {k: self.raw[k] for k in ("v1_attack", "v2_inside", "v2_other", "v2_hint")}
        result["group"] = {k: self.raw["group_" + k] for k in GROUP_TYPES}
        if "decision" in self.models:
            result["decision"] = {k: self.raw["decision_" + k] for k in ALERT_TYPES}
        return result

    def summary(self):
        c = self.count
        seconds, planned, valid = c["seconds"], c["planned"], c["valid"]
        coverage = dict(frame_unavailable_s=c["bad"], ignored_seq_s=c["ignored"],
                        frame_unavailable_fraction=ratio(c["bad"], seconds),
                        planned_peer_s=planned, frame_unavailable_peer_s=c["bad_peer"],
                        missing_power_peer_s=planned - c["bad_peer"] - valid,
                        valid_power_peer_s=valid)
        for key in ("v1", "v2", "v2_hint"):
            cold = c["cold_" + key]
            coverage[key] = dict(cold_peer_s=cold, ready_peer_s=valid - cold,
                                 cold_fraction=ratio(cold, planned),
                                 cold_fraction_of_valid=ratio(cold, valid))
        metrics = {}
        for model in self.models:
            metrics[model] = {}
            for subset in ("all", "observable"):
                item = dict(formal=self.scores[model, subset, "formal"].summary(seconds),
                            first_delay=delays(self.first[model, subset]))
                if model != "v1":
                    item["hint"] = self.scores[model, subset, "hint"].summary(seconds)
                metrics[model][subset] = item
        result = dict(rides=c["rides"], ride_seconds=seconds, ride_hours=seconds / 3600,
                      coverage=coverage, raw=self.raw_summary(), models=metrics)
        if self.rotation:
            n, outside, attack = c["intervals"], c["outside"], c["attack_s"]
            result["rotation"] = dict(
                intervals=n, detected=len(self.rot_delays), missed=n - len(self.rot_delays),
                recall=ratio(len(self.rot_delays), n), delay=delays(self.rot_delays),
                state_s={k: self.states[k] for k in STATES}, nonrotation_s=outside,
                false_likely_s=c["false_likely"], false_likely_fraction=ratio(c["false_likely"], outside),
                nonrotation_flagged_s=c["flagged"], flagged_fraction=ratio(c["flagged"], outside),
                nonrotation_intervals=c["negatives"], flagged_intervals=c["flagged_intervals"],
                flagged_interval_fraction=ratio(c["flagged_intervals"], c["negatives"]),
                nonrotation_attack_peer_s=attack, flagged_attack_peer_s=c["at_risk"],
                attack_risk_fraction=ratio(c["at_risk"], attack))
        return result


def _score(totals, labels, observed, predictions, emit):
    for model in totals.models:
        hits = {}
        levels = ("formal",) if model == "v1" else ("formal", "hint")
        for level in levels:
            targets, hits[level], extras = match(labels, predictions[model, level])
            for event in extras:
                emit(dict(model=model, level=level, result="FP", session_id=event.session_id,
                          source_id=event.source_id, second=event.second, prediction=event.kind,
                          event_id=event.event_id, context=event.context, label_index=None,
                          delay_s=None, first_delay_s=None))
            for subset in ("all", "observable"):
                score = totals.scores[model, subset, level]
                score.fp += len(extras)
                score.fp_context.update(event.context for event in extras)
        for key, label in targets.items():
            first = min((hits[level][key].second - label.start_s for level in levels
                         if key in hits[level]), default=None)
            for level in levels:
                event = hits[level].get(key)
                delay = event.second - label.start_s if event else None
                emit(dict(model=model, level=level, result="TP" if event else "FN",
                          **label.context(), source_id=key[1], observed_s=observed[key],
                          second=event.second if event else None, delay_s=delay,
                          observable=bool(observed[key]), first_delay_s=first,
                          prediction=event.kind if event else None,
                          event_id=event.event_id if event else None))
                for subset in ("all", "observable"):
                    if subset == "observable" and not observed[key]:
                        continue
                    score = totals.scores[model, subset, level]
                    if event:
                        score.tp += 1
                        score.latency.append(delay)
                    else:
                        score.fn += 1
            if first is not None:
                totals.first[model, "all"].append(first)
                if observed[key]:
                    totals.first[model, "observable"].append(first)


def _collect(totals, second, session, signals, alerts, active, predictions, emit):
    """Legacy counts are per output, independent of one-to-one consumption."""
    raw = totals.raw
    for event in signals["group"]:
        kind = event["type"]
        raw["group_" + kind] += 1
        emit(dict(model="group", level="evidence", kind=kind, second=second,
                  session_id=event["session_id"], leaders=list(event["leaders"]),
                  responders=list(event["responders"]), event_id=event["episode_id"]))
    for model, events in (("v1", signals["v1"]), ("v2", signals["individual"]),
                          ("decision", alerts)):
        for event in events:
            kind, sid = event["type"], _session(event["session_id"])
            ok = sid == session and event.get("mode", "demo") == "demo"
            if model == "decision":
                if kind not in ALERT_TYPES:
                    raise ValueError(f"invalid alert type {kind}")
                raw["decision_" + kind] += 1
                sources, eid = _ids(event["source_ids"]), event["alert_id"]
                if kind not in ("solo", "joint", "hint"):
                    emit(dict(model=model, level="other", second=second, session_id=sid,
                              kind=kind, event_id=eid, source_ids=sources))
                    continue
                if not sources:
                    raise ValueError("formal and hint alerts require source_ids")
            else:
                source = event["source_id"]
                sources, eid = [source], event.get("episode_id")
                if model == "v1":
                    raw["v1_attack"] += 1
                elif kind == "attack_hint":
                    raw["v2_hint"] += 1
                else:
                    inside = ok and any(source in w.attack_ids for w in active)
                    raw["v2_inside" if inside else "v2_other"] += 1
            level = "hint" if kind in ("hint", "attack_hint") else "formal"
            for source in sources:
                if not ok:
                    context = "wrong_session"
                elif any(source in w.attack_ids for w in active):
                    context = "duplicate"  # Only used if no compatible target remains.
                elif any(source in w.responders for w in active):
                    context = "responder"
                elif any(w.kind == "group" for w in active):
                    context = "group"
                else:
                    context = "other"
                predictions[model, level].append(
                    Prediction(second, sid, source, kind, eid, ok, context))


def _rotation_tick(totals, second, active, rot, detections, risks):
    state = rot["state"] if rot else "unknown"
    totals.states[state] += 1
    windows = [w for w in active if w.kind == "rotation"]
    if windows:
        if state == "likely":
            for window in windows:
                detections.setdefault(window.index, second)
        return
    flagged = set(rot["source_ids"]) if rot else set()
    attacks = {i for w in active for i in w.attack_ids}
    for w in active:
        record = risks[w.index]
        record["seconds"] += 1
        record["flagged_s"] += bool(flagged)
        record["attack_risk_s"] += bool(flagged.intersection(w.attack_ids))
    totals.count.update(outside=1, false_likely=int(state == "likely"),
                        flagged=int(bool(flagged)), attack_s=len(attacks),
                        at_risk=len(attacks & flagged))


def evaluate_ride(rows, labels, *, decision_factory=None, rotation_factory=None,
                  pipeline_factory=Pipeline, emit=lambda record: None, roster=()):
    """Replay one ride, returning mergeable totals. emit receives detached records."""
    totals = Totals(decision_factory is not None, rotation_factory is not None)
    c = totals.count
    c["rides"] = 1
    windows = [Window.parse(i, lab) for i, lab in enumerate(labels, 1)]
    pending = sorted(windows, key=lambda w: w.start_s, reverse=True)
    active = []
    observed = Counter()
    predictions = defaultdict(list)
    detections = {}
    risks = defaultdict(Counter)
    sessions, bad = Counter(), Counter()
    rosters = defaultdict(lambda: set(roster))
    for w in windows:
        rosters[w.session_id].update(w.attack_ids, w.leaders, w.responders)

    stream = _replay(rows, decision_factory, rotation_factory, pipeline_factory)
    for frame in stream:
        second, sid = frame.second, frame.session
        c["seconds"] += 1
        sessions[sid] += 1
        if not frame.healthy:
            c["bad"] += 1
            bad[sid] += 1
        if frame.signals is None:
            c["ignored"] += 1
        rosters[sid].update(frame.peers)
        c["valid"] += len(frame.valid)
        c.update(frame.cold)
        while pending and pending[-1].start_s <= second:
            active.append(pending.pop())
        active = [w for w in active if w.end_s >= second]
        current = [w for w in active if w.session_id == sid]
        for w in current:
            for source in w.attack_ids:
                if source in frame.valid:
                    observed[w.index, source] += 1
        if frame.signals is not None:
            _collect(totals, second, sid, frame.signals, frame.alerts, current, predictions, emit)
        if totals.rotation:
            _rotation_tick(totals, second, current, frame.rotation, detections, risks)

    if not c["seconds"] or any(w.end_s > c["seconds"] for w in windows):
        raise ValueError("empty ride or label outside the ride")
    for sid, n in sessions.items():
        c["planned"] += n * len(rosters[sid])
        c["bad_peer"] += bad[sid] * len(rosters[sid])
    if totals.rotation:
        for w in windows:
            if w.kind != "rotation":
                risk = risks[w.index]
                if risk["seconds"]:
                    c["negatives"] += 1
                    c["flagged_intervals"] += bool(risk["flagged_s"])
                emit(dict(model="rotation", level="nonrotation", **w.context(),
                          nonrotation_s=risk["seconds"], flagged_s=risk["flagged_s"],
                          attack_risk_s=risk["attack_risk_s"]))
                continue
            c["intervals"] += 1
            hit = detections.get(w.index)
            delay = hit - w.start_s if hit else None
            if hit:
                totals.rot_delays.append(delay)
            emit(dict(model="rotation", level="interval", **w.context(),
                      result="TP" if hit else "FN", second=hit, delay_s=delay))
    _score(totals, windows, observed, predictions, emit)
    return totals


def _plugin(name, cls, suffix):
    for path in (f"radar.{name}", f"radar.{name}_{suffix}"):
        try:
            module = importlib.import_module(path)
        except ModuleNotFoundError as exc:
            if exc.name != path:
                raise
            continue
        factory = getattr(module, cls, None)
        if not callable(factory):
            raise ValueError(f"--{name} requires {path}.{cls}")
        return factory, module
    raise ValueError(f"--{name} requires radar.{name}.{cls} "
                     f"(or radar.{name}_{suffix}.{cls}), module not installed")


def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def _versions(plugins):
    names = ("evaluate", "pipeline", "attack", "attack_v2", "group_attack",
             "rider_profile", "ride_sim")
    files = {f"radar.{k}": _hash(Path(__file__).with_name(k + ".py")) for k in names}
    for mod in plugins:
        files[mod.__name__] = _hash(mod.__file__) if getattr(mod, "__file__", None) else None
    return dict(evaluator=VERSION, interface=1, python=platform.python_version(),
                system=platform.system(), machine=platform.machine(), sha256=files)


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


class _DigestReader(RawIOBase):
    """Hash the same raw bytes delivered to the JSONL decoder."""

    def __init__(self, source, digest):
        self.source = source
        self.digest = digest

    def readable(self):
        return True

    def readinto(self, buffer):
        count = self.source.readinto(buffer)
        self.digest.update(memoryview(buffer)[:count])
        return count


def _read_jsonl(source, filename, checksums=None):
    digest = hashlib.sha256()
    raw = _DigestReader(source, digest)
    with TextIOWrapper(BufferedReader(raw), encoding="utf-8-sig") as stream:
        for i, line in enumerate(stream, 1):
            try:
                item = json.loads(line, parse_float=_finite, parse_constant=_finite)
                if not isinstance(item, dict):
                    raise ValueError("expected a JSON object")
                yield item
            except ValueError as exc:
                raise ValueError(f"{filename} line {i}: {exc}") from exc
    if checksums is not None:
        checksums[filename] = digest.hexdigest()


def _read(path):
    with path.open("rb", buffering=0) as source:
        yield from _read_jsonl(source, path.name)


def _seed_range(spec):
    try:
        start, stop = map(int, spec.split(":"))
        if 0 <= start < stop <= 2**32:
            return range(start, stop)
    except ValueError:
        pass
    raise ValueError("expected --seeds START:STOP with 0 <= START < STOP <= 2**32")


def _rides(config):
    if "inputs" in config:
        for i, path in enumerate(config["inputs"], 1):
            base = Path(path)
            obs, truth = base / "observations.jsonl", base / "labels.jsonl"
            checksums = dict.fromkeys((obs.name, truth.name))
            with obs.open("rb", buffering=0) as observed, truth.open("rb", buffering=0) as labels:
                yield ("external", f"external-{i}", "external", None,
                       _read_jsonl(observed, obs.name, checksums),
                       _read_jsonl(labels, truth.name, checksums), ())
            config["input_sha256"].append(checksums)
        return
    seeds = _seed_range(config["seeds"])
    peers = config["peers"]
    for name in config["scenarios"]:
        for seed in seeds:
            split = ("regression" if seed < 10 else "holdout" if 100 <= seed < 110
                     else "exploratory")
            rows, labels = generate(dict(scenario=name, seconds=config["seconds"], peers=peers), seed)
            yield split, f"{name}-{seed}", name, seed, rows, labels, range(2, peers + 2)


def _flatten(data, prefix=""):
    for key, value in data.items():
        if isinstance(value, dict):
            yield from _flatten(value, prefix + key + ".")
        else:
            yield prefix + key, "null" if value is None else value


def _fmt(x):
    if x is None:
        return "null"
    return f"{x:.4f}" if isinstance(x, float) else str(x)


def _pair(d):
    return f"{_fmt(d['median_s'])} / {_fmt(d['p95_s'])} ({d['n']})"


def _report(summary):
    cfg = summary["config"]
    yield "# Attack Radar 自动化评测\n"
    yield f"评测器 {VERSION}，Python {summary['versions']['python']}。"
    if "inputs" in cfg:
        yield f"独立外部骑行 {len(cfg['inputs'])} 场。"
    else:
        yield (f"种子左闭右开 `{cfg['seeds']}`，每场 {cfg['seconds']} 秒，"
               f"{cfg['peers']} 名远端骑手。")
    yield "仅描述所输入数据上的规则行为，合成结果不能推断户外准确率。"
    yield "未定义值记为 null。延迟列为中位数 / P95（样本数），单位秒。\n"
    titles = dict(regression="固定回归", holdout="独立留出", exploratory="其他种子", external="外部")
    for key, item in summary["splits"].items():
        yield f"## {titles[key]}\n"
        yield f"{item['rides']} 场，共 {item['ride_seconds']} 骑行秒，含预热与故障。\n"
        yield "### 原始条数（未去重）\n"
        yield "|场景|V1|V2 标注内|V2 其他|V2 提示|集团模块各类输出|"
        yield "|---|---:|---:|---:|---:|---|"
        for name, row in item["raw_by_scenario"].items():
            group = "、".join(f"{k} {v}" for k, v in row["group"].items() if v) or "无"
            yield (f"|{name}|{row['v1_attack']}|{row['v2_inside']}|{row['v2_other']}|"
                   f"{row['v2_hint']}|{group}|")
        if cfg["decision"]:
            yield "\n决策层原始条数为 " + "、".join(f"{k} {v}" for k, v in item["raw"]["decision"].items()) + "。"
        yield "\n### 一对一匹配\n"
        yield "|模型|目标|级别|TP|FP|FN|精确率|召回|误报/骑行小时|本级延迟|首警延迟|"
        yield "|---|---|---|---:|---:|---:|---:|---:|---:|---|---|"
        for model, levels in item["models"].items():
            for subset, title in (("all", "全部"), ("observable", "可观测")):
                metrics = levels[subset]
                for level, kind in (("formal", "确认"), ("hint", "提示")):
                    if level not in metrics:
                        continue
                    m = metrics[level]
                    first = _pair(metrics["first_delay"]) if level == "formal" else "—"
                    yield (f"|{model}|{title}|{kind}|{m['tp']}|{m['fp']}|{m['fn']}|"
                           f"{_fmt(m['precision'])}|{_fmt(m['recall'])}|{_fmt(m['fp_per_ride_hour'])}|"
                           f"{_pair(m['delay'])}|{first}|")
        for name, levels in item["models"].items():
            fp = levels["all"]["formal"]["fp_context"]
            yield (f"\n{name} 正式误报中，重复 {fp['duplicate']}，会话不符 {fp['wrong_session']}，"
                   f"跟进者 {fp['responder']}，集团提速 {fp['group']}，其他 {fp['other']}。")
        yield ("\n同场同会话同源，闭区间内逐级匹配一次，多报计 FP。首警取匹配提示与确认中较早者。"
               "可观测目标至少有一个有效功率桶，保留所有额外报警。")
        c = item["coverage"]
        yield (f"\n不可用帧 {c['frame_unavailable_s']} / {item['ride_seconds']} 秒"
               f"（含忽略的重发或迟到 {c['ignored_seq_s']} 秒）。计划 {c['planned_peer_s']} 人秒，"
               f"坏帧 {c['frame_unavailable_peer_s']}，缺源或空功率桶 {c['missing_power_peer_s']}，"
               f"有效功率 {c['valid_power_peer_s']} 人秒。\n")
        for name in ("v1", "v2", "v2_hint"):
            data = c[name]
            yield (f"- {name} 有效但未预热 {data['cold_peer_s']} 人秒，"
                   f"占计划 {_fmt(data['cold_fraction'])}，占有效 {_fmt(data['cold_fraction_of_valid'])}。")
        if cfg["decision"]:
            yield "- 决策接口未提供独立预热状态。"
        if "rotation" in item:
            r = item["rotation"]
            yield "\n### 轮换\n"
            yield (f"首次 likely 命中 {r['detected']} / {r['intervals']} 个区间，"
                   f"延迟 {_pair(r['delay'])}。非轮换 {r['nonrotation_s']} 秒，"
                   f"误判 likely {r['false_likely_s']} 秒，给出降级名单 {r['nonrotation_flagged_s']} 秒。"
                   f"非轮换标注区间中有 {r['flagged_intervals']} / {r['nonrotation_intervals']} 个出现降级名单。"
                   f"进攻源被列入降级名单 {r['flagged_attack_peer_s']} / {r['nonrotation_attack_peer_s']} 人秒，"
                   f"风险比例 {_fmt(r['attack_risk_fraction'])}，不代表已实际抑制。")
        yield ""


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True)


def _run(root, config, decision, rotation, versions):
    def new():
        return Totals(decision is not None, rotation is not None)

    splits = defaultdict(new)
    raw = defaultdict(lambda: defaultdict(Counter))
    writer = None
    with ((root / "rides.csv").open("x", encoding="utf-8", newline="") as csv_file,
          (root / "matches.jsonl").open("x", encoding="utf-8") as matches):
        for split, ride, scenario, seed, rows, labels, roster in _rides(config):
            meta = dict(split=split, ride_id=ride, scenario=scenario, seed=seed)

            def emit(record):
                print(_json({**meta, **record}), file=matches)

            result = evaluate_ride(rows, labels, decision_factory=decision,
                                   rotation_factory=rotation, emit=emit, roster=roster)
            splits[split].merge(result)
            raw[split][scenario].update(result.raw)
            row = dict(_flatten({**meta, **result.summary()}))
            if writer is None:
                writer = csv.DictWriter(csv_file, fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)

    summary = dict(config=config, versions=versions, splits={})
    for split, total in splits.items():
        section = total.summary()
        by_scenario = section["raw_by_scenario"] = {}
        for scenario, counts in raw[split].items():
            group = new()
            group.raw.update(counts)
            by_scenario[scenario] = group.raw_summary()
        summary["splits"][split] = section
    (root / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (root / "report.md").write_text("\n".join(_report(summary)) + "\n", encoding="utf-8")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    parser.add_argument("--seeds", help="half-open START:STOP (default 0:10)")
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--peers", type=int)
    parser.add_argument("--scenario", choices=DURATION)
    parser.add_argument("--input", "--external", type=Path, action="append",
                        help="one external ride directory per flag, instead of simulation")
    parser.add_argument("--decision", action="store_true")
    parser.add_argument("--rotation", action="store_true")
    args = parser.parse_args(argv)
    out = args.out
    if out.exists() or out.is_symlink():
        parser.error(f"refusing to overwrite: {out}")
    config = dict(decision=args.decision, rotation=args.rotation)
    if args.input:
        if any(v is not None for v in (args.seeds, args.seconds, args.peers, args.scenario)):
            parser.error("--input cannot be mixed with simulation parameters")
        config.update(inputs=[str(p) for p in args.input], input_sha256=[])
    else:
        config.update(seeds="0:10" if args.seeds is None else args.seeds,
                      seconds=120 if args.seconds is None else args.seconds,
                      peers=4 if args.peers is None else args.peers,
                      scenarios=[args.scenario] if args.scenario else list(DURATION))
    try:
        plugins = []
        decision = rotation = None
        if args.decision:
            decision, mod = _plugin("decision", "DecisionEngine", "engine")
            plugins.append(mod)
        if args.rotation:
            rotation, mod = _plugin("rotation", "RotationDetector", "detector")
            plugins.append(mod)
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            stage = Path(tmp)
            summary = _run(stage, config, decision, rotation, _versions(plugins))
            out.mkdir(exist_ok=False)
            for path in stage.iterdir():
                with path.open("rb") as src, (out / path.name).open("xb") as dst:
                    shutil.copyfileobj(src, dst)
    except (OSError, ImportError, KeyError, ValueError, TypeError) as exc:
        parser.error(f"evaluation failed: {exc}")
    return summary


if __name__ == "__main__":
    main()
