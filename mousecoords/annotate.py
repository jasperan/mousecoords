"""Drawing detections on a screenshot."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

from .locator import Detection
from .screen import Frame, Point, Rect

FOUND, MISSING, REGION = (22, 163, 74), (220, 38, 38), (37, 99, 235)
_RING = 14  # half size of the box around a sampled pixel


def annotate(frame: Frame, detections: list[Detection], regions: dict[str, Rect] | None = None) -> Image.Image:
    """A copy of the frame with a labelled box for every target and OCR region."""
    image = frame.image.copy()
    canvas = _Canvas(image)
    for name, rect in (regions or {}).items():
        canvas.box(rect, REGION, name)
    for detection in detections:
        best = detection.best
        if best is None or best.point is None:
            continue
        rect = best.bounds or _around(best.point)
        label = detection.target.name
        if best.selector.type != "color":
            label += f" {best.score:.2f}"
        elif not detection.found:
            label += " wrong colour"
        canvas.box(rect, FOUND if detection.found else MISSING, label)
        if detection.found:
            canvas.cross(best.point, FOUND)
    return image


def thumbnail(frame: Frame, detection: Detection, size: tuple[int, int] = (320, 160)) -> Image.Image:
    """The surroundings of an action, with the match and the click point marked."""
    x, y = detection.point
    width, height = min(size[0], frame.size[0]), min(size[1], frame.size[1])
    left = min(max(0, x - width // 2), frame.size[0] - width)
    top = min(max(0, y - height // 2), frame.size[1] - height)
    image = frame.crop((left, top, width, height))
    canvas = _Canvas(image)
    bounds = detection.best.bounds or _around(detection.point)
    canvas.box((bounds[0] - left, bounds[1] - top, *bounds[2:]), FOUND)
    canvas.cross((x - left, y - top), FOUND)
    return image


def _around(point: Point) -> Rect:
    return (point[0] - _RING, point[1] - _RING, 2 * _RING, 2 * _RING)


class _Canvas:
    def __init__(self, image: Image.Image):
        self._size = image.size
        self._draw = ImageDraw.Draw(image)
        self._font = ImageFont.load_default(max(12, min(20, image.width // 90)))
        self._labels: list[tuple[float, float, float, float]] = []

    def box(self, rect: Rect, color: tuple, label: str = "") -> None:
        x, y, width, height = rect
        box = (x - 3, y - 3, x + width + 2, y + height + 2)
        self._draw.rectangle(box, outline=(255, 255, 255), width=4)
        self._draw.rectangle((box[0] + 1, box[1] + 1, box[2] - 1, box[3] - 1), outline=color, width=2)
        if label:
            self._label(label, box, color)

    def cross(self, point: Point, color: tuple) -> None:
        x, y = point
        for width, fill in ((4, (255, 255, 255)), (2, color)):
            self._draw.line((x - 7, y, x + 7, y), fill=fill, width=width)
            self._draw.line((x, y - 7, x, y + 7), fill=fill, width=width)

    def _label(self, text: str, box: tuple, color: tuple) -> None:
        left, top, right, bottom = self._draw.textbbox((0, 0), text, font=self._font)
        width, height = right - left + 10, bottom - top + 8
        x = max(0, min(box[0], self._size[0] - width))
        spots = [box[1] - height, box[3] + 1, *(box[3] + 1 + height * n for n in range(1, 6))]
        spot = next((y for y in spots if self._free(x, y, width, height)), box[3] + 1)
        self._labels.append((x, spot, x + width, spot + height))
        self._draw.rectangle((x, spot, x + width, spot + height), fill=color)
        self._draw.text((x + 5 - left, spot + 4 - top), text, fill=(255, 255, 255), font=self._font)

    def _free(self, x: float, y: float, width: float, height: float) -> bool:
        if y < 0 or y + height > self._size[1]:
            return False
        return all(
            x >= right or x + width <= left or y >= bottom or y + height <= top
            for left, top, right, bottom in self._labels
        )
