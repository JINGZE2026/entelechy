#!/usr/bin/env bash
#
# Build the Entelechy Windows desktop installer (NSIS + MSI) on a Windows
# machine. Run from Git Bash / MSYS2 — the same shell used by the CI
# `windows-latest` runner.
#
# Prerequisites (see client/BUILD_AND_DISTRIBUTE.md §1):
#   * Git for Windows (Git Bash)
#   * Visual Studio Build Tools: "Desktop development with C++" (MSVC + Windows SDK)
#   * Rust stable toolchain (MSVC host) + the `x86_64-pc-windows-msvc` target
#   * Node.js ≥ 18 (npm)
#   * Python 3.10+ with PyInstaller (the sidecar is frozen from source here)
#
# Usage:
#   ./client/packaging/package_windows.sh            # normal release build
#   CLEAN=0 ./client/packaging/package_windows.sh    # incremental PyInstaller
#
# Output (relative to the repository root):
#   client/src-tauri/target/release/bundle/nsis/*-setup.exe
#   client/src-tauri/target/release/bundle/msi/*.msi
#   client/dist-windows/            (copies of the above, easy to find)
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLIENT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_ROOT="$(cd "$CLIENT_DIR/.." && pwd)"

echo "==> project root : $PROJECT_ROOT"
echo "==> shell        : $SHELL ($(uname -s))"

# ---------------------------------------------------------------------------
# 0. Environment sanity checks
# ---------------------------------------------------------------------------
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) : ;;
  *)
    echo "!! this script targets Windows (run inside Git Bash / MSYS2)." >&2
    echo "   On macOS/Linux use the platform's own packaging script." >&2
    exit 1
    ;;
esac

command -v node >/dev/null 2>&1 || { echo "!! node not found (Node ≥ 18)" >&2; exit 1; }
command -v npm  >/dev/null 2>&1 || { echo "!! npm not found" >&2; exit 1; }
command -v rustc >/dev/null 2>&1 || { echo "!! rustc not found (rustup MSVC toolchain)" >&2; exit 1; }
command -v cargo >/dev/null 2>&1 || { echo "!! cargo not found" >&2; exit 1; }

PYTHON="${PYTHON:-python}"
"$PYTHON" -c "import PyInstaller" 2>/dev/null || {
  echo "!! PyInstaller not available in $PYTHON" >&2
  echo "   python -m pip install pyinstaller" >&2
  exit 1
}

# MSVC linker check: `cargo` needs link.exe on PATH for the msvc target.
# We don't hard-fail here (the rustup MSVC toolchain may already be linked),
# but we warn loudly because a missing MSVC is the #1 Windows build failure.
if ! cargo rustc --version >/dev/null 2>&1; then
  echo "!! cargo cannot invoke rustc — broken toolchain" >&2
  exit 1
fi
HOST_TRIPLE="$(rustc -vV | awk '/^host:/ {print $2}')"
echo "==> rust host     : $HOST_TRIPLE"
case "$HOST_TRIPLE" in
  x86_64-pc-windows-msvc|aarch64-pc-windows-msvc) : ;;
  *)
    echo "!! host triple is '$HOST_TRIPLE', expected a *-windows-msvc target." >&2
    echo "   Install: rustup toolchain install stable-msvc" >&2
    exit 1
    ;;
esac

# ---------------------------------------------------------------------------
# 1. Backend sidecar (PyInstaller) — includes the version-parity gate
# ---------------------------------------------------------------------------
cd "$PROJECT_ROOT"
echo "==> building backend sidecar (CLEAN=${CLEAN:-1})"
CLEAN="${CLEAN:-1}" "$SCRIPT_DIR/build_backend.sh"

# ---------------------------------------------------------------------------
# 2. Frontend dependencies (skip if already installed)
# ---------------------------------------------------------------------------
cd "$CLIENT_DIR"
if [ ! -d node_modules ] || [ ! -f node_modules/.bin/tauri ]; then
  echo "==> installing frontend dependencies"
  npm install
fi

# ---------------------------------------------------------------------------
# 3. Tauri build (NSIS installer + MSI + raw exe)
# ---------------------------------------------------------------------------
# env -u NODE_OPTIONS guards against a managed Node that injects NODE_OPTIONS
# incompatible with Vite/Tauri (mirrors the macOS release flow).
echo "==> tauri build (bundle: app + nsis + msi)"
env -u NODE_OPTIONS npm run tauri -- build

# ---------------------------------------------------------------------------
# 4. Collect artifacts
# ---------------------------------------------------------------------------
OUT_DIR="$CLIENT_DIR/dist-windows"
BUNDLE_DIR="$CLIENT_DIR/src-tauri/target/release/bundle"
mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR"/*.exe "$OUT_DIR"/*.msi 2>/dev/null || true

copied=0
if [ -d "$BUNDLE_DIR/nsis" ]; then
  cp "$BUNDLE_DIR"/nsis/*-setup.exe "$OUT_DIR"/ 2>/dev/null && copied=1
fi
if [ -d "$BUNDLE_DIR/msi" ]; then
  cp "$BUNDLE_DIR"/msi/*.msi "$OUT_DIR"/ 2>/dev/null || true
fi
# Raw exe (bundle target "app") is also useful for portable runs.
if [ -f "$BUNDLE_DIR/app/Entelechy.exe" ]; then
  cp "$BUNDLE_DIR/app/Entelechy.exe" "$OUT_DIR"/Entelechy-portable.exe
fi

if [ "$copied" = "0" ] && [ ! -f "$BUNDLE_DIR/app/Entelechy.exe" ]; then
  echo "!! no bundle artifacts found under $BUNDLE_DIR" >&2
  exit 1
fi

echo
echo "==> Windows artifacts:"
ls -lh "$OUT_DIR" | tail -n +2
echo
echo "PACKAGE_WINDOWS_OK"
