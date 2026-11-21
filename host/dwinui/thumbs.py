"""Slicer thumbnail -> baseline JPEG sized for the panel."""

from __future__ import annotations

import io
from functools import lru_cache

from PIL import Image

# Panel SRAM slots. The panel decodes 0x24 icons from SRAM, which holds 32 KiB.
SLOT_JOB = 0x0000  # 128x128 on the job screen
SLOT_DETAIL = 0x4000  # 160x160 on the file detail screen
SLOT_SIZE = 0x4000
BUDGET = SLOT_SIZE - 512


@lru_cache(maxsize=16)
def to_jpeg(png: bytes, size: int) -> bytes:
    """Fit the image into a size x size black square and encode it as baseline
    4:2:0 JPEG, lowering quality until it fits the SRAM slot. Black matches
    the panel ground, so transparent slicer renders float on the screen."""
    src = Image.open(io.BytesIO(png)).convert("RGBA")
    bbox = src.getbbox()
    if bbox:
        src = src.crop(bbox)
    src.thumbnail((size - 8, size - 8), Image.LANCZOS)
    canvas = Image.new("RGB", (size, size), (0, 0, 0))
    canvas.paste(src, ((size - src.width) // 2, (size - src.height) // 2), src)
    for quality in (90, 82, 74, 66, 58, 50, 40):
        buf = io.BytesIO()
        canvas.save(buf, "JPEG", quality=quality, subsampling=2,
                    progressive=False, optimize=False)
        data = buf.getvalue()
        if len(data) <= BUDGET:
            return data
    raise ValueError("thumbnail does not fit the SRAM slot")
