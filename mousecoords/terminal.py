"""Printing: color when it helps, plain text when piped, and no escape codes from files."""

from __future__ import annotations

import json
import os
import re
import sys
import time

from .config import Profile
from .locator import Detection
from .runtime import Observer, RunResult

_STYLES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(text: object) -> str:
    """Drop control characters: names in shared profiles must not drive the terminal."""
    return _CONTROL.sub("", str(text))


def use_color(stream=None) -> bool:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    return stream.isatty() and os.environ.get("TERM") != "dumb"


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def paint(text: object, *styles: str, stream=None) -> str:
    text = clean(text)
    if not use_color(stream):
        return text
    return f"\x1b[{';'.join(_STYLES[style] for style in styles)}m{text}\x1b[0m"


def swatch(rgb: tuple) -> str:
    """A small block in the given color, on terminals that show color."""
    if not use_color():
        return ""
    return f"\x1b[48;2;{rgb[0]};{rgb[1]};{rgb[2]}m    \x1b[0m"


def print_json(payload: object) -> None:
    print(json.dumps(payload, indent=2, default=str), flush=True)


def print_error(message: str, hint: str | None = None) -> None:
    print(f"{paint('error:', 'red', 'bold', stream=sys.stderr)} {clean(message)}", file=sys.stderr)
    if hint:
        print(f"  {clean(hint)}", file=sys.stderr)


def print_issues(result) -> None:
    for issue in result.issues:
        color = "red" if issue.level == "error" else "yellow"
        print(f"  {paint(f'{issue.level:<8}', color)} {clean(issue.message)}  {paint(issue.code, 'dim')}")


def print_detections(detections: list[Detection]) -> None:
    """One line per target, and the reason for each miss."""
    width = max((len(clean(d.target.name)) for d in detections), default=0)
    for detection in detections:
        mark = paint("found  ", "yellow" if detection.ambiguous else "green")
        if not detection.found:
            mark = paint("missing", "red")
        name = clean(detection.target.name).ljust(width)
        best = detection.best
        if best is None:
            print(f"  {mark}  {name}  no selectors")
            continue
        print(f"  {mark}  {name}  {paint(best.selector.type.ljust(8), 'dim')}  {clean(best.detail)}")
        for attempt in detection.attempts:
            if attempt is not best:
                tried = f"tried {attempt.selector.type}: {attempt.detail}"
                print(f"           {' ' * width}  {paint(tried, 'dim')}")


ACTION_WORDS = {
    "click": "click",
    "double_click": "double-click",
    "right_click": "right-click",
    "middle_click": "middle-click",
    "move": "move to",
    "type": "type into",
    "scroll": "scroll at",
    "none": "saw",
}


def describe_action(record) -> str:
    verb = f"press {record.keys} for" if record.action == "press" else ACTION_WORDS[record.action]
    text = f"{verb} {record.button_name} at ({record.x}, {record.y})"
    return text if record.executed else f"would {text}"


class PlainOutput(Observer):
    """A line per event, for pipes, logs and terminals without Rich."""

    def __init__(self, failsafe: bool = True):
        self._failsafe = failsafe

    def _line(self, kind: str, text: str, color: str = "dim") -> None:
        print(f"{paint(time.strftime('%H:%M:%S'), 'dim')}  {paint(f'{kind:<7}', color)} {clean(text)}", flush=True)

    def started(self, profile: Profile, result: RunResult) -> None:
        mode = "dry run, nothing will be clicked" if result.dry_run else "live"
        self._line("start", f"{profile.name}: {plural(len(profile.targets), 'target')}, {mode}")
        if self._failsafe and not result.dry_run:
            self._line("info", "Ctrl+C stops. So does pushing the mouse into a corner of the screen.")

    def acted(self, record, detection, frame) -> None:
        self._line("action", describe_action(record), "cyan")

    def moved(self, before: str, after: str, trigger: str) -> None:
        self._line("state", f"{before} -> {after}", "yellow")

    def noted(self, level: str, message: str) -> None:
        self._line(level, message, "red" if level == "error" else "yellow")


STOP_REASONS = {
    "once": "one cycle done",
    "duration": "time is up",
    "finished": "reached a final state",
    "interrupted": "stopped by you",
    "failsafe": "failsafe",
    "error": "error",
}


def format_value(value: object) -> str:
    """An OCR value: numbers with separators, text as it was read."""
    return f"{value:,.15g}" if isinstance(value, float) else clean(value)


def print_summary(result: RunResult, brief: bool = False) -> None:
    """How the run ended. The brief form skips what a dashboard has just shown."""
    outcome = paint(STOP_REASONS[result.stop_reason], "green" if result.ok else "red", "bold")
    acted = f"{len(result.actions)} detected, 0 executed" if result.dry_run else plural(result.total, "action")
    looks = f"{plural(result.cycle_count, 'look')} in {result.elapsed:.1f}s"
    print(f"\n{outcome}  {acted}, {looks}, state {clean(result.final_phase)}")
    if brief:
        return
    for name, count in result.counts.items():
        print(f"  {count:>5}  {clean(name)}")
    for name, value in result.ocr.items():
        print(f"  {clean(name)}: {format_value(value)}")
    for message in result.errors:
        print(f"  {paint(message, 'red')}")
