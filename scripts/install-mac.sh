#!/usr/bin/env bash
# Install VibeBar on macOS: MTMR preset + background daemon (launchd).
#
# Usage:
#   ./scripts/install-mac.sh              install / update
#   ./scripts/install-mac.sh --uninstall  stop the daemon and remove its agent
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$HOME/Library/Application Support/MTMR"
ITEMS="$DEST/items.json"
LABEL="local.vibebar.daemon"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
STATE="$HOME/.vibebar"
UID_NUM="$(id -u)"

stop_daemon() {
  launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
  launchctl remove "$LABEL" 2>/dev/null || true
}

if [ "${1:-}" = "--uninstall" ]; then
  stop_daemon
  rm -f "$PLIST"
  echo "Stopped $LABEL and removed $PLIST"
  echo "MTMR preset and ~/.vibebar were left in place."
  exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 not found. Install the Xcode Command Line Tools: xcode-select --install" >&2
  exit 1
fi

PYTHON="$(command -v python3)"
if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "Python 3.9+ is required (found $("$PYTHON" -V 2>&1))." >&2
  echo "Install a newer one: brew install python@3.12" >&2
  exit 1
fi

if [ ! -d "/Applications/MTMR.app" ]; then
  echo "MTMR not found. Install it first: brew install --cask mtmr" >&2
  exit 1
fi

mkdir -p "$DEST" "$STATE/widgets" "$HOME/Library/LaunchAgents"
rm -f "$STATE/widgets/activity.txt"
chmod +x "$ROOT/collector/vibebar.py" "$ROOT/daemon/vibebar_daemon.py"

if [ -f "$ITEMS" ]; then
  backup="$ITEMS.bak.$(date +%s)"
  cp "$ITEMS" "$backup"
  echo "Backed up existing MTMR preset to $backup"
fi

sed -e "s#__VIBEBAR__#$ROOT#g" -e "s#__HOME__#$HOME#g" \
  "$ROOT/mtmr/items.json" > "$ITEMS"

# Render the widget files once so the Touch Bar is not empty on first launch.
"$PYTHON" "$ROOT/daemon/vibebar_daemon.py" --once || true

stop_daemon

escaped_root="${ROOT//&/&amp;}"
escaped_python="${PYTHON//&/&amp;}"
escaped_home="${HOME//&/&amp;}"

cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$escaped_python</string>
    <string>$escaped_root/daemon/vibebar_daemon.py</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ProcessType</key>
  <string>Background</string>
  <key>ThrottleInterval</key>
  <integer>10</integer>
  <key>StandardOutPath</key>
  <string>$escaped_home/.vibebar/daemon.log</string>
  <key>StandardErrorPath</key>
  <string>$escaped_home/.vibebar/daemon.err</string>
</dict>
</plist>
PLIST_EOF

if ! launchctl bootstrap "gui/$UID_NUM" "$PLIST" 2>/dev/null; then
  launchctl load -w "$PLIST"
fi
launchctl kickstart -k "gui/$UID_NUM/$LABEL" 2>/dev/null || true

if [ -f "$STATE/config.json" ]; then
  chmod 600 "$STATE/config.json"
fi

echo
echo "Installed:"
echo "  MTMR preset      $ITEMS"
echo "  Widget files     $STATE/widgets"
echo "  Status page      $STATE/status.html"
echo "  launchd agent    $PLIST ($LABEL)"
echo
echo "Next:"
echo "  1. Open MTMR -> Customize Touch Bar... and drag the widgets into place."
echo "  2. Grant Accessibility access to MTMR in System Settings -> Privacy & Security."
echo "  3. Add your OpenCode Go key to $STATE/config.json:"
echo '       { "opencode": { "api_key": "oc_sk_..." } }'
echo "     then: chmod 600 $STATE/config.json && launchctl kickstart -k gui/$UID_NUM/$LABEL"
echo
echo "Logs: $STATE/daemon.log and $STATE/daemon.err"
echo "Stop: $ROOT/scripts/install-mac.sh --uninstall"
