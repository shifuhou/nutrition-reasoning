#!/usr/bin/env bash
# Stop the Nutrition Reasoning web UI started by ./start.sh
set -uo pipefail

WEB_PORT="${WEB_PORT:-39247}"
BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
PIDFILE="$BASE_DIR/web_${WEB_PORT}.pid"

echo "==================================================="
echo " Stopping Nutrition Reasoning Web UI"
echo "==================================================="

stopped=0
# 1) Stop via the PID file.
if [ -f "$PIDFILE" ]; then
  PID="$(cat "$PIDFILE")"
  if kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null && sleep 1
    kill -0 "$PID" 2>/dev/null && kill -9 "$PID" 2>/dev/null || true
    echo "[stop] stopped PID $PID"; stopped=1
  fi
  rm -f "$PIDFILE"
fi

# 2) Fallback: free the port if the PID file was lost (lsof on macOS, ss on Linux).
if command -v lsof >/dev/null 2>&1; then
  P="$(lsof -nP -iTCP:"$WEB_PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)"
else
  P="$(ss -ltnp 2>/dev/null | grep ":$WEB_PORT " | grep -oE 'pid=[0-9]+' | head -1 | cut -d= -f2)"
fi
if [ -n "${P:-}" ]; then
  kill -9 "$P" 2>/dev/null || true
  echo "[stop] freed port $WEB_PORT (PID $P)"; stopped=1
fi

[ "$stopped" -eq 0 ] && echo "[stop] nothing was running." || echo "[stop] done."
