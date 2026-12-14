#!/bin/bash
# deploy-medgemma-trial_v2: starts apply.sh in the background with nohup and returns at once (bash 3.2 / macOS).   cd ~ && /bin/bash deploy-medgemma-trial_v2/start.sh
# Log: ~/astai-trial/logs/medgemma_1214_<ts>.log (pointer medgemma_1214_latest.log), pid: ~/astai-trial/logs/medgemma_1214.pid ; then wait.sh N.
HERE="$(cd "$(dirname "$0")" && pwd)"; T="${ASTAI_DIR:-$HOME/astai-trial}"
[ -d "$T" ] || { echo "STOP: $T does not exist (ASTAI_DIR?)"; exit 2; }
mkdir -p "$T/logs" || exit 2
TS="$(date +%Y%m%d-%H%M%S)"; L="$T/logs/medgemma_1214_$TS.log"
echo "$L" > "$T/logs/medgemma_1214_latest.log"; : > "$L"
[ -f "$T/logs/medgemma_1214_result.json" ] && mv -f "$T/logs/medgemma_1214_result.json" "$T/logs/medgemma_1214_result.prev.json"      # wait.sh never shows an EARLIER result
OW_BG=1 OW_LOG="$L" nohup /bin/bash "$HERE/apply.sh" > "$L" 2>&1 < /dev/null &
echo $! > "$T/logs/medgemma_1214.pid"
sleep 2
echo "started apply.sh (deploy-medgemma-trial_v2) pid=$(cat "$T/logs/medgemma_1214.pid") log=$L"
