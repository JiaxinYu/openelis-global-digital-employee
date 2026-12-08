#!/usr/bin/env bash
# 還原「數位醫檢師改名」：預設只把 index.html 內 astai-digital-mt-rename:begin/end 區塊移除，其他內容（含之後 guardrails 部署換掉的
# chunk 檔名、branding-cleanup 注入）原封不動 → 即使 apply 之後 index.html 又被別的部署改過，rollback 也不會把它們蓋回舊版。不重啟容器。
#   ./rollback_digital_mt_rename.sh                  移除注入區塊
#   RESTORE_BACKUP=1 ./rollback_digital_mt_rename.sh [備份檔]   改用「整份 index.html 備份還原」（預設最近一次備份；會蓋掉備份之後的其他 index.html 變更）
# 同樣會取得部署鎖（DEPLOY_LOCK / LOCK_RETRY_SEC / LOCK_MAX_WAIT_SEC 同 apply）。結束碼：0 成功；2 找不到備份／index.html；4 事後檢查失敗；5 取不到鎖
set -eu
PKG="$(cd "$(dirname "$0")" && pwd)"
. "$PKG/common.sh"
trap release_lock EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
MARK="astai-digital-mt-rename"

[ -f "$INDEX" ] || { echo "找不到 ${INDEX}" >&2; exit 2; }
BK="${1:-}"
if [ -z "$BK" ] && [ -f "$BACKUP_ROOT/.last_digital_mt_rename_backup" ]; then BK="$(cat "$BACKUP_ROOT/.last_digital_mt_rename_backup")"; fi
acquire_lock || exit 5

if [ "${RESTORE_BACKUP:-0}" = 1 ]; then
  [ -n "$BK" ] && [ -f "$BK" ] || { echo "找不到備份（可傳入備份檔路徑）" >&2; exit 2; }
  cat "$BK" > "$INDEX"   # 保留 inode
  echo "已用備份 ${BK} 整份還原 ${INDEX}（不重啟容器；請強制重新整理瀏覽器）"
  exit 0
fi

if ! grep -q "$MARK:begin" "$INDEX"; then echo "index.html 沒有 ${MARK} 區塊，無需還原"; exit 0; fi
TMP="$(mktemp "${TMPDIR:-/tmp}/astai-index.XXXXXX")"
trap 'rm -f "$TMP"; release_lock' EXIT
sed -e '/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/d' "$INDEX" > "$TMP"
if grep -q "$MARK" "$TMP"; then echo "移除後仍殘留 ${MARK} 字樣，未修改 index.html" >&2; exit 4; fi
cat "$TMP" > "$INDEX"   # 保留 inode / 權限
echo "已移除 ${MARK} 區塊（不重啟容器；請強制重新整理瀏覽器）"
if [ -n "$BK" ] && [ -f "$BK" ]; then
  if cmp -s "$BK" "$INDEX"; then echo "   index.html 與備份 ${BK} byte-identical"; else echo "   index.html 與備份不同：apply 之後 index.html 另有其他變更（已保留，這是預期行為）"; fi
fi
