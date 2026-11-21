"""Screens driven by the encoder: menus, value editor, confirm, file picker."""

from __future__ import annotations

from .. import theme as t
from ..protocol import FONTS
from ..render import Bar, Fill, Picture, Text, Widget
from ..state import FileMeta
from ..thumbs import SLOT_DETAIL, to_jpeg
from .common import (
    M,
    W,
    band,
    fmt_dur,
    footer,
    header,
    list_rows,
    no_preview,
    short_name,
    wrap,
)
from .status import View

VISIBLE = 10


def menu(title: str, items: list[tuple[str, str]], selected: int, now: float,
         danger: set[int] | None = None) -> View:
    w: list[Widget] = header(title, t.ACCENT, now)
    w += list_rows("m", 50, items, selected, visible=VISIBLE, danger=danger)
    return View(f"menu:{title}", t.BG, w)


def editor(title: str, value: str, frac: float, lo: str, hi: str, was: str | None,
           reading: str | None, now: float) -> View:
    w: list[Widget] = header(title, t.ACCENT, now)
    chars = 6
    x = (W - FONTS[t.F_HUGE][0] * chars) // 2
    w += [
        Text("e.value", x, 160, t.F_HUGE, value, t.FG, t.BG, width=chars, align="center"),
        Text("e.was", 0, 236, t.F_BODY, was or "", t.DIM, t.BG, width=27, align="center"),
        Bar("e.bar", M, 280, W - M - 1, 287, frac, t.ACCENT, t.TRACK),
        Text("e.lo", M, 294, t.F_LABEL, lo, t.FAINT, t.BG, width=8),
        Text("e.hi", W - M - 64, 294, t.F_LABEL, hi, t.FAINT, t.BG, width=8, align="right"),
    ]
    if reading is not None:
        w += [
            Fill("e.rule", M, 340, W - M - 1, 340, t.RULE),
            Text("e.now.label", M, 360, t.F_LABEL, "NOW", t.DIM, t.BG),
            Text("e.now", W - M - 12 * 16, 356, t.F_VALUE, reading, t.FG, t.BG, width=16, align="right"),
        ]
    return View(f"edit:{title}", t.BG, w)


def confirm(title: str, body: str, options: list[str], selected: int, danger_index: int) -> View:
    w: list[Widget] = band(title, t.ERR)
    for i, ln in enumerate(wrap(body, 25, 6)):
        w.append(Text(f"c.{i}", M, 80 + i * 24, t.F_BODY, ln, t.FG, t.BG, width=25))
    w += list_rows("c.opt", 360, [(o, "") for o in options], selected, visible=len(options),
                   danger={danger_index})
    return View(f"confirm:{title}", t.BG, w)


def file_rows(entries: list[tuple[str, float | None]]) -> list[tuple[str, str]]:
    return [(short_name(name, 18), fmt_dur(est) if est else "") for name, est in entries]


def file_detail(meta: FileMeta, selected: int, now: float, loading: bool = False) -> View:
    w: list[Widget] = header("PRINT FILE", t.ACCENT, now)
    w.append(Text("d.name", M, 52, t.F_LABEL, short_name(meta.filename, 31), t.FG, t.BG, width=31))
    size, y = 160, 78
    x = (W - size) // 2
    if meta.thumbnail_png:
        w.append(Picture("d.thumb", x, y, size, size, to_jpeg(meta.thumbnail_png, size), SLOT_DETAIL))
    elif not loading:
        w += no_preview("d.thumb", x, y, size)

    def g(v, fmt):
        return fmt.format(v) if v else "--"

    rows = [
        ("TIME", fmt_dur(meta.estimated_time) if meta.estimated_time else "--"),
        ("FILAMENT", g(meta.filament_mm and meta.filament_mm / 1000, "{:.2f} m")
         + (f" {meta.filament_g:.0f} g" if meta.filament_g else "")),
        ("LAYER", g(meta.layer_height, "{:.2f} mm")),
        ("HEIGHT", g(meta.object_height, "{:.1f} mm")),
    ]
    for i, (label, value) in enumerate(rows):
        yy = 252 + i * 24
        w += [
            Text(f"d.l{i}", M, yy + 4, t.F_LABEL, label, t.DIM, t.BG),
            Text(f"d.v{i}", 100, yy, t.F_BODY, "" if loading else value, t.FG, t.BG, width=16),
        ]
    w.append(Fill("d.rule", 0, 356, W - 1, 356, t.RULE))
    w += list_rows("d.act", 368, [("PRINT", ""), ("BACK", "")], selected, visible=2)
    w.append(footer("LOADING..." if loading else (meta.slicer or ""), t.FAINT))
    return View("detail", t.BG, w)
