# shellcheck shell=bash
# deploy/trial-full 共用函式（被 start.sh / stop.sh / apply_demo_user.sh / branding / locale_en 以 source 載入）
#  - 所有路徑都以本資料夾（TRIAL_DIR）與 repo 根目錄（REPO_ROOT）為準，不寫死 /workspace/...
#  - 密碼只從環境變數或本地 gitignored 檔案讀，任何腳本都不輸出密碼。
TRIAL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; export TRIAL_DIR
REPO_ROOT="$(cd "$TRIAL_DIR/../.." && pwd)"; export REPO_ROOT
COMPOSE_PROJECT="${COMPOSE_PROJECT:-oe-full}"
DB_PORT="${DB_PORT:-15434}"; export DB_PORT
OE_HTTPS_PORT="${OE_HTTPS_PORT:-18443}"
FRONT_PORT="${FRONT_PORT:-18082}"
mkdir -p "$TRIAL_DIR/logs"
# 環境變更紀錄：預設寫到本地 logs/（gitignored）；可用 ENV_ACTIONS_LOG 指到別處
ENV_ACTIONS_LOG="${ENV_ACTIONS_LOG:-$TRIAL_DIR/logs/env_actions.log}"
log(){ echo "$(date '+%F %T %z') [trial-full] $*" | tee -a "$ENV_ACTIONS_LOG"; }

DOCKER="${DOCKER:-sudo docker}"

compose(){ $DOCKER compose -p "$COMPOSE_PROJECT" --env-file "$TRIAL_DIR/.env" -f "$TRIAL_DIR/compose.full.yml" "$@"; }

load_env(){
  if [ ! -f "$TRIAL_DIR/.env" ]; then
    echo "找不到 $TRIAL_DIR/.env（請先執行 start.sh 產生，或從 .env.example 複製）" >&2
    return 1
  fi
  set -a; . "$TRIAL_DIR/.env"; set +a
}

# pw_from_env_or_file <環境變數名> <本地 creds 檔>
# 環境變數有值就用它；否則讀 creds 檔中第一行 password=...。結果輸出到 stdout（呼叫端用變數接，不要 echo）。
pw_from_env_or_file(){
  local var="$1" file="$2"
  if [ -n "${!var:-}" ]; then printf '%s' "${!var}"; return 0; fi
  if [ -f "$file" ]; then
    python3 -c 'import re,sys
m = re.search(r"^password=(.*)$", open(sys.argv[1], encoding="utf-8").read(), re.M)
sys.stdout.write(m.group(1) if m else "")' "$file"
    return 0
  fi
  return 1
}

# 以 OE DB 的 admin 角色執行 psql（密碼來自 .env 的 ADMIN_PASSWORD）
oe_psql(){ PGPASSWORD="$ADMIN_PASSWORD" psql -h 127.0.0.1 -p "$DB_PORT" -U admin -d clinlims "$@"; }
