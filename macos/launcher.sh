#!/bin/bash
# Runs this project in the background for its Mac app.
#
# The Mac app (made by install-app.command) calls this script. It starts the
# server without a Terminal window, opens the project in your browser once the
# server answers, and stops the server when you quit the app.
#
# You can also run it yourself from Terminal:
#   macos/launcher.sh start    start the server in the background
#   macos/launcher.sh open     open the project in your browser
#   macos/launcher.sh status   say whether it is running
#   macos/launcher.sh stop     stop the server
#   macos/launcher.sh log      show the server's log
#
# What to run, and on which port, is set in macos/project.sh.
# This file is the same in every project.

set -u

MACOS_DIR="$(cd "$(dirname "$0")" && pwd -P)"
PROJECT_DIR="$(cd "$MACOS_DIR/.." && pwd -P)"

# Defaults that macos/project.sh can change.
HEALTH_URL=""
HEALTH_MATCH=""
STARTING_MESSAGE=""
START_TIMEOUT=120      # seconds the server gets to answer once it starts
PREPARE_TIMEOUT=1800   # seconds each setup step (an install or a build) gets
NOTIFY_AFTER=5         # show a notification if starting takes longer than this

. "$MACOS_DIR/project.sh"
. "$MACOS_DIR/server-process.sh"

[ -n "$HEALTH_URL" ] || HEALTH_URL="http://127.0.0.1:$PORT/"
[ -n "$STARTING_MESSAGE" ] || STARTING_MESSAGE="Starting $APP_NAME."

if [ -d "$HOME/Library" ]; then
  LOG_DIR="$HOME/Library/Logs"
  STATE_DIR="$HOME/Library/Application Support/$APP_NAME"
else
  LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/$APP_NAME"
  STATE_DIR="$LOG_DIR"
fi
LOG_FILE="$LOG_DIR/$APP_NAME.log"
PID_FILE="$STATE_DIR/server.pid"     # the server's process ID and start time
STATUS_FILE="$STATE_DIR/status"      # what the server is doing: phase, since when, message
SESSION_FILE="$STATE_DIR/session"    # when the app opened, and what it has done since

# Apps opened from the Dock or Finder get a bare PATH. install-app.command saves
# the PATH from your Terminal, so the app finds Node.js, Python and uv the same way
# start.command does. The usual install locations are added in case they change.
add_paths() {
  local dir
  for dir in "$@"; do
    case ":$PATH:" in
      *":$dir:"*) ;;
      *) [ -d "$dir" ] && PATH="$PATH:$dir" ;;
    esac
  done
  return 0
}
if [ -n "${APP_SAVED_PATH:-}" ]; then PATH="$APP_SAVED_PATH:$PATH"; fi
unset APP_SAVED_PATH
add_paths /opt/homebrew/bin /opt/homebrew/sbin /usr/local/bin "$HOME/.local/bin" "$HOME/.cargo/bin" \
  "$HOME/.volta/bin" "$HOME/.asdf/shims" "$HOME/.local/share/mise/shims" \
  /Library/Frameworks/Python.framework/Versions/Current/bin
for version in $(ls -1 "$HOME/.nvm/versions/node" 2>/dev/null | sort -r); do
  add_paths "$HOME/.nvm/versions/node/$version/bin"
done
export PATH

now() { date +%s; }
stamp() { date '+%Y-%m-%d %H:%M:%S'; }
one_line() { printf '%s' "$1" | tr '\t\r\n' '   '; }

# ---------------------------------------------------------------- used by project.sh

# step "message": say what setup is doing. The app shows it if starting takes a while.
step() {
  printf 'prepare\t%s\t%s\n' "$(now)" "$(one_line "$1")" > "$STATUS_FILE"
  echo "$1"
}

# fail "message": stop starting and show the message in the app.
fail() {
  printf 'failed\t%s\t%s\n' "$(now)" "$(one_line "$1")" > "$STATUS_FILE"
  echo "Couldn't start: $1"
  exit 1
}

# need COMMAND "message": fail with the message unless COMMAND is installed.
need() {
  command -v "$1" >/dev/null 2>&1 || fail "$2"
}

# newer_than FILE PATH...: true if anything in the paths changed after FILE.
newer_than() {
  local reference="$1" path
  shift
  for path in "$@"; do
    [ -e "$path" ] || continue
    if [ -n "$(find "$path" -newer "$reference" ! -name .DS_Store -print 2>/dev/null | head -n 1)" ]; then
      return 0
    fi
  done
  return 1
}

# ---------------------------------------------------------------- state

