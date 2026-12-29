"""The command line without a desktop: everything here works from saved screenshots."""

import json
from importlib.resources import files
from pathlib import Path

import pytest
from conftest import DemoDesktop
from PIL import Image

from mousecoords import cli
from mousecoords.cli import main

REFERENCE = str(files("mousecoords") / "profiles/desktop_demo/assets/reference/screen.png")


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MOUSECOORDS_PROFILES", raising=False)
    monkeypatch.setattr(cli, "_screen_size", lambda: (1600, 900))
    return tmp_path


@pytest.fixture
def run_json(capsys):
    def run(*arguments, code=0):
        capsys.readouterr()  # drop what earlier commands printed
        assert main([*arguments, "--json"]) == code
        return json.loads(capsys.readouterr().out)

    return run


def test_reference_screenshot_matches_the_game():
    desktop = DemoDesktop()
    desktop.game.energy = 5
    with Image.open(REFERENCE) as reference:
        assert reference.convert("RGB").tobytes() == desktop.grab().image.tobytes(), (
            "regenerate the reference screenshot"
        )


def test_inspect_a_saved_screenshot(run_json, workspace):
    payload = run_json("profile", "inspect", "desktop_demo", "--image", REFERENCE, "--annotate", "out/seen.png")
    assert (payload["detected_count"], payload["button_count"], payload["ok"]) == (2, 3, False)
    harvest, boost, reset = payload["buttons"]
    assert harvest["click_point"] == {"x": 170, "y": 300}
    assert (harvest["detected"], harvest["actual_color"], harvest["tolerance"]) == (True, [220, 70, 70], 8)
    assert (boost["detector"], boost["match_bounds"]["x"]) == ("template", 310)
    assert not reset["detected"]
    assert Image.open(workspace / "out/seen.png").size == (1280, 1024)


def test_inspect_exit_codes():
    assert main(["profile", "inspect", "desktop_demo", "--reference"]) == 0
    assert main(["profile", "inspect", "desktop_demo", "--reference", "--require-all"]) == 1


def test_inspect_explains_misses(capsys):
    main(["profile", "inspect", "desktop_demo", "--reference"])
    output = capsys.readouterr().out
    assert "2 of 3 targets found" in output
    assert "off by 157 (tolerance 8): rgb(51, 55, 63) at (420, 300), wanted rgb(70, 120, 220)" in output


def test_validate(run_json, workspace):
    assert run_json("profile", "validate", "desktop_demo")["ok"]
    (workspace / "bad.yaml").write_text("name: bad\nbuttons:\n- {name: A, x: 1, y: 1, color: [0, 0, 999]}\n")
    [issue] = run_json("profile", "validate", "bad.yaml", code=1)["issues"]
    assert issue["code"] == "invalid_button_color"
    [issue] = run_json("profile", "validate", "nope", code=1)["issues"]
    assert issue["code"] == "profile_load_failed"


def test_a_broken_profile_never_runs(workspace, capsys):
    (workspace / "bad.yaml").write_text("name: bad\nbuttons:\n- {name: A, template: gone.png}\n")
    assert main(["run", "-p", "bad.yaml", "--once"]) == 1
    assert "references missing template 'gone.png'" in capsys.readouterr().err


def test_create_edit_inspect(workspace, run_json, capsys):
    assert main(["profile", "create", "my_game"]) == 0
    assert run_json("profile", "validate", "my_game")["issues"] == []
    assert "base_resolution: [1600, 900]" in (workspace / "profiles/my_game/profile.yaml").read_text()

    path = workspace / "profiles/my_game/profile.yaml"
    path.write_text(path.read_text() + "# my work\n")
    assert main(["profile", "create", "my_game"]) == 1
    assert "already exists" in capsys.readouterr().err
    assert path.read_text().endswith("# my work\n")


def test_authoring_a_pack_from_a_screenshot(workspace, run_json, capsys):
    assert main(["profile", "create", "mine"]) == 0
    assert main(["profile", "inspect", "mine", "--reference"]) == 1  # none yet
    capsys.readouterr()
    assert main(["capture", "-p", "mine", "-n", "bolt", "--image", REFERENCE, "--region", "310,276,40,44"]) == 0
    path = workspace / "profiles/mine/profile.yaml"
    path.write_text("schema_version: 2\nname: mine\ntargets:\n" + capsys.readouterr().out)
    Image.open(REFERENCE).save(workspace / "profiles/mine/assets/reference/screen.png")
    payload = run_json("profile", "inspect", "mine", "--reference")
    assert payload["ok"]
    assert payload["buttons"][0]["template"] == "assets/templates/bolt.png"


@pytest.mark.parametrize("name", ["../escape", "a/b", ".."])
def test_create_stays_in_the_profiles_directory(name):
    assert main(["profile", "create", name]) == 1


