"""Run actual firmware codec, verify with M1 and export selected packets for CIQ."""
import json
from pathlib import Path
import subprocess
from radar.wire import Status, Receiver

out = Path("build/m3-host")
lines = iter(subprocess.check_output([str(out / "vectors.exe")], text=True).splitlines())
fixture = json.loads(Path("tests/fixtures/vectors.json").read_text())
status = next(lines)
assert status == fixture["status"]
for name in ("empty", "pair"):
    assert [next(lines) for _ in fixture[name]] == fixture[name]
rx = Receiver(Status.read(bytes.fromhex(status)))
for t in range(600):
    n = (2, 20, 0, 1)[(t // 30) % 4]
    packets = [next(lines) for _ in range(1+2*n)]
    if t == 30:
        fixture["full"] = packets
    for i, packet in enumerate(reversed(packets)):
        result = rx.push(bytes.fromhex(packet))
        assert (result is None) == (i != 2*n)
    assert result.seq == t and result.board_ms == (t+1)*1000
    assert result.counts(rx.status) == (n, max(0,n-1), n)
    assert [p.hex() for p in result.packets(rx.status)] == packets
assert next(lines, None) is None and rx.errors == 0 and rx.gap == 0
print("C -> M1 -> bytes: both fixtures and 600 synthetic snapshots passed")

def literal(s):
    return "[" + ",".join(map(str, bytes.fromhex(s))) + "]b"

with (out / "Generated.mc").open("w") as file:
    for key, value in fixture.items():
        expr = literal(value) if isinstance(value, str) else "["+",\n".join(map(literal,value))+"]"
        kind = "Toybox.Lang.ByteArray" if isinstance(value, str) else "Toybox.Lang.Array<Toybox.Lang.ByteArray>"
        print("function vec" + key + "() as " + kind + " { return " + expr + "; }", file=file)
