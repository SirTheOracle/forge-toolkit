#!/bin/bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
CHECKOUT="$(cd "$HERE/.." && pwd -P)"
VENV="$CHECKOUT/web/.venv"
APPLICATIONS="$HOME/Applications"
DEST="$APPLICATIONS/Forge Gate.app"
APP_ID=com.forge.gate
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister
replace=0
dry_run=0
while [ $# -gt 0 ]; do
    case "$1" in
        --replace) replace=1 ;;
        --dry-run) dry_run=1 ;;
        *) printf 'usage: install-command-center.sh [--dry-run] [--replace]\n' >&2; exit 2 ;;
    esac
    shift
done

bundle_id() {
    /usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$1/Contents/Info.plist" 2>/dev/null
}

guard_destination() {
    if [ -e "$DEST" ] || [ -L "$DEST" ]; then
        local id
        id="$(bundle_id "$DEST" || true)"
        if { [ -L "$DEST" ] || [ "$id" != "$APP_ID" ]; } && [ "$replace" = 0 ]; then
            printf 'COMMAND_CENTER_APP refused path=%s id=%s; use --replace to replace this bundle\n' \
                "$DEST" "${id:-unknown}" >&2
            return 1
        fi
    fi
}

guard_destination
if [ "$dry_run" = 1 ]; then
    printf 'COMMAND_CENTER_APP dry-run path=%s id=%s\n' "$DEST" "$APP_ID"
    exit 0
fi

mkdir -p "$APPLICATIONS"
lock="$APPLICATIONS/.forge-gate-install.lock"
if ! mkdir "$lock"; then
    printf 'COMMAND_CENTER_APP refused installation lock=%s; if no installer is running, remove this empty lock directory and retry\n' "$lock" >&2
    exit 1
fi
stage=
backup=
published=0
cleanup() {
    local rc=$?
    if [ -n "$backup" ] && [ "$published" = 0 ]; then
        if [ ! -e "$DEST" ] && [ ! -L "$DEST" ] && mv "$backup" "$DEST"; then
            backup=
        else
            printf 'COMMAND_CENTER_APP previous bundle retained at %s\n' "$backup" >&2
        fi
    fi
    if [ -n "$stage" ] && { [ -z "$backup" ] || [ "$published" = 1 ]; }; then
        /usr/bin/find "$stage" -depth -delete || true
    fi
    rmdir "$lock" || true
    return "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
guard_destination
/opt/homebrew/bin/python3 -m venv "$VENV"
"$VENV/bin/pip" install -e "$CHECKOUT/web/backend[test]"
npm --prefix "$CHECKOUT/web/frontend" ci
npm --prefix "$CHECKOUT/web/frontend" run build

# Stage on the destination filesystem so publication is a rename.
stage="$(mktemp -d "$APPLICATIONS/.forge-gate-build.XXXXXXXX")"
app="$stage/Forge Gate.app"
contents="$app/Contents"
mkdir -p "$contents/MacOS" "$contents/Resources"
swiftc -O -module-cache-path "$stage/swift-cache" -Xcc "-fmodules-cache-path=$stage/swift-cache" \
    -framework Cocoa -framework WebKit "$HERE/ForgeGate/main.swift" -o "$contents/MacOS/Forge Gate"
cp "$HERE/ForgeGate/Info.plist" "$contents/Info.plist"
url="$("$CHECKOUT/bin/forge-web" --print-app-url)"
"$VENV/bin/python3" -c 'import json, sys; print(json.dumps({"url": sys.argv[1]}))' "$url" \
    >"$contents/Resources/gate.json"
FORGE_ICON_SKIP_REGISTER=1 "$HERE/install-app-icon.sh" "$app"
codesign --force --sign - --deep "$app"
codesign --verify --strict "$app"
test -x "$contents/MacOS/Forge Gate"
test "$(bundle_id "$app")" = "$APP_ID"

guard_destination
if [ -e "$DEST" ] || [ -L "$DEST" ]; then
    mv "$DEST" "$stage/previous.app"
    backup="$stage/previous.app"
fi
mv "$app" "$DEST"
published=1
[ -x "$LSREGISTER" ] && "$LSREGISTER" -f "$DEST" || true
printf 'COMMAND_CENTER_APP ok path=%s id=%s\n' "$DEST" "$APP_ID"
