"""Everything that shows a run: pictures, report, dashboard, bundle, overlay."""

import io
import json
import re
import stat
import sys
from html.parser import HTMLParser
from zipfile import ZipFile

import pytest
from conftest import DemoDesktop, FakeInput, color_target, make_profile
from PIL import Image

from mousecoords.annotate import FOUND, MISSING, annotate
from mousecoords.bundles import create_bundle, inspect_bundle
from mousecoords.errors import BundleError
from mousecoords.library import find_profile
from mousecoords.locator import Locator
from mousecoords.overlay import frame_windows
from mousecoords.report import Report
from mousecoords.runtime import run_session
from mousecoords.watcher import watch

EVIL = "<img src=x onerror=alert(1)>\x1b[2J"


def test_annotation_marks_hits_and_misses_and_leaves_the_frame_alone():
    frame = DemoDesktop().grab()
    before = frame.image.copy()
    image = annotate(frame, Locator(find_profile("desktop_demo")).locate_all(frame))
    colors = {color for _, color in image.getcolors(image.width * image.height)}
    assert {FOUND, MISSING} <= colors
    assert frame.image.tobytes() == before.tobytes()


def test_annotation_survives_targets_at_the_edges():
    profile = make_profile(
        *(color_target(f"T{x}{y}", (x, y)) for x in (0, 99) for y in (0, 79)), color_target("off", (500, 500))
    )
    from mousecoords.screen import Frame

    frame = Frame(Image.new("RGB", (100, 80)))
    assert annotate(frame, Locator(profile).locate_all(frame)).size == (100, 80)


class _Tags(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.images, self.text = [], ""
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.images.append(dict(attrs))

    def handle_data(self, data):
        self.text += data


def test_report_pictures_every_action_and_escapes_names(red):
    report = Report()
    profile = make_profile(
        color_target(EVIL), states=[{"name": EVIL, "watch": [EVIL], "transitions": {EVIL: "end"}}, {"name": "end"}]
    )
    result = run_session(profile, red, FakeInput(), observers=[report])
    page = _Tags(report.html())
    assert result.stop_reason == "finished"
    assert len(page.images) == 1
    assert page.images[0]["src"].startswith("data:image/png;base64,")
    assert "onerror=alert(1)" in page.text  # shown as text, not parsed as a tag
    assert "\x1b" not in page.text


def test_report_limits_pictures(red, monkeypatch):
    monkeypatch.setattr("mousecoords.report.MAX_PICTURES", 3)
    report = Report()
    result = run_session(make_profile(color_target("A")), red, FakeInput(), duration=0.1, observers=[report])
    page = _Tags(report.html())
    assert len(page.images) == 3
    assert f"{result.total - 3} later actions are not pictured" in page.text


def test_dashboard_shows_targets_and_reasons():
    pytest.importorskip("rich")
    from rich.console import Console

    from mousecoords.tui import Dashboard

    desktop, output = DemoDesktop(), io.StringIO()
    dashboard = Dashboard(Console(file=output, width=110, force_terminal=True, color_system=None))
    run_session(find_profile("desktop_demo"), desktop, desktop, once=True, observers=[dashboard])
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", output.getvalue())
    assert "click Harvest at (170, 300)" in text
    assert re.search(r"Reset\s+not seen\s+-\s+color  off by 157", text)


def test_dashboard_does_not_interpret_names():
    pytest.importorskip("rich")
    from rich.console import Console

    from mousecoords.tui import Dashboard

    output = io.StringIO()
    dashboard = Dashboard(Console(file=output, width=110, force_terminal=True, color_system=None))
    screen = DemoDesktop()
    run_session(
        make_profile(color_target("[bold]x[/nope]\x1b]0;t\x07")), screen, screen, once=True, observers=[dashboard]
    )
    assert "[bold]x[/nope]" in output.getvalue()
    assert "\x1b]0;" not in output.getvalue()


def test_bundle_contents_and_permissions(tmp_path):
    desktop, report = DemoDesktop(), Report()
    profile = find_profile("desktop_demo")
    result = run_session(profile, desktop, desktop, once=True, observers=[report])
    first = create_bundle(tmp_path, profile, result, desktop, report)
    second = create_bundle(tmp_path, profile, result, desktop, report)
    assert first != second  # two runs in the same second

    info = inspect_bundle(first)
    assert info["manifest"]["profile"] == "desktop_demo"
    assert set(info["files"]) == {
        "actions.json",
        "doctor.json",
        "manifest.json",
        "profile.yaml",
        "report.html",
        "screenshots/annotated.png",
        "screenshots/screen.png",
        "stats.json",
        "summary.json",
    }
    with ZipFile(first) as archive:
        assert json.loads(archive.read("actions.json"))[0]["button_name"] == "Harvest"
    if sys.platform != "win32":
        assert stat.S_IMODE(first.stat().st_mode) == 0o600


def test_broken_bundles_are_explained(tmp_path):
    (tmp_path / "text.zip").write_text("hello")
    with ZipFile(tmp_path / "empty.zip", "w") as archive:
        archive.writestr("a.txt", "a")
    with ZipFile(tmp_path / "huge.zip", "w", compression=8) as archive:
        archive.writestr("manifest.json", b" " * (9 * 1024 * 1024))
    for name, expected in (
        ("text.zip", "not a readable"),
        ("empty.zip", "no manifest"),
        ("huge.zip", "limit"),
        ("no.zip", "No such file"),
    ):
        with pytest.raises(BundleError, match=expected):
            inspect_bundle(tmp_path / name)


def test_overlay_never_covers_a_target():
    marks = [{"label": f"button {n}", "status": "found", "rect": (100, 100 + 30 * n, 80, 20)} for n in range(4)]
    windows = frame_windows(marks, lambda text: (60, 18))
    assert len([key for key in windows if not key.endswith("/label")]) == 16
    for x, y, width, height in windows.values():
        for mark in marks:
            left, top, wide, high = mark["rect"]
            apart = x >= left + wide or left >= x + width or y >= top + high or top >= y + height
            assert apart, (mark, (x, y, width, height))


def test_watch_reports_each_change_once():
    from conftest import StillScreen

    dark, similar, light = (Image.new("RGB", (10, 10), (v, v, v)) for v in (0, 4, 200))
    screen = StillScreen(dark, similar, light, light, dark)
    changes = list(watch(screen, (2, 2, 4, 4), interval=0.001, duration=0.1))
    assert [(change.before, change.after) for change in changes] == [((0,) * 3, (200,) * 3), ((200,) * 3, (0,) * 3)]
    assert changes[0].delta == pytest.approx(346.4)
