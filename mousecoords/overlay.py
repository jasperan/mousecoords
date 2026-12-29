"""Frames on the desktop around the targets of a run.

Each frame is four thin borderless windows around the target, never one window over it.
Clicks and screenshots of the target therefore stay untouched on every platform, with or
without a compositor. Tk runs in its own process because it wants the main thread.
"""

from __future__ import annotations

import json
import subprocess
import sys
from queue import Empty, Queue
from threading import Thread

from .runtime import Observer

COLORS = {
    "found": "#16a34a",
    "missing": "#8b8f96",
    "covered": "#dc2626",
    "cooldown": "#d97706",
    "limit": "#a21caf",
    "waiting": "#8b8f96",
}
_MARGIN, _THICKNESS, _HALF = 5, 3, 14


class Overlay(Observer):
    """Sends the state of each target to the overlay process."""

    def __init__(self) -> None:
        self._process: subprocess.Popen | None = None
        self._rects: dict[str, tuple] = {}

    def started(self, profile, result) -> None:
        self._process = subprocess.Popen(
            [sys.executable, "-m", "mousecoords.overlay"], stdin=subprocess.PIPE, text=True
        )

    def looked(self, state, statuses, result) -> None:
        marks = []
        for status in statuses:
            best = status.detection.best if status.detection else None
            if best and best.found:
                x, y = best.point
                self._rects[status.name] = best.bounds or (x - _HALF, y - _HALF, 2 * _HALF, 2 * _HALF)
            elif status.status == "missing":  # a stale frame could hide what comes next
                self._rects.pop(status.name, None)
            if status.name in self._rects:
                marks.append({"label": status.name, "status": status.status, "rect": self._rects[status.name]})
        self._send(marks)

    def finished(self, result) -> None:
        if self._process is None:
            return
        try:
            self._process.stdin.close()
            self._process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            self._process.kill()

    def _send(self, marks: list[dict]) -> None:
        if self._process is None or self._process.poll() is not None:
            return  # closed or failed: the run matters more than its decoration
        try:
            self._process.stdin.write(json.dumps(marks) + "\n")
            self._process.stdin.flush()
        except OSError:
            self._process = None


def frame_windows(marks: list[dict], label_size) -> dict[str, tuple[int, int, int, int]]:
    """Where each border and label goes. Labels never cover another target."""
    placed, outer = {}, []
    for mark in marks:
        x, y, width, height = mark["rect"]
        gap = _MARGIN + _THICKNESS
        outer.append((x - gap, y - gap, width + 2 * gap, height + 2 * gap))
    for mark, (x, y, width, height) in zip(marks, outer):
        name = mark["label"]
        placed[f"{name}/top"] = (x, y, width, _THICKNESS)
        placed[f"{name}/bottom"] = (x, y + height - _THICKNESS, width, _THICKNESS)
        placed[f"{name}/left"] = (x, y, _THICKNESS, height)
        placed[f"{name}/right"] = (x + width - _THICKNESS, y, _THICKNESS, height)
        wide, high = label_size(name)
        spots = ((x, y - high), (x, y + height), (x + width, y), (x - wide, y))
        for left, top in spots:
            label = (left, top, wide, high)
            if left >= 0 and top >= 0 and not any(_overlap(label, other) for other in outer):
                placed[f"{name}/label"] = label
                outer.append(label)
                break
    return placed


def _overlap(first: tuple, second: tuple) -> bool:
    return (
        first[0] < second[0] + second[2]
        and second[0] < first[0] + first[2]
        and first[1] < second[1] + second[3]
        and second[1] < first[1] + first[3]
    )


def main() -> None:
    import tkinter as tk
    from tkinter.font import Font

    updates: Queue[list | None] = Queue()

    def read() -> None:
        for line in sys.stdin:
            updates.put(json.loads(line))
        updates.put(None)

    Thread(target=read, daemon=True).start()
    root = tk.Tk()
    root.withdraw()
    font = Font(root, family="TkDefaultFont", size=9)
    windows: dict[str, tk.Label] = {}

    def show(marks: list[dict]) -> None:
        wanted = frame_windows(marks, lambda text: (font.measure(text) + 10, font.metrics("linespace") + 4))
        colors = {mark["label"]: COLORS[mark["status"]] for mark in marks}
        for key in set(windows) - set(wanted):
            windows.pop(key).master.destroy()
        for key, (x, y, width, height) in wanted.items():
            name, part = key.rsplit("/", 1)
            if key not in windows:
                top = tk.Toplevel(root)
                top.overrideredirect(True)
                top.attributes("-topmost", True)
                windows[key] = tk.Label(top, text=name if part == "label" else "", font=font, fg="white", bd=0)
                windows[key].place(x=0, y=0, relwidth=1, relheight=1)
            windows[key].configure(bg=colors[name])
            geometry = f"{width}x{height}+{x}+{y}"
            if windows[key].master.geometry() != geometry:
                windows[key].master.geometry(geometry)

    def poll() -> None:
        latest = ...
        try:
            while True:
                latest = updates.get_nowait()
                if latest is None:
                    root.destroy()
                    return
        except Empty:
            pass
        if latest is not ...:
            show(latest)
        root.after(30, poll)

    poll()
    root.mainloop()


if __name__ == "__main__":
    main()
