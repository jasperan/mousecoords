import random

import pytest
from PIL import Image, ImageDraw, ImageFont

from mousecoords import vision
from mousecoords.errors import CaptureError, OcrUnavailable
from mousecoords.screen import Frame, ImageScreen
from mousecoords.vision import find_text, match_template, parse_number, read_text

needs_opencv = pytest.mark.skipif(vision._opencv() is None, reason="OpenCV is not installed")


def button(label, fill, ink, size=(90, 34)):
    image = Image.new("RGB", size, fill)
    ImageDraw.Draw(image).text((size[0] // 2, size[1] // 2), label, ink, ImageFont.load_default(16), anchor="mm")
    return image


def screen_with(*placed, size=(640, 400), background=(245, 245, 245)):
    image = Image.new("RGB", size, background)
    for item, position in placed:
        image.paste(item, position)
    return Frame(image)


START = button("Start", (40, 160, 70), (255, 255, 255))


@pytest.fixture(params=["opencv", "pillow only"])
def matcher(request, monkeypatch):
    if request.param == "pillow only":
        monkeypatch.setattr(vision, "_opencv", lambda: None)
    elif vision._opencv() is None:
        pytest.skip("OpenCV is not installed")


@pytest.mark.parametrize("position", [(0, 0), (301, 207), (550, 366)])
def test_template_is_found_to_the_pixel(matcher, position):
    frame = screen_with((button("Stop", (200, 40, 40), (255, 255, 255)), (100, 100)), (START, position))
    match = match_template(frame, START)
    assert match.rect == (*position, 90, 34)
    assert match.score > 0.99


def test_search_area_limits_the_match_and_keeps_screen_coordinates(matcher):
    frame = screen_with((START, (20, 20)), (START, (400, 300)))
    assert match_template(frame, START, (350, 250, 200, 140)).rect[:2] == (400, 300)
    assert match_template(frame, START, (150, 0, 200, 140)).score < 0.8
    assert match_template(frame, START, (600, 380, 300, 300)) is None  # only 40x20 of it is on screen


def test_exact_search_does_not_match_across_rows_or_channels(monkeypatch):
    monkeypatch.setattr(vision, "_opencv", lambda: None)
    pattern = Image.new("RGB", (2, 1))
    pattern.putdata([(1, 2, 3), (4, 5, 6)])
    wrapped = Image.new("RGB", (3, 2), (9, 9, 9))
    wrapped.putpixel((2, 0), (1, 2, 3))
    wrapped.putpixel((0, 1), (4, 5, 6))
    shifted = Image.new("RGB", (3, 1))
    shifted.putdata([(0, 1, 2), (3, 4, 5), (6, 0, 0)])
    assert match_template(Frame(wrapped), pattern).score == 0
    assert match_template(Frame(shifted), pattern).score == 0


@needs_opencv
def test_greyed_out_button_does_not_match_the_enabled_one():
    disabled = button("Start", (150, 150, 150), (200, 200, 200))
    assert match_template(screen_with((disabled, (200, 200))), START).score < 0.8


@needs_opencv
def test_enabled_button_wins_over_its_greyed_out_twin():
    disabled = button("Start", (110, 110, 110), (190, 190, 190))
    frame = screen_with((disabled, (20, 20)), (START, (300, 300)), (disabled, (500, 20)))
    assert match_template(frame, START).rect[:2] == (300, 300)


@needs_opencv
def test_flat_template_only_matches_its_colour():
    # OpenCV's correlation calls a flat template a perfect match anywhere.
    red = Image.new("RGB", (40, 20), (220, 30, 30))
    assert match_template(screen_with(), red).score < 0.5
    match = match_template(screen_with((red, (111, 77))), red)
    assert (match.rect[:2], round(match.score, 2)) == ((111, 77), 1.0)


@needs_opencv
def test_colours_that_look_alike_in_grey_are_told_apart():
    pattern = Image.new("RGB", (40, 40), (200, 0, 0))
    ImageDraw.Draw(pattern).rectangle((10, 10, 30, 30), (0, 102, 0))  # the same grey value
    match = match_template(screen_with((pattern, (333, 111))), pattern)
    assert (match.rect[:2], round(match.score, 2)) == ((333, 111), 1.0)


@needs_opencv
def test_the_one_different_cell_in_a_grid_of_near_copies_is_found():
    rng = random.Random(4)
    cell = button("Slot", (70, 74, 82), (230, 230, 230), (40, 30))
    special = cell.copy()
    ImageDraw.Draw(special).ellipse((30, 3, 36, 9), (255, 210, 0))
    positions = [(x * 43, y * 33) for x in range(14) for y in range(12)]
    chosen = rng.choice(positions)
    frame = screen_with(*((special if place == chosen else cell, place) for place in positions))
    assert match_template(frame, special).rect[:2] == chosen


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("Dimensions: 123", 123),  # the "e" and "s" used to break the number
        ("1,234,567.5 gold", 1234567.5),
        ("1.5e308", 1.5e308),
        ("-3", -3),
        ("level .5", 0.5),
        ("12:30", 12),
        ("none here", None),
        ("", None),
        ("e", None),
    ],
)
def test_parse_number(text, number):
    assert parse_number(text) == number


@pytest.fixture
def tesseract():
    pytest.importorskip("pytesseract")
    try:
        read_text(Image.new("RGB", (60, 20), "white"))
    except OcrUnavailable:
        pytest.skip("tesseract is not installed")


def test_labels_are_found_on_any_background(tesseract):
    labels = {
        "Save file": ((37, 99, 235), (255, 255, 255)),
        "Delete": ((220, 38, 38), (255, 255, 255)),
        "Login": ((250, 204, 21), (34, 34, 34)),
        "Continue": ((255, 255, 255), (120, 120, 120)),
    }
    places = {label: (60, 40 + 80 * index) for index, label in enumerate(labels)}
    frame = screen_with(*((button(label, *labels[label], (140, 40)), places[label]) for label in labels))
    for label, (x, y) in places.items():
        match = find_text(frame, label)
        assert match.score > 0.9, label
        left, top, width, height = match.rect
        assert x < left and left + width < x + 140 and y < top and top + height < y + 40, label
    assert find_text(frame, "Quarantine").score < 0.7


def test_text_in_a_region_is_read(tesseract):
    assert parse_number(read_text(button("Gold 1,250", (20, 20, 24), (240, 240, 240), (160, 36)))) == 1250


def test_pixels_outside_the_screen_have_no_colour():
    frame = screen_with(size=(10, 10), background=(0, 0, 0))
    assert frame.pixel((9, 9)) == (0, 0, 0)
    for point in ((10, 0), (0, 10), (-1, 0)):
        assert frame.pixel(point) is None


def test_unreadable_images_are_reported(tmp_path):
    (tmp_path / "x.png").write_text("not an image")
    for name in ("x.png", "missing.png"):
        with pytest.raises(CaptureError, match=name):
            ImageScreen(tmp_path / name)
