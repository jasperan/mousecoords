"""Turning a profile's targets into places on the screen.

``profile inspect``, ``run --dry-run`` and ``run`` all go through :class:`Locator`,
so a preview shows exactly what a run would act on.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PIL import Image

from .config import DEFAULT_CONFIDENCE, TEXT_CONFIDENCE, Profile, Selector, Target
from .screen import Frame, Point, Rect, color_distance
from .vision import Match, find_text, load_template, match_template
from .windows import WindowInfo, find_window

_AS_GOOD = 0.03  # a match this close to the best one could just as well be the right one


@dataclass(frozen=True)
class Placement:
    """How profile coordinates map to the screen."""

    scale_x: float = 1.0
    scale_y: float = 1.0
    left: int = 0
    top: int = 0
    window: WindowInfo | None = None  # searches stay inside it

    def point(self, point: Point) -> Point:
        return (self.left + round(point[0] * self.scale_x), self.top + round(point[1] * self.scale_y))

    def length(self, size: Point) -> Point:
        return (round(size[0] * self.scale_x), round(size[1] * self.scale_y))

    def rect(self, rect: Rect | None) -> Rect | None:
        if rect is None:
            return self.window.rect if self.window else None
        width, height = self.length(rect[2:])
        return (*self.point(rect[:2]), max(1, width), max(1, height))

    def to_profile(self, point: Point) -> Point:
        """A place on the screen in the profile's coordinates."""
        return (round((point[0] - self.left) / self.scale_x), round((point[1] - self.top) / self.scale_y))

    @property
    def resizes(self) -> bool:
        return abs(self.scale_x - 1) > 0.005 or abs(self.scale_y - 1) > 0.005


def place(profile: Profile, screen_size: tuple[int, int], windows: list[WindowInfo] | None = None) -> Placement:
    """Work out where the profile's coordinates are right now."""
    base = profile.base_resolution
    if profile.scale_mode == "screen" and base:
        return Placement(screen_size[0] / base[0], screen_size[1] / base[1])
    if profile.scale_mode == "window":
        window = find_window(profile.window, windows)
        left, top, width, height = window.rect
        scale = (width / base[0], height / base[1]) if base else (1.0, 1.0)
        return Placement(*scale, left, top, window)
    return Placement()


@dataclass
class Attempt:
    """What one selector saw."""

    selector: Selector
    found: bool
    detail: str
    score: float | None = None
    point: Point | None = None  # where a click would land
    bounds: Rect | None = None  # the matched area
    actual: tuple | None = None  # color selectors: what is there now
    alike: int = 1  # how many places matched equally well


@dataclass
class Detection:
    """The outcome for a target: the first selector that hit, or how the preferred one missed."""

    target: Target
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return any(attempt.found for attempt in self.attempts)

    @property
    def best(self) -> Attempt | None:
        hit = next((attempt for attempt in self.attempts if attempt.found), None)
        return hit or next(iter(self.attempts), None)

    @property
    def ambiguous(self) -> bool:
        """Several places matched and the profile does not say which one is meant."""
        return self.found and self.best.alike > 1 and self.best.selector.index is None

    @property
    def point(self) -> Point | None:
        return self.best.point if self.best else None


class Locator:
    """Finds targets on frames. Template images are read once and kept."""

    def __init__(self, profile: Profile, confidence: float | None = None):
        self.profile = profile
        self.confidence = confidence  # overrides every selector when set
        self._templates: dict[tuple, Image.Image] = {}

    def locate(self, target: Target, frame: Frame, placement: Placement = Placement()) -> Detection:
        """Try the target's selectors in order and stop at the first hit."""
        detection = Detection(target)
        finders = {"color": self._color, "template": self._template, "text": self._text}
        for selector in target.selectors:
            attempt = finders[selector.type](selector, frame, placement)
            detection.attempts.append(attempt)
            if attempt.found:
                break
        return detection

    def locate_all(self, frame: Frame, placement: Placement = Placement()) -> list[Detection]:
        return [self.locate(target, frame, placement) for target in self.profile.targets]

    def _color(self, selector: Selector, frame: Frame, placement: Placement) -> Attempt:
        point = placement.point(selector.point)
        actual = frame.pixel(point)
        if actual is None:
            detail = f"{point} is outside the {frame.size[0]}x{frame.size[1]} screen"
            return Attempt(selector, False, detail, 0.0, point)
        tolerance = self.profile.color_tolerance if selector.tolerance is None else selector.tolerance
        distance = color_distance(actual, selector.rgb)
        found = distance <= tolerance
        if found:
            detail = f"rgb{actual} at {point}"
        else:
            detail = f"off by {distance} (tolerance {tolerance}): rgb{actual} at {point}, wanted rgb{selector.rgb}"
        return Attempt(selector, found, detail, round(1 - distance / 255, 3), point, None, actual)

    def _template(self, selector: Selector, frame: Frame, placement: Placement) -> Attempt:
        template = self._load(selector.path, placement)
        needed = self.confidence or selector.confidence or DEFAULT_CONFIDENCE
        matches = match_template(frame, template, needed, placement.rect(selector.rect))
        if not matches:
            size = f"{template.width}x{template.height}"
            return Attempt(selector, False, f"the {size} image is larger than the search area", 0.0)
        return self._choose(selector, matches, placement, needed)

    def _text(self, selector: Selector, frame: Frame, placement: Placement) -> Attempt:
        matches = find_text(frame, selector.text, placement.rect(selector.rect))
        if not matches:
            return Attempt(selector, False, "no text in the search area", 0.0)
        return self._choose(selector, matches, placement, self.confidence or selector.confidence or TEXT_CONFIDENCE)

    def _choose(self, selector: Selector, matches: list[Match], placement: Placement, needed: float) -> Attempt:
        """Pick the match the index asks for, or the best one: the first when several are as good."""
        best = max(match.score for match in matches)
        good = [
            match for match in matches if match.score >= (needed if selector.index else max(needed, best - _AS_GOOD))
        ]
        wanted = selector.index or 1
        found = len(good) >= wanted
        match = good[wanted - 1] if found else max(matches, key=lambda match: match.score)
        x, y, width, height = match.rect
        dx, dy = placement.length(selector.offset or (0, 0))
        detail = f"match {match.score:.2f} at ({x}, {y})"
        if match.text and match.score < 1:
            detail = f"text '{match.text}', {detail}"
        if not good:
            detail = f"{'closest' if match.text else 'best'} {detail}, needs {needed:.2f}"
        elif not found:
            detail = f"only {len(good)} matches, but index is {wanted}"
        elif len(good) > 1:
            detail += f", number {wanted} of {len(good)} that look the same"
        point = (x + width // 2 + dx, y + height // 2 + dy)
        return Attempt(selector, found, detail, round(match.score, 3), point, match.rect, None, len(good) or 1)

    def _load(self, path: str, placement: Placement) -> Image.Image:
        key = (path, round(placement.scale_x, 3), round(placement.scale_y, 3))
        if key not in self._templates:
            resolved = self.profile.resolve_asset(path)
            if resolved is None:
                raise FileNotFoundError(f"Template '{path}' does not exist.")
            image = load_template(resolved)
            if placement.resizes:
                size = placement.length(image.size)
                image = image.resize((max(1, size[0]), max(1, size[1])), Image.Resampling.LANCZOS)
            self._templates[key] = image
        return self._templates[key]
