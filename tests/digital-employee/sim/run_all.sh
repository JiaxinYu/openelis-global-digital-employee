#!/usr/bin/env bash
# 一鍵重跑（開發者自測，非 QA 驗收）：產生資料 → 載入沙盒 → 既有 pytest 回歸 → sim pytest → 情境矩陣 → 統計 → （選項）容器 smoke → 彙整。
# 用法：
#   tests/digital-employee/sim/run_all.sh [--seed 42] [--round R3] [--container] [--e2e] [--aggregate "R1 R2 R3 R3_seed43"] [--skip-regression]
# 前置：本機 PostgreSQL（預設 127.0.0.1:${QA_PG_PORT:-5432}，資料庫 clinlims_sim 已備妥；見 tools/lab-sim/README.md 與 recon.md）；
#       Python venv（VENV 環境變數，預設 <repo>/tests/digital-employee/.venv，或主 checkout 的同路徑）。無外網、不 pull 映像、不 push。
# 注意：SIM-ERR-03（停止 agent 後的連線錯誤）只由 --container 步驟取得證據；不帶 --container 時 ERR-03 為 NOT_RUN（69 ID 統計會少 1 個 PASS）。
# --container：另做容器沙盒 smoke（sudo docker compose 專案 oe-agent-sim；用本機既有映像；必要時只限該 bridge 的 iptables-legacy DOCKER-USER 規則，結束 down -v 並移除；
#              動作記到 $ENV_LOG，預設 /workspace/research/openelis-agent-6h/logs/env_actions.log 或 logs/<round>/env_actions.log）。
set -uo pipefail
SEED=42; ROUND=R3; CONTAINER=0; E2E=0; AGG=""; REG=1
while [ $# -gt 0 ]; do case "$1" in
  --seed) SEED=$2; shift 2;; --round) ROUND=$2; shift 2;; --container) CONTAINER=1; shift;;
  --e2e) E2E=1; shift;; --aggregate) AGG=$2; shift 2;; --skip-regression) REG=0; shift;; *) echo "unknown arg $1"; exit 64;; esac; done
SIM="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; TD="$(dirname "$SIM")"; WT="$(cd "$TD/../.." && pwd)"
VENV="${VENV:-$TD/.venv}"; [ -x "$VENV/bin/python" ] || VENV=/workspace/repos/openelis-global-digital-employee/tests/digital-employee/.venv
PY="$VENV/bin/python"; [ -x "$PY" ] || { echo "找不到 venv：請設 VENV"; exit 66; }
export LABSIM_ALLOW_LOAD=1 LLM_PROVIDER=mock QA_PG_PORT="${QA_PG_PORT:-5432}" SIM_ROUND="$ROUND" SIM_SEED="$SEED" SIM_ATTEMPT="${SIM_ATTEMPT:-1}"
LOGD="$SIM/logs/$ROUND"; mkdir -p "$LOGD"; DATA="$LOGD/data"; rc=0
ENV_LOG="${ENV_LOG:-/workspace/research/openelis-agent-6h/logs/env_actions.log}"; [ -w "$(dirname "$ENV_LOG")" ] || ENV_LOG="$LOGD/env_actions.log"
step(){ echo; echo "=== [$(date +%T)] $*"; }
SAFE_DSN="postgresql+psycopg://postgres:postgres@127.0.0.1:$QA_PG_PORT/clinlims_sim"   # QA fixture 慣例的本機 dev 帳密（已公開於 tests/digital-employee/fixtures）

step "1/7 產生資料 seed=$SEED → $DATA"
(cd "$WT/tools/lab-sim" && "$PY" -m labsim generate --seed "$SEED" --profile small --out "$DATA") || exit 1
step "2/7 載入沙盒（clinlims_sim，rebase-now；安全閘＝host/DB allowlist＋LABSIM_ALLOW_LOAD＋SIM26- 前綴）"
(cd "$WT/tools/lab-sim" && "$PY" -m labsim load --data "$DATA/$SEED" --dsn "$SAFE_DSN" --rebase-now | tee "$LOGD/load_summary.json" | tail -5) || rc=1
if [ "$REG" = 1 ]; then
  step "3/7 既有 pytest 回歸（tests/digital-employee 預設 testpaths）"
  (cd "$TD" && "$PY" -m pytest -q -p no:cacheprovider 2>&1 | tee "$LOGD/regression_pytest_after.txt" | tail -3) || rc=1
