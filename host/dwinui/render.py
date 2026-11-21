"""Retained-mode widgets with per-widget diffing.

Each frame is a list of keyed widgets. Only widgets whose content changed
are re-encoded, so a typical once-a-second print update costs well under
200 bytes on the wire instead of a full redraw.

The T5UIC1 has no back buffer: every packet lands on the glass as it
arrives. So nothing is blanked and then redrawn. New content is painted
over the old, and only areas that end up as background get filled.
"""

from __future__ import annotations

import itertools

from . import protocol as p
from .widgets import DEGREE, Bar, Fill, Frame, Group, Picture, Text, Widget  # noqa: F401

Rect = tuple[int, int, int, int]


def _hits(a: Rect, b: Rect) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _runs(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _region(add: list[Rect], cut: list[Rect]) -> list[Rect]:
    """The area of `add` minus `cut`, as few rects as a band sweep gives:
    split at every horizontal edge, do interval maths per band, then merge
    identical runs down consecutive bands."""
    ys = sorted({y for r in add for y in (r[1], r[3] + 1)}
                | {y for r in cut for y in (r[1], r[3] + 1)})
    out: list[Rect] = []
    open_: dict[tuple[int, int], int] = {}  # run -> top y
    for y0, y1 in itertools.pairwise(ys):
        keep = _runs([(r[0], r[2]) for r in add if r[1] <= y0 <= r[3]])
        for c0, c1 in _runs([(r[0], r[2]) for r in cut if r[1] <= y0 <= r[3]]):
            keep = [piece for a, b in keep for piece in
                    ([(a, b)] if c1 < a or c0 > b else
                     [x for x in ((a, c0 - 1), (c1 + 1, b)) if x[0] <= x[1]])]
        cur = set(keep)
        for run in [r for r in open_ if r not in cur]:
            out.append((run[0], open_.pop(run), run[1], y0 - 1))
        for run in keep:
            open_.setdefault(run, y0)
    end = ys[-1] if ys else 0
    out += [(a, top, b, end - 1) for (a, b), top in open_.items()]
    return out


class Renderer:
    def __init__(self, defer_uploads: bool = False) -> None:
        self.bg: int | None = None
        self.bare: list[Rect] = []  # last frame's background fills, for tests
        self.prev: dict[str, Widget] = {}
        self.sram: dict[int, str] = {}  # SRAM address -> digest of the JPEG stored there
        # With defer_uploads, pictures not yet in SRAM render as background and
        # their upload is handed out piecemeal by take_upload(), so it can't hold
        # up interactive frames.
        self.defer_uploads = defer_uploads
        self.uploads: dict[int, tuple[str, list[bytes]]] = {}  # addr -> (digest, packets left)

    def invalidate(self) -> None:
        """Forget panel state (after the panel or MCU reset)."""
        self.bg = None
        self.prev = {}
        self.sram = {}
        self.uploads = {}

    def _stage(self, widgets: list[Widget]) -> list[Widget]:
        wanted = {}
        out: list[Widget] = []
        for w in widgets:
            if not (self.defer_uploads and isinstance(w, Picture)) or self.sram.get(w.addr) == w.digest():
                out.append(w)
                continue
            d = w.digest()
            wanted[w.addr] = d
            if self.uploads.get(w.addr, ("",))[0] != d:
                self.sram.pop(w.addr, None)  # about to be overwritten
                self.uploads[w.addr] = (d, p.sram_write(w.addr, w.jpeg))
            out.append(Fill(w.key, *w.bbox(), self.bg))
        for addr in [a for a in self.uploads if wanted.get(a) != self.uploads[a][0]]:
            del self.uploads[addr]  # left the page; SRAM there is now unknown
        return out

    def take_upload(self, budget: int) -> tuple[bytes, bool]:
        """Next whole SRAM packets (at least one) up to `budget` bytes, and
        whether that finished a picture (so a redraw can show it)."""
        addr = next(iter(self.uploads))
        digest, pkts = self.uploads[addr]
        out = bytearray()
        while pkts and (not out or len(out) + len(pkts[0]) <= budget):
            out += pkts.pop(0)
        if pkts:
            return bytes(out), False
        del self.uploads[addr]
        self.sram[addr] = digest
        return bytes(out), True

    def frame(self, screen: str, bg: int, widgets: list[Widget]) -> bytes:
        out = bytearray()
        prev = self.prev
        if bg != self.bg:
            out += p.clear(bg)
            prev = {}
            self.bg = bg
        widgets = self._stage(widgets)

        # Pair each widget with what's already on the glass: same key and
        # content, else identical content under another key (e.g. a header
        # shared by two screens), else same key with changed content.
        kept: set[str] = set()
        match: dict[str, Widget] = {}
        for w in widgets:
            old = prev.get(w.key)
            if old is not None and type(old) is type(w) and old.sig() == w.sig():
                kept.add(w.key)
                match[w.key] = old
        by_sig: dict[tuple, list[str]] = {}
        for k, o in prev.items():
            if k not in kept:
                by_sig.setdefault((type(o), o.sig()), []).append(k)
        plan: list[tuple[Widget, Widget | None, bool]] = []  # (widget, old, unchanged)
        for w in widgets:
            if w.key in match:
                plan.append((w, match[w.key], True))
                continue
            twins = by_sig.get((type(w), w.sig()))
            if twins:
                kept.add(twins.pop())
                plan.append((w, None, True))
                continue
            old = prev.get(w.key)
            plan.append((w, old if old is not None and w.key not in kept else None, False))

        # Only ink of widgets not kept is stale: bg-coloured fills and padded
        # spaces already look like background. Stale ink that no new opaque
        # widget covers is filled first; it ends up as background anyway.
        stale = [(k, b) for k, w in prev.items() if k not in kept for b in w.ink(bg)]
        bare = _region([b for _, b in stale], [c for w in widgets for c in w.opaque()])
        for b in bare:
            out += p.fill(bg, *b)
        self.bare = bare

        # Draw in z-order. A kept widget is redrawn if stale pixels or an
        # earlier redraw touched it; a changed one uses delta encoding only
        # when nothing else disturbed it.
        damage: list[Rect] = []
        for w, old, unchanged in plan:
            box = w.bbox()
            foreign = [b for k, b in stale if not (old is not None and k == w.key)] + damage
            touched = any(_hits(box, b) for b in foreign)
            if unchanged and not touched:
                continue
            out += w.encode(None if unchanged or touched else old, self)
            damage.append(box)

        self.prev = {w.key: w for w in widgets}
        if out:
            out += p.update()
        return bytes(out)
