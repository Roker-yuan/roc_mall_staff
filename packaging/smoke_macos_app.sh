#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP="${1:-$REPO/packaging/out/StaffDeck.app}"
APP="$(cd "$APP" && pwd)"
EXECUTABLE="$APP/Contents/MacOS/staffdeck"
PORT="${STAFFDECK_SMOKE_PORT:-}"
DATA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/staffdeck-macos-smoke.XXXXXX")"
LAUNCHER_LOG="$DATA_DIR/launcher.log"
HEALTH_RESPONSE="$DATA_DIR/health.json"
PID=""

dump_logs() {
  echo "==> macOS packaged-app smoke logs" >&2
  if [ -s "$LAUNCHER_LOG" ]; then
    tail -n 200 "$LAUNCHER_LOG" >&2
  fi
  if [ -d "$DATA_DIR/logs" ]; then
    while IFS= read -r log_file; do
      echo "--- $log_file" >&2
      tail -n 200 "$log_file" >&2
    done < <(find "$DATA_DIR/logs" -type f -print)
  fi
}

cleanup() {
  local app_pid
  app_pid="$(sed -nE 's/.*Runtime started .* pid=([0-9]+)$/\1/p' "$DATA_DIR/logs/staffdeck.log" 2>/dev/null | head -n 1 || true)"
  if [ -n "$app_pid" ] && ps -p "$app_pid" -o command= | grep -Fq -- "$EXECUTABLE"; then
    kill "$app_pid" 2>/dev/null || true
  fi
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
  fi
  rm -rf "$DATA_DIR"
}
trap cleanup EXIT

if [ ! -x "$EXECUTABLE" ]; then
  echo "Packaged macOS executable not found: $EXECUTABLE" >&2
  exit 1
fi

if [ -z "$PORT" ]; then
  PORT="$(python3 - <<'PY'
import socket

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"
fi

echo "==> Smoke-testing packaged macOS app ($(uname -m))"
/usr/bin/open -n -W -a "$APP" \
  --env PATH=/usr/bin:/bin:/usr/sbin:/sbin \
  --env STAFFDECK_HEADLESS=0 --env STAFFDECK_VERIFY_SHOP_COLLECTOR=1 \
  --env "ULTRARAG_DATA_DIR=$DATA_DIR" --env "ULTRARAG_PORT=$PORT" \
  --env "ULTRARAG_PORT_RANGE_START=$PORT" --env "ULTRARAG_PORT_RANGE_END=$PORT" \
  >"$LAUNCHER_LOG" 2>&1 &
PID=$!

for _ in $(seq 1 90); do
  if ! kill -0 "$PID" 2>/dev/null; then
    wait "$PID" || true
    echo "Packaged macOS app exited before becoming healthy" >&2
    dump_logs
    exit 1
  fi
  if curl --fail --silent --show-error \
    "http://127.0.0.1:$PORT/api/health" >"$HEALTH_RESPONSE" 2>/dev/null; then
    if grep -Eq '"status"[[:space:]]*:[[:space:]]*"ok"' "$HEALTH_RESPONSE" &&
       grep -q 'macOS desktop window loaded StaffDeck' "$DATA_DIR/logs/staffdeck.log" &&
       grep -q 'Packaged collector probe passed: douyin' "$DATA_DIR/logs/staffdeck.log" &&
       grep -q 'Packaged collector probe passed: jd' "$DATA_DIR/logs/staffdeck.log" &&
       grep -q 'Packaged collector probe passed: pinduoduo' "$DATA_DIR/logs/staffdeck.log" &&
       grep -q 'Packaged collector probe passed: tmall' "$DATA_DIR/logs/staffdeck.log" &&
       grep -q 'Packaged native Qianniu frameworks probe passed' "$DATA_DIR/logs/staffdeck.log"; then
      echo "OK: The native macOS window is healthy and all bundled collectors rendered a page ($(uname -m))"
      exit 0
    fi
  fi
  sleep 1
done

echo "The native macOS window or a bundled shop collector did not start in time" >&2
dump_logs
exit 1