fi
step "4/7 sim pytest（全量，seed=$SEED）"
(cd "$TD" && "$PY" -m pytest sim -q --tb=short -p no:cacheprovider 2>&1 | tee "$LOGD/pytest_sim_attempt${SIM_ATTEMPT}.txt" | tail -4) || rc=1
step "5/7 情境矩陣 S01–S31（scenario_matrix.csv）"
(cd "$SIM" && "$PY" run_scenarios.py --round "$ROUND" | tail -3) || rc=1

if [ "$CONTAINER" = 1 ]; then
  step "6/7 容器沙盒 smoke（oe-agent-sim，seed=$SEED 資料）"
  # sudo 會重設環境變數，故把 SIM_APP_DIR 直接代入一份 override 副本（放在 logs 下）
  sed "s|\${SIM_APP_DIR:?set SIM_APP_DIR}|$WT/services/digital-employee/app|" "$SIM/docker/compose.simsmoke.override.yml" > "$LOGD/compose.override.rendered.yml"
  C="sudo docker compose -p oe-agent-sim -f $WT/build.docker-compose.yml -f $WT/docker-compose.digital-employee.yml -f $LOGD/compose.override.rendered.yml"
  BR=""
  log(){ echo "$(date) [docker smoke $ROUND seed=$SEED] $*" >> "$ENV_LOG"; }
  cleanup(){
    sudo docker logs oe-agent-sim-api > "$LOGD/container_api.log" 2>&1; sudo docker logs oe-agent-sim-migrate > "$LOGD/container_migrate.log" 2>&1
    $C down -v >/dev/null 2>&1
    if [ -n "$BR" ]; then sudo iptables-legacy -D DOCKER-USER -i "$BR" -o "$BR" -j ACCEPT && log "REMOVED iptables-legacy DOCKER-USER rule for $BR"; fi
    log "teardown: compose -p oe-agent-sim down -v done; no non-project containers touched"
  }
  trap cleanup EXIT
  log "start (project oe-agent-sim; no docker pull; images local only)"
  (cd "$WT" && $C up -d --no-build db.openelis.org) || { rc=1; CONTAINER=0; }
  if [ "$CONTAINER" = 1 ]; then
    for i in $(seq 1 40); do [ "$(sudo docker inspect -f '{{.State.Health.Status}}' oe-agent-sim-db 2>/dev/null)" = healthy ] && break; sleep 3; done
    NID=$(sudo docker network inspect oe-agent-sim_default -f '{{.Id}}'); BR="br-${NID:0:12}"
    sudo iptables-legacy -I DOCKER-USER -i "$BR" -o "$BR" -j ACCEPT && log "ADDED iptables-legacy -I DOCKER-USER -i $BR -o $BR -j ACCEPT (僅本 compose bridge；結束移除)"
    sudo docker exec -i oe-agent-sim-db psql -U admin -d clinlims -v ON_ERROR_STOP=1 -q < "$TD/fixtures/seed_clinlims.sql" >/dev/null 2>&1
    sudo docker exec oe-agent-sim-db psql -U admin -d clinlims -q -c "TRUNCATE clinlims.result, clinlims.analysis, clinlims.sample_item, clinlims.sample_human, clinlims.sample_organization, clinlims.sample, clinlims.nc_event CASCADE" >/dev/null
    (cd "$WT" && $C up -d --no-build digital-employee-migrate digital-employee-api) >/dev/null 2>&1
    for i in $(seq 1 40); do curl -sf http://127.0.0.1:18091/health >/dev/null 2>&1 && break; sleep 3; done
    # 容器 DB 連線字串：從 compose 檔取候選密碼（不印出），以能連線者為準
    CDSN=$("$PY" - "$WT/build.docker-compose.yml" <<'PYEOF'
import re, sys, psycopg
txt = open(sys.argv[1], encoding="utf-8").read()
def default(v):   # compose 變數替換 ${VAR:-預設值} → 預設值
    m = re.fullmatch(r"\$\{[^:}]+:-([^}]*)\}", v)
    return m.group(1) if m else v
for pw in dict.fromkeys(default(v) for v in re.findall(r"DB(?:_SUPERUSER)?_PASSWORD=(\S+)", txt)):
    try:
        psycopg.connect(f"host=127.0.0.1 port=15433 dbname=clinlims user=admin password={pw}", connect_timeout=5).close()
        print(f"postgresql+psycopg://admin:{pw}@127.0.0.1:15433/clinlims"); break
    except Exception:
        pass
PYEOF
)
    if [ -z "$CDSN" ]; then echo "無法連線容器 DB"; rc=1; else
      DELTA=$(cd "$WT/tools/lab-sim" && "$PY" -m labsim load --data "$DATA/$SEED" --dsn "$CDSN" --rebase-now | "$PY" -c "import sys,json; print(json.load(sys.stdin)['rebase_delta_seconds'])")
      (cd "$SIM" && "$PY" container_smoke.py --data "$DATA/$SEED" --delta-seconds "$DELTA" --err03 2>&1 | tee "$LOGD/container_smoke.txt" | cut -c1-250) || rc=1
      sudo docker exec oe-agent-sim-db psql -U admin -d clinlims -Atc "select version()" > "$LOGD/container_pg_version.txt"
      if grep -q "ERR-03 stopped agent -> connection error.*PASS" "$LOGD/container_smoke.txt" && grep -q "ERR-03 agent restarted.*PASS" "$LOGD/container_smoke.txt"; then
        "$PY" - "$LOGD/id_overrides.json" <<'PYEOF'
