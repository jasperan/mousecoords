"""Writing files that may show what was on the screen or typed on the keyboard."""

from __future__ import annotations

import os
from pathlib import Path


def write_private(path: str | Path, content: str) -> Path:
    """Write a text file that only its owner can read."""
    path = prepare(path)
    if os.name != "nt":
        path.chmod(0o600)
    path.write_text(content, encoding="utf-8")
    return path


def prepare(path: str | Path) -> Path:
    """Create an empty private file now, so that a bad path fails before the work is done."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    return path
