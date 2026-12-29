"""A desktop made of the demo game: rendered by Pillow, clicked through a fake mouse."""

from __future__ import annotations

import pytest
from PIL import Image

from mousecoords.config import parse_profile
from mousecoords.demo import WINDOW_POSITION, WINDOW_SIZE, Game, button_at, render
from mousecoords.screen import Frame


class FakeInput:
    """Records what it is told to do."""

    failsafe = True

    class failsafe_error(Exception):
        pass

    def __init__(self):
        self.calls = []

    def position(self):
        return (0, 0)

    def move(self, x, y):
        self.calls.append(("move", x, y))

    def button(self, x, y, button, down):
        self.calls.append(("button", x, y, button, "down" if down else "up"))

    def click(self, x, y, button="left", clicks=1):
        self.calls.append(("click", x, y, button, clicks))

    def scroll(self, x, y, dx, dy):
        self.calls.append(("scroll", x, y, dx, dy))

    def check(self):
        pass

    def write(self, text):
        self.calls.append(("write", text))

    def key(self, name, down):
        self.calls.append(("key", name, "down" if down else "up"))


class DemoDesktop(FakeInput):
    """The demo game on a simulated screen that reacts to clicks."""

    def __init__(self, size=(1280, 1024), position=WINDOW_POSITION):
        super().__init__()
        self.game = Game()
        self.position_on_screen = position
        self.size = size
        self.grabs = 0

    def grab(self) -> Frame:
        self.grabs += 1
        image = Image.new("RGB", self.size, (72, 78, 88))
        image.paste(render(self.game), self.position_on_screen)
        return Frame(image)

    def click(self, x, y, button="left", clicks=1):
        super().click(x, y, button, clicks)
        x, y = x - self.position_on_screen[0], y - self.position_on_screen[1]
        if 0 <= x < WINDOW_SIZE[0] and 0 <= y < WINDOW_SIZE[1] and button_at(x, y):
            self.game.click(button_at(x, y))


class StillScreen:
    """A screen that never changes, or shows a list of images in turn."""

    def __init__(self, *images: Image.Image):
        self.frames = [Frame(image) for image in images]
        self.grabs = 0

    def grab(self) -> Frame:
        frame = self.frames[min(self.grabs, len(self.frames) - 1)]
        self.grabs += 1
        return frame


def color_target(name, point=(10, 10), rgb=(255, 0, 0), **action):
    return {
        "name": name,
        "selectors": [{"type": "color", "point": list(point), "rgb": list(rgb)}],
        "action": {"cooldown": 0, **action},
    }


def make_profile(*targets, states=(), poll_interval=0.001, **extra):
    return parse_profile(
        {
            "schema_version": 2,
            "name": "test",
            "runtime": {"poll_interval": poll_interval},
            "targets": list(targets),
            "states": list(states),
            **extra,
        }
    )


@pytest.fixture
def desktop():
    return DemoDesktop()


@pytest.fixture
def device():
    return FakeInput()


@pytest.fixture
def red():
    return StillScreen(Image.new("RGB", (100, 80), (255, 0, 0)))
