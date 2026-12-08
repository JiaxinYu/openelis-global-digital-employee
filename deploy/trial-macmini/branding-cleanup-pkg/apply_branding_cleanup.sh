#!/usr/bin/env bash
# 在 Mac mini 執行：把「品牌清理」delta 套進 ~/astai-trial/fe-dist（bind mount，不重啟任何容器）。
#   ./apply_branding_cleanup.sh            套用
#   DRY_RUN=1 ./apply_branding_cleanup.sh  只顯示會做什麼（不取鎖、不改任何檔案）
# 四件事：① favicon 改透明檔（icon / apple-touch-icon / 新 manifest）；② header 與登入頁 logo 不再掉回 OpenELIS 圖示
#         （注入 script 在 prototype 層攔截 img src，瀏覽器不會對 openelis_logo 發請求）；
#         ③ 右下角數位醫檢師 launcher 放大一倍（面板上移避免重疊）；
#         ④ 同名保底：replace/ 內的檔案（images/openelis_logo.png、openelis_logo_full.png、favicon-16x16.png）覆寫 fe-dist 內
#            「已存在」的同名檔（不存在就略過）；原檔隨整份 fe-dist 備份，rollback 會還原。
# 環境變數：ASTAI_ROOT（預設 ~/astai-trial）、TARGET（預設 $ASTAI_ROOT/fe-dist）、BACKUP_ROOT（預設 $ASTAI_ROOT/backups）、
#           DEPLOY_LOCK（預設 $ASTAI_ROOT/.deploy.lock）、LOCK_RETRY_SEC（15）、LOCK_MAX_WAIT_SEC（600）
# 只在現有 index.html 上局部修改（locale / SSE / hide-login-notice / google 登入注入原封不動）；冪等；不讀、不印任何機密。
# 結束碼：0 成功或已套用；2 前置條件不符；3 SHA256 不符；4 事後檢查失敗（請 rollback）；5 取不到部署鎖
set -eu
PKG="$(cd "$(dirname "$0")" && pwd)"
. "$PKG/common.sh"
DRY="${DRY_RUN:-0}"
MARK="astai-branding-cleanup"
OLD_ICON_HREF="/images/favicon-16x16.png"
NEW_ICON_HREF="/images/astai-favicon-blank-v1.png"
NEW_TOUCH_HREF="/images/astai-apple-touch-blank-v1.png"
NEW_MANIFEST_HREF="/manifest-astai-v1.json"

