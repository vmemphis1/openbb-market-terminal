#!/bin/bash
# Double-click this file once to add this project to your Applications folder as an app.
#
# The app starts the project in the background, opens it in your browser and
# stops it when you quit the app, so no Terminal window needs to stay open.
# Double-click this file again if you move the project folder.

cd "$(dirname "$0")" || exit 1
PROJECT_DIR="$(pwd -P)"

finish() {
  echo
  read -n 1 -s -r -p "Press any key to close this window."
  echo
  exit "$1"
}

problem() {
  echo
  echo "$1"
  finish 1
}

[ -f macos/project.sh ] || problem "Couldn't find macos/project.sh next to this file."
. macos/project.sh

[ "$(uname)" = Darwin ] || problem "This only works on a Mac."
for tool in osacompile plutil codesign; do
  command -v "$tool" >/dev/null 2>&1 || problem "Couldn't find $tool, which normally comes with macOS."
done

APPS_DIR="$HOME/Applications"
APP="$APPS_DIR/$APP_NAME.app"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/install-app.XXXXXX")" || problem "Couldn't make a temporary folder."
trap 'rm -rf "$WORK"' EXIT
NEW="$WORK/$APP_NAME.app"

echo "Making $APP_NAME.app"

osacompile -s -o "$NEW" macos/main.applescript ||
  problem "Couldn't make the app from macos/main.applescript. The message above says why."

RESOURCES="$NEW/Contents/Resources"
PLIST="$NEW/Contents/Info.plist"

# Use the project's icon. Newer versions of macOS also look for an icon in
# Assets.car, which would be used instead, so that file is removed.
cp macos/AppIcon.icns "$RESOURCES/applet.icns" || echo "Couldn't copy the icon, so the app will use the standard one."
rm -f "$RESOURCES/Assets.car"
plutil -remove CFBundleIconName "$PLIST" >/dev/null 2>&1
plutil -replace CFBundleIconFile -string applet "$PLIST"
plutil -replace CFBundleIdentifier -string "$APP_ID" "$PLIST"
# Stops macOS slowing the app's checks down while it sits in the background (App Nap).
plutil -replace NSAppSleepDisabled -bool YES "$PLIST"

# run.sh remembers where the project is and the PATH from this Terminal window,
# so the app finds Node.js, Python and uv the same way start.command does.
quote() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }
{
  echo '#!/bin/bash'
  echo '# Made by install-app.command. Runs macos/launcher.sh in the project folder.'
  echo "PROJECT_DIR=$(quote "$PROJECT_DIR")"
  echo "APP_NAME=$(quote "$APP_NAME")"
  echo "export APP_SAVED_PATH=$(quote "$PATH")"
  for name in LANG LC_ALL LC_CTYPE $SAVE_VARS; do
    value="${!name:-}"
    if [ -n "$value" ]; then echo "export $name=$(quote "$value")"; fi
  done
  cat <<'EOF'
LAUNCHER="$PROJECT_DIR/macos/launcher.sh"
if [ ! -f "$LAUNCHER" ]; then
  if ls "$PROJECT_DIR" 2>&1 >/dev/null | grep -qi "not permitted"; then
    echo "$APP_NAME isn't allowed to open its project folder. Open System Settings, choose Privacy & Security, then Files & Folders, and turn on access for $APP_NAME." >&2
  else
    echo "$APP_NAME can't find its project folder at $PROJECT_DIR. If you moved or renamed the folder, open it and double-click install-app.command again." >&2
  fi
  exit 1
fi
exec /bin/bash "$LAUNCHER" "$@"
EOF
} > "$RESOURCES/run.sh"
chmod 755 "$RESOURCES/run.sh"

# Sign the changed app again for this Mac. codesign refuses files with extended
# attributes, so those are cleared first.
xattr -cr "$NEW" 2>/dev/null
codesign --force --sign - "$NEW" >/dev/null 2>&1 || echo "Couldn't sign the app. It should still open."

WAS_OPEN=""
if pgrep -f "$APP/Contents/MacOS/" >/dev/null 2>&1; then WAS_OPEN=1; fi

mkdir -p "$APPS_DIR" || problem "Couldn't make the folder $APPS_DIR."
if [ -e "$APP" ]; then
  rm -rf "$APP" || problem "Couldn't replace the old app at $APP."
fi
mv "$NEW" "$APP" || problem "Couldn't move the app into $APPS_DIR."

# Let Spotlight and the Dock know about the app straight away.
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister
if [ -x "$LSREGISTER" ]; then "$LSREGISTER" -f "$APP" >/dev/null 2>&1; fi
touch "$APP"

echo
echo "$APP_NAME is ready. It's in the Applications folder inside your home folder."
echo "You can also open it from Spotlight. Press Command-Space and type $APP_NAME."
echo
echo "To keep it in your Dock, right-click its Dock icon while it's open, then choose Options and Keep in Dock."
echo "When you're finished, quit $APP_NAME from the Dock. That stops it in the background too."
echo "The first time it opens, your Mac may ask whether $APP_NAME can use the folder this project is in. Choose Allow."
echo "If you move this project folder, double-click install-app.command again."

if [ -n "$WAS_OPEN" ]; then
  echo
  echo "$APP_NAME is open at the moment. Quit it and open it again to use the new version."
else
  open "$APP"
fi
finish 0
