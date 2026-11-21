"""dwinui daemon: Klipper state in, DWIN packets out over the MCU bridge.

    dwinui --socket ~/printer_data/comms/klippy.sock            # on the printer host
    dwinui --moonraker http://printer.local:7125 --emulate out/   # anywhere, renders PNGs
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import logging
import os
import sys
import time
from pathlib import Path

from . import protocol as p
from .emulator import Emulator
from .klippy import Klippy, KlippyError
from .moonraker import Moonraker
from .render import Renderer
from .state import SUBSCRIPTION, PrinterState
from .ui import CCW, CLICK, CW, HIDDEN_MACROS, LONG, UI

log = logging.getLogger("dwinui")

LONG_PRESS = 0.6
STATUS_PERIOD = 0.5  # max redraw rate for state-driven changes
PANEL_BPS = 11520  # 115200 baud 8N1
UPLOAD_CHUNK = 400  # bytes of thumbnail a knob frame may have to wait behind
DIM_AFTER = 600.0
DIM_LEVEL = 0x18


class App:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.state = PrinterState()
        self.moonraker = Moonraker(args.moonraker)
        self.ui = UI(self, self.wake)
        self.renderer = Renderer(defer_uploads=True)
        self.klippy: Klippy | None = None
        self.emu = Emulator() if args.emulate else None
        self.dirty = asyncio.Event()
        self.urgent = asyncio.Event()  # input: cuts the status throttle short
        self.last_key = time.monotonic()
        self.dimmed = False
        self._press: asyncio.TimerHandle | None = None
        self._long_fired = False
        self._swallow_up = False
        self._pump: asyncio.Task | None = None
        self._meta_for: str | None = None
        self.bytes_sent = 0


    async def gcode(self, script: str) -> None:
        """Raises KlippyError with Klipper's message so the UI can show it."""
        log.info("gcode: %s", script.replace("\n", "; "))
        if self.klippy is None:
            raise KlippyError("Klipper not connected")
        await self.klippy.call("gcode/script", {"script": script}, timeout=None)

    async def macros(self) -> list[str]:
        if self.klippy is None:
            raise KlippyError("Klipper not connected")
        objs = (await self.klippy.call("objects/list"))["objects"]
        names = sorted(o.split(" ", 1)[1].upper() for o in objs if o.startswith("gcode_macro "))
        return [n for n in names if not n.startswith("_") and n not in HIDDEN_MACROS
                and not n.startswith("SET_PAUSE")]

    async def list_files(self):
        return await self.moonraker.list_files()

    async def file_meta(self, filename: str):
        return await self.moonraker.file_meta(filename)


    def wake(self, urgent: bool = True) -> None:
        if urgent:
            self.urgent.set()
        self.dirty.set()

    def on_status(self, params: dict) -> None:
        self.state.merge(params.get("status", {}))
        fn = self.state.filename
        if fn and fn != self._meta_for:
            self._meta_for = fn
            asyncio.get_running_loop().create_task(self._load_meta(fn))
        self.wake(urgent=False)

    async def _load_meta(self, filename: str) -> None:
        self.state.meta = await self.moonraker.file_meta(filename)
        self.wake(urgent=False)

    def on_dwin(self, params: dict) -> None:
        ev = params.get("event")
        if ev == "reset":
            self.renderer.invalidate()
            self.wake()
        elif ev == "key":
            self.on_key(params.get("key", ""))

    def on_key(self, raw: str) -> None:
        self.last_key = time.monotonic()
        if self.dimmed:
            # The first touch only wakes the screen, including its release.
            self.dimmed = False
            self.send(p.backlight(0xFF))
            self._swallow_up = raw == "down"
            return
        if raw == "up" and self._swallow_up:
            self._swallow_up = False
            return
        if raw == "down":
            self._long_fired = False
            loop = asyncio.get_running_loop()
            self._press = loop.call_later(LONG_PRESS, self._fire_long)
            return
        if raw == "up":
            if self._press:
                self._press.cancel()
                self._press = None
            if self._long_fired:
                return
            raw = CLICK
        if raw in (CW, CCW, CLICK, LONG):
            self.ui.key(raw, self.state)
            self.wake()

    def _fire_long(self) -> None:
        self._press = None
        self._long_fired = True
        self.ui.key(LONG, self.state)
        self.wake()


    def send(self, data: bytes) -> None:
        if not data:
            return
        self.bytes_sent += len(data)
        if self.emu:
            self.emu.feed(data)
            self.emu.screenshot().save(Path(self.args.emulate) / "live.png")
        if self.klippy and not self.args.emulate:
            payload = {"data": base64.b64encode(data).decode()}
            asyncio.get_running_loop().create_task(self._bridge_send(payload))

    async def _bridge_send(self, payload: dict) -> dict | None:
        try:
            return await self.klippy.call("dwin/send", payload)
        except KlippyError as e:
            # The renderer already counts these pixels as drawn; start over.
            log.warning("dwin/send: %s", e)
            self.renderer.invalidate()
            self.wake(urgent=False)
            return None

    async def upload_pump(self) -> None:
        """Feed pending thumbnails a chunk at a time, letting the bridge
        drain between chunks so knob frames never queue behind a whole JPEG."""
        while self.renderer.uploads:
            if self.klippy and not self.args.emulate:
                try:
                    st = await self.klippy.call("dwin/status")
                except KlippyError:
                    return  # reconnect resets the renderer anyway
                if st.get("queued", 0) > 0:
                    await asyncio.sleep(st["queued"] / PANEL_BPS)
                    continue
                if not self.renderer.uploads:
                    return  # a reset dropped them while we waited
            data, done = self.renderer.take_upload(UPLOAD_CHUNK)
            self.send(data)
            if done:
                self.wake(urgent=False)
            await asyncio.sleep(len(data) / PANEL_BPS)

    def render(self) -> None:
        self.state.now = time.time()
        view = self.ui.view(self.state)
        data = self.renderer.frame(view.screen, view.bg, view.widgets)
        if data:
            log.debug("%s: %d bytes", view.screen, len(data))
        self.send(data)
        if self.renderer.uploads and (self._pump is None or self._pump.done()):
            self._pump = asyncio.get_running_loop().create_task(self.upload_pump())
        idle = time.monotonic() - self.last_key
        if not self.dimmed and idle > DIM_AFTER and self.state.job not in ("printing", "paused"):
            self.dimmed = True
            self.send(p.backlight(DIM_LEVEL))

    async def render_loop(self) -> None:
        last = 0.0
        while True:
            try:
                await asyncio.wait_for(self.dirty.wait(), timeout=1.0)
            except TimeoutError:
                pass  # the clock still ticks
            wait = STATUS_PERIOD - (time.monotonic() - last)
            if wait > 0 and not self.urgent.is_set():
                try:
                    await asyncio.wait_for(self.urgent.wait(), timeout=wait)
                except TimeoutError:
                    pass
            self.dirty.clear()
            self.urgent.clear()
            last = time.monotonic()
            self.render()


    async def klippy_loop(self) -> None:
        sock = os.path.expanduser(self.args.socket)
        while True:
            k = Klippy(sock)
            try:
                await k.connect()
            except OSError:
                self.state.connected = False
                self.wake(urgent=False)
                await asyncio.sleep(2)
                continue
            self.klippy = k
            k.on("status", self.on_status)
            k.on("dwin", self.on_dwin)
            try:
                await self._attach(k)
                await k.closed.wait()
            except KlippyError as e:
                log.warning("klippy: %s", e)
                await asyncio.sleep(2)
            finally:
                self.klippy = None
                self.state.connected = False
                await k.close()
                self.wake(urgent=False)

    async def _attach(self, k: Klippy) -> None:
        info = await k.call("info", {"client_info": {"program": "dwinui", "version": "0.1"}})
        log.info("klippy %s: %s", info.get("software_version"), info.get("state"))
        self.state.connected = True
        while info.get("state") != "ready":
            self.state.merge({"webhooks": {"state": info.get("state"),
                                           "state_message": info.get("state_message")}})
            self.wake(urgent=False)
            await asyncio.sleep(2)
            info = await k.call("info")
        res = await k.call("objects/subscribe", {"objects": SUBSCRIPTION,
                                                 "response_template": {"method": "status"}})
        self.state.status = {}
        self.on_status(res)
        if not self.args.emulate:
            await k.call("dwin/subscribe", {"response_template": {"method": "dwin"}})
        self.renderer.invalidate()
        self.wake()

    async def moonraker_poll_loop(self) -> None:
        """Dev mode: state from Moonraker's HTTP API instead of klippy.sock."""
        query = "&".join(SUBSCRIPTION)
        while True:
            try:
                res = await self.moonraker._json(f"/printer/objects/query?{query}")
                self.state.connected = True
                self.on_status(res)
            except (OSError, ValueError) as e:
                log.warning("moonraker: %s", e)
                self.state.connected = False
                self.wake(urgent=False)
            await asyncio.sleep(1.0)

    async def stdin_keys(self) -> None:
        """Dev mode: j/k turn, empty line pushes, l long-pushes."""
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                return
            for key in {"j": [CW], "k": [CCW], "l": [LONG], "": [CLICK]}.get(line.strip(), []):
                self.ui.key(key, self.state)
                self.wake()

    async def run(self) -> None:
        tasks = [self.render_loop()]
        if self.args.emulate:
            Path(self.args.emulate).mkdir(parents=True, exist_ok=True)
            tasks.append(self.stdin_keys())
        if self.args.emulate and not self.args.socket_given:
            tasks.append(self.moonraker_poll_loop())
        else:
            tasks.append(self.klippy_loop())
        await asyncio.gather(*tasks)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--socket", default=None, help="klippy API socket (default ~/printer_data/comms/klippy.sock)")
    ap.add_argument("--moonraker", default="http://127.0.0.1:7125")
    ap.add_argument("--emulate", metavar="DIR", help="render to DIR/live.png instead of the panel")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    args.socket_given = args.socket is not None
    args.socket = args.socket or "~/printer_data/comms/klippy.sock"
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(App(args).run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
