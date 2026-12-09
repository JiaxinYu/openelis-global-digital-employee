#!/usr/bin/env bash
# 在 Mac mini 執行：把「數位醫檢師改名」（執行期改名 script）注入 ~/astai-trial/fe-dist/index.html。不重啟任何容器。
#   ./apply_digital_mt_rename.sh            套用
#   DRY_RUN=1 ./apply_digital_mt_rename.sh  只顯示會做什麼（不取鎖、不改任何檔案、不備份）
# 做什麼：在 index.html 的 </head> 前加一段 <script>（標記 astai-digital-mt-rename:begin/end）。它在 .de-widget-root 內把
#   「數位員工」→「數位醫檢師」、"Digital Employee (Assistant)" → "Digital MT"（文字節點與 aria-label/title/placeholder/alt），
#   不論載入的是哪一版 widget chunk（index-D19Hwa_R.js 或之後 guardrails 的 index-BPyJOVV_.js）。
# 只動 index.html 這一個檔案；不碰 hashed JS / assets；不重啟容器；已部署的 branding-cleanup 注入區塊與其他注入原封不動。
# 環境變數：ASTAI_ROOT（預設 ~/astai-trial）、TARGET（預設 $ASTAI_ROOT/fe-dist）、BACKUP_ROOT（預設 $ASTAI_ROOT/backups）、
#           DEPLOY_LOCK（預設 $ASTAI_ROOT/.deploy.lock）、LOCK_RETRY_SEC（15）、LOCK_MAX_WAIT_SEC（600）
# 冪等；不讀、不印任何機密。macOS bash 3.2 相容（變數後面接全形字元一律用 ${VAR}）。
# 結束碼：0 成功或已套用；2 前置條件不符；3 SHA256 不符；4 事後檢查失敗（請 rollback）；5 取不到部署鎖
set -eu
PKG="$(cd "$(dirname "$0")" && pwd)"
. "$PKG/common.sh"
DRY="${DRY_RUN:-0}"
MARK="astai-digital-mt-rename"

BK=""; STARTED=0; TMP=""
cleanup() {
  rc=$?
  if [ -n "$TMP" ]; then rm -f "${TMP}" "${TMP}.n" "${TMP}.orig"; fi
  if [ "$rc" != 0 ] && [ "$STARTED" = 1 ]; then
    echo "套用過程失敗（exit ${rc}）。請執行 ./rollback_digital_mt_rename.sh 還原（備份：${BK}）" >&2
  fi
  release_lock
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

[ -f "$INDEX" ] || { echo "找不到 ${INDEX}" >&2; exit 2; }
for f in SHA256SUMS snippet.html; do
  [ -e "$PKG/$f" ] || { echo "包內缺 ${f}" >&2; exit 2; }
done

if [ "$DRY" = 1 ]; then echo "DRY_RUN=1：不取部署鎖、不做任何變更"; else
  acquire_lock || exit 5
fi

echo "== 驗證包內檔案 sha256"
bad=0
while read -r sum rel; do
  [ -n "$sum" ] || continue
  if [ -f "$PKG/$rel" ] && [ "$(SHA "$PKG/$rel")" = "$sum" ]; then :; else echo "  sha256 不符或缺檔：${rel}" >&2; bad=1; fi
done < "$PKG/SHA256SUMS"
[ "$bad" = 0 ] || exit 3
echo "   OK（$(wc -l < "$PKG/SHA256SUMS" | tr -d ' ') 個檔案）"

cnt() { grep -c -- "$1" "$2" || true; }
# 注入區塊：0 = 已是最新；1 = 尚未注入；2 = 已有不同版本的區塊（先移除舊區塊再注入新版）
need_inject=0
if [ "$(cnt "$MARK:begin" "$INDEX")" = 0 ]; then need_inject=1
elif ! awk '/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/' "$INDEX" | cmp -s - "$PKG/snippet.html"; then need_inject=2; fi
bc=$(cnt 'astai-branding-cleanup:begin' "$INDEX")
case "$need_inject" in 1) state="未注入";; 2) state="版本不同";; *) state="已是最新";; esac
echo "== 目前 index.html：數位醫檢師改名區塊=${state}；branding-cleanup 區塊=${bc}"
if [ "$bc" = 0 ]; then echo "   注意：index.html 沒有 branding-cleanup 注入區塊（不影響本次套用，只是提醒）"; fi
if [ "$need_inject" = 0 ]; then echo "already applied（無需變更，未備份）"; exit 0; fi
grep -q '</head>' "$INDEX" || { echo "index.html 找不到 </head>，無法注入" >&2; exit 2; }
if [ "$DRY" = 1 ]; then
  extra=""; if [ "$need_inject" = 2 ]; then extra="（先移除舊版區塊）"; fi
  echo "DRY_RUN=1：會在 </head> 前注入 $(wc -l < "$PKG/snippet.html" | tr -d ' ') 行${extra}；會先備份 index.html 到 ${BACKUP_ROOT}；不重啟容器。未做任何變更。"
  exit 0
