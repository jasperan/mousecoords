"""Debug bundles: one zip with everything needed to understand a run."""

from __future__ import annotations

import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from .annotate import annotate
from .config import Profile, profile_to_data, to_yaml
from .doctor import collect_diagnostics, diagnostics_to_dict
from .errors import BundleError
from .locator import Locator, place
from .report import Report
from .runtime import RunResult
from .screen import Screen

# `ZipFile.read` returns a whole member in memory, so refuse a crafted or corrupt
# manifest that would inflate to hundreds of MB. A real one is a few KB.
MAX_MANIFEST_BYTES = 8 * 1024 * 1024


def create_bundle(directory: str | Path, profile: Profile, result: RunResult, screen: Screen, report: Report) -> Path:
    """Write ``run-<time>.zip``, readable only by the current user: it contains screenshots."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    created = datetime.now(timezone.utc)
    manifest = {
        "bundle_version": 2,
        "created_at": created.isoformat(),
        "profile": profile.name,
        "command": result.command,
        "dry_run": result.dry_run,
        "stop_reason": result.stop_reason,
        "final_phase": result.final_phase,
        "iterations": result.cycle_count,
        "error_count": len(result.errors),
    }
    summary = result.to_dict()
    files: dict[str, str | bytes] = {
        "manifest.json": _json(manifest),
        "summary.json": _json(summary),
        "stats.json": _json(summary["stats"]),
        "actions.json": _json(summary["actions"]),
        "doctor.json": _json(diagnostics_to_dict(collect_diagnostics())["checks"]),
        "profile.yaml": to_yaml(profile_to_data(profile)),
        "report.html": report.html(),
        **_screenshots(profile, screen),
    }

    path, number = directory / f"run-{created:%Y%m%dT%H%M%SZ}.zip", 1
    while path.exists():
        number += 1
        path = directory / f"run-{created:%Y%m%dT%H%M%SZ}-{number}.zip"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(descriptor, "wb") as stream, ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return path


def _screenshots(profile: Profile, screen: Screen) -> dict[str, bytes]:
    """The final screen, plain and annotated. A bundle is still useful without them."""
    images = {}
    try:
        frame = screen.grab()
        images["screenshots/screen.png"] = _png(frame.image)
        placement = place(profile, frame.size)
        detections = Locator(profile).locate_all(frame, placement)
        images["screenshots/annotated.png"] = _png(annotate(frame, detections))
    except Exception as exc:
        images["screenshots/missing.txt"] = f"{type(exc).__name__}: {exc}\n".encode()
    return images


def _png(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _json(value: object) -> str:
    return json.dumps(value, indent=2)


def inspect_bundle(path: str | Path) -> dict:
    """The manifest and file list of a bundle."""
    try:
        with ZipFile(path) as archive:
            info = archive.getinfo("manifest.json")
            if info.file_size > MAX_MANIFEST_BYTES:
                raise BundleError(
                    f"The manifest in '{path}' is {info.file_size} bytes, more than the {MAX_MANIFEST_BYTES} limit."
                )
            manifest = json.loads(archive.read(info))
            files = sorted(archive.namelist())
    except FileNotFoundError as exc:
        raise BundleError(f"No such file: '{path}'.") from exc
    except KeyError as exc:
        raise BundleError(f"'{path}' has no manifest.json, so it is not a bundle.") from exc
    except (BadZipFile, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleError(f"'{path}' is not a readable bundle: {exc}.") from exc
    if not isinstance(manifest, dict):
        raise BundleError(f"The manifest in '{path}' is not a mapping.")
    return {"path": str(path), "manifest": manifest, "files": files}
