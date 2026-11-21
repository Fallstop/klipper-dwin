"""App-level behaviour: input latency, wake gesture, thumbnail pacing, resync."""

import argparse
import asyncio
import sys
import time
from pathlib import Path

from PIL import ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from screenshots import printing

from dwinui import app as app_mod
from dwinui.app import App
from dwinui.emulator import Emulator
from dwinui.klippy import KlippyError
from dwinui.render import Renderer
from dwinui.screens import status


def make_app() -> App:
    return App(argparse.Namespace(moonraker="http://127.0.0.1:1", emulate=None))


def test_key_cuts_the_status_throttle_short():
    """A turn arriving while a status redraw waits out its throttle must render at once."""
    async def go():
        a = make_app()
        renders: list[float] = []
        a.render = lambda: renders.append(time.monotonic())
        loop = asyncio.create_task(a.render_loop())
        a.wake(urgent=False)
        await asyncio.sleep(0.02)  # first render; the next status one is throttled
        a.wake(urgent=False)
        await asyncio.sleep(0.02)  # loop is now inside the throttle wait
        t0 = time.monotonic()
        a.wake()
        await asyncio.sleep(0.05)
        loop.cancel()
        return [t - t0 for t in renders if t >= t0]
    late = asyncio.run(go())
    assert late and late[0] < 0.03, late


def test_status_updates_stay_throttled():
    async def go():
        a = make_app()
        renders: list[float] = []
        a.render = lambda: renders.append(time.monotonic())
        loop = asyncio.create_task(a.render_loop())
        for _ in range(20):
            a.wake(urgent=False)
            await asyncio.sleep(0.03)
        loop.cancel()
        return renders
    renders = asyncio.run(go())
    assert len(renders) <= 3, len(renders)


def test_wake_press_does_not_click():
    async def go():
        a = make_app()
        keys = []
        a.ui.key = lambda k, st: keys.append(k)
        a.dimmed = True
        a.on_key("down")
        a.on_key("up")
        a.on_key("down")
        a.on_key("up")
        return keys
    assert asyncio.run(go()) == ["click"]


def test_deferred_thumbnail_arrives_in_chunks_and_matches_full_render():
    view = status.job(printing(0.4, 40))
    full = Emulator()
    full.feed(Renderer().frame(*view))

    r, emu = Renderer(defer_uploads=True), Emulator()
    first = r.frame(*view)
    assert len(first) < 1200 and r.uploads  # controls first, picture pending
    emu.feed(first)
    sizes = []
    while r.uploads:
        data, _ = r.take_upload(app_mod.UPLOAD_CHUNK)
        sizes.append(len(data))
        emu.feed(data)
    assert max(sizes) <= app_mod.UPLOAD_CHUNK and len(sizes) > 1
    emu.feed(r.frame(*view))  # now just the 0x24 draw
    assert ImageChops.difference(emu.screenshot(), full.screenshot()).getbbox() is None


def test_leaving_the_page_cancels_the_upload():
    r = Renderer(defer_uploads=True)
    r.frame(*status.job(printing(0.4, 40)))
    r.take_upload(app_mod.UPLOAD_CHUNK)
    r.frame("blank", 0, [])
    assert not r.uploads and not r.sram


def test_failed_send_resyncs_renderer():
    class DeadKlippy:
        async def call(self, method, params=None, timeout=10.0):
            raise KlippyError("not connected")

    async def go():
        a = make_app()
        a.klippy = DeadKlippy()
        a.renderer.frame("s", 0, [])
        await a._bridge_send({"data": ""})
        return a
    a = asyncio.run(go())
    assert a.renderer.bg is None and a.dirty.is_set()
