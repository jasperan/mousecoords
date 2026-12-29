import pytest

from mousecoords.config import parse_profile
from mousecoords.validation import validate_profile


def codes(data, level="error"):
    data = {"schema_version": 2, "name": "x", **data}
    return [issue.code for issue in validate_profile(parse_profile(data)).issues if issue.level == level]


def selector(**fields):
    return {"targets": [{"name": "T", "selectors": [fields]}]}


def action(**fields):
    good = {"type": "color", "point": [1, 1], "rgb": [1, 1, 1]}
    return {"targets": [{"name": "T", "selectors": [good], "action": fields}]}


def states(*items):
    return {**action(), "states": list(items)}


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (selector(type="colour"), "invalid_selector"),
        (selector(type="color", point=[1], rgb=[1, 1, 1]), "invalid_button_coordinates"),
        (selector(type="color", point=[1, 1.5], rgb=[1, 1, 1]), "invalid_button_coordinates"),
        (selector(type="color", point=[1, 1], rgb=[1, 1, 256]), "invalid_button_color"),
        (selector(type="color", point=[1, 1]), "invalid_button_color"),
        (selector(type="template"), "missing_template"),
        (selector(type="template", path="nope.png"), "missing_template"),
        (selector(type="text", text=" "), "missing_text"),
        (selector(type="text", text="a", confidence=1.2), "invalid_confidence"),
        (selector(type="text", text="a", rect=[0, 0, 0, 5]), "invalid_rect"),
        (selector(type="text", text="a", offset=[1]), "invalid_offset"),
        ({"targets": [{"name": "T"}]}, "missing_selector"),
        (action(type="clikc"), "invalid_action"),
        (action(cooldown=-1), "invalid_button_cooldown"),
        (action(type="press"), "invalid_keys"),
        (action(type="type"), "invalid_text"),
        (action(type="type", text="${MC_NOT_SET}"), "invalid_text"),
        (action(type="scroll"), "invalid_amount"),
        (selector(type="text", text="a", index=0), "invalid_index"),
        (selector(type="template", path=__file__), "unreadable_template"),
        (states({"name": "s", "watch": ["T"], "timeout": 0}), "invalid_timeout"),
        (states({"name": "s", "watch": ["T"], "timeout": 1, "on_timeout": "x"}), "unknown_transition_state"),
        (action(type="press", keys="ctrl+banana"), "invalid_keys"),
        ({"runtime": {"poll_interval": 0}}, "invalid_poll_interval"),
        ({"runtime": {"color_tolerance": True}}, "invalid_color_tolerance"),
        ({"runtime": {"scale_mode": "zoom"}}, "invalid_scale_mode"),
        ({"runtime": {"scale_mode": "screen"}}, "missing_resolution"),
        ({"runtime": {"scale_mode": "window"}}, "missing_window_title"),
        ({"app": {"base_resolution": [0, 5]}}, "invalid_resolution"),
        ({"app": {"window": {"title": "(", "title_match": "regex"}}}, "invalid_window_title"),
        ({"regions": [{"name": "r", "rect": [1, 2, 3]}]}, "invalid_ocr_region"),
        ({"regions": [{"name": "r", "rect": [1, 2, 3, 4], "ocr": {"mode": "x"}}]}, "invalid_ocr_mode"),
        ({"assets": {"reference": "nope.png"}}, "missing_reference"),
        (states({"name": "s", "watch": ["U"]}), "unknown_monitor_button"),
        (states({"name": "s", "watch": ["T"], "transitions": {"T": "gone"}}), "unknown_transition_state"),
        (states({"name": "s", "watch": ["T"], "transitions": {"U": "s"}}), "unknown_transition_trigger"),
        (states({"name": "s", "watch": ["T"], "limits": {"T": -1}}), "invalid_max_action_limit"),
        (states({"name": "s", "watch": ["T"]}, {"name": "s", "watch": ["T"]}), "duplicate_state"),
    ],
)
def test_each_mistake_is_reported_once(data, code):
    assert codes(data) == [code]


def test_duplicate_targets():
    target = action()["targets"][0]
    assert codes({"targets": [target, target]}) == ["duplicate_button"]


def test_transition_that_can_never_happen_is_a_warning():
    data = states({"name": "s", "watch": [], "transitions": {"T": "s"}})
    assert codes(data) == []
    assert codes(data, "warning") == ["unreachable_transition"]


def test_settings_without_effect_are_warnings():
    assert codes({**action(), "runtime": {"dry_run_safe": True}}, "warning") == ["ignored_key"]
