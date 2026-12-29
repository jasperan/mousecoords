"""Failures a user can act on. Anything else is a bug and keeps its traceback."""

from __future__ import annotations

import sys

_DOCTOR = "Check the setup with `mousecoords doctor`."
if sys.platform.startswith("linux"):
    _DOCTOR += " Without a desktop, run under `xvfb-run -a`."


class ExpectedError(Exception):
    """Reported in one line, with an optional way out."""

    hint: str | None = None

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        if hint:
            self.hint = hint


class ProfileError(ExpectedError):
    """A profile file that cannot be used."""


class MacroError(ExpectedError):
    """A macro file that cannot be read or played."""


class BundleError(ExpectedError):
    """A file that is not a readable debug bundle."""


class OcrUnavailable(ExpectedError):
    """Tesseract or its Python wrapper is missing."""


class GuiUnavailable(ExpectedError):
    """There is no desktop to control from here."""

    hint = _DOCTOR


class CaptureError(ExpectedError):
    """The screen could not be captured."""

    hint = _DOCTOR


class WindowError(ExpectedError):
    """The window list is not available on this desktop."""

    hint = _DOCTOR


class WindowNotFound(ExpectedError):
    """The window a command or profile needs is not open."""

    hint = "List open windows with: mousecoords windows"