fi

# ---- 備份（只備份 index.html；新檔名、不覆寫舊備份）----
TS="$(date +%Y%m%d-%H%M%S)"
BK="$BACKUP_ROOT/index.html.digital-mt-rename.$TS"
n=1; while [ -e "$BK" ]; do BK="$BACKUP_ROOT/index.html.digital-mt-rename.$TS-$n"; n=$((n+1)); done
mkdir -p "$BACKUP_ROOT"
STARTED=1
cp -p "$INDEX" "$BK"
echo "$BK" > "$BACKUP_ROOT/.last_digital_mt_rename_backup"
echo "== 已備份 index.html → ${BK}"

# 事前計數（其他注入不可變動）
g0=$(cnt 'astai-google-login' "$INDEX"); h0=$(cnt 'astai-hide-login-notice' "$INDEX")
s0=$(cnt '__DE_DISABLE_SSE__' "$INDEX"); l0=$(cnt 'localStorage.setItem("locale"' "$INDEX")
b0=$(cnt 'astai-branding-cleanup' "$INDEX"); lines0=$(wc -l < "$INDEX" | tr -d ' ')

# ---- 局部修改 index.html ----
TMP="$(mktemp "${TMPDIR:-/tmp}/astai-index.XXXXXX")"
ORIG="${TMP}.orig"; cp "$INDEX" "$ORIG"
if [ "$need_inject" = 2 ]; then
  sed -e '/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/d' "$INDEX" > "$TMP"
else
  cat "$INDEX" > "$TMP"
fi
awk -v f="$PKG/snippet.html" '
  !done && (i = index($0, "</head>")) > 0 {
    pre = substr($0, 1, i - 1); post = substr($0, i)
    if (pre != "") print pre
    while ((getline l < f) > 0) print l
    close(f); print post; done = 1; next }
  { print }' "$TMP" > "${TMP}.n"
mv "${TMP}.n" "$TMP"
cat "$TMP" > "$INDEX"   # 保留 index.html 的 inode / 權限（bind mount 友善）
echo "== index.html 已局部修改（注入 ${MARK}）"

# ---- 檢查 ----
echo "== 檢查"
fail=0
same() { if [ "$2" = "$3" ]; then echo "   $1 保留（${2}）"; else echo "   $1 數量改變 ${2} → ${3}" >&2; fail=1; fi; }
same "google 登入注入" "$g0" "$(cnt 'astai-google-login' "$INDEX")"
same "hide-login-notice" "$h0" "$(cnt 'astai-hide-login-notice' "$INDEX")"
same "SSE 關閉設定" "$s0" "$(cnt '__DE_DISABLE_SSE__' "$INDEX")"
same "強制英文 locale" "$l0" "$(cnt 'localStorage.setItem("locale"' "$INDEX")"
same "branding-cleanup 注入（含 logo / favicon / launcher）" "$b0" "$(cnt 'astai-branding-cleanup' "$INDEX")"
[ "$(cnt "$MARK:begin" "$INDEX")" = 1 ] && [ "$(cnt "$MARK:end" "$INDEX")" = 1 ] || { echo "   注入區塊 begin/end 數量不是 1/1" >&2; fail=1; }
awk '/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/' "$INDEX" | cmp -s - "$PKG/snippet.html" || { echo "   注入區塊與包內 snippet.html 不一致" >&2; fail=1; }
grep -q 'id="astai-digital-mt-rename-js"' "$INDEX" || { echo "   缺注入 script" >&2; fail=1; }
# 除了新增的區塊，原有每一行都還在（diff 不能有「被刪除」的行；need_inject=2 時舊區塊本來就會被取代，不比較）
if [ "$need_inject" = 1 ]; then
  if diff "$ORIG" "$INDEX" | grep -q '^<'; then echo "   原 index.html 有行被改動或刪除" >&2; fail=1; else echo "   原 index.html 全部行都保留（只新增注入區塊）"; fi
fi
rm -f "$ORIG"
# 資訊：index.html 引用的本機檔案是否都在（本包不改任何檔案，缺檔不是本包造成，只提醒）
missing=0
for ref in $(grep -oE '(src|href)="/[^"]+"' "$INDEX" | sed -E 's/^(src|href)="//; s/"$//' | sort -u); do
  p="${ref%%\?*}"
  case "$p" in //*) continue;; esac
  [ -e "$TARGET$p" ] || { echo "   （提醒）缺檔：${p}" >&2; missing=$((missing+1)); }
done
echo "   index.html 引用的本機檔案缺 ${missing} 個（資訊）"
if [ "$fail" != 0 ]; then
  echo "檢查失敗；請執行 ./rollback_digital_mt_rename.sh 還原（備份：${BK}）" >&2; exit 4
fi
STARTED=0
echo "完成（原 ${lines0} 行 → $(wc -l < "$INDEX" | tr -d ' ') 行；未重啟任何容器）。請強制重新整理瀏覽器（Cmd+Shift+R）；index.html 為 no-cache，不受 Cloudflare 舊快取影響。"
