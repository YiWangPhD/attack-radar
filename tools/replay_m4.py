"""Read a local M4 Watch capture. Never turn an unknown count into zero."""
import sys
from pathlib import Path


def decode(field, now):
    parts = field.split(",")
    if len(parts) != 19 or len(parts[16]) != 64:
        raise ValueError("bad source record")
    rx, new, page, event, flags, w, rpm, dbm, last, tw, tc, tr, sw, nw, sc, nc = map(int, parts[:16])
    sr, nr = map(int, parts[17:])
    pages = [8*i+j for i, byte in enumerate(bytes.fromhex(parts[16]))
             for j in range(8) if byte & (1 << j)]
    if not (0 <= nw <= new <= rx and 0 <= nc <= new and 0 <= nr <= rx):
        raise ValueError("impossible sample counts")
    if (rx and page not in pages) or (not rx and (pages or page != -1)):
        raise ValueError("page mask mismatch")
    if (page == 16) != (event != -1):
        raise ValueError("unexpected event")
    visible = not flags & 64
    if visible != (0 <= last <= now and now-last < 3000 and not flags & 128):
        raise ValueError("visibility mismatch")
    for value, stamp in zip((w, rpm, dbm), (tw, tc, tr)):
        if (value != -999) != (visible and 0 <= stamp <= now and now-stamp < 3000):
            raise ValueError("stale metric")
    metrics = "/".join("--" if x == -999 else str(x) for x in (w, rpm, dbm))
    names = "+".join(f"{x:02X}" for x in pages) or "--"
    return visible, w != -999, f"{metrics} rx={rx} new={new} pages={names} q={flags}"


def replay(lines):
    previous = None
    for line in lines:
        row = dict(item.split("=", 1) for item in line.split())
        seq, now = int(row["seq"]), int(row["ms"])
        if previous and (previous[0] != row["sid"] or seq != previous[1]+1
                         or not 0 < now-previous[2] <= 1500):
            raise ValueError("session changed or missing frame")
        previous = row["sid"], seq, now
        if any(row[k] != v for k, v in dict(ant="0", state="2", ok="1", bound="1").items()):
            raise ValueError("receiver unavailable")
        a, b = (decode(row[k], now) for k in "AB")
        counts = f"{a[0]+b[0]}/{int(b[0])}/{a[1]+b[1]}"
        if row["mask"] == "-1" and row["counts"] == "-1/-1/-1":
            counts = "unknown"
        elif counts != row["counts"] or int(row["mask"]) != a[0]+2*b[0]:
            raise ValueError("count mismatch")
        yield f"{now}ms {counts} A {a[2]} B {b[2]}"


if __name__ == "__main__":
    for path in sys.argv[1:]:
        with Path(path).open(encoding="ascii") as stream:
            for record in replay(stream):
                print(record)
