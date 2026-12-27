#!/usr/bin/env python3
"""Draws the icons of the program: rounded bars, 16 samples for each pixel. Usage: icons.py <folder>"""
import struct
import sys
import zlib
from pathlib import Path

BARS = [(4, 5, 16, 3.4), (4, 10.3, 11, 3.4), (4, 15.6, 6, 3.4)]
PAUSE = [(6, 5, 4, 14), (14, 5, 4, 14)]


def inside(x, y, bar, radius=1.7):
    left, top, width, height = bar
    dx = max(left + radius - x, x - (left + width - radius), 0)
    dy = max(top + radius - y, y - (top + height - radius), 0)
    return left <= x <= left + width and top <= y <= top + height and dx * dx + dy * dy <= radius * radius


def draw(size, bars, colour, ground=None):
    """RGBA rows of a picture in a box of 24 x 24."""
    red, green, blue = colour
    rows = []
    for row in range(size):
        line = bytearray()
        for column in range(size):
            points = [((column + (i + .5) / 4) * 24 / size, (row + (j + .5) / 4) * 24 / size) for i in range(4) for j in range(4)]
            mark = sum(any(inside(x, y, bar) for bar in bars) for x, y in points) / 16
            tile = sum(inside(x, y, (0, 0, 24, 24), 6) for x, y in points) / 16 if ground else 0
            alpha = mark + tile * (1 - mark)
            mixed = [round((a * mark + b * tile * (1 - mark)) / alpha) if alpha else 0 for a, b in zip((red, green, blue), ground or (0, 0, 0))]
            line += bytes([*mixed, round(alpha * 255)])
        rows.append(bytes(line))
    return rows


def png(rows):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    head = struct.pack(">IIBBBBB", len(rows), len(rows), 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + row for row in rows), 9)) + chunk(b"IEND", b"")


def ico(pictures):
    offset, entries, data = 6 + 16 * len(pictures), b"", b""
    for size, picture in pictures:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(picture), offset + len(data))
        data += picture
    return struct.pack("<HHH", 0, 1, len(pictures)) + entries + data


folder = Path(sys.argv[1])
folder.mkdir(parents=True, exist_ok=True)
for name, bars, colour in (("running", BARS, (0x5a, 0xa7, 0xff)), ("paused", PAUSE, (0xf0, 0xb4, 0x29)), ("idle", BARS, (0x9a, 0x9a, 0x9a))):
    (folder / f"{name}.png").write_bytes(png(draw(32, bars, colour)))
app = lambda size: png(draw(size, BARS, (255, 255, 255), (0x0b, 0x63, 0xc4)))
(folder / "icon.png").write_bytes(app(256))
(folder / "icon.ico").write_bytes(ico([(size, app(size)) for size in (16, 24, 32, 48, 256)]))
