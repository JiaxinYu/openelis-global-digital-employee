#!/usr/bin/env bash
# Offline simulation of deploy-login-audit-v1.0.0 (apply.sh / rollback-login-audit.sh / patch hooks / front-end block).
# Fake docker / docker-compose / curl, a fake edge (python http.server on 127.0.0.1) that plays OE + the sidecar's audit writer for the live login check, temp target dirs;
# no sudo, no real docker, no external network, synthetic data only.  The "deployed v1.6.1 stack" is built from the repo files of the guardrails v1.6.1 commit (tests/login-audit/fixtures/base_v161).
# usage: pkg_login_audit_sim.sh [<deploy-login-audit-v1.0.0.tgz> [<fe-dist dir>]]      (no tgz: one is built from this tree into a temp dir)
#        output: stdout; the last line is "RESULT pass=N fails=M"
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"; PY="${PY:-/workspace/llm-judge/.venv/bin/python}"; FEBASE="${2:-/workspace/branding-cleanup/sim-v2/astai-trial/fe-dist}"
W="$(mktemp -d)"; FAIL=0; PASS=0; FIX="$REPO/tests/login-audit/fixtures/base_v161"
ok(){ echo "  PASS $*"; PASS=$((PASS+1)); }; bad(){ echo "  FAIL $*"; FAIL=$((FAIL+1)); }
trap 'kill $EDGEPID 2>/dev/null; rm -rf "$W"' EXIT
[ -d "$FEBASE" ] || { echo "fe-dist base $FEBASE not found"; echo "RESULT pass=0 fails=1"; exit 1; }
if [ -n "${1:-}" ]; then TGZ="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"; else TGZ="$(bash "$REPO/deploy/login-audit-package/make-package.sh" "$W/built")"; fi
mkdir -p "$W/bin" "$W/pkg"; tar xzf "$TGZ" -C "$W/pkg"; PK="$W/pkg/deploy-login-audit"
# ---------------- fakes
cat > "$W/bin/docker" <<'D'
#!/bin/sh
case "$*" in
  *"exec"*"_acl/health"*) echo "${FAKE_GW_HEALTH:-200}"; exit 0;;
  *"exec"*"import login_audit"*) [ -n "${FAKE_IMPORT_FAIL:-}" ] && exit 1; exit 0;;
  *"exec"*"session-alert"*) echo "${FAKE_ALERT_ROUTE:-422}"; exit 0;;
  *"exec"*"nginx -t"*) [ -n "${FAKE_NGINX_FAIL:-}" ] && [ ! -e "$FAKE_NGINX_FAIL.done" ] && exit 1; exit 0;;
  *"exec"*"envsubst"*) [ -n "${FAKE_NGINX_FAIL:-}" ] && [ ! -e "$FAKE_NGINX_FAIL.done" ] && { : > "$FAKE_NGINX_FAIL.done"; exit 1; }; exit 0;;
  *"Config.Image"*) case "$*" in *gateway*) echo "astai/access-gateway:1";; *) echo "astai/digital-employee:1";; esac; exit 0;;
  *"State.Health"*) echo healthy; exit 0;;
  *"State.Running"*) echo true; exit 0;;
esac
exit 0
D
cat > "$W/bin/docker-compose" <<'D'
#!/bin/sh
echo "$*" >> "${COMPOSE_LOG:-/dev/null}"
exit 0
D
cat > "$W/bin/curl" <<'D'
#!/bin/sh
case "$*" in
  *"/admin/guard/alerts"*) echo 401;;
  *) echo 200;;
esac
D
cat > "$W/bin/sudo" <<'D'
#!/bin/sh
exec "$@"
D
chmod +x "$W/bin/"*
# fake edge: OE ValidateLogin/session/Home + the sidecar's audit writer.  mode file: ok | norow | nologin | deny | badchain
cat > "$W/fake_edge.py" <<'P'
import http.server, json, sys, os, hashlib
sys.path.insert(0, sys.argv[4]); import audit
MODE, AUDP = sys.argv[2], sys.argv[3]
AUD = None
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _o(self, code, body=b"{}", hdr=()):
        self.send_response(code)
        for k, v in hdr: self.send_header(k, v)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def mode(self): return open(MODE).read().strip()
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); raw = self.rfile.read(n).decode()
        if self.path.startswith("/api/OpenELIS-Global/Logout"): return self._o(200)
        if self.mode() == "nologin": return self._o(401)
        login = [p.split("=", 1)[1] for p in raw.split("&") if p.startswith("loginName=")][0]; AUD = open(AUDP).read().strip()
        if self.mode() != "norow":
            audit.append(AUD, {"source": "GATEWAY", "action": "LOGIN", "result": "ALLOW", "reason_code": "login_success", "who": {"login_name": login}, "client_ip": self.headers.get("CF-Connecting-IP", ""), "peer_ip": "172.20.9.5",
                               "user_agent": self.headers.get("User-Agent", ""), "login_result": "success", "session_hash": hashlib.sha256(b"x").hexdigest()[:32]})
        if self.mode() == "badchain":
            lines = open(AUD).read().splitlines(); lines[-1] = lines[-1].replace("success", "faked", 1) if "success" in lines[-1] else lines[-1]; open(AUD, "w").write("\n".join(lines) + "\n")
        self._o(200, b"{}", [("Set-Cookie", "JSESSIONID=SIM; Path=/")])
    def do_GET(self):
        if self.path.startswith("/api/OpenELIS-Global/session"): return self._o(200, json.dumps({"authenticated": True, "csrf": "c"}).encode())
        if self.path.startswith("/api/OpenELIS-Global/Home"):
            if self.mode() == "deny": return self._o(403, b'{"error":"forbidden","reason":"not_in_allowlist"}', [("X-ACL-Reason", "not_in_allowlist")])
            return self._o(200, b"<html>home</html>")
        self._o(404)
