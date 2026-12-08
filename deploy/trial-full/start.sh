#!/usr/bin/env bash
# oe-full：完整 OpenELIS Global + 數位員工 試用站 — 啟動（冪等）
#  第一次會：產生本地機密（.env、secrets/、.creds、.creds_demo）、載入 labsim seed 42 合成資料、套 oe_ui_link.sql、設定 admin 登入密碼。
#  每次都會：確保 DEMO 帳號 astai2026、AST.AI 品牌、OE 介面預設英文。
#  密碼來源見 README「密碼與本地檔案」。
set -u
# shellcheck source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$TRIAL_DIR" || exit 1

rand(){ python3 -c 'import secrets,sys; print(secrets.token_hex(int(sys.argv[1])))' "$1"; }

# 0) 本地機密：不存在才產生（權限 600），不覆蓋既有檔案
umask 077
if [ ! -f .env ]; then
  {
    echo "# deploy/trial-full 本地機密（gitignored，勿提交）"
    echo "OE_TAG=${OE_TAG:-sha-51fdb49a2961ee71e8f68cff275f3c68f0d1f4e2-47033778053}"
    echo "ADMIN_PASSWORD=$(rand 16)"
    echo "OE_AGENT_RO_PASSWORD=$(rand 16)"
    echo "OE_AGENT_APP_PASSWORD=$(rand 16)"
    echo "BRIDGE_SHARED_SECRET=$(rand 32)"
  } > .env
  log "generated local .env (random secrets, not printed)"
fi
mkdir -p secrets
if [ ! -f secrets/initial-admin-password ]; then
  rand 12 > secrets/initial-admin-password
  log "generated secrets/initial-admin-password"
fi
chmod 644 secrets/initial-admin-password   # 容器內 tomcat 使用者要讀得到
load_env || exit 1
# OE admin 登入密碼：OE_ADMIN_PASSWORD 環境變數 → .creds → 隨機產生並寫入 .creds
if ! OE_ADMIN_PW="$(pw_from_env_or_file OE_ADMIN_PASSWORD "$TRIAL_DIR/.creds")" || [ -z "$OE_ADMIN_PW" ]; then
  OE_ADMIN_PW="$(rand 12)"
  printf 'username=admin\npassword=%s\n' "$OE_ADMIN_PW" > .creds
  log "generated OE admin login password into .creds (not printed)"
fi
export OE_ADMIN_PW

# 1) docker / OE stack
# shellcheck disable=SC2024  # 重導向由目前使用者寫 logs/，是刻意的
if ! pgrep -x dockerd >/dev/null; then
  sudo setsid nohup /usr/sbin/dockerd > logs/dockerd.log 2>&1 < /dev/null &
  sleep 8; : > .dockerd_started_by_trial; log "dockerd started (trial-full)"   # 記錄「dockerd 是我們啟動的」，stop.sh 才會關它
fi
compose up -d certs db.openelis.org oe.openelis.org fhir.openelis.org frontend.openelis.org proxy >logs/compose_up.log 2>&1 \
  && log "compose -p $COMPOSE_PROJECT up (OE stack)" || { log "ERROR: compose up failed (see logs/compose_up.log)"; exit 1; }
NID=$($DOCKER network inspect "${COMPOSE_PROJECT}_default" -f '{{.Id}}') && [ -n "$NID" ] || { log "ERROR: docker network ${COMPOSE_PROJECT}_default not found"; exit 1; }
BR="br-${NID:0:12}"
if ! sudo iptables-legacy -C DOCKER-USER -i "$BR" -o "$BR" -j ACCEPT 2>/dev/null; then
  sudo iptables-legacy -I DOCKER-USER -i "$BR" -o "$BR" -j ACCEPT && echo "$BR" > bridge.txt && log "ADDED iptables-legacy DOCKER-USER rule for $BR"
fi
echo "等 OpenELIS webapp 起來（首次約 1–3 分鐘）…"
wait_oe(){ for _ in $(seq 1 "${1:-60}"); do curl -sk -o /dev/null -w "%{http_code}" "https://127.0.0.1:${OE_HTTPS_PORT}/api/OpenELIS-Global/session" | grep -q 200 && return 0; sleep 10; done; return 1; }
wait_oe 60 || { log "ERROR: OpenELIS webapp did not become ready in 10 minutes"; exit 1; }

