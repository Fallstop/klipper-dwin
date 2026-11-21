"""Shared layout pieces. Canvas is 272x480 portrait."""

from __future__ import annotations

import time

from .. import theme as t
from ..protocol import FONTS, WIDTH
from ..render import DEGREE, Bar, Fill, Frame, Group, Text, Widget

W = WIDTH
M = t.MARGIN
ROW_H = 40


def fmt_dur(sec: float | None) -> str:
    if sec is None:
        return "--"
    m = int(sec // 60)
    if m < 60:
        return f"{m}m"
    return f"{m // 60}h{m % 60:02d}"


def fmt_clock(epoch: float) -> str:
    return time.strftime("%H:%M", time.localtime(epoch))


def short_name(name: str, width: int) -> str:
    base = name.rsplit("/", 1)[-1]
    for ext in (".gcode", ".gco", ".g"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    if len(base) <= width:
        return base
    keep = width - 2
    return base[: keep - keep // 3] + ".." + base[-(keep // 3):]


def wrap(s: str, width: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    for para in s.splitlines() or [""]:
        cur = ""
        for word in para.split():
            while len(word) > width:
                if cur:
                    lines.append(cur)
                    cur = ""
                lines.append(word[:width])
                word = word[width:]
            if len(cur) + len(word) + (1 if cur else 0) > width:
                lines.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}" if cur else word
        lines.append(cur)
    return lines[:max_lines]


def header(title: str, color: int, now: float) -> list[Widget]:
    return [
        Fill("hdr.dot", M, 15, M + 9, 24, color),
        Text("hdr.title", M + 20, 10, t.F_BODY, title, color, t.BG, width=13),
        Text("hdr.clock", W - M - 50, 10, t.F_BODY, fmt_clock(now), t.FG, t.BG, width=5),
        Fill("hdr.rule", 0, 40, W - 1, 40, t.RULE),
    ]


def band(title: str, color: int) -> list[Widget]:
    """Full-width alarm header."""
    return [
        Fill("band.bg", 0, 0, W - 1, 47, color),
        Text("band.title", M, 12, t.F_VALUE, title, t.FG, color),
    ]


def rule(key: str, y: int) -> Widget:
    return Fill(key, M, y, W - M - 1, y, t.RULE)


def temp_value(temp: float, target: float) -> tuple[str, int]:
    s = f"{temp:.0f}{DEGREE}"
    if not target:
        return s, t.DIM
    return s, (t.HOT if target - temp > 2.0 else t.FG)


def temp_row(key: str, y: int, label: str, temp: float, target: float, power: float) -> list[Widget]:
    value, color = temp_value(temp, target)
    tgt = f"/{target:.0f}{DEGREE}" if target else " OFF"
    return [
        Text(f"{key}.label", M, y + 8, t.F_LABEL, label, t.DIM, t.BG),
        Text(f"{key}.value", 96, y, t.F_BIG, value, color, t.BG, width=4, align="right"),
        Text(f"{key}.target", 162, y + 8, t.F_BODY, tgt, t.DIM, t.BG, width=5),
        Bar(f"{key}.power", 228, y + 14, W - M - 1, y + 19, power, t.HOT, t.TRACK),
    ]


def stat(key: str, x: int, y: int, label: str, value: str, chars: int = 5, color: int = t.FG) -> list[Widget]:
    return [
        Text(f"{key}.label", x, y, t.F_LABEL, label, t.DIM, t.BG),
        Text(f"{key}.value", x, y + 18, t.F_VALUE, value, color, t.BG, width=chars),
    ]


def list_rows(key: str, y0: int, items: list[tuple[str, str]], selected: int,
              visible: int, danger: set[int] | None = None) -> list[Widget]:
    """Scrolling list. items are (label, right-hand value). The selected row
    is inverted (black on white) with an accent edge, the highest-contrast
    cursor the panel can show."""
    danger = danger or set()
    top = max(0, min(selected - visible // 2, len(items) - visible))
    out: list[Widget] = []
    label_chars = (W - 2 * M - 16) // FONTS[t.F_BODY][0]
    # Rows must not overlap the scrollbar, or a row redraw would erase it.
    x1 = W - 7 if len(items) > visible else W - 1
    for row in range(visible):
        i = top + row
        y = y0 + row * ROW_H
        if i >= len(items):
            out.append(Fill(f"{key}.{row}", 0, y, x1, y + ROW_H - 1, t.BG))
            continue
        label, value = items[i]
        sel = i == selected
        bg = (t.ERR if i in danger else t.FG) if sel else t.BG
        fg = t.FG if (sel and i in danger) else (t.BG if sel else (t.ERR if i in danger else t.FG))
        vfg = fg if sel else t.DIM
        room = label_chars - (len(value) + 1 if value else 0)
        kids: list[Widget] = [
            Fill("bg", 0, y, x1, y + ROW_H - 1, bg),
            Text("t", M + 12, y + 10, t.F_BODY, label[:room], fg, bg),
        ]
        if value:
            kids.append(Text("v", W - M - 4 - FONTS[t.F_BODY][0] * len(value), y + 10,
                             t.F_BODY, value, vfg, bg))
        if sel:
            kids.append(Fill("edge", 0, y, 5, y + ROW_H - 1, t.ACCENT if i not in danger else t.FG))
        else:
            kids.append(Fill("sep", M, y + ROW_H - 1, W - M - 1, y + ROW_H - 1, t.TRACK))
        out.append(Group(f"{key}.{row}", kids))
    if len(items) > visible:
        track_h = visible * ROW_H
        thumb_h = max(16, track_h * visible // len(items))
        ty = y0 + (track_h - thumb_h) * top // max(1, len(items) - visible)
        out.append(Group(f"{key}.scroll", [
            Fill("tr", W - 4, y0, W - 2, y0 + track_h - 1, t.TRACK),
            Fill("th", W - 4, ty, W - 2, ty + thumb_h - 1, t.DIM),
        ]))
    return out


def no_preview(key: str, x: int, y: int, size: int) -> list[Widget]:
    label = "NO PREVIEW"
    cw, ch = FONTS[t.F_SMALL]
    return [
        Frame(f"{key}.frame", x, y, x + size - 1, y + size - 1, t.RULE),
        Text(f"{key}.label", x + (size - cw * len(label)) // 2, y + (size - ch) // 2,
             t.F_SMALL, label, t.FAINT, t.BG),
    ]


def footer(text: str, color: int = t.FG) -> Widget:
    """Bottom line for printer messages (M117 etc.)."""
    return Text("footer", M, 458, t.F_LABEL, text, color, t.BG, width=31)
