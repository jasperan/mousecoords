#!/usr/bin/env bash
# Installs mousecoords with all extras as a command, isolated from other Python packages.
#
#   curl -fsSL https://raw.githubusercontent.com/jasperan/mousecoords/main/install.sh | bash
#
# BRANCH=name installs another branch.
set -euo pipefail

BRANCH="${BRANCH:-main}"
PACKAGE="mousecoords[all] @ git+https://github.com/jasperan/mousecoords@${BRANCH}"

fail() { echo "error: $1" >&2; exit 1; }

command -v git >/dev/null || fail "git is required: https://git-scm.com"

if command -v uv >/dev/null; then
    uv tool install --force --python ">=3.10" "$PACKAGE"
elif command -v pipx >/dev/null; then
    pipx install --force "$PACKAGE"
else
    fail "uv or pipx is required. Install uv from https://docs.astral.sh/uv and run this again."
fi

echo
if command -v mousecoords >/dev/null; then
    mousecoords doctor || true
else
    echo "Installed. Open a new terminal, or run 'uv tool update-shell', to put mousecoords on your PATH."
fi
