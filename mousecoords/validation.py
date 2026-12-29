"""Checks that catch a broken profile before anything touches the mouse."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from .config import (
    ACTION_TYPES,
    OCR_MODES,
    SCALE_MODES,
    SELECTOR_TYPES,
    TITLE_MATCHES,
    Profile,
    Selector,
    State,
    Target,
)
from .errors import ProfileError
from .inputs import parse_keys, resolve_text
from .vision import load_template


@dataclass
class Issue:
    level: str  # "error" or "warning"
    code: str
    message: str


@dataclass
class ValidationResult:
    profile_name: str
    source: str
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.level == "error"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str) -> None:
        self.issues.append(Issue("error", code, message))

    def warn(self, code: str, message: str) -> None:
        self.issues.append(Issue("warning", code, message))

    def to_dict(self) -> dict:
        return {
            "profile_name": self.profile_name,
            "source": self.source,
            "ok": self.ok,
            "issues": [asdict(issue) for issue in self.issues],
        }


def _number(value, minimum=None, maximum=None) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return (minimum is None or value >= minimum) and (maximum is None or value <= maximum)


def _integers(value, length: int) -> bool:
    return (
        isinstance(value, tuple)
        and len(value) == length
        and all(isinstance(item, int) and not isinstance(item, bool) for item in value)
    )


def _rect(value) -> bool:
    return _integers(value, 4) and value[2] > 0 and value[3] > 0


def _choice(result: ValidationResult, code: str, where: str, value, allowed: tuple[str, ...]) -> None:
    if value not in allowed:
        result.error(code, f"{where} is {value!r}; use one of: {', '.join(allowed)}.")


def validate_profile(profile: Profile) -> ValidationResult:
    """Check values, cross references and files used by a profile."""
    result = ValidationResult(profile.name, profile.source)
    _check_settings(result, profile)

    names = [target.name for target in profile.targets]
    for name, count in Counter(names).items():
        if count > 1:
            result.error("duplicate_button", f"Target '{name}' is defined {count} times.")
    for target in profile.targets:
        _check_target(result, profile, target)

    state_names = [state.name for state in profile.states]
    for name, count in Counter(state_names).items():
        if count > 1:
            result.error("duplicate_state", f"State '{name}' is defined {count} times.")
    for state in profile.states:
        _check_state(result, state, set(names), set(state_names))

    for region in profile.regions:
        if not _rect(region.rect):
            result.error(
                "invalid_ocr_region",
                f"Region '{region.name}': rect must be four integers [x, y, width, height] with a positive size.",
            )
        _choice(result, "invalid_ocr_mode", f"Region '{region.name}': ocr.mode", region.mode, OCR_MODES)

    if profile.reference and profile.resolve_asset(profile.reference) is None:
        result.error("missing_reference", f"Reference screenshot '{profile.reference}' does not exist.")
    if not profile.targets:
        result.warn("no_targets", "The profile has no targets, so a run would do nothing.")
    for key in profile.ignored_keys:
        result.warn("ignored_key", f"{key} has no effect and can be removed.")
    return result


def require_valid(profile: Profile) -> Profile:
    """The same profile, or a ProfileError that lists what is wrong with it."""
    result = validate_profile(profile)
    if not result.ok:
        details = "\n".join(f"  - {issue.message}" for issue in result.errors)
        raise ProfileError(f"Profile '{profile.name}' is not valid:\n{details}")
    return profile


def _check_settings(result: ValidationResult, profile: Profile) -> None:
    base = profile.base_resolution
    if base is not None and not (_integers(base, 2) and min(base) > 0):
        result.error("invalid_resolution", "The resolution must be two positive integers [width, height].")
    if not _number(profile.poll_interval, 0) or profile.poll_interval == 0:
        result.error("invalid_poll_interval", "poll_interval must be a positive number of seconds.")
    if not _integers((profile.color_tolerance,), 1) or not 0 <= profile.color_tolerance <= 255:
        result.error("invalid_color_tolerance", "color_tolerance must be an integer between 0 and 255.")

    if not isinstance(profile.park_pointer, bool):
        result.error("invalid_park_pointer", "park_pointer must be true or false.")
    _choice(result, "invalid_scale_mode", "runtime.scale_mode", profile.scale_mode, SCALE_MODES)
    _choice(result, "invalid_title_match", "app.window.title_match", profile.window.title_match, TITLE_MATCHES)
    if profile.scale_mode == "screen" and base is None:
        result.error("missing_resolution", "scale_mode 'screen' needs app.base_resolution.")
    if profile.scale_mode == "window" and not profile.window.title:
        result.error("missing_window_title", "scale_mode 'window' needs app.window.title.")
    if profile.window.title_match == "regex":
        try:
            re.compile(profile.window.title)
        except re.error as exc:
            result.error("invalid_window_title", f"app.window.title is not a valid regex: {exc}.")


def _check_target(result: ValidationResult, profile: Profile, target: Target) -> None:
    label = f"Target '{target.name}'"
    if not target.selectors:
        result.error("missing_selector", f"{label} has no selectors, so it can never be found.")
    for index, selector in enumerate(target.selectors):
        where = label if len(target.selectors) == 1 else f"{label}, selector {index + 1}"
        _check_selector(result, profile, selector, where)

    action = target.action
    _choice(result, "invalid_action", f"{label}: action.type", action.type, ACTION_TYPES)
    if not _number(action.cooldown, 0):
        result.error("invalid_button_cooldown", f"{label}: cooldown must be zero or more seconds.")
    if action.type == "press":
        try:
            parse_keys(action.keys)
        except ValueError as exc:
            result.error("invalid_keys", f"{label}: {exc}")
    elif action.type == "type":
        try:
            resolve_text(action.text)
        except ValueError as exc:
            result.error("invalid_text", f"{label}: {exc}")
    elif action.type == "scroll" and not (_integers((action.amount,), 1) and action.amount):
        result.error("invalid_amount", f"{label}: action type 'scroll' needs an amount, for example -3 for down.")
    for key, needed in (("keys", "press"), ("text", "type"), ("amount", "scroll")):
        if getattr(action, key) is not None and action.type != needed:
            result.warn("ignored_key", f"{label}: action.{key} only applies to action type '{needed}'.")


def _check_selector(result: ValidationResult, profile: Profile, selector: Selector, where: str) -> None:
    _choice(result, "invalid_selector", f"{where}: selector type", selector.type, SELECTOR_TYPES)
    if selector.type == "color":
        if not _integers(selector.point, 2):
            result.error("invalid_button_coordinates", f"{where}: the point must be two integers [x, y].")
        if not (_integers(selector.rgb, 3) and all(0 <= value <= 255 for value in selector.rgb)):
            result.error("invalid_button_color", f"{where}: the color must be three integers from 0 to 255.")
        if selector.tolerance is not None and not _number(selector.tolerance, 0, 255):
            result.error("invalid_color_tolerance", f"{where}: tolerance must be between 0 and 255.")
        return

    if selector.type == "template":
        if not selector.path:
            result.error("missing_template", f"{where}: a template selector needs a path.")
        elif (path := profile.resolve_asset(selector.path)) is None:
            result.error("missing_template", f"{where} references missing template '{selector.path}'.")
        else:
            try:
                load_template(path)
            except (OSError, ValueError) as exc:
                result.error("unreadable_template", f"{where}: '{selector.path}' is not a readable image: {exc}.")
    if selector.type == "text" and not (isinstance(selector.text, str) and selector.text.strip()):
        result.error("missing_text", f"{where}: a text selector needs the text to look for.")
    if selector.confidence is not None and not _number(selector.confidence, 0.01, 1):
        result.error("invalid_confidence", f"{where}: confidence must be between 0.01 and 1.")
    if selector.rect is not None and not _rect(selector.rect):
        result.error("invalid_rect", f"{where}: rect must be [x, y, width, height] with a positive size.")
    if selector.index is not None and not (_integers((selector.index,), 1) and selector.index > 0):
        result.error("invalid_index", f"{where}: index must be 1 for the first match, 2 for the second and so on.")
    if selector.offset is not None and not _integers(selector.offset, 2):
        result.error("invalid_offset", f"{where}: offset must be two integers [dx, dy].")


def _check_state(result: ValidationResult, state: State, targets: set[str], states: set[str]) -> None:
    label = f"State '{state.name}'"
    for name in state.watch:
        if name not in targets:
            result.error("unknown_monitor_button", f"{label} watches unknown target '{name}'.")
    for trigger, destination in state.transitions.items():
        if trigger not in targets:
            result.error("unknown_transition_trigger", f"{label} transitions on unknown target '{trigger}'.")
        elif trigger not in state.watch:
            result.warn(
                "unreachable_transition",
                f"{label} transitions on '{trigger}' but does not watch it, so that never happens.",
            )
        if destination not in states:
            result.error("unknown_transition_state", f"{label} transitions to missing state '{destination}'.")
    if state.timeout is not None and not (_number(state.timeout, 0) and state.timeout):
        result.error("invalid_timeout", f"{label}: timeout must be a positive number of seconds.")
    if state.on_timeout is not None and state.on_timeout not in states:
        result.error("unknown_transition_state", f"{label}: on_timeout goes to missing state '{state.on_timeout}'.")
    if state.on_timeout is not None and state.timeout is None:
        result.warn("ignored_key", f"{label}: on_timeout does nothing without a timeout.")
    for name, limit in state.limits.items():
        if name not in targets:
            result.error("unknown_max_action_button", f"{label} limits unknown target '{name}'.")
        if not _integers((limit,), 1) or limit < 0:
            result.error("invalid_max_action_limit", f"{label}: the limit for '{name}' must be zero or more.")