status_field() {
  [ -f "$STATUS_FILE" ] && head -n 1 "$STATUS_FILE" | cut -f "$1"
  return 0
}

session_has() { [ -f "$SESSION_FILE" ] && grep -qx "$1" "$SESSION_FILE"; }
session_add() { echo "$1" >> "$SESSION_FILE"; }
session_started() {
  local started
  started=$(head -n 1 "$SESSION_FILE" 2>/dev/null)
  case "$started" in
    '' | *[!0-9]*) now ;;
    *) echo "$started" ;;
  esac
}

started_at() {
  LC_ALL=C ps -o lstart= -p "$1" 2>/dev/null | tr -s ' ' | sed 's/^ //; s/ $//'
}

alive() {
  case "$(ps -o stat= -p "$1" 2>/dev/null)" in
    '' | *Z*) return 1 ;;
  esac
  return 0
}

# Prints the process ID of the server this script started, if it is still running.
# The start time is checked too, so a new process that reuses the number is never touched.
our_pid() {
  local pid saved
  [ -f "$PID_FILE" ] || return 1
  { read -r pid; read -r saved; } < "$PID_FILE" || return 1
  case "$pid" in '' | *[!0-9]*) return 1 ;; esac
  alive "$pid" || return 1
  [ "$(started_at "$pid")" = "$saved" ] || return 1
  echo "$pid"
}

# True when this project's page answers.
answering() {
  local body
  body=$(curl -fsS --noproxy '*' --max-time 3 "$HEALTH_URL" 2>/dev/null) || return 1
  case "$body" in
    *"$HEALTH_MATCH"*) return 0 ;;
  esac
  return 1
}

# True when some program is listening on the port. Exit code 7 means nothing answered.
port_in_use() {
  curl -s -o /dev/null --noproxy '*' --max-time 3 "http://127.0.0.1:$PORT/"
  [ $? -ne 7 ]
}

open_in_browser() {
  open "$APP_URL" >/dev/null 2>&1
  return 0
}

stop_server() {
  local pid="$1" target="$1" waited=0
  # The server runs in its own process group (see cmd_start), so signalling the
  # group also stops anything it started, such as an install or a build.
  if [ "${2:-group}" = group ] && [ "$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ')" = "$pid" ]; then target="-$pid"; fi
  kill -TERM -- "$target" 2>/dev/null
  while alive "$pid" && [ "$waited" -lt 40 ]; do
    sleep 0.25
    waited=$((waited + 1))
  done
  if alive "$pid"; then
    echo "The server didn't stop within 10 seconds, so it was forced to stop." >> "$LOG_FILE"
    kill -KILL -- "$target" 2>/dev/null
  fi
  return 0
}

rotate_log() {
  local size
  [ -f "$LOG_FILE" ] || return 0
  size=$(wc -c < "$LOG_FILE" | tr -d ' ')
  if [ "${size:-0}" -gt 5000000 ]; then mv -f "$LOG_FILE" "$LOG_FILE.old"; fi
  return 0
}

