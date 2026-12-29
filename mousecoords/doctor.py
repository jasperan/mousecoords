"""Is this machine ready? Each check names what is missing and how to get it."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError, version


@dataclass
class Check:
    name: str
    passed: bool
    detail: str
    required: bool = True


def _extra(name: str, package: str, extra: str, purpose: str) -> Check:
    try:
        return Check(name, True, version(package), required=False)
    except PackageNotFoundError:
        return Check(name, False, f"needed for {purpose}: install mousecoords[{extra}]", required=False)


def check_display() -> Check:
    if not sys.platform.startswith("linux"):
        return Check("display", True, sys.platform)
    display = os.environ.get("DISPLAY")
    if os.environ.get("WAYLAND_DISPLAY"):
        return Check(
            "display",
            False,
            "Wayland blocks reading the screen and moving the mouse from other programs. Log in to an X11 session.",
        )
    if display:
        return Check("display", True, f"X11 {display}")
    return Check("display", False, "DISPLAY is not set. Without a desktop, run under: xvfb-run -a mousecoords ...")


def check_input() -> Check:
    from .errors import GuiUnavailable
    from .inputs import load_pyautogui

    try:
        gui = load_pyautogui()
    except GuiUnavailable as exc:
        return Check("mouse", False, str(exc.__cause__ or exc) if os.environ.get("DISPLAY") else "needs a display")
    width, height = gui.size()
    return Check("mouse", True, f"pyautogui {version('pyautogui')}, screen {width}x{height}")


def check_capture() -> Check:
    from .errors import CaptureError
    from .screen import LiveScreen

    try:
        width, height = LiveScreen().grab().size
    except CaptureError as exc:
        return Check("capture", False, str(exc))
    return Check("capture", True, f"{width}x{height}")


def check_opencv() -> Check:
    try:
        import cv2
    except ImportError:
        return Check("opencv", False, "templates match only pixel for pixel: install mousecoords[vision]", False)
    return Check("opencv", True, cv2.__version__, False)


def check_tesseract() -> Check:
    check = _extra("ocr", "pytesseract", "ocr", "text on screen")
    program = shutil.which("tesseract")
    if check.passed and not program:
        return Check("ocr", False, "pytesseract is installed but the tesseract program is not on PATH", False)
    if check.passed:
        check.detail = f"pytesseract {check.detail}, {program}"
    return check


def check_pynput() -> Check:
    return _extra("pynput", "pynput", "record", "recording macros and global hotkeys")


def check_tkinter() -> Check:
    try:
        import tkinter
    except ImportError:
        return Check("tkinter", False, "needed for --overlay and the demo: install python3-tk", False)
    return Check("tkinter", True, f"Tk {tkinter.TkVersion}", False)


def check_rich() -> Check:
    return _extra("rich", "rich", "tui", "the live dashboard")


CHECKS = (
    check_display,
    check_input,
    check_capture,
    check_opencv,
    check_tesseract,
    check_pynput,
    check_tkinter,
    check_rich,
)


def collect_diagnostics(checks=CHECKS) -> list[Check]:
    results = []
    for check in checks:
        try:
            results.append(check())
        except Exception as exc:  # a broken install should still produce a report
            results.append(Check(check.__name__.removeprefix("check_"), False, f"{type(exc).__name__}: {exc}"))
    return results


def diagnostics_to_dict(results: list[Check]) -> dict:
    required = [check for check in results if not check.passed and check.required]
    optional = [check for check in results if not check.passed and not check.required]
    return {
        "ok": not required,
        "passed": sum(check.passed for check in results),
        "total": len(results),
        "checks": [asdict(check) for check in results],
        "required_failures": [{"name": check.name, "detail": check.detail} for check in required],
        "optional_failures": [{"name": check.name, "detail": check.detail} for check in optional],
    }
