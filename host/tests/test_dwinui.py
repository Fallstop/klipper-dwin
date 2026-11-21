import asyncio
import struct
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import ImageChops

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from screenshots import printing, st, views

from dwinui import protocol as p
from dwinui.emulator import Emulator, _rgb
from dwinui.fallback import c_header
from dwinui.render import Bar, Renderer, Text
from dwinui.ui import CLICK, CW, UI

VIEWS = dict(views())


def test_rect_matches_marlin_layout():
    # Marlin dwinDrawRectangle(1, 0xF800, 1, 2, 3, 4)
    assert p.rect(1, 0xF800, 1, 2, 3, 4).hex() == "aa0501f800000100020003000" "4cc33c33c"


def test_text_flags_and_payload():
    pkt = p.text(3, 0xFFFF, 0x0000, 10, 20, "OK")
    assert pkt[:2] == b"\xaa\x11"
    assert pkt[2] == 0x40 | 3
    assert struct.unpack(">HHHH", pkt[3:11]) == (0xFFFF, 0, 10, 20)
    assert pkt[11:13] == b"OK" and pkt.endswith(p.TAIL)


def test_sram_write_never_embeds_tail():
    data = bytes(range(256)) * 10 + p.TAIL + bytes(100) + p.TAIL * 3
    emu = Emulator()
    for pkt in p.sram_write(0x100, data):
        body = pkt[1:-4]
        assert p.TAIL not in body
        emu.feed(pkt)
    assert bytes(emu.sram[0x100:0x100 + len(data)]) == data


def frame(r: Renderer, view) -> bytes:
    return r.frame(view.screen, view.bg, view.widgets)


def fresh(view):
    emu = Emulator()
    emu.feed(frame(Renderer(), view))
    return emu.screenshot()


@pytest.mark.parametrize("a", list(VIEWS))
@pytest.mark.parametrize("b", list(VIEWS))
def test_incremental_equals_full_redraw(a, b):
    emu, r = Emulator(), Renderer()
    emu.feed(frame(r, VIEWS[a]))
    emu.feed(frame(r, VIEWS[b]))
    assert ImageChops.difference(emu.screenshot(), fresh(VIEWS[b])).getbbox() is None


@pytest.mark.parametrize("a", list(VIEWS))
@pytest.mark.parametrize("b", list(VIEWS))
def test_transition_never_blanks_content(a, b):
    """The panel shows every packet as it lands. Moving between screens with
    the same background must not clear, and the renderer's background fills
    must only touch pixels that end up as background."""
    emu, r = Emulator(), Renderer()
    emu.feed(frame(r, VIEWS[a]))
    before = np.asarray(emu.back).copy()
    out = frame(r, VIEWS[b])
    emu.feed(out)
    if VIEWS[a].bg != VIEWS[b].bg:
        return
    assert p.clear(VIEWS[b].bg) not in out
    bg = np.array(_rgb(VIEWS[b].bg), dtype=np.uint8)
    content = ~(before == bg).all(axis=2) & ~(np.asarray(emu.back) == bg).all(axis=2)
    for x0, y0, x1, y1 in r.bare:
        assert not content[y0:y1 + 1, x0:x1 + 1].any(), (x0, y0, x1, y1)


def test_print_progress_tick_is_small():
    from dwinui.screens import status

    r = Renderer()
    frame(r, status.job(printing(0.470, 45.0)))
    assert frame(r, status.job(printing(0.470, 45.0))) == b""
    tick = frame(r, status.job(printing(0.475, 45.2)))
    assert 0 < len(tick) < 200


def test_bar_redraws_only_the_delta():
    r = Renderer()
    r.frame("s", 0, [Bar("b", 0, 0, 99, 9, 0.5, 1, 2)])
    out = r.frame("s", 0, [Bar("b", 0, 0, 99, 9, 0.6, 1, 2)])
    _, _, x0, _, x1, _ = struct.unpack(">BHHHHH", out[2:13])
    assert (x0, x1) == (50, 59)


def test_shrinking_text_clears_old_cells():
    emu, r = Emulator(), Renderer()
    emu.feed(r.frame("s", 0, [Text("t", 0, 0, 1, "LONG TEXT", 0xFFFF, 0)]))
    emu.feed(r.frame("s", 0, [Text("t", 0, 0, 1, "X", 0xFFFF, 0)]))
    assert emu.screenshot().crop((8, 0, 72, 16)).getbbox() is None


def test_thumbnail_uploaded_once():
    from dwinui.screens import status

    r = Renderer()
    first = frame(r, status.job(printing(0.4, 40)))
    assert first.count(b"\xaa\x31\x5a") > 0
    r.screen = None  # force a full redraw, SRAM still holds the JPEG
    again = frame(r, status.job(printing(0.4, 40)))
    assert again.count(b"\xaa\x31\x5a") == 0


def test_firmware_header_is_in_sync():
    path = ROOT.parent / "klipper/src/stm32/dwin_fallback.h"
    assert path.read_text() == c_header(), "regenerate with python -m dwinui.fallback"


class FakeServices:
    def __init__(self):
        self.scripts = []

    async def gcode(self, script):
        self.scripts.append(script)

    async def list_files(self):
        return []

    async def file_meta(self, filename):
        raise AssertionError

    async def macros(self):
        return ["LOAD_FILAMENT"]


def test_tune_speed_editor_sends_m220():
    async def go():
        svc = FakeServices()
        ui = UI(svc, lambda: None)
        s = printing(0.3, 20)
        ui.key(CLICK, s)  # job screen -> tune menu
        ui.key(CLICK, s)  # SPEED
        for _ in range(2):
            ui.key(CW, s)
            await asyncio.sleep(0.07)  # slow turns: 5% steps
        ui.key(CLICK, s)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return svc.scripts, ui.view(s).screen

    scripts, screen = asyncio.run(go())
    assert scripts == ["M220 S110"]
    assert screen == "menu:TUNE"


def test_home_preheat():
    async def go():
        svc = FakeServices()
        ui = UI(svc, lambda: None)
        s = st()
        ui.key(CW, s)
        ui.key(CLICK, s)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return svc.scripts

    assert asyncio.run(go()) == ["M104 S215\nM140 S60"]
