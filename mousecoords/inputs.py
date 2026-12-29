"""Moving the mouse and pressing keys, and reading keys from the user."""

from __future__ import annotations

import atexit
import contextlib
import os
import re
import sys
import tempfile
import time
from collections.abc import Iterator
from importlib import import_module
from queue import Empty, Queue
from types import ModuleType
from typing import Protocol

from .config import Action
from .errors import GuiUnavailable
from .screen import Point

_NAMED_KEYS = (
    frozenset(
        [
            "alt",
            "altleft",
            "altright",
            "backspace",
            "capslock",
            "ctrl",
            "ctrlleft",
            "ctrlright",
            "command",
            "delete",
            "down",
            "end",
            "enter",
            "esc",
            "home",
            "insert",
            "left",
            "menu",
            "numlock",
            "option",
            "optionleft",
            "optionright",
            "pagedown",
            "pageup",
            "pause",
            "printscreen",
            "right",
            "scrolllock",
            "shift",
            "shiftleft",
            "shiftright",
            "space",
            "tab",
            "up",
            "win",
            "winleft",
            "winright",
            "volumedown",
            "volumemute",
            "volumeup",
            "playpause",
            "nexttrack",
            "prevtrack",
            "add",
            "subtract",
            "multiply",
            "divide",
            "decimal",
        ]
    )
    | {f"f{n}" for n in range(1, 25)}
    | {f"num{n}" for n in range(10)}
)
_KEY_ALIASES = {"control": "ctrl", "cmd": "command", "return": "enter", "escape": "esc", "del": "delete", "plus": "+"}


def parse_keys(keys: str | None) -> list[str]:
    """Split ``ctrl+shift+s`` into key names the input backend understands."""
    if not isinstance(keys, str) or not keys.strip():
        raise ValueError("action type 'press' needs keys, for example 'space' or 'ctrl+s'.")
    names = []
    for part in keys.strip().split("+"):
        name = _KEY_ALIASES.get(part.strip().lower(), part.strip().lower())
        if name not in _NAMED_KEYS and not (len(name) == 1 and name.isprintable()):
            raise ValueError(f"unknown key '{part}' in '{keys}'; write '+' itself as 'plus'.")
        names.append(name)
    return names


def resolve_text(text: str | None) -> str:
    """Fill in ``${VARIABLE}``, so that a password need not be written in a profile."""
    if not isinstance(text, str) or not text:
        raise ValueError("action type 'type' needs text.")

    def value(match) -> str:
        if match[1] not in os.environ:
            raise ValueError(f"the environment variable {match[1]} is not set.")
        return os.environ[match[1]]

    return re.sub(r"\$\{(\w+)\}", value, text)


class Input(Protocol):
    """What the rest of the package needs from a mouse and keyboard."""

    def position(self) -> Point: ...
    def move(self, x: int, y: int) -> None: ...
    def button(self, x: int, y: int, button: str, down: bool) -> None: ...
    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None: ...
    def scroll(self, x: int, y: int, dx: int, dy: int) -> None: ...
    def key(self, name: str, down: bool) -> None: ...
    def write(self, text: str) -> None: ...

    def check(self) -> None:
        """Raise ``failsafe_error`` when the user has pushed the pointer into a corner."""


def allow_missing_xauthority() -> None:
    """Let python-xlib connect to displays without access control, as in containers.

    It fails without an authority file, and prints a warning on stdout, in the middle of
    our JSON, when the file has no entries. Give it one that matches no host.
    """
    if not sys.platform.startswith("linux"):
        return
    path = os.environ.get("XAUTHORITY") or os.path.expanduser("~/.Xauthority")
    if os.path.exists(path) and os.path.getsize(path):
        return
    descriptor, path = tempfile.mkstemp(prefix="mousecoords-", suffix=".Xauthority")
    atexit.register(lambda: os.path.exists(path) and os.unlink(path))
    with os.fdopen(descriptor, "wb") as stream:
        family, fields = 256, (b"none", b"0", b"none", b"none")
        stream.write(family.to_bytes(2, "big"))
        for field in fields:
            stream.write(len(field).to_bytes(2, "big") + field)
    os.environ["XAUTHORITY"] = path


def load_pyautogui():
    """Import pyautogui, which connects to the display while being imported."""
    allow_missing_xauthority()
    # It imports mouseinfo, a separate program we never open. On Linux that ends the whole
    # process when tkinter is missing, which clicking does not need.
    sys.modules.setdefault("mouseinfo", ModuleType("mouseinfo"))
    try:
        return import_module("pyautogui")
    except Exception as exc:
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
            reason = "DISPLAY is not set"
        else:
            reason = str(exc) or type(exc).__name__
        raise GuiUnavailable(f"This needs a desktop session: {reason}.") from exc


