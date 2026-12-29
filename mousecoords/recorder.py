"""Recording mouse and keyboard input to JSON, and playing it back."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Event as ThreadEvent

from .errors import MacroError
from .files import write_private
from .inputs import Input
from .screen import Screen, color_distance

MOVE, CLICK, SCROLL = "mouse_move", "mouse_click", "mouse_scroll"
KEY_PRESS, KEY_RELEASE = "key_press", "key_release"
WAIT, CONDITION = "wait", "condition"
_REQUIRED = {
    MOVE: ("x", "y"),
    CLICK: ("x", "y"),
    SCROLL: ("x", "y"),
    KEY_PRESS: ("key",),
    KEY_RELEASE: ("key",),
    WAIT: (),
    CONDITION: ("x", "y", "check_color"),
}

# pynput names keys differently from pyautogui.
_PLAYBACK_KEYS = {
    "alt_l": "altleft",
    "alt_r": "altright",
    "alt_gr": "altright",
    "caps_lock": "capslock",
    "cmd": "win",
    "cmd_l": "winleft",
    "cmd_r": "winright",
    "ctrl_l": "ctrlleft",
    "ctrl_r": "ctrlright",
    "num_lock": "numlock",
    "page_down": "pagedown",
    "page_up": "pageup",
    "print_screen": "printscreen",
    "scroll_lock": "scrolllock",
    "shift_l": "shiftleft",
    "shift_r": "shiftright",
    "media_play_pause": "playpause",
    "media_next": "nexttrack",
    "media_previous": "prevtrack",
    "media_volume_up": "volumeup",
    "media_volume_down": "volumedown",
    "media_volume_mute": "volumemute",
}


@dataclass
class Event:
    """One recorded input event, ``timestamp`` seconds after the start."""

    type: str
    timestamp: float
    x: int | None = None
    y: int | None = None
    button: str | None = None
    key: str | None = None
    pressed: bool | None = None
    dx: int | None = None
    dy: int | None = None
    # Wait for a pixel to have this color before going on.
    check_color: tuple | None = None
    color_tolerance: int | None = None
    timeout: float | None = None

    def to_dict(self) -> dict:
        return {key: value for key, value in asdict(self).items() if value is not None}

    def describe(self) -> str:
        if self.type == CLICK:
            return f"{self.button or 'left'} button {'up' if self.pressed is False else 'down'} at ({self.x}, {self.y})"
        if self.type == SCROLL:
            return f"scroll ({self.dx or 0}, {self.dy or 0}) at ({self.x}, {self.y})"
        if self.type == MOVE:
            return f"move to ({self.x}, {self.y})"
        if self.type == CONDITION:
            return f"wait for rgb{tuple(self.check_color)} at ({self.x}, {self.y})"
        if self.type == WAIT:
            return "wait"
        return f"key {self.key} {'down' if self.type == KEY_PRESS else 'up'}"


@dataclass
class Macro:
    """A list of events in time order."""

    events: list[Event]

    @property
    def duration(self) -> float:
        return self.events[-1].timestamp if self.events else 0.0

    def save(self, path: str | Path) -> Path:
        data = {
            "version": "2.0",
            "event_count": len(self.events),
            "duration": round(self.duration, 4),
            "events": [event.to_dict() for event in self.events],
        }
        return write_private(path, json.dumps(data, indent=2) + "\n")

    @classmethod
    def load(cls, path: str | Path) -> Macro:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            raise MacroError(f"Cannot read macro '{path}': {getattr(exc, 'strerror', None) or exc}.") from exc
        except json.JSONDecodeError as exc:
            raise MacroError(f"'{path}' is not valid JSON: {exc}.") from exc
        raw_events = data.get("events") if isinstance(data, dict) else None
        if not isinstance(raw_events, list):
            raise MacroError(f"'{path}' is not a macro: it has no 'events' list.")
        return cls([_event(raw, f"event {i}") for i, raw in enumerate(raw_events)])


def _event(raw, where: str) -> Event:
    if not isinstance(raw, dict) or raw.get("type") not in _REQUIRED:
        kind = raw.get("type") if isinstance(raw, dict) else raw
        raise MacroError(f"{where}: unknown type {kind!r}; use one of: {', '.join(_REQUIRED)}.")
    unknown = set(raw) - set(Event.__dataclass_fields__)
    if unknown:
        raise MacroError(f"{where}: unknown key '{sorted(unknown)[0]}'.")
    if raw.get("timestamp") is None:
        raise MacroError(f"{where}: 'timestamp' must be a number of seconds.")
    for key in _REQUIRED[raw["type"]]:
        if raw.get(key) is None:
            raise MacroError(f"{where}: {raw['type']} needs '{key}'.")
    for key, (valid, meaning) in _VALUES.items():
        if raw.get(key) is not None and not valid(raw[key]):
            raise MacroError(f"{where}: '{key}' must be {meaning}, not {raw[key]!r}.")
    return Event(**raw)


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _seconds(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < float("inf")


def _color(value) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(_whole(part) and 0 <= part <= 255 for part in value)


_VALUES: dict[str, tuple[Callable, str]] = {
    "timestamp": (_seconds, "a number of seconds"),
    "timeout": (_seconds, "a number of seconds"),
    **dict.fromkeys(("x", "y", "dx", "dy", "color_tolerance"), (_whole, "a whole number")),
    "button": (lambda value: value in ("left", "middle", "right"), "left, middle or right"),
    "key": (lambda value: isinstance(value, str), "text"),
    "pressed": (lambda value: isinstance(value, bool), "true or false"),
    "check_color": (_color, "three numbers from 0 to 255"),
}


class Recorder:
    """Turns pynput callbacks into events. ESC stops the recording."""

    def __init__(self, record_moves: bool = False, clock: Callable[[], float] = time.monotonic):
        self.record_moves = record_moves
        self.events: list[Event] = []
        self.done = ThreadEvent()
        self._clock = clock
        self._start = clock()
        self._down: set[str] = set()  # keys and buttons pressed since the start

    def record(self, on_ready: Callable[[], None] = lambda: None) -> Macro:
        """Record until ESC or Ctrl+C. ``on_ready`` is called once input is being seen."""
        from pynput import keyboard, mouse

        listeners = [
            mouse.Listener(
                on_click=self.on_click,
                on_scroll=self.on_scroll,
                on_move=self.on_move if self.record_moves else None,
            ),
            keyboard.Listener(on_press=self.on_press, on_release=self.on_release),
        ]
        for listener in listeners:
            listener.start()
        for listener in listeners:
            listener.wait()
        time.sleep(0.2)  # on X11 the first events after that can still be lost
        self._start = self._clock()
        on_ready()
        try:
            while not self.done.wait(0.1):
                pass
        except KeyboardInterrupt:
            self._drop_interrupt()
        finally:
            for listener in listeners:
                listener.stop()
        return Macro(self.events)

    def _add(self, kind: str, **fields) -> None:
        self.events.append(Event(kind, round(self._clock() - self._start, 4), **fields))

    def _paired(self, name: str, pressed: bool) -> bool:
        """Skip releases of things pressed before the recording, like the Enter that started it."""
        if pressed:
            self._down.add(name)
            return True
        if name in self._down:
            self._down.remove(name)
            return True
        return False

    def on_click(self, x, y, button, pressed) -> None:
        # Side buttons cannot be played back on every platform.
        if button.name in ("left", "middle", "right") and self._paired(f"button {button.name}", pressed):
            self._add(CLICK, x=int(x), y=int(y), button=button.name, pressed=pressed)

    def on_scroll(self, x, y, dx, dy) -> None:
        self._add(SCROLL, x=int(x), y=int(y), dx=int(dx), dy=int(dy))

    def on_move(self, x, y) -> None:
        self._add(MOVE, x=int(x), y=int(y))

    def on_press(self, key):
        name = recorded_key_name(key)
        if name == "esc":
            self.done.set()
            return False
        if name and self._paired(name, True):
            self._add(KEY_PRESS, key=name, pressed=True)
        return None

    def on_release(self, key) -> None:
        name = recorded_key_name(key)
        if name and name not in self._down:
            name = name.swapcase()  # Shift went up first: "A" was pressed, "a" is released
        if name and self._paired(name, False):
            self._add(KEY_RELEASE, key=name, pressed=False)

    def _drop_interrupt(self) -> None:
        """Remove the Ctrl+C that ended the recording."""
        for index in range(len(self.events) - 1, -1, -1):
            event = self.events[index]
            if event.type == KEY_PRESS and event.key in ("ctrl", "ctrl_l", "ctrl_r"):
                del self.events[index:]
                return


def recorded_key_name(key) -> str | None:
    """The name saved for a pynput key."""
    name = getattr(key, "name", None)
    if name:
        return name
    char = getattr(key, "char", None)
    if char and len(char) == 1 and ord(char) < 32:
        return chr(ord(char) + 96)  # Windows reports Ctrl+C as the control character
    return char


def playback_key_name(key: str) -> str:
    return _PLAYBACK_KEYS.get(key, key)


class Player:
    """Replays events with their timing. Nothing stays held down when it stops."""

    def __init__(self, device: Input, screen: Screen, stop: ThreadEvent | None = None):
        self._device = device
        self._screen = screen
        self._stop = stop or ThreadEvent()
        self._keys: dict[str, None] = {}  # held, in order
        self._buttons: dict[str, tuple[int, int]] = {}
        self.skipped_keys: dict[str, str] = {}  # name -> reason

    def play(self, macro: Macro, speed: float = 1.0, repeat: int = 1, on_event: Callable | None = None) -> int:
        """Play a macro; ``repeat=0`` loops until stopped. Returns the completed passes."""
        if speed <= 0:
            raise MacroError("The speed must be greater than zero.")
        taps = _presses_without_release(macro.events)
        passes = 0
        try:
            while macro.events and (repeat == 0 or passes < repeat):
                start = time.monotonic()
                for index, event in enumerate(macro.events):
                    if self._pause(start + event.timestamp / speed):
                        return passes
                    if event.type == CONDITION:
                        start += self._wait_for_color(event)
                    else:
                        self._send(event, tap=index in taps)
                    if on_event:
                        on_event(event)
                passes += 1
        finally:
            self._release_all()
        return passes

    def _pause(self, until: float) -> bool:
        """Wait for a moment. Returns True when stopped, and notices the pointer in a corner."""
        while (remaining := until - time.monotonic()) > 0:
            if self._stop.wait(min(remaining, 0.1)):
                return True
            self._device.check()
        return self._stop.is_set()

    def _send(self, event: Event, tap: bool) -> None:
        if event.type == MOVE:
            self._device.move(event.x, event.y)
        elif event.type == SCROLL:
            self._device.scroll(event.x, event.y, event.dx or 0, event.dy or 0)
        elif event.type == CLICK:
            button = event.button or "left"
            if event.pressed is False:
                self._device.button(event.x, event.y, button, False)
                self._buttons.pop(button, None)
            elif tap:
                self._device.click(event.x, event.y, button)
            else:
                self._buttons[button] = (event.x, event.y)
                self._device.button(event.x, event.y, button, True)
        elif event.type in (KEY_PRESS, KEY_RELEASE):
            self._key(playback_key_name(event.key), event.type == KEY_PRESS, tap)

    def _key(self, name: str, down: bool, tap: bool) -> None:
        if name in self.skipped_keys:
            return
        try:
            if down:
                self._device.key(name, True)
                self._keys[name] = None
            if tap or not down:
                self._device.key(name, False)
                self._keys.pop(name, None)
        except ValueError as exc:
            self.skipped_keys[name] = str(exc)

    def _wait_for_color(self, event: Event) -> float:
        """Block until the pixel has the color. Returns how long that took."""
        started = time.monotonic()
        timeout = 10.0 if event.timeout is None else event.timeout
        tolerance = 3 if event.color_tolerance is None else event.color_tolerance
        while not self._stop.is_set():
            actual = self._screen.grab().pixel((event.x, event.y))
            if actual is not None and color_distance(actual, event.check_color) <= tolerance:
                break
            if time.monotonic() - started >= timeout:
                raise MacroError(
                    f"Stopped: pixel ({event.x}, {event.y}) was rgb{actual}, not "
                    f"rgb{tuple(event.check_color)}, for {timeout:g} seconds."
                )
            self._pause(time.monotonic() + 0.1)
        return time.monotonic() - started

    def _release_all(self) -> None:
        for button, (x, y) in self._buttons.items():
            self._device.button(x, y, button, False)
        for name in reversed(self._keys):
            self._device.key(name, False)
        self._buttons.clear()
        self._keys.clear()


def _presses_without_release(events: list[Event]) -> set[int]:
    """Indexes of presses to play as a tap: hand-written macros may list presses only."""
    taps: set[int] = set()
    released: set[tuple] = set()
    for index in range(len(events) - 1, -1, -1):
        event = events[index]
        if event.type == CLICK:
            name, down = (CLICK, event.button or "left"), event.pressed is not False
        elif event.type in (KEY_PRESS, KEY_RELEASE):
            name, down = (KEY_PRESS, event.key), event.type == KEY_PRESS
        else:
            continue
        if not down:
            released.add(name)
        elif name not in released:
            taps.add(index)
        elif event.type == CLICK:
            released.remove(name)  # a held key repeats its press, a button does not
    return taps
