#!/bin/sh
# Start the terminal and open it in your browser.
# On macOS you can double-click this file; elsewhere run ./start.command.
cd "$(dirname "$0")" || exit 1

# Python to use: $OPENBB_PYTHON if set, else ./.venv (see README.md), else python3.
PY="${OPENBB_PYTHON:-}"
[ -z "$PY" ] && [ -x ./.venv/bin/python ] && PY=./.venv/bin/python
[ -z "$PY" ] && PY=python3

URL="http://127.0.0.1:${PORT:-8700}"
# OpenBB takes a while to load on the first start.
(sleep 15; if command -v open >/dev/null 2>&1; then open "$URL"; else xdg-open "$URL" >/dev/null 2>&1; fi) &
exec "$PY" server.py
