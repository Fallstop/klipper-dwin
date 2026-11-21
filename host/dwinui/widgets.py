"""Retained-mode widgets. Each knows its bounds, which pixels it paints,
and how to encode itself as DWIN packets."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from . import protocol as p

if TYPE_CHECKING:
    from .render import Renderer

DEGREE = "°"


class Widget:
    key: str

    def sig(self) -> tuple:
        raise NotImplementedError

    def bbox(self) -> tuple[int, int, int, int]:
        raise NotImplementedError

    def encode(self, prev: Widget | None, r: Renderer) -> bytes:
        raise NotImplementedError

    def opaque(self) -> list[tuple[int, int, int, int]]:
        """Rects this widget fully paints when drawn."""
        return [self.bbox()]

    def ink(self, bg: int) -> list[tuple[int, int, int, int]]:
        """Rects that may differ from the page background once drawn."""
        return [self.bbox()]


@dataclass
class Fill(Widget):
    key: str
    x0: int
    y0: int
    x1: int
    y1: int
    color: int

    def sig(self):
        return (self.x0, self.y0, self.x1, self.y1, self.color)

    def bbox(self):
        return (self.x0, self.y0, self.x1, self.y1)

    def encode(self, prev, r):
        return p.fill(self.color, *self.bbox())

    def ink(self, bg):
        return [] if self.color == bg else [self.bbox()]


@dataclass
class Frame(Widget):
    """1px outline."""

    key: str
    x0: int
    y0: int
    x1: int
    y1: int
    color: int

    def sig(self):
        return (self.x0, self.y0, self.x1, self.y1, self.color)

    def bbox(self):
        return (self.x0, self.y0, self.x1, self.y1)

    def encode(self, prev, r):
        return p.rect(0, self.color, *self.bbox())

    def opaque(self):
        return []


@dataclass
class Text(Widget):
    """Fixed-width text field. Padding to `width` chars lets a changed value
    overwrite the old one in a single packet, without a clear first."""

    key: str
    x: int
    y: int
    font: int
    s: str
    fg: int
    bg: int
    width: int | None = None
    align: str = "left"

    def _cells(self) -> str:
        s = self.s
        if self.width is None:
            return s
        s = s[: self.width]
        if self.align == "right":
            return s.rjust(self.width)
        if self.align == "center":
            pad = self.width - len(s)
            return " " * (pad // 2) + s + " " * (pad - pad // 2)
        return s.ljust(self.width)

    def sig(self):
        return (self.x, self.y, self.font, self._cells(), self.fg, self.bg)

    def bbox(self):
        cw, ch = p.FONTS[self.font]
        n = self.width if self.width is not None else len(self.s)
        return (self.x, self.y, self.x + cw * n - 1, self.y + ch - 1)

    def ink(self, bg):
        if self.bg != bg:
            return [self.bbox()]
        cells = self._cells()
        body = cells.strip(" ")
        if not body:
            return []
        cw, ch = p.FONTS[self.font]
        first = len(cells) - len(cells.lstrip(" "))
        return [(self.x + first * cw, self.y, self.x + (first + len(body)) * cw - 1, self.y + ch - 1)]

    def encode(self, prev, r):
        cells = self._cells()
        out = bytearray(p.text(self.font, self.fg, self.bg, self.x, self.y,
                               cells.replace(DEGREE, " ")))
        # The ROM fonts are ASCII-only, so the degree sign is drawn.
        cw, ch = p.FONTS[self.font]
        i = cells.find(DEGREE)
        while i != -1:
            out += _degree(self.x + i * cw, self.y, cw, ch, self.fg)
            i = cells.find(DEGREE, i + 1)
        return bytes(out)


def _degree(x: int, y: int, cw: int, ch: int, color: int) -> bytes:
    """A ring hugging the left of its cell, so it sits next to the digits."""
    size = max(3, cw // 3)
    x += max(1, cw // 8)
    y += ch // 6
    if size < 7:
        return p.rect(0, color, x, y, x + size - 1, y + size - 1)
    dot = max(2, size // 4)
    r = (size - dot) / 2
    pts = []
    for k in range(16):
        a = 2 * math.pi * k / 16
        pt = (round(x + r + r * math.cos(a)), round(y + r + r * math.sin(a)))
        if pt not in pts:
            pts.append(pt)
    return p.points(color, dot, pts)


@dataclass
class Bar(Widget):
    """Horizontal bar; an update draws only the stretch that changed."""

    key: str
    x0: int
    y0: int
    x1: int
    y1: int
    frac: float
    fg: int
    track: int

    def _end(self) -> int:
        f = min(1.0, max(0.0, self.frac))
        return self.x0 + round((self.x1 - self.x0 + 1) * f) - 1

    def sig(self):
        return (self.x0, self.y0, self.x1, self.y1, self._end(), self.fg, self.track)

    def bbox(self):
        return (self.x0, self.y0, self.x1, self.y1)

    def encode(self, prev, r):
        end = self._end()
        same_geom = (isinstance(prev, Bar) and prev.bbox() == self.bbox()
                     and (prev.fg, prev.track) == (self.fg, self.track))
        if same_geom:
            old = prev._end()
            if end > old:
                return p.fill(self.fg, old + 1, self.y0, end, self.y1)
            return p.fill(self.track, end + 1, self.y0, old, self.y1)
        out = bytearray()
        if end >= self.x0:
            out += p.fill(self.fg, self.x0, self.y0, end, self.y1)
        if end < self.x1:
            out += p.fill(self.track, end + 1, self.y0, self.x1, self.y1)
        return bytes(out)


@dataclass
class Picture(Widget):
    """A baseline JPEG placed via panel SRAM (opcode 0x31 then 0x24)."""

    key: str
    x: int
    y: int
    w: int
    h: int
    jpeg: bytes = field(repr=False)
    addr: int = 0

    def digest(self) -> str:
        return hashlib.blake2s(self.jpeg, digest_size=8).hexdigest()

    def sig(self):
        return (self.x, self.y, self.w, self.h, self.addr, self.digest())

    def bbox(self):
        return (self.x, self.y, self.x + self.w - 1, self.y + self.h - 1)

    def encode(self, prev, r):
        out = bytearray()
        d = self.digest()
        if r.sram.get(self.addr) != d:
            for pkt in p.sram_write(self.addr, self.jpeg):
                out += pkt
            r.sram[self.addr] = d
        out += p.sram_icon(self.x, self.y, self.addr)
        return bytes(out)


@dataclass
class Group(Widget):
    """Overlapping widgets that must redraw together (e.g. a highlighted row)."""

    key: str
    children: list[Widget]

    def sig(self):
        return tuple((type(c).__name__, c.sig()) for c in self.children)

    def bbox(self):
        boxes = [c.bbox() for c in self.children]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))

    def encode(self, prev, r):
        return b"".join(c.encode(None, r) for c in self.children)

    def opaque(self):
        return [b for c in self.children for b in c.opaque()]

    def ink(self, bg):
        return [b for c in self.children for b in c.ink(bg)]


