"""The automation loop: look, act on what is found, look again."""

from __future__ import annotations

import contextlib
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from threading import Event
from typing import Any

from .config import Profile, Target
from .errors import ExpectedError, OcrUnavailable, WindowNotFound
from .inputs import Input, perform, resting_place
from .locator import Detection, Locator, Placement, place
from .screen import Frame, Screen
from .state_machine import StateMachine
from .vision import parse_number, read_text
from .watcher import difference
from .windows import title_at

MAX_ACTIONS_KEPT = 10_000
OCR_INTERVAL = 2.0
SLOW_LOOK = 0.25  # seconds after which a frame is checked again before acting on it


@dataclass
class ActionRecord:
    """One target that was found, and acted on unless this is a dry run."""

    button_name: str
    action: str
    x: int
    y: int
    detector: str
    score: float | None
    detected: bool
    executed: bool
    timestamp: float
    phase_before: str
    phase_after: str
    keys: str | None = None


@dataclass
class TargetStatus:
    """Where a target stands after a look at the screen."""

    name: str
    status: str  # found, missing, covered, cooldown, limit, waiting
    count: int = 0
    detection: Detection | None = None


@dataclass
class RunResult:
    """What happened during a run."""

    profile: str
    command: str = "run"
    dry_run: bool = False
    once: bool = False
    duration_limit: float | None = None
    started_at: float = field(default_factory=time.time)
    ended_at: float = 0.0
    cycle_count: int = 0
    final_phase: str = ""
    stop_reason: str = ""  # once, duration, finished, interrupted, failsafe, error
    actions: deque[ActionRecord] = field(default_factory=lambda: deque(maxlen=MAX_ACTIONS_KEPT))
    errors: list[str] = field(default_factory=list)
    ocr: dict[str, Any] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    transitions: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    @property
    def elapsed(self) -> float:
        return (self.ended_at or time.time()) - self.started_at

    @property
    def stats(self) -> dict[str, Any]:
        return {
            **self.counts,
            "Total Clicks": self.total,
            "Transitions": self.transitions,
            "Session": format_duration(self.elapsed),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "stop_reason": self.stop_reason,
            "command": self.command,
            "mode": "Dry Run" if self.dry_run else "Automation Run",
            "profile": self.profile,
            "dry_run": self.dry_run,
            "once": self.once,
            "duration_limit": self.duration_limit,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "elapsed_seconds": round(self.elapsed, 3),
            "cycle_count": self.cycle_count,
            "iterations": self.cycle_count,
            "final_phase": self.final_phase,
            "actions": [asdict(action) for action in self.actions],
            "errors": list(self.errors),
            "ocr": dict(self.ocr),
            "stats": self.stats,
        }


def format_duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m{secs:02d}s" if hours else f"{minutes}m{secs:02d}s"


class Observer:
    """Follows a run. The dashboard, plain output, overlay and report are observers."""

    def started(self, profile: Profile, result: RunResult) -> None: ...
    def looked(self, state: str, statuses: list[TargetStatus], result: RunResult) -> None: ...
    def acted(self, record: ActionRecord, detection: Detection, frame: Frame) -> None: ...
    def moved(self, before: str, after: str, trigger: str) -> None: ...
    def noted(self, level: str, message: str) -> None: ...
    def finished(self, result: RunResult) -> None: ...


class _Watchers(Observer):
    """Sends every event to several observers."""

    def __init__(self, observers: list[Observer]):
        for event in ("started", "looked", "acted", "moved", "noted", "finished"):
            setattr(self, event, self._fan_out([getattr(observer, event) for observer in observers]))

    @staticmethod
    def _fan_out(calls):
        def send(*args) -> None:
            for call in calls:
                call(*args)

        return send


