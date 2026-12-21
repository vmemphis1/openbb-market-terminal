#!/bin/sh
# Start the terminal and open it in your browser.
# On macOS you can double-click this file; elsewhere run ./start.command.
cd "$(dirname "$0")" || exit 1

# Python to use: $OPENBB_PYTHON if set, else ./.venv (see README.md), else python3.
PY="${OPENBB_PYTHON:-}"
[ -z "$PY" ] && [ -x ./.venv/bin/python ] && PY=./.venv/bin/python
[ -z "$PY" ] && PY=python3

PORT="${PORT:-8700}"

PROJECT_DIR="$(pwd -P)"
. "$PROJECT_DIR/macos/server-process.sh"
if pid=$(project_server_pid); then
    echo "Stopping previous server on port $PORT (PID $pid)..."
    kill "$pid" || exit 1
    i=0
    while [ "$i" -lt 50 ] && kill -0 "$pid" 2>/dev/null; do
        sleep 0.2
        i=$((i + 1))
    done
    if [ "$(project_server_pid)" = "$pid" ]; then
        echo "The previous Market Terminal server is still shutting down." >&2
        exit 1
    fi
fi

URL="http://127.0.0.1:$PORT"
# Open as soon as the server answers, even while OpenBB providers are loading.
(
    if command -v curl >/dev/null 2>&1; then
        until [ "$(curl -fs --noproxy '*' --max-time 2 "$URL/api/health")" = "market-terminal ready" ]; do
            kill -0 "$$" 2>/dev/null || exit 1
            sleep 0.25
        done
    else
        sleep 15
    fi
    if command -v open >/dev/null 2>&1; then open "$URL"; else xdg-open "$URL" >/dev/null 2>&1; fi
) &
exec "$PY" server.py
