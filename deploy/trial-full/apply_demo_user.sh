#!/usr/bin/env bash
# 建立/更新 DEMO 帳號 astai2026（一般 end user：Reception / Results / Validation / Reports，非 admin）。
# 密碼來源（擇一，不進 git）：環境變數 DEMO_USER_PASSWORD，或本地檔案 .creds_demo 的 password= 行。
# 以 bcrypt（$2a$，與 OE 相同格式）在伺服器端寫入 login_user，不受 OE 密碼規則（不允許 @）限制；密碼到期日 +10 年。
set -eu
# shellcheck source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$TRIAL_DIR"
load_env
if ! DEMO_PW="$(pw_from_env_or_file DEMO_USER_PASSWORD "$TRIAL_DIR/.creds_demo")" || [ -z "$DEMO_PW" ]; then
  echo "DEMO 帳號密碼未設定：請設定環境變數 DEMO_USER_PASSWORD，或建立本地檔案 .creds_demo（password=...）。" >&2
  exit 2
fi
export DEMO_PW
python3 - <<'PY'
import bcrypt, os, subprocess
h = bcrypt.hashpw(os.environ["DEMO_PW"].encode(), bcrypt.gensalt(rounds=10, prefix=b"2a")).decode()
tag = "$oe_demo_hash$"
assert tag not in h
sql = open(os.path.join(os.environ["TRIAL_DIR"], "demo_user_astai.template.sql"), encoding="utf-8").read()
sql = sql.replace("'__PW_HASH__'", tag + h + tag)
# OWC1-01: the DEMO account is bound to ONE lab unit: ACL_DEMO_UNIT = test_section id or name (empty -> AllLabUnits in OE, but gateway and DE then give the account NO unit scope)
unit = os.environ.get("ACL_DEMO_UNIT", "").strip()
pg = dict(env={**os.environ, "PGPASSWORD": os.environ["ADMIN_PASSWORD"]})
base = ["psql", "-h", "127.0.0.1", "-p", os.environ["DB_PORT"], "-U", "admin", "-d", "clinlims", "-v", "ON_ERROR_STOP=1", "-Atq"]
if unit and not unit.isdigit():
    r = subprocess.run(base, input="SELECT id FROM clinlims.test_section WHERE lower(name)=lower($u$%s$u$) LIMIT 1;" % unit.replace("$u$", ""), text=True, capture_output=True, **pg)
    unit = r.stdout.strip()
    if r.returncode != 0 or not unit.isdigit():
        raise SystemExit("ACL_DEMO_UNIT does not name a lab unit (test_section) of this site")
lab_unit = unit or "AllLabUnits"
sql = sql.replace("__LAB_UNIT__", lab_unit)
subprocess.run(["psql", "-h", "127.0.0.1", "-p", os.environ["DB_PORT"], "-U", "admin", "-d", "clinlims", "-v", "ON_ERROR_STOP=1", "-Atq"],
               input=sql, text=True, check=True, env={**os.environ, "PGPASSWORD": os.environ["ADMIN_PASSWORD"]})
PY
unset DEMO_PW
log "apply_demo_user.sh: DEMO user astai2026 ensured (roles Reception/Results/Validation/Reports, is_admin=N)"
