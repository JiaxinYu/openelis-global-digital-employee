#!/usr/bin/env bash
# 還原 apply_widget_ui.sh 做的備份（預設最近一次；或 ./rollback_widget_ui.sh <備份資料夾>）。不重啟容器。
# 環境變數：TARGET（預設 ~/astai-trial/fe-dist）、BACKUP_ROOT（預設 $TARGET 的上層/backups）
set -eu
TARGET="${TARGET:-$HOME/astai-trial/fe-dist}"; TARGET="${TARGET%/}"
BACKUP_ROOT="${BACKUP_ROOT:-$(dirname "$TARGET")/backups}"
BK="${1:-}"
[ -n "$BK" ] || { [ -f "$BACKUP_ROOT/.last_widget_ui_backup" ] && BK="$(cat "$BACKUP_ROOT/.last_widget_ui_backup")"; }
[ -n "$BK" ] && [ -f "$BK/index.html" ] || { echo "找不到備份（可傳入備份資料夾路徑）" >&2; exit 2; }
# 先移除這次 apply 新增的檔案，再把備份內容複製回去（index.html 內容寫回、保留 inode）
if [ -f "$BK/.added_by_widget_ui" ]; then
  while IFS= read -r rel; do [ -n "$rel" ] && rm -f "$TARGET/$rel"; done < "$BK/.added_by_widget_ui"
fi
find "$BK" -type f ! -name .added_by_widget_ui ! -name index.html -print0 | while IFS= read -r -d '' f; do
  rel="${f#"$BK/"}"; mkdir -p "$(dirname "$TARGET/$rel")"; cmp -s "$f" "$TARGET/$rel" 2>/dev/null || cp -p "$f" "$TARGET/$rel"
done
cat "$BK/index.html" > "$TARGET/index.html"
echo "已從 $BK 還原 $TARGET"
