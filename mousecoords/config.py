"""Profile model: what to look for, what to do about it, and in which order.

Two file formats load into the same model:

* ``schema_version: 2`` (documented): ``targets`` with an ordered list of selectors.
* the original format: ``buttons`` with one pixel color or one template each.

Loading is strict about structure (unknown keys, missing keys, wrong containers) and
reports the offending path. Value checks live in :mod:`mousecoords.validation`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import get_close_matches
from pathlib import Path
from typing import Any

import yaml

from .errors import ProfileError

TEMPLATES, REFERENCE = "assets/templates", "assets/reference/screen.png"  # inside a pack

DEFAULT_CONFIDENCE = 0.8
TEXT_CONFIDENCE = 0.95
DEFAULT_TOLERANCE = 3
DEFAULT_POLL_INTERVAL = 0.5

SELECTOR_TYPES = ("color", "template", "text")
CLICK_ACTIONS = ("click", "double_click", "right_click", "middle_click")
ACTION_TYPES = (*CLICK_ACTIONS, "type", "press", "scroll", "move", "none")
SCALE_MODES = ("none", "screen", "window")
TITLE_MATCHES = ("exact", "contains", "regex")
OCR_MODES = ("text", "number")


@dataclass
class Selector:
    """One way of finding a target on the screen."""

    type: str
    point: tuple | None = None  # color: pixel to sample
    rgb: tuple | None = None  # color: expected value
    tolerance: int | None = None  # color: per-channel tolerance, else the profile's
    path: str | None = None  # template: image file, relative to the profile
    text: str | None = None  # text: words to find with OCR
    confidence: float | None = None  # template and text: minimum score
    rect: tuple | None = None  # template and text: search only here (x, y, w, h)
    offset: tuple | None = None  # click this far from the match center
    index: int | None = None  # which of several equal matches, from 1 at the top left


@dataclass
class Action:
    """What to do once a target is found."""

    type: str = "click"
    cooldown: float = 1.0
    keys: str | None = None  # press: "space", "ctrl+s"
    text: str | None = None  # type: may contain ${VARIABLE}
    amount: int | None = None  # scroll: steps, positive is up


@dataclass
class Target:
    """Something on the screen, with one or more selectors tried in order."""

    name: str
    selectors: list[Selector] = field(default_factory=list)
    action: Action = field(default_factory=Action)
    priority: bool = False  # restart the cycle after acting on this one


@dataclass
class State:
    """Which targets matter right now, and what moves the run on."""

    name: str
    watch: list[str] = field(default_factory=list)
    transitions: dict[str, str] = field(default_factory=dict)
    limits: dict[str, int] = field(default_factory=dict)
    timeout: float | None = None  # seconds in this state before giving up
    on_timeout: str | None = None  # go here instead of failing

    @property
    def final(self) -> bool:
        """A state with nothing to watch ends the run."""
        return not self.watch


@dataclass
class Region:
    """A named rectangle read with OCR."""

    name: str
    rect: tuple
    mode: str = "text"


@dataclass
class Window:
    """The window that coordinates belong to when ``scale_mode`` is ``window``."""

    title: str = ""
    title_match: str = "exact"


@dataclass
class Profile:
    """A complete automation profile."""

    name: str
    targets: list[Target] = field(default_factory=list)
    states: list[State] = field(default_factory=list)
    regions: list[Region] = field(default_factory=list)
    title: str = ""
    kind: str = "desktop"
    window: Window = field(default_factory=Window)
    base_resolution: tuple | None = None
    scale_mode: str = "none"
    poll_interval: float = DEFAULT_POLL_INTERVAL
    color_tolerance: int = DEFAULT_TOLERANCE
    park_pointer: bool = False  # move the pointer off a target after acting on it
    reference: str | None = None  # screenshot the profile was written against
    path: Path | None = None
    ignored_keys: list[str] = field(default_factory=list)

    @property
    def source(self) -> str:
        return str(self.path) if self.path else "in memory"

    @property
    def reference_path(self) -> Path | None:
        """The reference screenshot: the one the profile names, or the usual place in a pack."""
        if self.reference:
            return self.resolve_asset(self.reference)
        return self.resolve_asset(REFERENCE) if self.path else None

    def resolve_asset(self, reference: str) -> Path | None:
        """Find an asset next to the profile, then in the working directory."""
        path = Path(reference).expanduser()
        if path.is_absolute():
            return path if path.is_file() else None
        roots = [self.path.parent] if self.path else []
        for root in (*roots, Path.cwd()):
            if (root / path).is_file():
                return root / path
        return None


# ----------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------


def _mapping(value: Any, where: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ProfileError(f"{where} must be a mapping, got {_kind(value)}.")
    return dict(value)


def _sequence(value: Any, where: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ProfileError(f"{where} must be a list, got {_kind(value)}.")
    return value


def _kind(value: Any) -> str:
    names = {str: "text", int: "a number", float: "a number", bool: "true/false", list: "a list", dict: "a mapping"}
    return names.get(type(value), type(value).__name__)


def _check_keys(data: dict, where: str, allowed: tuple[str, ...], required: tuple[str, ...] = ()) -> None:
    for key in data:
        if key not in allowed:
            close = get_close_matches(str(key), allowed, n=1)
            hint = f" Did you mean '{close[0]}'?" if close else f" Known keys: {', '.join(allowed)}."
            raise ProfileError(f"{where}: unknown key '{key}'.{hint}")
    for key in required:
        if data.get(key) is None:
            raise ProfileError(f"{where}: missing required key '{key}'.")


def _tuple(value: Any) -> Any:
    return tuple(value) if isinstance(value, list) else value


def _texts(data: dict, where: str, *keys: str) -> None:
    for key in keys:
        if data.get(key) is not None and not isinstance(data[key], str):
            raise ProfileError(f"{where}.{key} must be text, got {_kind(data[key])}. Put it in quotes.")


def _selector(raw: Any, where: str) -> Selector:
    data = _mapping(raw, where)
    _check_keys(data, where, tuple(Selector.__dataclass_fields__), required=("type",))
    _texts(data, where, "type", "path", "text")
    if data["type"] == "anchor_template":  # earlier name for a template with an offset
        data["type"] = "template"
    return Selector(**{key: _tuple(value) for key, value in data.items()})


def _state(raw: Any, where: str) -> State:
    data = _mapping(raw, where)
    allowed = ("name", "watch", "transitions", "limits", "timeout", "on_timeout", "monitor_buttons", "max_actions")
    _check_keys(data, where, allowed, required=("name",))
    watch = _sequence(data.get("watch") or data.get("monitor_buttons"), f"{where}.watch")
    transitions = _mapping(data.get("transitions"), f"{where}.transitions")
    if any(isinstance(item, (list, dict)) for item in (*watch, *transitions.values(), data.get("on_timeout"))):
        raise ProfileError(f"{where}: watch, transitions and on_timeout take names.")
    return State(
        name=str(data["name"]),
        watch=[str(name) for name in watch],
        transitions={str(target): str(state) for target, state in transitions.items()},
        limits={
            str(target): count
            for target, count in _mapping(data.get("limits") or data.get("max_actions"), f"{where}.limits").items()
        },
        timeout=data.get("timeout"),
        on_timeout=None if data.get("on_timeout") is None else str(data["on_timeout"]),
    )


def _states(data: dict) -> list[State]:
    return [_state(raw, f"states[{i}]") for i, raw in enumerate(_sequence(data.get("states"), "states"))]


def _target(raw: Any, where: str) -> Target:
    data = _mapping(raw, where)
    _check_keys(data, where, ("name", "selectors", "action", "priority"), required=("name",))
    action = _mapping(data.get("action"), f"{where}.action")
    _check_keys(action, f"{where}.action", tuple(Action.__dataclass_fields__))
    _texts(action, f"{where}.action", "type", "keys", "text")
    selectors = _sequence(data.get("selectors"), f"{where}.selectors")
    return Target(
        name=str(data["name"]),
        selectors=[_selector(item, f"{where}.selectors[{i}]") for i, item in enumerate(selectors)],
        action=Action(**action),
        priority=bool(data.get("priority", False)),
    )


def _region(raw: Any, where: str) -> Region:
    data = _mapping(raw, where)
    _check_keys(data, where, ("name", "rect", "ocr"), required=("name", "rect"))
    ocr = _mapping(data.get("ocr"), f"{where}.ocr")
    _check_keys(ocr, f"{where}.ocr", ("mode", "preprocess"))
    return Region(name=str(data["name"]), rect=_tuple(data["rect"]), mode=ocr.get("mode", "text"))


def _from_v2(data: dict) -> Profile:
    _check_keys(
        data,
        "profile",
        ("schema_version", "kind", "name", "game", "app", "runtime", "targets", "regions", "states", "assets"),
        required=("name",),
    )
    app = _mapping(data.get("app"), "app")
    _check_keys(app, "app", ("window", "base_resolution"))
    window = _mapping(app.get("window"), "app.window")
    _check_keys(window, "app.window", ("title", "title_match"))
    _texts(window, "app.window", "title", "title_match")
    runtime = _mapping(data.get("runtime"), "runtime")
    _check_keys(runtime, "runtime", ("poll_interval", "color_tolerance", "scale_mode", "park_pointer", "dry_run_safe"))
    assets = _mapping(data.get("assets"), "assets")
    _check_keys(assets, "assets", ("reference",))
    _texts(assets, "assets", "reference")
    base = _tuple(app.get("base_resolution"))
    return Profile(
        name=str(data["name"]),
        kind=data.get("kind", "desktop"),
        title=data.get("game") or "",
        window=Window(**window),
        base_resolution=base,
        scale_mode=runtime.get("scale_mode", "screen" if base else "none"),
        poll_interval=runtime.get("poll_interval", DEFAULT_POLL_INTERVAL),
        color_tolerance=runtime.get("color_tolerance", DEFAULT_TOLERANCE),
        park_pointer=runtime.get("park_pointer", False),
        targets=[_target(raw, f"targets[{i}]") for i, raw in enumerate(_sequence(data.get("targets"), "targets"))],
        regions=[_region(raw, f"regions[{i}]") for i, raw in enumerate(_sequence(data.get("regions"), "regions"))],
        states=_states(data),
        reference=assets.get("reference"),
        ignored_keys=["runtime.dry_run_safe"] if "dry_run_safe" in runtime else [],
    )


def _button(raw: Any, where: str) -> Target:
    data = _mapping(raw, where)
    _check_keys(
        data, where, ("name", "x", "y", "color", "action", "cooldown", "template", "priority"), required=("name",)
    )
    if data.get("template"):
        selector = Selector(type="template", path=data["template"])
    else:
        _check_keys(data, where, tuple(data), required=("x", "y", "color"))
        selector = Selector(type="color", point=(data["x"], data["y"]), rgb=_tuple(data["color"]))
    return Target(
        name=str(data["name"]),
        selectors=[selector],
        action=Action(type=data.get("action", "click"), cooldown=data.get("cooldown", 1.0)),
        priority=bool(data.get("priority", False)),
    )


def _from_v1(data: dict) -> Profile:
    _check_keys(
        data,
        "profile",
        (
            "schema_version",
            "name",
            "game",
            "resolution",
            "poll_interval",
            "color_tolerance",
            "buttons",
            "states",
            "ocr_regions",
        ),
        required=("name",),
    )
    base = _tuple(data.get("resolution"))
    regions = _mapping(data.get("ocr_regions"), "ocr_regions")
    return Profile(
        name=str(data["name"]),
        kind="game",
        title=data.get("game") or "",
        base_resolution=base,
        scale_mode="screen" if base else "none",
        poll_interval=data.get("poll_interval", DEFAULT_POLL_INTERVAL),
        color_tolerance=data.get("color_tolerance", DEFAULT_TOLERANCE),
        targets=[_button(raw, f"buttons[{i}]") for i, raw in enumerate(_sequence(data.get("buttons"), "buttons"))],
        states=_states(data),
        # The original format read its regions as numbers.
        regions=[Region(name=str(name), rect=_tuple(rect), mode="number") for name, rect in regions.items()],
    )


def parse_profile(data: Any, path: Path | None = None) -> Profile:
    """Build a profile from parsed YAML."""
    if not isinstance(data, dict):
        found = "an empty file" if data is None else _kind(data)
        raise ProfileError(f"A profile is a YAML mapping with a 'name'; found {found}.")
    version = data.get("schema_version", 1)
    if version not in (1, 2):
        raise ProfileError(f"schema_version {version!r} is not supported; this version reads 1 and 2.")
    profile = _from_v2(data) if version == 2 else _from_v1(data)
    profile.path = path
    return profile


def load_profile(path: str | Path) -> Profile:
    """Load a profile file, or the ``profile.yaml`` inside a pack directory."""
    path = Path(path)
    if path.is_dir():
        if not (path / "profile.yaml").is_file():
            raise ProfileError(f"Directory '{path}' does not contain a profile.yaml.")
        path = path / "profile.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        raise ProfileError(f"Not valid YAML{where}: {getattr(exc, 'problem', None) or exc}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfileError(f"Cannot read '{path}': {exc}") from exc
    return parse_profile(data, path)


# ----------------------------------------------------------------------
# Saving
# ----------------------------------------------------------------------


class _Dumper(yaml.SafeDumper):
    """Block style, but short number and name lists stay on one line."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


