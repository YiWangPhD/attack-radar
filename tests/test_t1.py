import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import installer
import t1_core as core
import t1_windows as win

ID = "0123456789ABCDEF"
ARCHIVE = ROOT / "build/archive-m83/zephyr.uf2"


def image(data, current=False):
    base, family = (core.BASE, 0x239A00B3) if current else (core.APP, 0xADA52840)
    count = len(data) // 256
    raw = bytearray(count * 512)
    for i in range(count):
        struct.pack_into("<8I256s220xI", raw, i * 512, 0x0A324655, 0x9E5D5157,
                         0x2000, base + 256 * i, 256, i, count, family,
                         data[i*256:(i+1)*256], 0x0AB16F30)
    return bytes(raw)


class Fake:
    def __init__(self):
        self.memory = bytearray(b"\xff" * (core.LIMIT - core.BASE))
        self.writes = 0

    def identify(self, board):
        assert board == ID

    def loader(self, notify):
        pass

    def target(self):
        return ID

    def current(self):
        return image(self.memory, True)

    def write(self, target, raw):
        assert target == ID
        self.writes += 1
        data = core.unpack(raw)
        start = core.APP - core.BASE
        self.memory[start:start+len(data)] = data

    def reconnect(self, notify):
        pass

    def restore(self, notify):
        return {"healthy": True}


