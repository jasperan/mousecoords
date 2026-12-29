"""Run a command in a pseudo-terminal and draw what it shows, for the pictures in the docs.

Needs `pyte` and the DejaVu Sans Mono font. See record.py.
"""

from __future__ import annotations

import fcntl
import os
import pty
import select
import struct
import termios
import time

import pyte
from PIL import Image, ImageDraw, ImageFont

BACKGROUND, FOREGROUND = "#16181d", "#e4e6ea"
COLORS = {
    "red": "#f87171",
    "green": "#4ade80",
    "brown": "#facc15",
    "yellow": "#facc15",
    "blue": "#7aa2f7",
    "magenta": "#d8a1f5",
    "cyan": "#67d4e8",
    "white": "#e4e6ea",
    "black": "#3a3f49",
}
DIM = "#878d98"
FONTS = "/usr/share/fonts/truetype/dejavu/"


class DimScreen(pyte.Screen):
    """pyte ignores the dim attribute; keep it as a color."""

    def select_graphic_rendition(self, *attributes, **options):
        super().select_graphic_rendition(*attributes, **options)
        if 2 in attributes and 38 not in attributes:
            self.cursor.attrs = self.cursor.attrs._replace(fg="dim")


def capture(command: list[str], columns: int, rows: int, env: dict | None = None) -> list[tuple[float, list]]:
    """Run a command; return (seconds, lines of cells) every time the screen changed."""
    pid, master = pty.fork()
    if pid == 0:
        os.environ.update(env or {}, TERM="xterm-256color", COLUMNS=str(columns), LINES=str(rows))
        os.environ.pop("NO_COLOR", None)
        os.execvp(command[0], command)
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
    screen = DimScreen(columns, rows)
    stream = pyte.ByteStream(screen)
    start, frames = time.time(), []
    while True:
        ready = select.select([master], [], [], 0.02)[0]
        if ready:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            stream.feed(data)
        elif screen.dirty:
            frames.append((time.time(), snapshot(screen)))
            screen.dirty.clear()
    frames.append((time.time(), snapshot(screen)))
    os.waitpid(pid, 0)
    return [(at - start, lines) for at, lines in frames]


def snapshot(screen: pyte.Screen) -> list:
    return [[screen.buffer[y][x] for x in range(screen.columns)] for y in range(screen.lines)]


def draw(lines: list, size: int = 15, padding: int = 20, scale: int = 2) -> Image.Image:
    regular = ImageFont.truetype(FONTS + "DejaVuSansMono.ttf", size * scale)
    bold = ImageFont.truetype(FONTS + "DejaVuSansMono-Bold.ttf", size * scale)
    width, height = regular.getlength("M"), round(size * 1.45 * scale)
    pad = padding * scale
    image = Image.new("RGB", (round(width * len(lines[0])) + 2 * pad, height * len(lines) + 2 * pad), BACKGROUND)
    canvas = ImageDraw.Draw(image)
    for row, line in enumerate(lines):
        for column, cell in enumerate(line):
            x, y = pad + column * width, pad + row * height
            if cell.bg != "default":
                fill = COLORS.get(cell.bg, f"#{cell.bg}")
                canvas.rectangle((x, y, x + width, y + height), fill)
            if cell.data.strip():
                color = (
                    DIM
                    if cell.fg == "dim"
                    else COLORS.get(cell.fg, FOREGROUND if cell.fg == "default" else f"#{cell.fg}")
                )
                canvas.text((x, y + height * 0.12), cell.data, color, bold if cell.bold else regular)
    return image
