"""Windows transport. Enumeration never opens a serial port."""
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import time
from t1_core import Stop

SCAN = r"""
$ErrorActionPreference='Stop'
$items=@(
foreach ($p in (Get-PnpDevice -PresentOnly | Where-Object {
    $_.Class -eq 'Ports' -and $_.InstanceId -like 'USB\VID_2FE3&PID_0004&MI_00\*'
})) {
    $parent=(Get-PnpDeviceProperty -InstanceId $p.InstanceId -KeyName DEVPKEY_Device_Parent).Data
    if ($parent -match '^USB\\VID_2FE3&PID_0004\\([A-F0-9]{16})$') {
        $id=$Matches[1].ToUpperInvariant()
        if ($p.FriendlyName -match '\((COM\d+)\)') {
            @{id=$id; mode='app'; endpoint=$Matches[1]; instance=$p.InstanceId}
        }
    }
}
foreach ($d in (Get-CimInstance Win32_DiskDrive -Filter "InterfaceType='USB'")) {
    if ($d.PNPDeviceID -notmatch '^USBSTOR\\DISK&VEN_ADAFRUIT&PROD_NRF_UF2[^\\]*\\(?:[A-F0-9]+&[A-F0-9]+&0&)?([A-F0-9]{16})&0$') {continue}
    $id=$Matches[1].ToUpperInvariant()
    $part=@(Get-CimAssociatedInstance -InputObject $d -Association Win32_DiskDriveToDiskPartition)
    if ($part.Count -ne 1) {continue}
    $v=@(Get-CimAssociatedInstance -InputObject $part[0] -Association Win32_LogicalDiskToPartition)
    if ($v.Count -eq 1 -and $v[0].VolumeName -eq 'NICENANO') {
        @{id=$id; mode='uf2'; endpoint=$v[0].DeviceID; instance=$d.PNPDeviceID}
    }
}
)
ConvertTo-Json -InputObject $items -Compress
"""


def scan():
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    p = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", SCAN],
                       capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    if p.returncode:
        raise Stop("SCAN_FAILED", "Windows device enumeration failed. Reconnect and refresh.")
    return json.loads(p.stdout)


def select(items, board):
    matches = [d for d in items if d["id"] == board]
    if len(matches) > 1:
        raise Stop("AMBIGUOUS", "Multiple devices share this ID. Disconnect duplicates.")
    return matches[0] if matches else None


def volume(d):
    name = ctypes.create_unicode_buffer(128)
    if not ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(
            d["endpoint"] + "\\", name, len(name)):
        raise ctypes.WinError()
    root = Path(name.value)
    info = (root / "INFO_UF2.TXT").read_text("ascii", errors="replace")
    if not (re.search(r"(?m)^Board-ID:\s*nRF52840-nicenano\s*$", info)
            and re.search(r"UF2 Bootloader 0\.6\.0\b", info)
            and re.search(r"S140\s+(?:version\s+)?6\.1\.1\b", info, re.I)):
        raise Stop("INCOMPATIBLE", "Expected nice!nano UF2 0.6.0 with S140 6.1.1.")
    return root


def eject(root):
    # Request media eject on the verified volume. No firmware bytes are sent.
    k = ctypes.windll.kernel32
    k.CreateFileW.restype = ctypes.c_void_p
    h = k.CreateFileW(str(root).rstrip("\\"), 0x80000000, 3, None, 3, 0, None)
    if h == ctypes.c_void_p(-1).value:
        return False
    handle = ctypes.c_void_p(h)
    try:
        size = ctypes.c_ulong()
        return bool(k.DeviceIoControl(handle, 0x2D4808, None, 0, None, 0,
                                      ctypes.byref(size), None))
    finally:
        k.CloseHandle(handle)


HEADER = re.compile(rb"AR (M0\.2|M3|M4|M5) part=52840 id=([a-fA-F0-9]{16}) "
                    rb"vtor=00026000 seq=(\d+) ms=(\d+)( .*)?")


