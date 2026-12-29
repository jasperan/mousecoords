"""Demo Lab: a tiny game that the built-in ``desktop_demo`` profile can win.

Harvest gives energy. Five energy light up Boost, which raises the yield. The third boost
lights up Reset, and Reset ends the game. The buttons change color when they become
usable, so a run only succeeds when the automation really reads the screen.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .errors import GuiUnavailable
from .screen import use_real_pixels

WINDOW_TITLE = "mousecoords Demo Lab"
WINDOW_SIZE = (420, 300)
WINDOW_POSITION = (120, 120)
BUTTONS = {
    # name: (left, top, right, bottom), color when usable
    "Harvest": ((30, 150, 140, 220), "#dc4646"),
    "Boost": ((155, 150, 265, 220), "#46aa46"),
    "Reset": ((280, 150, 390, 220), "#4678dc"),
}
BOOST_COST, BOOSTS_TO_WIN = 5, 3
_BACKGROUND, _PANEL, _FG, _SOFT = "#16181d", "#1f2229", "#f2f3f5", "#9aa0aa"
_OFF, _OFF_INK = "#33373f", "#6b717c"
_ICONS = {
    "Harvest": [
        (-3, -13),
        (3, -13),
        (3, -3),
        (13, -3),
        (13, 3),
        (3, 3),
        (3, 13),
        (-3, 13),
        (-3, 3),
        (-13, 3),
        (-13, -3),
        (-3, -3),
    ],
    "Boost": [(4, -15), (-10, 3), (-1, 3), (-4, 15), (10, -4), (1, -4)],
    "Reset": [(-12, 0), (0, -13), (0, -5), (12, -5), (12, 5), (0, 5), (0, 13)],
}


class Game:
    """The rules, without a window."""

    def __init__(self) -> None:
        self.energy = 0
        self.gain = 1
        self.boosts = 0
        self.finished = False
        self.clicks = 0
        self.last_button: str | None = None
        self.counters = dict.fromkeys(BUTTONS, 0)

    def usable(self, name: str) -> bool:
        if self.finished:
            return False
        if name == "Boost":
            return self.energy >= BOOST_COST and self.boosts < BOOSTS_TO_WIN
        if name == "Reset":
            return self.boosts >= BOOSTS_TO_WIN
        return True

    def click(self, name: str) -> bool:
        """Press a button. Returns False when it was not usable."""
        self.clicks += 1
        self.last_button = name
        if not self.usable(name):
            return False
        self.counters[name] += 1
        if name == "Harvest":
            self.energy += self.gain
        elif name == "Boost":
            self.energy -= BOOST_COST
            self.gain += 1
            self.boosts += 1
        else:
            self.finished = True
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": WINDOW_TITLE,
            "total_clicks": self.clicks,
            "last_button": self.last_button,
            "counters": dict(self.counters),
            "energy": self.energy,
            "boosts": self.boosts,
            "finished": self.finished,
        }


def button_at(x: int, y: int) -> str | None:
    """The button under a point of the window."""
    for name, ((left, top, right, bottom), _) in BUTTONS.items():
        if left <= x < right and top <= y < bottom:
            return name
    return None


def render(game: Game, note: str = "") -> Image.Image:
    """The window as an image. Pillow draws it, so it looks the same on every platform."""
    scale = 3  # drawn large, then reduced for smooth edges
    image = Image.new("RGB", (WINDOW_SIZE[0] * scale, WINDOW_SIZE[1] * scale), _BACKGROUND)
    draw = ImageDraw.Draw(image)

    def text(x, y, size, content, fill=_FG, anchor="lm", bold=False) -> None:
        font = ImageFont.load_default(size * scale)
        width = size * scale // 28 if bold else 0
        draw.text((x * scale, y * scale), content, fill, font, anchor=anchor, stroke_width=width, stroke_fill=fill)

    def box(edges, fill) -> None:
        draw.rounded_rectangle([edge * scale for edge in edges], 6 * scale, fill)

    text(30, 33, 18, "Demo Lab", bold=True)
    text(390, 34, 13, f"boost {game.boosts} of {BOOSTS_TO_WIN}", _SOFT, "rm")
    box((30, 58, 390, 130), _PANEL)
    text(48, 78, 13, "energy", _SOFT)
    text(48, 106, 30, str(game.energy), bold=True)
    text(372, 106, 14, f"+{game.gain} per harvest", _SOFT, "rm")
    for name, (edges, color) in BUTTONS.items():
        usable = game.usable(name)
        box(edges, color if usable else _OFF)
        ink = "#ffffff" if usable else _OFF_INK
        x, y = (edges[0] + edges[2]) // 2, edges[1] + 27
        points = [((x + dx) * scale, (y + dy) * scale) for dx, dy in _ICONS[name]]
        draw.polygon(points, ink)
        text(x, edges[3] - 15, 14, name, ink, "mm")
    if game.finished:
        note = f"Finished in {game.clicks} clicks."
    text(30, 262, 14, note or "Harvest energy, buy three boosts, then reset.", _SOFT)
    return image.resize(WINDOW_SIZE, Image.Resampling.LANCZOS)


def launch(
    *,
    state_file: str | Path | None = None,
    ready_file: str | Path | None = None,
    duration: float | None = None,
    position: tuple[int, int] = WINDOW_POSITION,
) -> None:
    """Open the game and block until it is closed (ESC, a signal or ``duration``)."""
    try:
        import tkinter as tk

        use_real_pixels()
        root = tk.Tk()
    except Exception as exc:
        raise GuiUnavailable(f"The demo needs a desktop session with tkinter: {exc}.") from exc

    game = Game()
    closed = False
    root.title(WINDOW_TITLE)
    root.geometry(f"{WINDOW_SIZE[0]}x{WINDOW_SIZE[1]}+{position[0]}+{position[1]}")
    root.overrideredirect(True)  # a title bar would shift the buttons
    root.attributes("-topmost", True)
    view = tk.Label(root, bd=0, highlightthickness=0)
    view.pack()

    def show(note: str = "") -> None:
        buffer = io.BytesIO()
        render(game, note).save(buffer, "PNG", compress_level=1)
        view.image = tk.PhotoImage(master=root, data=buffer.getvalue())  # Tk keeps no reference
        view.configure(image=view.image)
        view.update_idletasks()  # or a busy machine shows nothing new while clicks keep coming in

    def save() -> None:
        if state_file is not None:
            state = {**game.to_dict(), "ready": True, "closed": closed, "updated_at": time.time()}
            _write_atomically(Path(state_file), json.dumps(state, indent=2))

    def on_click(event) -> None:
        name = button_at(event.x, event.y)
        if name:
            show("" if game.click(name) else f"{name} is not ready yet.")
            save()

    def close(*_args) -> None:
        nonlocal closed
        if not closed:
            closed = True
            save()
            root.destroy()

    def settle(x: int = position[0], y: int = position[1], tries: int = 20) -> None:
        """Move the contents to where the profile expects them: macOS keeps the title bar."""
        right, down = position[0] - root.winfo_rootx(), position[1] - root.winfo_rooty()
        if (right, down) == (0, 0) or not tries:
            ready()
            return
        x, y = x + right, y + down
        root.geometry(f"+{x}+{y}")
        root.after(150, settle, x, y, tries - 1)

    def ready() -> None:
        save()
        if ready_file is not None:
            _write_atomically(Path(ready_file), "ready\n")

    def keep_signals_alive() -> None:
        root.after(100, keep_signals_alive)  # Python handles signals between Tk callbacks

    signal.signal(signal.SIGTERM, close)
    signal.signal(signal.SIGINT, close)
    view.bind("<Button-1>", on_click)
    root.bind("<Escape>", close)
    show()
    keep_signals_alive()
    root.after(200, settle)
    if duration:
        root.after(int(duration * 1000), close)
    root.mainloop()


def _write_atomically(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(content, encoding="utf-8")
    partial.replace(path)


def smoke(
    *, profile: str | None = None, bundle_dir: str | None = None, debug: bool = False, report: str | None = None
) -> dict[str, Any]:
    """Open the game in one process, play it with the real CLI in another, compare both sides."""
    profile = profile or "desktop_demo"
    command = [sys.executable, "-m", "mousecoords"]
    with tempfile.TemporaryDirectory(prefix="mousecoords-demo-") as directory:
        state_file, ready_file = Path(directory, "state.json"), Path(directory, "ready")
        app = subprocess.Popen(
            [*command, "demo", "launch", "--duration", "50", "--state-file", state_file, "--ready-file", ready_file],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 60  # the first start on a busy machine is slow; a crash is seen at once
            while not ready_file.exists():
                if app.poll() is not None or time.monotonic() > deadline:
                    app.kill()
                    reason = app.communicate()[1].strip()
                    return {"success": False, "profile": profile, "error": f"The demo window did not open. {reason}"}
                time.sleep(0.05)

            run = [*command, "run", "-p", profile, "--duration", "40", "--json"]
            run += ["--debug"] if debug else []
            run += ["--bundle-dir", bundle_dir] if bundle_dir else []
            run += ["--report", report] if report else []
            played = subprocess.run(run, capture_output=True, text=True, check=False)
            deadline = time.monotonic() + 3  # a busy machine may still be delivering the last click
            while played.returncode == 0 and time.monotonic() < deadline and app.poll() is None:
                if json.loads(state_file.read_text(encoding="utf-8"))["finished"]:
                    break
                time.sleep(0.05)
        finally:
            if app.poll() is None:
                app.terminate()
            try:
                app.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                app.kill()
                app.communicate()
        state = json.loads(state_file.read_text(encoding="utf-8"))

    try:
        automation = json.loads(played.stdout)
    except json.JSONDecodeError:
        error = (played.stderr or played.stdout).strip() or f"The run exited with code {played.returncode}."
        return {"success": False, "profile": profile, "error": error, "demo_state": state}
    sent = automation.get("stats", {}).get("Total Clicks", 0)
    success = played.returncode == 0 and state["finished"] and sent == state["total_clicks"]
    payload = {"success": success, "profile": profile, "automation": automation, "demo_state": state}
    if not success:
        payload["error"] = "; ".join(automation.get("errors", [])) or (
            f"The run sent {sent} clicks, the game received {state['total_clicks']} and "
            f"{'finished' if state['finished'] else 'did not finish'}."
        )
    return payload


def needs_virtual_display() -> bool:
    return sys.platform.startswith("linux") and not os.environ.get("DISPLAY")


def under_virtual_display(arguments: list[str]) -> int:
    """Run a mousecoords command under Xvfb and return its exit code."""
    if shutil.which("xvfb-run") is None:
        raise GuiUnavailable("DISPLAY is not set, and xvfb-run (package xvfb) is not installed to provide one.")
    screen = "-screen 0 1280x1024x24"
    return subprocess.call(["xvfb-run", "-a", "-s", screen, sys.executable, "-m", "mousecoords", *arguments])