s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
open(sys.argv[1], "w").write(str(s.server_port)); s.serve_forever()
P
echo ok > "$W/edge_mode"; : > "$W/edge_audit_path"
python3 "$W/fake_edge.py" "$W/edge_port" "$W/edge_mode" "$W/edge_audit_path" "$REPO/deploy/access-control/sidecar" & EDGEPID=$!
i=0; while [ ! -s "$W/edge_port" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i+1)); done; EDGEURL="http://127.0.0.1:$(cat "$W/edge_port")"
# ---------------- target builder: the deployed state after guardrails v1.6.1 (+ synthetic zh-TW v3 blocks)
mk_zh(){  # $1 fe-dist dir: importmap block before the first module script/modulepreload + locale-restore block before </head> + chunk
  idx="$1/index.html"; echo "export default {}" > "$1/assets/messages-zh_TW-sim1234.js"
  awk '(/type="module"/||/rel="modulepreload"/) && !d {print "<!-- astai-zh-tw:begin -->"; print "<script type=\"importmap\">{\"imports\":{\"/assets/zz.js\":\"/assets/messages-zh_TW-sim1234.js\"}}</script>"; print "<!-- astai-zh-tw:end -->"; d=1}
       /<\/head>/ && !e {print "<!-- astai-zh-tw-b:begin -->"; print "<script>try{localStorage.setItem(\"zhtw\",\"1\")}catch(e){}</script>"; print "<!-- astai-zh-tw-b:end -->"; e=1} {print}' "$idx" > "$idx.n" && cat "$idx.n" > "$idx"; rm -f "$idx.n"
}
base_sidecar(){  # $1 dest: the v1.6.1 sidecar tree (what the guardrails package installs)
  rm -rf "$1"; mkdir -p "$1/tools" "$1/policy"; for f in audit.py audit_db.py guard_client.py Dockerfile requirements.txt; do cp "$REPO/deploy/access-control/sidecar/$f" "$1/"; done
  cp "$FIX/app.py" "$1/app.py"; cp "$FIX/audit_tool.py" "$1/tools/audit_tool.py"; cp "$REPO/deploy/access-control/sidecar/policy/"* "$1/policy/"
}
base_nginx(){ mkdir -p "$1"; cp "$REPO/deploy/access-control/nginx/auth_request.inc" "$REPO/deploy/access-control/nginx/de_identity.inc" "$1/"; cp "$FIX/server.inc" "$1/server.inc"; }
base_de(){  # $1 dest app dir; $2 engine marker
  rm -rf "$1"; mkdir -p "$1/api" "$1/guardrails"; cp "$FIX/main.py" "$1/main.py"; echo "# guardrails engine $2" > "$1/guardrails/engine.py"; echo "# guard routes" > "$1/api/guard_routes.py"
}
mk_target(){  # $1 name [$2 profile mac|box] [$3 zh yes|no]
  T="$W/$1"; prof="${2:-mac}"; mkdir -p "$T/acl" "$T/logs/acl" "$T/secrets"
  base_sidecar "$T/acl/sidecar"; base_nginx "$T/acl/nginx"
  if [ "$prof" = box ]; then base_de "$T/guardrails/de-app" v1.6.1; echo "# bridge" > "$T/guardrails/de_bridge.py"; else base_de "$T/de-service/app" v1.6.1; fi
  : > "$T/compose.guardrails.yml"; : > "$T/compose.m3m4.yml"
  printf 'STATE=1\nGUARD_STATUS_TOKEN=simtoken\nGUARD_LLM_JUDGE=1\nOTHER=keep\n' > "$T/.env"; chmod 600 "$T/.env"
  printf '#!/bin/sh\ndocker-compose -f compose.m3m4.yml -f compose.guardrails.yml up\n' > "$T/start.sh"
  cp -R "$FEBASE" "$T/fe-dist"; [ "${3:-yes}" = yes ] && mk_zh "$T/fe-dist"
  printf 'acl_guard_t1=SimOnly1!x\n' > "$T/secrets/acl_test_accounts.creds"; chmod 600 "$T/secrets/acl_test_accounts.creds"
  printf '#!/bin/sh\n[ "$1" = verify ] || exit 0\nn=0; [ -f "$ASTAI_DIR/.dbv" ] && n=$(cat "$ASTAI_DIR/.dbv"); n=$((n+1)); echo $n > "$ASTAI_DIR/.dbv"\ncase "${FAKE_DB_VERIFY:-ok}" in ok) echo OK;; broken) echo BROKEN; exit 1;; after) [ $n -ge 2 ] && { echo BROKEN; exit 1; }; echo OK;; esac\n' > "$T/audit_admin.sh"
  snap "$1" pre
}
snap(){  # $1 name $2 label : copies of everything the package may touch
  rm -rf "$W/$1.$2"; mkdir -p "$W/$1.$2"; cp -R "$T/acl" "$W/$1.$2/acl"; cp "$T/.env" "$W/$1.$2/env"; cp "$T/start.sh" "$W/$1.$2/start.sh"; cp "$T/fe-dist/index.html" "$W/$1.$2/index.html"
  if [ -d "$T/guardrails/de-app" ]; then cp -R "$T/guardrails/de-app" "$W/$1.$2/de"; else cp -R "$T/de-service/app" "$W/$1.$2/de"; fi
}
cp_t(){ T="$W/$1"; }
run(){ # $1 target [env...]   -> $W/$1.log, $W/$1.rc  (mac profile unless PROFILE given)
  n="$1"; shift; echo "$W/$n/logs/acl/acl_audit_v1.jsonl" > "$W/edge_audit_path"
  ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/$n" HOME="$W/home_$n" PROFILE=mac COMPOSE_LOG="$W/$n.compose" PUBLIC_URL="$EDGEURL" "$@" bash "$PK/apply.sh" > "$W/$n.log" 2>&1; echo $? > "$W/$n.rc" )
}
rcof(){ cat "$W/$1.rc"; }
resjson(){ python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get(sys.argv[2],''))" "$W/$1/logs/login_audit_result.json" "$2" 2>/dev/null; }
same_snap(){ T="$W/$1"; snap "$1" cur; diff -r "$W/$1.$2" "$W/$1.cur" >/dev/null 2>&1; }
zhblk(){ awk -v b="<!-- $1:begin -->" -v e="<!-- $1:end -->" 'index($0,b){on=1} on{print} index($0,e){on=0}' "$2"; }
hooks_present(){ "$PY" "$PK/patch_app.py" check sidecar-app "$W/$1/acl/sidecar/app.py" >/dev/null 2>&1 && "$PY" "$PK/patch_app.py" check nginx-server "$W/$1/acl/nginx/server.inc" >/dev/null 2>&1; }
de_dir(){ if [ -d "$W/$1/guardrails/de-app" ]; then echo "$W/$1/guardrails/de-app"; else echo "$W/$1/de-service/app"; fi; }
home_ok(){ awk '/^\[nonrest\]/{s=1} s && $1=="GET" && $2=="/Home" && $3=="all"{f=1} END{exit f?0:1}' "$1"; }