def test_copied_profile_brings_its_images(workspace, run_json):
    assert main(["studio", "new", "--output", "copy", "--from-profile", "desktop_demo"]) == 0
    assert (workspace / "copy/assets/templates/boost.png").is_file()
    payload = run_json("profile", "inspect", "copy", "--reference")
    assert payload["detected_count"] == 2
    assert Path(payload["buttons"][1]["resolved_template"]) == Path("copy/assets/templates/boost.png")


def test_starter_quotes_awkward_names(run_json):
    assert main(["studio", "new", "--output", "on"]) == 0
    assert run_json("profile", "validate", "on")["profile_name"] == "on"


def test_capture_from_an_image_is_found_again(workspace, capsys, run_json):
    assert main(["capture", "-n", "bolt", "--image", REFERENCE, "--region", "310,276,40,44"]) == 0
    snippet = capsys.readouterr().out
    (workspace / "p.yaml").write_text(f"schema_version: 2\nname: p\ntargets:\n{snippet}")
    [button] = run_json("profile", "inspect", "p.yaml", "--image", REFERENCE)["buttons"]
    assert (button["detected"], button["click_point"]) == (True, {"x": 330, "y": 298})
    assert main(["capture", "-n", "bolt", "--image", REFERENCE, "--region", "0,0,5,5"]) == 1


@pytest.mark.parametrize(
    "arguments",
    [
        ["capture", "--image", REFERENCE],
        ["capture", "--image", REFERENCE, "--region", "1270,0,40,40"],
        ["capture", "--image", "none.png", "--region", "0,0,4,4"],
        ["watch"],
        ["play", "none.json"],
        ["bundle", "inspect", "none.zip"],
        ["profile", "show", "none"],
        ["profile", "create"],
        ["run", "--dry-run"],
        ["profile", "inspect"],
        ["run", "-p", "desktop_demo", "--dry-run", "--state", "nope"],
        ["run", "-p", "desktop_demo", "--dry-run", "--report", REFERENCE + "/r.html"],
        ["capture", "--image", REFERENCE, "--region", "0,0,4,4", "-n", "../escape"],
        ["profile", "inspect", "desktop_demo", "--image", "none.png"],
        ["profile", "inspect", "desktop_demo", "--reference", "--annotate", "x.nope"],
    ],
)
def test_user_mistakes_are_one_line(arguments, capsys):
    assert main(arguments) == 1
    error = capsys.readouterr().err
    assert error.startswith("error: ")
    assert "Traceback" not in error


@pytest.mark.parametrize(
    "arguments",
    [
        ["run", "--duration", "0"],
        ["run", "--duration", "abc"],
        ["play", "x.json", "--speed", "-1"],
        ["play", "x.json", "--repeat", "0"],
        ["capture", "--region", "1,2,3"],
        ["capture", "--region", "1,2,0,3"],
        ["profile", "inspect", "--confidence", "1.5"],
        ["nonsense"],
    ],
)
def test_bad_arguments_are_usage_errors(arguments):
    with pytest.raises(SystemExit) as exit_:
        main(arguments)
    assert exit_.value.code == 2


def test_play_dry_run(workspace, capsys):
    (workspace / "m.json").write_text(
        '{"events": [{"type": "mouse_click", "timestamp": 3, "x": 1, "y": 2, "button": "right"}]}'
    )
    assert main(["play", "m.json", "--dry-run", "--speed", "2"]) == 0
    assert capsys.readouterr().out == "   1.500s  right button down at (1, 2)\n"


def test_profile_text_cannot_drive_the_terminal(workspace, capsys):
    (workspace / "evil.yaml").write_text(
        'name: "a\\e[2Jb"\nbuttons:\n- {name: "x\\e]0;y\\a", x: 1, y: 1, color: [1, 1, 1]}\n'
    )
    main(["profile", "validate", "evil.yaml"])
    main(["profile", "inspect", "evil.yaml", "--image", REFERENCE])
    main(["profile", "show", "evil.yaml"])
    assert "\x1b" not in capsys.readouterr().out


def test_every_command_has_help(capsys):
    commands = [
        "run",
        "automate",
        "profile",
        "studio",
        "coords",
        "capture",
        "ocr",
        "watch",
        "windows",
        "record",
        "play",
        "demo",
        "doctor",
        "bundle",
    ]
    for command in commands:
        with pytest.raises(SystemExit) as exit_:
            main([command, "--help"])
        assert exit_.value.code == 0
    assert main([]) == 0
    overview = capsys.readouterr().out
    assert all(f"\n    {command} " in overview for command in commands)


def test_the_python_interface():
    import mousecoords

    seen = mousecoords.look(mousecoords.load("desktop_demo"), REFERENCE)
    assert [name for name, detection in seen.items() if detection.found] == ["Harvest", "Boost"]
    assert seen["Harvest"].point == (170, 300)
