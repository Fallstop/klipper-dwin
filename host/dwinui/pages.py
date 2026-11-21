"""Navigation pages pushed onto the UI stack."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from . import theme as t
from .render import DEGREE
from .screens import menus
from .screens.status import View
from .state import FileMeta, PrinterState

if TYPE_CHECKING:
    from .ui import UI

CW, CCW, CLICK, LONG = "cw", "ccw", "click", "long"
NOZZLE_MAX, BED_MAX = 250, 120  # printer.cfg max_temp: 250 / 130


class Services(Protocol):
    async def gcode(self, script: str) -> None: ...
    async def list_files(self) -> list[tuple[str, float | None]]: ...
    async def file_meta(self, filename: str) -> FileMeta: ...
    async def macros(self) -> list[str]: ...


def tune_entries(st: PrinterState) -> list[tuple[str, str, str]]:
    """(id, label, value). Paused jobs lead with RESUME."""
    g = st.get
    z = (g("gcode_move", "homing_origin") or [0, 0, 0])[2]
    rows = [
        ("speed", "SPEED", f"{g('gcode_move', 'speed_factor', 1.0) * 100:.0f}%"),
        ("flow", "FLOW", f"{g('gcode_move', 'extrude_factor', 1.0) * 100:.0f}%"),
        ("nozzle", "NOZZLE", f"{g('extruder', 'target', 0.0):.0f}{DEGREE}"),
        ("bed", "BED", f"{g('heater_bed', 'target', 0.0):.0f}{DEGREE}"),
        ("fan", "FAN", f"{g('fan', 'speed', 0.0) * 100:.0f}%"),
        ("z", "Z OFFSET", f"{z:+.2f}"),
    ]
    if st.job == "paused":
        rows.insert(0, ("resume", "RESUME", ""))
    else:
        rows.append(("pause", "PAUSE", ""))
    return rows + [("cancel", "CANCEL PRINT", ""), ("back", "< BACK", "")]


def tune_items(st: PrinterState) -> list[tuple[str, str]]:
    return [(label, value) for _id, label, value in tune_entries(st)]


class Page:
    def view(self, st: PrinterState) -> View:
        raise NotImplementedError

    def key(self, key: str, st: PrinterState, ui: UI) -> None:
        raise NotImplementedError


class ListPage(Page):
    title = ""

    def __init__(self) -> None:
        self.sel = 0

    def items(self, st: PrinterState) -> list[tuple[str, str]]:
        raise NotImplementedError

    def pick(self, i: int, st: PrinterState, ui: UI) -> None:
        raise NotImplementedError

    def danger(self, st: PrinterState) -> set[int]:
        return set()

    def view(self, st):
        return menus.menu(self.title, self.items(st), self.sel, st.now, self.danger(st))

    def key(self, key, st, ui):
        n = len(self.items(st))
        if key == CW:
            self.sel = min(n - 1, self.sel + 1)
        elif key == CCW:
            self.sel = max(0, self.sel - 1)
        elif key == CLICK and n:
            self.pick(self.sel, st, ui)
        elif key == LONG:
            ui.pop()


class ActionList(ListPage):
    """Static list of (label, value, script-or-@page, toast) rows."""

    def __init__(self, title: str, rows: list) -> None:
        super().__init__()
        self.title, self.rows = title, rows

    def items(self, st):
        return [(r[0], r[1]) for r in self.rows]

    def pick(self, i, st, ui):
        ui.act(*self.rows[i][2:], st=st)


class Editor(Page):
    """Turn to change, push to apply. Fast spins move in 5x steps."""

    def __init__(self, title, value, lo, hi, step, suffix, apply: Callable[[float], str],
                 reading: Callable[[PrinterState], str | None] = lambda st: None, decimals=0,
                 initial: float | None = None):
        self.title, self.start, self.lo, self.hi = title, value, lo, hi
        self.value = value if initial is None else initial
        self.step, self.suffix, self.apply, self.reading, self.decimals = step, suffix, apply, reading, decimals
        self._last = 0.0

    def _fmt(self, v: float) -> str:
        sign = "+" if self.lo < 0 and v > 0 else ""
        return f"{sign}{v:.{self.decimals}f}{self.suffix}"

    def view(self, st):
        frac = (self.value - self.lo) / (self.hi - self.lo)
        was = None if self.value == self.start else f"WAS {self._fmt(self.start)}"
        return menus.editor(self.title, self._fmt(self.value), frac, self._fmt(self.lo),
                            self._fmt(self.hi), was, self.reading(st), st.now)

    def key(self, key, st, ui):
        if key in (CW, CCW):
            now = time.monotonic()
            mult = 5 if now - self._last < 0.06 else 1
            self._last = now
            delta = self.step * mult * (1 if key == CW else -1)
            self.value = round(min(self.hi, max(self.lo, self.value + delta)), 3)
        elif key == CLICK:
            if self.value != self.start:
                ui.run(self.apply(self.value), f"{self.title} {self._fmt(self.value)}")
            ui.pop()
        elif key == LONG:
            ui.pop()


def heater_editor(st: PrinterState, obj: str, title: str, cmd: str, hi: int, default: int) -> Editor:
    """Starts at the current target, or at `default` when the heater is off."""
    target = st.get(obj, "target", 0.0)
    return Editor(title, target, 0, hi, 1, DEGREE, lambda v: f"{cmd} S{v:.0f}",
                  lambda s: f"{s.get(obj, 'temperature', 0.0):.1f}{DEGREE}", initial=target or default)


def nozzle_editor(st: PrinterState) -> Editor:
    return heater_editor(st, "extruder", "NOZZLE", "M104", NOZZLE_MAX, 200)


def bed_editor(st: PrinterState) -> Editor:
    return heater_editor(st, "heater_bed", "BED", "M140", BED_MAX, 60)


class Confirm(Page):
    def __init__(self, title, body, options, danger, on_pick: Callable[[int, UI], None]):
        self.title, self.body, self.options, self.danger, self.on_pick = title, body, options, danger, on_pick
        self.sel = 0

    def view(self, st):
        return menus.confirm(self.title, self.body, self.options, self.sel, self.danger)

    def key(self, key, st, ui):
        if key in (CW, CCW):
            self.sel = max(0, min(len(self.options) - 1, self.sel + (1 if key == CW else -1)))
        elif key == CLICK:
            ui.pop()
            self.on_pick(self.sel, ui)
        elif key == LONG:
            ui.pop()


class TuneMenu(ListPage):
    title = "TUNE"

    def items(self, st):
        return tune_items(st)

    def danger(self, st):
        return {i for i, e in enumerate(tune_entries(st)) if e[0] == "cancel"}

    def pick(self, i, st, ui):
        g = st.get
        which = tune_entries(st)[i][0]
        if which == "speed":
            ui.push(Editor("SPEED", g("gcode_move", "speed_factor", 1.0) * 100, 10, 300, 5, "%",
                           lambda v: f"M220 S{v:.0f}"))
        elif which == "flow":
            ui.push(Editor("FLOW", g("gcode_move", "extrude_factor", 1.0) * 100, 50, 150, 1, "%",
                           lambda v: f"M221 S{v:.0f}"))
        elif which == "nozzle":
            ui.push(nozzle_editor(st))
        elif which == "bed":
            ui.push(bed_editor(st))
        elif which == "fan":
            ui.push(Editor("FAN", g("fan", "speed", 0.0) * 100, 0, 100, 5, "%",
                           lambda v: f"M106 S{v * 2.55:.0f}"))
        elif which == "z":
            z = (g("gcode_move", "homing_origin") or [0, 0, 0])[2]
            ui.push(Editor("Z OFFSET", z, -2, 2, 0.01, "",
                           lambda v: f"SET_GCODE_OFFSET Z={v:.3f} MOVE=1", decimals=2))
        elif which in ("pause", "resume"):
            ui.pop()
            ui.run(which.upper(), "PAUSING" if which == "pause" else "RESUMING")
        elif which == "cancel":
            ui.push(Confirm("CANCEL PRINT?",
                            "The print stops and the heaters turn off. This cannot be undone.",
                            ["KEEP PRINTING", "CANCEL PRINT"], 1,
                            lambda k, u: (u.pop(), u.run("CANCEL_PRINT", "CANCELLING"))
                            if k == 1 else None))
        else:
            ui.pop()


class AsyncList(ListPage):
    """A list filled by a background load; shows LOADING / empty rows."""

    empty = "NOTHING HERE"

    def __init__(self, ui: UI) -> None:
        super().__init__()
        self.entries: list | None = None
        ui.spawn(self._load(ui))

    async def _load(self, ui: UI) -> None:
        try:
            self.entries = await self.fetch(ui)
        except Exception as e:  # noqa: BLE001 - any failure becomes a toast
            self.entries = []
            ui.toast(f"LOAD FAILED: {e}", t.ERR)

    async def fetch(self, ui: UI) -> list:
        raise NotImplementedError

    def rows(self) -> list[tuple[str, str]]:
        raise NotImplementedError

    def items(self, st):
        if self.entries is None:
            return [("< BACK", ""), ("LOADING...", "")]
        return [("< BACK", "")] + (self.rows() if self.entries else [(self.empty, "")])

    def pick(self, i, st, ui):
        if i == 0:
            ui.pop()
        elif self.entries:
            self.open(self.entries[i - 1], ui)

    def open(self, entry, ui: UI) -> None:
        raise NotImplementedError


class FilesPage(AsyncList):
    title, empty = "FILES", "NO G-CODE FILES"

    async def fetch(self, ui):
        return await ui.services.list_files()

    def rows(self):
        return menus.file_rows(self.entries)

    def open(self, entry, ui):
        ui.push(DetailPage(ui, entry[0]))


class MacrosPage(AsyncList):
    title, empty = "MACROS", "NO MACROS"

    async def fetch(self, ui):
        return await ui.services.macros()

    def rows(self):
        return [(m.replace("_", " "), "") for m in self.entries]

    def open(self, entry, ui):
        ui.run(entry, f"RUNNING {entry}")


class DetailPage(Page):
    def __init__(self, ui: UI, filename: str) -> None:
        self.meta: FileMeta | None = None
        self.filename = filename
        self.sel = 0
        ui.spawn(self._load(ui))

    async def _load(self, ui: UI) -> None:
        self.meta = await ui.services.file_meta(self.filename)

    def view(self, st):
        return menus.file_detail(self.meta or FileMeta(self.filename), self.sel, st.now,
                                 loading=self.meta is None)

    def key(self, key, st, ui):
        if key in (CW, CCW):
            self.sel = 1 - self.sel
        elif key == CLICK:
            if self.sel == 0:
                ui.run(f'SDCARD_PRINT_FILE FILENAME="{self.filename}"', "STARTING PRINT")
                ui.stack.clear()
            else:
                ui.pop()
        elif key == LONG:
            ui.pop()


