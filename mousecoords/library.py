"""Where profiles live: your own directory first, then the ones that ship with the package."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .config import Profile, load_profile
from .errors import ProfileError

DEFAULT_PROFILE = "antimatter_dimensions"
PROFILES_DIR_VARIABLE = "MOUSECOORDS_PROFILES"


@dataclass(frozen=True)
class ProfileEntry:
    name: str
    path: Path
    builtin: bool


def user_profiles_dir() -> Path:
    """``$MOUSECOORDS_PROFILES``, or ``profiles/`` in the working directory."""
    return Path(os.environ.get(PROFILES_DIR_VARIABLE) or "profiles").expanduser()


def builtin_profiles_dir() -> Path:
    return Path(__file__).parent / "profiles"


def _entries(directory: Path, builtin: bool) -> dict[str, ProfileEntry]:
    files = {path.stem: path for path in sorted(directory.glob("*.yaml"))}
    files.update({path.parent.name: path for path in sorted(directory.glob("*/profile.yaml"))})
    return {name: ProfileEntry(name, path, builtin) for name, path in files.items()}


def list_profiles() -> list[ProfileEntry]:
    """Every profile that can be used by name. Yours shadow the built-in ones."""
    found = {**_entries(builtin_profiles_dir(), True), **_entries(user_profiles_dir(), False)}
    return sorted(found.values(), key=lambda entry: (entry.builtin, entry.name))


def find_profile(target: str | None = None) -> Profile:
    """Load a profile by file, pack directory or name."""
    target = target or DEFAULT_PROFILE
    path = Path(target).expanduser()
    if path.exists() and (path.is_file() or (path / "profile.yaml").is_file()):
        return load_profile(path)

    entries = {entry.name: entry for entry in list_profiles()}
    if target in entries:
        return load_profile(entries[target].path)
    if path.is_dir():
        return load_profile(path)  # raises with the reason

    if len(path.parts) > 1 or path.suffix in (".yaml", ".yml"):
        raise ProfileError(f"No such profile file: '{target}'.")
    raise ProfileError(
        f"Profile '{target}' not found in '{user_profiles_dir()}' or the built-in profiles "
        f"({', '.join(sorted(entries))})."
    )
