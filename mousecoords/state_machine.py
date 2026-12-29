"""Which targets are watched, how often they may be used, and what comes next."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable

from .config import Profile, State, Target


class StateMachine:
    """Follows a profile's states. A profile without states watches every target."""

    def __init__(self, profile: Profile, start: str | None = None, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._targets = {target.name: target for target in profile.targets}
        self._states = {state.name: state for state in profile.states}
        self._ready_at: dict[str, float] = {}
        self.current: State | None = profile.states[0] if profile.states else None
        if start is not None:
            self.current = self._states[start]
        self._entered = clock()
        self.totals: Counter[str] = Counter()
        self.in_state: Counter[str] = Counter()  # since the state was entered
        self.transitions = 0

    @property
    def state(self) -> str:
        return self.current.name if self.current else "default"

    @property
    def finished(self) -> bool:
        return self.current is not None and self.current.final

    @property
    def watched(self) -> list[Target]:
        if self.current is None:
            return list(self._targets.values())
        return [self._targets[name] for name in self.current.watch if name in self._targets]

    @property
    def timed_out(self) -> bool:
        limit = self.current.timeout if self.current else None
        return limit is not None and self._clock() - self._entered >= limit

    def go(self, name: str) -> None:
        self.current = self._states[name]
        self._entered = self._clock()
        self.transitions += 1
        self.in_state.clear()

    def blocked(self, target: Target) -> str | None:
        """Why a target may not be used now: "limit", "cooldown" or None."""
        limit = self.current.limits.get(target.name) if self.current else None
        if limit is not None and self.in_state[target.name] >= limit:
            return "limit"
        if self._clock() < self._ready_at.get(target.name, float("-inf")):
            return "cooldown"
        return None

    def cool_down(self, target: Target) -> None:
        self._ready_at[target.name] = self._clock() + target.action.cooldown

    def record(self, target: Target) -> State | None:
        """Count an action. Returns the state it left when it caused a transition."""
        self.cool_down(target)
        self.totals[target.name] += 1
        self.in_state[target.name] += 1
        destination = self.current.transitions.get(target.name) if self.current else None
        if destination is None:
            return None
        left = self.current
        self.go(destination)
        return left
