#!/usr/bin/env bash
#
# Install / refresh the dedicated gateway runtime (com.entelechy.daemon).
#
# The IM conversational gateway (Feishu WS mode + WeChat iLink) used to run from
# the development repo's .venv, so the production desktop app and the gateway
# could drift apart when the repo moved or changed Python. This script builds a
# standalone venv under ~/.entelechy/gateway-venv from the current working tree,
# verifies its version matches the repo, and points the LaunchAgent at it.
#
# Idempotent: safe to re-run on every release; only the gateway daemon is
# restarted.
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON:-$ROOT/.venv/bin/python}"
VENV_DIR="${ENTELECHY_GATEWAY_VENV:-$HOME/.entelechy/gateway-venv}"
LABEL="com.entelechy.daemon"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/.config/entelechy"

# python3 -m venv needs a working interpreter; use the repo venv's python3.
PY_BASE="${PYVENV_PYTHON:-$PYTHON_BIN}"

[[ -x "$PY_BASE" ]] || { echo "ERROR: python interpreter not found: $PY_BASE" >&2; exit 1; }

echo "==> gateway venv: $VENV_DIR"
if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  "$PY_BASE" -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/python" -m pip install --upgrade pip wheel >/dev/null
"$VENV_DIR/bin/python" -m pip install "$ROOT[feishu]" \
  aiohttp PyYAML toml psutil PyPDF2 Pillow python-pptx openpyxl \
  numpy pandas matplotlib imageio-ffmpeg websocket-client

SRC_VERSION="$("$PY_BASE" -c 'from entelechy import __version__; print(__version__)')"
INSTALLED_VERSION="$("$VENV_DIR/bin/python" -c 'from entelechy import __version__; print(__version__)')"
if [[ "$SRC_VERSION" != "$INSTALLED_VERSION" ]]; then
  echo "ERROR: gateway runtime version mismatch: repo=$SRC_VERSION venv=$INSTALLED_VERSION" >&2
  exit 1
fi
echo "==> gateway runtime version: $INSTALLED_VERSION"

mkdir -p "$LOG_DIR"
# Regenerate the LaunchAgent pointing at the standalone venv (no secrets here;
# the daemon loads them from the shared config directory at runtime). Build in
# a temp file and atomically move into place so a failure never leaves a
# partially-written plist behind.
TMP_PLIST="$(mktemp)"
trap 'rm -f "$TMP_PLIST"' EXIT
printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
  '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' \
  '<plist version="1.0"><dict/></plist>' > "$TMP_PLIST"
/usr/libexec/PlistBuddy -c "Add :Label string $LABEL" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :ProgramArguments array" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :ProgramArguments:0 string $VENV_DIR/bin/entelechy" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :ProgramArguments:1 string daemon" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :RunAtLoad bool true" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :KeepAlive bool true" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :ProcessType string Background" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :ThrottleInterval integer 10" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :WorkingDirectory string $HOME" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :StandardOutPath string $LOG_DIR/daemon.log" "$TMP_PLIST" >/dev/null
/usr/libexec/PlistBuddy -c "Add :StandardErrorPath string $LOG_DIR/daemon.log" "$TMP_PLIST" >/dev/null
plutil -lint "$TMP_PLIST" >/dev/null

UID_NUM="$(id -u)"
launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
# bootout returns before the old daemon fully exits; wait so bootstrap does not
# fail with "5: Input/output error" on a job that is still unloading.
for _ in $(seq 1 40); do
  if ! pgrep -f "$VENV_DIR/bin/entelechy daemon" >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done
mv "$TMP_PLIST" "$PLIST"
trap - EXIT
chmod 644 "$PLIST"
if ! launchctl bootstrap "gui/$UID_NUM" "$PLIST" 2>/dev/null; then
  # Job may still be registered (or disabled); kickstart/load as fallback.
  launchctl kickstart "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
  if ! launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
    launchctl load -w "$PLIST" >/dev/null 2>&1 || true
  fi
fi
launchctl enable "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true

"$VENV_DIR/bin/entelechy" daemon --list || true
launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 \
  || { echo "ERROR: gateway LaunchAgent failed to load" >&2; exit 1; }

echo "GATEWAY_RUNTIME_OK version=$INSTALLED_VERSION"