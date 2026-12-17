#!/bin/bash
# install-app-icon.sh — give the Command Center desktop app (Forge Gate.app) its icon.
#
# Copies desktop/icon/AppIcon.icns into the bundle, sets CFBundleIconFile, re-signs
# ad-hoc (editing Info.plist invalidates the signature) and re-registers the bundle
# with LaunchServices. Idempotent: a bundle that already carries this exact icon is
# left untouched. A missing app is an error.
#
# The Dock and Cmd-Tab pick the icon up on the app's next launch (quit + reopen).
#
# Usage:
#   desktop/install-app-icon.sh [path/to/Forge Gate.app]
#
# Regenerate AppIcon.icns after changing the source art:
#   swift desktop/icon/mkicon.swift desktop/icon/forge-gate-source.png /tmp/AppIcon.iconset
#   iconutil -c icns /tmp/AppIcon.iconset -o desktop/icon/AppIcon.icns

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ICNS="$HERE/icon/AppIcon.icns"
APP="${1:-$HOME/Applications/Forge Gate.app}"
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister

if [ ! -d "$APP/Contents" ]; then
  echo "install-app-icon: no app at $APP" >&2
  exit 1
fi
[ -f "$ICNS" ] || { echo "install-app-icon: missing $ICNS" >&2; exit 1; }

RES="$APP/Contents/Resources"
PLIST="$APP/Contents/Info.plist"
current="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIconFile' "$PLIST" 2>/dev/null || true)"

if [ "$current" = "AppIcon" ] && cmp -s "$ICNS" "$RES/AppIcon.icns"; then
  echo "install-app-icon: icon unchanged in $APP"
  exit 0
fi

mkdir -p "$RES"
cp "$ICNS" "$RES/AppIcon.icns"
plutil -replace CFBundleIconFile -string AppIcon "$PLIST"
codesign --force --sign - --preserve-metadata=identifier,entitlements "$APP" 2>/dev/null
touch "$APP"
[ "${FORGE_ICON_SKIP_REGISTER:-0}" = 1 ] || {
  [ -x "$LSREGISTER" ] && "$LSREGISTER" -f "$APP" || true
}
echo "install-app-icon: icon installed in $APP (quit + reopen the app to see it in the Dock / Cmd-Tab)"