BK=""; STARTED=0; TMP=""
cleanup() {
  rc=$?
  [ -n "$TMP" ] && rm -f "$TMP" "$TMP.n"
  if [ "$rc" != 0 ] && [ "$STARTED" = 1 ]; then
    echo "套用過程失敗（exit ${rc}）。請執行 ./rollback_branding_cleanup.sh 還原（備份：${BK}）" >&2
  fi
  release_lock
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

[ -f "$INDEX" ] || { echo "找不到 $INDEX" >&2; exit 2; }
for f in SHA256SUMS snippet.html files/manifest-astai-v1.json; do
  [ -e "$PKG/$f" ] || { echo "包內缺 $f" >&2; exit 2; }
done

if [ "$DRY" = 1 ]; then echo "DRY_RUN=1：不取部署鎖、不做任何變更"; else
  acquire_lock || exit 5
fi

echo "== 驗證包內檔案 sha256"
bad=0
while read -r sum rel; do
  [ -n "$sum" ] || continue
  [ -f "$PKG/$rel" ] && [ "$(SHA "$PKG/$rel")" = "$sum" ] || { echo "  sha256 不符或缺檔：$rel" >&2; bad=1; }
done < "$PKG/SHA256SUMS"
[ "$bad" = 0 ] || exit 3
echo "   OK（$(wc -l < "$PKG/SHA256SUMS" | tr -d ' ') 個檔案）"

# ---- 判斷還需要做什麼 ----
list_replace() { [ -d "$PKG/replace" ] && find "$PKG/replace" -type f | sort; return 0; }
need_replace=0; skip_replace=0
while IFS= read -r f; do
  [ -n "$f" ] || continue
  rel="${f#"$PKG/replace/"}"
  if [ ! -f "$TARGET/$rel" ]; then skip_replace=$((skip_replace+1)); continue; fi
  cmp -s "$f" "$TARGET/$rel" || need_replace=$((need_replace+1))
done <<EOL
$(list_replace)
EOL
need_copy=0
while IFS= read -r f; do
  rel="${f#"$PKG/files/"}"
  if [ ! -f "$TARGET/$rel" ] || ! cmp -s "$f" "$TARGET/$rel"; then need_copy=$((need_copy+1)); fi
done <<EOL
$(find "$PKG/files" -type f | sort)
EOL
# 注入區塊：0 = 已是最新；1 = 尚未注入；2 = 已有舊版區塊（例如 v1 包套用過）→ 先移除舊區塊再注入新版
need_inject=0
if ! grep -q "$MARK:begin" "$INDEX"; then need_inject=1
elif ! awk '/astai-branding-cleanup:begin/,/astai-branding-cleanup:end/' "$INDEX" | cmp -s - "$PKG/snippet.html"; then need_inject=2; fi
need_href=0
if grep -F 'rel="icon"' "$INDEX" | grep -qF "href=\"$OLD_ICON_HREF\""; then need_href=1; fi
if grep -F 'rel="apple-touch-icon"' "$INDEX" | grep -qF "href=\"$OLD_ICON_HREF\""; then need_href=1; fi
if grep -F 'rel="manifest"' "$INDEX" | grep -qF 'href="/manifest.json"'; then need_href=1; fi
echo "== 待複製 $need_copy 個檔案；待同名覆寫 $need_replace 個（目標不存在而略過 $skip_replace 個）；index.html：待改連結=${need_href}、待注入=$need_inject"
if [ "$need_copy" = 0 ] && [ "$need_replace" = 0 ] && [ "$need_inject" = 0 ] && [ "$need_href" = 0 ]; then
  echo "already applied（無需變更，未備份）"; exit 0
fi
grep -q '</head>' "$INDEX" || { echo "index.html 找不到 </head>，無法注入" >&2; exit 2; }
if [ "$DRY" = 1 ]; then echo "DRY_RUN=1：未做任何變更"; exit 0; fi

# ---- 備份 ----
TS="$(date +%Y%m%d-%H%M%S)"
BK="$BACKUP_ROOT/fe-dist.branding-cleanup.$TS"
n=1; while [ -e "$BK" ]; do BK="$BACKUP_ROOT/fe-dist.branding-cleanup.$TS-$n"; n=$((n+1)); done
mkdir -p "$BACKUP_ROOT"
STARTED=1
cp -Rp "$TARGET" "$BK"
: > "$BK/.added_by_branding_cleanup"
echo "$BK" > "$BACKUP_ROOT/.last_branding_cleanup_backup"
echo "== 已備份 → $BK"

# 事前計數（保留的注入不可變動）
cnt() { grep -c "$1" "$2" || true; }
g0=$(cnt 'astai-google-login' "$INDEX"); h0=$(cnt 'astai-hide-login-notice' "$INDEX")
s0=$(cnt '__DE_DISABLE_SSE__' "$INDEX"); l0=$(cnt 'localStorage.setItem("locale"' "$INDEX")

# ---- 複製新檔（不刪舊檔）----
while IFS= read -r f; do
  rel="${f#"$PKG/files/"}"
  [ -f "$TARGET/$rel" ] || echo "$rel" >> "$BK/.added_by_branding_cleanup"
  if [ ! -f "$TARGET/$rel" ] || ! cmp -s "$f" "$TARGET/$rel"; then
    mkdir -p "$(dirname "$TARGET/$rel")"; cp -p "$f" "$TARGET/$rel"
  fi
done <<EOL
$(find "$PKG/files" -type f | sort)
EOL

# ---- 同名保底覆寫（只動已存在的檔案；原檔已在上面的整份備份內）----
nrep=0
while IFS= read -r f; do
  [ -n "$f" ] || continue
  rel="${f#"$PKG/replace/"}"
  [ -f "$TARGET/$rel" ] || { echo "   略過（目標不存在）：$rel"; continue; }
  if ! cmp -s "$f" "$TARGET/$rel"; then cat "$f" > "$TARGET/$rel"; nrep=$((nrep+1)); echo "   已覆寫 $rel"; fi
done <<EOL
$(list_replace)
EOL
echo "== 同名保底覆寫 $nrep 個檔案（cat 寫入，保留 inode / 權限）"

# ---- 局部修改 index.html ----
TMP="$(mktemp "${TMPDIR:-/tmp}/astai-index.XXXXXX")"
sed -e "/rel=\"icon\"/s#href=\"$OLD_ICON_HREF\"#href=\"$NEW_ICON_HREF\"#" \
    -e "/rel=\"apple-touch-icon\"/s#href=\"$OLD_ICON_HREF\"#href=\"$NEW_TOUCH_HREF\"#" \
    -e "/rel=\"manifest\"/s#href=\"/manifest.json\"#href=\"$NEW_MANIFEST_HREF\"#" \
    "$INDEX" > "$TMP"
if [ "$need_inject" = 2 ]; then
  sed -e '/astai-branding-cleanup:begin/,/astai-branding-cleanup:end/d' "$TMP" > "$TMP.n"; mv "$TMP.n" "$TMP"
fi
if [ "$need_inject" != 0 ]; then
  awk -v f="$PKG/snippet.html" '
    !done && (i = index($0, "</head>")) > 0 {
      pre = substr($0, 1, i - 1); post = substr($0, i)
      if (pre != "") print pre
      while ((getline l < f) > 0) print l
      close(f); print post; done = 1; next }
    { print }' "$TMP" > "$TMP.n"
  mv "$TMP.n" "$TMP"
fi
cat "$TMP" > "$INDEX"   # 保留 index.html 的 inode / 權限（bind mount 友善）
echo "== index.html 已局部修改（icon / apple-touch / manifest 連結、注入 ${MARK}）"

# ---- 檢查 ----
echo "== 檢查"
fail=0
missing=0
for ref in $(grep -oE '(src|href)="/[^"]+"' "$INDEX" | sed -E 's/^(src|href)="//; s/"$//' | sort -u); do
  p="${ref%%\?*}"
  case "$p" in //*) continue;; esac
  [ -e "$TARGET$p" ] || { echo "  缺檔：$p" >&2; missing=$((missing+1)); }
done
echo "   index.html 引用的本機檔案缺 $missing 個"; [ "$missing" = 0 ] || fail=1
same() { [ "$2" = "$3" ] && echo "   $1 保留（$2）" || { echo "   $1 數量改變 $2 → $3" >&2; fail=1; }; }
same "google 登入注入" "$g0" "$(cnt 'astai-google-login' "$INDEX")"
same "hide-login-notice" "$h0" "$(cnt 'astai-hide-login-notice' "$INDEX")"
same "SSE 關閉設定" "$s0" "$(cnt '__DE_DISABLE_SSE__' "$INDEX")"
same "強制英文 locale" "$l0" "$(cnt 'localStorage.setItem("locale"' "$INDEX")"
while IFS= read -r f; do
  [ -n "$f" ] || continue
  rel="${f#"$PKG/replace/"}"
  if [ -f "$TARGET/$rel" ] && ! cmp -s "$f" "$TARGET/$rel"; then echo "   同名保底檔內容不符：$rel" >&2; fail=1; fi
done <<EOL
$(list_replace)
EOL
[ "$(cnt "$MARK:begin" "$INDEX")" = 1 ] || { echo "   注入區塊數量不是 1" >&2; fail=1; }
awk '/astai-branding-cleanup:begin/,/astai-branding-cleanup:end/' "$INDEX" | cmp -s - "$PKG/snippet.html" || { echo "   注入區塊與包內 snippet.html 不一致" >&2; fail=1; }
grep -q 'id="astai-branding-cleanup-js"' "$INDEX" || { echo "   缺注入 script" >&2; fail=1; }
grep -q "href=\"$NEW_MANIFEST_HREF\"" "$INDEX" || { echo "   manifest 連結未改" >&2; fail=1; }
if grep -F 'rel="icon"' "$INDEX" | grep -qF "$OLD_ICON_HREF"; then echo "   icon 仍指向舊 favicon" >&2; fail=1; fi
if [ "$fail" != 0 ]; then
  echo "檢查失敗；請執行 ./rollback_branding_cleanup.sh 還原（備份：${BK}）" >&2; exit 4
fi
STARTED=0
echo "完成。請強制重新整理瀏覽器（Cmd+Shift+R）。新圖片與 manifest 皆為新檔名，不受 Cloudflare 舊快取影響；index.html 為 no-cache。"
