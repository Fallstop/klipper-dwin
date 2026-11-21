"""DWIN T5UIC1 command encoder.

Byte layouts match Marlin's lcd/dwin/common/dwin_api.cpp: every packet is
0xAA, opcode, big-endian fields, then the 4-byte tail CC 33 C3 3C.
"""

from __future__ import annotations

import struct

HEAD = 0xAA
TAIL = b"\xcc\x33\xc3\x3c"

WIDTH = 272
HEIGHT = 480

# Built-in ASCII fonts: id -> (cell width, cell height)
FONTS = {
    0: (6, 12),
    1: (8, 16),
    2: (10, 20),
    3: (12, 24),
    4: (14, 28),
    5: (16, 32),
    6: (20, 40),
    7: (24, 48),
    8: (28, 56),
    9: (32, 64),
}

SRAM_SIZE = 0x8000
# Marlin writes SRAM in 128-byte blocks; the panel's receive buffer is sized for it.
SRAM_CHUNK = 128


def rgb565(rgb: int) -> int:
    r, g, b = (rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def packet(opcode: int, body: bytes = b"") -> bytes:
    return bytes((HEAD, opcode)) + body + TAIL


def handshake() -> bytes:
    return packet(0x00)


def backlight(level: int) -> bytes:
    return packet(0x30, bytes((level & 0xFF,)))


def set_dir(direction: int) -> bytes:
    return packet(0x34, bytes((0x5A, 0xA5, direction)))


def update() -> bytes:
    """Flip the drawing buffer to the glass."""
    return packet(0x3D)


def clear(color: int) -> bytes:
    return packet(0x01, struct.pack(">H", color))


def rect(mode: int, color: int, x0: int, y0: int, x1: int, y1: int) -> bytes:
    """mode 0 = outline, 1 = fill, 2 = XOR fill. Corners are inclusive."""
    return packet(0x05, struct.pack(">BHHHHH", mode, color, x0, y0, x1, y1))


def fill(color: int, x0: int, y0: int, x1: int, y1: int) -> bytes:
    return rect(1, color, x0, y0, x1, y1)


def points(color: int, size: int, pts: list[tuple[int, int]]) -> bytes:
    """Square dots of `size` px at each (x, y) top-left, in one packet."""
    body = struct.pack(">HBB", color, size, size)
    return packet(0x02, body + b"".join(struct.pack(">HH", x, y) for x, y in pts))


def line(color: int, x0: int, y0: int, x1: int, y1: int) -> bytes:
    return packet(0x03, struct.pack(">HHHHH", color, x0, y0, x1, y1))


def text(font: int, fg: int, bg: int, x: int, y: int, s: str, show_bg: bool = True) -> bytes:
    flags = (0x40 if show_bg else 0) | (font & 0x0F)
    data = s.encode("ascii", "replace")
    return packet(0x11, struct.pack(">BHHHH", flags, fg, bg, x, y) + data)


def sram_icon(x: int, y: int, addr: int) -> bytes:
    """Decode the baseline JPEG stored at SRAM `addr` and draw it at x,y."""
    return packet(0x24, struct.pack(">HHBH", x, y, 0x80, addr))


def sram_write(addr: int, data: bytes) -> list[bytes]:
    """Split a write into packets whose payload can't contain the frame tail.

    A payload that happened to include CC 33 C3 3C would end the packet early
    and the panel would execute the rest as garbage, so chunks are cut
    before any such sequence.
    """
    if addr + len(data) > SRAM_SIZE:
        raise ValueError("SRAM write exceeds 32 KiB")
    out = []
    pos = 0
    while pos < len(data):
        end = min(pos + SRAM_CHUNK, len(data))
        hit = data.find(TAIL, pos, end)
        if hit != -1:
            # Stop just after the first tail byte, so the tail never lands whole in one packet.
            end = hit + 1
        out.append(packet(0x31, struct.pack(">BH", 0x5A, addr + pos) + data[pos:end]))
        pos = end
    return out


def text_width(font: int, s: str) -> int:
    return FONTS[font][0] * len(s)
