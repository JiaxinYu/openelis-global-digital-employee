#!/bin/bash
# AST.AI 試用站（Mac mini）啟動：冪等。launchd（pro.astai.trial）登入後會呼叫，結束前進入網址監看迴圈。
#   ./start.sh          啟動並持續監看（launchd 用）
#   ./start.sh --once   啟動、寫好網址後就結束（手動用）
cd "$(dirname "$0")"; D=$PWD
export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:/usr/bin:/bin:/usr/sbin:/sbin" DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
mkdir -p "$D/logs"
LOG=$D/logs/start.log; log(){ echo "$(date '+%F %T') $*" >> "$LOG"; }
C="docker-compose --env-file .env -f compose.mac.yml"
log "start.sh begin"
open -g -a OrbStack 2>/dev/null
for i in $(seq 1 90); do docker info >/dev/null 2>&1 && break; sleep 5; done
docker info >/dev/null 2>&1 || { log "docker not ready after 7.5 min"; exit 1; }
set -a; . ./.env; set +a
$C up -d certs db.openelis.org >>"$LOG" 2>&1
for i in $(seq 1 60); do [ "$(docker inspect -f '{{.State.Health.Status}}' oe-full-db.openelis.org-1 2>/dev/null)" = healthy ] && break; sleep 5; done
# 第一次：匯入 box 的合成資料（pg_dump），之後不再動
if [ ! -f "$D/db/.restored" ]; then
  log "restoring synthetic DB from db/clinlims.dump"
  docker exec oe-full-db.openelis.org-1 psql -U admin -d postgres -q -f /restore/roles.sql >>"$LOG" 2>&1
  docker exec oe-full-db.openelis.org-1 psql -U admin -d postgres -v ON_ERROR_STOP=1 -qc "DROP DATABASE IF EXISTS clinlims" >>"$LOG" 2>&1 &&
  docker exec oe-full-db.openelis.org-1 pg_restore -U admin -d postgres -C /restore/clinlims.dump >>"$LOG" 2>&1
  n=$(docker exec oe-full-db.openelis.org-1 psql -U admin -d clinlims -Atc "select count(*) from clinlims.sample where accession_number like 'SIM26-%'" 2>/dev/null)
  if [ "${n:-0}" -gt 0 ]; then touch "$D/db/.restored"; log "DB restored: $n SIM26 samples"; else log "DB restore FAILED"; exit 1; fi
fi
$C up -d >>"$LOG" 2>&1 || $C up -d --build >>"$LOG" 2>&1
# AST.AI logo 檔在容器內（不在 volume）→ 每次啟動都複製進去；DB 端的品牌設定已在 dump 裡
W=oe-full-oe.openelis.org-1
docker exec -u 0 $W sh -c 'mkdir -p /var/lib/openelis-global/branding && chown tomcat_admin:tomcat /var/lib/openelis-global/branding' &&
docker cp ../trial-full/branding/astai_logo_badge.png $W:/var/lib/openelis-global/branding/astai-header-logo.png &&
docker cp ../trial-full/branding/astai_logo_blue_transparent.png $W:/var/lib/openelis-global/branding/astai-login-logo.png &&
docker exec -u 0 $W sh -c 'chown tomcat_admin:tomcat_admin /var/lib/openelis-global/branding/astai-*.png && chmod 640 /var/lib/openelis-global/branding/astai-*.png' && log "branding logos copied"
# 固定網址（named tunnel astai-trial）。原本 quick tunnel 從 log 抓 trycloudflare 網址的邏輯已移除（備份 start.quick.sh.bak）
PUBLIC_URL=https://trial.astai.me
echo "$PUBLIC_URL" > logs/current_url.txt; log "public URL $PUBLIC_URL"
[ "$1" = "--once" ] && { cat logs/current_url.txt; exit 0; }
# 監看（每 60 秒）：公開網址連續 5 次（5 分鐘）失敗，或 cloudflared 連續 3 次沒有已註冊的連線，就重開 cloudflared（網址不變）
fail=0; cfdown=0
while true; do
  sleep 60
  [ "$(cat logs/current_url.txt 2>/dev/null)" = "$PUBLIC_URL" ] || { echo "$PUBLIC_URL" > logs/current_url.txt; log "current_url.txt restored"; }
  code=$(curl -s -o /dev/null -m 20 -w '%{http_code}' "$PUBLIC_URL/login")
  if [ "$code" = 200 ]; then fail=0; else fail=$((fail+1)); log "public check $code (fail $fail)"; fi
  if docker logs --since 3m oe-full-cloudflared-1 2>&1 | grep -q 'Unregistered tunnel connection\|Lost connection\|no more connections'; then cfdown=$((cfdown+1)); else cfdown=0; fi
  if [ $fail -ge 5 ] || [ $cfdown -ge 3 ]; then docker restart oe-full-cloudflared-1 >/dev/null 2>&1; log "cloudflared restarted (fail=$fail cfdown=$cfdown)"; fail=0; cfdown=0; sleep 20; fi
done
