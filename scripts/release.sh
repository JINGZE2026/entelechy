#!/usr/bin/env bash
#
# Entelechy release pipeline (local macOS desktop).
#
#   scripts/release.sh [--version X.Y.Z] [--skip-tests] [--skip-smoke]
#                      [--skip-install] [--dry-run]
#
# Pipeline:
#   1. bump / verify every version sync point (scripts/bump_version.py)
#   2. compile + package the VS Code extension (.vsix)
#   3. backend pytest + frontend typecheck / vitest / lint / build
#   4. frozen sidecar (PyInstaller) + Tauri Entelechy.app
#   5. final packaged smoke (client/e2e/final_packaged_smoke.py)
#   6. install to /Applications, reload LaunchAgents, install VSIX, launch + verify
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-$ROOT/.venv/bin/python}"
CLIENT_DIR="$ROOT/client"
EXT_DIR="$CLIENT_DIR/extensions/vscode-entelechy"
APP_SRC="$CLIENT_DIR/src-tauri/target/release/bundle/macos/Entelechy.app"
APP_DEST="/Applications/Entelechy.app"
LAUNCH_BACKEND="$HOME/Library/LaunchAgents/ai.entelechy.backend.plist"
LAUNCH_DAEMON="$HOME/Library/LaunchAgents/com.entelechy.daemon.plist"
HEALTH_URL="${ENTELECHY_HEALTH_URL:-http://127.0.0.1:18755/health}"
VERSION_URL="${ENTELECHY_VERSION_URL:-http://127.0.0.1:18755/version}"
CODE_BIN="${CODE_BIN:-$(command -v code || true)}"

NEW_VERSION=""
SKIP_TESTS=0
SKIP_SMOKE=0
SKIP_INSTALL=0
DRY_RUN=0

usage() {
  cat <<'USAGE'
Usage: scripts/release.sh [options]

Options:
  --version X.Y.Z   bump version sync points before releasing (default: current)
  --skip-tests      skip pytest + frontend typecheck/vitest/lint/build
  --skip-smoke      skip the packaged desktop smoke test
  --skip-install    build/package only; do not install to /Applications or VS Code
  --dry-run         print the plan without modifying files or building
  -h, --help        show this help

Environment overrides:
  PYTHON_BIN, CODE_BIN, ENTELECHY_HEALTH_URL, ENTELECHY_VERSION_URL
USAGE
}

step() { printf '\n==> %s\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }
require_cmd() { command -v "$1" >/dev/null 2>&1 || die "missing command: $1"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      [[ $# -ge 2 ]] || die "--version requires a value"
      NEW_VERSION="$2"
      shift 2
      ;;
    --version=*)
      NEW_VERSION="${1#*=}"
      shift
      ;;
    --skip-tests) SKIP_TESTS=1; shift ;;
    --skip-smoke) SKIP_SMOKE=1; shift ;;
    --skip-install) SKIP_INSTALL=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage; exit 2 ;;
  esac
done

[[ -x "$PYTHON_BIN" ]] || die "python interpreter not found: $PYTHON_BIN"
require_cmd npm
require_cmd npx

