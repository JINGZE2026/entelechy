#!/usr/bin/env bash
#
# Headless DMG packager (fallback for Tauri's bundle_dmg.sh).
#
# Tauri's default DMG step drives Finder through AppleScript to lay out the
# window. That requires a real GUI session plus Automation permission, so it
# fails on CI runners and inside sandboxes. This script produces a functionally
# identical, notarizable DMG using only `hdiutil` — no Finder, no AppleScript.
#
# Usage:
#   ./client/packaging/package_dmg.sh [path/to/App.app] [output.dmg]
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLIENT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BUNDLE_DIR="$CLIENT_DIR/src-tauri/target/release/bundle"

APP_PATH="${1:-$BUNDLE_DIR/macos/Entelechy.app}"
if [ ! -d "$APP_PATH" ]; then
  echo "!! app bundle not found: $APP_PATH" >&2
  exit 1
fi

APP_NAME="$(basename "$APP_PATH" .app)"
VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' \
           "$APP_PATH/Contents/Info.plist" 2>/dev/null || echo 0.0.0)"
ARCH="$(uname -m)"
case "$ARCH" in arm64) ARCH_LABEL="aarch64" ;; *) ARCH_LABEL="$ARCH" ;; esac

OUT_DMG="${2:-$BUNDLE_DIR/dmg/${APP_NAME}_${VERSION}_${ARCH_LABEL}.dmg}"
mkdir -p "$(dirname "$OUT_DMG")"
rm -f "$OUT_DMG"

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

echo "==> staging $APP_NAME.app"
cp -R "$APP_PATH" "$STAGE/"
ln -s /Applications "$STAGE/Applications"

echo "==> creating dmg"
hdiutil create \
  -volname "$APP_NAME" \
  -srcfolder "$STAGE" \
  -ov -format UDZO \
  -fs HFS+ \
  "$OUT_DMG" >/dev/null

SIZE="$(du -h "$OUT_DMG" | awk '{print $1}')"
echo "==> dmg ready: $OUT_DMG ($SIZE)"

# Optional signing when a Developer ID is configured
if [ -n "${APPLE_SIGNING_IDENTITY:-}" ]; then
  echo "==> signing dmg with $APPLE_SIGNING_IDENTITY"
  codesign --force --sign "$APPLE_SIGNING_IDENTITY" "$OUT_DMG"
fi

echo "DMG_BUILD_OK"
