#!/usr/bin/env bash
# Install the VibeBar widget into MTMR on macOS.
# Usage: ./scripts/install-mac.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$HOME/Library/Application Support/MTMR"
ITEMS="$DEST/items.json"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 not found. Install the Xcode Command Line Tools: xcode-select --install" >&2
  exit 1
fi

if [ ! -d "/Applications/MTMR.app" ]; then
  echo "MTMR not found. Install it first: brew install --cask mtmr" >&2
  exit 1
fi

mkdir -p "$DEST"
if [ -f "$ITEMS" ]; then
  backup="$ITEMS.bak.$(date +%s)"
  cp "$ITEMS" "$backup"
  echo "Backed up existing config to $backup"
fi

sed -e "s#__VIBEBAR__#$ROOT#g" -e "s#__HOME__#$HOME#g" \
  "$ROOT/mtmr/items.json" > "$ITEMS"

chmod +x "$ROOT/collector/vibebar.py"

echo "Installed $ITEMS"
echo "Next:"
echo "  1. Open MTMR -> Customize Touch Bar... and drag the widget into place."
echo "  2. Grant Accessibility access to MTMR in System Settings -> Privacy & Security."
echo "  3. export OPENCODE_API_KEY=... (add it to your shell profile so launchd sees it)."