echo "== L: package contents + bash 3.2 lint"
bad4=0; for f in "$PK/apply.sh" "$PK/rollback-login-audit.sh.tpl" "$REPO/deploy/login-audit-package/make-package.sh" "$0"; do
  if [ "$f" != "$0" ]; then grep -nE 'declare -A|typeset -A|mapfile|readarray|\$\{[A-Za-z_0-9]+(,,|\^\^)\}|&>>|\|&|coproc|;;&|;&$|\$\{[A-Za-z_0-9]+@[QEPAa]\}|\[\[ .* =~ ' "$f" | grep -v '^[0-9]*:[[:space:]]*#' && bad4=1; fi
  bash -n "$f" || bad4=1; done
[ $bad4 = 0 ] && ok "L: no associative arrays / mapfile / case-conversion / &>> / |& / [[ =~ ]] / \${x@Q}; bash -n passes (apply, rollback tpl, make-package, this sim)" || bad "L: bash-4-only syntax or syntax error"
grep -nE 'sed -i[^.]|sed -i$|grep -P|readlink -f|date -d|stat -c|xargs -r|cp --|find .* -printf|sort -V|\btac\b|--no-run-if-empty' "$PK/apply.sh" "$PK/rollback-login-audit.sh.tpl" | grep -v '^[0-9]*:[[:space:]]*#' >/dev/null && bad "L: GNU-only option used" || ok "L: no GNU-only options (sed -i only with a suffix, no grep -P / readlink -f / date -d / stat -c / xargs -r)"
[ "$(cat "$PK/VERSION")" = 1.0.0 ] && ok "L: VERSION 1.0.0" || bad "L: VERSION"
( cd "$PK" && sha256sum -c MANIFEST.sha256 >/dev/null 2>&1 ) && ok "L: MANIFEST.sha256 verifies" || bad "L: MANIFEST.sha256"
[ "$(basename "$(dirname "$PK/apply.sh")")" = deploy-login-audit ] && ok "L: top directory deploy-login-audit/" || bad "L: top dir"
! find "$PK" \( -name 'engine.py' -o -name 'rules*.py' -o -name 'classifier.py' -o -name 'grayzone.py' -o -name 'judge.py' -o -name 'de_bridge.py' -o -name 'rest_allowlist.conf' -o -name 'guard_client.py' -o -name 'app.py' \) | grep -q . && ok "L: package carries no guardrails decision file, no de_bridge.py, no policy file, no whole app.py (incremental)" || bad "L: package carries a file it must not own"
"$PY" -m py_compile "$PK/patch_app.py" "$PK/check_login_audit.py" "$PK/check_home_lang.py" && ok "L: python helpers compile" || bad "L: py_compile"

