"""Board-independent T1 transaction and UF2 checks."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import time
import uuid

APP = 0x26000
LIMIT = 0xAD000
BASE = 0x1000


class Stop(Exception):
    def __init__(self, code, message, result="failed"):
        super().__init__(message)
        self.code, self.result = code, result


def digest(data):
    return sha256(data).hexdigest()


def unpack(raw, current=False):
    start, family = (BASE, 0x239A00B3) if current else (APP, 0xADA52840)
    n, rest = divmod(len(raw), 512)
    if rest or not n or start + n * 256 > LIMIT:
        raise ValueError("Invalid UF2 length or address range")
    if current and start + n * 256 != LIMIT:
        raise ValueError("Incomplete CURRENT.UF2 coverage")
    data = bytearray()
    for i in range(n):
        offset = i * 512
        expected = (0x0A324655, 0x9E5D5157, 0x2000, start + i * 256, 256, i, n, family)
        if (struct.unpack_from("<8I", raw, offset) != expected or
                struct.unpack_from("<I", raw, offset + 508)[0] != 0x0AB16F30):
            raise ValueError(f"Wrong UF2 header, address or trailer at block {i}")
        data.extend(raw[offset + 32:offset + 288])
    return bytes(data)


def firmware(path):
    raw = path.read_bytes()
    data = unpack(raw)
    binary = path.with_suffix(".bin")
    paired = binary.is_file()
    if paired:
        image = binary.read_bytes()
        tail = data[len(image):]
        if (not data.startswith(image) or len(tail) >= 256 or
                tail not in (bytes(len(tail)), b'\xff' * len(tail))):
            raise ValueError("BIN does not match UF2 or invalid padding")
        data = image
    if len(data) < 8:
        raise ValueError("Missing application vectors")
    sp, reset = struct.unpack_from("<II", data)
    if not (0x20000000 < sp <= 0x20040000 and sp % 8 == 0):
        raise ValueError("Invalid stack pointer")
    if not (reset & 1 and APP <= (reset & ~1) < APP + len(data)):
        raise ValueError("Invalid reset vector")
    return raw, data, paired


@contextmanager
def exclusive(root, board):
    import msvcrt
    with (root / (board + ".lock")).open("a+b") as handle:
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Stop("DEVICE_BUSY", "Another task is using this board. Try again later.")
        yield  # Windows releases the byte lock on close, including process exit.


def save(path, report):
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf8") as f:
        json.dump(report, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


def compare(expected, actual):
    if len(actual) != len(expected):
        raise ValueError("Missing readback bytes")
    count = sum(a != b for a, b in zip(expected, actual))
    first = next((i for i, (a, b) in enumerate(zip(expected, actual)) if a != b), None)
    return dict(start=APP, end_exclusive=APP + len(expected), mismatch_count=count,
                first_difference=None if first is None else APP + first,
                sha256=digest(actual), match=count == 0)


def run(device, operation, board, file, root, notify=lambda stage: None, preview=None):
    board = board.upper()
    if not re.fullmatch("[0-9A-F]{16}", board) or operation not in ("flash", "verify"):
        raise Stop("INVALID_ARGUMENT", "Use the full board ID from scan and flash or verify.")
    now = datetime.now(timezone.utc)
    folder = root / board / (now.strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:10])
    folder.mkdir(parents=True)
    path = folder / "report.json"
    start = time.monotonic()
    r = dict(schema_version=1, operation=operation, board=board, file=str(file),
             started=now.isoformat(), report=str(path), result="incomplete",
             stage="prepare", steps=[], error_code="INTERRUPTED", write_attempts=0)

    def checkpoint():
        r["elapsed_seconds"] = round(time.monotonic() - start, 3)
        save(path, r)

    def stage(name):
        r["stage"] = name
        r["steps"].append(dict(stage=name, at=round(time.monotonic() - start, 3)))
        checkpoint()
        notify(name)

    def read():
        a = device.current()
        if a != device.current():
            raise Stop("UNSTABLE_READ", "Two reads differ. Check the USB connection.")
        return a, unpack(a, current=True)

    checkpoint()
    try:
        with exclusive(root, board):
            stage("validate")
            raw, data, paired = firmware(Path(file))
            r.update(uf2_sha256=digest(raw), payload_sha256=digest(data),
                     paired_bin=paired, application_bytes=len(data))
            if preview and preview != (r["uf2_sha256"], r["payload_sha256"]):
                raise Stop("FILE_CHANGED", "Firmware changed since selection. Browse again.")
            stage("identify")
            device.identify(board)
            stage("enter_uf2")
            device.loader(notify)
            if operation == "flash":
                stage("backup")
                before, _ = read()
                backup = folder / "CURRENT.UF2"
                with backup.open("xb") as f:
                    f.write(before)
                    f.flush()
                    os.fsync(f.fileno())
                if backup.read_bytes() != before:
                    raise Stop("BACKUP_FAILED", "Local backup failed verification.")
                r["backup"] = dict(path=str(backup), sha256=digest(before))
                stage("recheck_target")
                target = device.target()
                r["write_attempts"] = 1
                stage("write")
                try:
                    device.write(target, raw)
                except OSError as e:
                    # Flush may race automatic reboot. Only readback can resolve it.
                    r["write_warning"] = str(e)
                stage("reconnect")
                device.reconnect(notify)
            stage("readback")
            after, memory = read()
            r["readback"] = compare(data, memory[APP - BASE:APP - BASE + len(data)])
            r["readback"]["current_sha256"] = digest(after)
            stage("restore")
            try:
                r["startup"] = device.restore(notify)
            except Stop as e:
                r["startup"] = dict(error_code=e.code, message=str(e))
                if r["readback"]["match"]:
                    raise
            if not r["readback"]["match"]:
                raise Stop("MISMATCH", f"Firmware differs at {r['readback']['first_difference']:#x}.")
            if not r["startup"].get("healthy"):
                raise Stop("STARTUP_FAILED", "Application reported a startup fault. Check the report.")
            r.update(result="success", stage="complete", error_code=None,
                     message="Upgrade verified. Application running." if operation == "flash"
                     else "Firmware matches. Application running.")
    except Stop as e:
        r.update(result=e.result, error_code=e.code, message=str(e))
    except Exception as e:
        r.update(result="failed", error_code=r["stage"].upper() + "_FAILED", message=str(e))
    checkpoint()
    return r
