#!/bin/bash
# 停止試用站（保留資料 volume）。會先停掉 launchd 監看；重開後用 start.sh --once（不會恢復監看）或 launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/pro.astai.trial.plist。加 --purge 會連資料一起刪（下次啟動重新從 dump 匯入）。
# 只停 launchd 監看與容器，不影響 OrbStack 其他東西。
cd "$(dirname "$0")"
export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH" DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
launchctl bootout gui/$(id -u)/pro.astai.trial 2>/dev/null && echo "launchd 監看已停（重開機後會再自動啟動；要永久停用：launchctl disable gui/$(id -u)/pro.astai.trial）"
if [ "$1" = "--purge" ]; then docker-compose --env-file .env -f compose.mac.yml down -v; rm -f db/.restored; else docker-compose --env-file .env -f compose.mac.yml down; fi
rm -f logs/current_url.txt; echo "已停止"