class _Inline(dict):
    """A mapping written on one line."""


def _represent_list(dumper: yaml.SafeDumper, value: list):
    flow = not any(isinstance(item, (dict, list)) for item in value)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", value, flow_style=flow)


def _represent_dict(dumper: yaml.SafeDumper, value: dict):
    flow = not value or isinstance(value, _Inline)
    return dumper.represent_mapping("tag:yaml.org,2002:map", value.items(), flow_style=flow)


_Dumper.add_representer(list, _represent_list)
_Dumper.add_representer(dict, _represent_dict)
_Dumper.add_representer(_Inline, _represent_dict)


def to_yaml(data: Any) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)


def selector_to_data(selector: Selector) -> dict:
    return _Inline(
        (key, list(value) if isinstance(value, tuple) else value)
        for key, value in vars(selector).items()
        if value is not None
    )


def target_to_data(target: Target) -> dict:
    action = _Inline(type=target.action.type, cooldown=target.action.cooldown)
    action.update({key: value for key, value in vars(target.action).items() if value is not None})
    data = {
        "name": target.name,
        "selectors": [selector_to_data(selector) for selector in target.selectors],
        "action": action,
    }
    if target.priority:
        data["priority"] = True
    return data


def profile_to_data(profile: Profile) -> dict:
    """Serialize a profile in the version 2 format, leaving out what is not set."""
    app: dict[str, Any] = {}
    if profile.window.title:
        app["window"] = dict(vars(profile.window))
    if profile.base_resolution:
        app["base_resolution"] = list(profile.base_resolution)
    data: dict[str, Any] = {"schema_version": 2, "kind": profile.kind, "name": profile.name}
    if profile.title:
        data["game"] = profile.title
    if app:
        data["app"] = app
    data["runtime"] = {
        "poll_interval": profile.poll_interval,
        "color_tolerance": profile.color_tolerance,
        "scale_mode": profile.scale_mode,
        **({"park_pointer": True} if profile.park_pointer else {}),
    }
    data["targets"] = [target_to_data(target) for target in profile.targets]
    if profile.states:
        data["states"] = [
            {
                "name": state.name,
                "watch": list(state.watch),
                **({"transitions": dict(state.transitions)} if state.transitions else {}),
                **({"limits": dict(state.limits)} if state.limits else {}),
                **({"timeout": state.timeout} if state.timeout else {}),
                **({"on_timeout": state.on_timeout} if state.on_timeout else {}),
            }
            for state in profile.states
        ]
    if profile.regions:
        data["regions"] = [
            {"name": region.name, "rect": list(region.rect), "ocr": _Inline(mode=region.mode)}
            for region in profile.regions
        ]
    if profile.reference:
        data["assets"] = {"reference": profile.reference}
    return data


def save_profile(profile: Profile, path: str | Path) -> Path:
    """Write a profile in the version 2 format."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_yaml(profile_to_data(profile)), encoding="utf-8")
    return path