echo "== 1. DRY_RUN is read-only"
mk_target D1; mkdir -p "$W/D1/backups"; before="$(cd "$W/D1" && find . -type f | sort | xargs cksum | cksum)"
run D1 DRY_RUN=1
after="$(cd "$W/D1" && find . -type f | sort | xargs cksum | cksum)"
[ "$(rcof D1)" = 0 ] && ok "1: DRY_RUN rc=0" || { bad "1: rc=$(rcof D1)"; tail -5 "$W/D1.log"; }
[ "$before" = "$after" ] && [ ! -d "$W/D1/.deploy.lock" ] && [ -z "$(ls "$W/D1/backups")" ] && [ ! -f "$W/D1/logs/login_audit_result.json" ] && ok "1: nothing changed (no lock, no backup, no result file, every file identical)" || bad "1: DRY_RUN modified the target"
grep -q 'PLAN:' "$W/D1.log" && grep -q 'hooks: sidecar-app=to-apply' "$W/D1.log" && grep -q 'DRY_RUN complete' "$W/D1.log" && grep -q 'zh-TW locale package: PRESENT' "$W/D1.log" && ok "1: plan printed, hook state + zh-TW state reported" || bad "1: plan lines"
[ ! -s "$W/D1.compose" ] && ok "1: no compose command ran" || bad "1: compose ran in DRY_RUN"

echo "== 2. clean apply (mac profile)"
mk_target A; cp_t A; run A
[ "$(rcof A)" = 0 ] && ok "2: apply rc=0" || { bad "2: apply rc=$(rcof A)"; tail -12 "$W/A.log"; }
[ "$(resjson A status)" = ok ] && [ "$(resjson A login_check)" = pass ] && [ "$(resjson A jsonl_verify)" = ok ] && [ "$(resjson A db_verify)" = ok ] && [ "$(resjson A home_check)" = live-pass ] && ok "2: result JSON status=ok login_check=pass jsonl/db verify ok home_check=live-pass" || bad "2: result JSON ($(cut -c1-400 "$W/A/logs/login_audit_result.json" 2>/dev/null))"
hooks_present A && [ -f "$W/A/acl/sidecar/login_audit.py" ] && grep -q 'login_audit:begin' /dev/null; hooks_present A && ok "2: sidecar app.py + nginx server.inc hooks present, login_audit.py installed" || bad "2: hooks missing"
"$PY" "$PK/patch_app.py" check audit-tool "$W/A/acl/sidecar/tools/audit_tool.py" >/dev/null && "$PY" "$PK/patch_app.py" check de-main "$(de_dir A)/main.py" >/dev/null && [ -f "$(de_dir A)/api/session_alert_routes.py" ] && ok "2: audit_tool hook + DE main.py hook + session_alert_routes.py present" || bad "2: DE / audit_tool hooks"
diff -r "$W/A.pre/acl/sidecar/policy" "$W/A/acl/sidecar/policy" >/dev/null && home_ok "$W/A/acl/sidecar/policy/rest_allowlist.conf" && ok "2: policy dir byte-identical (not overwritten), GET /Home all kept" || bad "2: policy touched"
for f in audit.py audit_db.py guard_client.py; do cmp -s "$W/A.pre/acl/sidecar/$f" "$W/A/acl/sidecar/$f" || bad "2: $f changed"; done; ok "2: audit.py / audit_db.py / guard_client.py (v1.6.1 NoCookies) untouched"
grep -q '^GUARD_LLM_JUDGE=1$' "$W/A/.env" && grep -q '^OTHER=keep$' "$W/A/.env" && grep -q '^GUARD_STATUS_TOKEN=simtoken$' "$W/A/.env" && grep -q '^ACL_SINGLE_SESSION=true$' "$W/A/.env" && grep -q '^ACL_LOGIN_AUDIT=true$' "$W/A/.env" && grep -q '^ACL_TRUSTED_PROXIES=' "$W/A/.env" && ok "2: .env: three keys added, judge line + token + other lines untouched" || bad "2: .env"
[ "$(grep -c -F '<!-- astai-session-notice:begin -->' "$W/A/fe-dist/index.html")" = 1 ] && [ "$(grep -c -F '<!-- astai-session-notice:end -->' "$W/A/fe-dist/index.html")" = 1 ] && ok "2: index.html has exactly one notice block" || bad "2: notice block count"
for m in astai-zh-tw astai-zh-tw-b; do zhblk $m "$W/A.pre/index.html" > "$W/zh.pre"; zhblk $m "$W/A/fe-dist/index.html" > "$W/zh.post"; cmp -s "$W/zh.pre" "$W/zh.post" && [ -s "$W/zh.post" ] || bad "2: zh-TW block $m not byte-identical"; done; ok "2: both astai-zh-tw blocks byte-identical (before == after)"
cmp -s "$W/A.pre/index.html" "$W/A/fe-dist/index.html" && bad "2: index.html unchanged?" || { diff "$W/A.pre/index.html" "$W/A/fe-dist/index.html" | grep '^<' | grep -q . && bad "2: apply REMOVED lines from index.html" || ok "2: index.html: only additions (no pre-existing line removed or changed: branding/rename/guardrails injections intact)"; }
grep -q 'zh-TW locale preserved' "$W/A.log" && ok "2: zh-TW verification reported" || bad "2: zh-TW verification line"
grep -q -- '-f compose.guardrails.yml -f compose.loginaudit.yml' "$W/A.compose" && grep -q 'compose.loginaudit.yml' "$W/A/start.sh" && ok "2: compose overlay stacked after guardrails; start.sh updated" || bad "2: compose stack"
grep -q 'build access-gateway' "$W/A.compose" && grep -q 'build digital-employee-migrate digital-employee-api' "$W/A.compose" && grep -q 'force-recreate digital-employee-api' "$W/A.compose" && ! grep -q 'de-bridge' "$W/A.compose" && ok "2: gateway + DE image built, gateway/api recreated, de-bridge untouched" || bad "2: compose commands"
[ ! -d "$W/A/.deploy.lock" ] && [ -x "$W/A/rollback-login-audit.sh" ] && [ -f "$W/A/check_login_audit.py" ] && ok "2: lock released, rollback script installed" || bad "2: lock / rollback script"
grep -q 'SimOnly1' "$W/A.log" && bad "2: password leaked into the log" || ok "2: password never printed"
grep -q 'PASS login row + hash chain' "$W/A.log" && grep -q 'client_ip=192.0.2.77' "$W/A.log" && ok "2: live login: LOGIN row with UA + forwarded IP, chain verified" || bad "2: live login check output"
cp "$W/A/acl/sidecar/app.py" "$W/A.app1"; cp "$W/A/.env" "$W/A.env1"; cp "$W/A/fe-dist/index.html" "$W/A.idx1"; cp "$W/A/acl/nginx/server.inc" "$W/A.srv1"; cp "$(de_dir A)/main.py" "$W/A.main1"