def heartbeat(port, board, enter):
    previous = None
    count = 0
    end = time.monotonic() + 10
    while time.monotonic() < end:
        line = port.read_until(b"\n", 8192)
        if not line.endswith(b"\n"):
            continue
        m = HEADER.fullmatch(line.strip())
        if not m:
            continue
        version, chip, seq, ms, extra = m.groups()
        if chip.decode().upper() != board:
            raise Stop("IDENTITY_CHANGED", "Chip ID does not match USB identity.")
        values = dict(re.findall(r"(\w+)=([^ ]+)", (extra or b"").decode("ascii")))
        seq, ms = int(seq), int(ms)
        mode = values.get("mode", version.decode())
        if previous and (seq != previous[0] + 1 or not 0 < ms - previous[1] <= 1500
                         or mode != previous[2]):
            raise Stop("BAD_HEARTBEAT", "Application heartbeat is discontinuous.")
        previous = seq, ms, mode
        count += 1
        if count == 3:
            ant = version in (b"M4", b"M5")
            ble = version in (b"M3", b"M5")
            if ((ant and not {"ant", "ok", "state"} <= values.keys()) or
                    (ble and "ble" not in values) or (version == b"M5" and "mode" not in values)):
                raise Stop("BAD_HEARTBEAT", "Missing application status fields.")
            if enter:
                port.write(b"AR-M0-ENTER-UF2\n")
                time.sleep(0.15)
            def flag(key):
                return {"0": False, "1": True}.get(values.get(key))
            ant_ok = values.get("ant") == "0" and flag("ok") is True if ant else None
            ble_ok = values.get("ble") == "0" if ble else None
            return dict(version=mode, chip=board, heartbeats=count, ant_initialized=ant_ok,
                        ble_initialized=ble_ok, advertising=None, connected=flag("link"),
                        subscribed=flag("sub"), healthy=False not in (ant_ok, ble_ok))
    raise Stop("NO_HEARTBEAT", "No verified project heartbeat. Check application startup.",
               "incomplete")


class WindowsBoard:
    def identify(self, board):
        self.board = board
        self.initial = select(scan(), board)
        if not self.initial:
            raise Stop("NOT_FOUND", "Selected board not found. Reconnect it and refresh.")

    def wait(self, modes, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            d = select(scan(), self.board)
            if d and d["mode"] in modes:
                return d
            time.sleep(0.6)
        return None

    def serial(self, d, enter):
        import serial
        if select(scan(), self.board) != d:
            raise Stop("PORT_CHANGED", "Board changed before serial access. Refresh.")
        try:
            with serial.Serial(d["endpoint"], 115200, timeout=1.6, write_timeout=1) as port:
                return heartbeat(port, self.board, enter)
        except serial.SerialException as e:
            raise Stop("SERIAL_ERROR", f"Close serial monitors and retry. {e}", "incomplete")

    def loader(self, notify):
        d = self.initial
        if d["mode"] == "app":
            try:
                self.serial(d, True)
            except Stop as e:
                if e.code != "NO_HEARTBEAT":
                    raise
                notify("double_reset")
            d = self.wait({"uf2"}, 30)
        if not d:
            raise Stop("LOADER_TIMEOUT", "Double-reset the selected board and retry.", "incomplete")
        self.root = volume(d)
        self.disk = d

    def target(self):
        d = select(scan(), self.board)
        if d != self.disk or volume(d) != self.root:
            raise Stop("TARGET_CHANGED", "Original UF2 volume unavailable. Refresh.")
        return self.root

    def current(self):
        return (self.target() / "CURRENT.UF2").read_bytes()

    def write(self, target, raw):
        with (target / "RADAR.UF2").open("xb", buffering=0) as f:
            if f.write(raw) != len(raw):
                raise OSError("Short UF2 write")
            os.fsync(f.fileno())

    def reconnect(self, notify):
        time.sleep(2)
        self.initial = self.wait({"app", "uf2"}, 12)
        if not self.initial:
            notify("double_reset")
            self.initial = self.wait({"uf2"}, 35)
        if not self.initial:
            raise Stop("READBACK_TIMEOUT", "Double-reset and use Verify Only.", "incomplete")
        self.loader(notify)

    def restore(self, notify):
        eject(self.target())
        d = self.wait({"app"}, 6)
        if not d:
            notify("reset")
            d = self.wait({"app"}, 25)
        if not d:
            raise Stop("STARTUP_UNVERIFIED", "No supported application port. Reset once and check startup.",
                       "incomplete")
        return self.serial(d, False)
