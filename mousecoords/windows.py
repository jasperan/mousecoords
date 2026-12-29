"""Finding a window by title, so coordinates can follow it around the desktop."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

from .config import Window
from .errors import WindowError, WindowNotFound
from .inputs import allow_missing_xauthority
from .screen import Rect


@dataclass(frozen=True)
class WindowInfo:
    title: str
    rect: Rect


def list_windows() -> list[WindowInfo]:
    """Visible windows with a title, topmost first where the platform tells."""
    try:
        if sys.platform == "win32":
            return _windows()
        if sys.platform == "darwin":
            return _macos()
        return _x11()
    except Exception as exc:
        raise WindowError(f"Could not list windows: {exc or type(exc).__name__}") from exc


def find_window(wanted: Window, windows: list[WindowInfo] | None = None) -> WindowInfo:
    """The first window with the wanted title."""
    matches = {
        "exact": lambda title: title == wanted.title,
        "contains": lambda title: wanted.title.casefold() in title.casefold(),
        "regex": lambda title: re.search(wanted.title, title) is not None,
    }[wanted.title_match]
    for window in list_windows() if windows is None else windows:
        if matches(window.title):
            return window
    rule = {"exact": "is", "contains": "contains", "regex": "matches"}[wanted.title_match]
    raise WindowNotFound(f"No window title {rule} '{wanted.title}'.")


def _windows() -> list[WindowInfo]:
    import pygetwindow

    return [
        WindowInfo(window.title, (window.left, window.top, window.width, window.height))
        for window in pygetwindow.getAllWindows()
        if window.title and window.visible and not window.isMinimized
    ]


def _macos() -> list[WindowInfo]:
    import Quartz

    options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    found = []
    for window in Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []:
        # The window name needs the screen recording permission; the owner name does not.
        title = window.get("kCGWindowName") or window.get("kCGWindowOwnerName")
        bounds = window.get("kCGWindowBounds")
        if title and bounds:
            rect = tuple(int(bounds[key]) for key in ("X", "Y", "Width", "Height"))
            found.append(WindowInfo(str(title), rect))
    return found


def _x11() -> list[WindowInfo]:
    from Xlib import X, error
    from Xlib.display import Display

    allow_missing_xauthority()
    display = Display()
    try:
        root = display.screen().root
        utf8, name_atom = display.intern_atom("UTF8_STRING"), display.intern_atom("_NET_WM_NAME")
        found: list[WindowInfo] = []

        def as_text(value, encoding: str) -> str:
            # pynput and pyautogui install rival Xlib packages; one returns bytes.
            return value if isinstance(value, str) else bytes(value).decode(encoding, "replace")

        def title_of(window) -> str:
            prop = window.get_full_property(name_atom, utf8)
            if prop:
                return as_text(prop.value, "utf-8")
            return as_text(window.get_wm_name() or "", "latin-1")

        def visit(window, depth: int) -> None:
            # Window managers wrap clients in frames, so look a few levels down.
            for child in reversed(window.query_tree().children):
                try:
                    if child.get_attributes().map_state != X.IsViewable:
                        continue
                    title = title_of(child)
                    if title:
                        size, origin = child.get_geometry(), child.translate_coords(root, 0, 0)
                        # translate_coords(root, 0, 0) is the root origin seen from the child.
                        found.append(WindowInfo(title, (-origin.x, -origin.y, size.width, size.height)))
                    elif depth < 3:
                        visit(child, depth + 1)
                except error.XError:
                    continue  # closed while we were looking

        visit(root, 0)
        return found
    finally:
        display.close()
