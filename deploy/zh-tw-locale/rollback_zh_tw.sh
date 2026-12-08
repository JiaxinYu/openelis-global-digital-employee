#!/bin/bash
# 還原 apply_zh_tw.sh：只移除本包注入的兩個標記區塊、刪除本包新增的 chunk 與 DB 列（依 ledger 精準刪除）。不重啟容器。冪等。
#   /bin/bash ./rollback_zh_tw.sh
# 不會整份覆蓋 index.html（避免蓋掉其他部署包之後的修改）。結束碼：0 成功或本來就乾淨；2 前置條件不符；4 事後檢查失敗；5 取不到鎖
set -eu
PKG="$(cd "$(dirname "$0")" && pwd)"
. "$PKG/common.sh"
trap release_lock EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

[ -f "$INDEX" ] || { echo "找不到 $INDEX" >&2; exit 2; }
acquire_lock || exit 5

# ---- index.html：只移除標記區塊 ----
TMP="$(mktemp "${TMPDIR:-/tmp}/astai-index.XXXXXX")"
trap 'rm -f "$TMP" "${TMP}.n"; release_lock' EXIT
cat "$INDEX" > "$TMP"
removed=0
for m in "$MARK_A" "$MARK_B"; do
  if [ "$(cnt "<!-- ${m}:begin -->" "$TMP")" != 0 ]; then
    strip_block "$m" < "$TMP" > "${TMP}.n"; mv "${TMP}.n" "$TMP"; removed=$((removed+1))
  fi
done
if [ "$removed" != 0 ]; then cat "$TMP" > "$INDEX"; fi   # cat 寫回，保留 inode
echo "== index.html：移除 ${removed} 個區塊"

# ---- chunk：ledger 記錄的檔名＋本包內的檔名 ----
nch=0
CHUNKS=""
if [ -f "$LEDGER" ]; then CHUNKS="$(grep '^CH:' "$LEDGER" | cut -d: -f2 | sort -u || true)"; fi
PKGCH="$(cd "$PKG/files/assets" 2>/dev/null && ls messages-zh_TW-*.js 2>/dev/null || true)"
for c in $CHUNKS $PKGCH; do
  case "$c" in messages-zh_TW-*.js) ;; *) continue;; esac     # 只刪本包命名的檔案
  if [ -f "$TARGET/assets/$c" ]; then rm -f "$TARGET/assets/$c"; nch=$((nch+1)); fi
done
echo "== 已刪除本包新增的 chunk ${nch} 個"

# ---- DB：依 ledger 刪除本包插入的 id ----
SLIDS=""; LVIDS=""
if [ -f "$LEDGER" ]; then
  SLIDS="$(grep '^SL:' "$LEDGER" | cut -d: -f2 | sort -u | tr '\n' ',' | sed 's/,$//' || true)"
  LVIDS="$(grep '^LV:' "$LEDGER" | cut -d: -f2 | sort -u | tr '\n' ',' | sed 's/,$//' || true)"
fi
if [ -n "$SLIDS$LVIDS" ]; then
  echo 'select 1;' | psql_run >/dev/null 2>&1 || { echo "DB 容器 ${DB} 不能 psql；index/chunk 已還原，DB 未動，請修好 docker 後重跑本腳本" >&2; exit 2; }
  {
    echo "BEGIN;"
    [ -z "$LVIDS" ] || echo "DELETE FROM clinlims.localization_value WHERE locale = 'zh' AND id IN (${LVIDS});"
    [ -z "$SLIDS" ] || echo "DELETE FROM clinlims.supported_locale WHERE upper(replace(locale_code, '_', '-')) = 'ZH-TW' AND id IN (${SLIDS});"
    echo "COMMIT;"
  } | psql_run >/dev/null
  nlv=0; [ -z "$LVIDS" ] || nlv=$(echo "$LVIDS" | tr ',' '\n' | wc -l | tr -d ' ')
  echo "== DB：已刪除 supported_locale id（${SLIDS:-無}）與 localization_value ${nlv} 筆"
  mv "$LEDGER" "${LEDGER}.rolledback.$(date +%Y%m%d-%H%M%S)"
else
  echo "== DB：ledger 沒有本包新增的列，無需刪除"
fi

# ---- 檢查 ----
fail=0
[ "$(cnt "$MARK_A:" "$INDEX")" = 0 ] && [ "$(cnt "$MARK_B:" "$INDEX")" = 0 ] || { echo "   index.html 仍有注入區塊" >&2; fail=1; }
for c in $CHUNKS $PKGCH; do [ ! -f "$TARGET/assets/$c" ] || { echo "   chunk 仍存在：$c" >&2; fail=1; }; done
if [ "$fail" != 0 ]; then echo "rollback 檢查失敗" >&2; exit 4; fi
echo "完成。請強制重新整理瀏覽器（Cmd+Shift+R）。"
