#!/bin/bash
# Starts apply.sh in the background with nohup and returns at once (bash 3.2 / macOS).   cd ~ && /bin/bash deploy-ui-1211_v3/start.sh
# Log: ~/astai-trial/logs/ui_1211_<ts>.log (pointer file ui_1211_latest.log), pid: ~/astai-trial/logs/ui_1211.pid ; then use wait.sh N.
HERE="$(cd "$(dirname "$0")" && pwd)"; T="${ASTAI_DIR:-$HOME/astai-trial}"; [ "${PROFILE:-mac}" = box ] && T="${ASTAI_DIR:-/workspace/trial-site-full}"
[ -d "$T" ] || { echo "STOP: $T does not exist (ASTAI_DIR?)"; exit 2; }
mkdir -p "$T/logs" || exit 2
TS="$(date +%Y%m%d-%H%M%S)"; L="$T/logs/ui_1211_$TS.log"
echo "$L" > "$T/logs/ui_1211_latest.log"; : > "$L"
[ -f "$T/logs/ui_1211_result.json" ] && mv -f "$T/logs/ui_1211_result.json" "$T/logs/ui_1211_result.prev.json"      # wait.sh then never shows the result of an EARLIER run
OW_BG=1 OW_LOG="$L" nohup /bin/bash "$HERE/apply.sh" > "$L" 2>&1 < /dev/null &
echo $! > "$T/logs/ui_1211.pid"
sleep 2
echo "started apply.sh pid=$(cat "$T/logs/ui_1211.pid") log=$L"
