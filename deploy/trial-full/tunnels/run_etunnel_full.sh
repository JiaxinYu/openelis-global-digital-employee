#!/usr/bin/env bash
# oe-full 公開通道監督程序（etunnel，免帳號，outbound WebSocket over 443）
# tunnelmole 的 client 走 wss://service.tunnelmole.com:8083，box 的 egress proxy 在 2026-12-08 15:16 起擋掉非 443 埠，
# 所以改用 etunnel（wss://t.etun.uk/tunnel，443）。匿名方案每條 tunnel 3 小時到期 → 到期後會換成新網址。
# 每 30 秒經公開網址打 /login，連續 3 次非 200 就重啟 etunnel；網址寫入 logs/current_url.txt。
# 網址變了就重啟 front_proxy.mjs，讓它用新的公開主機名改寫 OE 的 302 Location。
TRIAL_DIR="$(cd "$(dirname "$0")/.." && pwd)"; cd "$TRIAL_DIR" || exit 1
ET_BIN="${ET_BIN:-$PWD/tunnels/etunnel/node_modules/.bin/etunnel}"
PORT="${FRONT_PORT:-18082}"
LOG=logs/etunnel.log
while true; do
  START_LINE=$(wc -l < "$LOG" 2>/dev/null || echo 0)
  echo "$(date) [supervisor-etunnel] starting etunnel $PORT" >> "$LOG"
  "$ET_BIN" "$PORT" >> "$LOG" 2>&1 &
  EP=$!
  URL=""
  for _ in $(seq 1 30); do
    sleep 1
    URL=$(tail -n +"$((START_LINE+1))" "$LOG" | grep -oE "TUNNEL_URL: https://[a-z0-9-]+\.t\.etun\.uk" | tail -1 | awk '{print $2}')
    [ -n "$URL" ] && break
  done
  if [ -n "$URL" ]; then
    OLD=$(cat logs/current_url.txt 2>/dev/null)
    echo "$URL" > logs/current_url.txt
    echo "$(date) [supervisor-etunnel] url=$URL" >> "$LOG"
    if [ "$URL" != "$OLD" ]; then
      FP=$(pgrep -f "node $PWD/front_proxy.mjs")
      [ -n "$FP" ] && kill $FP
      sleep 1
      FULL_FRONT_SSE=off setsid nohup node "$PWD/front_proxy.mjs" >> logs/front_proxy.log 2>&1 < /dev/null &
      echo "$(date) [supervisor-etunnel] front_proxy restarted for new public host" >> "$LOG"
    fi
  fi
  fails=0
  while kill -0 $EP 2>/dev/null; do
    sleep 30
    code=$(curl -s -m 20 -o /dev/null -w "%{http_code}" "$URL/login")
    if [ "$code" = "200" ]; then fails=0; else fails=$((fails+1)); echo "$(date) [supervisor-etunnel] public check $code (fails=$fails)" >> "$LOG"; fi
    if [ $fails -ge 3 ]; then echo "$(date) [supervisor-etunnel] public URL unhealthy x3 → restart etunnel" >> "$LOG"; kill $EP 2>/dev/null; break; fi
  done
  wait $EP 2>/dev/null
  echo "$(date) [supervisor-etunnel] etunnel exited; restart in 5s" >> "$LOG"
  sleep 5
done
