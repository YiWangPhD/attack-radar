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

# Pass actual C-encoded v2 fragments to the Monkey C simulator.
with (out/"M63Vectors.mc").open("w") as file:
    print("import Toybox.Lang;", file=file)
    raw14 = subprocess.check_output(["build/m81_vectors.exe"], text=True)
    rows14 = [bytes.fromhex(line) for line in raw14.splitlines()]
    for seq in range(30,46):
        n = min(seq-30,14)
        group = [p for p in rows14 if int.from_bytes(p[2:4],"little")==seq]
        assert len(group)==1+2*n+(15+8*n)//14
        assert all(len(p)==20 and p[4:6]==bytes([i,len(group)]) for i,p in enumerate(group))
        body = b"".join(p[6:] for p in group)
        assert body[0]==4 and body[6]==n and body[7]==(0 if seq==45 else n)
        assert body[9]==body[7]
        for i in range(n):
            row=body[14+i*28:42+i*28]
            assert row[0]==i+1 and row[1]==(0 if seq==45 else 60)
            assert int.from_bytes(row[2:4],"little")== (0 if seq==45 else 20*(i+1))
            off=16+34*n+2*i
            assert int.from_bytes(body[off:off+2],"little")==20*(i+1)
        if seq in (30,44):
            values = ",".join("[" + ",".join(map(str,p)) + "]b" for p in group)
            print(f"function m81seq{seq}() as Array<ByteArray> {{ return [{values}]; }}", file=file)
    print("M8.1: 0..14 rows, saturation and offline flags verified")
    for mode in ("map", "swap", "discover", "four"):
        wire = subprocess.check_output(["build/m72_vectors.exe" if mode=="four" else "build/m5_vectors.exe", mode], text=True)
        if mode=="four":
            assert wire == subprocess.check_output(["build/m72_vectors.exe", "auto"], text=True)
            print("M8: automatic discovery matches M7.2 four-meter BLE v3 frames")
        packets = [bytes.fromhex(line) for line in wire.splitlines()]
        for seq in sorted({int.from_bytes(p[2:4], "little") for p in packets}):
            group = [p for p in packets if int.from_bytes(p[2:4], "little") == seq]
            version = 3 if mode=="four" else 2
            assert len(group) == group[0][5] == version + 2 * group[0][12]
            assert group[0][6] == version and group[1-version][6:8] == bytes([1, group[0][12]])
            if mode == "discover":
                assert all((p[7] & 3) == 0 for p in group[1:-1:2])
                assert group[0][14] == (0 if seq in (8, 11) else 255)
            values = ",".join("[" + ",".join(map(str, p)) + "]b" for p in group)
            print(f"function m63{mode}{seq}() as Array<ByteArray> {{ return [{values}]; }}", file=file)
