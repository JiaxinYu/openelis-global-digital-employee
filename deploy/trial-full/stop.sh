#!/usr/bin/env bash
# oe-full 停止並清乾淨（注意：compose down -v 會刪除本站 DB volume，所有 OE 內的資料都會消失；合成資料下次 start.sh 會重新載入）：公開通道 → front proxy → compose -p oe-full down -v → 本站 iptables 規則 →（若 box 上已無其他容器）dockerd
# 只處理本資料夾（TRIAL_DIR）啟動的通道、front proxy 與 compose 專案 oe-full；不會動到其他試用站的容器、通道或 iptables 規則。
set -u
# shellcheck source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$TRIAL_DIR" || exit 1

# 找出指令列或 cwd 屬於本資料夾的程序
pids_here(){ # $1 = 指令列關鍵字
  local p
  for p in $(pgrep -f "$1"); do
    [ "$p" = "$$" ] && continue
    if tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -qF "$TRIAL_DIR/" || [ "$(readlink "/proc/$p/cwd" 2>/dev/null)" = "$TRIAL_DIR" ]; then
      echo "$p"
    fi
  done
}
# 1) 通道監督程序與 tunnelmole
for p in $(pids_here "run_tmole_full.sh"); do kill "$p" && log "stopped tunnelmole supervisor pid $p"; done
for p in $(pids_here "tunnelmole"); do [ "$(readlink "/proc/$p/cwd" 2>/dev/null)" = "$TRIAL_DIR" ] && kill "$p" && log "stopped tunnelmole client pid $p"; done
for p in $(pids_here "run_etunnel_full.sh"); do kill "$p" && log "stopped etunnel supervisor pid $p"; done
for p in $(pgrep -f "node_modules/.bin/etunnel"); do
  case "$(readlink "/proc/$p/cwd" 2>/dev/null)" in "$TRIAL_DIR"/*) kill "$p" && log "stopped etunnel client pid $p";; esac
done
# 2) front proxy
for p in $(pids_here "front_proxy.mjs"); do kill "$p" && log "stopped front_proxy.mjs pid $p"; done
# 3) 容器與 volume
if $DOCKER info >/dev/null 2>&1; then
  for c in "${COMPOSE_PROJECT}-digital-employee-api-1" "${COMPOSE_PROJECT}-de-bridge-1" "${COMPOSE_PROJECT}-oe.openelis.org-1"; do
    # shellcheck disable=SC2024
    $DOCKER logs "$c" > "logs/container_${c}.log" 2>&1 || true
  done
  if [ -f .env ]; then
    compose down -v >/dev/null 2>&1 && log "compose -p $COMPOSE_PROJECT down -v done"
  else
    DUMMY_ENV="$(mktemp)"; printf 'OE_TAG=x\nADMIN_PASSWORD=x\nOE_AGENT_RO_PASSWORD=x\nOE_AGENT_APP_PASSWORD=x\nBRIDGE_SHARED_SECRET=x\n' > "$DUMMY_ENV"   # down 只需要能解析 compose 檔
    $DOCKER compose -p "$COMPOSE_PROJECT" --env-file "$DUMMY_ENV" -f compose.full.yml down -v >/dev/null 2>&1 && log "compose -p $COMPOSE_PROJECT down -v done (no .env)"
    rm -f "$DUMMY_ENV"
  fi
fi
# 4) iptables
if [ -f bridge.txt ]; then BR=$(cat bridge.txt)
  if sudo iptables-legacy -C DOCKER-USER -i "$BR" -o "$BR" -j ACCEPT 2>/dev/null; then
    sudo iptables-legacy -D DOCKER-USER -i "$BR" -o "$BR" -j ACCEPT && log "REMOVED iptables-legacy DOCKER-USER rule for $BR"
  fi
  rm -f bridge.txt
fi
# 5) dockerd：只有「start.sh 啟動的」且已沒有任何執行中的容器時才停（主機原本就在跑的 dockerd 不動）
rm -f .admin_pw_applied    # DB volume 已刪，下次 start.sh 要重新設定 admin 密碼
if pgrep -x dockerd >/dev/null; then
  if [ ! -f .dockerd_started_by_trial ]; then log "dockerd left running (not started by trial-full)"
  elif [ -z "$($DOCKER ps -q 2>/dev/null)" ]; then sudo pkill -x dockerd; sleep 2; rm -f .dockerd_started_by_trial; log "stopped dockerd (started by trial-full, no containers left)"
  else log "dockerd left running (other containers still up)"; fi
fi
log "oe-full stopped. 映像（itechuw/*）保留在本機"
