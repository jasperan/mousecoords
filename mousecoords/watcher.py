"""Waiting for a part of the screen to change."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from threading import Event

from PIL import ImageChops, ImageStat

from .errors import ExpectedError
from .screen import Rect, Screen


@dataclass(frozen=True)
class Change:
    """A difference larger than the threshold. Colours are averages over the area."""

    before: tuple[int, int, int]
    after: tuple[int, int, int]
    delta: float
    timestamp: float


def _average(image) -> tuple[int, int, int]:
    return tuple(round(value) for value in ImageStat.Stat(image).mean[:3])


def difference(first, second) -> float:
    """Euclidean colour distance; the root mean square over all pixels for an area."""
    stat = ImageStat.Stat(ImageChops.difference(first, second))
    return sum(value**2 for value in stat.rms) ** 0.5


def watch(
    screen: Screen,
    rect: Rect,
    *,
    threshold: float = 10.0,
    interval: float = 0.5,
    duration: float = 0,
    stop: Event | None = None,
) -> Iterator[Change]:
    """Yield a change each time the area differs from its last reported look."""
    stop = stop or Event()
    deadline = time.monotonic() + duration if duration else None

    def look():
        frame = screen.grab()
        if frame.clip(rect) != tuple(rect):
            raise ExpectedError(f"The area {tuple(rect)} is not inside the {frame.size[0]}x{frame.size[1]} screen.")
        return frame.crop(rect)

    before = look()
    while not stop.is_set() and (deadline is None or time.monotonic() < deadline):
        stop.wait(interval if deadline is None else max(0.0, min(interval, deadline - time.monotonic())))
        if stop.is_set():
            return
        now = look()
        delta = difference(before, now)
        if delta > threshold:
            yield Change(_average(before), _average(now), round(delta, 1), time.time())
            before = now
