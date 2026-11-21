"""File list, metadata and thumbnails from Moonraker's HTTP API.

Moonraker has already parsed slicer metadata and extracted thumbnails, so
the UI never touches G-code itself.
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.parse
import urllib.request

from .state import FileMeta

log = logging.getLogger(__name__)


class Moonraker:
    def __init__(self, base: str = "http://127.0.0.1:7125") -> None:
        self.base = base.rstrip("/")
        self._meta: dict[tuple[str, float], FileMeta] = {}

    def _get(self, path: str, **query) -> bytes:
        url = f"{self.base}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.read()

    async def _json(self, path: str, **query) -> dict:
        raw = await asyncio.to_thread(self._get, path, **query)
        return json.loads(raw)["result"]

    async def list_files(self) -> list[tuple[str, float | None]]:
        """Newest first, with the slicer's time estimate when known."""
        files = await self._json("/server/files/list", root="gcodes")
        files.sort(key=lambda f: f.get("modified", 0), reverse=True)
        out = []
        for f in files[:40]:
            meta = self._meta.get((f["path"], f.get("modified", 0)))
            out.append((f["path"], meta.estimated_time if meta else None))
        return out

    async def file_meta(self, filename: str) -> FileMeta:
        try:
            m = await self._json("/server/files/metadata", filename=filename)
        except (OSError, ValueError) as e:
            log.warning("metadata for %s: %s", filename, e)
            return FileMeta(filename)
        key = (filename, m.get("modified", 0))
        if key in self._meta:
            return self._meta[key]
        meta = FileMeta(
            filename=filename,
            estimated_time=m.get("estimated_time"),
            filament_mm=m.get("filament_total"),
            filament_g=m.get("filament_weight_total"),
            layer_height=m.get("layer_height"),
            first_layer_height=m.get("first_layer_height"),
            object_height=m.get("object_height"),
            slicer=" ".join(x for x in (m.get("slicer"), m.get("slicer_version")) if x) or None,
        )
        thumbs = sorted(m.get("thumbnails") or [], key=lambda t: t.get("width", 0))
        # Smallest thumbnail that still covers the 160px detail view.
        pick = next((t for t in thumbs if t.get("width", 0) >= 160), thumbs[-1] if thumbs else None)
        if pick:
            folder = filename.rsplit("/", 1)[0] + "/" if "/" in filename else ""
            path = urllib.parse.quote(folder + pick["relative_path"])
            try:
                meta.thumbnail_png = await asyncio.to_thread(self._get, f"/server/files/gcodes/{path}")
            except (OSError, ValueError) as e:
                log.warning("thumbnail for %s: %s", filename, e)
        self._meta[key] = meta
        return meta
