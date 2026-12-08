#!/bin/bash
# 部署包自動測試：假 Mac 目錄 + 假 docker，用 /bin/bash 跑 apply → 再 apply（冪等）→ rollback → 再 rollback。
# 用法： bash deploy/zh-tw-locale/tests/test_package.sh   （需要 python3、node；live 快照預設 /workspace/zh-tw-locale/live）
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
DEP="$(cd "$HERE/.." && pwd)"
LIVE="${LIVE_SNAPSHOT:-/workspace/zh-tw-locale/live}"
W="$(mktemp -d "${TMPDIR:-/tmp}/zhtw-pkgtest.XXXXXX")"
[ -n "$W" ] && [ -d "$W" ] || { echo "mktemp 失敗"; exit 1; }
trap 'rm -rf "${W:?}"' EXIT
PASS=0; FAILN=0
ok()   { PASS=$((PASS+1)); echo "  PASS $1"; }
bad()  { FAILN=$((FAILN+1)); echo "  FAIL $1"; }
check(){ if [ "$1" = 0 ]; then ok "$2"; else bad "$2"; fi; }

# ---- 打包 ----
PKG_VERSION=t OUT_DIR="$W/out" /bin/bash "$DEP/make-package.sh" >/dev/null || { echo "make-package 失敗"; exit 1; }
mkdir -p "$W/x" && tar xzf "$W/out/astai-zh-tw-locale-t.tar.gz" -C "$W/x"
P="$W/x/zh-tw-locale-pkg"
for f in apply_zh_tw.sh rollback_zh_tw.sh common.sh SHA256SUMS MANIFEST.txt snippet_a.html snippet_b.html sql/supported_locale.sql sql/localization_zh.sql README_zh.md; do
  [ -e "$P/$f" ] || bad "包內缺 $f"
done
ls "$P"/files/assets/messages-zh_TW-*.js >/dev/null 2>&1 && ok "包內有 messages-zh_TW-*.js" || bad "包內缺 chunk"
[ "$(head -n 1 "$P/apply_zh_tw.sh")" = "#!/bin/bash" ] && [ "$(head -n 1 "$P/rollback_zh_tw.sh")" = "#!/bin/bash" ] && ok "shebang 是 #!/bin/bash" || bad "shebang"
# setval(regclass, bigint)：所有 setval( 呼叫的第二參數必須含 ::bigint（id 是 numeric，否則 Postgres 報 function setval(unknown, numeric) does not exist）
if python3 -I - "$P/sql" "$HERE/.." <<'PY'
import re, sys, glob
files = glob.glob(sys.argv[1] + "/*.sql") + [sys.argv[2] + "/supported_locale.sql", sys.argv[2] + "/gen_sql.py"]
n = 0; bad = 0
for f in files:
    t = open(f, encoding="utf-8").read()
    for m in re.finditer(r"setval\(", t):
        i = m.end(); depth = 1; args = [""]; in_s = False
        while depth and i < len(t):
            c = t[i]
            if c == "'": in_s = not in_s
            if not in_s:
                if c == "(": depth += 1
                elif c == ")":
                    depth -= 1
                    if not depth: break
                elif c == "," and depth == 1: args.append(""); i += 1; continue
            args[-1] += c; i += 1
        n += 1
        if len(args) < 2 or "::bigint" not in args[1]:
            print("setval 第二參數缺 ::bigint:", f); bad += 1
