#!/bin/bash
# 在 Mac mini 執行：加入「台灣繁體中文（zh-TW）」語系到 ~/astai-trial（不重 build 前端、不改既有 assets、不重啟任何容器）。
#   /bin/bash ./apply_zh_tw.sh              套用
#   DRY_RUN=1 /bin/bash ./apply_zh_tw.sh    只印計畫與掃描結果（不取鎖、不改任何東西）
# 做的事：① 複製新 chunk assets/messages-zh_TW-<hash>.js；② index.html 局部注入兩個標記區塊
#   （importmap 把所有 zh chunk 對應到新 chunk；選語系後重新整理會記住；數位醫檢師 widget 跟隨語系）；
#   ③ DB：supported_locale 加 zh-TW、localization_value 加 locale='zh' 的檢驗名稱等譯文（單一 transaction）。
# 環境變數：ASTAI_ROOT（預設 ~/astai-trial）、TARGET、BACKUP_ROOT、DEPLOY_LOCK、LOCK_RETRY_SEC（15）、LOCK_MAX_WAIT_SEC（600）、
#           DB_CONTAINER（預設 oe-full-db.openelis.org-1）、DOCKER（預設 docker）
# 不讀、不印任何機密。結束碼：0 成功或已套用；2 前置條件不符；3 SHA256 不符；4 事後檢查失敗（請 rollback）；5 取不到部署鎖
set -eu
PKG="$(cd "$(dirname "$0")" && pwd)"
. "$PKG/common.sh"
DRY="${DRY_RUN:-0}"