@unittest.skipUnless(os.name == "nt", "Windows locking")
class T1(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "测试 firmware.uf2"
        self.raw = image(struct.pack("<II", 0x20002000, core.APP + 9) + bytes(248))
        self.file.write_bytes(self.raw)
        self.dev = Fake()

    def perform(self, op="flash", notify=lambda s: None):
        r = core.run(self.dev, op, ID, self.file, self.root, notify)
        self.assertEqual(json.loads(Path(r["report"]).read_text()), r)
        return r

    @unittest.skipUnless(ARCHIVE.exists(), "M83 local archive unavailable")
    def test_m83(self):
        self.file = ARCHIVE
        r = self.perform()
        self.assertEqual(r["result"], "success", r)
        self.assertEqual(r["application_bytes"], 176496)
        self.assertTrue(r["paired_bin"])
        self.assertEqual(self.perform("verify")["result"], "success")
        self.assertEqual(self.dev.writes, 1)

    def test_repeat_and_verify(self):
        for _ in range(2):
            r = self.perform()
            self.assertEqual(r["result"], "success")
            self.assertEqual(core.digest(Path(r["backup"]["path"]).read_bytes()), r["backup"]["sha256"])
        self.dev.memory[core.APP - core.BASE + 12] ^= 1
        r = self.perform("verify")
        self.assertEqual(r["error_code"], "MISMATCH")
        self.assertEqual(r["readback"]["first_difference"], core.APP + 12)
        self.assertEqual(self.dev.writes, 2)

    def test_bad_files(self):
        for offset in [0, 8, 12, 28, 35, 36, 508]:
            data = bytearray(self.raw)
            data[offset] ^= 1
            self.file.write_bytes(data)
            self.assertEqual(self.perform()["error_code"], "VALIDATE_FAILED", offset)
        self.file.write_bytes(self.raw)
        for binary in (b"wrong", self.raw[32:40] + b"x"):
            self.file.with_suffix(".bin").write_bytes(binary)
            self.assertEqual(self.perform()["error_code"], "VALIDATE_FAILED")
        self.assertEqual(self.dev.writes, 0)

    def test_locked(self):
        with core.exclusive(self.root, ID):
            self.assertEqual(self.perform()["error_code"], "DEVICE_BUSY")

    def test_backup_or_swap_failure(self):
        with patch.object(self.dev, "current", side_effect=[b"x", b"y"]):
            self.assertEqual(self.perform()["error_code"], "UNSTABLE_READ")
        with patch.object(self.dev, "target", side_effect=core.Stop("TARGET_CHANGED", "changed")):
            self.assertEqual(self.perform()["error_code"], "TARGET_CHANGED")
        self.assertEqual(self.dev.writes, 0)

    def test_pinned(self):
        def change(stage):
            if stage == "backup":
                self.file.write_bytes(b"changed")
        self.assertEqual(self.perform(notify=change)["result"], "success")

    def test_preview_changed(self):
        r = core.run(self.dev, "flash", ID, self.file, self.root, preview=("old", "old"))
        self.assertEqual(r["error_code"], "FILE_CHANGED")
        self.assertEqual(self.dev.writes, 0)

    def test_backup_storage_error(self):
        original = Path.open
        def opening(p, *args, **kwargs):
            if p.name == "CURRENT.UF2":
                raise OSError("disk full")
            return original(p, *args, **kwargs)
        with patch.object(Path, "open", opening):
            self.assertEqual(self.perform()["error_code"], "BACKUP_FAILED")
        self.assertEqual(self.dev.writes, 0)

    def test_flush_after_write(self):
        write = self.dev.write
        def disconnect(target, raw):
            write(target, raw)
            raise OSError("removed during flush")
        self.dev.write = disconnect
        r = self.perform()
        self.assertEqual(r["result"], "success")
        self.assertIn("write_warning", r)
        self.assertEqual(self.dev.writes, 1)

    def test_interrupted(self):
        with patch.object(self.dev, "write", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.perform()
        r = json.loads(next(self.root.rglob("report.json")).read_text())
        self.assertEqual((r["result"], r["stage"]), ("incomplete", "write"))

    def test_disconnect(self):
        with patch.object(self.dev, "write", side_effect=OSError("lost")) as write:
            r = self.perform()
        self.assertEqual(write.call_count, 1)
        self.assertIn("write_warning", r)
        self.assertEqual(r["error_code"], "MISMATCH")

    def test_unknown_app(self):
        with patch.object(self.dev, "restore", side_effect=core.Stop("NO_HEARTBEAT", "?", "incomplete")):
            r = self.perform()
        self.assertTrue(r["readback"]["match"])
        self.assertEqual(r["result"], "incomplete")

    def test_cli(self):
        with patch.dict(os.environ, LOCALAPPDATA=str(self.root)), patch.object(
                installer, "WindowsBoard", return_value=self.dev), patch("sys.stderr", io.StringIO()):
            a = installer.cli(["flash", "--file", str(self.file), "--board", ID.lower()])
            b = installer.execute("verify", ID, self.file)
            self.assertEqual(a["result"], "success")
            self.assertEqual(a["readback"], b["readback"])


class Transport(unittest.TestCase):
    def test_windows_disk_prefix_and_info(self):
        import re
        pattern = win.SCAN.split("$d.PNPDeviceID -notmatch '")[1].split("'")[0]
        prefix = r"USBSTOR\DISK&VEN_ADAFRUIT&PROD_NRF_UF2&REV_1.0" + "\\"
        for middle in ("", "7&275FE8E6&0&"):
            self.assertEqual(re.fullmatch(pattern, prefix + middle + ID + "&0")[1], ID)
        self.assertIsNone(re.fullmatch(pattern, prefix + "F" + ID + "&0"))
        info = ("UF2 Bootloader 0.6.0 lib/nrfx\nBoard-ID: nRF52840-nicenano\n"
                "SoftDevice: S140 version 6.1.1\n")
        with patch.object(win.ctypes, "windll", create=True), patch.object(
                Path, "read_text", return_value=info) as read:
            win.volume({"endpoint": "D:"})
            read.return_value = info.replace("6.1.1", "6.1.2")
            with self.assertRaises(core.Stop):
                win.volume({"endpoint": "D:"})

    def test_reset_timeout(self):
        dev = win.WindowsBoard()
        hints = []
        with patch.object(dev, "target"), patch("t1_windows.eject"), patch.object(
                dev, "wait", return_value=None), self.assertRaises(core.Stop) as exc:
            dev.restore(hints.append)
        self.assertEqual(hints, ["reset"])
        self.assertEqual(exc.exception.result, "incomplete")

    def test_already_loader(self):
        dev = win.WindowsBoard()
        dev.initial = dict(mode="uf2", id=ID)
        with patch("t1_windows.volume"), patch.object(dev, "serial") as port:
            dev.loader(None)
            port.assert_not_called()

    def test_selection(self):
        a = dict(id=ID, endpoint="COM3")
        self.assertIsNone(win.select([a], "F" * 16))
        with self.assertRaises(core.Stop):
            win.select([a, a], ID)
        for endpoint in ("COM5", "D:", "G:"):
            a["endpoint"] = endpoint
            self.assertEqual(win.select([a], ID)["endpoint"], endpoint)

    def test_heartbeats(self):
        from unittest.mock import Mock
        port = Mock()
        def lines():
            return [f"AR M5 part=52840 id={ID} vtor=00026000 seq={i} ms={1000*i} mode=M83 ant=0 state=2 ok=1 ble=0 link=0 sub=0\n".encode()
                    for i in range(3)]
        port.read_until.side_effect = lines()
        s = win.heartbeat(port, ID, True)
        self.assertTrue(s["healthy"])
        self.assertFalse(s["connected"])
        port.write.assert_called_once_with(b"AR-M0-ENTER-UF2\n")
        port.read_until.side_effect = lines()
        with self.assertRaises(core.Stop):
            win.heartbeat(port, "F"*16, True)
        self.assertEqual(port.write.call_count, 1)
