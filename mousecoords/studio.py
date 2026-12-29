"""Creating profile packs: a directory with a profile and the images it uses."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .config import REFERENCE, TEMPLATES, Profile, load_profile, save_profile
from .library import find_profile

_STARTER = """\
schema_version: 2
name: {name}
{app}runtime:
  poll_interval: 0.5      # seconds between looks at the screen
  color_tolerance: 8      # allowed difference per RGB channel
  scale_mode: {scale_mode}
  park_pointer: true      # move the pointer off a button after clicking, so it is not highlighted

# What to look for. Get entries to paste here from:
#   mousecoords coords -p {pack} --yaml          a pixel and its color
#   mousecoords capture -p {pack} -n my_button   an image of a button
targets:
  - name: Example
    selectors:            # tried in order, the first hit wins
      - {{type: color, point: [100, 100], rgb: [255, 0, 0]}}
    action: {{type: click, cooldown: 1.0}}

# Optional: watch different targets at different times.
# states:
#   - name: working
#     watch: [Example]
#     transitions: {{Example: done}}
#   - name: done
#     watch: []           # nothing to watch: the run ends here
"""


def create_pack(
    directory: str | Path,
    *,
    name: str | None = None,
    source: str | None = None,
    screen_size: tuple[int, int] | None = None,
    force: bool = False,
) -> Profile:
    """Create a pack from the starter template, or copy another profile with its images."""
    directory = Path(directory)
    if directory.is_file():
        raise FileExistsError(f"'{directory}' is a file.")
    if directory.exists() and any(directory.iterdir()) and not force:
        raise FileExistsError(f"'{directory}' already exists and is not empty. Use --force to write into it.")

    original = find_profile(source) if source else None
    path = directory / "profile.yaml"
    for relative in (TEMPLATES, "assets/reference"):
        (directory / relative).mkdir(parents=True, exist_ok=True)

    if original is None:
        app = ""
        if screen_size:
            size = f"[{screen_size[0]}, {screen_size[1]}]"
            app = f"app:\n  base_resolution: {size}  # the screen size your coordinates are for\n"
        starter = _STARTER.format(
            pack=directory,
            name=json.dumps(name or directory.resolve().name),
            app=app,
            scale_mode="screen" if screen_size else "none",
        )
        path.write_text(starter, encoding="utf-8")
        return load_profile(path)

    _copy_assets(original, directory)
    original.name = name or original.name
    save_profile(original, path)
    return load_profile(path)


def _copy_assets(profile: Profile, directory: Path) -> None:
    """Copy the images a profile uses, keeping their paths relative to it."""
    paths = [selector.path for target in profile.targets for selector in target.selectors if selector.path]
    for reference in filter(None, [*paths, profile.reference or REFERENCE]):
        source = profile.resolve_asset(reference)
        destination = directory / reference
        inside = destination.resolve().is_relative_to(directory.resolve())
        if source and inside and source.resolve() != destination.resolve():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
