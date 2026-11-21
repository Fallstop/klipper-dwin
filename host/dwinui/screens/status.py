"""Screens driven by printer state: home, job, alarm, connecting."""

from __future__ import annotations

from typing import NamedTuple

from .. import theme as t
from ..render import DEGREE, Bar, Fill, Picture, Text, Widget
from ..state import PrinterState
from ..thumbs import SLOT_JOB, to_jpeg
from .common import (
    M,
    W,
    band,
    fmt_clock,
    fmt_dur,
    footer,
    header,
    list_rows,
    no_preview,
    rule,
    short_name,
    stat,
    temp_row,
    temp_value,
    wrap,
)


class View(NamedTuple):
    screen: str
    bg: int
    widgets: list[Widget]


def _thumb(st: PrinterState, key: str, x: int, y: int, size: int, slot: int) -> list[Widget]:
    png = st.meta.thumbnail_png if st.meta else None
    if not png:
        return no_preview(key, x, y, size)
    return [Picture(key, x, y, size, size, to_jpeg(png, size), slot)]


def home(st: PrinterState, items: list[tuple[str, str]], selected: int) -> View:
    w: list[Widget] = header("READY", t.OK, st.now)
    col = (W - 2 * M) // 2
    for i, (obj, label) in enumerate((("extruder", "NOZZLE"), ("heater_bed", "BED"))):
        x = M + i * (col + 8)
        temp = st.get(obj, "temperature", 0.0)
        target = st.get(obj, "target", 0.0)
        value, color = temp_value(temp, target)
        w += [
            Text(f"{obj}.label", x, 54, t.F_LABEL, label, t.DIM, t.BG),
            Text(f"{obj}.value", x - 8, 74, t.F_HUGE, value.rstrip(DEGREE), color, t.BG,
                 width=3, align="right"),
            Text(f"{obj}.unit", x + 88, 78, t.F_BIG, DEGREE, color, t.BG),
            Text(f"{obj}.target", x, 142, t.F_LABEL,
                 f"TARGET {target:.0f}" if target else "OFF", t.DIM, t.BG, width=10),
            Bar(f"{obj}.power", x, 162, x + col - 9, 165, st.get(obj, "power", 0.0), t.HOT, t.TRACK),
        ]
    w.append(Fill("home.rule", 0, 176, W - 1, 176, t.RULE))
    w += list_rows("menu", 178, items, selected, visible=7)
    w.append(footer(st.message))
    return View("home", t.BG, w)


def job(st: PrinterState) -> View:
    state = st.job
    if state == "paused":
        title, color = "PAUSED", t.COOL
    elif st.heating:
        title, color = "HEATING", t.HOT
    elif state == "complete":
        title, color = "COMPLETE", t.OK
    elif state in ("cancelled", "error"):
        title, color = state.upper(), t.ERR
    else:
        title, color = "PRINTING", t.ACCENT
    done = state in ("complete", "cancelled", "error")

    w: list[Widget] = header(title, color, st.now)
    w.append(Text("job.name", M, 52, t.F_LABEL, short_name(st.filename, 31), t.FG, t.BG, width=31))
    w += _thumb(st, "job.thumb", M, 80, 128, SLOT_JOB)

    focus = st.heat_focus if st.heating else None
    if focus:
        # While heating, the number that matters is the lagging heater.
        label, temp, target = focus
        big, sign, frac = f"{temp:.0f}", DEGREE, min(1.0, temp / target)
        sub_label, sub = label, f"TO {target:.0f}{DEGREE}"
    else:
        cur, total = st.layers
        big = "100" if state == "complete" else str(int(st.progress * 100))
        sign, frac = "%", 1.0 if state == "complete" else st.progress
        sub_label, sub = "LAYER", f"{cur}/{total}" if cur is not None and total else "--"
    w += [
        Text("job.big", 148, 78, t.F_HUGE, big, t.OK if state == "complete" else t.FG, t.BG,
             width=3, align="right"),
        Text("job.sign", 244, 82 if sign == DEGREE else 106, t.F_BIG, sign, t.DIM, t.BG),
        Text("job.sub.label", 152, 156, t.F_LABEL, sub_label, t.DIM, t.BG, width=6),
        Text("job.sub", 152, 174, t.F_VALUE, sub, t.FG, t.BG, width=9),
        Bar("job.bar", M, 222, W - M - 1, 233, frac, color, t.TRACK),
    ]

    if done:
        fil = st.get("print_stats", "filament_used", 0.0) / 1000
        w += stat("t0", M, 248, "TOTAL", fmt_dur(st.get("print_stats", "total_duration", 0.0)))
        w += stat("t1", 106, 248, "PRINTING", fmt_dur(st.elapsed))
        w += stat("t2", 200, 248, "FILAMENT", f"{fil:.1f}m")
    else:
        rem = st.remaining
        eta = fmt_clock(st.now + rem) if rem is not None else "--:--"
        w += stat("t0", M, 248, "ELAPSED", fmt_dur(st.elapsed))
        w += stat("t1", 106, 248, "REMAIN", fmt_dur(rem))
        w += stat("t2", 200, 248, "ETA", eta)
    w.append(rule("job.rule1", 300))

    for i, (obj, label) in enumerate((("extruder", "NOZZLE"), ("heater_bed", "BED"))):
        w += temp_row(obj, 312 + i * 44, label, st.get(obj, "temperature", 0.0),
                      st.get(obj, "target", 0.0), st.get(obj, "power", 0.0))
    w.append(rule("job.rule2", 400))

    speed = st.get("gcode_move", "speed_factor", 1.0) * 100
    flow = st.get("gcode_move", "extrude_factor", 1.0) * 100
    fan = st.get("fan", "speed", 0.0) * 100
    w += stat("f0", M, 408, "SPEED", f"{speed:.0f}%", 4)
    w += stat("f1", 106, 408, "FLOW", f"{flow:.0f}%", 4)
    w += stat("f2", 200, 408, "FAN", f"{fan:.0f}%", 4)
    w.append(footer(st.message))
    return View("job", t.BG, w)


def alarm(st: PrinterState, actions: list[tuple[str, str]], selected: int) -> View:
    title = "SHUTDOWN" if st.klippy == "shutdown" else "KLIPPER ERROR"
    w: list[Widget] = band(title, t.ERR)
    w.append(Text("band.clock", W - M - 50, 14, t.F_BODY, fmt_clock(st.now), t.FG, t.ERR))
    msg = st.klippy_message or "No message from Klipper."
    for i, ln in enumerate(wrap(msg, 31, 14)):
        w.append(Text(f"msg.{i}", M, 64 + i * 20, t.F_LABEL, ln, t.FG, t.BG, width=31))
    w += list_rows("act", 376, actions, selected, visible=2)
    return View("alarm", t.BG, w)


def connecting(st: PrinterState, detail: str) -> View:
    title = "STARTING" if st.connected else "NO KLIPPER"
    w: list[Widget] = [
        Text("c.logo", (W - 16 * 7) // 2, 190, t.F_BIG, "KLIPPER", t.FG, t.BG),
        Fill("c.bar", (W - 112) // 2, 232, (W + 112) // 2 - 1, 235, t.ACCENT),
        Text("c.state", 0, 252, t.F_BODY, title, t.DIM, t.BG, width=27, align="center"),
    ]
    for i, ln in enumerate(wrap(detail, 31, 6)):
        w.append(Text(f"c.d{i}", M, 300 + i * 20, t.F_LABEL, ln, t.FAINT, t.BG, width=31, align="center"))
    return View("connecting", t.BG, w)
