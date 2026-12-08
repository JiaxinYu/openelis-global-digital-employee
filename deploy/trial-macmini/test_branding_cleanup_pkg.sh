#!/usr/bin/env bash
# 在 box 上模擬 Mac mini 部署：用線上 index.html 複本建一個假的 ~/astai-trial，
# 測 apply / 冪等 / DRY_RUN / rollback / 部署鎖。
#   ONLINE_DIR=/workspace/branding-cleanup  ./test_branding_cleanup_pkg.sh
# 只用靜態、公開的資源；不碰真實 ~/astai-trial，不重啟任何容器。等待時間以 LOCK_RETRY_SEC / LOCK_MAX_WAIT_SEC 縮短。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ONLINE_DIR="${ONLINE_DIR:-/workspace/branding-cleanup}"
SRC_INDEX="$ONLINE_DIR/index.html"; PUB="$ONLINE_DIR/pubdist"
[ -f "$SRC_INDEX" ] && [ -d "$PUB" ] || { echo "缺 $SRC_INDEX 或 $PUB" >&2; exit 2; }
WORK="$(mktemp -d "${TMPDIR:-/tmp}/astai-brtest.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
pass=0; failn=0
ok() { if [ "$1" = 0 ]; then pass=$((pass+1)); echo "PASS $2"; else failn=$((failn+1)); echo "FAIL $2"; fi; }
t() { desc="$1"; shift; "$@" >/dev/null 2>&1; ok $? "$desc"; }
cnt() { grep -c "$1" "$2" || true; }
NEWFILES="images/astai-favicon-blank-v1.png images/astai-apple-touch-blank-v1.png images/astai-header-logo-v1.png images/astai-login-logo-v1.png manifest-astai-v1.json"

# 1) 先打成「單一 tarball」再解壓測試（和實際部署一致）
"$HERE/make_branding_cleanup_tarball.sh" "$WORK/out" testv >/dev/null || { echo "打包失敗"; exit 2; }
mkdir -p "$WORK/pkg"; tar -C "$WORK/pkg" -xzf "$WORK/out/astai-branding-cleanup-testv.tar.gz"
PKGD="$WORK/pkg/branding-cleanup-pkg"
APPLY="$PKGD/apply_branding_cleanup.sh"; ROLL="$PKGD/rollback_branding_cleanup.sh"