# 2) 首次：載入 labsim seed 42（repo tools/lab-sim）＋ UI 連結 SQL ＋ 設定 admin 登入密碼
SIM_COUNT="$(oe_psql -Atc "select count(*) from clinlims.sample where accession_number like 'SIM26-%'")" \
  || { log "ERROR: cannot query the OE database (psql failed)"; exit 1; }
if [ "$SIM_COUNT" = "0" ]; then
  SEED="${LABSIM_SEED:-42}"
  DATA="${LABSIM_DATA:-$TRIAL_DIR/data/$SEED}"
  if [ ! -f "$DATA/manifest.json" ]; then
    (cd "$REPO_ROOT/tools/lab-sim" && python3 -m labsim generate --seed "$SEED" --profile small --out "$TRIAL_DIR/data") \
      && log "labsim seed $SEED generated into data/ (gitignored)"
  fi
  # DSN 由環境變數組成，寫進 600 的暫存 env 檔給 docker --env-file 用（sudo 會清掉環境變數，且不會出現在指令列），用完即刪
  LABSIM_ENVF="$(mktemp "$TRIAL_DIR/logs/.labsim_env.XXXXXX")"; chmod 600 "$LABSIM_ENVF"
  python3 - "$LABSIM_ENVF" <<'PY'
import os, sys, urllib.parse as u
dsn = ("postgresql+psycopg://admin:%s@127.0.0.1:%s/clinlims?options=" % (u.quote(os.environ["ADMIN_PASSWORD"], safe=""), os.environ["DB_PORT"])
       + u.quote("-csearch_path=clinlims,public", safe=""))
with open(sys.argv[1], "w") as f:
    f.write("LABSIM_DSN=%s\nLABSIM_ALLOW_LOAD=1\nTZ=Asia/Taipei\n" % dsn)
PY
  $DOCKER run --rm --network host --env-file "$LABSIM_ENVF" \
    -v "$REPO_ROOT/tools/lab-sim:/labsim:ro" -v "$DATA:/data:ro" -w /labsim \
    --entrypoint sh "${DE_IMAGE:-openelis-global-digital-employee-digital-employee-api:latest}" \
    -c 'python -B -m labsim load --data /data --dsn "$LABSIM_DSN" --rebase-now' > logs/labsim_load.log 2>&1 \
    && log "labsim seed $SEED loaded (rebase-now)" || log "ERROR: labsim load failed (see logs/labsim_load.log)"
  rm -f "$LABSIM_ENVF"
  oe_psql -v ON_ERROR_STOP=1 -c "set search_path=clinlims,public" -f oe_ui_link.sql >/dev/null && log "oe_ui_link.sql applied"
fi
# 3) OE admin 登入密碼：預設的 admin 密碼必須被換掉。不綁在「首次載入」上；以 .admin_pw_applied 標記確保只做一次、失敗會重試
if [ ! -f .admin_pw_applied ]; then
  python3 - <<'PY' || { log "ERROR: setting the OE admin password failed"; exit 1; }
import bcrypt, os, subprocess
h = bcrypt.hashpw(os.environ["OE_ADMIN_PW"].encode(), bcrypt.gensalt(rounds=10, prefix=b"2a")).decode()
tag = "$oe_admin_hash$"
assert tag not in h
sql = (f"UPDATE clinlims.login_user SET password={tag}{h}{tag}, password_expired_dt=now()+interval '1 year', "
       "account_locked='N', account_disabled='N' WHERE login_name='admin';\n")
# 雜湊以 stdin 餵給 psql（dollar-quoted），不出現在指令列參數或檔案
subprocess.run(["psql", "-h", "127.0.0.1", "-p", os.environ["DB_PORT"], "-U", "admin", "-d", "clinlims", "-v", "ON_ERROR_STOP=1", "-Atq"],
               input=sql, text=True, check=True, env={**os.environ, "PGPASSWORD": os.environ["ADMIN_PASSWORD"]})
PY
  log "OE admin login password set (from OE_ADMIN_PASSWORD/.creds, not printed)"
  : > .admin_pw_applied
  $DOCKER restart "${COMPOSE_PROJECT}-oe.openelis.org-1" >/dev/null; sleep 20
  wait_oe 30 || { log "ERROR: OpenELIS webapp not ready after restart"; exit 1; }
fi
unset OE_ADMIN_PW

