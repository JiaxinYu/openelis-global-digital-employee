# apply / rollback 共用（由兩個腳本 source）。相容 macOS bash 3.2 與 BSD 工具。
# docker 環境（Mac：OrbStack）。測試時可用 DOCKER=<假 docker 路徑> 覆寫。
export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:${PATH}"
export DOCKER_HOST="${DOCKER_HOST:-unix://${HOME}/.orbstack/run/docker.sock}"
DOCKER="${DOCKER:-docker}"
DB="${DB_CONTAINER:-oe-full-db.openelis.org-1}"
ROOT="${ASTAI_ROOT:-$HOME/astai-trial}"; ROOT="${ROOT%/}"
TARGET="${TARGET:-$ROOT/fe-dist}"; TARGET="${TARGET%/}"
BACKUP_ROOT="${BACKUP_ROOT:-$ROOT/backups}"
LOCK_DIR="${DEPLOY_LOCK:-$ROOT/.deploy.lock}"
LOCK_RETRY_SEC="${LOCK_RETRY_SEC:-15}"
LOCK_MAX_WAIT_SEC="${LOCK_MAX_WAIT_SEC:-600}"
INDEX="$TARGET/index.html"
LEDGER="$BACKUP_ROOT/.zh_tw_ledger"        # 累積紀錄：本包新增的 chunk 檔名與 DB id（rollback 精準刪除用）
MARK_A="astai-zh-tw"
MARK_B="astai-zh-tw-b"
if command -v sha256sum >/dev/null 2>&1; then SHA() { sha256sum "$1" | cut -d' ' -f1; }; else SHA() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi

# 對 DB 執行 SQL（stdin → psql）；-t -A 讓輸出只有資料列
psql_run() { "$DOCKER" exec -i "$DB" psql -X -q -t -A -v ON_ERROR_STOP=1 -U admin -d clinlims; }

LOCK_OWNED=0
release_lock() { if [ "$LOCK_OWNED" = 1 ]; then rm -rf "$LOCK_DIR"; LOCK_OWNED=0; fi; }

# 部署鎖：mkdir 原子建立；被占用就每 LOCK_RETRY_SEC 秒重試，最多 LOCK_MAX_WAIT_SEC 秒；逾時回傳 1，不做任何變更
acquire_lock() {
  waited=0
  mkdir -p "$(dirname "$LOCK_DIR")"
  while ! mkdir "$LOCK_DIR" 2>/dev/null; do
    if [ "$waited" -ge "$LOCK_MAX_WAIT_SEC" ]; then
      echo "取不到部署鎖 ${LOCK_DIR}（已等 ${waited} 秒；另一個部署可能仍在進行）。未做任何變更。" >&2
      return 1
    fi
    echo "部署鎖被占用（${LOCK_DIR}），${LOCK_RETRY_SEC} 秒後重試（已等 ${waited}/${LOCK_MAX_WAIT_SEC} 秒）…"
    sleep "$LOCK_RETRY_SEC"
    waited=$((waited + LOCK_RETRY_SEC))
  done
  LOCK_OWNED=1   # 只有真的 mkdir 成功才標記，trap 只會移除自己建立的鎖
  echo "$$" > "$LOCK_DIR/pid" 2>/dev/null || true
  echo "== 已取得部署鎖 ${LOCK_DIR}"
}

# 取出 SQL 檔的某一段。$1=檔案 $2=common|plan|apply
# 檔案以 "-- @@PLAN@@" / "-- @@APPLY@@" 分段；common = 第一個標記之前
sql_section() {
  awk -v want="$2" '
    /^-- @@PLAN@@/  { sec = "plan"; next }
    /^-- @@APPLY@@/ { sec = "apply"; next }
    { cur = (sec == "") ? "common" : sec; if (cur == want) print }' "$1"
}

# 去掉 index.html 中某個標記區塊（含標記行）。$1=標記名 → stdout
strip_block() { sed -e "/<!-- $1:begin -->/,/<!-- $1:end -->/d"; }
# 取出標記區塊（含標記行）
get_block() { awk -v b="<!-- $1:begin -->" -v e="<!-- $1:end -->" 'index($0, b) { on = 1 } on { print } index($0, e) { on = 0 }' "$2"; }
cnt() { grep -c -F -- "$1" "$2" || true; }