BK=""; STARTED=0; TMP=""
cleanup() {
  rc=$?
  if [ -n "$TMP" ]; then rm -f "$TMP" "${TMP}.n" "${TMP}.a" "${TMP}.m"; fi
  if [ "$rc" != 0 ] && [ "$STARTED" = 1 ]; then
    echo "套用過程失敗（exit ${rc}）。請執行 /bin/bash ./rollback_zh_tw.sh 還原（備份：${BK}）" >&2
  fi
  release_lock
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ---- 前置檢查 ----
[ -f "$INDEX" ] || { echo "找不到 $INDEX" >&2; exit 2; }
[ -d "$TARGET/assets" ] || { echo "找不到 $TARGET/assets" >&2; exit 2; }
for f in SHA256SUMS snippet_a.html snippet_b.html sql/supported_locale.sql sql/localization_zh.sql; do
  [ -e "$PKG/$f" ] || { echo "包內缺 $f" >&2; exit 2; }
done
NEWCHUNK="$(cd "$PKG/files/assets" && ls messages-zh_TW-*.js 2>/dev/null | head -n 1)"
[ -n "$NEWCHUNK" ] || { echo "包內缺 files/assets/messages-zh_TW-*.js" >&2; exit 2; }
grep -q '<meta charset' "$INDEX" || { echo "index.html 找不到 <meta charset" >&2; exit 2; }
grep -q '<script type="module"' "$INDEX" || { echo "index.html 找不到 <script type=\"module\"" >&2; exit 2; }
echo 'select 1;' | psql_run >/dev/null 2>&1 || { echo "DB 容器 ${DB} 不能 psql（確認 OrbStack/docker 已啟動、容器在跑）" >&2; exit 2; }

if [ "$DRY" = 1 ]; then echo "DRY_RUN=1：不取部署鎖、不做任何變更"; else
  acquire_lock || exit 5
fi

echo "== 驗證包內檔案 sha256"
bad=0
while read -r sum rel; do
  [ -n "$sum" ] || continue
  if [ -f "$PKG/$rel" ] && [ "$(SHA "$PKG/$rel")" = "$sum" ]; then :; else echo "  sha256 不符或缺檔：$rel" >&2; bad=1; fi
done < "$PKG/SHA256SUMS"
[ "$bad" = 0 ] || exit 3
echo "   OK（$(wc -l < "$PKG/SHA256SUMS" | tr -d ' ') 個檔案）"

# ---- 掃描線上 zh chunk 名稱（"./zh.json":()=>…import(`./messages-zh-XXXX.js`)）----
SCAN="$(mktemp "${TMPDIR:-/tmp}/astai-zhscan.XXXXXX")"
for f in "$TARGET"/assets/*.js; do
  [ -f "$f" ] || continue
  grep -o '"\./zh\.json":[^;]\{0,160\}' "$f" 2>/dev/null | grep -o 'messages-zh-[A-Za-z0-9_-]*\.js' || true
done > "$SCAN"
# 已知名稱（線上現況＋舊 build）一律保底加入
printf '%s\n' messages-zh-BdqYCq7cn.js messages-zh-BdqYCq7c.js >> "$SCAN"
NAMES="$(sort -u "$SCAN")"; rm -f "$SCAN"
echo "== 掃描到 zh chunk 名稱："
for n in $NAMES; do
  if [ -f "$TARGET/assets/$n" ]; then echo "   ${n}（檔案存在）"; else echo "   ${n}（檔案不存在於 fe-dist，仍加入 importmap）"; fi
done

# ---- 組出 importmap 與兩段注入 ----
MAPJSON='{"imports":{'
first=1
for n in $NAMES; do
  [ "$first" = 1 ] || MAPJSON="${MAPJSON},"
  MAPJSON="${MAPJSON}\"/assets/${n}\":\"/assets/${NEWCHUNK}\""
  first=0
done
MAPJSON="${MAPJSON}}}"
TMP="$(mktemp "${TMPDIR:-/tmp}/astai-index.XXXXXX")"
RENDER_A="${TMP}.a"
while IFS= read -r line || [ -n "$line" ]; do
  if [ "$line" = "@@IMPORTMAP@@" ]; then printf '%s\n' "$MAPJSON"; else printf '%s\n' "$line"; fi
done < "$PKG/snippet_a.html" > "$RENDER_A"

# ---- 判斷還需要做什麼 ----
need_chunk=0
if [ ! -f "$TARGET/assets/$NEWCHUNK" ] || ! cmp -s "$PKG/files/assets/$NEWCHUNK" "$TARGET/assets/$NEWCHUNK"; then need_chunk=1; fi
# 注入區塊：0 = 已是最新；1 = 尚未注入；2 = 已有舊版 → 先移除再注入
need_a=0; need_b=0
if [ "$(cnt "<!-- ${MARK_A}:begin -->" "$INDEX")" = 0 ]; then need_a=1
elif ! get_block "$MARK_A" "$INDEX" | cmp -s - "$RENDER_A"; then need_a=2; fi
if [ "$(cnt "<!-- ${MARK_B}:begin -->" "$INDEX")" = 0 ]; then need_b=1
elif ! get_block "$MARK_B" "$INDEX" | cmp -s - "$PKG/snippet_b.html"; then need_b=2; fi
SQL_OUT="$(mktemp "${TMPDIR:-/tmp}/astai-sqlplan.XXXXXX")"
{ echo "BEGIN;"; sql_section "$PKG/sql/supported_locale.sql" plan; sql_section "$PKG/sql/localization_zh.sql" common; sql_section "$PKG/sql/localization_zh.sql" plan; echo "ROLLBACK;"; } | psql_run > "$SQL_OUT"
plan_sl="$(grep '^PLAN_SL:' "$SQL_OUT" | head -n 1 | cut -d: -f2)"; plan_lv="$(grep '^PLAN_LV:' "$SQL_OUT" | head -n 1 | cut -d: -f2)"
rm -f "$SQL_OUT"
plan_sl="${plan_sl:-0}"; plan_lv="${plan_lv:-0}"
echo "== 待辦：複製 chunk=${need_chunk}；注入 A=${need_a}、B=${need_b}（0=已最新）；DB 待新增 supported_locale=${plan_sl} 列、localization_value=${plan_lv} 列"
if [ "$need_chunk" = 0 ] && [ "$need_a" = 0 ] && [ "$need_b" = 0 ] && [ "$plan_sl" = 0 ] && [ "$plan_lv" = 0 ]; then
  echo "already applied（無需變更，未備份）"; exit 0
fi
if [ "$DRY" = 1 ]; then echo "DRY_RUN=1：未做任何變更"; exit 0; fi

# ---- 備份 ----
TS="$(date +%Y%m%d-%H%M%S)"
BK="$BACKUP_ROOT/zh-tw-locale.$TS"
n=1; while [ -e "$BK" ]; do BK="$BACKUP_ROOT/zh-tw-locale.$TS-$n"; n=$((n+1)); done
mkdir -p "$BK"
STARTED=1
cp -p "$INDEX" "$BK/index.html"
echo 'select id, locale_code, display_name, is_active, is_fallback, sort_order from clinlims.supported_locale order by id;' | psql_run > "$BK/supported_locale.before.txt"
echo "select id, localization_id, locale, value from clinlims.localization_value where locale = 'zh' order by id;" | psql_run > "$BK/localization_value_zh.before.txt"
echo "$BK" > "$BACKUP_ROOT/.last_zh_tw_backup"
echo "== 已備份 → ${BK}"

# 事前計數（既有注入不可變動）
g0=$(cnt 'astai-google-login' "$INDEX"); h0=$(cnt 'astai-hide-login-notice' "$INDEX")
s0=$(cnt '__DE_DISABLE_SSE__' "$INDEX"); l0=$(cnt 'localStorage.setItem("locale"' "$INDEX")
b0=$(cnt 'astai-branding-cleanup' "$INDEX")

# ---- 複製新 chunk（新檔名，不覆寫任何既有 assets）----
if [ "$need_chunk" = 1 ]; then
  cp -p "$PKG/files/assets/$NEWCHUNK" "$TARGET/assets/$NEWCHUNK"
  echo "CH:$NEWCHUNK" >> "$LEDGER"
  echo "== 已複製 assets/${NEWCHUNK}"
fi

# ---- 局部修改 index.html（只動本包的兩個區塊）----
cat "$INDEX" > "$TMP"
if [ "$need_a" = 2 ]; then strip_block "$MARK_A" < "$TMP" > "${TMP}.n"; mv "${TMP}.n" "$TMP"; fi
if [ "$need_b" = 2 ]; then strip_block "$MARK_B" < "$TMP" > "${TMP}.n"; mv "${TMP}.n" "$TMP"; fi
if [ "$need_a" != 0 ]; then
  awk -v f="$RENDER_A" '
    !done && (i = index($0, "<meta charset")) > 0 {
      rest = substr($0, i); j = index(rest, ">"); cut = i + j - 1
      print substr($0, 1, cut)
      while ((getline l < f) > 0) print l
      close(f)
      post = substr($0, cut + 1); if (post !~ /^[ \t]*$/) print post
      done = 1; next }
    { print }' "$TMP" > "${TMP}.n"
  mv "${TMP}.n" "$TMP"
fi
if [ "$need_b" != 0 ]; then
  awk -v f="$PKG/snippet_b.html" '
    !done && (i = index($0, "<script type=\"module\"")) > 0 {
      pre = substr($0, 1, i - 1)
      if (pre !~ /^[ \t]*$/) { print pre; post = substr($0, i) } else post = $0   # 行首只有空白時保留縮排
      while ((getline l < f) > 0) print l
      close(f); print post; done = 1; next }
    { print }' "$TMP" > "${TMP}.n"
  mv "${TMP}.n" "$TMP"
fi
cat "$TMP" > "$INDEX"   # 保留 index.html 的 inode / 權限（bind mount 友善）
echo "== index.html 已局部修改"

# ---- DB（單一 transaction）----
DBOUT="$(mktemp "${TMPDIR:-/tmp}/astai-sqlapply.XXXXXX")"
{ echo "BEGIN;"; sql_section "$PKG/sql/supported_locale.sql" apply
  sql_section "$PKG/sql/localization_zh.sql" common; sql_section "$PKG/sql/localization_zh.sql" apply; echo "COMMIT;"; } | psql_run > "$DBOUT"
nsl=0; nlv=0
while IFS= read -r line; do
  case "$line" in
    SL:*) echo "$line" >> "$LEDGER"; echo "$line" >> "$BK/inserted_ids.txt"; nsl=$((nsl+1));;
    LV:*) echo "$line" >> "$LEDGER"; echo "$line" >> "$BK/inserted_ids.txt"; nlv=$((nlv+1));;
  esac
done < "$DBOUT"
rm -f "$DBOUT"
echo "== DB：supported_locale 新增 ${nsl} 列；localization_value（locale='zh'）新增 ${nlv} 列（id 記在 ${LEDGER}）"

# ---- 檢查 ----
echo "== 檢查"
fail=0
[ "$(cnt "<!-- ${MARK_A}:begin -->" "$INDEX")" = 1 ] || { echo "   注入區塊 A 數量不是 1" >&2; fail=1; }
[ "$(cnt "<!-- ${MARK_A}:end -->" "$INDEX")" = 1 ] || { echo "   注入區塊 A 結尾標記數量不是 1" >&2; fail=1; }
[ "$(cnt "<!-- ${MARK_B}:begin -->" "$INDEX")" = 1 ] || { echo "   注入區塊 B 數量不是 1" >&2; fail=1; }
[ "$(cnt "<!-- ${MARK_B}:end -->" "$INDEX")" = 1 ] || { echo "   注入區塊 B 結尾標記數量不是 1" >&2; fail=1; }
get_block "$MARK_A" "$INDEX" | cmp -s - "$RENDER_A" || { echo "   區塊 A 內容與預期不一致" >&2; fail=1; }
get_block "$MARK_B" "$INDEX" | cmp -s - "$PKG/snippet_b.html" || { echo "   區塊 B 內容與預期不一致" >&2; fail=1; }
# importmap 必須在第一個 module script 與第一個 modulepreload 之前
ln_map=$(grep -n 'type="importmap"' "$INDEX" | head -n 1 | cut -d: -f1)
ln_mod=$(grep -n '<script type="module"' "$INDEX" | head -n 1 | cut -d: -f1)
ln_pre=$(grep -n 'rel="modulepreload"' "$INDEX" | head -n 1 | cut -d: -f1)
[ -n "$ln_map" ] && [ "$ln_map" -lt "$ln_mod" ] || { echo "   importmap 不在第一個 module script 之前" >&2; fail=1; }
if [ -n "$ln_pre" ] && [ -n "$ln_map" ] && [ "$ln_map" -gt "$ln_pre" ]; then echo "   importmap 不在 modulepreload 之前" >&2; fail=1; fi
[ -f "$TARGET/assets/$NEWCHUNK" ] && cmp -s "$PKG/files/assets/$NEWCHUNK" "$TARGET/assets/$NEWCHUNK" || { echo "   新 chunk 不存在或內容不符" >&2; fail=1; }
for n in $NAMES; do
  grep -q "\"/assets/${n}\":\"/assets/${NEWCHUNK}\"" "$INDEX" || { echo "   importmap 缺鍵 ${n}" >&2; fail=1; }
done
same() { if [ "$2" = "$3" ]; then echo "   $1 保留（$2）"; else echo "   $1 數量改變 $2 → $3" >&2; fail=1; fi; }
same "google 登入注入" "$g0" "$(cnt 'astai-google-login' "$INDEX")"
same "hide-login-notice" "$h0" "$(cnt 'astai-hide-login-notice' "$INDEX")"
same "SSE 關閉設定" "$s0" "$(cnt '__DE_DISABLE_SSE__' "$INDEX")"
same "強制英文 locale" "$l0" "$(cnt 'localStorage.setItem("locale"' "$INDEX")"
same "branding-cleanup" "$b0" "$(cnt 'astai-branding-cleanup' "$INDEX")"
missing=0
for ref in $(grep -oE '(src|href)="/[^"]+"' "$INDEX" | sed -E 's/^(src|href)="//; s/"$//' | sort -u); do
  p="${ref%%\?*}"
  case "$p" in //*) continue;; esac
  [ -e "$TARGET$p" ] || { echo "  缺檔：$p" >&2; missing=$((missing+1)); }
done
echo "   index.html 引用的本機檔案缺 ${missing} 個"; [ "$missing" = 0 ] || fail=1
echo "select count(*) from clinlims.supported_locale where upper(replace(locale_code, '_', '-')) = 'ZH-TW';" | psql_run | grep -q '^[1-9]' || { echo "   DB 找不到 zh-TW" >&2; fail=1; }
if [ "$fail" != 0 ]; then
  echo "檢查失敗；請執行 /bin/bash ./rollback_zh_tw.sh 還原（備份：${BK}）" >&2; exit 4
fi
STARTED=0
echo "== 摘要：chunk=${NEWCHUNK}；importmap 鍵=$(echo "$NAMES" | wc -l | tr -d ' ')；DB 新增 locale ${nsl}、譯文 ${nlv}"
echo "完成。請強制重新整理瀏覽器（Cmd+Shift+R）。語系選單會出現「Taiwan（繁體中文）」。後端 DB 譯文若未立即顯示（OE 可能快取測試名稱），需在方便時重啟 OE 容器（本腳本不會重啟）。"
