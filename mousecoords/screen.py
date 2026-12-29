"""Screen capture. One :class:`Frame` per look, shared by every check made on it."""

from __future__ import annotations

import sys
import time
from functools import cached_property
from pathlib import Path
from typing import Protocol

from PIL import Image

from .errors import CaptureError, ExpectedError

Point = tuple[int, int]
Rect = tuple[int, int, int, int]  # x, y, width, height
Color = tuple[int, int, int]


class Frame:
    """An RGB image of the screen in the same coordinates the mouse uses."""

    def __init__(self, image: Image.Image):
        self.image = image if image.mode == "RGB" else image.convert("RGB")
        self.taken_at = time.monotonic()
        self.words: dict[Rect, list] = {}  # OCR results by area, shared by all text selectors

    @property
    def size(self) -> tuple[int, int]:
        return self.image.size

    def pixel(self, point: Point) -> Color | None:
        """The color at a point, or None when it is off screen."""
        x, y = point
        if not (0 <= x < self.image.width and 0 <= y < self.image.height):
            return None
        return self.image.getpixel((x, y))

    def clip(self, rect: Rect | None) -> Rect:
        """The part of a rectangle that is on screen; the whole screen for None."""
        if rect is None:
            return (0, 0, *self.size)
        x, y, width, height = rect
        left, top = max(0, x), max(0, y)
        right, bottom = min(self.image.width, x + width), min(self.image.height, y + height)
        return (left, top, max(0, right - left), max(0, bottom - top))

    def crop(self, rect: Rect) -> Image.Image:
        x, y, width, height = rect
        return self.image.crop((x, y, x + width, y + height))

    @cached_property
    def bgr(self):
        """The frame as an OpenCV array, converted once."""
        import numpy as np

        # Pillow's raw encoder swaps the channels in C and copies the pixels once;
        # NumPy's negative-stride copy would walk every pixel in slow loops.
        data = self.image.tobytes("raw", "BGR")
        return np.frombuffer(data, dtype=np.uint8).reshape(self.image.height, self.image.width, 3)

    def bgr_region(self, rect: Rect):
        """The BGR array of one rectangle, without converting the rest of the screen."""
        import numpy as np

        x, y, width, height = rect
        data = self.image.crop((x, y, x + width, y + height)).tobytes("raw", "BGR")
        return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)


class Screen(Protocol):
    def grab(self) -> Frame: ...


def use_real_pixels() -> None:
    """Make Windows report positions in pixels on scaled displays, like its screenshots."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.SetProcessDPIAware()


class LiveScreen:
    """The real desktop: every monitor on X11, the main one on Windows and macOS."""

    def grab(self) -> Frame:
        from PIL import ImageGrab

        use_real_pixels()
        try:
            image = ImageGrab.grab()
        except Exception as exc:
            raise CaptureError(f"Could not capture the screen: {exc}") from exc
        if sys.platform == "darwin":
            # Retina screenshots have more pixels than the mouse has points.
            import pyautogui

            logical = tuple(pyautogui.size())
            if image.size != logical:
                image = image.resize(logical, Image.Resampling.BOX)
        return Frame(image)


class ImageScreen:
    """A saved screenshot standing in for the desktop."""

    def __init__(self, image: str | Path | Image.Image):
        if not isinstance(image, Image.Image):
            try:
                with Image.open(image) as opened:
                    image = opened.convert("RGB")
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise ExpectedError(f"Could not read image '{image}': {exc}") from exc
        self._frame = Frame(image)

    def grab(self) -> Frame:
        return self._frame


def color_distance(first: Color, second: Color) -> int:
    """The largest per-channel difference, the number a tolerance is compared with."""
    return max(abs(a - b) for a, b in zip(first, second))
