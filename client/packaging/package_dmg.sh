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
# Environment:
#   TAURI_TARGET  Rust target triple (e.g. aarch64-apple-darwin) for locating
#                 target/<triple>/release/bundle when no explicit app is given.
#   APPLE_SIGNING_IDENTITY  Optional Developer ID identity for signing the app
#                           and DMG. Otherwise the app is ad-hoc signed/verified.
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLIENT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TARGET_ROOT="$CLIENT_DIR/src-tauri/target"

if [ -n "${1:-}" ]; then
  APP_PATH="$1"
elif [ -n "${TAURI_TARGET:-}" ] && [ -d "$TARGET_ROOT/$TAURI_TARGET/release/bundle/macos/Entelechy.app" ]; then
  APP_PATH="$TARGET_ROOT/$TAURI_TARGET/release/bundle/macos/Entelechy.app"
elif [ -d "$TARGET_ROOT/release/bundle/macos/Entelechy.app" ]; then
  APP_PATH="$TARGET_ROOT/release/bundle/macos/Entelechy.app"
else
  APP_PATH="$(find "$TARGET_ROOT" -maxdepth 5 -type d -path '*/release/bundle/macos/Entelechy.app' 2>/dev/null | head -1 || true)"
fi

if [ -z "$APP_PATH" ] || [ ! -d "$APP_PATH" ]; then
  echo "!! app bundle not found: ${APP_PATH:-<none>}" >&2
  exit 1
fi

BUNDLE_DIR="$(cd "$(dirname "$APP_PATH")/.." && pwd)"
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

echo "==> staging $APP_NAME.app from $APP_PATH"
ditto "$APP_PATH" "$STAGE/$APP_NAME.app"

if command -v codesign >/dev/null 2>&1; then
  if [ -n "${APPLE_SIGNING_IDENTITY:-}" ]; then
    echo "==> signing app with $APPLE_SIGNING_IDENTITY"
    codesign --force --deep --options runtime --timestamp \
      --sign "$APPLE_SIGNING_IDENTITY" "$STAGE/$APP_NAME.app"
  elif ! codesign --verify --deep --strict "$STAGE/$APP_NAME.app" >/dev/null 2>&1; then
    echo "==> repairing app signature (ad-hoc)"
    codesign --force --deep --sign - "$STAGE/$APP_NAME.app" >/dev/null
  fi
  codesign --verify --deep --strict "$STAGE/$APP_NAME.app" \
    || { echo "!! app bundle signature verification failed" >&2; exit 1; }
fi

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
