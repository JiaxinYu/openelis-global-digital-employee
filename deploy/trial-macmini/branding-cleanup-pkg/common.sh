# apply / rollback 共用（由兩個腳本 source）。相容 macOS bash 3.2 與 BSD 工具。
ROOT="${ASTAI_ROOT:-$HOME/astai-trial}"; ROOT="${ROOT%/}"
TARGET="${TARGET:-$ROOT/fe-dist}"; TARGET="${TARGET%/}"
BACKUP_ROOT="${BACKUP_ROOT:-$ROOT/backups}"
LOCK_DIR="${DEPLOY_LOCK:-$ROOT/.deploy.lock}"
LOCK_RETRY_SEC="${LOCK_RETRY_SEC:-15}"
LOCK_MAX_WAIT_SEC="${LOCK_MAX_WAIT_SEC:-600}"
INDEX="$TARGET/index.html"
if command -v sha256sum >/dev/null 2>&1; then SHA() { sha256sum "$1" | cut -d' ' -f1; }; else SHA() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi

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
  echo "== 已取得部署鎖 $LOCK_DIR"
}
