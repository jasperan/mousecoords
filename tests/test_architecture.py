"""Import-hygiene and safe-run contracts that used to live only in prose.

Each test runs the code the way a user hits it: a base install without the optional
extras, a machine without a display, and the CLI preview flags that must never click.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from mousecoords.automator import main

ROOT = Path(__file__).resolve().parent.parent


def _run_python(code: str) -> subprocess.CompletedProcess:
    """Run ``code`` in a fresh interpreter from the repo root, with no display."""
    env = os.environ.copy()
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_gui_stack_is_imported_lazily():
    """Importing the package must not pull in pyautogui/Tk/pynput, which need a display.

    overlay.py and recorder.py drive the GUI and import it at module level, so they are
    only ever imported from inside the command that needs them.
    """
    result = _run_python(
        """
        import importlib, json, pkgutil, sys
        import mousecoords

        gui_modules = {"overlay", "recorder"}
        for info in pkgutil.iter_modules(mousecoords.__path__):
            if info.name not in gui_modules:
                importlib.import_module(f"mousecoords.{info.name}")

        watched = (
            "pyautogui", "pyscreeze", "mouseinfo", "Xlib", "tkinter", "keyboard", "pynput",
            "mousecoords.overlay", "mousecoords.recorder",
        )
        print(json.dumps([name for name in watched if name in sys.modules]))
        """
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == []


def test_package_works_without_optional_extras():
    """A base install (no OpenCV, OCR, pynput, Rich or Tk) must still import and run.

    Features that need an extra either degrade (plain output instead of the Rich
    dashboard) or raise a RuntimeError that names what to install.
    """
    result = _run_python(
        """
        import contextlib, importlib, io, json, pkgutil, sys, types
        from threading import Event
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        for name in ("cv2", "numpy", "pytesseract", "pynput", "rich", "tkinter"):
            sys.modules[name] = None  # `import <name>` now raises ImportError
        sys.modules["pyautogui"] = types.ModuleType("pyautogui")  # needs a display for real

        import mousecoords
        mods = {
            info.name: importlib.import_module(f"mousecoords.{info.name}")
            for info in pkgutil.iter_modules(mousecoords.__path__)
        }
        report = {
            "flags": {
                "HAS_CV2": mods["vision"].HAS_CV2,
                "HAS_TESSERACT": mods["vision"].HAS_TESSERACT,
                "HAS_RICH": mods["tui"].HAS_RICH,
                "HAS_PYNPUT": mods["recorder"].HAS_PYNPUT,
                "HAS_TK": mods["overlay"].HAS_TK,
            },
            "errors": {},
        }
        for label, call in {
            "record": lambda: mods["recorder"].MacroRecorder().start_recording(),
            "tui": lambda: mods["tui"].Dashboard(),
            "overlay": lambda: mods["overlay"].Overlay(),
        }.items():
            try:
                call()
            except RuntimeError as exc:
                report["errors"][label] = str(exc)

        # `run` falls back to plain output when Rich is missing.
        vision = MagicMock()
        vision.find_button_by_color.return_value = True
        vision.read_number.return_value = None
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = mods["runtime"].run_automation_session(
                profile=mods["config"].get_demo_profile(),
                vision=vision,
                pyautogui=SimpleNamespace(FAILSAFE=True, click=MagicMock()),
                shutdown_event=Event(),
                mode="Automation Run",
                dry_run=True,
                once=True,
                render_output=True,
                simple=False,
            )
        report["run_errors"] = result.errors
        report["run_cycles"] = result.cycle_count

        # Commands that need no extras keep working.
        for argv in (["doctor", "--json"], ["profile", "validate", "--json"]):
            sys.argv = ["mousecoords", *argv]
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                mods["automator"].main()
            report["_".join(argv[:2])] = json.loads(out.getvalue())["ok"]
        print(json.dumps(report))
        """
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)

    # The import blocker really hid every extra.
    assert report["flags"] == {
        "HAS_CV2": False,
        "HAS_TESSERACT": False,
        "HAS_RICH": False,
        "HAS_PYNPUT": False,
        "HAS_TK": False,
    }
    assert "pynput" in report["errors"]["record"]
    assert "Rich" in report["errors"]["tui"]
    assert "tkinter" in report["errors"]["overlay"]
    assert report["run_errors"] == []
    assert report["run_cycles"] == 1
    assert report["profile_validate"] is True


@pytest.mark.parametrize("command", ["run", "automate"])
def test_dry_run_never_clicks_and_json_stdout_is_one_document(command, capsys):
    """`--dry-run --once --json` previews one cycle: no clicks, and stdout parses as JSON."""
    pyautogui = SimpleNamespace(FAILSAFE=True, click=MagicMock())
    vision = MagicMock()
    vision.find_button_by_color.return_value = True
    vision.read_number.return_value = None
    argv = ["mousecoords", command, "-p", "desktop_demo", "--dry-run", "--once", "--json"]

    with patch("mousecoords.automator._load_pyautogui", return_value=pyautogui), \
         patch("mousecoords.automator._install_signal_handlers"), \
         patch("mousecoords.vision.VisionEngine", return_value=vision), \
         patch("sys.argv", argv):
        main()

    payload = json.loads(capsys.readouterr().out)
    pyautogui.click.assert_not_called()
    assert payload["command"] == command
    assert payload["dry_run"] is True
    assert payload["once"] is True
    assert payload["cycle_count"] == 1
    assert payload["actions"], "the fake vision detects every button, so the preview must list them"
    assert all(action["detected"] and not action["executed"] for action in payload["actions"])
    assert payload["stats"]["Total Clicks"] == 0
