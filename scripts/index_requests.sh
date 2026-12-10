#!/usr/bin/env sh
# Rebuild store/requests.rl from the real psf/requests repository (pinned commit).
# Incidents are mined from the history itself: reverts and "regression" fixes.
set -e
cd "$(dirname "$0")/.."
REV=76dfda3d
mkdir -p .cache/repos
[ -d .cache/repos/requests ] || git clone -q https://github.com/psf/requests.git .cache/repos/requests
git -C .cache/repos/requests checkout -q "$REV"
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe; [ -x "$PY" ] || PY=python3
"$PY" -m relate_guard --store store/requests.rl seed --repo .cache/repos/requests --git --max-commits 7000
