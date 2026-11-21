"""Palette and type scale. Pure black ground, white data, one accent per meaning."""

from .protocol import rgb565

BG = rgb565(0x000000)
FG = rgb565(0xFFFFFF)
DIM = rgb565(0x9A9A9A)  # labels; 7.4:1 on black
FAINT = rgb565(0x5A5A5A)  # units, hints
TRACK = rgb565(0x262626)  # unfilled bar, rules
RULE = rgb565(0x303030)

ACCENT = rgb565(0xFFC800)  # progress, selection edge
HOT = rgb565(0xFF6A1A)  # heating towards target
OK = rgb565(0x33E07A)  # ready, complete
COOL = rgb565(0x4FC3FF)  # paused
ERR = rgb565(0xFF3344)  # shutdown, error

# Font ids (cell sizes in protocol.FONTS)
F_SMALL = 0  # 6x12
F_LABEL = 1  # 8x16
F_BODY = 2  # 10x20
F_VALUE = 3  # 12x24
F_BIG = 5  # 16x32
F_HUGE = 9  # 32x64

MARGIN = 12