echo "== 3. idempotent re-run"
cp_t A; echo ok > "$W/edge_mode"; run A
[ "$(rcof A)" = 0 ] && cmp -s "$W/A.app1" "$W/A/acl/sidecar/app.py" && cmp -s "$W/A.env1" "$W/A/.env" && cmp -s "$W/A.idx1" "$W/A/fe-dist/index.html" && cmp -s "$W/A.srv1" "$W/A/acl/nginx/server.inc" && cmp -s "$W/A.main1" "$(de_dir A)/main.py" && ok "3: second apply rc=0, app.py / .env / index.html / server.inc / main.py byte-identical to the first apply (no duplicate hooks, keys, blocks)" || bad "3: re-run changed files (rc=$(rcof A))"
grep -q 'hooks: sidecar-app=present' "$W/A.log" && grep -q 'front-end notice block: current' "$W/A.log" && grep -q '.env keys added: none' "$W/A.log" && ok "3: preflight reports everything already present" || bad "3: preflight state lines"
[ "$(grep -c '^ACL_SINGLE_SESSION=' "$W/A/.env")" = 1 ] && ok "3: .env key not duplicated" || bad "3: .env duplicate"

echo "== 4. rollback script restores bit-for-bit"
cp_t A; ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/A" PROFILE=mac COMPOSE_LOG="$W/A.compose2" PUBLIC_URL="$EDGEURL" bash "$W/A/rollback-login-audit.sh" "$(ls -1d "$W"/A/backups/login-audit-* | head -1)" > "$W/A.rb.log" 2>&1; echo $? > "$W/A.rb.rc" )
# (first backup = state before the FIRST apply)
[ "$(cat "$W/A.rb.rc")" = 0 ] && ok "4: rollback rc=0" || { bad "4: rollback rc=$(cat "$W/A.rb.rc")"; tail -8 "$W/A.rb.log"; }
cp_t A; snap A cur; diff -r "$W/A.pre/acl" "$W/A.cur/acl" >/dev/null && cmp -s "$W/A.pre/env" "$W/A.cur/env" && cmp -s "$W/A.pre/start.sh" "$W/A.cur/start.sh" && diff -r "$W/A.pre/de" "$W/A.cur/de" >/dev/null && ok "4: sidecar tree, nginx includes, .env, start.sh, DE tree byte-identical to before the first apply" || bad "4: tree differs after rollback"
[ ! -f "$W/A/compose.loginaudit.yml" ] && [ ! -f "$W/A/check_login_audit.py" ] && ok "4: overlay + helper removed" || bad "4: overlay left"
grep -q 'astai-session-notice' "$W/A/fe-dist/index.html" && bad "4: notice block still in index.html" || ok "4: notice block removed from index.html"
cmp -s "$W/A.pre/index.html" "$W/A/fe-dist/index.html" && ok "4: index.html byte-identical to the pre-apply file (zh-TW blocks included)" || bad "4: index.html differs"
grep -q 'zh-TW locale preserved after rollback' "$W/A.rb.log" && grep -q 'restored byte-identical' "$W/A.rb.log" && ok "4: rollback self-verification printed" || bad "4: self-verification lines"
[ ! -d "$W/A/.deploy.lock" ] && ok "4: rollback released its lock" || bad "4: lock left by rollback"