class _RegionReader:
    """Reads OCR regions in the background: Tesseract is far slower than a look."""

    def __init__(self, profile: Profile, notify: Observer):
        self._regions = profile.regions
        self._notify = notify
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="ocr")
        self._pending: Future | None = None
        self._due = 0.0
        self.values: dict[str, Any] = {}

    def offer(self, frame: Frame, placement: Placement) -> None:
        self._collect()
        if self._regions and self._pending is None and time.monotonic() >= self._due:
            self._due = time.monotonic() + OCR_INTERVAL
            self._pending = self._pool.submit(read_regions, self._regions, frame, placement)

    def close(self, screen: Screen, profile: Profile) -> None:
        """Read once more, so that the result has the text as the run left it."""
        if self._pending:
            wait([self._pending])
        self._due = 0.0
        with contextlib.suppress(ExpectedError, OSError):  # the run is over, keep the values it has
            frame = screen.grab()
            self.offer(frame, place(profile, frame.size))
        self._pool.shutdown(wait=True)
        self._collect()

    def _collect(self) -> None:
        if self._pending is None or not self._pending.done():
            return
        try:
            self.values.update(
                {name: value["value"] for name, value in self._pending.result().items() if value["value"] is not None}
            )
        except OcrUnavailable as exc:
            self._notify.noted("warning", str(exc))
            self._regions = []
        self._pending = None


def read_regions(regions, frame: Frame, placement: Placement) -> dict[str, dict]:
    """OCR each region: its text, the first number in it, and the value its mode asks for."""
    values = {}
    for region in regions:
        rect = frame.clip(placement.rect(region.rect))
        text = read_text(frame.crop(rect)) if rect[2] and rect[3] else ""
        number = parse_number(text)
        values[region.name] = {
            "region": list(rect),
            "text": text,
            "number": number,
            "value": number if region.mode == "number" else text,
        }
    return values


