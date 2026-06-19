#!/usr/bin/env bash
# Stop the Nutrition Reasoning web UI started by ./start.sh
set -uo pipefail

WEB_PORT="${WEB_PORT:-39247}"
BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
PIDFILE="$BASE_DIR/web_${WEB_PORT}.pid"

echo "==================================================="
echo " 关闭 Nutrition Reasoning Web UI"
echo "==================================================="

stopped=0
# 1) 按 PID 文件停
if [ -f "$PIDFILE" ]; then
  PID="$(cat "$PIDFILE")"
  if kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null && sleep 1
    kill -0 "$PID" 2>/dev/null && kill -9 "$PID" 2>/dev/null || true
    echo "[stop] 已停 PID $PID"; stopped=1
  fi
  rm -f "$PIDFILE"
fi

# 2) 兜底:释放端口(防止 PID 文件丢失后端口被占)
P="$(ss -ltnp 2>/dev/null | grep ":$WEB_PORT " | grep -oE 'pid=[0-9]+' | head -1 | cut -d= -f2)"
if [ -n "${P:-}" ]; then
  kill -9 "$P" 2>/dev/null || true
  echo "[stop] 释放端口 $WEB_PORT (PID $P)"; stopped=1
fi

[ "$stopped" -eq 0 ] && echo "[stop] 没有在运行的实例。" || echo "[stop] ✅ 完成。"
