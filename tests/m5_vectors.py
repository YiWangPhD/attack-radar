"""Cross-check M5 firmware output against the Python wire receiver."""
import subprocess
from pathlib import Path
from radar.wire import Receiver, Status, DUP, OFFLINE, BAD_RPM, BAD_W, UNSUPPORTED, CONFLICT

s = Status(42, capacity=2, board_id=0x41520301)
rx = Receiver(s)
rows = subprocess.check_output(["build/m5_vectors.exe"], text=True).splitlines()
frames = {}
for row in rows:
    f = rx.push(bytes.fromhex(row))
    if f:
        frames[f.seq] = f
assert not rx.errors and list(frames)==list(range(8,16))
assert frames[8].counts(s)==(0,0,0)
assert frames[9].counts(s)==(2,1,2)
assert frames[9].sources[1].power_w==0
b = frames[10].sources[1]
assert b.quality==DUP and b.counts==(0,0,1) and b.rssi_dbm==-60
assert frames[11].counts(s)==(1,1,0)
assert frames[11].sources[0].quality==OFFLINE
assert frames[11].sources[1].quality==UNSUPPORTED
assert frames[12].sources[1].quality==BAD_RPM|BAD_W
assert frames[13].truncated and frames[14].quality==CONFLICT and not frames[15].scan_ok
for i in (13,14,15):
    assert frames[i].counts(s)==(None,)*3
print("M5: 8 firmware snapshots verified")

# Only synthetic data is compiled into the simulator target.
out = Path("build/m5-host")
out.mkdir(exist_ok=True)
with (out/"M5Vectors.mc").open("w") as file:
    for seq, frame in frames.items():
        packets = [bytes.fromhex(row) for row in rows if int.from_bytes(bytes.fromhex(row)[2:4],"little")==seq]
        values = ",".join("["+",".join(map(str,p))+"]b" for p in packets)
        print(f"function m5seq{seq}() {{ return [{values}]; }}",file=file)
