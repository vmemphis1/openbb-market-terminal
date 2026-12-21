# Shared by the app and start.command. A port or a page title alone is not
# enough to identify a process we can safely replace.
project_server_pid() {
  (
    pid=$(lsof -nP -t -iTCP@127.0.0.1:"$PORT" -sTCP:LISTEN 2>/dev/null) || exit 1
    case "$pid" in ''|*[!0-9]*) exit 1 ;; esac
    cwd=$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')
    [ "$cwd" = "$PROJECT_DIR" ] || exit 1
    args=$(ps -ww -p "$pid" -o args= 2>/dev/null) || exit 1
    printf '%s\n' "${args##*/}" | grep -Eq '^[Pp]ython[0-9.]* server\.py$' || exit 1
    printf '%s\n' "$pid"
  )
}
