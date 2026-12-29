import pytest
from conftest import DemoDesktop, color_target, make_profile
from PIL import Image

from mousecoords.config import Window
from mousecoords.errors import WindowNotFound
from mousecoords.library import find_profile
from mousecoords.locator import Locator, Placement, place
from mousecoords.screen import Frame
from mousecoords.windows import WindowInfo, find_window


def dot(size, point, rgb=(255, 0, 0)):
    image = Image.new("RGB", size)
    image.putpixel(point, rgb)
    return Frame(image)


def locate(profile, frame, windows=None):
    return Locator(profile).locate_all(frame, place(profile, frame.size, windows))


def test_coordinates_follow_the_screen_size():
    profile = make_profile(color_target("T", (100, 50)), app={"base_resolution": [200, 100]})
    [detection] = locate(profile, dot((400, 300), (200, 150)))
    assert detection.found
    assert detection.point == (200, 150)


def test_coordinates_follow_the_window():
    profile = make_profile(
        color_target("T", (10, 20)),
        app={"window": {"title": "App"}},
        runtime={"scale_mode": "window"},
    )
    [detection] = locate(profile, dot((400, 300), (110, 220)), [WindowInfo("App", (100, 200, 50, 50))])
    assert (detection.found, detection.point) == (True, (110, 220))


def test_a_resized_window_scales_coordinates():
    profile = make_profile(
        color_target("T", (10, 20)),
        app={"window": {"title": "App"}, "base_resolution": [50, 50]},
        runtime={"scale_mode": "window"},
    )
    windows = [WindowInfo("App", (100, 200, 100, 100))]
    [detection] = locate(profile, dot((400, 300), (120, 240)), windows)
    assert detection.found
    assert place(profile, (400, 300), windows).to_profile((120, 240)) == (10, 20)


def test_templates_are_resized_with_the_screen(tmp_path):
    pytest.importorskip("cv2")
    desktop = DemoDesktop()
    small = desktop.grab().image
    small.crop((190, 282, 220, 312)).save(tmp_path / "plus.png")
    profile = make_profile(
        {"name": "T", "selectors": [{"type": "template", "path": str(tmp_path / "plus.png")}]},
        app={"base_resolution": list(small.size)},
    )
    large = Frame(small.resize((small.width * 3 // 2, small.height * 3 // 2), Image.Resampling.LANCZOS))
    [detection] = locate(profile, large)
    assert detection.found
    assert abs(detection.point[0] - 307) <= 2 and abs(detection.point[1] - 445) <= 2


def test_point_outside_the_screen_is_a_miss_with_a_reason():
    # Off-screen pixels read as black, which once counted as a match for black targets.
    [detection] = locate(make_profile(color_target("T", (500, 5), (0, 0, 0))), dot((100, 100), (0, 0)))
    assert not detection.found
    assert "outside the 100x100 screen" in detection.best.detail


def test_selectors_are_tried_in_order_and_misses_explained():
    target = {
        "name": "T",
        "selectors": [
            {"type": "color", "point": [1, 1], "rgb": [0, 0, 40], "tolerance": 39},
            {"type": "color", "point": [2, 2], "rgb": [0, 0, 5], "tolerance": 5},
            {"type": "color", "point": [3, 3], "rgb": [0, 0, 0]},
        ],
    }
    [detection] = locate(make_profile(target), dot((10, 10), (0, 0)))
    assert [attempt.found for attempt in detection.attempts] == [False, True]
    assert detection.point == (2, 2)
    assert detection.attempts[0].detail == "off by 40 (tolerance 39): rgb(0, 0, 0) at (1, 1), wanted rgb(0, 0, 40)"


def test_offset_moves_the_click_not_the_match(tmp_path):
    image = Image.new("RGB", (80, 60), (30, 30, 30))
    mark = Image.effect_noise((20, 10), 90).convert("RGB")
    image.paste(mark, (40, 20))
    mark.save(tmp_path / "mark.png")
    selector = {"type": "template", "path": str(tmp_path / "mark.png"), "offset": [-30, 5]}
    [detection] = locate(make_profile({"name": "T", "selectors": [selector]}), Frame(image))
    assert detection.best.bounds == (40, 20, 20, 10)
    assert detection.point == (20, 30)


def test_shipped_demo_profile_tells_usable_from_unusable():
    desktop, locator = DemoDesktop(), Locator(find_profile("desktop_demo"))

    def seen():
        return {d.target.name for d in locator.locate_all(desktop.grab(), Placement()) if d.found}

    assert seen() == {"Harvest"}
    desktop.game.energy = 5
    assert seen() == {"Harvest", "Boost"}
    desktop.game.boosts = 3
    assert seen() == {"Harvest", "Reset"}


@pytest.mark.parametrize(
    ("title", "rule", "found"),
    [
        ("My App", "exact", True),
        ("app", "exact", False),
        ("app", "contains", True),
        (r"^My \w+$", "regex", True),
        ("Z", "contains", False),
    ],
)
def test_window_titles(title, rule, found):
    windows = [WindowInfo("Other", (0, 0, 1, 1)), WindowInfo("My App", (1, 2, 3, 4))]
    if found:
        assert find_window(Window(title, rule), windows).rect == (1, 2, 3, 4)
    else:
        with pytest.raises(WindowNotFound, match=title):
            find_window(Window(title, rule), windows)
