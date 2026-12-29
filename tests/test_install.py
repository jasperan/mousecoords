"""What a fresh install does: lazy imports, missing extras, no display."""

import json
import os
import shutil
import subprocess
import sys
import textwrap

import pytest


def python(code, **environment):
    env = {key: value for key, value in os.environ.items() if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**env, **environment},
        check=False,
    )


def test_the_command_line_starts_without_the_desktop_stack():
    result = python(
        """
        import json, sys
        from mousecoords.cli import main
        assert main(["profile", "validate", "desktop_demo"]) == 0
        heavy = {"pyautogui", "pynput", "cv2", "numpy", "pytesseract", "rich", "tkinter"}
        print(json.dumps(sorted(heavy & set(sys.modules))))
        """
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[-1]) == []


def test_a_base_install_can_play_the_game():
    result = python(
        """
        import sys
        for name in ("cv2", "numpy", "pytesseract", "pynput", "rich"):
            sys.modules[name] = None  # importing it now fails
        sys.path.insert(0, "tests")
        from conftest import DemoDesktop
        from mousecoords.library import find_profile
        from mousecoords.runtime import run_session
        from mousecoords.terminal import PlainOutput
        desktop = DemoDesktop()
        profile = find_profile("desktop_demo")
        result = run_session(profile, desktop, desktop, duration=20, ocr=True, observers=[PlainOutput()])
        assert result.stop_reason == "finished", result
        assert {action.detector for action in result.actions} == {"color", "template"}
        """
    )
    assert result.returncode == 0, result.stderr
    assert "warning OCR needs pytesseract" in result.stdout


def test_doctor_without_a_display_reports_and_fails():
    if not sys.platform.startswith("linux"):
        return
    result = python("from mousecoords.cli import main; raise SystemExit(main(['doctor', '--json']))")
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert "display" in [failure["name"] for failure in report["required_failures"]]


@pytest.mark.skipif(not (sys.platform.startswith("linux") and shutil.which("xvfb-run")), reason="needs xvfb-run")
def test_the_mouse_works_without_tkinter():
    # Ubuntu's Python has no tkinter, and pyautogui's mouseinfo dependency then ends the process.
    code = """if True:
        import sys
        sys.modules["tkinter"] = None
        from mousecoords.cli import main
        raise SystemExit(main(["coords", "--once", "--json"]))
        """
    result = subprocess.run(["xvfb-run", "-a", sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert set(json.loads(result.stdout)) == {"x", "y", "rgb"}


def test_an_unreachable_display_is_one_line():
    if not sys.platform.startswith("linux"):
        return
    code = "from mousecoords.cli import main; raise SystemExit(main(['coords', '--once', '--json']))"
    result = python(code, DISPLAY=":987")
    assert result.returncode == 1
    assert json.loads(result.stdout)["ok"] is False
    assert "Traceback" not in result.stderr
