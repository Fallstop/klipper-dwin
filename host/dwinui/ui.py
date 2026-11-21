"""Encoder-driven navigation. Pages form a stack on top of the state screens."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

from . import theme as t
from .motion import MoveMenu
from .pages import (  # noqa: F401
    CCW,
    CLICK,
    CW,
    LONG,
    ActionList,
    Confirm,
    Editor,
    FilesPage,
    MacrosPage,
    Page,
    Services,
    TuneMenu,
    bed_editor,
    nozzle_editor,
    tune_items,
)
from .render import DEGREE, Text
from .screens import status
from .screens.common import M
from .screens.status import View
from .state import PrinterState

MENU_TIMEOUT = 60.0  # menus fall back to the status screen after this much idle


def home_entries(st: PrinterState) -> list[tuple[str, str, str, str | None]]:
    """(label, value, script or page id, toast)."""
    def target(obj: str) -> str:
        v = st.get(obj, "target", 0.0)
        return f"{v:.0f}{DEGREE}" if v else "OFF"
    return [
        ("PRINT A FILE", ">", "@files", None),
        ("PREHEAT PLA", "215/60", "M104 S215\nM140 S60", "PREHEATING FOR PLA"),
        ("NOZZLE", target("extruder"), "@nozzle", None),
        ("BED", target("heater_bed"), "@bed", None),
        ("COOL DOWN", "", "TURN_OFF_HEATERS", "HEATERS OFF"),
        ("MOVE", ">", "@move", None),
        ("MACROS", ">", "@macros", None),
        ("SYSTEM", ">", "@system", None),
    ]


SYSTEM_ITEMS = [
    ("< BACK", "", "@back", None),
    ("RESTART KLIPPER", "", "RESTART", "RESTARTING KLIPPER"),
    ("FIRMWARE RESTART", "", "FIRMWARE_RESTART", "RESTARTING FIRMWARE"),
]
# Macros the menu leaves out: print-flow hooks and Mainsail's helpers.
HIDDEN_MACROS = {"PAUSE", "RESUME", "CANCEL_PRINT", "PRINT_START", "START_PRINT",
                 "PRINT_END", "END_PRINT"}


def alarm_actions() -> list[tuple[str, str]]:
    return [("FIRMWARE RESTART", ""), ("RESTART KLIPPER", "")]


class UI:
    def __init__(self, services: Services, on_change: Callable[[], None]) -> None:
        self.services = services
        self.on_change = on_change
        self.stack: list[Page] = []
        self.home_sel = 0
        self.alarm_sel = 0
        self.job_dismissed: str | None = None
        self.last_input = time.monotonic()
        self._toast: tuple[str, int, float] | None = None


    def push(self, page: Page) -> None:
        self.stack.append(page)

    def pop(self) -> None:
        if self.stack:
            self.stack.pop()

    def spawn(self, coro: Awaitable) -> None:
        async def wrapped():
            try:
                await coro
            finally:
                self.on_change()
        asyncio.get_running_loop().create_task(wrapped())

    def toast(self, text: str, color: int = t.FG, secs: float = 4.0) -> None:
        # Klipper errors put detail after a colon ("Must home axis first: 10.000 ...").
        if len(text) > 31 and ":" in text:
            text = text.split(":", 1)[0]
        self._toast = (text.upper(), color, time.monotonic() + secs)
        self.on_change()

    def run(self, script: str, feedback: str | None = None) -> None:
        """Run G-code; show `feedback` now and Klipper's error if it fails."""
        if feedback:
            self.toast(feedback, t.ACCENT)

        async def go():
            try:
                await self.services.gcode(script)
            except Exception as e:  # noqa: BLE001 - any failure becomes a toast
                self.toast(str(e).splitlines()[0] if str(e) else "COMMAND FAILED", t.ERR, 8.0)
        self.spawn(go())

    def act(self, target: str, feedback: str | None, st: PrinterState | None = None) -> None:
        pages = {"@files": FilesPage, "@macros": MacrosPage}
        if target == "@back":
            self.pop()
        elif target == "@system":
            self.push(ActionList("SYSTEM", SYSTEM_ITEMS))
        elif target == "@move":
            self.push(MoveMenu())
        elif target in ("@nozzle", "@bed") and st is not None:
            self.push((nozzle_editor if target == "@nozzle" else bed_editor)(st))
        elif target in pages:
            self.push(pages[target](self))
        else:
            self.run(target, feedback)


    def _job_visible(self, st: PrinterState) -> bool:
        if st.job in ("printing", "paused"):
            self.job_dismissed = None
            return True
        return st.job in ("complete", "cancelled", "error") and self.job_dismissed != st.filename

    def _base_view(self, st: PrinterState) -> View:
        if st.klippy in ("shutdown", "error"):
            self.stack.clear()
            return status.alarm(st, alarm_actions(), self.alarm_sel)
        if st.klippy != "ready":
            detail = st.klippy_message if st.connected else "Klipper is not running."
            return status.connecting(st, detail)
        if self.stack and time.monotonic() - self.last_input > MENU_TIMEOUT:
            self.stack.clear()
        if self.stack:
            return self.stack[-1].view(st)
        if self._job_visible(st):
            return status.job(st)
        return status.home(st, [(r[0], r[1]) for r in home_entries(st)], self.home_sel)

    def view(self, st: PrinterState) -> View:
        v = self._base_view(st)
        if self._toast and time.monotonic() < self._toast[2]:
            text, color, _ = self._toast
            footer = Text("footer", M, 458, t.F_LABEL, text, color, t.BG, width=31)
            v = View(v.screen, v.bg, [w for w in v.widgets if w.key != "footer"] + [footer])
        return v

    def key(self, key: str, st: PrinterState) -> None:
        self.last_input = time.monotonic()
        if st.klippy in ("shutdown", "error"):
            if key in (CW, CCW):
                self.alarm_sel = 1 - self.alarm_sel
            elif key == CLICK:
                self.run("FIRMWARE_RESTART" if self.alarm_sel == 0 else "RESTART", "RESTARTING")
            return
        if st.klippy != "ready":
            return
        if self.stack:
            self.stack[-1].key(key, st, self)
            return
        if self._job_visible(st):
            if key == CLICK:
                if st.job in ("printing", "paused"):
                    self.push(TuneMenu())
                else:
                    self.job_dismissed = st.filename
            return
        entries = home_entries(st)
        if key == CW:
            self.home_sel = min(len(entries) - 1, self.home_sel + 1)
        elif key == CCW:
            self.home_sel = max(0, self.home_sel - 1)
        elif key == CLICK:
            self.act(*entries[self.home_sel][2:], st=st)
