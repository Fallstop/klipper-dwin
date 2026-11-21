"""Byte-level T5UIC1 emulator.

Parses the exact packet stream the panel would receive and rasterises it,
so screenshots prove the encoder output rather than a separate mock-up.
Glyphs come from Terminus bitmap strikes (6x12..16x32) and a 1-bit
monospace TTF above that, drawn into the panel's font cells; the panel's
own ROM font differs in letterforms, not in metrics.
"""

from __future__ import annotations

import io
import struct
from collections import Counter
from functools import cache, lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import protocol as p

# Terminus ships bitmap strikes at exactly the ROM font cells up to 16x32.
TERMINUS = "/usr/share/fonts/misc/ter-u{h}b.otb"
FONT_CANDIDATES = [
    "/usr/share/fonts/TTF/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/noto/NotoSansMono-Bold.ttf",
]


def _rgb(c565: int) -> tuple[int, int, int]:
    r = (c565 >> 11) & 0x1F
    g = (c565 >> 5) & 0x3F
    b = c565 & 0x1F
    return (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)


@cache
def _font(cell_w: int, cell_h: int) -> ImageFont.FreeTypeFont:
    bitmap = TERMINUS.format(h=cell_h)
    if Path(bitmap).exists():
        return ImageFont.truetype(bitmap, cell_h)
    path = next((f for f in FONT_CANDIDATES if Path(f).exists()), None)
    if path is None:
        raise RuntimeError("no monospace TTF found for the emulator")
    # Grow until a glyph's advance or line height would overflow the cell.
    size = 6
    while True:
        f = ImageFont.truetype(path, size + 1)
        asc, desc = f.getmetrics()
        if f.getlength("M") > cell_w or asc + desc > cell_h + 1:
            return ImageFont.truetype(path, size)
        size += 1


@lru_cache(maxsize=4096)
def _glyph(ch: str, cell_w: int, cell_h: int) -> Image.Image:
    """1-bit mask of one character inside its cell."""
    f = _font(cell_w, cell_h)
    mask = Image.new("1", (cell_w, cell_h), 0)
    d = ImageDraw.Draw(mask)
    d.fontmode = "1"
    asc, desc = f.getmetrics()
    x = (cell_w - f.getlength(ch)) / 2
    y = (cell_h - (asc + desc)) / 2
    d.text((x, y), ch, font=f, fill=1)
    return mask


class Emulator:
    def __init__(self) -> None:
        # Single surface: the panel draws each packet straight to the glass.
        self.back = Image.new("RGB", (p.WIDTH, p.HEIGHT), (0, 0, 0))
        self.sram = bytearray(p.SRAM_SIZE)
        self.backlight = 0xFF
        self.bytes_in = 0
        self.ops: Counter[int] = Counter()
        self._buf = bytearray()

    def feed(self, data: bytes) -> None:
        self.bytes_in += len(data)
        self._buf += data
        while True:
            start = self._buf.find(p.HEAD)
            if start < 0:
                self._buf.clear()
                return
            end = self._buf.find(p.TAIL, start)
            if end < 0:
                del self._buf[:start]
                return
            pkt = bytes(self._buf[start + 1 : end])
            del self._buf[: end + len(p.TAIL)]
            if pkt:
                self._exec(pkt[0], pkt[1:])

    def screenshot(self) -> Image.Image:
        if self.backlight < 0xFF:
            k = self.backlight / 255
            return Image.eval(self.back, lambda v: int(v * k))
        return self.back.copy()

    def _exec(self, op: int, b: bytes) -> None:
        self.ops[op] += 1
        d = ImageDraw.Draw(self.back)
        if op == 0x01:
            (c,) = struct.unpack(">H", b[:2])
            d.rectangle((0, 0, p.WIDTH, p.HEIGHT), fill=_rgb(c))
        elif op == 0x02:
            c, pw, ph = struct.unpack(">HBB", b[:4])
            for i in range(4, len(b) - 3, 4):
                x, y = struct.unpack(">HH", b[i:i + 4])
                d.rectangle((x, y, x + pw - 1, y + ph - 1), fill=_rgb(c))
        elif op == 0x03:
            c, x0, y0, x1, y1 = struct.unpack(">HHHHH", b[:10])
            d.line((x0, y0, x1, y1), fill=_rgb(c))
        elif op == 0x05:
            mode, c, x0, y0, x1, y1 = struct.unpack(">BHHHHH", b[:11])
            box = (x0, y0, x1, y1)
            if mode == 0:
                d.rectangle(box, outline=_rgb(c))
            elif mode == 1:
                d.rectangle(box, fill=_rgb(c))
            else:
                region = self.back.crop((x0, y0, x1 + 1, y1 + 1))
                inv = Image.eval(region, lambda v: 255 - v)
                self.back.paste(inv, (x0, y0))
        elif op == 0x11:
            self._text(b)
        elif op == 0x24:
            x, y, _flags, addr = struct.unpack(">HHBH", b[:7])
            img = Image.open(io.BytesIO(bytes(self.sram[addr:]))).convert("RGB")
            self.back.paste(img, (x, y))
        elif op == 0x31:
            mem, addr = struct.unpack(">BH", b[:3])
            if mem == 0x5A:
                payload = b[3:]
                self.sram[addr : addr + len(payload)] = payload
        elif op == 0x30:
            self.backlight = b[0]
        elif op == 0x3D:
            pass  # "update" is a no-op: there is no back buffer to flip

    def _text(self, b: bytes) -> None:
        flags, fg, bg, x, y = struct.unpack(">BHHHH", b[:9])
        cw, ch = p.FONTS[flags & 0x0F]
        show_bg = bool(flags & 0x40)
        fgc, bgc = _rgb(fg), _rgb(bg)
        for i, c in enumerate(b[9:].decode("ascii", "replace")):
            cx = x + i * cw
            if show_bg:
                self.back.paste(bgc, (cx, y, cx + cw, y + ch))
            self.back.paste(fgc, (cx, y), _glyph(c, cw, ch))
