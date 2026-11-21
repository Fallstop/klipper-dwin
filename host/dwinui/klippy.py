"""Minimal client for Klipper's API server (klippy.sock).

Messages are JSON objects terminated by 0x03. Responses carry the request
id; subscription pushes carry the response_template we supplied.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)


class KlippyError(Exception):
    pass


class Klippy:
    def __init__(self, path: str) -> None:
        self.path = path
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._handlers: dict[str, Callable[[dict], None]] = {}
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task | None = None
        self.closed = asyncio.Event()

    async def connect(self) -> None:
        reader, self._writer = await asyncio.open_unix_connection(self.path, limit=1 << 22)
        self.closed.clear()
        self._reader_task = asyncio.create_task(self._read(reader))

    async def close(self) -> None:
        if self._writer:
            self._writer.close()
        if self._reader_task:
            await asyncio.gather(self._reader_task, return_exceptions=True)

    def on(self, method: str, handler: Callable[[dict], None]) -> None:
        """Handle pushes sent with response_template {"method": method}."""
        self._handlers[method] = handler

    async def call(self, method: str, params: dict | None = None, timeout: float | None = 10.0) -> Any:
        if self._writer is None or self.closed.is_set():
            raise KlippyError("not connected")
        rid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        msg = {"id": rid, "method": method, "params": params or {}}
        self._writer.write(json.dumps(msg, separators=(",", ":")).encode() + b"\x03")
        await self._writer.drain()
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(rid, None)

    async def _read(self, reader: asyncio.StreamReader) -> None:
        try:
            while True:
                raw = await reader.readuntil(b"\x03")
                msg = json.loads(raw[:-1])
                rid = msg.get("id")
                if rid is not None and rid in self._pending:
                    fut = self._pending[rid]
                    if fut.done():
                        continue
                    if "error" in msg:
                        fut.set_exception(KlippyError(msg["error"].get("message", str(msg["error"]))))
                    else:
                        fut.set_result(msg.get("result"))
                    continue
                handler = self._handlers.get(msg.get("method", ""))
                if handler:
                    handler(msg.get("params", {}))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except Exception:
            log.exception("klippy reader failed")
        finally:
            self.closed.set()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(KlippyError("connection closed"))
