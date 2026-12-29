import pytest

from mousecoords.config import load_profile, parse_profile, save_profile
from mousecoords.errors import ProfileError

ORIGINAL = """
name: old
game: Old Game
resolution: [3840, 2160]
poll_interval: 0.25
color_tolerance: 5
buttons:
  - {name: A, x: 10, y: 20, color: [1, 2, 3], cooldown: 2.0, priority: true}
  - {name: B, template: b.png}
states:
  - name: one
    monitor_buttons: [A, B]
    transitions: {A: two}
    max_actions: {B: 3}
  - name: two
ocr_regions:
  gold: [1, 2, 30, 40]
"""


def test_original_format_loads_into_targets(tmp_path):
    path = tmp_path / "old.yaml"
    path.write_text(ORIGINAL)
    profile = load_profile(path)

    first, second = profile.targets
    assert (first.selectors[0].point, first.selectors[0].rgb, first.action.cooldown) == ((10, 20), (1, 2, 3), 2.0)
    assert first.priority
    assert (second.selectors[0].type, second.selectors[0].path) == ("template", "b.png")
    assert profile.scale_mode == "screen"
    assert profile.states[0].watch == ["A", "B"]
    assert profile.states[0].limits == {"B": 3}
    assert profile.states[1].final
    assert (profile.regions[0].name, profile.regions[0].mode) == ("gold", "number")


def test_original_format_without_resolution_is_not_scaled():
    # Coordinates came straight from the user's screen; assuming 1920x1080 would move them.
    assert parse_profile({"name": "x", "buttons": []}).scale_mode == "none"


def test_saving_the_original_format_keeps_its_meaning(tmp_path):
    source = tmp_path / "old.yaml"
    source.write_text(ORIGINAL)
    before = load_profile(source)
    after = load_profile(save_profile(before, tmp_path / "new.yaml"))
    before.path = after.path = None
    assert after == before


def test_v2_round_trip_keeps_every_field(tmp_path):
    data = {
        "schema_version": 2,
        "kind": "desktop",
        "name": "full",
        "game": "Title",
        "app": {"window": {"title": "Calc", "title_match": "contains"}, "base_resolution": [800, 600]},
        "runtime": {"poll_interval": 0.2, "color_tolerance": 7, "scale_mode": "window", "park_pointer": True},
        "targets": [
            {
                "name": "T",
                "selectors": [
                    {"type": "template", "path": "t.png", "confidence": 0.9, "rect": [1, 2, 3, 4], "offset": [5, -6]},
                    {"type": "color", "point": [1, 2], "rgb": [3, 4, 5], "tolerance": 9},
                    {"type": "text", "text": "Save file", "index": 2},
                ],
                "action": {"type": "press", "cooldown": 0.5, "keys": "ctrl+s", "text": "a", "amount": 2},
                "priority": True,
            }
        ],
        "states": [
            {
                "name": "s",
                "watch": ["T"],
                "transitions": {"T": "s"},
                "limits": {"T": 2},
                "timeout": 5,
                "on_timeout": "s",
            }
        ],
        "regions": [{"name": "r", "rect": [1, 2, 3, 4], "ocr": {"mode": "number"}}],
        "assets": {"reference": "ref.png"},
    }
    first = parse_profile(data)
    second = load_profile(save_profile(first, tmp_path / "p.yaml"))
    second.path = None
    assert second == first


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("hello", "found text"),
        ("", "found an empty file"),
        ("- a", "found a list"),
        ("game: x", "missing required key 'name'"),
        ("name: [unclosed", "Not valid YAML at line"),
        ("{name: x, schema_version: 9}", "schema_version 9 is not supported"),
        ("{name: x, buttons: {}}", "buttons must be a list, got a mapping"),
        (
            "name: x\nbuttons:\n- {name: A, x: 1, y: 1, colour: [0, 0, 0]}",
            "buttons[0]: unknown key 'colour'. Did you mean 'color'?",
        ),
        ("name: x\nbuttons:\n- {name: A, x: 1}", "buttons[0]: missing required key 'y'"),
        ("name: x\nstates: [{name: s, watch: A}]", "states[0].watch must be a list, got text"),
        (
            "{schema_version: 2, name: x, targets: [{name: T, selectors: [{path: a}]}]}",
            "targets[0].selectors[0]: missing required key 'type'",
        ),
        ("{name: x, states: [{name: s, watch: [[a]]}]}", "take names"),
        ("{schema_version: 2, name: x, assets: {reference: 5}}", "assets.reference must be text, got a number"),
        ("{schema_version: 2, name: x, app: {window: {title: 5}}}", "app.window.title must be text"),
        ("{schema_version: 2, name: x, runtime: {pol_interval: 1}}", "Did you mean 'poll_interval'?"),
    ],
)
def test_broken_files_say_where_and_why(tmp_path, content, expected):
    path = tmp_path / "p.yaml"
    path.write_text(content)
    with pytest.raises(ProfileError) as error:
        load_profile(path)
    assert expected in str(error.value)


def test_assets_resolve_next_to_the_profile_first(tmp_path, monkeypatch):
    pack, elsewhere = tmp_path / "pack", tmp_path / "cwd"
    for directory in (pack, elsewhere):
        directory.mkdir()
        (directory / "both.png").touch()
    (elsewhere / "only.png").touch()
    (pack / "profile.yaml").write_text("name: p")
    monkeypatch.chdir(elsewhere)

    profile = load_profile(pack)
    assert profile.resolve_asset("both.png") == pack / "both.png"
    assert profile.resolve_asset("only.png") == elsewhere / "only.png"
    assert profile.resolve_asset("none.png") is None