class LiveInput:
    """The real mouse and keyboard, through pyautogui."""

    def __init__(self, failsafe: bool = True):
        self._gui = load_pyautogui()
        self._gui.PAUSE = 0
        self._gui.FAILSAFE = failsafe
        self.failsafe = failsafe
        self.failsafe_error = self._gui.FailSafeException

    def position(self) -> Point:
        x, y = self._gui.position()
        return int(x), int(y)

    def move(self, x: int, y: int) -> None:
        self._gui.moveTo(x, y)

    def button(self, x: int, y: int, button: str, down: bool) -> None:
        if down:
            self._gui.mouseDown(x, y, button=button)
        else:
            with self._always():
                self._gui.mouseUp(x, y, button=button)

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        for count in range(clicks):
            if count:
                time.sleep(0.05)
            self.button(x, y, button, True)
            time.sleep(0.03)  # programs that poll the mouse miss a click without any length
            self.button(x, y, button, False)

    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        if dy:
            self._gui.scroll(dy, x, y)
        if dx:
            self._gui.hscroll(dx, x, y)

    def key(self, name: str, down: bool) -> None:
        if not self._gui.isValidKey(name):
            raise ValueError(f"key '{name}' cannot be pressed on this platform")
        if down:
            self._gui.keyDown(name)
        else:
            with self._always():
                self._gui.keyUp(name)

    def write(self, text: str) -> None:
        for character in text:
            if not self._gui.isValidKey(character):
                raise ValueError(f"the character {character!r} cannot be typed on this platform")
        self._gui.write(text, interval=0.01)

    def check(self) -> None:
        self._gui.failSafeCheck()

    @contextlib.contextmanager
    def _always(self) -> Iterator[None]:
        """Let releases through the failsafe, or an emergency stop would leave keys held."""
        self._gui.FAILSAFE = False
        try:
            yield
        finally:
            self._gui.FAILSAFE = self.failsafe


def perform(action: Action, point: Point, device: Input) -> None:
    """Carry out a target's action at a point."""
    if action.type == "none":
        return
    if action.type == "move":
        device.move(*point)
    elif action.type == "scroll":
        device.scroll(*point, 0, action.amount)
    elif action.type == "type":
        device.click(*point)
        device.write(resolve_text(action.text))
    elif action.type == "press":
        held = []
        try:
            for name in parse_keys(action.keys):
                device.key(name, True)
                held.append(name)
        finally:
            for name in reversed(held):
                device.key(name, False)
    else:
        button = {"right_click": "right", "middle_click": "middle"}.get(action.type, "left")
        device.click(*point, button=button, clicks=2 if action.type == "double_click" else 1)


def resting_place(point: Point, size: tuple[int, int]) -> Point:
    """The middle of the screen edge farthest from a point: away from targets, but not a corner."""
    return (1 if point[0] > size[0] // 2 else size[0] - 2, size[1] // 2)


@contextlib.contextmanager
def pointer_away(device: Input, size: tuple[int, int]) -> Iterator[None]:
    """Take the pointer off the program for a moment: buttons change color under it."""
    point = device.position()
    device.move(*resting_place(point, size))
    time.sleep(0.2)
    try:
        yield
    finally:
        device.move(*point)


# ----------------------------------------------------------------------
# Keys from the user
# ----------------------------------------------------------------------


# Space is easy to find. Ctrl types nothing into the program under the pointer.
PICK_KEYS = frozenset({"space", "ctrl", "ctrl_l", "ctrl_r"})


@contextlib.contextmanager
def key_reader() -> Iterator[Queue[str]]:
    """Yield a queue of pressed key names ("space", "esc", "q").

    With pynput installed the keys work whichever window has the focus. Without it they
    are read from the terminal, which needs no extra package and no root.
    """
    presses: Queue[str] = Queue()
    listener = _global_listener(presses)
    if listener is not None:
        try:
            yield presses
        finally:
            listener.stop()
            _discard_typed_keys()
        return
    if not sys.stdin.isatty():
        raise GuiUnavailable("Reading keys needs a terminal, or pynput (install mousecoords[record]).")
    with _terminal_keys() as poll:
        yield _PolledQueue(poll)


def _global_listener(presses: Queue[str]):
    allow_missing_xauthority()
    try:
        from pynput import keyboard
    except Exception:  # not installed, or no display to listen on
        return None

    def on_press(key) -> None:
        presses.put(key_name(key) or "")

    listener = keyboard.Listener(on_press=on_press)
    listener.start()
    return listener


def key_name(key) -> str | None:
    """A lowercase name for a pynput key."""
    name = getattr(key, "name", None)
    if name:
        return name.lower()
    char = getattr(key, "char", None)
    return "space" if char == " " else char


class _PolledQueue(Queue):
    """A queue filled by polling the terminal while someone waits on it."""

    def __init__(self, poll):
        super().__init__()
        self._poll = poll

    def get(self, block: bool = True, timeout: float | None = None) -> str:
        pressed = self._poll(timeout)
        if pressed is None:
            raise Empty
        return pressed


@contextlib.contextmanager
def _terminal_keys():
    names = {" ": "space", "\x1b": "esc", "\r": "enter", "\n": "enter"}
    if sys.platform == "win32":
        import msvcrt
        import time

        def poll(timeout):
            deadline = None if timeout is None else time.monotonic() + timeout
            while not msvcrt.kbhit():
                if deadline is not None and time.monotonic() >= deadline:
                    return None
                time.sleep(0.02)
            char = msvcrt.getwch()
            if char == "\x03":
                raise KeyboardInterrupt
            return names.get(char, char.lower())

        yield poll
        return

    import select
    import termios
    import tty

    stream = sys.stdin.fileno()
    saved = termios.tcgetattr(stream)

    def poll(timeout):
        if not select.select([stream], [], [], timeout)[0]:
            return None
        char = os.read(stream, 1).decode("latin-1")
        return names.get(char, char.lower())

    try:
        tty.setcbreak(stream)
        yield poll
    finally:
        termios.tcsetattr(stream, termios.TCSAFLUSH, saved)


def _discard_typed_keys() -> None:
    """Keys seen by the global listener were also typed into the terminal."""
    if sys.platform == "win32" or not sys.stdin.isatty():
        return
    import termios

    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
