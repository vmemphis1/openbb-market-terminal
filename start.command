#!/bin/sh
# Start the terminal and open it in your browser.
# On macOS you can double-click this file; elsewhere run ./start.command.
cd "$(dirname "$0")" || exit 1

# Python to use: $OPENBB_PYTHON if set, else ./.venv (see README.md), else python3.
PY="${OPENBB_PYTHON:-}"
[ -z "$PY" ] && [ -x ./.venv/bin/python ] && PY=./.venv/bin/python
[ -z "$PY" ] && PY=python3

PORT="${PORT:-8700}"

# Stop any previous instance of this terminal already listening on $PORT.
if command -v lsof >/dev/null 2>&1; then
    for pid in $(lsof -t -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null); do
        case "$(ps -ww -p "$pid" -o args= 2>/dev/null)" in
            *server.py*)
                echo "Stopping previous server on port $PORT (PID $pid)..."
                kill "$pid" 2>/dev/null
                i=0
                while [ "$i" -lt 25 ] && kill -0 "$pid" 2>/dev/null; do
                    sleep 0.2
                    i=$((i + 1))
                done
                if kill -0 "$pid" 2>/dev/null; then
                    kill -9 "$pid" 2>/dev/null
                fi
                ;;
        esac
    done
fi

URL="http://127.0.0.1:$PORT"
# OpenBB takes a while to load on the first start.
(sleep 15; if command -v open >/dev/null 2>&1; then open "$URL"; else xdg-open "$URL" >/dev/null 2>&1; fi) &
exec "$PY" server.py
