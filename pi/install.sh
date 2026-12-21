#!/bin/bash
# Sets this project up on a Raspberry Pi, so you can use it from your other devices over Tailscale.
#
# Run it on the Pi, from the project folder:
#   bash pi/install.sh
#
# It installs what the project needs, sets it up as a service that starts by itself
# whenever the Pi turns on, and shares it with the devices on your Tailscale network.
# It's safe to run again, for example after you move the project folder.
#
# What to run, and on which port, is set in macos/project.sh. The service runs
# macos/launcher.sh, which also works on Linux. This file is the same in every project.

set -u

cd "$(dirname "$0")/.." || exit 1
PROJECT_DIR="$(pwd -P)"
MACOS_DIR="$PROJECT_DIR/macos"

problem() {
  echo
  echo "$1" >&2
  exit 1
}
heading() {
  echo
  echo "== $1"
}

# Defaults that macos/project.sh can change.
HEALTH_URL=""
HEALTH_MATCH=""
PI_NEEDS=""     # node and uv, if the project needs them
PI_APT=""       # extra packages to install with apt
pi_setup() { :; }

# project.sh can use these while pi_setup runs.
step() { echo "$1"; }
fail() { problem "$1"; }
need() { command -v "$1" >/dev/null 2>&1 || fail "$2"; }

[ -f "$MACOS_DIR/project.sh" ] || problem "Couldn't find macos/project.sh in $PROJECT_DIR."
. "$MACOS_DIR/project.sh"
[ -n "$HEALTH_URL" ] || HEALTH_URL="http://127.0.0.1:$PORT/"
SERVICE="${APP_ID##*.}"

[ "$(uname -s)" = Linux ] || problem "This is for a Raspberry Pi running Raspberry Pi OS."
[ "$(uname -m)" = aarch64 ] ||
  problem "$APP_NAME needs the 64-bit version of Raspberry Pi OS. Install it with Raspberry Pi Imager, then run this again."
[ "$(id -u)" -ne 0 ] || problem "Run this as your normal user, without sudo. It asks for your password when it needs it."
command -v systemctl >/dev/null 2>&1 || problem "Couldn't find systemctl, which Raspberry Pi OS normally has."

heading "Installing the system packages $APP_NAME needs"
# shellcheck disable=SC2086
sudo apt-get update -q && sudo apt-get install -y -q curl git python3-venv python3-pip $PI_APT ||
  problem "Couldn't install the system packages. Check the Pi's internet connection, then run this again."

case " $PI_NEEDS " in
  *" node "*)
    major=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
    if [ "$major" -lt 20 ] || ! command -v npm >/dev/null 2>&1; then
      heading "Installing Node.js 22"
      curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt-get install -y -q nodejs ||
        problem "Couldn't install Node.js. Check the Pi's internet connection, then run this again."
    fi
    ;;
esac

export PATH="$HOME/.local/bin:$PATH"
case " $PI_NEEDS " in
  *" uv "*)
    if ! command -v uv >/dev/null 2>&1; then
      heading "Installing uv"
      curl -LsSf https://astral.sh/uv/install.sh | sh ||
        problem "Couldn't install uv. Check the Pi's internet connection, then run this again."
    fi
    ;;
esac

heading "Setting up $APP_NAME"
pi_setup

heading "Connecting to Tailscale"
if ! command -v tailscale >/dev/null 2>&1; then
  curl -fsSL https://tailscale.com/install.sh | sh ||
    problem "Couldn't install Tailscale. Check the Pi's internet connection, then run this again."
fi
if ! tailscale status >/dev/null 2>&1; then
  echo "Open the link below on any device and sign in to the same Tailscale account you use elsewhere."
  sudo tailscale up || problem "Couldn't connect the Pi to Tailscale."
fi
TS_NAME=$(tailscale status --json 2>/dev/null |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["Self"].get("DNSName", "").rstrip("."))' 2>/dev/null)
TS_SHORT="${TS_NAME%%.*}"
TS_IP=$(tailscale ip -4 2>/dev/null | head -n 1)
[ -n "$TS_IP" ] || problem "The Pi is connected to Tailscale, but it hasn't got a Tailscale address yet. Wait a minute, then run this again."

# Let the server answer to the Pi's Tailscale names, as well as 127.0.0.1 and localhost.
ENV_DIR="$HOME/.config/$SERVICE"
ENV_FILE="$ENV_DIR/pi.env"
mkdir -p "$ENV_DIR"
{
  echo "# Made by pi/install.sh. Names $APP_NAME answers to, besides 127.0.0.1 and localhost."
  echo "EXTRA_ALLOWED_HOSTS=$(printf '%s\n' "$TS_SHORT" "$TS_NAME" "$TS_IP" | grep -v '^$' | sort -u | paste -sd, -)"
} > "$ENV_FILE"

heading "Starting $APP_NAME as a service"
sudo tee "/etc/systemd/system/$SERVICE.service" >/dev/null <<EOF
[Unit]
Description=$APP_NAME
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=3600
StartLimitBurst=5

[Service]
User=$(id -un)
WorkingDirectory=$PROJECT_DIR
EnvironmentFile=$ENV_FILE
ExecStart=/bin/bash "$MACOS_DIR/launcher.sh" boot
Restart=on-failure
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl reset-failed "$SERVICE" >/dev/null 2>&1
sudo systemctl daemon-reload && sudo systemctl enable -q "$SERVICE" && sudo systemctl restart "$SERVICE" ||
  problem "Couldn't start the $SERVICE service."

# True once the service has failed since it was started. Newer versions of systemd
# have more names for the time between a failure and the next try.
service_failed() {
  case "$(systemctl show -p SubState --value "$SERVICE" 2>/dev/null)" in
    *auto-restart* | failed) return 0 ;;
  esac
  [ "$(systemctl show -p NRestarts --value "$SERVICE" 2>/dev/null)" -gt 0 ] 2>/dev/null
}

echo "The first start installs and builds what's missing, which can take a while on a Pi."
echo "To watch what it's doing, open another Terminal and run: journalctl -fu $SERVICE"
waited=0
until curl -fsS --noproxy '*' --max-time 3 "$HEALTH_URL" 2>/dev/null | grep -qF "$HEALTH_MATCH"; do
  if service_failed || [ "$waited" -ge 3600 ]; then
    sudo journalctl -u "$SERVICE" -n 30 --no-pager
    problem "$APP_NAME didn't start. The lines above may say why."
  fi
  sleep 10
  waited=$((waited + 10))
  [ $((waited % 60)) -eq 0 ] && echo "Still starting after $((waited / 60)) minutes."
done

# Share the port with your Tailscale network only. The server itself still only
# listens on the Pi, so other devices on your home network can't reach it.
heading "Sharing $APP_NAME with your Tailscale network"
sudo tailscale serve --bg --tcp "$PORT" "tcp://127.0.0.1:$PORT" ||
  problem "Couldn't share $APP_NAME over Tailscale. The message above says why."

ADDRESS="http://${TS_SHORT:-$TS_IP}:$PORT/"
echo
echo "$APP_NAME is running. Open $ADDRESS on any device signed in to your Tailscale."
if [ -n "$TS_NAME" ]; then
  echo "If that address doesn't open, use http://$TS_NAME:$PORT/ or http://$TS_IP:$PORT/ instead."
fi
echo "It starts by itself whenever the Pi turns on."
