#!/usr/bin/env bash
#
# Build the Entelechy backend sidecar with PyInstaller and install it into
# client/src-tauri/binaries/ using the Rust target-triple naming convention
# that Tauri requires for sidecars.
#
# Usage:
#   ./client/packaging/build_backend.sh            # use $PYTHON or python3
#   PYTHON=/path/to/venv/bin/python ./client/packaging/build_backend.sh
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLIENT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_ROOT="$(cd "$CLIENT_DIR/.." && pwd)"

PYTHON="${PYTHON:-python3}"
BUILD_DIR="$CLIENT_DIR/.build/pyinstaller"
DIST_DIR="$CLIENT_DIR/.build/dist"
BIN_DIR="$CLIENT_DIR/src-tauri/binaries"

echo "==> project root : $PROJECT_ROOT"
echo "==> python       : $PYTHON"
"$PYTHON" -c "import PyInstaller" 2>/dev/null || {
  echo "!! PyInstaller is not available in $PYTHON" >&2
  echo "   pip install pyinstaller" >&2
  exit 1
}

# ---------------------------------------------------------------------------
# Resolve the Rust target triple (Tauri sidecar naming requirement)
# ---------------------------------------------------------------------------
if command -v rustc >/dev/null 2>&1; then
  TARGET_TRIPLE="$(rustc -vV | awk '/^host:/ {print $2}')"
else
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64)  TARGET_TRIPLE="aarch64-apple-darwin" ;;
    Darwin-x86_64) TARGET_TRIPLE="x86_64-apple-darwin" ;;
    Linux-x86_64)  TARGET_TRIPLE="x86_64-unknown-linux-gnu" ;;
    Linux-aarch64) TARGET_TRIPLE="aarch64-unknown-linux-gnu" ;;
    # Git Bash / MSYS2 / Cygwin on Windows (x64)
    MINGW*|MSYS*|CYGWIN*) TARGET_TRIPLE="x86_64-pc-windows-msvc" ;;
    *) echo "!! cannot determine target triple; install rustup" >&2; exit 1 ;;
  esac
fi
echo "==> target triple: $TARGET_TRIPLE"

EXT=""
case "$TARGET_TRIPLE" in *windows*) EXT=".exe" ;; esac

# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------
cd "$PROJECT_ROOT"

# Incremental by default: PyInstaller diffs its TOC files and rebuilds only what
# changed, and `--noconfirm` overwrites the previous dist. Set CLEAN=1 for a
# from-scratch build (CI release builds should do this).
#
# Note we never pass PyInstaller's own `--clean`: it also wipes the shared
# bincache under ~/Library/Application Support/pyinstaller, which slows every
# subsequent build on the machine down for no benefit.
if [ "${CLEAN:-0}" = "1" ]; then
  echo "==> clean build (removing $BUILD_DIR and $DIST_DIR)"
  rm -rf "$BUILD_DIR" "$DIST_DIR"
fi

"$PYTHON" -m PyInstaller \
  --noconfirm \
  --distpath "$DIST_DIR" \
  --workpath "$BUILD_DIR" \
  "$SCRIPT_DIR/entelechy-backend.spec"

SRC_DIR="$DIST_DIR/entelechy-backend"
SRC="$SRC_DIR/entelechy-backend$EXT"
if [ ! -f "$SRC" ]; then
  echo "!! build produced no onedir executable at $SRC" >&2
  exit 1
fi

# Stage the onedir backend as a Tauri resource: src-tauri/backend/ is copied
# into Entelechy.app/Contents/Resources/backend/ at bundle time.
STAGE_DIR="$CLIENT_DIR/src-tauri/backend"
rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR"
cp -R "$SRC_DIR"/. "$STAGE_DIR/"
chmod +x "$STAGE_DIR/entelechy-backend$EXT"
touch "$STAGE_DIR/.gitkeep"
# Remove stale legacy onefile sidecar so we never accidentally ship/launch it.
rm -f "$BIN_DIR/entelechy-backend-$TARGET_TRIPLE$EXT" 2>/dev/null || true

# macOS: ad-hoc sign the main executable. PyInstaller signs collected dylibs;
# the enclosing .app bundle is deep-signed and verified by package_dmg.sh /
# release.sh after Tauri finishes bundling (plain resource directories cannot
# be codesigned directly).
if [[ "$TARGET_TRIPLE" == *apple-darwin* ]] && command -v codesign >/dev/null 2>&1; then
  codesign --force --sign - "$STAGE_DIR/entelechy-backend$EXT" >/dev/null
  codesign --verify --strict "$STAGE_DIR/entelechy-backend$EXT" >/dev/null \
    || { echo "!! backend executable signature verification failed" >&2; exit 1; }
fi

SIZE="$(du -sh "$STAGE_DIR" | awk '{print $1}')"
echo "==> sidecar ready (onedir): $STAGE_DIR/entelechy-backend$EXT ($SIZE)"

# ---------------------------------------------------------------------------
# Smoke test
# ---------------------------------------------------------------------------
PORT="${SMOKE_PORT:-18799}"
echo "==> smoke test on port $PORT"
"$STAGE_DIR/entelechy-backend$EXT" --port "$PORT" >/tmp/entelechy-sidecar-smoke.log 2>&1 &
PID=$!
trap 'kill "$PID" 2>/dev/null || true' EXIT

OK=0
BIN_VERSION=""
for _ in $(seq 1 120); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/tmp/entelechy-sidecar-health.json 2>/dev/null; then
    OK=1
    break
  fi
  sleep 0.5
done

if [ "$OK" = "1" ]; then
  BIN_VERSION="$(curl -fsS "http://127.0.0.1:$PORT/version" 2>/dev/null \
    | sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' || true)"
fi

kill "$PID" 2>/dev/null || true
trap - EXIT

# ---------------------------------------------------------------------------
# Version parity gate
# ---------------------------------------------------------------------------
# The frozen binary must report the same version as the working tree. A
# mismatch means PyInstaller packaged stale sources — exactly how a 0.5.35
# sidecar once shipped inside a 0.5.52 app, silently discarding several
# releases of gateway-compression fixes and leaking raw
# `Error -3 while decompressing data` to end users. Fail the build loudly
# rather than shipping a binary that lies about what it contains.
SRC_VERSION="$(sed -n 's/^__version__[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' entelechy/__init__.py)"

if [ "$OK" = "1" ] && [ "$SRC_VERSION" != "$BIN_VERSION" ]; then
  echo "!! version mismatch: source=$SRC_VERSION frozen=$BIN_VERSION" >&2
  echo "   The frozen sidecar does not match the working tree." >&2
  echo "   PyInstaller likely reused a stale cache — re-run with CLEAN=1." >&2
  exit 1
fi

if [ "$OK" = "1" ]; then
  echo "==> /health OK:"
  head -c 400 /tmp/entelechy-sidecar-health.json
  echo
  echo "==> version parity OK: source=$SRC_VERSION frozen=$BIN_VERSION"
  echo "SIDECAR_BUILD_OK"
else
  echo "!! sidecar did not answer /health, log follows:" >&2
  tail -40 /tmp/entelechy-sidecar-smoke.log >&2
  exit 1
fi
