"""Finding images and text inside a frame."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cache
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from .errors import OcrUnavailable
from .screen import Frame, Rect

_NUMBER = re.compile(r"[-+]?(?:\d[\d,]*\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_NO_PROGRAM = "The tesseract program is not installed or not on PATH."


@dataclass(frozen=True)
class Match:
    """The best place found, whether or not it is good enough."""

    rect: Rect
    score: float


def load_template(path: str | Path) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGB")


# ----------------------------------------------------------------------
# Templates
# ----------------------------------------------------------------------


def match_template(frame: Frame, template: Image.Image, rect: Rect | None = None) -> Match | None:
    """Find the best match for a template, or None when it does not fit in the area.

    Without OpenCV only a pixel for pixel copy counts.
    """
    area = frame.clip(rect)
    if template.width > area[2] or template.height > area[3]:
        return None
    opencv = _opencv()
    if opencv is None:
        return _match_exact(frame, template, area)
    x, y, width, height = area
    left, top, score = opencv.match(frame.bgr[y : y + height, x : x + width], template)
    return Match((x + left, y + top, *template.size), score)


@cache
def _opencv():
    """The OpenCV matcher, loaded on first use because importing it is slow."""
    try:
        from . import matching
    except ImportError:
        return None
    return matching


def _match_exact(frame: Frame, template: Image.Image, area: Rect) -> Match | None:
    """Pixel-exact search for installs without OpenCV."""
    x, y, width, height = area
    region = frame.crop(area)
    screen = region.tobytes()
    stride, pattern_stride = width * 3, template.width * 3
    pattern = template.tobytes()
    first_row = pattern[:pattern_stride]
    position = screen.find(first_row)
    while position >= 0:
        top, column = divmod(position, stride)
        if top > height - template.height:
            break
        if column % 3 == 0 and column + pattern_stride <= stride:
            left = column // 3
            box = (left, top, left + template.width, top + template.height)
            if region.crop(box).tobytes() == pattern:
                return Match((x + left, y + top, *template.size), 1.0)
        position = screen.find(first_row, position + 1)
    return Match((x, y, *template.size), 0.0)


# ----------------------------------------------------------------------
# OCR
# ----------------------------------------------------------------------


def _tesseract():
    try:
        import pytesseract
    except ImportError as exc:
        raise OcrUnavailable("OCR needs pytesseract: install mousecoords[ocr].") from exc
    return pytesseract


def _prepare(image: Image.Image, scale: int) -> Image.Image:
    """Dark text on light, enlarged: what Tesseract reads best."""
    gray = ImageOps.autocontrast(ImageOps.grayscale(image))
    if ImageStat.Stat(gray).median[0] < 128:
        gray = ImageOps.invert(gray)
    return gray.resize((gray.width * scale, gray.height * scale), Image.Resampling.LANCZOS)


def _light_strokes(image: Image.Image, scale: int) -> Image.Image:
    """Keep only thin light shapes, whatever they are on: white labels on coloured buttons."""
    return _strokes(ImageOps.grayscale(image), scale)


def _dark_strokes(image: Image.Image, scale: int) -> Image.Image:
    return _strokes(ImageOps.invert(ImageOps.grayscale(image)), scale)


def _strokes(gray: Image.Image, scale: int) -> Image.Image:
    opened = gray
    for step in (ImageFilter.MinFilter(3), ImageFilter.MaxFilter(3)):
        for _ in range(3):  # together 7 pixels wide: wider shapes survive and are subtracted
            opened = opened.filter(step)
    strokes = ImageOps.autocontrast(ImageOps.invert(ImageChops.subtract(gray, opened)), cutoff=(0.5, 0))
    return strokes.resize((gray.width * scale, gray.height * scale), Image.Resampling.LANCZOS)


def read_text(image: Image.Image) -> str:
    """Read the text in an image."""
    pytesseract = _tesseract()
    scale = 3 if image.height < 80 else 2 if image.height < 400 else 1
    prepared = ImageOps.expand(_prepare(image, scale), border=10, fill=255)
    config = "--psm 7" if image.height < 50 else "--psm 6"
    try:
        return pytesseract.image_to_string(prepared, config=config).strip()
    except pytesseract.TesseractNotFoundError as exc:
        raise OcrUnavailable(_NO_PROGRAM) from exc


def parse_number(text: str) -> float | None:
    """The first number in a piece of text: ``Gold: 1,234`` gives 1234."""
    found = _NUMBER.search(text)
    return float(found.group().replace(",", "")) if found else None


def find_text(frame: Frame, text: str, rect: Rect | None = None) -> Match | None:
    """Find a word or phrase on the screen, ignoring case. The score is its similarity."""
    area = frame.clip(rect)
    if area[2] < 1 or area[3] < 1:
        return None
    image = frame.crop(area)
    scale = 2 if image.height > 150 else 3
    best: Match | None = None
    for prepare in (_light_strokes, _dark_strokes, _prepare):
        match = _find_phrase(prepare(image, scale), text)
        if match and (best is None or match.score > best.score):
            x, y, width, height = match.rect
            place = (area[0] + x // scale, area[1] + y // scale, width // scale, height // scale)
            best = Match(place, match.score)
        if best and best.score > 0.95:
            break
    return best


def _find_phrase(image: Image.Image, text: str) -> Match | None:
    pytesseract = _tesseract()
    try:
        data = pytesseract.image_to_data(image, config="--psm 11", output_type=pytesseract.Output.DICT)
    except pytesseract.TesseractNotFoundError as exc:
        raise OcrUnavailable(_NO_PROGRAM) from exc

    lines: dict[tuple, list[int]] = {}
    for index, word in enumerate(data["text"]):
        if word.strip():
            key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
            lines.setdefault(key, []).append(index)

    wanted = " ".join(text.casefold().split())
    count = len(wanted.split())
    best: Match | None = None
    for words in lines.values():
        for start in range(max(1, len(words) - count + 1)):
            group = words[start : start + count]
            seen = " ".join(data["text"][index] for index in group).casefold()
            score = SequenceMatcher(None, wanted, seen).ratio()
            if best is None or score > best.score:
                left = min(data["left"][i] for i in group)
                top = min(data["top"][i] for i in group)
                right = max(data["left"][i] + data["width"][i] for i in group)
                bottom = max(data["top"][i] + data["height"][i] for i in group)
                best = Match((left, top, right - left, bottom - top), score)
    return best