import json, sys
json.dump({"SIM-ERR-03": {"verdict": "PASS", "notes": "容器內停止 oe-agent-sim-api → 連線錯誤（ConnectError，無 500/堆疊）→ 重啟後 health 200（container_smoke.txt）；Widget 離線橫幅由既有 Playwright harness TC-NFR-001 驗證"}},
          open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PYEOF
      fi
    fi
    cleanup; trap - EXIT
  fi
else
  step "6/7 容器 smoke：略過（未指定 --container）— 注意：SIM-ERR-03 將為 NOT_RUN"
fi
if [ "$E2E" = 1 ]; then
  step "6b/7 E2E：既有 Playwright harness（20 項）＋ sim E2E（SIM-E2E-01/02，labsim 資料；截圖/trace 存 \$SHOTS）"
  SHOTS="${SHOTS:-/workspace/research/openelis-agent-6h/screenshots}"; [ -w "$(dirname "$SHOTS")" ] || SHOTS="$LOGD/screens"
  MAINFE=/workspace/repos/openelis-global-digital-employee/frontend/node_modules; made1=0; made2=0
  [ -e "$TD/.venv" ] || { ln -s "$VENV" "$TD/.venv"; made1=1; }
  [ -e "$WT/frontend/node_modules" ] || { ln -s "$MAINFE" "$WT/frontend/node_modules"; made2=1; }   # 暫時連結（結束移除；不安裝任何套件）
  export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-/opt/ms-playwright}"
  (cd "$TD" && "$PY" e2e/run_e2e.py 2>&1 | tee "$LOGD/e2e_existing_harness.txt" | grep -E "SUMMARY|FAIL") ; e1=${PIPESTATUS[0]}
  (cd "$TD" && "$PY" sim/e2e/run_sim_e2e.py --seed "$SEED" --round "$ROUND" --shots "$SHOTS" 2>&1 | tee "$LOGD/sim_e2e_run.txt" | grep -E "SIM-E2E") ; e2=${PIPESTATUS[0]}
  [ "$made1" = 1 ] && rm -f "$TD/.venv"; [ "$made2" = 1 ] && rm -f "$WT/frontend/node_modules"
  [ "$e1" = 0 ] || rc=1; [ "$e2" = 0 ] || rc=1
  if [ "$e2" = 0 ]; then
    "$PY" - "$LOGD/id_overrides.json" <<'PYEOF'
import json, sys, os
p = sys.argv[1]
d = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
d["SIM-E2E-01"] = {"verdict": "PASS", "notes": "新 Playwright（sim/e2e）：U1 經既有 Widget 問 abnormal／overdue，表格含 oracle 前 3 筆 SIM26- 檢體、無 console error；截圖 E2E_01_*.png、trace E2E_01_trace.zip"}
d["SIM-E2E-02"] = {"verdict": "PASS", "notes": "新 Playwright：U2 提案排程→HITL 卡片→Reject→再提案→Confirm→Run Now→未讀紅點；稽核列與 DB 交叉驗證；截圖 E2E_02_*.png、trace E2E_02_trace.zip"}
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PYEOF
  fi
fi
step "7/7 統計與彙整"
(cd "$SIM" && "$PY" stats.py "$ROUND" | head -40)
[ -n "$AGG" ] && (cd "$SIM" && "$PY" aggregate.py $AGG)
echo; echo "run_all 結束（rc=$rc）；logs：$LOGD"; exit $rc