# 2) 假的 ~/astai-trial
export ASTAI_ROOT="$WORK/astai-trial"; FE="$ASTAI_ROOT/fe-dist"; LOCK="$ASTAI_ROOT/.deploy.lock"
mkdir -p "$FE/assets" "$FE/images"
cp "$SRC_INDEX" "$FE/index.html"
cp -p "$PUB"/manifest.json "$PUB"/service-worker.js "$PUB"/remoteEntry.js "$PUB"/astai-google-login_v2.js "$FE/"
cp -p "$PUB"/images/* "$FE/images/"; cp -p "$PUB"/assets/* "$FE/assets/"
# index.html 引用但未下載的檔案：補空檔，讓「引用檔存在」檢查有意義
for ref in $(grep -oE '(src|href)="/[^"]+"' "$FE/index.html" | sed -E 's/^(src|href)="//; s/"$//' | sort -u); do
  [ -e "$FE$ref" ] || { mkdir -p "$(dirname "$FE$ref")"; : > "$FE$ref"; }
done
ORIG="$WORK/index.orig.html"; cp "$FE/index.html" "$ORIG"
INODE0=$(ls -i "$FE/index.html" | cut -d' ' -f1)
export LOCK_RETRY_SEC=1 LOCK_MAX_WAIT_SEC=3
NEW="$FE/index.html"
# 同名保底檔：來源（astai 圖）與原始 OpenELIS 圖的指紋
ASSETS="${ASSETS_DIR:-/workspace/branding-cleanup/assets}"
SH() { sha256sum "$1" | cut -d' ' -f1; }
H_BADGE=$(SH "$ASSETS/astai-header-logo-badge.png"); H_LOGIN=$(SH "$ASSETS/astai-login-logo-blue.png"); H_BLANK=$(SH "$ASSETS/astai-blank-favicon-16.png")
O_LOGO=$(SH "$FE/images/openelis_logo.png"); O_FULL=$(SH "$FE/images/openelis_logo_full.png"); O_FAV=$(SH "$FE/images/favicon-16x16.png")
[ "$O_LOGO" != "$H_BADGE" ] && [ "$O_FULL" != "$H_LOGIN" ] && [ "$O_FAV" != "$H_BLANK" ]; ok $? "前置：fe-dist 內三個同名檔原本是 OpenELIS 原圖"

# --- DRY_RUN ---
DRY_RUN=1 "$APPLY" >/dev/null 2>&1; ok $? "DRY_RUN exit 0"
cmp -s "$ORIG" "$NEW"; ok $? "DRY_RUN 未改 index.html"
[ ! -e "$FE/images/astai-header-logo-v1.png" ] && [ ! -d "$ASTAI_ROOT/backups" ]; ok $? "DRY_RUN 未複製檔案、未備份"
[ "$(SH "$FE/images/openelis_logo.png")" = "$O_LOGO" ] && [ "$(SH "$FE/images/openelis_logo_full.png")" = "$O_FULL" ] && [ "$(SH "$FE/images/favicon-16x16.png")" = "$O_FAV" ]; ok $? "DRY_RUN 未覆寫同名檔"
[ ! -e "$LOCK" ]; ok $? "DRY_RUN 不留鎖"

# --- 套用 ---
out=$("$APPLY" 2>&1); rc=$?; echo "$out" | sed 's/^/    | /'
ok $rc "apply exit 0"
[ ! -e "$LOCK" ]; ok $? "apply 結束後鎖已移除"
[ "$(ls -i "$NEW" | cut -d' ' -f1)" = "$INODE0" ]; ok $? "index.html inode 不變"
grep 'rel="icon"' "$NEW" | grep -q 'astai-favicon-blank-v1.png'; ok $? "icon 指向透明檔"
grep 'rel="apple-touch-icon"' "$NEW" | grep -q 'astai-apple-touch-blank-v1.png'; ok $? "apple-touch-icon 指向透明 180 檔"
grep 'rel="manifest"' "$NEW" | grep -q '/manifest-astai-v1.json'; ok $? "manifest 連結改新檔名"
[ "$(cnt 'astai-branding-cleanup:begin' "$NEW")" = 1 ] && [ "$(cnt 'id="astai-branding-cleanup-css"' "$NEW")" = 1 ] && [ "$(cnt 'id="astai-branding-cleanup-js"' "$NEW")" = 1 ]; ok $? "script / style 各注入一份"
for k in 'astai-google-login_v2.js' 'astai-hide-login-notice' '__DE_DISABLE_SSE__' 'localStorage.setItem("locale"' 'Layout-Be6x20k-n.js'; do
  [ "$(cnt "$k" "$NEW")" = "$(cnt "$k" "$ORIG")" ] && [ "$(cnt "$k" "$NEW")" -ge 1 ]; ok $? "保留原內容：$k"
done
# 移除我們的區塊並還原三個連結後，應與原檔相同（證明沒有其他改動；注入時 </head> 前換行，故比對時忽略換行）
sed -e '/astai-branding-cleanup:begin/,/astai-branding-cleanup:end/d' \
    -e '/rel="icon"/s#/images/astai-favicon-blank-v1.png#/images/favicon-16x16.png#' \
    -e '/rel="apple-touch-icon"/s#/images/astai-apple-touch-blank-v1.png#/images/favicon-16x16.png#' \
    -e 's#/manifest-astai-v1.json#/manifest.json#' "$NEW" | tr -d '\n' > "$WORK/s1"
tr -d '\n' < "$ORIG" > "$WORK/o1"; cmp -s "$WORK/s1" "$WORK/o1"; ok $? "index.html 除注入與三個連結外與原檔相同"
BK=$(cat "$ASTAI_ROOT/backups/.last_branding_cleanup_backup")
for f in $NEWFILES; do t "已複製 $f" test -s "$FE/$f"; done
cmp -s "$FE/manifest.json" "$PUB/manifest.json" && [ -s "$FE/images/openelis_logo.png" ] && [ -s "$FE/images/favicon-16x16.png" ]; ok $? "舊 manifest.json 未動；同名圖檔仍存在（內容已換）"
[ "$(SH "$FE/images/openelis_logo.png")" = "$H_BADGE" ]; ok $? "同名保底：images/openelis_logo.png = astai header 徽章 logo"
[ "$(SH "$FE/images/openelis_logo_full.png")" = "$H_LOGIN" ]; ok $? "同名保底：images/openelis_logo_full.png = astai 登入 logo"
[ "$(SH "$FE/images/favicon-16x16.png")" = "$H_BLANK" ]; ok $? "同名保底：images/favicon-16x16.png = 透明 PNG"
python3 -I -c "
import sys,struct,zlib
d=open(sys.argv[1],'rb').read(); assert d[:8]==bytes([137,80,78,71,13,10,26,10])
w,h,bd,ct=struct.unpack('>IIBB',d[16:26]); assert (w,h,bd,ct)==(16,16,8,6)
i=8;idat=b''
while i<len(d):
    n,=struct.unpack('>I',d[i:i+4]);t=d[i+4:i+8]
    if t==b'IDAT': idat+=d[i+8:i+8+n]
    i+=12+n
r=zlib.decompress(idat); st=w*4+1
# 未過濾（filter 0）時 alpha 全 0；不是 filter 0 就當不合格
ok=all(r[y*st]==0 and all(r[y*st+1+x*4+3]==0 for x in range(w)) for y in range(h)); sys.exit(0 if ok else 1)" "$FE/images/favicon-16x16.png"; ok $? "同名 favicon 為合法 16×16 RGBA 且 alpha 全 0"
[ "$(SH "$BK/images/openelis_logo.png")" = "$O_LOGO" ] && [ "$(SH "$BK/images/openelis_logo_full.png")" = "$O_FULL" ] && [ "$(SH "$BK/images/favicon-16x16.png")" = "$O_FAV" ]; ok $? "備份內保有三個原始 OpenELIS 圖檔（可 rollback）"
[ -f "$BK/index.html" ] && cmp -s "$BK/index.html" "$ORIG"; ok $? "備份 index.html 與原檔相同（$(basename "$BK" | sed 's/[0-9]\{8\}-[0-9]\{6\}/<TS>/')）"
[ "$(wc -l < "$BK/.added_by_branding_cleanup" | tr -d ' ')" = 5 ]; ok $? "新增檔案清單 5 筆"

# --- 冪等 ---
nb=$(ls "$ASTAI_ROOT/backups" | grep -c 'fe-dist.branding-cleanup')
cp "$NEW" "$WORK/after1.html"
out=$("$APPLY" 2>&1); rc=$?
ok $rc "第二次 apply exit 0"; echo "$out" | grep -q 'already applied'; ok $? "第二次顯示 already applied"
cmp -s "$WORK/after1.html" "$NEW"; ok $? "第二次 index.html 不變"
[ "$(ls "$ASTAI_ROOT/backups" | grep -c 'fe-dist.branding-cleanup')" = "$nb" ]; ok $? "第二次不再備份"
[ ! -e "$LOCK" ]; ok $? "第二次結束後鎖已移除"

# --- 從舊版注入區塊升級（模擬 v1 包已套用過：區塊內容不同）---
sed 's#openelis_logo\[^\\/\]\*#openelis_logo(_full)?#' "$NEW" > "$WORK/old.html"; cat "$WORK/old.html" > "$NEW"   # cat 寫回以保留 inode
grep -q 'OE_LOGO = /(^|\\/)openelis_logo(_full)?' "$NEW"; ok $? "（升級情境）已把區塊改成舊版內容"
out=$("$APPLY" 2>&1); rc=$?; ok $rc "升級：舊版區塊 → apply exit 0"
echo "$out" | grep -q 'already applied'; [ $? -ne 0 ]; ok $? "升級：不再誤判為 already applied"
[ "$(cnt 'astai-branding-cleanup:begin' "$NEW")" = 1 ] && grep -q 'function mapSrc' "$NEW"; ok $? "升級：只有一份區塊且為新版（含 prototype 攔截）"
nb2=$(ls "$ASTAI_ROOT/backups" | grep -c 'fe-dist.branding-cleanup'); [ "$nb2" -ge 2 ]; ok $? "升級：另做了一份備份"
# 回到最原始（還原第一份備份），再重新套用一次，讓後面的 rollback 測試以「最新備份 = 原始狀態」進行
"$ROLL" "$BK" >/dev/null 2>&1; cmp -s "$ORIG" "$NEW"; ok $? "升級後 rollback 第一份備份 → index.html 回到原檔"
"$APPLY" >/dev/null 2>&1; ok $? "重新套用（供後續 rollback 測試）"
BK=$(cat "$ASTAI_ROOT/backups/.last_branding_cleanup_backup")

# --- rollback ---
"$ROLL" >/dev/null 2>&1; ok $? "rollback exit 0"
cmp -s "$ORIG" "$NEW"; ok $? "rollback 後 index.html 與原檔 byte-identical"
[ "$(ls -i "$NEW" | cut -d' ' -f1)" = "$INODE0" ]; ok $? "rollback 後 inode 不變"
for f in $NEWFILES; do [ ! -e "$FE/$f" ]; ok $? "rollback 移除 $f"; done
cmp -s "$FE/manifest.json" "$PUB/manifest.json" && [ -s "$FE/images/openelis_logo.png" ]; ok $? "rollback 後舊檔仍在"
[ "$(SH "$FE/images/openelis_logo.png")" = "$O_LOGO" ] && [ "$(SH "$FE/images/openelis_logo_full.png")" = "$O_FULL" ] && [ "$(SH "$FE/images/favicon-16x16.png")" = "$O_FAV" ]; ok $? "rollback 還原三個原始 OpenELIS 圖檔（sha256 與套用前相同）"
diff -r "$BK" "$FE" 2>&1 | grep -v 'added_by_branding_cleanup' | grep -q .; [ $? -ne 0 ]; ok $? "rollback 後 fe-dist 與備份內容一致"
[ ! -e "$LOCK" ]; ok $? "rollback 結束後鎖已移除"

# --- 目標不存在的同名檔：略過、不建立 ---
rm "$FE/images/openelis_logo_full.png"
out=$("$APPLY" 2>&1); rc=$?; ok $rc "目標缺 openelis_logo_full.png：apply exit 0"
[ ! -e "$FE/images/openelis_logo_full.png" ]; ok $? "缺的同名檔不會被憑空建立"
echo "$out" | grep -q '略過（目標不存在）：images/openelis_logo_full.png'; ok $? "有顯示略過訊息"
[ "$(SH "$FE/images/openelis_logo.png")" = "$H_BADGE" ]; ok $? "其餘同名檔照常覆寫"
"$ROLL" >/dev/null 2>&1; ok $? "（缺檔情境）rollback exit 0"
[ ! -e "$FE/images/openelis_logo_full.png" ] && [ "$(SH "$FE/images/openelis_logo.png")" = "$O_LOGO" ]; ok $? "（缺檔情境）rollback 後維持缺檔、其餘還原"
cp -p "$PUB/images/openelis_logo_full.png" "$FE/images/openelis_logo_full.png"
cmp -s "$ORIG" "$NEW"; ok $? "（缺檔情境）rollback 後 index.html 與原檔相同"

# --- 鎖被占用：等待並逾時失敗，不變更 ---
mkdir "$LOCK"   # 模擬另一個部署持有鎖
t0=$(date +%s); out=$("$APPLY" 2>&1); rc=$?; t1=$(date +%s)
[ "$rc" = 5 ]; ok $? "鎖被占用：apply 逾時 exit 5（實際 $rc）"
[ $((t1-t0)) -ge "$LOCK_MAX_WAIT_SEC" ]; ok $? "鎖被占用：確實等待 ≥ ${LOCK_MAX_WAIT_SEC}s（實際 $((t1-t0))s）"
echo "$out" | grep -q '重試'; ok $? "鎖被占用：有顯示重試訊息"
cmp -s "$ORIG" "$NEW" && [ ! -e "$FE/images/astai-header-logo-v1.png" ]; ok $? "逾時未做任何變更"
[ -d "$LOCK" ]; ok $? "逾時後別人的鎖仍在（只移除自己建立的）"
"$ROLL" >/dev/null 2>&1; [ $? = 5 ]; ok $? "鎖被占用：rollback 也逾時 exit 5"
[ -d "$LOCK" ]; ok $? "rollback 逾時後別人的鎖仍在"
# 鎖在等待中被釋放 → 應取得鎖並套用
( sleep 2; rmdir "$LOCK" ) &
out=$(LOCK_MAX_WAIT_SEC=10 "$APPLY" 2>&1); rc=$?; wait
ok $rc "等待期間鎖釋放後 apply 成功"; echo "$out" | grep -q '已取得部署鎖'; ok $? "有取得鎖的訊息"
[ ! -e "$LOCK" ]; ok $? "成功後鎖已移除"
grep -q 'astai-branding-cleanup-js' "$NEW"; ok $? "等待後確實套用"

# --- 失敗路徑：包內檔案被竄改 → exit 3，鎖移除、不變更 ---
"$ROLL" >/dev/null 2>&1
echo x >> "$PKGD/files/manifest-astai-v1.json"
"$APPLY" >/dev/null 2>&1; rc=$?; [ "$rc" = 3 ]; ok $? "SHA256 不符 exit 3（實際 $rc）"
[ ! -e "$LOCK" ] && cmp -s "$ORIG" "$NEW"; ok $? "SHA256 不符：鎖已移除且未變更"

echo "----"; echo "通過 $pass，失敗 $failn"; [ "$failn" = 0 ]