# Replies to the app: a word, then a tab and a message for "notify" and "fail".
reply() {
  local message="${2:-}"
  if [ $# -lt 2 ]; then
    printf '%s' "$1"
    return 0
  fi
  if [ -z "$message" ]; then
    message="$STARTING_MESSAGE"
    [ "$1" = fail ] && message="$APP_NAME couldn't start. The log may say why."
  fi
  printf '%s\t%s' "$1" "$(one_line "$message")"
}

# ---------------------------------------------------------------- commands

cmd_start() {
  mkdir -p "$STATE_DIR" "$LOG_DIR" || exit 1
  local existing version
  now > "$SESSION_FILE"
  if existing=$(project_server_pid); then
    version=$(curl -s --noproxy '*' --max-time 3 -w ' %{http_code}' "$HEALTH_URL?check_version=true")
    if [ "$version" = "market-terminal current 200" ]; then
      # Leave a current server started from Terminal running on app quit.
      our_pid >/dev/null || rm -f "$PID_FILE"
      if [ "${1:-}" = reopen ]; then
        session_add opened
        open_in_browser
      fi
      reply ready
      return 0
    fi
    # Servers predating the version check return 404 for the health endpoint.
    if [ "$version" = "market-terminal stale 200" ] || [ "${version##* }" = 404 ]; then
      if [ "$(project_server_pid)" = "$existing" ]; then
        echo "=== $(stamp)  Replacing outdated $APP_NAME server" >> "$LOG_FILE"
        stop_server "$existing" single
        rm -f "$PID_FILE"
      fi
    fi
  fi
  if our_pid >/dev/null; then
    reply starting
    return 0
  fi
  if port_in_use; then
    echo "Another program is using port $PORT, so $APP_NAME can't start. Quit that program, then open $APP_NAME again." >&2
    exit 1
  fi
  rotate_log
  printf '\n=== %s  Starting %s from %s\n' "$(stamp)" "$APP_NAME" "$PROJECT_DIR" >> "$LOG_FILE"
  printf 'prepare\t%s\t%s\n' "$(now)" "$(one_line "$STARTING_MESSAGE")" > "$STATUS_FILE"
  # Job control gives the server its own process group, so it can be stopped with
  # everything it starts. nohup and the redirects detach it from the app.
  set -m
  nohup "${BASH:-/bin/bash}" "$MACOS_DIR/launcher.sh" boot >> "$LOG_FILE" 2>&1 < /dev/null &
  local pid=$!
  set +m
  printf '%s\n%s\n' "$pid" "$(started_at "$pid")" > "$PID_FILE"
  reply starting
}

# Runs in the background: gets the project ready, then becomes the server.
# On a Raspberry Pi, the service that pi/install.sh sets up runs this directly.
cmd_boot() {
  mkdir -p "$STATE_DIR" "$LOG_DIR"
  cd "$PROJECT_DIR" || fail "Couldn't open the project folder at $PROJECT_DIR."
  prepare
  printf 'serve\t%s\t%s\n' "$(now)" "$(one_line "$STARTING_MESSAGE")" > "$STATUS_FILE"
  echo "$STARTING_MESSAGE"
  serve
  fail "Couldn't start the server."
}

# The app calls this every second while starting and every 10 seconds after.
cmd_tick() {
  local pid phase since limit
  if answering; then
    if ! session_has opened; then
      session_add opened
      open_in_browser
    fi
    reply ok
    return 0
  fi
  if pid=$(our_pid); then
    if session_has opened; then
      reply ok   # running but busy for a moment
      return 0
    fi
    phase=$(status_field 1)
    since=$(status_field 2)
    limit=$PREPARE_TIMEOUT
    [ "$phase" = serve ] && limit=$START_TIMEOUT
    case "$since" in '' | *[!0-9]*) since=$(now) ;; esac
    if [ $(($(now) - since)) -gt "$limit" ]; then
      stop_server "$pid"
      rm -f "$PID_FILE"
      echo "Gave up after waiting $limit seconds." >> "$LOG_FILE"
      reply fail "$APP_NAME is taking too long to start, so it was stopped. The log may say why."
      return 0
    fi
    if ! session_has notified && [ $(($(now) - $(session_started))) -ge "$NOTIFY_AFTER" ]; then
      session_add notified
      reply notify "$(status_field 3)"
      return 0
    fi
    reply wait
    return 0
  fi
  # Nothing answers, and no server of ours is running.
  if [ ! -f "$PID_FILE" ] || session_has stopping; then
    rm -f "$PID_FILE"
    reply quit
    return 0
  fi
  rm -f "$PID_FILE"
  if [ "$(status_field 1)" = failed ]; then
    reply fail "$(status_field 3)"
  elif session_has opened; then
    reply fail "$APP_NAME stopped unexpectedly. The log may say why."
  else
    reply fail "$APP_NAME couldn't start. The log may say why."
  fi
}

cmd_open() {
  # Dock clicks arrive here even if the app has been open for days.
  cmd_start reopen
  return 0
}

cmd_stop() {
  local pid
  mkdir -p "$STATE_DIR"
  session_add stopping
  if pid=$(our_pid); then
    stop_server "$pid"
    printf '=== %s  Stopped\n' "$(stamp)" >> "$LOG_FILE"
  fi
  rm -f "$PID_FILE"
  return 0
}

cmd_status() {
  if answering; then
    echo "$APP_NAME is running at $APP_URL"
  elif our_pid >/dev/null; then
    echo "$APP_NAME is starting. $(status_field 3)"
  else
    echo "$APP_NAME isn't running."
    return 1
  fi
}

cmd_log() {
  mkdir -p "$LOG_DIR"
  [ -f "$LOG_FILE" ] || : > "$LOG_FILE"
  open "$LOG_FILE"
}

case "${1:-}" in
  start) cmd_start ;;
  boot) cmd_boot ;;
  tick) cmd_tick ;;
  open) cmd_open ;;
  stop) cmd_stop ;;
  status) cmd_status ;;
  log) cmd_log ;;
  *)
    echo "Usage: $0 start|open|status|stop|log" >&2
    exit 2
    ;;
esac
