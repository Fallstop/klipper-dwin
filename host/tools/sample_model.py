"""Render a slicer-style thumbnail (twisted vase, flat shaded, transparent
background) for screenshots when the printer has no G-code with a preview."""

from __future__ import annotations

import io
import math

from PIL import Image, ImageDraw

BASE = (0xF5, 0x7C, 0x2A)  # PrusaSlicer-ish orange


def _shade(n: tuple[float, float, float]) -> tuple[int, int, int]:
    light = (-0.45, -0.55, 0.70)
    ln = math.sqrt(sum(c * c for c in light))
    d = max(0.0, sum(a * b / ln for a, b in zip(n, light)))
    k = 0.42 + 0.68 * d
    return tuple(min(255, int(c * k)) for c in BASE)


def vase_png(size: int = 300) -> bytes:
    ss = size * 3
    sides, rings, height = 9, 40, 2.1
    verts = []
    for r in range(rings + 1):
        h = r / rings
        radius = 0.46 + 0.20 * math.sin(h * math.pi * 1.5 + 0.35) - 0.08 * h
        twist = h * math.pi * 0.9
        verts.append([(radius * math.cos(2 * math.pi * s / sides + twist),
                       radius * math.sin(2 * math.pi * s / sides + twist),
                       h * height - height / 2) for s in range(sides)])

    yaw, pitch = math.radians(35), math.radians(28)

    def view(v):
        x, y, z = v
        x, y = x * math.cos(yaw) - y * math.sin(yaw), x * math.sin(yaw) + y * math.cos(yaw)
        y, z = y * math.cos(pitch) - z * math.sin(pitch), y * math.sin(pitch) + z * math.cos(pitch)
        return x, y, z

    def proj(v):
        x, _y, z = v
        return (ss / 2 + x * ss * 0.42, ss / 2 - z * ss * 0.42)

    faces = []
    for r in range(rings):
        for s in range(sides):
            quad = [verts[r][s], verts[r][(s + 1) % sides], verts[r + 1][(s + 1) % sides], verts[r + 1][s]]
            faces.append(quad)
    faces.append(list(reversed(verts[0])))  # bottom
    img = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    drawn = []
    for f in faces:
        vf = [view(v) for v in f]
        a = [vf[1][i] - vf[0][i] for i in range(3)]
        b = [vf[2][i] - vf[0][i] for i in range(3)]
        n = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
        ln = math.sqrt(sum(c * c for c in n)) or 1
        n = tuple(c / ln for c in n)
        if n[1] > 0:  # facing away (camera looks along +y)
            continue
        depth = sum(v[1] for v in vf) / len(vf)
        drawn.append((depth, [proj(v) for v in vf], _shade((n[0], -n[1], n[2]))))
    # Open top: inner wall shows through, draw it darker first.
    top = [proj(view(v)) for v in verts[-1]]
    d.polygon(top, fill=tuple(int(c * 0.35) for c in BASE) + (255,))
    for _depth, poly, color in sorted(drawn, key=lambda f: -f[0]):
        d.polygon(poly, fill=color + (255,))
    img = img.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