# 4) DEMO 帳號、品牌、預設英文（冪等，重建後也會保留）
./apply_demo_user.sh >/dev/null && log "demo user astai2026 ensured" || log "WARN: apply_demo_user.sh failed"
./branding/apply_branding.sh >/dev/null && log "branding AST.AI applied" || log "WARN: apply_branding.sh failed"
./locale_en.sh >/dev/null && log "OE default locale forced to English (index.html)" || log "WARN: locale_en.sh failed (fe-dist built?)"

./de_runtime_config.sh >/dev/null && log "Digital Employee runtime config injected (SSE off on public URL)" || log "WARN: de_runtime_config.sh failed (fe-dist built?)"

# 5) 數位員工、front proxy、公開通道
# LLM key：LLM_API_KEY_SOURCE（預設 secrets/azure_openai_key，chmod 600）→ secrets/llm_api_key（0640、群組 999 = 容器內 oeagent 可讀）
# 沒有 key 時放空檔（mock 不需要；compose 才不會把不存在的路徑掛成目錄）。不輸出 key。
LLM_KEY_SRC="${LLM_API_KEY_SOURCE:-secrets/azure_openai_key}"
if [ -s "$LLM_KEY_SRC" ]; then
  install -m 640 "$LLM_KEY_SRC" secrets/llm_api_key && sudo -n chgrp 999 secrets/llm_api_key && log "LLM API key prepared for digital-employee-api (not printed)"
else
  [ -f secrets/llm_api_key ] || { : > secrets/llm_api_key; chmod 600 secrets/llm_api_key; }
  if grep -q '^LLM_PROVIDER=azure_openai' .env 2>/dev/null; then log "WARN: LLM_PROVIDER=azure_openai but $LLM_KEY_SRC is missing/empty"; fi
fi
compose up -d digital-employee-migrate digital-employee-api de-bridge llm-egress >/dev/null 2>&1 && log "compose -p $COMPOSE_PROJECT up (digital employee: migrate/api/de-bridge/llm-egress)"
if ! pgrep -f "node $TRIAL_DIR/front_proxy.mjs" >/dev/null; then
  (cd "$TRIAL_DIR" && FULL_FRONT_PORT="$FRONT_PORT" FULL_OE_HTTPS_PORT="$OE_HTTPS_PORT" FULL_FRONT_SSE="${FULL_FRONT_SSE:-off}" setsid nohup node "$TRIAL_DIR/front_proxy.mjs" > logs/front_proxy.log 2>&1 < /dev/null &)
  log "front_proxy.mjs started on 127.0.0.1:$FRONT_PORT"
fi
# 公開通道：預設 etunnel（outbound WebSocket over 443）；TUNNEL_PROVIDER=tunnelmole 改回 tunnelmole
# （tunnelmole client 走 service.tunnelmole.com:8083；2026-12-08 15:16 起 box 的 egress proxy 擋掉非 443 埠）
if [ "${TUNNEL_PROVIDER:-etunnel}" = "tunnelmole" ]; then
  if ! pgrep -f "$TRIAL_DIR/run_tmole_full.sh" >/dev/null; then
    (setsid nohup "$TRIAL_DIR/run_tmole_full.sh" > /dev/null 2>&1 < /dev/null &)
    log "tunnelmole supervisor (run_tmole_full.sh) started"; sleep 12
  fi
elif ! pgrep -f "$TRIAL_DIR/tunnels/run_etunnel_full.sh" >/dev/null; then
  [ -x "$TRIAL_DIR/tunnels/etunnel/node_modules/.bin/etunnel" ] || "$TRIAL_DIR/tunnels/apply_etunnel_patch.sh" || log "WARN: etunnel install failed"
  (setsid nohup bash "$TRIAL_DIR/tunnels/run_etunnel_full.sh" > /dev/null 2>&1 < /dev/null &)
  log "etunnel supervisor (tunnels/run_etunnel_full.sh) started"; sleep 12
fi
echo "公開網址："; cat logs/current_url.txt 2>/dev/null || echo "（尚未取得，見 logs/tunnelmole.log）"
echo "登入帳密：admin → OE_ADMIN_PASSWORD 或 $TRIAL_DIR/.creds；DEMO astai2026 → DEMO_USER_PASSWORD 或 $TRIAL_DIR/.creds_demo（皆不進 git）"
