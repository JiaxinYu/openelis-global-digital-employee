#!/usr/bin/env bash
# 在 box 上模擬 Mac mini 部署：用線上 index.html 複本建一個假的 ~/astai-trial，
# 測 apply / 冪等 / DRY_RUN / rollback（byte-identical）/ 部署鎖（等待、逾時、結束後移除）/ branding-cleanup 注入保留 / 不呼叫 docker。
#   ONLINE_INDEX=/workspace/branding-cleanup/rename/pub/index.html  ./test_digital_mt_rename_pkg.sh
# 只用靜態資料；不碰真實 ~/astai-trial，不重啟任何容器。等待時間以 LOCK_RETRY_SEC / LOCK_MAX_WAIT_SEC 縮短。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC_INDEX="${ONLINE_INDEX:-/workspace/branding-cleanup/rename/pub/index.html}"
[ -f "$SRC_INDEX" ] || { echo "缺 ${SRC_INDEX}" >&2; exit 2; }
WORK="$(mktemp -d "${TMPDIR:-/tmp}/astai-mttest.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
pass=0; failn=0
ok() { if [ "$1" = 0 ]; then pass=$((pass+1)); echo "PASS $2"; else failn=$((failn+1)); echo "FAIL $2"; fi; }
cnt() { grep -c -- "$1" "$2" || true; }
SH() { sha256sum "$1" | cut -d' ' -f1; }

# 1) 先打成單一 tarball 再解壓測試（和實際部署一致）
"$HERE/make_digital_mt_rename_tarball.sh" "$WORK/out" testv >/dev/null || { echo "打包失敗"; exit 2; }
mkdir -p "$WORK/pkg"; tar -C "$WORK/pkg" -xzf "$WORK/out/astai-digital-mt-rename-testv.tar.gz"
PKGD="$WORK/pkg/digital-mt-rename-pkg"
APPLY="$PKGD/apply_digital_mt_rename.sh"; ROLL="$PKGD/rollback_digital_mt_rename.sh"

# 2) 假的 ~/astai-trial（index.html 引用的檔案補空檔）
export ASTAI_ROOT="$WORK/astai-trial"; FE="$ASTAI_ROOT/fe-dist"; LOCK="$ASTAI_ROOT/.deploy.lock"; BKR="$ASTAI_ROOT/backups"
mkdir -p "$FE"; cp "$SRC_INDEX" "$FE/index.html"
for ref in $(grep -oE '(src|href)="/[^"]+"' "$FE/index.html" | sed -E 's/^(src|href)="//; s/"$//' | sort -u); do
  case "$ref" in //*) continue;; esac
  p="${ref%%\?*}"; [ -e "$FE$p" ] || { mkdir -p "$(dirname "$FE$p")"; : > "$FE$p"; }
done
ORIG="$WORK/index.orig.html"; cp "$FE/index.html" "$ORIG"; NEW="$FE/index.html"
INODE0=$(ls -i "$NEW" | cut -d' ' -f1)
export LOCK_RETRY_SEC=1 LOCK_MAX_WAIT_SEC=3
# 假 docker：被呼叫就記錄 → 驗證 apply / rollback 完全不碰容器
mkdir -p "$WORK/bin"; printf '#!/bin/sh\necho "$@" >> "%s/docker.calls"\n' "$WORK" > "$WORK/bin/docker"; chmod +x "$WORK/bin/docker"
export PATH="$WORK/bin:$PATH"
# 前置：線上複本確實含 branding-cleanup 注入、不含改名區塊
[ "$(cnt 'astai-branding-cleanup:begin' "$ORIG")" = 1 ] && [ "$(cnt 'astai-digital-mt-rename' "$ORIG")" = 0 ]; ok $? "前置：線上 index.html 已含 branding-cleanup 區塊、尚無改名區塊"
BR_BLOCK0="$WORK/branding.block0"; awk '/astai-branding-cleanup:begin/,/astai-branding-cleanup:end/' "$ORIG" > "$BR_BLOCK0"
OTHER0=""; for k in astai-google-login astai-hide-login-notice __DE_DISABLE_SSE__ 'localStorage.setItem("locale"' 'index-D19Hwa_R.js'; do OTHER0="$OTHER0 $(cnt "$k" "$ORIG")"; done
other_counts() { o=""; for k in astai-google-login astai-hide-login-notice __DE_DISABLE_SSE__ 'localStorage.setItem("locale"' 'index-D19Hwa_R.js'; do o="$o $(cnt "$k" "$1")"; done; echo "$o"; }

# --- DRY_RUN ---
DRY_RUN=1 "$APPLY" >/dev/null 2>&1; ok $? "DRY_RUN exit 0"
cmp -s "$ORIG" "$NEW"; ok $? "DRY_RUN 未改 index.html"
[ ! -d "$BKR" ] && [ ! -e "$LOCK" ]; ok $? "DRY_RUN 未備份、不留鎖"

