"""Confirm USB session and synthetic values over the M5 COEX radio."""
import asyncio
from pathlib import Path
import sys
import time

from bleak import BleakClient, BleakScanner

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from radar.wire import Receiver, SERVICE, STATUS_UUID, SNAPSHOT_UUID, Status


def matches(frame, status):
    if frame.counts(status) != (2, 1, 2) or len(frame.sources) != 2:
        return False
    for i, r in enumerate(frame.sources):
        seq = frame.seq
        expected = 0 if i and seq % 10 == 9 else 134 + 4*i + seq % 40
        if (r.source_id != i+1 or r.role != ("self", "peer")[i] or
                (r.power_w, r.cadence_rpm, r.rssi_dbm) != (expected, 73+i, -41-i) or
                r.sums != (expected, 73+i, -41-i) or r.counts != (1, 1, 1) or
                r.ages != (1, 1, 1, 1) or r.page != 16 or r.event_count != seq % 256 or
                r.quality or r.rx_count != 1 or r.sample_count != 1):
            return False
    return True


async def probe(session, seconds):
    devices = await BleakScanner.discover(timeout=5, service_uuids=[SERVICE], return_adv=True)
    found = [d for d, a in devices.values() if SERVICE in a.service_uuids and a.local_name == "AR-M5"]
    if len(found) != 1:
        raise RuntimeError(f"Expected one AR-M5, found {len(found)}")
    async with BleakClient(found[0], timeout=15) as client:
        raw = bytes(await client.read_gatt_char(STATUS_UUID, use_cached=False))
        status = Status.read(raw)
        if status != Status(session, board_id=0x41520301, capacity=2):
            raise RuntimeError("Unexpected mode, board or USB session")
        rx = Receiver(status)
        frames, updates = [], []
        packets = gaps = 0

        def receive(_, value):
            nonlocal packets, gaps
            packets += 1
            frame = rx.push(bytes(value))
            if frame is not None:
                frames.append(frame)
                gaps += rx.gap

        await client.start_notify(STATUS_UUID, lambda _, v: updates.append(bytes(v)))
        await client.start_notify(SNAPSHOT_UUID, receive)
        start = time.monotonic()
        await asyncio.sleep(seconds)
        await client.stop_notify(SNAPSHOT_UUID)
        await client.stop_notify(STATUS_UUID)
        bad = sum(not matches(f, status) for f in frames)
        zero = sum(any(r.power_w == 0 for r in f.sources) for f in frames)
        intervals = [(b.board_ms-a.board_ms) % 2**32 for a,b in zip(frames,frames[1:])]
        print(f"{time.monotonic()-start:.2f}s frames={len(frames)} packets={packets} "
              f"gaps={gaps} errors={rx.errors} mismatches={bad} zero={zero} "
              f"status={len(updates)} interval_ms={min(intervals, default=0)}..{max(intervals, default=0)}")
        if (len(frames) < seconds-1 or gaps or bad or rx.errors or not updates or
                any(v != raw for v in updates) or (seconds >= 12 and not zero) or
                any(not 900 <= d <= 1100 for d in intervals)):
            raise RuntimeError("Incomplete or invalid COEX stream")


if __name__ == "__main__":
    asyncio.run(probe(int(sys.argv[1]), int(sys.argv[2])))
