"""Render every screen through the byte-level emulator into PNGs.

    uv run python tools/screenshots.py [out_dir]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sample_model import vase_png

from dwinui.emulator import Emulator
from dwinui.fallback import FALLBACK_SCREENS
from dwinui.motion import Jog, MoveMenu
from dwinui.render import (
    DEGREE,
    Renderer,
)
from dwinui.screens import menus, status
from dwinui.state import FileMeta, PrinterState
from dwinui.theme import ACCENT, ERR
from dwinui.ui import SYSTEM_ITEMS, UI, Editor, TuneMenu, alarm_actions

NOW = time.mktime((2026, 11, 21, 14, 32, 0, 0, 0, -1))
THUMB = vase_png()
META = FileMeta("twisted_vase_0.2mm_PLA_ENDER3V2_2h14m.gcode", estimated_time=8040,
                filament_mm=4210, filament_g=12.6, layer_height=0.2,
                first_layer_height=0.2, object_height=96.0,
                slicer="PrusaSlicer 2.9.2", thumbnail_png=THUMB)


def st(**over) -> PrinterState:
    s = PrinterState(connected=True, now=NOW, meta=META)
    s.merge({
        "webhooks": {"state": "ready", "state_message": "Printer is ready"},
        "print_stats": {"state": "standby", "filename": "", "print_duration": 0,
                        "total_duration": 0, "filament_used": 0, "info": {}},
        "extruder": {"temperature": 24.0, "target": 0.0, "power": 0.0},
        "heater_bed": {"temperature": 26.3, "target": 0.0, "power": 0.0},
        "gcode_move": {"speed_factor": 1.0, "extrude_factor": 1.0, "gcode_position": [0, 0, 0, 0]},
        "fan": {"speed": 0.0},
        "display_status": {"progress": 0.0, "message": None},
    })
    for k, v in over.items():
        s.merge({k: v})
    return s


def printing(prog: float, z: float) -> PrinterState:
    el = 8040 * prog * 1.04
    return st(print_stats={"state": "printing", "filename": META.filename,
                           "print_duration": el, "total_duration": el + 95},
              display_status={"progress": prog},
              extruder={"temperature": 214.6, "target": 215.0, "power": 0.42},
              heater_bed={"temperature": 60.1, "target": 60.0, "power": 0.18},
              gcode_move={"speed_factor": 1.0, "extrude_factor": 1.0, "gcode_position": [0, 0, z, 0]},
              fan={"speed": 1.0})


class _NoServices:
    async def gcode(self, script):
        pass


def views():
    ui = UI(_NoServices(), lambda: None)
    yield "01-home", ui.view(st())
    yield "02-heating", status.job(st(
        print_stats={"state": "printing", "filename": META.filename, "print_duration": 0},
        extruder={"temperature": 148.2, "target": 215.0, "power": 1.0},
        heater_bed={"temperature": 60.0, "target": 60.0, "power": 0.3}))
    yield "03-printing", status.job(printing(0.47, 45.2))
    paused = printing(0.63, 60.4)
    paused.merge({"print_stats": {"state": "paused"},
                  "display_status": {"message": "Filament runout - load PLA"}})
    yield "04-paused", status.job(paused)
    s = printing(1.0, 96.0)
    s.merge({"print_stats": {"state": "complete", "filament_used": 4185.0,
                             "total_duration": 8460, "print_duration": 8352},
             "extruder": {"target": 0.0, "temperature": 182.0, "power": 0.0},
             "heater_bed": {"target": 0.0, "temperature": 51.0, "power": 0.0}})
    yield "05-complete", status.job(s)
    tune = TuneMenu()
    tune.sel = 2
    yield "06-tune", tune.view(printing(0.47, 45.2))
    yield "07-tune-paused", TuneMenu().view(paused)
    ed = Editor("NOZZLE", 215, 0, 250, 1, DEGREE, None,
                lambda s: f"{s.get('extruder', 'temperature', 0.0):.1f}{DEGREE}")
    ed.value = 220
    yield "08-edit-nozzle", ed.view(printing(0.47, 45.2))
    yield "09-files", menus.menu("FILES", [("< BACK", "")] + menus.file_rows(
        [(META.filename, 8040), ("benchy_0.16mm_PETG.gcode", 5520), ("cable_clip_x8.gcode", 2280),
         ("bed_level_test.gcode", 540), ("raspberry_pi_case_lid.gcode", 9900)]), 1, NOW)
    yield "10-file-detail", menus.file_detail(META, 0, NOW)
    yield "11-cancel", menus.confirm("CANCEL PRINT?",
                                     "The print stops and the heaters turn off. This cannot be undone.",
                                     ["KEEP PRINTING", "CANCEL PRINT"], 0, 1)
    ui.home_sel = 1
    ui.toast("PREHEATING FOR PLA", ACCENT)
    yield "12-home-toast", ui.view(st(extruder={"temperature": 31.0, "target": 215.0, "power": 1.0},
                                      heater_bed={"temperature": 27.5, "target": 60.0, "power": 1.0}))
    ui.toast("Must home axis first: 10.000 10.000 0.000 [0.000]", ERR)
    yield "13-home-error", ui.view(st())
    yield "14-macros", menus.menu("MACROS", [("< BACK", ""), ("LOAD FILAMENT", ""),
                                             ("UNLOAD FILAMENT", ""), ("BED MESH CALIBRATE", ""),
                                             ("CLEAN NOZZLE", "")], 1, NOW)
    yield "15-system", menus.menu("SYSTEM", [(r[0], r[1]) for r in SYSTEM_ITEMS], 1, NOW)
    sh = st(webhooks={"state": "shutdown",
                      "state_message": "MCU 'mcu' shutdown: ADC out of range\nThis generally occurs "
                                       "when a heater temperature exceeds its configured min_temp or "
                                       "max_temp."})
    yield "16-shutdown", status.alarm(sh, alarm_actions(), 0)
    yield "17-connecting", status.connecting(PrinterState(connected=False, now=NOW),
                                             "Klipper is not running.")
    here = st(toolhead={"homed_axes": "xy", "axis_minimum": [0, 0, 0, 0],
                        "axis_maximum": [235, 235, 250, 0]},
              gcode_move={"gcode_position": [117.5, 117.5, 10.0, 0], "homing_origin": [0, 0, 0, 0]},
              motion_report={"live_position": [112.25, 117.5, 10.0, 0]})
    move = MoveMenu()
    move.sel = 2
    yield "18-move", move.view(here)
    jog = Jog("X", here)
    jog.target = 122.5
    yield "19-jog-x", jog.view(here)


def render_one(view) -> tuple[Image.Image, int]:
    emu, r = Emulator(), Renderer()
    data = r.frame(view.screen, view.bg, view.widgets)
    emu.feed(data)
    return emu.screenshot(), len(data)


def sheet(images: list[tuple[str, Image.Image]], cols: int = 4) -> Image.Image:
    pad, label_h, scale = 24, 28, 1
    w, h = 272 * scale, 480 * scale
    rows = (len(images) + cols - 1) // cols
    out = Image.new("RGB", (pad + cols * (w + pad), pad + rows * (h + label_h + pad)), (18, 18, 18))
    d = ImageDraw.Draw(out)
    for i, (name, img) in enumerate(images):
        x = pad + (i % cols) * (w + pad)
        y = pad + (i // cols) * (h + label_h + pad)
        out.paste(img.resize((w, h), Image.NEAREST), (x, y))
        d.rectangle((x - 1, y - 1, x + w, y + h), outline=(60, 60, 60))
        d.text((x, y + h + 8), name, fill=(170, 170, 170))
    return out


def main() -> None:
    out_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "screenshots")
    out_dir.mkdir(parents=True, exist_ok=True)
    shots = []
    for name, view in views():
        img, n = render_one(view)
        img.save(out_dir / f"{name}.png")
        shots.append((name, img))
        print(f"{name:16s} full frame {n:6d} bytes")
    for name, data in FALLBACK_SCREENS.items():
        emu = Emulator()
        emu.feed(data)
        img = emu.screenshot()
        img.save(out_dir / f"mcu-{name}.png")
        shots.append((f"mcu-{name}", img))
        print(f"mcu-{name:12s} full frame {len(data):6d} bytes (firmware)")
    sheet(shots).save(out_dir / "sheet.png")


if __name__ == "__main__":
    main()