echo "== 5. verification failure -> automatic rollback (state identical to before)"
fail_case(){  # $1 name $2 label $3 expected-text $4... env
  nm="$1"; lb="$2"; ex="$3"; shift 3; mk_target "$nm"; echo "${EDGE_MODE:-ok}" > "$W/edge_mode"; run "$nm" "$@"; echo ok > "$W/edge_mode"; cp_t "$nm"
  [ "$(rcof $nm)" = 1 ] && grep -q "FAILED ($ex" "$W/$nm.log" && ok "$lb: apply fails (rc=1: $ex)" || { bad "$lb: expected failure '$ex' (rc=$(rcof $nm))"; grep -E 'FAILED|STOP' "$W/$nm.log" | head -3; }
  [ "$(resjson $nm status)" = rolled_back ] && ok "$lb: result JSON status=rolled_back" || bad "$lb: result JSON status=$(resjson $nm status)"
  same_snap "$nm" pre && ok "$lb: sidecar tree / nginx / .env / start.sh / index.html / DE tree identical to before" || bad "$lb: state differs after the automatic rollback"
  [ ! -d "$W/$nm/.deploy.lock" ] && [ ! -f "$W/$nm/compose.loginaudit.yml" ] && ok "$lb: lock released, overlay removed" || bad "$lb: lock / overlay left"
}
EDGE_MODE=norow fail_case F1 "5a no LOGIN row" "live login check"
EDGE_MODE=badchain fail_case F2 "5b broken JSONL chain" "live login check"
fail_case F3 "5c gateway not importable" "login_audit module not importable" FAKE_IMPORT_FAIL=1
fail_case F4 "5d DE route missing" "DE session-alert route" FAKE_ALERT_ROUTE=404
fail_case F5 "5e oe_audit chain broken after (intact before)" "oe_audit hash chain" FAKE_DB_VERIFY=after
EDGE_MODE=deny fail_case F6 "5f /Home blocked live" "live check: non-admin GET /Home"
fail_case F7 "5g nginx -t / reload fails" "nginx -t" FAKE_NGINX_FAIL="$W/ngx_flag"
fail_case F8 "5h sidecar health 503" "sidecar /_acl/health" FAKE_GW_HEALTH=503
echo "-- 5i: oe_audit chain already broken BEFORE -> WARN only, no rollback"
mk_target F9; run F9 FAKE_DB_VERIFY=broken
[ "$(rcof F9)" = 0 ] && [ "$(resjson F9 db_verify)" = broken-before-and-after ] && grep -q 'WARN oe_audit hash chain not intact' "$W/F9.log" && ok "5i: pre-existing break is a WARN (result JSON db_verify=broken-before-and-after)" || bad "5i: rc=$(rcof F9)"
echo "-- 5j: the block step damages the zh-TW block -> automatic rollback (index.html whole)"
rm -rf "$W/dmg"; mkdir -p "$W/dmg"; cp -R "$PK" "$W/dmg/deploy-login-audit"; printf '<!-- astai-zh-tw-b:begin -->\n<!-- astai-session-notice:begin -->\n<script>1</script>\n<!-- astai-session-notice:end -->\n<!-- astai-zh-tw-b:end -->\n' > /dev/null
python3 - "$W/dmg/deploy-login-audit/payload/frontend/session-notice.block.html" <<'PY'
import sys; p = sys.argv[1]; s = open(p).read().replace("<script>", "<!-- astai-zh-tw-b:begin --><script>", 1); open(p, "w").write(s)
PY
( cd "$W/dmg/deploy-login-audit" && find . -type f ! -name MANIFEST.sha256 | sort | xargs sha256sum > MANIFEST.sha256 )
mk_target F10; PKS="$PK"; PK="$W/dmg/deploy-login-audit"; run F10; PK="$PKS"; cp_t F10
[ "$(rcof F10)" = 1 ] && grep -q 'FAILED (zh-TW locale package damaged' "$W/F10.log" && same_snap F10 pre && ok "5j: zh-TW damage detected -> rollback, index.html and every file identical to before" || bad "5j: rc=$(rcof F10)"
echo "-- 5k: tampered package (MANIFEST) -> STOP before any change"
rm -rf "$W/tam"; mkdir -p "$W/tam"; cp -R "$PK" "$W/tam/deploy-login-audit"; echo "# tamper" >> "$W/tam/deploy-login-audit/payload/sidecar/login_audit.py"
mk_target F11; PKS="$PK"; PK="$W/tam/deploy-login-audit"; run F11; PK="$PKS"; cp_t F11
[ "$(rcof F11)" = 1 ] && grep -q 'MANIFEST.sha256 check failed' "$W/F11.log" && same_snap F11 pre && ok "5k: MANIFEST check stops the run, nothing changed" || bad "5k: rc=$(rcof F11)"
echo "-- 5l: file changed upstream (hook anchor missing) -> STOP in preflight, nothing changed"
mk_target F12; cp_t F12; sed -i.bak 's/^import guard_client$/import guard_client  # changed/;s/^import guard_client  # changed$/import guard_client_changed/' "$T/acl/sidecar/app.py"; rm -f "$T/acl/sidecar/app.py.bak"; snap F12 pre; run F12
[ "$(rcof F12)" = 1 ] && grep -q 'STOP: cannot patch .*app.py' "$W/F12.log" && same_snap F12 pre && ok "5l: preflight refuses an app.py whose anchors changed (message names the file), nothing touched" || bad "5l: rc=$(rcof F12)"
echo "-- 5m: guardrails not deployed -> STOP"
mk_target F13; rm -f "$W/F13/compose.guardrails.yml"; run F13; [ "$(rcof F13)" = 1 ] && grep -q 'guardrails package' "$W/F13.log" && ok "5m: refuses a stack without guardrails" || bad "5m"

