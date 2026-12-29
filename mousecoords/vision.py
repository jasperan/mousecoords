"""Finding images and text inside a frame."""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cache
from pathlib import Path
from weakref import WeakKeyDictionary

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
    text: str = ""


def load_template(path: str | Path) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGB")


# ----------------------------------------------------------------------
# Templates
# ----------------------------------------------------------------------


def match_template(frame: Frame, template: Image.Image, needed: float, rect: Rect | None = None) -> list[Match]:
    """Every match that scores enough, in reading order, or else the best one. Empty when it does not fit.

    Without OpenCV only pixel for pixel copies count.
    """
    area = frame.clip(rect)
    if template.width > area[2] or template.height > area[3]:
        return []
    opencv = _opencv()
    if opencv is None:
        return reading_order(_match_exact(frame, template, area))
    x, y, width, height = area
    places = opencv.match(frame.bgr[y : y + height, x : x + width], template, needed)
    return reading_order([Match((x + left, y + top, *template.size), score) for left, top, score in places])


def reading_order(matches: list[Match]) -> list[Match]:
    """Sort from the top left, line by line, whatever the scores and small misalignments."""
    lines: list[list[Match]] = []
    for match in sorted(matches, key=lambda match: match.rect[1]):
        if lines and match.rect[1] - lines[-1][0].rect[1] < match.rect[3] / 2:
            lines[-1].append(match)
        else:
            lines.append([match])
    return [match for line in lines for match in sorted(line, key=lambda match: match.rect[0])]


@cache
def _opencv():
    """The OpenCV matcher, loaded on first use because importing it is slow."""
    try:
        from . import matching
    except ImportError:
        return None
    return matching


def _match_exact(frame: Frame, template: Image.Image, area: Rect) -> list[Match]:
    """Pixel-exact search for installs without OpenCV."""
    x, y, width, height = area
    region = frame.crop(area)
    screen = region.tobytes()
    stride, pattern_stride = width * 3, template.width * 3
    pattern = template.tobytes()
    first_row = pattern[:pattern_stride]
    found: list[Match] = []
    position = screen.find(first_row)
    while position >= 0 and len(found) < 100:
        top, column = divmod(position, stride)
        if top > height - template.height:
            break
        if column % 3 == 0 and column + pattern_stride <= stride:
            left = column // 3
            box = (left, top, left + template.width, top + template.height)
            if region.crop(box).tobytes() == pattern:
                found.append(Match((x + left, y + top, *template.size), 1.0))
        position = screen.find(first_row, position + 1)
    return found or [Match((x, y, *template.size), 0.0)]


# ----------------------------------------------------------------------
# OCR
# ----------------------------------------------------------------------


def _tesseract():
    try:
        import pytesseract
    except ImportError as exc:
        raise OcrUnavailable("OCR needs pytesseract: install mousecoords[ocr].") from exc
    return pytesseract


def _prepare(image: Image.Image, scale: float) -> Image.Image:
    """Dark text on light, enlarged: what Tesseract reads best."""
    gray = ImageOps.autocontrast(ImageOps.grayscale(image))
    if ImageStat.Stat(gray).median[0] < 128:
        gray = ImageOps.invert(gray)
    return gray.resize((round(gray.width * scale), round(gray.height * scale)), Image.Resampling.LANCZOS)


def _light_strokes(image: Image.Image, scale: int) -> Image.Image:
    """Keep only thin light shapes, whatever they are on: white labels on colored buttons."""
    return _strokes(ImageOps.grayscale(image), scale)


def _dark_strokes(image: Image.Image, scale: int) -> Image.Image:
    return _strokes(ImageOps.invert(ImageOps.grayscale(image)), scale)


def _strokes(gray: Image.Image, scale: int) -> Image.Image:
    try:
        import cv2
        import numpy as np
    except ImportError:
        opened = gray
        for step in (ImageFilter.MinFilter(3), ImageFilter.MaxFilter(3)):
            for _ in range(3):  # together 7 pixels wide: wider shapes survive and are subtracted
                opened = opened.filter(step)
    else:
        # Three 3x3 min filters followed by three max filters are a 7x7 opening. OpenCV
        # does it in one pass; Pillow's filters walk every pixel for each of the six.
        kernel = np.ones((7, 7), np.uint8)
        opened = Image.fromarray(cv2.dilate(cv2.erode(np.asarray(gray), kernel), kernel))
    strokes = ImageOps.autocontrast(ImageOps.invert(ImageChops.subtract(gray, opened)), cutoff=(0.5, 0))
    return strokes.resize((round(gray.width * scale), round(gray.height * scale)), Image.Resampling.LANCZOS)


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


