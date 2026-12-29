"""Make the pictures in the README from a real run on a virtual display.

    uv run --with pyte python docs/media/record.py

Needs Linux with Xvfb, ffmpeg, Chrome and the DejaVu fonts. The demo profile runs with longer
cooldowns than it ships with, so that the clicks can be followed by eye.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from threading import Event, Thread

from PIL import Image, ImageDraw
from terminal import capture, draw

OUTPUT = Path(__file__).parent
DISPLAY = ":93"
WINDOW = (120, 120, 540, 420)
COLUMNS, ROWS, FPS = 74, 23, 12
MOUSECOORDS = [sys.executable, "-m", "mousecoords"]


def slow_pack(directory: Path) -> Path:
    pack = directory / "desktop_demo"
    subprocess.run([*MOUSECOORDS, "demo", "pack", "--output", pack, "--name", "desktop_demo"], check=True)
    profile = pack / "profile.yaml"
    text = profile.read_text().replace("cooldown: 0.15", "cooldown: 0.38").replace("cooldown: 0.3}", "cooldown: 0.7}")
    profile.write_text(text)
    return pack


def film(frames: list, stop: Event) -> None:
    """Grab the desktop and the pointer until told to stop."""
    from PIL import ImageGrab

    from mousecoords.inputs import LiveInput

    pointer = LiveInput(failsafe=False)
    while not stop.is_set():
        frames.append((time.time(), ImageGrab.grab(), pointer.position()))
        time.sleep(1 / FPS / 2)


def with_pointer(image: Image.Image, position: tuple[int, int]) -> Image.Image:
    x, y = position
    arrow = [(0, 0), (0, 17), (4, 13), (7, 20), (10, 19), (7, 12), (12, 12)]
    image = image.copy()
    ImageDraw.Draw(image).polygon([(x + dx, y + dy) for dx, dy in arrow], "white", "black", 1)
    return image


def at(frames: list, moment: float):
    """The last frame at or before a moment."""
    return next((frame for frame in reversed(frames) if frame[0] <= moment), frames[0])


def stills() -> None:
    """The annotated reference screenshot and the top of a run report."""
    with tempfile.TemporaryDirectory() as directory:
        annotated, report = Path(directory, "seen.png"), Path(directory, "run.html")
        inspect = ["profile", "inspect", "desktop_demo", "--reference", "--ocr", "--annotate", annotated]
        subprocess.run([*MOUSECOORDS, *inspect], check=True)
        image = Image.open(annotated).crop(WINDOW)
        image.save(OUTPUT / "inspect.png", optimize=True)
        subprocess.run([*MOUSECOORDS, "demo", "smoke", "--report", report], check=True)
        chrome = ["google-chrome", "--headless=new", "--no-sandbox", "--force-device-scale-factor=2"]
        shot = [f"--screenshot={OUTPUT / 'report.png'}", "--window-size=820,700", "--hide-scrollbars"]
        subprocess.run([*chrome, *shot, f"file://{report}"], check=True, stderr=subprocess.DEVNULL)


def main() -> None:
    server = subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0", "660x540x24"], stderr=subprocess.DEVNULL)
    os.environ["DISPLAY"] = DISPLAY
    time.sleep(1)
    with tempfile.TemporaryDirectory() as directory:
        workspace = Path(directory)
        (workspace / "profiles").mkdir()
        slow_pack(workspace / "profiles")
        game = subprocess.Popen([*MOUSECOORDS, "demo", "launch", "--duration", "40", "--state-file", workspace / "s"])
        time.sleep(1.5)
        desktop, stop = [], Event()
        camera = Thread(target=film, args=(desktop, stop))
        camera.start()
        time.sleep(0.5)
        started = time.time()
        os.environ["MOUSECOORDS_PROFILES"] = str(workspace / "profiles")
        command = [*MOUSECOORDS, "run", "-p", "desktop_demo", "--overlay", "--ocr"]
        shown = [(started + offset, lines) for offset, lines in capture(command, COLUMNS, ROWS)]
        ended = time.time()
        time.sleep(0.3)
        stop.set()
        camera.join()
        assert json.loads((workspace / "s").read_text())["finished"]
        game.terminate()
        game.wait()
    os.environ.pop("DISPLAY")
    os.environ.pop("MOUSECOORDS_PROFILES")
    server.terminate()

    typed = "$ mousecoords run -p desktop_demo --overlay --ocr"
    blank = [[cell._replace(data=" ", fg="default", bold=False) for cell in line] for line in shown[0][1]]

    def terminal(moment: float, characters: int) -> Image.Image:
        lines = [list(line) for line in (at(shown, moment)[1] if moment >= started else blank)]
        prompt = [cell._replace(data=" ") for cell in blank[0]]
        for index, character in enumerate(typed[:characters]):
            prompt[index] = prompt[index]._replace(data=character)
        return draw([prompt, blank[0], *lines], size=14, padding=16, scale=2)

    def picture(moment: float, characters: int) -> Image.Image:
        left = terminal(moment, characters)
        _, screen, position = at(desktop, moment)
        right = with_pointer(screen, position).crop(WINDOW)
        right = right.resize((right.width * 2, right.height * 2), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (left.width + right.width + 40, left.height), "#0b0c0f")
        canvas.paste(left, (0, 0))
        canvas.paste(right, (left.width + 20, (left.height - right.height) // 2))
        return canvas

    pictures = [picture(started - 1, count) for count in range(2, len(typed) + 1, 3)]
    pictures += [pictures[-1]] * 4
    pictures += [picture(started + step / FPS, len(typed)) for step in range(int((ended - started + 0.3) * FPS))]
    pictures += [pictures[-1]] * (3 * FPS)
    with tempfile.TemporaryDirectory() as directory:
        for index, image in enumerate(pictures):
            image.resize((image.width // 2, image.height // 2), Image.Resampling.LANCZOS).save(
                f"{directory}/{index:04}.png"
            )
        palette = "split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse=dither=none:diff_mode=rectangle"
        source = ["-framerate", str(FPS), "-i", f"{directory}/%04d.png"]
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *source, "-vf", palette, OUTPUT / "run.gif"], check=True)


if __name__ == "__main__":
    main()
    stills()
