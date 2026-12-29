"""A live dashboard for a run, drawn with Rich."""

from __future__ import annotations

import time
from collections import deque

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.table import Table
from rich.text import Text

from .config import Profile
from .runtime import Observer, RunResult, TargetStatus, format_duration
from .terminal import clean, describe_action, format_value

LOG_LINES = 8
_STATUS = {
    "found": ("found", "bold green"),
    "missing": ("not seen", "dim"),
    "covered": ("covered", "red"),
    "cooldown": ("cooldown", "yellow"),
    "limit": ("limit reached", "magenta"),
    "waiting": ("waiting", "dim"),
}


class Dashboard(Observer):
    """Shows every watched target, how it was found, and what happened last."""

    def __init__(self, console: Console | None = None, failsafe: bool = True):
        self._console = console or Console()
        self._failsafe = failsafe
        self._log: deque[Text] = deque(maxlen=LOG_LINES)
        self._statuses: dict[str, TargetStatus] = {}
        self._watched: set[str] = set()
        self._seen: dict[str, str] = {}  # last known detail, kept through cooldowns
        self._state = ""
        self._live = Live(console=self._console, auto_refresh=False, transient=False)

    def started(self, profile: Profile, result: RunResult) -> None:
        self._profile = profile
        self._result = result
        self._statuses = {target.name: TargetStatus(target.name, "waiting") for target in profile.targets}
        self._live.start()
        self._draw()

    def looked(self, state: str, statuses: list[TargetStatus], result: RunResult) -> None:
        self._state = state
        self._watched = {status.name for status in statuses}
        for status in statuses:
            self._statuses[status.name] = status
            if status.detection and status.detection.best:
                best = status.detection.best
                self._seen[status.name] = best.detail
        self._draw()

    def acted(self, record, detection, frame) -> None:
        self._add(describe_action(record), "cyan")

    def moved(self, before: str, after: str, trigger: str) -> None:
        self._add(f"state {before} -> {after}", "yellow")

    def noted(self, level: str, message: str) -> None:
        self._add(message, "bold red" if level == "error" else "yellow")

    def finished(self, result: RunResult) -> None:
        self._state = result.final_phase
        self._draw()
        self._live.stop()

    def _add(self, message: str, style: str) -> None:
        line = Text()
        line.append(time.strftime("%H:%M:%S  "), style="dim")
        line.append(clean(message), style=style)
        self._log.append(line)

    def _draw(self) -> None:
        self._live.update(self._render(), refresh=True)

    def _render(self) -> Group:
        result = self._result
        header = Table.grid(expand=True)
        header.add_column()
        header.add_column(justify="right")
        title = Text(clean(self._profile.title or self._profile.name), style="bold")
        if result.dry_run:
            title.append("  DRY RUN", style="bold yellow")
        facts = Text()
        clock = format_duration(result.elapsed)
        for label, value in (("state", self._state), ("looks", result.cycle_count), ("time", clock)):
            facts.append(f"  {label} ", style="dim")
            facts.append(clean(value), style="bold")
        header.add_row(title, facts)

        targets = Table(box=box.SIMPLE_HEAD, expand=True, show_edge=False, header_style="dim")
        targets.add_column("target", no_wrap=True)
        targets.add_column("status", no_wrap=True, width=13)
        targets.add_column("done", justify="right", width=5)
        targets.add_column("last look", ratio=1, no_wrap=True, overflow="ellipsis")
        for name, status in self._statuses.items():
            watched = not self._watched or name in self._watched
            word, style = _STATUS[status.status] if watched else ("not watched", "dim")
            targets.add_row(
                Text(clean(name), style="" if watched else "dim"),
                Text(word, style=style),
                str(status.count or "-"),
                Text(clean(self._seen.get(name, "")), style="dim"),
            )

        parts = [header, Text(), targets]
        if result.ocr:
            values = Text()
            for name, value in result.ocr.items():
                values.append(f"{clean(name)} ", style="dim")
                values.append(f"{format_value(value)}  ", style="bold")
            parts += [Text(), values]
        if self._log:
            parts += [Text(), *self._log]
        hint = "Ctrl+C stops"
        if self._failsafe and not result.dry_run:
            hint += ", and so does pushing the mouse into a corner"
        parts += [Text(), Text(hint, style="dim")]
        return Group(*parts)