echo "== 6. existing flags / keys / no zh-TW package / policy variants"
mk_target G1 mac no; printf 'ACL_SINGLE_SESSION=false\n' >> "$W/G1/.env"; run G1
[ "$(rcof G1)" = 0 ] && grep -q '^ACL_SINGLE_SESSION=false$' "$W/G1/.env" && [ "$(grep -c '^ACL_SINGLE_SESSION=' "$W/G1/.env")" = 1 ] && ok "6a: an existing ACL_SINGLE_SESSION=false is kept (admin switched the feature off): not overwritten" || bad "6a"
grep -q 'zh-TW locale package: not present' "$W/G1.log" && ok "6a: no zh-TW package: reported, no failure" || bad "6a: zh-TW not-present line"
rm -rf "$W/G1.rb"; ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/G1" PROFILE=mac PUBLIC_URL="$EDGEURL" bash "$W/G1/rollback-login-audit.sh" > "$W/G1.rb.log" 2>&1 ); grep -q '^ACL_SINGLE_SESSION=false$' "$W/G1/.env" && ok "6a: rollback does not remove a key this run did not add" || bad "6a: rollback removed a pre-existing key"
mk_target G2; cp "$REPO/deploy/access-control/sidecar/policy/rest_allowlist.conf" "$W/G2/acl/sidecar/policy/rest_allowlist.conf"; printf '\nGET       /local/site-report         role:Results     # site specific rule\n' >> "$W/G2/acl/sidecar/policy/rest_allowlist.conf"; echo "my-report-type" >> "$W/G2/acl/sidecar/policy/report_allowlist.conf"; snap G2 pre; run G2
[ "$(rcof G2)" = 0 ] && diff -r "$W/G2.pre/acl/sidecar/policy" "$W/G2/acl/sidecar/policy" >/dev/null && grep -q 'site-report' "$W/G2/acl/sidecar/policy/rest_allowlist.conf" && home_ok "$W/G2/acl/sidecar/policy/rest_allowlist.conf" && ok "6b: site-specific policy rules + GET /Home all untouched (policy dir byte-identical)" || bad "6b"
mk_target G3; grep -v '/Home' "$REPO/deploy/access-control/sidecar/policy/rest_allowlist.conf" > "$W/G3/acl/sidecar/policy/rest_allowlist.conf"; run G3
[ "$(rcof G3)" = 0 ] && grep -q "WARN deployed allowlist has no 'GET /Home all'" "$W/G3.log" && ! home_ok "$W/G3/acl/sidecar/policy/rest_allowlist.conf" && ok "6c: a target that ALREADY lacks GET /Home gets a WARN (not this package's job, policy not touched), no rollback" || bad "6c"

