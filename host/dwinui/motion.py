"""Manual motion: the MOVE menu and live jogging from the knob."""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import theme as t
from .pages import CCW, CLICK, CW, LONG, ListPage, Page
from .render import DEGREE
from .screens import menus
from .screens.status import View
from .state import PrinterState

if TYPE_CHECKING:
    from .ui import UI

AXES = "XYZ"
STEPS = (10.0, 1.0, 0.1)
FEED = {"X": 3000, "Y": 3000, "Z": 300, "E": 300}  # mm/min; printer.cfg caps Z at 5 mm/s
MIN_EXTRUDE_TEMP = 170.0  # Klipper's default min_extrude_temp
E_RANGE = 100.0  # bar span for "extruded this visit"


def _vec(st: PrinterState, obj: str, field: str) -> list[float]:
    return st.get(obj, field) or [0.0, 0.0, 0.0, 0.0]


def homed(st: PrinterState, axis: str) -> bool:
    return axis.lower() in (st.get("toolhead", "homed_axes") or "")


class MoveMenu(ListPage):
    title = "MOVE"

    def rows(self, st: PrinterState) -> list[tuple[str, str, str]]:
        pos = _vec(st, "gcode_move", "gcode_position")
        rows = [("< BACK", "", "back"), ("HOME ALL", "", "home")]
        for i, a in enumerate(AXES):
            rows.append((f"MOVE {a}", f"{pos[i]:.1f}" if homed(st, a) else "HOME FIRST", a))
        temp = st.get("extruder", "temperature", 0.0)
        rows.append(("EXTRUDE", f"{temp:.0f}{DEGREE}" if temp >= MIN_EXTRUDE_TEMP else "COLD", "E"))
        rows.append(("DISABLE MOTORS", "", "off"))
        return rows

    def items(self, st):
        return [(label, value) for label, value, _ in self.rows(st)]

    def pick(self, i, st, ui):
        what = self.rows(st)[i][2]
        if what == "back":
            ui.pop()
        elif what == "home":
            ui.run("G28", "HOMING")
        elif what == "off":
            ui.run("M84", "MOTORS OFF")
        elif what == "E" and st.get("extruder", "temperature", 0.0) < MIN_EXTRUDE_TEMP:
            ui.toast(f"HEAT NOZZLE TO {MIN_EXTRUDE_TEMP:.0f} FIRST", t.ERR)
        elif what in AXES and not homed(st, what):
            ui.run(f"G28 {what}", f"HOMING {what}")
        else:
            ui.push(Jog(what, st))


class Jog(Page):
    """Each detent moves the axis at once. Push cycles the step size."""

    def __init__(self, axis: str, st: PrinterState) -> None:
        self.axis, self.step_i = axis, 1
        if axis == "E":
            self.target, self.lo, self.hi = 0.0, -E_RANGE, E_RANGE
            return
        i = AXES.index(axis)
        off = _vec(st, "gcode_move", "homing_origin")[i]
        # Limits are machine coordinates; moves are in G-code coordinates.
        self.lo = _vec(st, "toolhead", "axis_minimum")[i] - off
        self.hi = (st.get("toolhead", "axis_maximum") or [235.0, 235.0, 250.0])[i] - off
        self.target = min(self.hi, max(self.lo, _vec(st, "gcode_move", "gcode_position")[i]))

    @property
    def step(self) -> float:
        return STEPS[self.step_i]

    def reading(self, st: PrinterState) -> str | None:
        if self.axis == "E":
            return f"{st.get('extruder', 'temperature', 0.0):.1f}{DEGREE}"
        live = st.get("motion_report", "live_position")
        if not live:
            return None
        i = AXES.index(self.axis)
        return f"{live[i] - _vec(st, 'gcode_move', 'homing_origin')[i]:.2f}"

    def view(self, st: PrinterState) -> View:
        title = "EXTRUDE" if self.axis == "E" else f"MOVE {self.axis}"
        frac = (self.target - self.lo) / ((self.hi - self.lo) or 1)
        return menus.editor(title, f"{self.target:.{1 if self.step >= 1 else 2}f}", frac,
                            f"{self.lo:.0f}", f"{self.hi:.0f}", f"STEP {self.step:g} MM",
                            self.reading(st), st.now)

    def key(self, key: str, st: PrinterState, ui: UI) -> None:
        if key in (CW, CCW):
            new = self.target + self.step * (1 if key == CW else -1)
            new = round(min(self.hi, max(self.lo, new)), 3)
            delta, self.target = new - self.target, new
            if not delta:
                return
            if self.axis == "E":
                ui.run(f"M83\nG1 E{delta:.3f} F{FEED['E']}")
            else:
                ui.run(f"G90\nG1 {self.axis}{new:.3f} F{FEED[self.axis]}")
        elif key == CLICK:
            self.step_i = (self.step_i + 1) % len(STEPS)
        elif key == LONG:
            ui.pop()