def find_text(frame: Frame, text: str, rect: Rect | None = None) -> list[Match]:
    """Where a word or phrase is on the screen, ignoring case; the closest text when it is not.

    Words must be equal, except for letters OCR cannot tell apart, like O and 0. Similar is
    not good enough: "Uninstall" is close to "Install". An exact label scores 1, the same
    words inside a longer line 0.96, and anything else its similarity.
    """
    area = frame.clip(rect)
    if area[2] < 1 or area[3] < 1:
        return []
    managed = _OCR_FRAMES.setdefault(frame, set())
    if area not in frame.words:
        frame.words[area] = _read_lines(frame.crop(area))
        managed.add(area)
    wanted = [_normalize(word) for word in text.split()]
    found, best = _find_matches(frame.words[area], wanted)
    if best < _INSIDE_LINE and area in managed:
        # The first two passes read most screens; the third only matters when the phrase
        # was not found, so pay for it then instead of on every look.
        previous = frame.words[area]
        lines = _read_lines(frame.crop(area), (_dark_strokes,))
        if lines is not previous:
            # The cache evicted the earlier passes: read the whole image again.
            lines = _read_lines(frame.crop(area), (_prepare, _light_strokes, _dark_strokes))
            frame.words[area] = lines
        if len(lines) != len(previous):
            found, best = _find_matches(lines, wanted)
    if best < _INSIDE_LINE:
        found = [match for match in found if match.score == best][:1]
    matches: list[Match] = []
    for match in found:  # the passes see the same text
        if match.score == best and not any(_overlaps(match.rect, other.rect) for other in matches):
            matches.append(match)
    x, y = area[:2]
    return reading_order([Match((x + m.rect[0], y + m.rect[1], *m.rect[2:]), m.score, m.text) for m in matches])


_INSIDE_LINE = 0.96
_LOOKALIKES = str.maketrans("01i|!", "ollll")


def _normalize(word: str) -> str:
    stripped = word.strip(".,:;…\"'()[]<>*•-_").casefold() or word
    return stripped.translate(_LOOKALIKES)


def _find_phrase(line: list[tuple[str, Rect]], wanted: list[str]) -> Match | None:
    """The part of a line of words most like a phrase."""
    seen = [_normalize(word) for word, _ in line]
    phrase, best = " ".join(wanted), None
    for start in range(max(1, len(line) - len(wanted) + 1)):
        group = slice(start, start + len(wanted))
        if seen[group] == wanted:
            score = 1.0 if len(seen) == len(wanted) else _INSIDE_LINE
        else:
            score = min(0.94, SequenceMatcher(None, phrase, " ".join(seen[group])).ratio())
        if best is None or score > best.score:
            words = line[group]
            left, top = min(rect[0] for _, rect in words), min(rect[1] for _, rect in words)
            right = max(rect[0] + rect[2] for _, rect in words)
            bottom = max(rect[1] + rect[3] for _, rect in words)
            best = Match((left, top, right - left, bottom - top), score, " ".join(word for word, _ in words))
    return best


def _find_matches(lines, wanted: list[str]) -> tuple[list[Match], float]:
    found = [match for line in lines if (match := _find_phrase(line, wanted))]
    return found, max((match.score for match in found), default=0.0)


def _overlaps(first: Rect, second: Rect) -> bool:
    return (
        first[0] < second[0] + second[2]
        and second[0] < first[0] + first[2]
        and first[1] < second[1] + second[3]
        and second[1] < first[1] + first[3]
    )


_OCR_CACHE: OrderedDict[tuple, dict] = OrderedDict()
_OCR_CACHE_SIZE = 8
_OCR_FRAMES: WeakKeyDictionary = WeakKeyDictionary()  # frame -> areas whose words came from OCR


def _scale_for(image: Image.Image) -> int:
    """Upscale small text, keep large screens at their own size instead of enlarging them 4x."""
    return 1 if image.height >= 400 else 2 if image.height > 150 else 3


def _read_lines(image: Image.Image, passes=(_prepare, _light_strokes)) -> list[list[tuple[str, Rect]]]:
    """Every line of text in an image, as words and where they are.

    The passes each read some text the others miss. Results are kept for the last few
    images, so polling a screen that has not changed does not read it again.
    """
    key = (image.size, hashlib.blake2b(image.tobytes(), digest_size=16).digest())
    entry = _OCR_CACHE.get(key)
    if entry is None:
        entry = {"lines": [], "done": set()}
        _OCR_CACHE[key] = entry
        if len(_OCR_CACHE) > _OCR_CACHE_SIZE:
            _OCR_CACHE.popitem(last=False)
    else:
        _OCR_CACHE.move_to_end(key)
    missing = tuple(prepare for prepare in passes if prepare not in entry["done"])
    if not missing:
        return entry["lines"]

    pytesseract = _tesseract()
    scale = _scale_for(image)

    def read(prepare) -> dict:
        try:
            prepared = prepare(image, scale)
            return pytesseract.image_to_data(prepared, config="--psm 11", output_type=pytesseract.Output.DICT)
        except pytesseract.TesseractNotFoundError as exc:
            raise OcrUnavailable(_NO_PROGRAM) from exc

    lines = entry["lines"]
    with ThreadPoolExecutor(len(missing)) as pool:
        for prepare, data in zip(missing, pool.map(read, missing)):
            grouped: dict[tuple, list] = {}
            for index, word in enumerate(data["text"]):
                if word.strip():
                    line_key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
                    rect = tuple(int(data[side][index] / scale) for side in ("left", "top", "width", "height"))
                    grouped.setdefault(line_key, []).append((word, rect))
            lines += grouped.values()
            entry["done"].add(prepare)
    return lines
