from threading import Event, Timer

import pytest
from conftest import DemoDesktop, FakeInput, StillScreen, color_target, make_profile
from PIL import Image

from mousecoords import runtime
from mousecoords.errors import OcrUnavailable
from mousecoords.library import find_profile
from mousecoords.runtime import Observer, format_duration, run_session


class Log(Observer):
    def __init__(self):
        self.events = []

    def acted(self, record, detection, frame):
        self.events.append(record.button_name)

    def moved(self, before, after, trigger):
        self.events.append(f"{before}>{after}")

    def noted(self, level, message):
        self.events.append(f"{level}: {message}")


def test_the_demo_game_is_won(desktop):
    result = run_session(find_profile("desktop_demo"), desktop, desktop, duration=20)
    assert (result.stop_reason, result.errors) == ("finished", [])
    assert desktop.game.finished
    assert result.counts == desktop.game.counters  # every click did something
    assert (result.counts["Boost"], result.counts["Reset"]) == (3, 1)
    assert result.to_dict()["stats"]["Total Clicks"] == desktop.game.clicks


def test_dry_run_reports_but_touches_nothing(red):
    profile = make_profile(color_target("A"), states=[{"name": "s", "watch": ["A"], "transitions": {"A": "s"}}])
    result = run_session(profile, red, None, dry_run=True, once=True)
    [action] = result.to_dict()["actions"]
    assert (action["button_name"], action["detected"], action["executed"]) == ("A", True, False)
    assert result.to_dict()["stats"]["Total Clicks"] == 0


def test_dry_run_respects_cooldowns(red):
    # Otherwise a preview lists the same button on every look.
    result = run_session(make_profile(color_target("A", cooldown=60)), red, None, dry_run=True, duration=0.05)
    assert result.cycle_count > 1
    assert len(result.actions) == 1


def test_one_capture_serves_every_target_until_something_is_clicked(red, device):
    misses = [color_target(name, rgb=(0, 0, 255)) for name in "ABCDE"]
    run_session(make_profile(*misses), red, device, once=True)
    assert red.grabs == 1

    red.grabs = 0
    run_session(make_profile(color_target("hit"), *misses), red, device, once=True)
    assert red.grabs == 2


def test_dry_run_and_none_targets_do_not_force_a_new_capture(red, device):
    targets = [color_target(f"T{i}") for i in range(10)]
    run_session(make_profile(*targets), red, None, once=True, dry_run=True)
    assert red.grabs == 1

    red.grabs = 0
    quiet = [color_target(f"T{i}", type="none") for i in range(10)]
    run_session(make_profile(*quiet), red, device, once=True)
    assert red.grabs == 1


def test_a_transition_ends_the_cycle(red, device):
    profile = make_profile(
        color_target("A"),
        color_target("B"),
        states=[{"name": "one", "watch": ["A", "B"], "transitions": {"A": "two"}}, {"name": "two", "watch": ["B"]}],
    )
    result = run_session(profile, red, device, once=True)
    assert [action.button_name for action in result.actions] == ["A"]
    assert result.final_phase == "two"


def test_priority_target_restarts_the_cycle(red, device):
    first = {**color_target("A"), "priority": True}
    result = run_session(make_profile(first, color_target("B")), red, device, once=True)
    assert [action.button_name for action in result.actions] == ["A"]


def test_limits_reset_when_the_state_changes(red, device):
    profile = make_profile(
        color_target("A"),
        color_target("B"),
        states=[
            {"name": "one", "watch": ["A", "B"], "limits": {"A": 2}, "transitions": {"B": "two"}},
            {"name": "two", "watch": ["A"], "limits": {"A": 1}, "transitions": {"A": "end"}},
            {"name": "end", "watch": []},
        ],
    )
    log = Log()
    result = run_session(profile, red, device, observers=[log])
    assert result.stop_reason == "finished"
    assert log.events == ["A", "B", "one>two", "A", "two>end"]


