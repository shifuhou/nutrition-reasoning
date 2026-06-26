#!/usr/bin/env bash
# Start the Nutrition Reasoning web UI in the background.
#   ./start.sh            # uses WEB_PORT below
#   WEB_PORT=12345 ./start.sh
set -uo pipefail

################################
# Configurable
################################
WEB_PORT="${WEB_PORT:-39247}"        # uncommon port, avoids clashing with common services
WEB_HOST="${WEB_HOST:-127.0.0.1}"    # bind localhost only, not exposed externally

################################
# Internal
################################
BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
LOGDIR="$BASE_DIR/logs"
LOGFILE="$LOGDIR/web.log"
PIDFILE="$BASE_DIR/web_${WEB_PORT}.pid"
mkdir -p "$LOGDIR"

# Python: 优先项目 venv,其次 python3,最后 python(跨 macOS/Linux)
if [ -n "${PYTHON:-}" ]; then :;
elif [ -x "$BASE_DIR/.venv/bin/python" ]; then PYTHON="$BASE_DIR/.venv/bin/python";
elif command -v python3 >/dev/null 2>&1; then PYTHON="python3";
else PYTHON="python"; fi

# 端口占用检测:macOS 用 lsof,Linux 用 ss(可移植)
port_in_use() {
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"$1" -sTCP:LISTEN 2>/dev/null | tail -n +2
  elif command -v ss >/dev/null 2>&1; then
    ss -ltnp 2>/dev/null | grep ":$1 "
  fi
}

echo "==================================================="
echo " Starting Nutrition Reasoning Web UI"
echo "==================================================="

# Already running?
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "[start] already running (PID $(cat "$PIDFILE")) -> http://127.0.0.1:$WEB_PORT"
  exit 0
fi

# Port already taken by another process?
INUSE="$(port_in_use "$WEB_PORT" | head -1)"
if [ -n "$INUSE" ]; then
  echo "[start] WARNING: port $WEB_PORT is already in use; run ./stop.sh or change WEB_PORT."
  echo "        $INUSE"
  exit 1
fi

cd "$BASE_DIR"
WEB_PORT="$WEB_PORT" WEB_HOST="$WEB_HOST" \
  nohup "$PYTHON" -m web.server "$WEB_PORT" "$WEB_HOST" >>"$LOGFILE" 2>&1 &
PID=$!
echo "$PID" > "$PIDFILE"

# Wait for it to come up (~30s max; the first run builds the graph).
for i in $(seq 1 60); do
  if grep -q "serving on" "$LOGFILE" 2>/dev/null; then break; fi
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "[start] FAILED: process exited, see log:"; tail -n 20 "$LOGFILE"; rm -f "$PIDFILE"; exit 1
  fi
  sleep 0.5
done

echo "[start] OK, started (PID $PID)"
echo "[start]    URL:   http://127.0.0.1:$WEB_PORT"
echo "[start]    log:   $LOGFILE"
echo "[start]    stop:  ./stop.sh"
