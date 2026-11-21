"""Manual temperature and motion controls from the home menu."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from screenshots import st

from dwinui.pages import CCW, CLICK, CW, LONG
from dwinui.ui import UI, home_entries

HOMED = {"toolhead": {"homed_axes": "xyz", "axis_minimum": [0, 0, 0, 0],
                      "axis_maximum": [235, 235, 250, 0]},
         "gcode_move": {"gcode_position": [100, 100, 5, 0], "homing_origin": [0, 0, 0, 0]}}


class Recorder:
    def __init__(self):
        self.scripts = []

    async def gcode(self, script):
        self.scripts.append(script)


def drive(state, keys):
    """Press `keys` on the home screen; return (scripts sent, final UI)."""
    async def go():
        svc = Recorder()
        ui = UI(svc, lambda: None)
        for k in keys:
            ui.key(k, state)
        for _ in range(3):
            await asyncio.sleep(0)
        return svc.scripts, ui
    return asyncio.run(go())


def row(state, label):
    return [r[0] for r in home_entries(state)].index(label)


def test_home_has_manual_controls_and_no_petg():
    labels = [r[0] for r in home_entries(st())]
    assert {"NOZZLE", "BED", "MOVE"} <= set(labels)
    assert "PREHEAT PETG" not in labels


def test_nozzle_from_off_starts_at_a_useful_temperature():
    s = st()
    scripts, _ = drive(s, [CW] * row(s, "NOZZLE") + [CLICK, CLICK])
    assert scripts == ["M104 S200"]


def test_bed_target_adjusts_from_current():
    s = st(heater_bed={"temperature": 50.0, "target": 60.0, "power": 0.2})
    scripts, _ = drive(s, [CW] * row(s, "BED") + [CLICK, CW, CLICK])
    assert scripts == ["M140 S61"]


def test_jog_x_moves_live_and_step_cycles():
    s = st(**HOMED)
    keys = [CW] * row(s, "MOVE") + [CLICK, CW, CW, CLICK]  # MOVE > MOVE X
    keys += [CW, CW, CLICK, CCW]  # two 1 mm steps, switch to 0.1 mm, one back
    scripts, _ = drive(s, keys)
    assert scripts == ["G90\nG1 X101.000 F3000", "G90\nG1 X102.000 F3000",
                       "G90\nG1 X101.900 F3000"]


def test_jog_stops_at_axis_limit():
    s = st(**HOMED)
    s.merge({"gcode_move": {"gcode_position": [234.5, 100, 5, 0]}})
    scripts, _ = drive(s, [CW] * row(s, "MOVE") + [CLICK, CW, CW, CLICK, CW, CW])
    assert scripts == ["G90\nG1 X235.000 F3000"]


def test_unhomed_axis_homes_instead_of_jogging():
    s = st(**HOMED)
    s.merge({"toolhead": {"homed_axes": "xy"}})
    scripts, ui = drive(s, [CW] * row(s, "MOVE") + [CLICK] + [CW] * 4 + [CLICK])
    assert scripts == ["G28 Z"]
    assert ui.view(s).screen == "menu:MOVE"


def test_extrude_needs_hot_nozzle():
    keys = [CW] * 5 + [CLICK] + [CW] * 5 + [CLICK, CW, LONG]
    cold = st(**HOMED)
    scripts, _ = drive(cold, keys)
    assert scripts == []
    hot = st(**HOMED, extruder={"temperature": 210.0, "target": 210.0, "power": 0.3})
    scripts, _ = drive(hot, keys)
    assert scripts == ["M83\nG1 E1.000 F300"]
