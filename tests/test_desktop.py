"""The real thing: real windows, screenshots, mouse and keyboard on a virtual X11 display."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from importlib.util import find_spec

import pytest

pytestmark = pytest.mark.skipif(
    not (sys.platform.startswith("linux") and shutil.which("Xvfb")), reason="needs Linux with Xvfb"
)


@pytest.fixture(scope="module")
def display(tmp_path_factory):
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-screen", "0", "1280x1024x24"], pass_fds=[write], stderr=subprocess.DEVNULL
    )
    os.close(write)
    with os.fdopen(read) as stream:
        name = f":{stream.readline().strip()}"
    env = {**os.environ, "DISPLAY": name}
    env.pop("WAYLAND_DISPLAY", None)
    yield env
    server.terminate()
    server.wait()


@pytest.fixture
def mousecoords(display, tmp_path):
    def run(*arguments, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "mousecoords", *arguments],
            capture_output=True,
            text=True,
            env=display,
            cwd=tmp_path,
            timeout=60,
        )
        assert result.returncode == code, result.stdout + result.stderr
        return result

    return run


@pytest.fixture
def game(display, tmp_path):
    @contextmanager
    def launch(*arguments):
        state, ready = tmp_path / "state.json", tmp_path / "ready"
        command = [sys.executable, "-m", "mousecoords", "demo", "launch", "--duration", "40"]
        process = subprocess.Popen([*command, "--state-file", state, "--ready-file", ready, *arguments], env=display)
        try:
            deadline = time.monotonic() + 15
            while not ready.exists():
                assert process.poll() is None and time.monotonic() < deadline
                time.sleep(0.05)
            yield lambda: json.loads(state.read_text())
        finally:
            process.terminate()
            assert process.wait(10) == 0
            ready.unlink()

    return launch


def test_smoke(mousecoords, tmp_path):
    payload = json.loads(mousecoords("demo", "smoke", "--json", "--report", "r.html", "--debug").stdout)
    assert payload["success"]
    assert payload["demo_state"]["total_clicks"] == payload["automation"]["stats"]["Total Clicks"]
    assert (tmp_path / "r.html").read_text().count("<img") == len(payload["automation"]["actions"])
    mousecoords("bundle", "inspect", payload["automation"]["bundle_path"])


@pytest.mark.skipif(not shutil.which("xvfb-run"), reason="needs xvfb-run")
def test_smoke_brings_its_own_display(display):
    env = {key: value for key, value in display.items() if key != "DISPLAY"}
    result = subprocess.run(
        [sys.executable, "-m", "mousecoords", "demo", "smoke"], capture_output=True, text=True, env=env
    )
    assert result.returncode == 0, result.stderr
    assert "It works." in result.stdout


def test_overlay_does_not_get_in_the_way(mousecoords, game):
    # It used to be one opaque window that covered the target and swallowed the clicks.
    with game() as state:
        run = json.loads(mousecoords("run", "-p", "desktop_demo", "--overlay", "--duration", "20", "--json").stdout)
        assert run["stop_reason"] == "finished"
        assert state()["total_clicks"] == run["stats"]["Total Clicks"]


def test_a_profile_follows_its_window(mousecoords, game, tmp_path):
    mousecoords("demo", "pack", "--output", "pack")
    path = tmp_path / "pack/profile.yaml"
    text = path.read_text().replace("scale_mode: none", "scale_mode: window")
    text = text.replace("runtime:", 'app:\n  window: {title: "demo lab", title_match: contains}\nruntime:', 1)
    for before, after in (("[170, 300]", "[50, 180]"), ("[295, 300]", "[175, 180]"), ("[420, 300]", "[300, 180]")):
        assert before in text
        text = text.replace(before, after)
    path.write_text(text.replace("rect: [120, 120, 420, 300]", "rect: [0, 0, 420, 300]"))

    mousecoords("run", "-p", "pack", "--duration", "0.3", code=1)  # no window yet
    with game("--at", "700,555") as state:
        assert "420x300  at (700, 555)" in mousecoords("windows").stdout
        assert "14 actions" in mousecoords("run", "-p", "pack", "--duration", "20").stdout
        assert state()["finished"]


def test_ctrl_c_ends_a_run_with_its_summary(display, game):
    with game():
        command = [sys.executable, "-m", "mousecoords", "run", "-p", "desktop_demo", "--dry-run", "--json"]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, env=display)
        time.sleep(2)
        process.send_signal(signal.SIGINT)
        output, _ = process.communicate(timeout=10)
    assert process.returncode == 0
    assert json.loads(output)["stop_reason"] == "interrupted"


@pytest.mark.skipif(not find_spec("pynput"), reason="pynput is not installed")
def test_playing_a_recording_gives_the_same_recording(display, tmp_path):
    (tmp_path / "act.py").write_text(
        "from mousecoords.inputs import LiveInput\n"
        "d = LiveInput(failsafe=False)\n"
        "d.button(100, 100, 'right', True); d.button(300, 200, 'right', False)\n"
        "[d.key(k, True) for k in ('ctrlleft', 'c')]; [d.key(k, False) for k in ('c', 'ctrlleft')]\n"
        "d.key('pageup', True); d.key('pageup', False); d.scroll(300, 200, 0, -2); d.click(50, 60)\n"
    )

    def record(name, action):
        command = [sys.executable, "-m", "mousecoords", "record", "-o", name]
        process = subprocess.Popen(command, env=display, cwd=tmp_path, stderr=subprocess.PIPE, text=True)
        assert "Recording" in process.stderr.readline()
        subprocess.run([sys.executable, *action], env=display, cwd=tmp_path, check=True)
        time.sleep(0.3)
        escape = "from mousecoords.inputs import LiveInput as L; d = L(False); d.key('esc', True); d.key('esc', False)"
        subprocess.run([sys.executable, "-c", escape], env=display, check=True)
        assert process.wait(10) == 0
        events = json.loads((tmp_path / name).read_text())["events"]
        return [{key: value for key, value in event.items() if key != "timestamp"} for event in events]

    first = record("one.json", ["act.py"])
    second = record("two.json", ["-m", "mousecoords", "play", "one.json", "--delay", "0"])
    assert [event["type"] for event in first][:3] == ["mouse_click", "mouse_click", "key_press"]
    assert (first[0]["button"], first[1]["x"]) == ("right", 300)
    assert second == first