@pytest.mark.parametrize(
    ("action", "calls"),
    [
        ({"type": "click"}, [("click", 10, 10, "left", 1)]),
        ({"type": "double_click"}, [("click", 10, 10, "left", 2)]),
        ({"type": "right_click"}, [("click", 10, 10, "right", 1)]),
        ({"type": "middle_click"}, [("click", 10, 10, "middle", 1)]),
        ({"type": "move"}, [("move", 10, 10)]),
        ({"type": "scroll", "amount": -3}, [("scroll", 10, 10, 0, -3)]),
        ({"type": "type", "text": "a ${MC_TEST}"}, [("click", 10, 10, "left", 1), ("write", "a secret")]),
        ({"type": "none"}, []),
        (
            {"type": "press", "keys": "ctrl+s"},
            [("key", "ctrl", "down"), ("key", "s", "down"), ("key", "s", "up"), ("key", "ctrl", "up")],
        ),
    ],
)
def test_actions(red, device, action, calls, monkeypatch):
    monkeypatch.setenv("MC_TEST", "secret")
    result = run_session(make_profile(color_target("A", **action)), red, device, once=True)
    assert device.calls == calls
    assert result.counts == {"A": 1}


def test_a_long_pause_can_be_interrupted(red, device):
    stop = Event()
    Timer(0.1, stop.set).start()
    result = run_session(make_profile(color_target("A"), poll_interval=60), red, device, stop=stop)
    assert result.stop_reason == "interrupted"
    assert result.ok
    assert result.elapsed < 5


def test_duration_cuts_a_long_pause_short(red, device):
    result = run_session(make_profile(color_target("A"), poll_interval=60), red, device, duration=0.1)
    assert result.stop_reason == "duration"
    assert result.elapsed < 5


class CornerInput(FakeInput):
    def click(self, *args, **kwargs):
        raise self.failsafe_error("PyAutoGUI fail-safe triggered from mouse moving to a corner ...")


class BrokenScreen:
    def grab(self):
        raise OSError("X connection lost")


def test_failsafe_and_errors_end_the_run_as_failures(red):
    result = run_session(make_profile(color_target("A")), red, CornerInput())
    assert (result.stop_reason, result.ok) == ("failsafe", False)
    assert result.counts == {}

    result = run_session(make_profile(color_target("A")), BrokenScreen(), FakeInput())
    assert (result.stop_reason, result.errors) == ("error", ["X connection lost"])


def test_missing_window_is_waited_for_then_reported(red, device, monkeypatch):
    monkeypatch.setattr("mousecoords.windows.list_windows", list)
    profile = make_profile(
        color_target("A"), app={"window": {"title": "App"}}, runtime={"scale_mode": "window", "poll_interval": 0.001}
    )
    log = Log()
    result = run_session(profile, red, device, duration=0.05, observers=[log])
    assert result.cycle_count > 1
    assert log.events == ["warning: No window title is 'App'. Waiting for it."]
    assert result.errors == ["No window title is 'App'."]


def test_text_regions_are_read_even_in_a_single_look(red, device, monkeypatch):
    monkeypatch.setattr(runtime, "read_text", lambda image: "Gold: 1,250")
    regions = [
        {"name": "gold", "rect": [0, 0, 20, 10], "ocr": {"mode": "number"}},
        {"name": "label", "rect": [0, 0, 20, 10]},
    ]
    result = run_session(make_profile(color_target("A"), regions=regions), red, device, once=True, ocr=True)
    assert result.ocr == {"gold": 1250.0, "label": "Gold: 1,250"}


def test_missing_ocr_warns_once_and_the_run_goes_on(red, device, monkeypatch):
    def unavailable(image):
        raise OcrUnavailable("no tesseract")

    monkeypatch.setattr(runtime, "read_text", unavailable)
    monkeypatch.setattr(runtime, "OCR_INTERVAL", 0)
    log = Log()
    profile = make_profile(color_target("A", cooldown=60), regions=[{"name": "r", "rect": [0, 0, 5, 5]}])
    result = run_session(profile, red, device, duration=0.05, ocr=True, observers=[log])
    assert result.ok
    assert log.events == ["A", "warning: no tesseract"]


