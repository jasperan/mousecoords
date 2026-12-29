"""Template matching with OpenCV."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

_MAX_CANDIDATES = 60
_USUAL_DIFFERENCE = 20  # from scaling, smoothing and compression, averaged over a small area

Place = tuple[int, int, float]  # left, top, score from 0 to 1


def match(region, template: Image.Image, needed: float) -> list[Place]:
    """Every place in a BGR array that matches a template well enough, or else the best one.

    OpenCV's normalized correlation finds the shape. It ignores brightness and hue, so the
    score is lowered by the worst color difference in any part of the match. Otherwise a
    disabled button, where only the label is paler, would score like the enabled one.
    """
    pattern = cv2.cvtColor(np.asarray(template), cv2.COLOR_RGB2BGR)
    if pattern.std(axis=(0, 1)).max() < 1:
        return [_match_flat(region, pattern)]

    gray = cv2.cvtColor(pattern, cv2.COLOR_BGR2GRAY)
    if gray.std() >= 8:
        # Look for candidates in gray, at half size when the template is large enough. This
        # is about 20 times faster than searching a whole screen in color.
        gray_region = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        map_region, map_pattern, step = gray_region, gray, 1
        if min(gray.shape) >= 24:
            half = {"dsize": None, "fx": 0.5, "fy": 0.5, "interpolation": cv2.INTER_AREA}
            small_region, small = cv2.resize(gray_region, **half), cv2.resize(gray, **half)
            if small.shape[0] <= small_region.shape[0] and small.shape[1] <= small_region.shape[1]:
                map_region, map_pattern, step = small_region, small, 2
        places = _search(region, pattern, map_region, map_pattern, step, needed)
        if places is not None:
            return places
        # The coarse map had more peaks than one pass scores. Refine in gray at full
        # resolution instead of searching all three color channels: a color match is
        # also a gray match, and the color check in _score still tells them apart.
        if step > 1:
            return _search(region, pattern, gray_region, gray, 1, needed, best_effort=True)
        return _search(region, pattern, region, pattern, 0, needed, best_effort=True)
    # Low-contrast patterns have too little in gray to correlate: search all colors.
    return _search(region, pattern, region, pattern, 0, needed, best_effort=True)


def _match_flat(region, pattern) -> Place:
    """Correlation is undefined for a flat color (OpenCV calls it perfect everywhere): compare colors.

    A flat template needs no sliding correlation: the sum of squared differences over a
    window is the sum of the per-pixel distances to the template color, which one lookup
    table and one integral image give for the whole screen.
    """
    height, width = pattern.shape[:2]
    blue, green, red = cv2.split(region)
    tables = [
        ((np.arange(256, dtype=np.float32) - float(channel)) ** 2).astype(np.float32)
        for channel in pattern[0, 0]
    ]
    squares = cv2.LUT(blue, tables[0]) + cv2.LUT(green, tables[1]) + cv2.LUT(red, tables[2])
    integral = cv2.integral(squares, sdepth=cv2.CV_32F)
    values = (
        integral[height:, width:]
        - integral[:-height, width:]
        - integral[height:, :-width]
        + integral[:-height, :-width]
    )
    row, column = np.unravel_index(int(np.argmin(values)), values.shape)
    value = float(values[row, column])
    return int(column), int(row), max(0.0, 1 - 2 * (max(value, 0) / pattern.size) ** 0.5 / 255)


def _search(
    region,
    pattern,
    map_region,
    map_pattern,
    step: int,
    needed: float,
    *,
    best_effort: bool = False,
) -> list[Place] | None:
    """Score the peaks of a correlation map in full color.

    ``step`` is the scale of the map, or 0 when it is already in full color. Returns None when
    a coarse map has too many peaks to be sure that the right ones were scored, unless
    ``best_effort`` asks for the best candidates found so far.
    """
    height, width = pattern.shape[:2]
    scores = cv2.matchTemplate(map_region, map_pattern, cv2.TM_CCOEFF_NORMED)
    scores[~np.isfinite(scores)] = -1
    clear_y, clear_x = max(1, map_pattern.shape[0] // 4), max(1, map_pattern.shape[1] // 4)
    margin, scale = 2 * step + (step > 0), step or 1  # a coarse peak can be off by a step or two
    floor = 0.5 if step else 0.0
    peaks, truncated = _peaks(scores, clear_y, clear_x, floor, _MAX_CANDIDATES)
    side = min(15, max(3, min(height, width) // 2)) | 1
    pattern_color = _local_color(pattern, side)
    found: dict[tuple[int, int], float] = {}
    best = 0.0
    for row, column, peak in peaks:
        # A final score is never above its peak in a full color map. A coarse map only hints.
        if found and peak <= (0.5 if step else min(best, needed)):
            break
        if len(found) >= _MAX_CANDIDATES:
            if step and not best_effort and best < needed:
                return None
            break
        top, left = max(0, row * scale - margin), max(0, column * scale - margin)
        window = region[top : row * scale + height + margin, left : column * scale + width + margin]
        place = _score(window, pattern, pattern_color)
        key = (top + place[1], left + place[0])
        found[key] = max(place[2], found.get(key, 0.0))
        best = max(best, place[2])
    if truncated and len(found) >= _MAX_CANDIDATES and step and not best_effort and best < needed:
        return None
    kept: list[Place] = []
    for (top, left), score in sorted(found.items(), key=lambda item: -item[1]):
        same = any(abs(left - x) < width / 2 and abs(top - y) < height / 2 for x, y, _ in kept)
        if score >= min(best, needed) and not same:
            kept.append((left, top, score))
    return kept


def _peaks(scores, clear_y: int, clear_x: int, floor: float, limit: int) -> tuple[list[tuple[int, int, float]], bool]:
    """The strongest local maxima of a score map, strongest first, at most ``limit`` of them.

    Masking a box around every candidate and scanning the whole map again is O(candidates
    * area). One dilation finds the local maxima in a single pass instead.
    """
    kernel = np.ones((2 * clear_y + 1, 2 * clear_x + 1), np.uint8)
    dilated = cv2.dilate(scores, kernel)
    rows, columns = np.nonzero((scores >= dilated) & (scores > floor))
    if len(rows) == 0:
        _, peak, _, (column, row) = cv2.minMaxLoc(scores)
        return [(int(row), int(column), float(peak))], False
    values = scores[rows, columns]
    truncated = len(rows) > limit
    if len(values) > limit * 8:
        keep = np.argpartition(-values, limit * 8 - 1)[: limit * 8]
        rows, columns, values = rows[keep], columns[keep], values[keep]
    order = np.lexsort((columns, rows, -values))
    peaks: list[tuple[int, int, float]] = []
    for index in order:
        row, column = int(rows[index]), int(columns[index])
        if any(abs(column - x) <= clear_x and abs(row - y) <= clear_y for y, x, _ in peaks):
            continue
        peaks.append((row, column, float(values[index])))
        if len(peaks) >= limit:
            return peaks, True
    return peaks, truncated


def _score(window, pattern, pattern_color=None) -> Place:
    """The best spot for a pattern in a window that is only a little larger."""
    height, width = pattern.shape[:2]
    correlation = cv2.matchTemplate(window, pattern, cv2.TM_CCOEFF_NORMED)
    correlation[~np.isfinite(correlation)] = -1
    _, value, _, (left, top) = cv2.minMaxLoc(correlation)
    side = min(15, max(3, min(height, width) // 2)) | 1
    patch = window[top : top + height, left : left + width]
    (mean, spread) = _local_color(patch, side)
    wanted_mean, wanted_spread = pattern_color if pattern_color is not None else _local_color(pattern, side)
    worst = float((np.abs(mean - wanted_mean) + np.abs(spread - wanted_spread)).max())
    return left, top, max(0.0, min(value, 1.0)) * max(0.0, 1 - max(0.0, worst - _USUAL_DIFFERENCE) / 120)


def _local_color(image, side: int):
    """Mean and contrast around every pixel. Unlike the pixels, they hardly change with a shift by half a pixel."""
    values = image.astype(np.float32)
    mean = cv2.blur(values, (side, side))
    return mean, np.sqrt(np.maximum(cv2.blur(values * values, (side, side)) - mean * mean, 0))
