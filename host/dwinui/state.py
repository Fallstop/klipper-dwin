"""Printer state assembled from Klipper status deltas plus Moonraker file metadata."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

# Klipper objects the UI subscribes to, and the fields it reads.
SUBSCRIPTION = {
    "print_stats": ["state", "filename", "print_duration", "total_duration",
                    "filament_used", "message", "info"],
    "virtual_sdcard": ["progress", "is_active"],
    "display_status": ["progress", "message"],
    "extruder": ["temperature", "target", "power"],
    "heater_bed": ["temperature", "target", "power"],
    "fan": ["speed"],
    "gcode_move": ["speed_factor", "extrude_factor", "gcode_position", "homing_origin"],
    "toolhead": ["homed_axes", "axis_minimum", "axis_maximum"],
    "motion_report": ["live_position"],
    "webhooks": ["state", "state_message"],
}


@dataclass
class FileMeta:
    filename: str
    estimated_time: float | None = None
    filament_mm: float | None = None
    filament_g: float | None = None
    layer_height: float | None = None
    first_layer_height: float | None = None
    object_height: float | None = None
    slicer: str | None = None
    thumbnail_png: bytes | None = field(default=None, repr=False)


@dataclass
class PrinterState:
    status: dict = field(default_factory=dict)
    connected: bool = False
    meta: FileMeta | None = None
    now: float = field(default_factory=time.time)

    def merge(self, delta: dict) -> None:
        for obj, fields in delta.items():
            self.status.setdefault(obj, {}).update(fields)

    def get(self, obj: str, key: str, default=None):
        return self.status.get(obj, {}).get(key, default)


    @property
    def klippy(self) -> str:
        if not self.connected:
            return "disconnected"
        return self.get("webhooks", "state", "startup")

    @property
    def klippy_message(self) -> str:
        return self.get("webhooks", "state_message", "") or ""

    @property
    def job(self) -> str:
        return self.get("print_stats", "state", "standby")

    @property
    def filename(self) -> str:
        return self.get("print_stats", "filename", "") or ""

    @property
    def progress(self) -> float:
        prog = self.get("display_status", "progress")
        if not prog:
            prog = self.get("virtual_sdcard", "progress", 0.0)
        return float(prog or 0.0)

    @property
    def elapsed(self) -> float:
        return float(self.get("print_stats", "print_duration", 0.0) or 0.0)

    @property
    def heating(self) -> bool:
        """Job started but no extrusion yet while a heater is climbing."""
        if self.job != "printing" or self.elapsed > 0.5:
            return False
        for h in ("extruder", "heater_bed"):
            t, tgt = self.get(h, "temperature", 0.0), self.get(h, "target", 0.0)
            if tgt and tgt - t > 2.0:
                return True
        return False

    @property
    def heat_focus(self) -> tuple[str, float, float] | None:
        """The heater furthest (proportionally) from its target."""
        worst = None
        for obj, label in (("extruder", "NOZZLE"), ("heater_bed", "BED")):
            t, tgt = self.get(obj, "temperature", 0.0), self.get(obj, "target", 0.0)
            if tgt and tgt - t > 2.0:
                frac = t / tgt
                if worst is None or frac < worst[0]:
                    worst = (frac, label, t, tgt)
        return worst[1:] if worst else None

    @property
    def remaining(self) -> float | None:
        """Blend the slicer estimate (good early) with the file-position
        extrapolation (good late), like Mainsail's combined estimate."""
        prog, el = self.progress, self.elapsed
        slicer = None
        if self.meta and self.meta.estimated_time:
            speed = float(self.get("gcode_move", "speed_factor", 1.0) or 1.0)
            slicer = max(0.0, self.meta.estimated_time / speed - el)
        file_based = el / prog - el if prog > 0.02 and el > 30 else None
        if slicer is None:
            return file_based
        if file_based is None:
            return slicer
        w = min(1.0, prog / 0.5)
        return (1 - w) * slicer + w * file_based

    @property
    def layers(self) -> tuple[int | None, int | None]:
        info = self.get("print_stats", "info") or {}
        cur, total = info.get("current_layer"), info.get("total_layer")
        m = self.meta
        if m and m.layer_height and m.object_height:
            first = m.first_layer_height or m.layer_height
            if total is None:
                total = round((m.object_height - first) / m.layer_height) + 1
            if cur is None:
                pos = self.get("gcode_move", "gcode_position") or [0, 0, 0, 0]
                z = pos[2]
                cur = 0 if z < first / 2 else round((z - first) / m.layer_height) + 1
                cur = max(0, min(cur, total))
        return cur, total

    @property
    def message(self) -> str:
        return self.get("display_status", "message") or ""