sys.exit(1 if bad or n < 2 else 0)
PY
then ok "所有 setval( 第二參數含 ::bigint"; else bad "setval 第二參數缺 ::bigint"; fi
# bash 3.2 / BSD 相容性靜態檢查
if grep -nE 'declare -A|mapfile|readarray|\|&|\$\{[A-Za-z_]+,,\}|\$\{[A-Za-z_]+\^\^\}|grep -P|readlink -f|date -d|sed -i' "$P"/*.sh; then
  bad "含 bash4 / GNU-only 語法"; else ok "無 bash4 / GNU-only 語法"; fi
# 變數後面緊接全形字元必須寫成 ${VAR}
if python3 -I - "$P" <<'PY'
import re, sys, glob
bad = 0
for f in glob.glob(sys.argv[1] + "/*.sh"):
    for i, line in enumerate(open(f, encoding="utf-8"), 1):
        if line.lstrip().startswith("#"): continue
        for m in re.finditer(r"\$([A-Za-z_][A-Za-z0-9_]*)([^\x00-\x7f])", line):
            print("%s:%d: $%s 後面緊接全形字元" % (f, i, m.group(1))); bad = 1
sys.exit(bad)
PY
then ok "變數後面沒有緊接全形字元"; else bad "變數後緊接全形字元"; fi
if command -v shellcheck >/dev/null 2>&1; then
  shellcheck -s bash -S error "$P/apply_zh_tw.sh" "$P/rollback_zh_tw.sh" "$P/common.sh" >/dev/null 2>&1; check $? "shellcheck（error 等級）"
else echo "  SKIP shellcheck 未安裝"; fi
bash --posix -n "$P/apply_zh_tw.sh" 2>/dev/null; check $? "bash --posix -n apply"
bash --posix -n "$P/rollback_zh_tw.sh" 2>/dev/null; check $? "bash --posix -n rollback"
/bin/bash -n "$P/common.sh"; check $? "bash -n common.sh"

# ---- 假 Mac 環境 ----
mkenv() {
  rm -rf "${W:?}/home" "${W:?}/state"; mkdir -p "$W/home/astai-trial/fe-dist/assets" "$W/state"
  cp "$LIVE/index.html" "$W/home/astai-trial/fe-dist/index.html"
  # index.html 引用的本機檔都建空檔；Layout chunk 用線上真檔（含 "./zh.json":… 載入點）
  for ref in $(grep -oE '(src|href)="/[^"]+"' "$LIVE/index.html" | sed -E 's/^(src|href)="//; s/"$//' | sort -u); do
    p="${ref%%\?*}"; mkdir -p "$W/home/astai-trial/fe-dist$(dirname "$p")"; : > "$W/home/astai-trial/fe-dist$p"
  done
  cp "$LIVE/Layout-Be6x20k-n.js" "$W/home/astai-trial/fe-dist/assets/Layout-Be6x20k-n.js"
  echo 'var x=1;' > "$W/home/astai-trial/fe-dist/assets/messages-zh-BdqYCq7cn.js"
  cp "$W/home/astai-trial/fe-dist/index.html" "$W/index.orig"
  : > "$W/fake.log"
}
run() { # $1=腳本
  HOME="$W/home" ASTAI_ROOT="$W/home/astai-trial" DOCKER="$HERE/fake_docker.sh" FAKE_LOG="$W/fake.log" FAKE_STATE="$W/state" \
    LOCK_RETRY_SEC=1 LOCK_MAX_WAIT_SEC=2 /bin/bash "$P/$1" > "$W/out.txt" 2>&1
}
IDX="$W/home/astai-trial/fe-dist/index.html"
AS="$W/home/astai-trial/fe-dist/assets"
LEDGER="$W/home/astai-trial/backups/.zh_tw_ledger"
CHUNK="$(cd "$P/files/assets" && ls messages-zh_TW-*.js)"
c() { grep -c -F -- "$1" "$2" || true; }

echo "== 1. DRY_RUN：不改任何東西、不取鎖"
mkenv
DRY_RUN=1 run apply_zh_tw.sh; check $? "DRY_RUN exit 0"
cmp -s "$W/index.orig" "$IDX"; check $? "DRY_RUN 後 index.html 不變"
[ ! -e "$AS/$CHUNK" ] && [ ! -d "$W/home/astai-trial/backups" ] && [ ! -e "$W/home/astai-trial/.deploy.lock" ]; check $? "DRY_RUN 無 chunk／備份／鎖"
grep -q 'messages-zh-BdqYCq7cn.js' "$W/out.txt"; check $? "DRY_RUN 印出掃描到的 zh chunk 名稱"
! grep -q 'INSERT INTO clinlims.supported_locale (' "$W/fake.log"; check $? "DRY_RUN 沒有送出寫入 SQL"

echo "== 2. apply"
run apply_zh_tw.sh; rc=$?; check $rc "apply exit 0"; [ "$rc" = 0 ] || cat "$W/out.txt"
[ "$(c '<!-- astai-zh-tw:begin -->' "$IDX")" = 1 ] && [ "$(c '<!-- astai-zh-tw-b:begin -->' "$IDX")" = 1 ]; check $? "兩個注入區塊各 1 個"
grep -q "\"/assets/messages-zh-BdqYCq7cn.js\":\"/assets/$CHUNK\"" "$IDX" && grep -q "\"/assets/messages-zh-BdqYCq7c.js\":\"/assets/$CHUNK\"" "$IDX"; check $? "importmap 含線上與舊 build 兩個 zh chunk 鍵"
[ -f "$AS/$CHUNK" ]; check $? "新 chunk 已複製"
[ "$(c 'localStorage.setItem("locale"' "$IDX")" = 1 ] && [ "$(c '__DE_DISABLE_SSE__' "$IDX")" = "$(c '__DE_DISABLE_SSE__' "$W/index.orig")" ] && [ "$(c 'astai-hide-login-notice' "$IDX")" = "$(c 'astai-hide-login-notice' "$W/index.orig")" ]; check $? "既有注入數量不變（強制英文 / SSE / hide-login-notice）"
ln_a=$(grep -n 'type="importmap"' "$IDX" | head -n 1 | cut -d: -f1); ln_m=$(grep -n '<script type="module"' "$IDX" | head -n 1 | cut -d: -f1)
[ "$ln_a" -lt "$ln_m" ]; check $? "importmap 在第一個 module script 之前"
awk '/astai-zh-tw-b:begin/{f=NR} /<script type="module"/{if(!m)m=NR} END{exit !(f<m)}' "$IDX"; check $? "區塊 B 在第一個 module script 之前"
python3 -I - "$W/index.orig" "$IDX" <<'PY'
import sys
o = open(sys.argv[1], encoding="utf-8").read().splitlines()
n = open(sys.argv[2], encoding="utf-8").read().splitlines()
it = iter(n)
sys.exit(0 if all(any(l == x for x in it) for l in o) else 1)
PY
check $? "原 index.html 每一行仍依序存在（只插入、不刪改）"
grep -q 'BEGIN;' "$W/fake.log" && grep -q 'COMMIT;' "$W/fake.log" && grep -q "INSERT INTO clinlims.supported_locale" "$W/fake.log" && grep -q "INSERT INTO clinlims.localization_value" "$W/fake.log"; check $? "DB SQL 在單一 transaction（BEGIN…COMMIT）內送出"
grep -q "'zh', m.zh_value" "$W/fake.log"; check $? "localization SQL 插入 locale='zh'"
BKCOUNT=$(ls -d "$W/home/astai-trial/backups"/zh-tw-locale.* 2>/dev/null | wc -l | tr -d ' ')
[ "$BKCOUNT" = 1 ] && [ -f "$W/home/astai-trial/backups/.last_zh_tw_backup" ] && cmp -s "$W/index.orig" "$(cat "$W/home/astai-trial/backups/.last_zh_tw_backup")/index.html"; check $? "備份目錄 1 個、含原 index.html，並寫 .last_zh_tw_backup"
grep -q '^SL:9' "$LEDGER" && grep -q '^LV:7002' "$LEDGER" && grep -q "^CH:$CHUNK" "$LEDGER"; check $? "ledger 記下新插入的 DB id 與 chunk"
[ ! -e "$W/home/astai-trial/.deploy.lock" ]; check $? "apply 結束後鎖已釋放"
cp "$IDX" "$W/index.applied"

echo "== 3. 再 apply（冪等）"
run apply_zh_tw.sh; check $? "第二次 apply exit 0"
grep -q 'already applied' "$W/out.txt"; check $? "輸出 already applied"
cmp -s "$W/index.applied" "$IDX"; check $? "第二次 apply 後 index.html 與第一次相同"
[ "$(ls -d "$W/home/astai-trial/backups"/zh-tw-locale.* | wc -l | tr -d ' ')" = 1 ]; check $? "第二次 apply 沒有新增備份"
[ "$(grep -c '^LV:' "$LEDGER")" = 3 ]; check $? "ledger 沒有重複記錄"

echo "== 4. 其他部署包之後改了 index.html → rollback 只移除本包區塊"
echo '<!-- other-package-after-apply -->' >> "$IDX"
echo "== 5. rollback"
run rollback_zh_tw.sh; rc=$?; check $rc "rollback exit 0"; [ "$rc" = 0 ] || cat "$W/out.txt"
[ "$(c 'astai-zh-tw' "$IDX")" = 0 ]; check $? "區塊已移除"
grep -q 'other-package-after-apply' "$IDX"; check $? "別人之後加的內容保留（沒有整份覆蓋）"
python3 -I - "$W/index.orig" "$IDX" <<'PY'
import sys
o = open(sys.argv[1], encoding="utf-8").read()
n = open(sys.argv[2], encoding="utf-8").read().replace("<!-- other-package-after-apply -->\n", "")
sys.exit(0 if o == n else 1)
PY
check $? "移除後與原始 index.html 位元組相同（扣掉別人加的那行）"
[ ! -e "$AS/$CHUNK" ]; check $? "新 chunk 已刪除"
[ -f "$AS/messages-zh-BdqYCq7cn.js" ]; check $? "既有 assets 未動"
grep -q "DELETE FROM clinlims.localization_value WHERE locale = 'zh' AND id IN (7001,7002,7003)" "$W/fake.log" && grep -q "DELETE FROM clinlims.supported_locale WHERE .* id IN (9)" "$W/fake.log"; check $? "DB 依 ledger 精準刪除 id"
[ ! -e "$W/state/applied" ]; check $? "假 DB 已回到未套用狀態"
[ ! -e "$W/home/astai-trial/.deploy.lock" ]; check $? "rollback 結束後鎖已釋放"

echo "== 6. 再 rollback（冪等）"
cp "$IDX" "$W/index.rb1"
run rollback_zh_tw.sh; check $? "第二次 rollback exit 0"
cmp -s "$W/index.rb1" "$IDX"; check $? "第二次 rollback 不改 index.html"

echo "== 7. 取不到鎖 → exit 5，不動任何東西，且不移除別人的鎖"
mkenv; mkdir "$W/home/astai-trial/.deploy.lock"
run apply_zh_tw.sh; rc=$?
[ "$rc" = 5 ]; check $? "鎖被占用時 apply exit 5（實際 $rc）"
cmp -s "$W/index.orig" "$IDX" && [ ! -e "$AS/$CHUNK" ]; check $? "逾時後未做任何變更"
[ -d "$W/home/astai-trial/.deploy.lock" ]; check $? "別人的鎖沒有被移除"
rmdir "$W/home/astai-trial/.deploy.lock"

echo "== 8. sha256 不符 → exit 3"
mkenv; echo "tamper" >> "$P/snippet_b.html"
run apply_zh_tw.sh; rc=$?; [ "$rc" = 3 ]; check $? "sha256 被改時 apply exit 3（實際 $rc）"
cmp -s "$W/index.orig" "$IDX"; check $? "sha256 失敗時 index.html 不變"
[ ! -e "$W/home/astai-trial/.deploy.lock" ]; check $? "sha256 失敗後鎖已釋放"

echo "== 9. 前置檢查：缺 <meta charset → exit 2"
rm -rf "${W:?}/x" && mkdir -p "$W/x" && tar xzf "$W/out/astai-zh-tw-locale-t.tar.gz" -C "$W/x"
mkenv; grep -v '<meta charset' "$W/index.orig" > "$IDX"
run apply_zh_tw.sh; rc=$?; [ "$rc" = 2 ]; check $? "缺 meta charset 時 exit 2（實際 $rc）"

echo "== 10. importmap 掃描：新 build 的 zh chunk 名稱也會被收進 importmap"
mkenv; sed 's/messages-zh-BdqYCq7cn\.js/messages-zh-NEWNAME99.js/g' "$LIVE/Layout-Be6x20k-n.js" > "$AS/Layout-Be6x20k-n.js"
run apply_zh_tw.sh; check $? "apply exit 0"
grep -q "\"/assets/messages-zh-NEWNAME99.js\":\"/assets/$CHUNK\"" "$IDX"; check $? "掃到並對應新名稱 messages-zh-NEWNAME99.js"

echo "== 11. snippet 邏輯（node 模擬瀏覽器）"
if command -v node >/dev/null 2>&1; then node "$HERE/snippet_b.test.mjs" "$P/snippet_b.html" "$P/snippet_a.html"; check $? "snippet A/B 行為"; else echo "  SKIP node 不存在"; fi

echo "== 12. chunk 內容 = zh_TW.json"
if command -v node >/dev/null 2>&1; then
  cp "$P/files/assets/$CHUNK" "$W/chunk.mjs"
  node -e '
    import(process.argv[1]).then(m=>{const a=m.default,b=require(process.argv[2]);
      const ka=Object.keys(a),kb=Object.keys(b);
      process.exit(ka.length===kb.length&&kb.every(k=>a[k]===b[k])?0:1)}).catch(e=>{console.error(e);process.exit(1)})' "$W/chunk.mjs" "$DEP/../../frontend/src/languages/zh_TW.json"
  check $? "chunk default export 與 zh_TW.json 逐 key 相同"
fi

echo
echo "結果：PASS=$PASS FAIL=$FAILN"
[ "$FAILN" = 0 ]
