"""Template matching with OpenCV."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

_MAX_CANDIDATES = 60


def match(region, template: Image.Image) -> tuple[int, int, float]:
    """The best place for a template in a BGR array: left, top and a score from 0 to 1.

    The score is OpenCV's normalised correlation lowered by the colour difference.
    Correlation alone ignores brightness and hue, so a greyed-out button would score
    like the enabled one.
    """
    pattern = np.asarray(template)[:, :, ::-1].copy()
    if pattern.std(axis=(0, 1)).max() < 1:
        # Correlation is undefined for a flat colour (OpenCV reports a perfect match
        # everywhere), so compare the colours themselves.
        squares = cv2.matchTemplate(region, pattern, cv2.TM_SQDIFF)
        value, _, (left, top), _ = cv2.minMaxLoc(squares)
        return left, top, _color_factor((max(value, 0) / pattern.size) ** 0.5)
    return _match_pattern(region, pattern)


def _match_pattern(region, pattern) -> tuple[int, int, float]:
    """Look for candidates in grey at half size, then score those in full colour.

    About 20 times faster than a full colour search on a whole screen. When there are too
    many candidates to be sure, or the pattern has little contrast in grey, search in full.
    """
    gray = cv2.cvtColor(pattern, cv2.COLOR_BGR2GRAY)
    if gray.std() < 8:
        return _search(region, pattern, region, pattern, 1)
    coarse_region, coarse_pattern, step = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY), gray, 1
    if min(gray.shape) >= 24:
        step = 2
        coarse_region = cv2.resize(coarse_region, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        coarse_pattern = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        if any(small > large for small, large in zip(coarse_pattern.shape, coarse_region.shape)):
            return _search(region, pattern, region, pattern, 1)
    left, top, score = _search(region, pattern, coarse_region, coarse_pattern, step)
    if score < 0:  # undecided
        return _search(region, pattern, region, pattern, 1)
    return left, top, score


def _search(region, pattern, coarse_region, coarse_pattern, step):
    """Score the peaks of a correlation map in full colour. Returns a score of -1 when there are too many."""
    height, width = pattern.shape[:2]
    scores = cv2.matchTemplate(coarse_region, coarse_pattern, cv2.TM_CCOEFF_NORMED)
    scores[~np.isfinite(scores)] = -1
    clear_y, clear_x = max(1, coarse_pattern.shape[0] // 4), max(1, coarse_pattern.shape[1] // 4)
    best = (0, 0, 0.0)
    exact = coarse_pattern is pattern
    count = 0
    while True:
        _, peak, _, (column, row) = cv2.minMaxLoc(scores)
        # A colour score is never above its peak in a colour map; a grey map is only a hint.
        if peak <= (best[2] if exact else 0.5) and count:
            return best
        if not exact and count >= _MAX_CANDIDATES:
            return best if best[2] > 0.95 else (0, 0, -1.0)
        margin = 0 if exact else 2 * step + 1  # a coarse peak can be off by a step or two
        top, left = max(0, row * step - margin), max(0, column * step - margin)
        window = region[top : row * step + height + margin, left : column * step + width + margin]
        _, value, _, (dx, dy) = cv2.minMaxLoc(np.nan_to_num(cv2.matchTemplate(window, pattern, cv2.TM_CCOEFF_NORMED)))
        patch = window[dy : dy + height, dx : dx + width]
        score = max(0.0, min(value, 1.0)) * _color_factor(float(cv2.absdiff(patch, pattern).mean()))
        if score > best[2]:
            best = (left + dx, top + dy, score)
        if best[2] > 0.999:
            return best
        scores[max(0, row - clear_y) : row + clear_y + 1, max(0, column - clear_x) : column + clear_x + 1] = -1
        count += 1


def _color_factor(difference: float) -> float:
    return max(0.0, 1.0 - 2.0 * difference / 255.0)