def run_session(
    profile: Profile,
    screen: Screen,
    device: Input | None,
    *,
    command: str = "run",
    dry_run: bool = False,
    once: bool = False,
    duration: float | None = None,
    ocr: bool = False,
    state: str | None = None,
    stop: Event | None = None,
    observers: list[Observer] | None = None,
) -> RunResult:
    """Run a profile until it finishes, times out, fails or is stopped.

    ``device`` may be None for a dry run. Errors end up in the result, not in an exception.
    """
    stop = stop or Event()
    notify = _Watchers(observers or [])
    result = RunResult(profile.name, command, dry_run, once, duration)
    machine = StateMachine(profile, state)
    locator = Locator(profile)
    reader = _RegionReader(profile, notify) if ocr else None
    deadline = time.monotonic() + duration if duration else None
    window_missing: str | None = None
    noted: set[str] = set()
    last_seen: dict[str, str] = {}

    def note_once(message: str) -> None:
        if message not in noted:
            noted.add(message)
            notify.noted("warning", message)

    def out_of_time() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    def act(target: Target, detection: Detection, frame: Frame) -> bool:
        """Act on a found target. Returns True when the state changed."""
        before, left = machine.state, None
        x, y = detection.point
        if dry_run:
            machine.cool_down(target)
        else:
            perform(target.action, (x, y), device)
            if profile.park_pointer and target.action.type != "none":
                device.move(*resting_place((x, y), frame.size))
            left = machine.record(target)
        record = ActionRecord(
            button_name=target.name,
            action=target.action.type,
            x=x,
            y=y,
            detector=detection.best.selector.type,
            score=detection.best.score,
            detected=True,
            executed=not dry_run,
            timestamp=time.time(),
            phase_before=before,
            phase_after=machine.state,
            keys=target.action.keys,
        )
        result.actions.append(record)
        result.counts = dict(machine.totals)
        result.transitions = machine.transitions
        notify.acted(record, detection, frame)
        if detection.ambiguous:
            note_once(
                f"{target.name}: {detection.best.alike} places look the same. Using the first; set index or rect."
            )
        if dry_run and machine.current and target.name in machine.current.transitions:
            following = machine.current.transitions[target.name]
            note_once(f"{target.name} would lead to state {following}. Rehearse that with --state {following}.")
        if left is not None:
            notify.moved(before, machine.state, target.name)
        return left is not None

    def look() -> tuple[Frame, Placement]:
        frame = screen.grab()
        return frame, place(profile, frame.size)

    def still_there(detection: Detection, frame: Frame, placement: Placement) -> bool:
        """Finding text takes a while. Check that the spot has not changed in the meantime."""
        if time.monotonic() - frame.taken_at < SLOW_LOOK:
            return True
        now, placement_now = look()
        x, y = detection.point
        rect = frame.clip(detection.best.bounds or (x, y, 1, 1))
        return placement_now == placement and difference(frame.crop(rect), now.crop(rect)) < 10

    def cycle() -> None:
        nonlocal window_missing
        result.cycle_count += 1
        watched, state = machine.watched, machine.state
        statuses = {target.name: TargetStatus(target.name, "waiting") for target in watched}
        try:
            frame, placement = look()
            window_missing = None
            if reader:
                reader.offer(frame, placement)
                result.ocr = dict(reader.values)
            stale = False
            for target in watched:
                if stop.is_set() or out_of_time():
                    break
                status = statuses[target.name]
                status.status = machine.blocked(target) or "missing"
                if status.status != "missing":
                    continue
                if stale:  # the last action may have changed the screen
                    (frame, placement), stale = look(), False
                status.detection = detection = locator.locate(target, frame, placement)
                last_seen[target.name] = detection.best.detail
                if not detection.found or stop.is_set():
                    continue
                if not still_there(detection, frame, placement):
                    stale = True
                    continue
                if placement.window and (above := title_at(detection.point)) not in (None, placement.window.title):
                    status.status = "covered"
                    note_once(f"{target.name} is covered by the window '{above}'. Not clicking through it.")
                    continue
                status.status = "found"
                if act(target, detection, frame) or target.priority:
                    break
                # Only a real action can have changed the screen. Dry runs and
                # "none" targets leave it alone, so reuse this frame for the next target.
                stale = not dry_run and target.action.type != "none"
        except WindowNotFound as exc:
            window_missing = str(exc)
            note_once(f"{exc} Waiting for it.")
        for name, status in statuses.items():
            status.count = machine.totals[name]
        notify.looked(state, list(statuses.values()), result)

    def rest() -> None:
        """Wait for the next look, ready to be stopped by a signal or the corner."""
        until = time.monotonic() + profile.poll_interval
        if deadline is not None:
            until = min(until, deadline)
        while (remaining := until - time.monotonic()) > 0 and not stop.wait(min(remaining, 0.1)):
            if device:
                device.check()

    def last_look() -> str:
        """What the current state was waiting for, for the message that it took too long."""
        lines = [f"  {name}: {last_seen[name]}" for name in (t.name for t in machine.watched) if name in last_seen]
        return "\n".join(["", *lines]) if lines else ""

    def time_out() -> None:
        """Leave a state that took too long."""
        expired = machine.current
        if expired.on_timeout is None:
            raise ExpectedError(f"State '{expired.name}' timed out after {expired.timeout:g} seconds.{last_look()}")
        machine.go(expired.on_timeout)
        result.transitions = machine.transitions
        notify.moved(expired.name, machine.state, "its timeout")

    notify.started(profile, result)
    try:
        if device and profile.park_pointer:
            device.move(*resting_place(device.position(), screen.grab().size))
        while not result.stop_reason:
            if device:
                device.check()
            if stop.is_set():
                result.stop_reason = "interrupted"
            elif machine.finished:
                result.stop_reason = "finished"
            elif out_of_time():
                result.stop_reason = "duration"
            elif machine.timed_out and not dry_run:
                time_out()
            else:
                cycle()
                if once:
                    result.stop_reason = "once"
                elif not machine.finished:
                    rest()
        if window_missing:
            result.errors.append(window_missing)
        elif result.stop_reason == "duration" and not dry_run and any(state.final for state in profile.states):
            result.errors.append(f"Time ran out in state '{machine.state}', before a final state.{last_look()}")
    except KeyboardInterrupt:
        result.stop_reason = "interrupted"
    except Exception as exc:
        if isinstance(exc, getattr(device, "failsafe_error", ())):
            result.stop_reason = "failsafe"
            message = "Stopped by the failsafe: the mouse was in a corner of the screen."
        else:
            result.stop_reason = "error"
            message = str(exc) if isinstance(exc, (ExpectedError, OSError)) else f"{type(exc).__name__}: {exc}"
        result.errors.append(message)
        notify.noted("error", message)
    finally:
        if reader:
            reader.close(screen, profile)
            result.ocr = dict(reader.values)
        result.ended_at = time.time()
        result.final_phase = machine.state
        notify.finished(result)
    return result