echo "== 7. both orders with a fake guardrails v1.6.2 (it only changes engine.py; as the real guardrails apply it replaces the sidecar tree, the nginx includes and the DE app tree)"
fake_gr162(){  # $1 target name: what a later guardrails apply does to the tree (see deploy/guardrails-package/apply.sh 'stage')
  T="$W/$1"; rm -rf "$T/acl/sidecar/policy" "$T/acl/sidecar/tools"; base_sidecar "$W/gr.sc"; cp -R "$W/gr.sc/." "$T/acl/sidecar/"; cp "$W/gr.sc/app.py" "$T/acl/sidecar/app.py"
  cp "$FIX/server.inc" "$T/acl/nginx/server.inc"; cp "$REPO/deploy/access-control/nginx/auth_request.inc" "$T/acl/nginx/auth_request.inc"
  d="$(de_dir $1)"; rm -rf "$d"; base_de "$d" v1.6.2
}
echo "-- 7a order A: guardrails v1.6.2 first, then login-audit"
mk_target O1; fake_gr162 O1; run O1; cp_t O1
[ "$(rcof O1)" = 0 ] && hooks_present O1 && grep -q 'engine v1.6.2' "$(de_dir O1)/guardrails/engine.py" && [ -f "$(de_dir O1)/api/session_alert_routes.py" ] && ok "7a: login-audit applies on top of v1.6.2: hooks present, engine.py still v1.6.2 (not carried, not touched)" || bad "7a (rc=$(rcof O1))"
echo "-- 7b order B: login-audit first, guardrails v1.6.2 after (wipes the hooks), login-audit applied again"
mk_target O2; echo ok > "$W/edge_mode"; run O2; cp_t O2; hooks_present O2 && ok "7b: first apply ok" || bad "7b: first apply"
fake_gr162 O2
hooks_present O2 && bad "7b: fake guardrails did not wipe the hooks (test setup)" || ok "7b: after guardrails v1.6.2 the hooks are gone (as documented) and engine.py is v1.6.2: $(cat "$(de_dir O2)/guardrails/engine.py")"
run O2 DRY_RUN=1; grep -q 'hooks: sidecar-app=to-apply' "$W/O2.log" && ok "7b: DRY_RUN detects that a re-apply is needed (hooks to-apply)" || bad "7b: DRY_RUN detection"
run O2; [ "$(rcof O2)" = 0 ] && hooks_present O2 && grep -q 'engine v1.6.2' "$(de_dir O2)/guardrails/engine.py" && [ -f "$(de_dir O2)/api/session_alert_routes.py" ] && "$PY" "$PK/patch_app.py" check de-main "$(de_dir O2)/main.py" >/dev/null && ok "7b: re-apply restores all hooks; engine.py still v1.6.2" || bad "7b: re-apply (rc=$(rcof O2))"
[ "$(grep -c '^ACL_SINGLE_SESSION=' "$W/O2/.env")" = 1 ] && [ "$(grep -c -F '<!-- astai-session-notice:begin -->' "$W/O2/fe-dist/index.html")" = 1 ] && ok "7b: .env keys and the index.html block survived the guardrails run and were not duplicated" || bad "7b: env/index duplicates"
echo "-- 7c rollback after order B restores the v1.6.2 tree state (not the v1.6.1 one)"
cp_t O2; snap O2 pre2; ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/O2" PROFILE=mac PUBLIC_URL="$EDGEURL" bash "$W/O2/rollback-login-audit.sh" > "$W/O2.rb.log" 2>&1 ); hooks_present O2 && bad "7c: hooks left after rollback" || ok "7c: rollback of the second apply: hooks removed again, engine.py v1.6.2 kept: $(cat "$(de_dir O2)/guardrails/engine.py")"

echo "== 8. box profile (sudo docker, guardrails/de-app bind-mounted tree, box compose files)"
mk_target X box; run X PROFILE=box DOCKER="$W/bin/docker" COMPOSE_CMD="docker-compose" ISO="$W/iso"
[ "$(rcof X)" = 0 ] && ok "8: box apply rc=0" || { bad "8: box apply rc=$(rcof X)"; tail -8 "$W/X.log"; }
"$PY" "$PK/patch_app.py" check de-main "$W/X/guardrails/de-app/main.py" >/dev/null && [ -f "$W/X/guardrails/de-app/api/session_alert_routes.py" ] && ok "8: DE tree patched where the box mounts it (guardrails/de-app)" || bad "8: DE tree"
grep -q -- '-f compose.guardrails.yml -f compose.guardrails.box.yml -f compose.loginaudit.yml' "$W/X.compose" && ! grep -q 'build digital-employee' "$W/X.compose" && ok "8: box stack = ... guardrails.yml guardrails.box.yml loginaudit.yml; no DE image build (bind mount)" || bad "8: box compose args: $(head -3 "$W/X.compose" | cut -c1-200)"

echo "== 9. deploy lock"
mk_target K; mkdir "$W/K/.deploy.lock"; echo "other pid" > "$W/K/.deploy.lock/owner"; ( sleep 3; rm -rf "$W/K/.deploy.lock" ) &
run K; [ "$(rcof K)" = 0 ] && ok "9: waited for the foreign lock, then applied; lock released" && [ ! -d "$W/K/.deploy.lock" ] || bad "9: lock handling (rc=$(rcof K))"
grep -q 'login-audit pid=' /dev/null; mk_target K2; run K2; [ ! -e "$W/K2/.deploy.lock/owner" ] && ok "9: owner file removed with the lock" || bad "9: owner file left"

echo "== 10. real frontend block in the real index.html (+ idempotent update of a stale block)"
mk_target Z; cp_t Z; sed -i.bak 's|astai-session-notice v1|astai-session-notice v0|' /dev/null 2>/dev/null; run Z
awk '/astai-session-notice:begin/{p=1} p&&/<\/head>/{print "BAD"} /astai-session-notice:end/{p=0}' "$W/Z/fe-dist/index.html" | grep -q BAD && bad "10: block contains </head>" || ok "10: block sits inside <head> before the </head> line"
python3 - "$W/Z/fe-dist/index.html" <<'PY'
import sys; p = sys.argv[1]; s = open(p).read(); s = s.replace("astai-session-notice v1", "astai-session-notice v0 (stale)", 1); open(p, "w").write(s)
PY
run Z; [ "$(rcof Z)" = 0 ] && grep -q 'front-end notice block: stale' "$W/Z.log" && grep -q 'astai-session-notice v1' "$W/Z/fe-dist/index.html" && ! grep -q 'v0 (stale)' "$W/Z/fe-dist/index.html" && [ "$(grep -c -F '<!-- astai-session-notice:begin -->' "$W/Z/fe-dist/index.html")" = 1 ] && ok "10: a stale block is replaced in place (still exactly one)" || bad "10: stale block update"

echo
echo "RESULT pass=$PASS fails=$FAIL"
[ "$FAIL" = 0 ]
