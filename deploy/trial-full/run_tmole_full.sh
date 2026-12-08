#!/usr/bin/env bash
# oe-full 公開通道監督程序（tunnelmole，免帳號，WebSocket/443）
# tunnelmole 偶爾會「程序還在但公開網址回 404」→ 每 30 秒經公開網址打 /api/OpenELIS-Global/session，連續 3 次失敗就重啟（重啟後網址會變）。
# 目前網址寫在 logs/current_url.txt（gitignored）。
# tmole 執行檔：環境變數 TMOLE_BIN，預設 ./lt/node_modules/.bin/tmole（cd lt && npm install tunnelmole），否則用 PATH 上的 tmole。
# shellcheck source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$TRIAL_DIR" || exit 1
TMOLE_BIN="${TMOLE_BIN:-$TRIAL_DIR/lt/node_modules/.bin/tmole}"
command -v "$TMOLE_BIN" >/dev/null 2>&1 || TMOLE_BIN="tmole"
if ! command -v "$TMOLE_BIN" >/dev/null 2>&1; then
  echo "找不到 tmole：請在 $TRIAL_DIR/lt 執行 npm install tunnelmole，或設定 TMOLE_BIN" >&2
  exit 1
fi
while true; do
  echo "$(date) [supervisor-full] starting tmole $FRONT_PORT" >> logs/tunnelmole.log
  "$TMOLE_BIN" "$FRONT_PORT" >> logs/tunnelmole.log 2>&1 &
  TP=$!
  sleep 15
  URL=$(grep -o "https://[a-z0-9.-]*\.tunnelmole\.net" logs/tunnelmole.log | tail -1)
  echo "$URL" > logs/current_url.txt
  echo "$(date) [supervisor-full] url=$URL" >> logs/tunnelmole.log
  fails=0
  while kill -0 $TP 2>/dev/null; do
    sleep 30
    if curl -s -m 20 -o /dev/null -w "%{http_code}" "$URL/api/OpenELIS-Global/session" | grep -q 200; then fails=0; else fails=$((fails+1)); fi
    if [ $fails -ge 3 ]; then echo "$(date) [supervisor-full] public URL unhealthy x3 → restart tmole" >> logs/tunnelmole.log; kill $TP 2>/dev/null; break; fi
  done
  wait $TP 2>/dev/null
  echo "$(date) [supervisor-full] tmole exited; restart in 3s" >> logs/tunnelmole.log
  sleep 3
done
