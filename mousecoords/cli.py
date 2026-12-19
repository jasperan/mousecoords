"""Headless-safe CLI entry point for mousecoords.

The full command surface lives in :mod:`mousecoords.automator`; importing this
module does not pull in desktop-only dependencies, so ``--help`` and ``doctor``
work in headless environments.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    from .automator import main as automator_main

    if argv is None:
        try:
            result = automator_main()
        except SystemExit as exc:
            if isinstance(exc.code, int):
                return exc.code
            return 1 if exc.code else 0
        return result if isinstance(result, int) else 0

    original_argv = sys.argv
    sys.argv = [original_argv[0], *argv]
    try:
        try:
            result = automator_main()
        except SystemExit as exc:
            if isinstance(exc.code, int):
                return exc.code
            return 1 if exc.code else 0
        return result if isinstance(result, int) else 0
    finally:
        sys.argv = original_argv


if __name__ == "__main__":
    raise SystemExit(main())
