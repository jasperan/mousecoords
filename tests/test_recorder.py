import json
import os
import stat
from types import SimpleNamespace

import pytest
from conftest import FakeInput, StillScreen
from PIL import Image

from mousecoords.errors import MacroError
from mousecoords.recorder import Event, Macro, Player, Recorder

BLACK = StillScreen(Image.new("RGB", (20, 20)))


def play(events, device=None, screen=BLACK, **options):
    device = device or FakeInput()
    player = Player(device, screen)
    player.play(Macro([Event(**{"timestamp": 0, **event}) for event in events]), **options)
    return device.calls, player


def named(name):
    return SimpleNamespace(name=name)


def char(value):
    return SimpleNamespace(char=value)


def test_a_drag_with_the_right_button_is_replayed_as_one():
    calls, _ = play(
        [
            {"type": "mouse_click", "x": 1, "y": 2, "button": "right", "pressed": True},
            {"type": "mouse_move", "x": 5, "y": 5},
            {"type": "mouse_click", "x": 8, "y": 9, "button": "right", "pressed": False},
        ]
    )
    assert calls == [("button", 1, 2, "right", "down"), ("move", 5, 5), ("button", 8, 9, "right", "up")]


def test_key_combinations_stay_held_and_use_playback_names():
    calls, _ = play(
        [
            {"type": "key_press", "key": "ctrl_l"},
            {"type": "key_press", "key": "page_up"},
            {"type": "key_release", "key": "page_up"},
            {"type": "key_release", "key": "ctrl_l"},
        ]
    )
    assert calls == [
        ("key", "ctrlleft", "down"),
        ("key", "pageup", "down"),
        ("key", "pageup", "up"),
        ("key", "ctrlleft", "up"),
    ]


def test_presses_without_a_release_are_taps():
    calls, _ = play(
        [
            {"type": "mouse_click", "x": 1, "y": 2},
            {"type": "key_press", "key": "a"},
            {"type": "mouse_click", "x": 3, "y": 4, "pressed": True},
            {"type": "mouse_click", "x": 3, "y": 4, "pressed": False},
        ]
    )
    assert calls == [
        ("click", 1, 2, "left", 1),
        ("key", "a", "down"),
        ("key", "a", "up"),
        ("button", 3, 4, "left", "down"),
        ("button", 3, 4, "left", "up"),
    ]


def test_nothing_stays_held_when_playback_fails():
    class Corner(FakeInput):
        def move(self, x, y):
            raise self.failsafe_error

    device = Corner()
    with pytest.raises(Corner.failsafe_error):
        play(
            [
                {"type": "key_press", "key": "shift"},
                {"type": "mouse_click", "x": 1, "y": 2, "pressed": True},
                {"type": "mouse_move", "x": 0, "y": 0},
                {"type": "mouse_click", "x": 1, "y": 2, "pressed": False},
                {"type": "key_release", "key": "shift"},
            ],
            device,
        )
    assert device.calls[-2:] == [("button", 1, 2, "left", "up"), ("key", "shift", "up")]


def test_unplayable_keys_are_reported_not_hidden():
    class NoKeys(FakeInput):
        def key(self, name, down):
            raise ValueError(f"key '{name}' cannot be pressed")

    calls, player = play(
        [{"type": "key_press", "key": "launch_mail"}, {"type": "mouse_click", "x": 1, "y": 1}], NoKeys()
    )
    assert player.skipped_keys == {"launch_mail": "key 'launch_mail' cannot be pressed"}
    assert calls == [("click", 1, 1, "left", 1)]


def test_repeat_and_speed():
    events = [
        {"type": "mouse_move", "x": 1, "y": 1, "timestamp": 0.0},
        {"type": "mouse_move", "x": 2, "y": 2, "timestamp": 50.0},
    ]
    calls, _ = play(events, speed=5000, repeat=3)
    assert len(calls) == 6
    with pytest.raises(MacroError):
        play(events, speed=0)


def test_condition_waits_for_the_colour_and_gives_up():
    black, white = Image.new("RGB", (20, 20)), Image.new("RGB", (20, 20), "white")
    wait = {"type": "condition", "x": 3, "y": 3, "check_color": [255, 255, 255]}
    calls, _ = play([wait, {"type": "mouse_move", "x": 1, "y": 1}], screen=StillScreen(black, black, white))
    assert calls == [("move", 1, 1)]

    device = FakeInput()
    with pytest.raises(MacroError, match=r"pixel \(3, 3\) was rgb\(0, 0, 0\)"):
        play([{**wait, "timeout": 0}, {"type": "mouse_move", "x": 1, "y": 1}], device)
    assert device.calls == []


def test_recording_ignores_what_started_before_it():
    recorder = Recorder()
    recorder.on_release(named("enter"))
    recorder.on_press(char("a"))
    recorder.on_release(char("a"))
    recorder.on_click(5, 6, named("middle"), True)
    recorder.on_click(5, 6, named("middle"), False)
    assert recorder.on_press(named("esc")) is False
    assert recorder.done.is_set()
    assert [(event.type, event.key or event.button) for event in recorder.events] == [
        ("key_press", "a"),
        ("key_release", "a"),
        ("mouse_click", "middle"),
        ("mouse_click", "middle"),
    ]


def test_shift_released_before_the_letter_keeps_the_pair():
    recorder = Recorder()
    for step in (recorder.on_press, recorder.on_release):
        step(named("shift"))
        step(char("W" if step == recorder.on_press else "w"))
    assert [event.key for event in recorder.events] == ["shift", "W", "shift", "W"]


def test_control_characters_become_letters():
    recorder = Recorder()
    recorder.on_press(char("\x03"))
    assert recorder.events[0].key == "c"


def test_macro_files_round_trip(tmp_path):
    macro = Macro([Event("mouse_click", 0.5, x=1, y=2, button="left", pressed=True), Event("key_press", 1.25, key="é")])
    path = macro.save(tmp_path / "new" / "m.json")
    assert os.name == "nt" or stat.S_IMODE(path.stat().st_mode) == 0o600  # it may hold a password
    assert Macro.load(path) == macro
    assert json.loads(path.read_text(encoding="utf-8"))["duration"] == 1.25


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("{", "not valid JSON"),
        ("[]", "no 'events' list"),
        ('{"events": [{"type": "jump", "timestamp": 0}]}', "event 0: unknown type 'jump'"),
        ('{"events": [{"type": "mouse_move", "timestamp": 0, "x": 1}]}', "event 0: mouse_move needs 'y'"),
        ('{"events": [{"type": "mouse_move", "timestamp": 0, "x": "a", "y": 1}]}', "'x' must be a whole number"),
        (
            '{"events": [{"type": "mouse_click", "timestamp": 0, "x": 1, "y": 1, "button": "b8"}]}',
            "left, middle or right",
        ),
        ('{"events": [{"type": "wait", "timestamp": NaN}]}', "'timestamp' must be a number"),
        ('{"events": [{"type": "condition", "timestamp": 0, "x": 1, "y": 1, "check_color": [1, 2]}]}', "three numbers"),
        ('{"events": [{"type": "wait"}]}', "'timestamp' must be a number"),
        ('{"events": [{"type": "wait", "timestamp": 0, "z": 1}]}', "unknown key 'z'"),
    ],
)
def test_broken_macros_are_explained(tmp_path, content, expected):
    path = tmp_path / "m.json"
    path.write_text(content)
    with pytest.raises(MacroError) as error:
        Macro.load(path)
    assert expected in str(error.value)
