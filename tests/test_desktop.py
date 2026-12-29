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
from pathlib import Path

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

    run.env = display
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


def wait_until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.05)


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
        wait_until(lambda: state()["finished"])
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
        assert "reached a final state" in mousecoords("run", "-p", "pack", "--duration", "40").stdout
        wait_until(lambda: state()["finished"])


def test_ctrl_c_ends_a_run_with_its_summary(display, game):
    with game():
        command = [sys.executable, "-m", "mousecoords", "run", "-p", "desktop_demo", "--dry-run", "--json"]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, env=display)
        time.sleep(2)
        process.send_signal(signal.SIGINT)
        output, _ = process.communicate(timeout=10)
    assert process.returncode == 130
    assert json.loads(output)["stop_reason"] == "interrupted"


@pytest.mark.skipif(not find_spec("pynput"), reason="pynput is not installed")
def test_playing_a_recording_gives_the_same_recording(display, tmp_path):
    # The pauses are there because the mouse and the keyboard are heard by two threads.
    (tmp_path / "act.py").write_text(
        "from time import sleep\n"
        "from mousecoords.inputs import LiveInput\n"
        "d = LiveInput(failsafe=False)\n"
        "d.button(100, 100, 'right', True); d.button(300, 200, 'right', False); sleep(0.2)\n"
        "[d.key(k, True) for k in ('ctrlleft', 'c')]; [d.key(k, False) for k in ('c', 'ctrlleft')]\n"
        "d.key('pageup', True); d.key('pageup', False); sleep(0.2); d.scroll(300, 200, 0, -2); d.click(50, 60)\n"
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


@pytest.fixture
def order_desk(display, tmp_path):
    """Start the native widget program; gives a function that lists what reached it."""

    @contextmanager
    def launch(position="+200+150", *arguments):
        log = tmp_path / "desk.log"
        log.touch()
        program = Path(__file__).with_name("order_desk.py")
        process = subprocess.Popen([sys.executable, program, log, position, *arguments], env=display)
        try:
            deadline = time.monotonic() + 15
            while "ready" not in log.read_text():
                assert process.poll() is None and time.monotonic() < deadline
                time.sleep(0.05)
            time.sleep(0.2)
            yield lambda: [line for line in log.read_text().splitlines() if line != "ready"]
        finally:
            process.terminate()
            process.wait(10)
            log.unlink()

    return launch


def write_profile(tmp_path, targets, extra=""):
    path = tmp_path / "desk.yaml"
    path.write_text(f"schema_version: 2\nname: desk\nruntime: {{poll_interval: 0.05{extra}}}\ntargets:\n{targets}")
    return str(path)


def click(mousecoords, x, y):
    code = f"from mousecoords.inputs import LiveInput as L; d = L(False); d.click({x}, {y}); d.move(1200, 900)"
    subprocess.run([sys.executable, "-c", code], env=mousecoords.env, check=True)
    time.sleep(0.2)


def test_disabled_button_is_left_alone_until_it_is_enabled(mousecoords, order_desk, tmp_path):
    pytest.importorskip("cv2")
    with order_desk() as reached:
        for _ in range(3):
            click(mousecoords, 280, 230)
        mousecoords("capture", "-n", "save", "--region", "370,210,130,40")
        assert reached() == ["add"] * 3
    with order_desk() as reached:
        profile = write_profile(tmp_path, "  - {name: Save, selectors: [{type: template, path: templates/save.png}]}\n")
        assert "0 actions" in mousecoords("run", "-p", profile, "--duration", "0.5").stdout
        for _ in range(3):
            click(mousecoords, 280, 230)
        assert "1 action" in mousecoords("run", "-p", profile, "--once").stdout
        assert reached() == ["add"] * 3 + ["save"]


def test_equal_buttons_are_counted_and_can_be_chosen(mousecoords, order_desk, tmp_path):
    with order_desk("+201+151") as reached:
        mousecoords("capture", "-n", "open", "--region", "321,331,80,30")
        target = "  - {{name: Open, selectors: [{{type: template, path: templates/open.png{}}}]}}\n"
        first = write_profile(tmp_path, target.format(""))
        assert "number 1 of 3 that look the same" in mousecoords("profile", "inspect", first).stdout
        assert "3 places look the same" in mousecoords("run", "-p", first, "--once").stdout
        mousecoords("run", "-p", write_profile(tmp_path, target.format(", index: 3")), "--once")
        assert reached() == ["open1", "open3"]


def test_hover_does_not_stop_a_repeated_click(mousecoords, order_desk, tmp_path):
    with order_desk() as reached:
        move = "from mousecoords.inputs import LiveInput as L; L(False).move(240, 220)"
        subprocess.run([sys.executable, "-c", move], env=mousecoords.env, check=True)
        time.sleep(0.3)
        read = mousecoords("coords", "--once", "--json")
        assert json.loads(read.stdout) == {"x": 240, "y": 220, "rgb": [217, 217, 217]}
        assert "Under the pointer it is rgb(236, 236, 236)" in read.stderr

        color = "{type: color, point: [240, 220], rgb: [217, 217, 217]}"
        target = f"  - {{name: Add, selectors: [{color}], action: {{cooldown: 0.2}}}}\n"
        mousecoords("run", "-p", write_profile(tmp_path, target, ", park_pointer: true"), "--duration", "2")
        assert len(reached()) >= 4


def test_filling_in_a_field(mousecoords, order_desk, tmp_path, display):
    display["ORDER_NAME"] = "Ada, 42!"
    targets = """
  - name: Field
    selectors: [{type: color, point: [400, 285], rgb: [255, 255, 255], tolerance: 0}]
    action: {type: type, text: "${ORDER_NAME}"}
  - name: Confirm
    selectors: [{type: color, point: [470, 285], rgb: [255, 255, 255], tolerance: 0}]
    action: {type: press, keys: enter}
states:
  - {name: fill, watch: [Field], transitions: {Field: confirm}}
  - {name: confirm, watch: [Confirm], transitions: {Confirm: done}}
  - {name: done}
"""
    with order_desk() as reached:
        mousecoords("run", "-p", write_profile(tmp_path, targets), "--duration", "10")
        assert reached() == ["typed Ada, 42!"]


def test_a_covered_window_is_not_clicked_through(mousecoords, order_desk, tmp_path):
    path = Path(
        write_profile(
            tmp_path, "  - {name: Any, selectors: [{type: color, point: [85, 80], rgb: [0, 0, 0], tolerance: 255}]}\n"
        )
    )
    path.write_text(
        path.read_text().replace("runtime: {", "app: {window: {title: Order Desk}}\nruntime: {scale_mode: window, ")
    )
    with order_desk("+200+150", "covered") as reached:
        output = mousecoords("run", "-p", str(path), "--duration", "0.5").stdout
        assert "covered by the window 'Reminder'" in output
        assert reached() == []


def test_the_corner_stops_a_run_that_finds_nothing(mousecoords, tmp_path):
    profile = write_profile(
        tmp_path, "  - {name: None, selectors: [{type: color, point: [5, 5], rgb: [1, 2, 3], tolerance: 0}]}\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "mousecoords", "run", "-p", profile, "--duration", "20", "--json"],
        stdout=subprocess.PIPE,
        text=True,
        env=mousecoords.env,
    )
    time.sleep(1.5)
    move = "from mousecoords.inputs import LiveInput as L; L(False).move({}, {})"
    subprocess.run([sys.executable, "-c", move.format(0, 0)], env=mousecoords.env, check=True)
    output, _ = process.communicate(timeout=5)
    subprocess.run([sys.executable, "-c", move.format(600, 600)], env=mousecoords.env, check=True)
    assert (process.returncode, json.loads(output)["stop_reason"]) == (1, "failsafe")
