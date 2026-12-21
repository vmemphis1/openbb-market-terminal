# How the Market Terminal Mac app starts the terminal. Read by macos/launcher.sh.
#
# Your layout and watchlist are kept in the browser's storage for
# http://127.0.0.1:8700, so the app uses that address. Holdings stay in
# portfolio.json next to server.py and API keys in keys.env, as before.

APP_NAME="Market Terminal"
APP_ID="com.github.vmemphis1.openbb-market-terminal"
PORT="${PORT:-8700}"
APP_URL="http://127.0.0.1:$PORT/"
HEALTH_URL="${APP_URL}api/health"
HEALTH_MATCH="market-terminal ready"
STARTING_MESSAGE="Starting Market Terminal. OpenBB can take a minute to load."
START_TIMEOUT=300

# Settings from your Terminal that install-app.command copies into the app.
SAVE_VARS="OPENBB_PYTHON PORT PORTFOLIO_FILE"

prepare() {
  # The same order as start.command: $OPENBB_PYTHON, then ./.venv, then python3.
  PY="${OPENBB_PYTHON:-}"
  if [ -z "$PY" ] && [ -x .venv/bin/python ]; then PY=.venv/bin/python; fi
  [ -n "$PY" ] || PY=python3
  # Checks the packages are installed without loading OpenBB, which is slow.
  "$PY" -c 'import sys
from importlib.util import find_spec
sys.exit(0 if find_spec("openbb") and find_spec("uvicorn") else 1)' >/dev/null 2>&1 ||
    fail "Couldn't find Market Terminal's Python packages. Follow the Setup steps in the README, then open the app again."
}

serve() {
  exec "$PY" server.py
}