CURRENT_VERSION="$("$PYTHON_BIN" "$ROOT/scripts/bump_version.py" --current)"
TARGET_VERSION="${NEW_VERSION:-$CURRENT_VERSION}"
[[ "$TARGET_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "invalid version: $TARGET_VERSION"

grep -q "^## \[$TARGET_VERSION\]" "$ROOT/CHANGELOG.md" \
  || die "CHANGELOG.md is missing the '## [$TARGET_VERSION] - <date>' entry"

if [[ $DRY_RUN -eq 1 ]]; then
  step "Release plan (dry run)"
  echo "current version : $CURRENT_VERSION"
  echo "target version  : $TARGET_VERSION"
  if [[ "$TARGET_VERSION" != "$CURRENT_VERSION" ]]; then
    "$PYTHON_BIN" "$ROOT/scripts/bump_version.py" --dry-run "$TARGET_VERSION"
  else
    "$PYTHON_BIN" "$ROOT/scripts/bump_version.py" --check
  fi
  echo "steps:"
  echo "  - bump/verify version sync points"
  [[ $SKIP_TESTS -eq 0 ]] && echo "  - backend pytest + frontend typecheck/vitest/lint/build"
  echo "  - build frozen sidecar + Tauri app + VS Code extension VSIX"
  [[ $SKIP_SMOKE -eq 0 ]] && echo "  - packaged desktop smoke (quits app + stops LaunchAgents)"
  [[ $SKIP_INSTALL -eq 0 ]] && echo "  - install to /Applications, reload LaunchAgents, install VSIX, launch + verify"
  exit 0
fi

if [[ "$TARGET_VERSION" != "$CURRENT_VERSION" ]]; then
  step "Bump version: $CURRENT_VERSION -> $TARGET_VERSION"
  "$PYTHON_BIN" "$ROOT/scripts/bump_version.py" "$TARGET_VERSION"
else
  step "Version parity: $TARGET_VERSION"
  "$PYTHON_BIN" "$ROOT/scripts/bump_version.py" --check
fi

step "Architecture and test-quality ratchets"
"$PYTHON_BIN" "$ROOT/scripts/architecture_guard.py"
"$PYTHON_BIN" "$ROOT/scripts/test_quality_audit.py" --check
"$PYTHON_BIN" "$ROOT/scripts/bundle_styles.py" --check

# The VSIX is packaged before pytest: tests/test_w13c asserts the versioned
# VSIX exists, so it must be built right after the version bump.
step "Compile and package VS Code extension"
(cd "$EXT_DIR" && npm run compile)
IGNORE_BAK="$(mktemp)"
cp "$EXT_DIR/.vscodeignore" "$IGNORE_BAK"
restore_ignore() {
  cp "$IGNORE_BAK" "$EXT_DIR/.vscodeignore"
  rm -f "$IGNORE_BAK"
}
trap restore_ignore EXIT
printf 'node_modules/\n.vscode-test/\n*.vsix\nsrc/\n' > "$EXT_DIR/.vscodeignore"
(cd "$EXT_DIR" && npx --yes @vscode/vsce package --no-dependencies --allow-missing-repository)
restore_ignore
trap - EXIT
VSIX="$EXT_DIR/entelechy-vscode-$TARGET_VERSION.vsix"
[[ -f "$VSIX" ]] || die "VSIX not produced: $VSIX"
find "$EXT_DIR" -maxdepth 1 -name 'entelechy-vscode-*.vsix' ! -name "entelechy-vscode-$TARGET_VERSION.vsix" -delete

if [[ $SKIP_TESTS -eq 0 ]]; then
  step "Backend test suite (pytest)"
  "$PYTHON_BIN" -m pytest -q

  step "Benchmark scorecard regression gate + golden quality suites"
  "$PYTHON_BIN" "$ROOT/benchmarks/eval_gate.py" --check --check-quality-suites
  "$PYTHON_BIN" "$ROOT/benchmarks/quality_eval.py" --dry-run

  step "Frontend typecheck / vitest / lint"
  (
    cd "$CLIENT_DIR"
    npm run typecheck
    npm test
    npm run lint
  )
else
  step "Tests skipped (--skip-tests)"
fi

# Always build the production frontend right before freezing the sidecar, so
# the embedded client bundle matches TARGET_VERSION and the latest UI even
# when tests are skipped (Tauri's beforeBuildCommand runs too late for the
# already-frozen sidecar).
step "Frontend production build"
(cd "$CLIENT_DIR" && npm run build)

step "Build frozen backend sidecar"
PYTHON="$PYTHON_BIN" "$ROOT/client/packaging/build_backend.sh"

step "Build Tauri app bundle"
UPDATER_KEY_PATH="${TAURI_SIGNING_PRIVATE_KEY_PATH:-$HOME/.config/entelechy/updater.key}"
if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
  [[ -f "$UPDATER_KEY_PATH" ]] || die "missing updater signing key: $UPDATER_KEY_PATH (run: npx tauri signer generate -w \"$UPDATER_KEY_PATH\")"
  export TAURI_SIGNING_PRIVATE_KEY="$(cat "$UPDATER_KEY_PATH")"
fi
# An empty password must be explicit, otherwise the CLI tries to prompt on a TTY.
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD="${TAURI_SIGNING_PRIVATE_KEY_PASSWORD:-}"
(cd "$CLIENT_DIR" && env -u NODE_OPTIONS npm run tauri build -- --bundles app)
ls -1 "$CLIENT_DIR"/src-tauri/target/release/bundle/macos/*.sig >/dev/null 2>&1 \
  || echo "WARN: no updater .sig artifact found (check TAURI_SIGNING_PRIVATE_KEY setup)"
[[ -d "$APP_SRC" ]] || die "missing built app bundle: $APP_SRC"

step "Verify / repair app bundle signature"
if ! codesign --verify --deep --strict "$APP_SRC" >/dev/null 2>&1; then
  if [[ -n "${APPLE_SIGNING_IDENTITY:-}" ]]; then
    codesign --force --deep --options runtime --timestamp \
      --sign "$APPLE_SIGNING_IDENTITY" "$APP_SRC"
  else
    echo "==> app signature invalid after bundling; applying ad-hoc deep signature"
    codesign --force --deep --sign - "$APP_SRC" >/dev/null
  fi
fi
codesign --verify --deep --strict "$APP_SRC" \
  || die "built app signature is invalid: $APP_SRC"

step "Package DMG"
"$ROOT/client/packaging/package_dmg.sh" "$APP_SRC" >/dev/null
DMG_GLOB=("$CLIENT_DIR"/src-tauri/target/release/bundle/dmg/Entelechy_"$TARGET_VERSION"_*.dmg)
[[ -f "${DMG_GLOB[0]}" ]] || die "missing built DMG for $TARGET_VERSION"
echo "dmg             : ${DMG_GLOB[0]}"

quit_entelechy() {
  osascript -e 'tell application "Entelechy" to quit' >/dev/null 2>&1 || true
  sleep 1
  pkill -f 'Entelechy.app/Contents/MacOS/entelechy-desktop' >/dev/null 2>&1 || true
}

stop_agents() {
  local uid label
  uid="$(id -u)"
  for label in ai.entelechy.backend com.entelechy.daemon; do
    launchctl bootout "gui/$uid/$label" >/dev/null 2>&1 || true
  done
  sleep 1
  pkill -f 'Entelechy.app/Contents/.*entelechy-backend' >/dev/null 2>&1 || true
  pkill -f '.venv/bin/entelechy daemon' >/dev/null 2>&1 || true
}

wait_no_entelechy() {
  local i
  for i in $(seq 1 30); do
    if ! pgrep -f 'Entelechy.app/Contents/MacOS/entelechy-desktop' >/dev/null 2>&1 \
      && ! pgrep -f 'Entelechy.app/Contents/.*entelechy-backend' >/dev/null 2>&1 \
      && ! pgrep -f '.venv/bin/entelechy daemon' >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

if [[ $SKIP_SMOKE -eq 0 ]]; then
  step "Packaged desktop smoke"
  quit_entelechy
  stop_agents
  wait_no_entelechy || die "Entelechy processes still running; quit them before smoke"
  "$PYTHON_BIN" "$ROOT/client/e2e/final_packaged_smoke.py"
else
  step "Packaged smoke skipped (--skip-smoke)"
fi

if [[ $SKIP_INSTALL -eq 0 ]]; then
  if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "WARN: non-macOS host; skipping /Applications install and LaunchAgents"
  else
    step "Install to $APP_DEST"
    quit_entelechy
    stop_agents
    wait_no_entelechy || die "Entelechy processes still running; refusing to overwrite $APP_DEST"

    codesign --verify --deep --strict "$APP_SRC" \
      || die "built app signature is invalid: $APP_SRC"

    # Stage and verify next to the destination, then swap with rollback so a
    # failed copy never leaves a half-written or unsigned /Applications app.
    INSTALL_STAGE="$(mktemp -d /Applications/.entelechy-install.XXXXXX)"
    BACKUP_APP="/Applications/.Entelechy.app.backup.$$"
    cleanup_install_stage() { rm -rf "$INSTALL_STAGE"; }
    trap cleanup_install_stage EXIT
    ditto "$APP_SRC" "$INSTALL_STAGE/Entelechy.app"
    codesign --verify --deep --strict "$INSTALL_STAGE/Entelechy.app" \
      || die "staged app signature is invalid"
    rm -rf "$BACKUP_APP"
    if [[ -d "$APP_DEST" ]]; then
      mv "$APP_DEST" "$BACKUP_APP"
    fi
    if ! mv "$INSTALL_STAGE/Entelechy.app" "$APP_DEST"; then
      [[ -d "$BACKUP_APP" ]] && mv "$BACKUP_APP" "$APP_DEST"
      die "failed to move staged app into $APP_DEST"
    fi
    rm -rf "$BACKUP_APP"
    rm -rf "$INSTALL_STAGE"
    trap - EXIT
    codesign --verify --deep --strict "$APP_DEST" \
      || die "installed app signature is invalid: $APP_DEST"

    # Migrate an existing backend LaunchAgent from the legacy onefile path
    # (Contents/MacOS/entelechy-backend) to the onedir resource path.
    NEW_BACKEND="$APP_DEST/Contents/Resources/backend/entelechy-backend"
    if [[ -f "$LAUNCH_BACKEND" && -x "$NEW_BACKEND" ]]; then
      /usr/libexec/PlistBuddy -c "Set :ProgramArguments:0 $NEW_BACKEND" "$LAUNCH_BACKEND" >/dev/null 2>&1 || true
    fi

    uid="$(id -u)"
    # Two independent LaunchAgents: ai.entelechy.backend serves the desktop API
    # on 18755, com.entelechy.daemon runs IM gateways (Feishu/WeChat/...).
    if [[ -f "$LAUNCH_BACKEND" ]]; then
      launchctl bootstrap "gui/$uid" "$LAUNCH_BACKEND" || true
      launchctl print "gui/$uid/ai.entelechy.backend" >/dev/null 2>&1 \
        || die "LaunchAgent failed to load: ai.entelechy.backend"
    fi
    if [[ -f "$LAUNCH_DAEMON" ]]; then
      # Gateway runtime (com.entelechy.daemon) is owned by the dedicated venv
      # installer; it bootouts the old job, installs the released tree into
      # ~/.entelechy/gateway-venv, regenerates the plist, and bootstraps it.
      PYTHON="$PYTHON_BIN" "$ROOT/scripts/install_gateway_runtime.sh"
      launchctl print "gui/$uid/com.entelechy.daemon" >/dev/null 2>&1 \
        || die "LaunchAgent failed to load: com.entelechy.daemon"
    fi

    if [[ -n "$CODE_BIN" ]]; then
      step "Install VS Code extension"
      "$CODE_BIN" --install-extension "$VSIX" --force
    else
      echo "WARN: 'code' CLI not found; skipping VS Code extension install"
    fi

    step "Launch and verify installed version"
    open -a "$APP_DEST"
    installed_plist="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$APP_DEST/Contents/Info.plist")"
    [[ "$installed_plist" == "$TARGET_VERSION" ]] \
      || die "installed app version mismatch: $installed_plist != $TARGET_VERSION"

    # Guard against shipping a stale client bundle inside the frozen sidecar.
    bundled_bundle="$(ls "$APP_DEST"/Contents/Resources/backend/_internal/client/dist/assets/index-*.js 2>/dev/null | head -1 || true)"
    [[ -n "$bundled_bundle" ]] || die "bundled frontend bundle missing in app"
    grep -q "\"$TARGET_VERSION\"" "$bundled_bundle" \
      || die "bundled frontend version mismatch: expected $TARGET_VERSION in $(basename "$bundled_bundle")"

    ok=0
    for _ in $(seq 1 45); do
      body="$(curl -s -m 2 "$VERSION_URL" || true)"
      if printf '%s' "$body" | grep -q "\"version\":\"$TARGET_VERSION\""; then
        ok=1
        break
      fi
      sleep 1
    done
    [[ $ok -eq 1 ]] || die "backend did not report version $TARGET_VERSION at $VERSION_URL"
    health="$(curl -s -m 4 "$HEALTH_URL" || true)"
    printf '%s' "$health" | grep -q '"status":"healthy"' || die "backend health check failed: $health"

    if [[ -n "$CODE_BIN" ]]; then
      ext_line="$("$CODE_BIN" --list-extensions --show-versions 2>/dev/null | grep -i 'entelechy.entelechy-vscode@' || true)"
      printf '%s' "$ext_line" | grep -q "@$TARGET_VERSION" \
        || die "VS Code extension version mismatch: $ext_line"
      echo "vscode extension: $ext_line"
    fi
    echo "installed app   : $APP_DEST v$installed_plist"
    echo "backend health  : $health"
  fi
else
  step "Install skipped (--skip-install)"
fi

printf '\nRELEASE_OK version=%s\n' "$TARGET_VERSION"
