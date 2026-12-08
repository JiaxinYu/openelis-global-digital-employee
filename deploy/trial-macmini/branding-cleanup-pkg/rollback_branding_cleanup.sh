#!/usr/bin/env bash
# 還原 apply_branding_cleanup.sh 做的備份（預設最近一次；或 ./rollback_branding_cleanup.sh <備份資料夾>）。不重啟容器。
# 同樣會取得部署鎖（DEPLOY_LOCK / LOCK_RETRY_SEC / LOCK_MAX_WAIT_SEC 同 apply）。結束碼：0 成功；2 找不到備份；5 取不到鎖
set -eu
PKG="$(cd "$(dirname "$0")" && pwd)"
. "$PKG/common.sh"
trap release_lock EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

BK="${1:-}"
if [ -z "$BK" ] && [ -f "$BACKUP_ROOT/.last_branding_cleanup_backup" ]; then BK="$(cat "$BACKUP_ROOT/.last_branding_cleanup_backup")"; fi
[ -n "$BK" ] && [ -f "$BK/index.html" ] || { echo "找不到備份（可傳入備份資料夾路徑）" >&2; exit 2; }
acquire_lock || exit 5

# 先移除這次 apply 新增的檔案，再把備份內容還原（index.html 以 cat 寫回，保留 inode）
if [ -f "$BK/.added_by_branding_cleanup" ]; then
  [ -n "$TARGET" ] && [ -d "$TARGET" ] || { echo "TARGET 無效：$TARGET" >&2; exit 2; }
  while IFS= read -r rel; do
    case "$rel" in ""|/*|*..*) continue;; esac   # 只處理 TARGET 底下的相對路徑
    rm -f "${TARGET:?}/$rel"
  done < "$BK/.added_by_branding_cleanup"
fi
find "$BK" -type f ! -name .added_by_branding_cleanup ! -name index.html | while IFS= read -r f; do
  rel="${f#"$BK/"}"; mkdir -p "$(dirname "$TARGET/$rel")"
  cmp -s "$f" "$TARGET/$rel" 2>/dev/null || cp -p "$f" "$TARGET/$rel"
done
cat "$BK/index.html" > "$TARGET/index.html"
echo "已從 $BK 還原 ${TARGET}（不重啟容器；請強制重新整理瀏覽器）"
