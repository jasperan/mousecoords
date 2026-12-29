"""Automate a desktop program by what is on the screen.

import mousecoords

profile = mousecoords.load("my_app")
seen = mousecoords.look(profile)
if seen["Save"].found:
    mousecoords.run(profile, duration=30)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Profile
    from .locator import Detection
    from .runtime import RunResult

__all__ = ["load", "look", "run"]
__version__ = "3.0.0"


def load(target: str) -> Profile:
    """Load and check a profile by name, file or pack directory. Raises ``errors.ProfileError``."""
    from .library import find_profile
    from .validation import require_valid

    return require_valid(find_profile(str(target)))


def look(profile: Profile, image: str | None = None) -> dict[str, Detection]:
    """What a profile finds on the screen, or in a saved screenshot, by target name."""
    from .locator import Locator, place
    from .screen import ImageScreen, LiveScreen

    frame = (ImageScreen(image) if image else LiveScreen()).grab()
    return {found.target.name: found for found in Locator(profile).locate_all(frame, place(profile, frame.size))}


def run(profile: Profile, *, dry_run: bool = False, failsafe: bool = True, **options) -> RunResult:
    """Run a profile. Takes the options of :func:`mousecoords.runtime.run_session`."""
    from .inputs import LiveInput
    from .runtime import run_session
    from .screen import LiveScreen

    return run_session(profile, LiveScreen(), None if dry_run else LiveInput(failsafe), dry_run=dry_run, **options)