def test_screen_changes_between_looks_are_seen(device):
    blue, red = (Image.new("RGB", (30, 30), color) for color in ((0, 0, 255), (255, 0, 0)))
    result = run_session(
        make_profile(
            color_target("A"), states=[{"name": "s", "watch": ["A"], "transitions": {"A": "end"}}, {"name": "end"}]
        ),
        StillScreen(blue, blue, red),
        device,
    )
    assert (result.stop_reason, result.cycle_count) == ("finished", 3)


def test_moving_the_window_keeps_the_profile_working(monkeypatch):
    from mousecoords.windows import WindowInfo

    desktop = DemoDesktop(position=(700, 500))
    monkeypatch.setattr("mousecoords.windows.list_windows", lambda: [WindowInfo("Demo", (700, 500, 420, 300))])
    monkeypatch.setattr(runtime, "title_at", lambda point: "Demo")
    profile = find_profile("desktop_demo")
    profile.scale_mode, profile.window.title = "window", "Demo"
    for target in profile.targets:
        for selector in target.selectors:
            if selector.point:
                selector.point = (selector.point[0] - 120, selector.point[1] - 120)
            selector.rect = None
    assert run_session(profile, desktop, desktop, duration=20).stop_reason == "finished"


def test_format_duration():
    assert [format_duration(s) for s in (5, 65, 3725)] == ["0m05s", "1m05s", "1h02m05s"]


OFF = "off by 255 (tolerance 3): rgb(255, 0, 0) at (10, 10), wanted rgb(0, 0, 255)"
FLOW = [{"name": "one", "watch": ["A"], "transitions": {"A": "end"}}, {"name": "end"}]


def test_running_out_of_time_before_the_end_is_a_failure(red, device):
    profile = make_profile(color_target("A", rgb=(0, 0, 255)), states=FLOW)
    result = run_session(profile, red, device, duration=0.02)
    assert result.errors == ["Time ran out in state 'one', before a final state.\n  A: " + OFF]
    assert run_session(profile, red, None, dry_run=True, duration=0.02).ok


def test_state_timeouts(red, device):
    missing = color_target("A", rgb=(0, 0, 255))
    stuck = make_profile(missing, states=[{**FLOW[0], "timeout": 0.02}, FLOW[1]])
    assert run_session(stuck, red, device).errors == ["State 'one' timed out after 0.02 seconds.\n  A: " + OFF]

    log = Log()
    way_out = make_profile(missing, states=[{**FLOW[0], "timeout": 0.02, "on_timeout": "end"}, FLOW[1]])
    result = run_session(way_out, red, device, observers=[log])
    assert (result.stop_reason, result.ok, log.events) == ("finished", True, ["one>end"])


def test_starting_in_a_later_state_and_dry_run_hint(red):
    log = Log()
    profile = make_profile(color_target("A"), states=[{"name": "zero", "watch": []}, *FLOW])
    run_session(profile, red, None, dry_run=True, once=True, state="one", observers=[log])
    assert log.events == ["A", "warning: A would lead to state end. Rehearse that with --state end."]


def test_a_spot_that_changed_during_a_slow_look_is_not_clicked(device, monkeypatch):
    monkeypatch.setattr(runtime, "SLOW_LOOK", 0)
    red, blue = Image.new("RGB", (30, 30), (255, 0, 0)), Image.new("RGB", (30, 30), (0, 0, 255))
    result = run_session(make_profile(color_target("A")), StillScreen(red, blue), device, once=True)
    assert result.counts == {}
    result = run_session(make_profile(color_target("A")), StillScreen(red), device, once=True)
    assert result.counts == {"A": 1}