# --- 套用 ---
out=$("$APPLY" 2>&1); rc=$?; echo "$out" | sed 's/^/    | /'
ok $rc "apply exit 0"
[ ! -e "$LOCK" ]; ok $? "apply 結束後鎖已移除"
[ "$(ls -i "$NEW" | cut -d' ' -f1)" = "$INODE0" ]; ok $? "index.html inode 不變（bind mount 友善）"
[ "$(cnt 'astai-digital-mt-rename:begin' "$NEW")" = 1 ] && [ "$(cnt 'astai-digital-mt-rename:end' "$NEW")" = 1 ] && [ "$(cnt 'id="astai-digital-mt-rename-js"' "$NEW")" = 1 ]; ok $? "注入區塊恰 1 份（begin/end/script）"
awk '/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/' "$NEW" | cmp -s - "$PKGD/snippet.html"; ok $? "注入內容與 snippet.html 一致"
awk '/astai-branding-cleanup:begin/,/astai-branding-cleanup:end/' "$NEW" | cmp -s - "$BR_BLOCK0"; ok $? "branding-cleanup 注入區塊 byte-identical 保留"
[ "$(other_counts "$NEW")" = "$OTHER0" ]; ok $? "google 登入 / hide-login-notice / SSE / locale / chunk 引用 全部保留（$(other_counts "$NEW" | sed 's/^ //')）"
diff "$ORIG" "$NEW" | grep -q '^<'; [ $? -ne 0 ]; ok $? "原 index.html 每一行都還在（diff 只有新增）"
# 只有 index.html 被動過；沒有新增或修改其他檔案
( cd "$FE" && find . -type f ! -name index.html | sort ) > "$WORK/files.after"
( cd "$FE" && find . -type f ! -name index.html -newer "$ORIG" | sort ) > "$WORK/files.newer"
[ ! -s "$WORK/files.newer" ]; ok $? "fe-dist 內除 index.html 外沒有任何檔案被新增／修改"
ls "$BKR"/index.html.digital-mt-rename.* >/dev/null 2>&1; ok $? "已建立時間戳備份"
BK1=$(cat "$BKR/.last_digital_mt_rename_backup"); cmp -s "$BK1" "$ORIG"; ok $? "備份內容 = 套用前 index.html"
C1=$(ls "$BKR" | wc -l | tr -d ' '); cp "$NEW" "$WORK/index.applied"

# --- 冪等 ---
out=$("$APPLY" 2>&1); rc=$?; echo "$out" | tail -2 | sed 's/^/    | /'
ok $rc "第二次 apply exit 0"
echo "$out" | grep -q "already applied"; ok $? "第二次回報 already applied"
cmp -s "$WORK/index.applied" "$NEW"; ok $? "第二次 index.html byte-identical"
[ "$(ls "$BKR" | wc -l | tr -d ' ')" = "$C1" ]; ok $? "第二次不新增備份"
[ ! -e "$LOCK" ]; ok $? "第二次結束後鎖已移除"
DRY_RUN=1 "$APPLY" 2>&1 | grep -q "already applied"; ok $? "已套用後 DRY_RUN 也回報 already applied"

# --- rollback ---
out=$("$ROLL" 2>&1); rc=$?; echo "$out" | sed 's/^/    | /'
ok $rc "rollback exit 0"
cmp -s "$ORIG" "$NEW"; ok $? "rollback 後 index.html 與原始 byte-identical"
[ "$(ls -i "$NEW" | cut -d' ' -f1)" = "$INODE0" ]; ok $? "rollback 後 inode 不變"
[ ! -e "$LOCK" ]; ok $? "rollback 結束後鎖已移除"
"$ROLL" >/dev/null 2>&1; ok $? "再次 rollback（已無區塊）exit 0、不出錯"
cmp -s "$ORIG" "$NEW"; ok $? "再次 rollback 後仍 byte-identical"

