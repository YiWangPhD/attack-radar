"""Read-only UF2 check for the nRF52840 M0 bench. Never writes device data."""
import hashlib
import struct
import sys
from pathlib import Path


def inspect(path):
    image = path.read_bytes()
    if not image or len(image) % 512 or image != path.read_bytes():
        raise ValueError("Empty, partial, or inconsistent UF2 reads")
    count = len(image) // 512
    readback = path.name.upper() == "CURRENT.UF2"
    # This bootloader's virtual file reports VID/PID instead of the build family.
    expected = 0x239A00B3 if readback else 0xADA52840
    first = None
    for i in range(count):
        offset = 512 * i
        a, b, flags, addr, size, index, total, family = struct.unpack_from("<8I", image, offset)
        end, = struct.unpack_from("<I", image, offset + 508)
        if (a, b, end) != (0x0A324655, 0x9E5D5157, 0x0AB16F30):
            raise ValueError(f"Bad magic at block {i}")
        if not i:
            first = addr
            print(f"first={first:#x} flags={flags:#x} family={family:#x} count={count}")
        if (flags, size, index, total, family) != (0x2000, 256, i, count, expected):
            raise ValueError(f"Unexpected header at {i}: {flags, size, index, total, family}")
        if addr != first + i * size or addr + size > 0x100000:
            raise ValueError(f"Unexpected address at block {i}")
    if first != (0x1000 if readback else 0x26000) or addr + size > 0xAD000:
        raise ValueError("Outside M0 expected window")
    print(f"end_exclusive={addr+size:#x} bytes={len(image)} reads=2 identical")
    print("sha256", hashlib.sha256(image).hexdigest())
    if first <= 0x26000 < addr + size:
        p = (0x26000 - first) // 256 * 512 + 32
        sp, reset = struct.unpack_from("<II", image, p)
        blank = all(image[j+32:j+288] == b'\xff'*256 for j in range(p-32, len(image), 512))
        print(f"vector_at_26000 SP={sp:#x} reset={reset:#x} erased_from_26000={blank}")
        if not readback:
            if not (0x20000000 < sp <= 0x20040000 and sp % 8 == 0):
                raise ValueError("Initial stack outside RAM or misaligned")
            if not (reset & 1 and first <= (reset & ~1) < addr + size):
                raise ValueError("Reset vector outside application or not Thumb")
            binary = path.with_suffix(".bin").read_bytes()
            if not (len(binary) <= count * 256 < len(binary) + 256):
                raise ValueError("Wrong BIN length")
            if binary != payload(image)[:len(binary)]:
                raise ValueError("UF2 and BIN differ")
    return image


def payload(image):
    return b"".join(image[j+32:j+288] for j in range(0, len(image), 512))


if __name__ == "__main__":
    path = Path(sys.argv[1])
    raw = inspect(path)
    if len(sys.argv) == 3:
        if path.name.upper() != "CURRENT.UF2":
            raise ValueError("Expected bootloader readback")
        app = Path(sys.argv[2]).read_bytes()
        if not app or payload(raw)[0x25000:0x25000+len(app)] != app:
            raise ValueError("Readback differs from application")
        print(f"Verified {len(app)} application bytes at 0x26000")
