#!/usr/bin/env sh
# Claude Code PreToolUse hook launcher (works on macOS/Linux and Git Bash on Windows).
# Finds the project venv and runs the relate-guard hook; never blocks on its own failure.
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/..}" || exit 0
if [ -x .venv/bin/python ]; then PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe
else PY=python3; fi
exec "$PY" -m relate_guard hook
