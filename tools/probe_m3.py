"""Short Windows BLE bench check. Only scan the AR service, never save addresses."""
import asyncio
import sys
import time
from pathlib import Path
from bleak import BleakClient, BleakScanner

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from radar.wire import SERVICE, STATUS_UUID, SNAPSHOT_UUID, Status, Receiver


async def probe(session, seconds):
    devices = await BleakScanner.discover(timeout=5, service_uuids=[SERVICE], return_adv=True)
    matches = [d for d, a in devices.values() if SERVICE in a.service_uuids and a.local_name == "AR-M3"]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one AR-M3, saw {len(matches)}")
    async with BleakClient(matches[0], timeout=15) as client:
        raw = bytes(await client.read_gatt_char(STATUS_UUID, use_cached=False))
        status = Status.read(raw)
        if status != Status(session, board_id=0x41520301):
            raise RuntimeError("Unexpected M3 board or USB session")
        print("Verified AR-M3 DEMO, sid", session, flush=True)
        rx = Receiver(status)
        frames = packets = missed = 0
        sizes = {}
        changed = []
        start = time.monotonic()

        def receive(_, value):
            nonlocal frames, packets, missed
            packets += 1
            frame = rx.push(bytes(value))
            if frame is not None:
                n = len(frame.sources)
                sizes[n] = sizes.get(n, 0) + 1
                frames += 1
                missed += rx.gap
                if frames == 1 or sizes[n] == 1 or frames % 30 == 0:
                    print(f"{time.monotonic()-start:.2f}s seq={frame.seq} n={n} frames={frames} "
                          f"gap={missed} errors={rx.errors} packets={packets}", flush=True)

        await client.start_notify(STATUS_UUID, lambda _, value: changed.append(bytes(value)))
        await client.start_notify(SNAPSHOT_UUID, receive)
        await asyncio.sleep(seconds)
        await client.stop_notify(SNAPSHOT_UUID)
        await client.stop_notify(STATUS_UUID)
        print("sizes", sizes, "frames", frames, "packets", packets, "gaps", missed,
              "errors", rx.errors, "status notifications", len(changed), flush=True)
        if not changed or any(v != raw for v in changed) or frames < seconds-2 or missed or rx.errors:
            raise RuntimeError("Incomplete M3 probe")
        if seconds >= 125 and set(sizes) != {0, 1, 2, 20}:
            raise RuntimeError("Missing scale")


if __name__ == "__main__":
    asyncio.run(probe(int(sys.argv[1]), int(sys.argv[2])))