# --- 再套用 → 另一個部署換掉 chunk 檔名 → rollback 不可蓋回舊 index.html ---
"$APPLY" >/dev/null 2>&1; ok $? "rollback 後可重新 apply"
sed 's#assets/index-D19Hwa_R.js#assets/index-BPyJOVV_.js#g' "$NEW" > "$WORK/swap" && cat "$WORK/swap" > "$NEW"   # 模擬 guardrails 只換檔名
"$ROLL" >/dev/null 2>&1; ok $? "（模擬 guardrails 換 chunk 後）rollback exit 0"
[ "$(cnt 'index-BPyJOVV_.js' "$NEW")" -ge 1 ] && [ "$(cnt 'index-D19Hwa_R.js' "$NEW")" = 0 ] && [ "$(cnt 'astai-digital-mt-rename' "$NEW")" = 0 ]; ok $? "rollback 只移除改名區塊，保留 guardrails 換上的新 chunk 檔名"
sed 's#assets/index-BPyJOVV_.js#assets/index-D19Hwa_R.js#g' "$NEW" | cmp -s - "$ORIG"; ok $? "其餘內容與原始一致（僅 chunk 檔名不同）"
cat "$ORIG" > "$NEW"
# RESTORE_BACKUP=1
"$APPLY" >/dev/null 2>&1; RESTORE_BACKUP=1 "$ROLL" >/dev/null 2>&1; ok $? "RESTORE_BACKUP=1 rollback exit 0"
cmp -s "$ORIG" "$NEW"; ok $? "RESTORE_BACKUP=1 後 byte-identical"
# 舊版／被改過的區塊 → apply 取代成新版（仍只有 1 份）
"$APPLY" >/dev/null 2>&1; sed '/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/s/數位員工/XXXX/' "$NEW" > "$WORK/stale"; cat "$WORK/stale" > "$NEW"
"$APPLY" >/dev/null 2>&1; ok $? "區塊內容不同時 apply exit 0"
awk '/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/' "$NEW" | cmp -s - "$PKGD/snippet.html" && [ "$(cnt 'astai-digital-mt-rename:begin' "$NEW")" = 1 ]; ok $? "舊區塊被取代為新版、仍只有 1 份"
"$ROLL" >/dev/null 2>&1; cmp -s "$ORIG" "$NEW"; ok $? "最後 rollback 仍 byte-identical"

# --- 部署鎖：被占用 → 等待並逾時 ---
mkdir "$LOCK"
t0=$(date +%s); out=$("$APPLY" 2>&1); rc=$?; t1=$(date +%s)
[ "$rc" = 5 ]; ok $? "鎖被占用：apply 逾時 exit 5"
[ $((t1-t0)) -ge "$LOCK_MAX_WAIT_SEC" ]; ok $? "鎖被占用：確實等待 ≥ ${LOCK_MAX_WAIT_SEC}s（實際 $((t1-t0))s）"
echo "$out" | grep -q "部署鎖被占用"; ok $? "等待時有印出重試訊息"
cmp -s "$ORIG" "$NEW"; ok $? "逾時後 index.html 未變更"
[ -d "$LOCK" ]; ok $? "逾時後別人的鎖仍在（只移除自己建立的）"
"$ROLL" >/dev/null 2>&1; [ $? = 5 ]; ok $? "rollback 逾時 exit 5"
[ -d "$LOCK" ]; ok $? "rollback 逾時後別人的鎖仍在"
# --- 鎖在等待中被釋放 → 取得鎖並成功 ---
( sleep 2; rmdir "$LOCK" ) &
out=$(LOCK_MAX_WAIT_SEC=10 "$APPLY" 2>&1); rc=$?; wait
ok $rc "等待中鎖被釋放 → apply 成功 exit 0"
echo "$out" | grep -q "已取得部署鎖"; ok $? "有印出已取得部署鎖"
[ ! -e "$LOCK" ]; ok $? "成功後鎖已移除"
[ "$(cnt 'astai-digital-mt-rename:begin' "$NEW")" = 1 ]; ok $? "等鎖後確實已注入"

# --- SHA256 不符 → exit 3、鎖已移除、未變更 ---
"$ROLL" >/dev/null 2>&1
cp -R "$PKGD" "$WORK/pkg_bad"; echo "<!-- tamper -->" >> "$WORK/pkg_bad/snippet.html"
"$WORK/pkg_bad/apply_digital_mt_rename.sh" >/dev/null 2>&1; [ $? = 3 ]; ok $? "SHA256 不符 exit 3"
[ ! -e "$LOCK" ] && cmp -s "$ORIG" "$NEW"; ok $? "SHA256 不符：鎖已移除且 index.html 未變更"
# --- 前置條件不符（缺 index.html）→ exit 2、鎖已移除 ---
ASTAI_ROOT="$WORK/nothing" "$APPLY" >/dev/null 2>&1; [ $? = 2 ]; ok $? "缺 index.html exit 2"

# --- 全程沒有呼叫 docker（不重啟容器）---
[ ! -e "$WORK/docker.calls" ]; ok $? "全程未呼叫 docker"
# --- bash 3.2 相容性靜態檢查：變數後直接接全形字元（不帶大括號）---
! grep -nP '\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7F]' "$PKGD"/*.sh >/dev/null; ok $? "腳本無「變數後緊接全形字元」寫法（macOS bash 3.2）"
echo; echo "合計：PASS ${pass} / FAIL ${failn}"; [ "$failn" = 0 ]
