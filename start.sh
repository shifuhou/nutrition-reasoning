#!/usr/bin/env bash
# Start the Nutrition Reasoning web UI in the background.
#   ./start.sh            # uses WEB_PORT below
#   WEB_PORT=12345 ./start.sh
set -uo pipefail

################################
# 可改参数
################################
WEB_PORT="${WEB_PORT:-39247}"        # 偏僻端口,避免和常见服务撞
WEB_HOST="${WEB_HOST:-127.0.0.1}"    # 只绑本机,不对外暴露

################################
# 内部变量
################################
BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
LOGDIR="$BASE_DIR/logs"
LOGFILE="$LOGDIR/web.log"
PIDFILE="$BASE_DIR/web_${WEB_PORT}.pid"
mkdir -p "$LOGDIR"

echo "==================================================="
echo " 启动 Nutrition Reasoning Web UI"
echo "==================================================="

# 已在运行?
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "[start] 已在运行 (PID $(cat "$PIDFILE")) -> http://127.0.0.1:$WEB_PORT"
  exit 0
fi

# 端口被别的进程占用?
INUSE="$(ss -ltnp 2>/dev/null | grep ":$WEB_PORT " | head -1)"
if [ -n "$INUSE" ]; then
  echo "[start] ⚠️  端口 $WEB_PORT 已被占用,先 ./stop.sh 或换 WEB_PORT。"
  echo "        $INUSE"
  exit 1
fi

cd "$BASE_DIR"
WEB_PORT="$WEB_PORT" WEB_HOST="$WEB_HOST" \
  nohup python -m web.server "$WEB_PORT" "$WEB_HOST" >>"$LOGFILE" 2>&1 &
PID=$!
echo "$PID" > "$PIDFILE"

# 等它起来(最多 ~30s,首次要构建图)
for i in $(seq 1 60); do
  if grep -q "serving on" "$LOGFILE" 2>/dev/null; then break; fi
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "[start] ❌ 进程退出了,看日志:"; tail -n 20 "$LOGFILE"; rm -f "$PIDFILE"; exit 1
  fi
  sleep 0.5
done

echo "[start] ✅ 已启动 (PID $PID)"
echo "[start]    地址:   http://127.0.0.1:$WEB_PORT"
echo "[start]    日志:   $LOGFILE"
echo "[start]    停止:   ./stop.sh"
