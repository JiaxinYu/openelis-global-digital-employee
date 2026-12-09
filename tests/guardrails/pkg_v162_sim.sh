#!/usr/bin/env bash
# Offline simulation of the FULL package deploy-guardrails-v1.6.2 (apply.sh / rollback-guardrails.sh / judge-switch.sh / check_home_lang.py).
# Fake docker / docker-compose / curl, a fake OE edge (python http.server on 127.0.0.1) for the live /Home check, temp target dirs; no sudo, no real docker, no external network, synthetic data only.
# usage: pkg_v162_sim.sh <deploy-guardrails-v1.6.2.tgz> <fe-dist dir with branding-cleanup live (copied, not modified)> [<fe-dist with digital-mt-rename + branding-cleanup live, base of section 10>]
# section 10 (zh-TW locale package v3 coexistence) uses the REAL snippet_a/snippet_b/messages-zh_TW chunk of /workspace/repos/oe-zh-tw-locale/deploy/zh-tw-locale/out/stage-v3/zh-tw-locale-pkg (read only; ZHP overrides)
# env:   PY=<python with pytest + deps for the sidecar unit test>  (default /workspace/llm-judge/.venv/bin/python)
set -u
TGZ="$(cd "$(dirname "${1:?tgz}")" && pwd)/$(basename "$1")"; FEBASE="${2:?fe-dist}"; FEZH="${3:-/workspace/branding-cleanup/rename/sim2/astai-trial/fe-dist}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"; PY="${PY:-/workspace/llm-judge/.venv/bin/python}"
W="$(mktemp -d)"; FAIL=0; PASS=0
ok(){ echo "  PASS $*"; PASS=$((PASS+1)); }; bad(){ echo "  FAIL $*"; FAIL=$((FAIL+1)); }
mkdir -p "$W/bin" "$W/pkg"; tar xzf "$TGZ" -C "$W/pkg"; PK="$W/pkg/deploy-guardrails"
trap 'kill $OEPID 2>/dev/null; rm -rf "$W"' EXIT
# ---------------- fakes
cat > "$W/bin/docker" <<'D'
#!/bin/sh
case "$*" in
  *"exec"*"NONREST_RULES"*) echo "${FAKE_OFFLINE_HOME-OK}"; exit 0;;
  *"exec"*"['judge']"*) echo "${FAKE_JUDGE_LIVE:-enabled=true active=false provider=mock}"; exit 0;;
  *"exec"*"psql"*"lab_unit_roles"*) echo "${FAKE_UNIT-1}"; exit 0;;
  *"exec"*"psql"*" -c "*) echo "${FAKE_DB_OUT:-1}"; exit 0;;
  *"exec -i"*"psql"*) cat >/dev/null; exit 0;;
  *"exec"*"pg_database"*) echo 1; exit 0;;
  *"exec -i"*"python -"*) cat >/dev/null; echo 200; exit 0;;
  *"exec"*"internal/guard/status"*) echo 200; exit 0;;
  *"State.Running"*) echo true; exit 0;;
  *"inspect"*) echo healthy; exit 0;;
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
  *"/admin/guard/alerts"*|*"/rating/status"*) echo 401;;
  *"/login"*) if [ -n "${FAKE_LOGIN_FAIL_ONCE:-}" ] && [ ! -e "$FAKE_LOGIN_FAIL_ONCE" ]; then : > "$FAKE_LOGIN_FAIL_ONCE"; echo 500; else echo 200; fi;;
  *) echo 200;;
esac
D
chmod +x "$W/bin/"*
# fake OE edge for check_home_lang.py: mode file = ok | deny | nologin
cat > "$W/fake_oe.py" <<'P'
import http.server, json, sys, os
MODE = sys.argv[2]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _o(self, code, body=b"{}", hdr=()):
        self.send_response(code)
        for k, v in hdr: self.send_header(k, v)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def mode(self): return open(MODE).read().strip()
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.mode() == "nologin": return self._o(401)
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
echo ok > "$W/oe_mode"; python3 "$W/fake_oe.py" "$W/oe_port" "$W/oe_mode" & OEPID=$!
i=0; while [ ! -s "$W/oe_port" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i+1)); done; OEURL="http://127.0.0.1:$(cat "$W/oe_port")"
POLICY_LIVE="$REPO/deploy/access-control/sidecar/policy"      # the live M3/M4 v4 policy (has GET /Home all)
mk_target(){  # $1 name [$2 policy variant: live|nohome|custom|tabs]
  T="$W/$1"; mkdir -p "$T/acl/sidecar" "$T/acl/nginx" "$T/logs" "$T/secrets" "$T/de-service/app" "$T/de-service/migrations"; : > "$T/compose.m3m4.yml"; echo "# bridge" > "$T/de_bridge.py"
  echo "m3m4-app" > "$T/de-service/app/marker.py"; echo "-- 003" > "$T/de-service/migrations/003_bridge_nonces.sql"; echo "# de_identity" > "$T/acl/nginx/de_identity.inc"; echo "m3m4-server" > "$T/acl/nginx/server.inc"; echo "# auth" > "$T/acl/nginx/auth_request.inc"
  printf '{"status":"success"}\n' > "$T/logs/deploy_m3m4_result.json"; printf 'STATE=1\nOTHER=keep\n' > "$T/.env"; chmod 600 "$T/.env"
  printf '#!/bin/sh\ndocker-compose -f compose.m3m4.yml up\n' > "$T/start.sh"; cp -R "$FEBASE" "$T/fe-dist"
  echo "app-m3m4" > "$T/acl/sidecar/app.py"; echo "# tools" > "$T/acl/sidecar/old_marker.txt"; cp -R "$POLICY_LIVE" "$T/acl/sidecar/policy"
  case "${2:-live}" in
    nohome) grep -v '/Home' "$POLICY_LIVE/rest_allowlist.conf" > "$T/acl/sidecar/policy/rest_allowlist.conf" ;;
    custom) printf '\nGET       /local/site-report         role:Results     # site specific rule\n' >> "$T/acl/sidecar/policy/rest_allowlist.conf"
            printf '[rest]\nGET  local/rest-extra     role:Results\n' >> "$T/acl/sidecar/policy/rest_allowlist.conf"
            echo "my-report-type" >> "$T/acl/sidecar/policy/report_allowlist.conf"; echo "GET /only/here all" > "$T/acl/sidecar/policy/site_extra.conf" ;;
    tabs)   sed -e 's/^GET       \/Home                    all     #.*/GET\t\t/Home\t\tall/' "$POLICY_LIVE/rest_allowlist.conf" > "$T/acl/sidecar/policy/rest_allowlist.conf" ;;
  esac
  printf 'acl_guard_t1=SimOnly1!x\n' > "$T/secrets/acl_test_accounts.creds"; chmod 600 "$T/secrets/acl_test_accounts.creds"
  cp -R "$T/acl/sidecar" "$W/$1.sidecar.pre"; cp "$T/.env" "$W/$1.env.pre"; cp "$T/fe-dist/index.html" "$W/$1.index.pre"; cp "$T/de_bridge.py" "$W/$1.bridge.pre"; cp -R "$T/acl/nginx" "$W/$1.nginx.pre"
}
run(){ # $1 target name [env assignments...] -> log $W/$1.log rc $W/$1.rc
  n="$1"; shift
  ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/$n" HOME="$W/home_$n" PROFILE=mac COMPOSE_LOG="$W/$n.compose" PUBLIC_URL="$OEURL" "$@" bash "$PK/apply.sh" > "$W/$n.log" 2>&1; echo $? > "$W/$n.rc" )
}
home_ok(){ awk '/^\[nonrest\]/{s=1} s && $1=="GET" && $2=="/Home" && $3=="all"{f=1} END{exit f?0:1}' "$1"; }
same_tree(){ diff -r "$1" "$2" >/dev/null 2>&1; }
rcof(){ cat "$W/$1.rc"; }
resjson(){ python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get(sys.argv[2],''))" "$W/$1/logs/guardrails_result.json" "$2" 2>/dev/null; }
echo "== L: bash 3.2 lint of the shell files (no bash-4-only syntax)"
bad4=0; for f in "$PK/apply.sh" "$PK/rollback-guardrails.sh.tpl" "$PK/guard-admin.sh.tpl" "$PK/judge-switch.sh.tpl"; do
  grep -nE 'declare -A|typeset -A|mapfile|readarray|\$\{[A-Za-z_0-9]+(,,|\^\^)\}|&>>|\|&|coproc|;;&|;&$' "$f" | grep -v '^[0-9]*:[[:space:]]*#' && bad4=1; bash -n "$f" || bad4=1; done
[ $bad4 = 0 ] && ok "L: no associative arrays / mapfile / case-conversion expansions / &>> / |& ; bash -n passes" || bad "L: bash-4-only syntax or syntax error"
[ "$(cat "$PK/VERSION")" = 1.6.2 ] && ok "L: VERSION 1.6.2" || bad "L: VERSION"
( cd "$PK" && sha256sum -c MANIFEST.sha256 >/dev/null 2>&1 ) && ok "L: MANIFEST.sha256 verifies" || bad "L: MANIFEST.sha256"
home_ok "$PK/payload/sidecar/policy/rest_allowlist.conf" && ok "L: payload allowlist has GET /Home all" || bad "L: payload allowlist lacks GET /Home all"

echo "== 1. clean apply (live M3/M4 v4 policy with GET /Home all; judge default ON; live Home?lang= check)"
mk_target A live; run A
[ "$(rcof A)" = 0 ] && ok "1: apply rc=0" || { bad "1: apply rc=$(rcof A)"; tail -8 "$W/A.log"; }
grep -q '^GUARD_LLM_JUDGE=1$' "$W/A/.env" && ok "1: .env GUARD_LLM_JUDGE=1 written (default ON)" || bad "1: judge flag not written"
grep -q 'GUARD_LLM_JUDGE=${GUARD_LLM_JUDGE:-1}' "$W/A/compose.guardrails.yml" && ok "1: compose default is ON" || bad "1: compose default"
grep -q '^OTHER=keep$' "$W/A/.env" && grep -q '^STATE=1$' "$W/A/.env" && ok "1: existing .env lines untouched" || bad "1: .env lines lost"
home_ok "$W/A/acl/sidecar/policy/rest_allowlist.conf" && ok "1: deployed allowlist has GET /Home all" || bad "1: deployed allowlist lost /Home"
grep -q 'Home?lang= check: live-pass' "$W/A.log" && grep -q 'PASS /Home?lang=zh-TW http=200' "$W/A.log" && grep -q 'PASS /Home?lang=en http=200' "$W/A.log" && ok "1: live non-admin /Home?lang=zh-TW and en -> 200 (check_home_lang.py)" || bad "1: live Home check"
grep -q 'SimOnly1' "$W/A.log" && bad "1: password leaked into the log" || ok "1: password never printed"
grep -q '/Home allowlist now' "$W/A.log" && ok "1: preflight prints the /Home allowlist state" || bad "1: no /Home state line"
grep -q 'judge: enabled=true active=false provider=mock' "$W/A.log" && ! grep -q 'WARN judge' "$W/A.log" && ok "1: judge enabled, inactive with provider=mock (expected, no WARN)" || bad "1: judge status line"
[ "$(resjson A judge_flag)" = 1 ] && [ "$(resjson A status)" = ok ] && [ "$(resjson A home_check)" = live-pass ] && ok "1: result JSON status=ok judge_flag=1 home_check=live-pass" || bad "1: result JSON ($(cat "$W/A/logs/guardrails_result.json" 2>/dev/null | cut -c1-300))"
[ -x "$W/A/judge-switch.sh" ] && [ -f "$W/A/check_home_lang.py" ] && [ -x "$W/A/rollback-guardrails.sh" ] && [ -x "$W/A/guard-admin.sh" ] && ok "1: judge-switch.sh, check_home_lang.py, rollback, guard-admin installed" || bad "1: tools missing"
grep -q 'NoCookies' "$W/A/acl/sidecar/app.py" && grep -q 'NoCookies' "$W/A/guardrails/de_bridge.py" 2>/dev/null || grep -q 'NoCookies' "$W/A/de_bridge.py" && ok "1: no-cookie-jar sidecar + bridge staged" || bad "1: cookie fix not staged"
[ -f "$W/A/de-service/app/guardrails/meta_capability.py" ] && ok "1: meta-capability module in the DE build tree" || bad "1: meta module missing"
grep -q -- '-f compose.mac.yml -f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml' "$W/A.compose" && ok "1: compose stack order acl -> m3m4 -> guardrails" || bad "1: compose order"
[ ! -d "$W/A/.deploy.lock" ] && ok "1: lock released" || bad "1: lock left"
bash "$W/A/judge-switch.sh" status 2>&1 | grep -q 'GUARD_LLM_JUDGE=1' && ok "1: judge-switch.sh status works" || bad "1: judge-switch status"

echo "== 2. allowlist keeps /Home (four situations)"
echo "-- 2.1 target already has GET /Home all (written with tabs / no comment), correct payload -> still there, nothing appended"
mk_target B1 tabs; run B1
[ "$(rcof B1)" = 0 ] && home_ok "$W/B1/acl/sidecar/policy/rest_allowlist.conf" && ok "2.1: /Home present after apply" || bad "2.1: rc=$(rcof B1)"
! grep -q 'preserved from deployed policy' "$W/B1/acl/sidecar/policy/rest_allowlist.conf" && [ "$(resjson B1 preserved_rules)" = 0 ] && ok "2.1: whitespace/comment-normalised compare: no duplicate appended (preserved_rules=0)" || bad "2.1: duplicate appended"
echo "-- 2.2 OLD payload WITHOUT the /Home line (simulates the v1.5.1 bug), target has it -> the incremental keep puts it back"
mkdir -p "$W/old" && cp -R "$PK" "$W/old/deploy-guardrails"; grep -v '/Home' "$PK/payload/sidecar/policy/rest_allowlist.conf" > "$W/old/deploy-guardrails/payload/sidecar/policy/rest_allowlist.conf"
( cd "$W/old/deploy-guardrails" && find . -type f ! -name MANIFEST.sha256 | sort | xargs sha256sum > MANIFEST.sha256 )
! home_ok "$W/old/deploy-guardrails/payload/sidecar/policy/rest_allowlist.conf" && ok "2.2: test payload really lacks GET /Home" || bad "2.2: test payload still has /Home"
mk_target B2 live; PKSAVE="$PK"; PK="$W/old/deploy-guardrails"; run B2; PK="$PKSAVE"
[ "$(rcof B2)" = 0 ] && ok "2.2: apply rc=0 with the old payload" || { bad "2.2: rc=$(rcof B2)"; tail -5 "$W/B2.log"; }
home_ok "$W/B2/acl/sidecar/policy/rest_allowlist.conf" && ok "2.2: GET /Home all is back in the deployed allowlist" || bad "2.2: /Home NOT restored"
grep -q '# preserved from deployed policy by guardrails apply' "$W/B2/acl/sidecar/policy/rest_allowlist.conf" && grep -q 'WARN preserved deployed policy rule (rest_allowlist.conf): GET       /Home' "$W/B2.log" && ok "2.2: marker block present + WARN lists the preserved rule" || bad "2.2: marker/WARN"
[ "$(resjson B2 preserved_rules)" -ge 1 ] && ok "2.2: result JSON preserved_rules=$(resjson B2 preserved_rules)" || bad "2.2: preserved_rules"
echo "-- 2.2b target (v1.5.1-era) has NO /Home, package payload correct -> package line installed"
mk_target B2b nohome; run B2b; [ "$(rcof B2b)" = 0 ] && home_ok "$W/B2b/acl/sidecar/policy/rest_allowlist.conf" && ok "2.2b: /Home installed from the package payload" || bad "2.2b"
echo "-- 2.3 target has custom rules the package lacks (rest + nonrest + report list + an extra policy file) -> all kept"
mk_target B3 custom; run B3
P3="$W/B3/acl/sidecar/policy"
[ "$(rcof B3)" = 0 ] && ok "2.3: apply rc=0" || bad "2.3: rc=$(rcof B3)"
grep -q 'GET       /local/site-report         role:Results' "$P3/rest_allowlist.conf" && ok "2.3: custom [nonrest] rule kept (original text incl. comment)" || bad "2.3: custom nonrest rule lost"
awk '/preserved from deployed policy/{p=1} p&&/^\[rest\]/{r=1} r&&/local\/rest-extra/{f=1} END{exit f?0:1}' "$P3/rest_allowlist.conf" && ok "2.3: custom [rest] rule kept under its own [rest] header" || bad "2.3: custom rest rule lost / wrong section"
grep -qx 'my-report-type' "$P3/report_allowlist.conf" && [ -f "$P3/site_extra.conf" ] && ok "2.3: report_allowlist entry + extra policy file kept" || bad "2.3: report/extra file lost"
home_ok "$P3/rest_allowlist.conf" && ok "2.3: /Home still ok" || bad "2.3: /Home"
"$PY" - "$P3/rest_allowlist.conf" <<'P' && ok "2.3: merged file parses with the sidecar's own load_policy rules (custom rules active in the right lists)" || bad "2.3: merged file does not parse as expected"
import sys, re
sec = None; rest = []; non = []
for ln in open(sys.argv[1], encoding="utf8"):
    ln = ln.split("#", 1)[0].strip()
    if not ln: continue
    if ln.startswith("["): sec = ln.strip("[]"); continue
    m, p, t = ln.split(); (rest if sec == "rest" else non).append((m, p, t))
sys.exit(0 if ("GET", "local/rest-extra", "role:Results") in rest and ("GET", "/local/site-report", "role:Results") in non and ("GET", "/Home", "all") in non else 1)
P
echo "-- 2.4 rollback restores the allowlist byte-for-byte (see also 5, 6, 7)"
bash "$W/B3/rollback-guardrails.sh" > "$W/B3.rb.log" 2>&1
same_tree "$W/B3.sidecar.pre" "$W/B3/acl/sidecar" && cmp -s "$W/B3.sidecar.pre/policy/rest_allowlist.conf" "$P3/rest_allowlist.conf" && ok "2.4: sidecar tree + rest_allowlist.conf identical to the pre-apply state (custom target)" || bad "2.4: policy differs after rollback"
bash "$W/B1/rollback-guardrails.sh" > "$W/B1.rb.log" 2>&1; cmp -s "$W/B1.sidecar.pre/policy/rest_allowlist.conf" "$W/B1/acl/sidecar/policy/rest_allowlist.conf" && ok "2.4: identical after rollback (tab-spaced target)" || bad "2.4: tabs target differs"

echo "== 3. JUDGE switch at apply time"
mk_target J1 live; run J1 JUDGE=off FAKE_JUDGE_LIVE="enabled=false active=false provider=mock"
[ "$(rcof J1)" = 0 ] && grep -q '^GUARD_LLM_JUDGE=0$' "$W/J1/.env" && [ "$(resjson J1 judge_flag)" = 0 ] && ! grep -q 'WARN judge' "$W/J1.log" && ok "3: JUDGE=off -> GUARD_LLM_JUDGE=0, no WARN" || bad "3: JUDGE=off"
mk_target J2 live; echo "GUARD_LLM_JUDGE=0" >> "$W/J2/.env"; run J2 FAKE_JUDGE_LIVE="enabled=false active=false provider=mock"
[ "$(rcof J2)" = 0 ] && [ "$(grep -c '^GUARD_LLM_JUDGE=' "$W/J2/.env")" = 1 ] && grep -q '^GUARD_LLM_JUDGE=0$' "$W/J2/.env" && ok "3: an existing GUARD_LLM_JUDGE line is not overwritten" || bad "3: existing flag overwritten"
mk_target J3 live; echo "GUARD_LLM_JUDGE=0" >> "$W/J3/.env"; cp "$W/J3/.env" "$W/J3.env.pre"; run J3 JUDGE=on
[ "$(rcof J3)" = 0 ] && grep -q '^GUARD_LLM_JUDGE=1$' "$W/J3/.env" && [ "$(grep -c '^GUARD_LLM_JUDGE=' "$W/J3/.env")" = 1 ] && ok "3: JUDGE=on overrides an existing 0 (one line)" || bad "3: JUDGE=on"
bash "$W/J3/rollback-guardrails.sh" > "$W/J3.rb.log" 2>&1; cmp -s "$W/J3.env.pre" "$W/J3/.env" && ok "3: rollback restores the overridden flag (whole .env copy identical)" || bad "3: .env after rollback differs"
mk_target J4 live; run J4 FAKE_JUDGE_LIVE="enabled=true active=false provider=azure_openai"
[ "$(rcof J4)" = 0 ] && [ -n "$(resjson J4 judge_warn)" ] && grep -q 'WARN judge enabled but NOT active with provider azure_openai' "$W/J4.log" && [ "$(resjson J4 status)" = ok ] && ok "3: provider=azure_openai but judge not active -> WARN in log + result JSON, NO rollback" || bad "3: azure WARN"
mk_target J5 live; run J5 FAKE_JUDGE_LIVE="enabled=true active=true provider=azure_openai"
[ "$(rcof J5)" = 0 ] && [ -z "$(resjson J5 judge_warn)" ] && ok "3: azure_openai + active=true -> no WARN" || bad "3: azure active"
mk_target J6 live; run J6 JUDGE=maybe; [ "$(rcof J6)" = 2 ] && [ ! -d "$W/J6/backups" ] && ok "3: JUDGE=maybe -> exit 2, nothing changed" || bad "3: bad JUDGE value"

echo "== 4. idempotent re-run"
rmdir "$W/A/.deploy.lock" 2>/dev/null; cp "$W/A/acl/sidecar/policy/rest_allowlist.conf" "$W/A.allow.1"; cp "$W/A/.env" "$W/A.env.1"; sleep 1; run A
[ "$(rcof A)" = 0 ] && ok "4: second apply rc=0" || { bad "4: rc=$(rcof A)"; tail -5 "$W/A.log"; }
cmp -s "$W/A.allow.1" "$W/A/acl/sidecar/policy/rest_allowlist.conf" && ok "4: allowlist unchanged by the second run" || bad "4: allowlist changed"
cmp -s "$W/A.env.1" "$W/A/.env" && ok "4: .env unchanged (no duplicate keys)" || bad "4: .env changed"
grep -q 'widget assets already applied' "$W/A.log" && ok "4: widget already applied" || bad "4: widget not idempotent"
[ ! -d "$W/A/.deploy.lock" ] && ok "4: lock released" || bad "4: lock left"
echo "-- 4b. re-run then rollback of the SECOND run keeps the first deployment (overlay + tools existed before)"
bash "$W/A/rollback-guardrails.sh" > "$W/A.rb2.log" 2>&1
[ -f "$W/A/compose.guardrails.yml" ] && [ -x "$W/A/judge-switch.sh" ] && grep -q '^GUARD_LLM_JUDGE=1$' "$W/A/.env" && home_ok "$W/A/acl/sidecar/policy/rest_allowlist.conf" && ok "4b: rolling back the second run restores the first deployment's overlay, tools, judge flag and allowlist" || bad "4b"

echo "== 5. health failure -> automatic rollback (allowlist / .env / sidecar restored)"
mk_target H custom; run H FAKE_LOGIN_FAIL_ONCE="$W/H.once"
[ "$(rcof H)" != 0 ] && grep -q 'automatic rollback' "$W/H.log" && grep -q 'public URL HTTP 500' "$W/H.log" && [ "$(resjson H status)" = rolled_back ] && ok "5: failure -> rolled_back (result JSON)" || bad "5: no rollback (rc=$(rcof H))"
same_tree "$W/H.sidecar.pre" "$W/H/acl/sidecar" && ok "5: sidecar tree incl. policy identical to before" || bad "5: sidecar differs"
cmp -s "$W/H.sidecar.pre/policy/rest_allowlist.conf" "$W/H/acl/sidecar/policy/rest_allowlist.conf" && ok "5: rest_allowlist.conf byte-identical" || bad "5: allowlist differs"
cmp -s "$W/H.env.pre" "$W/H/.env" && ok "5: .env byte-identical (token, judge flag and other added keys removed)" || bad "5: .env differs"
cmp -s "$W/H.bridge.pre" "$W/H/de_bridge.py" && same_tree "$W/H.nginx.pre" "$W/H/acl/nginx" && ok "5: de_bridge.py + nginx includes restored" || bad "5: bridge/nginx"
[ ! -e "$W/H/compose.guardrails.yml" ] && [ ! -e "$W/H/judge-switch.sh" ] && [ ! -e "$W/H/check_home_lang.py" ] && [ ! -e "$W/H/guard-admin.sh" ] && ok "5: overlay + host tools removed" || bad "5: leftovers"
cmp -s "$W/H.index.pre" "$W/H/fe-dist/index.html" && ok "5: widget index.html restored" || bad "5: index.html"
[ -f "$W/H/de-service/app/marker.py" ] && [ ! -e "$W/H/de-service/app/guardrails" ] && [ ! -d "$W/H/.deploy.lock" ] && ok "5: de-service restored, lock released" || bad "5: de-service/lock"

echo "== 6. check_home_lang failure -> rollback"
mk_target K live; echo deny > "$W/oe_mode"; run K
[ "$(rcof K)" != 0 ] && grep -q 'FAIL /Home?lang=zh-TW http=403 reason=not_in_allowlist' "$W/K.log" && grep -q 'live check: non-admin GET /Home' "$W/K.log" && [ "$(resjson K status)" = rolled_back ] && ok "6: live 403 not_in_allowlist -> automatic rollback" || bad "6: no rollback (rc=$(rcof K))"
same_tree "$W/K.sidecar.pre" "$W/K/acl/sidecar" && cmp -s "$W/K.env.pre" "$W/K/.env" && [ ! -e "$W/K/compose.guardrails.yml" ] && ok "6: sidecar/policy, .env, overlay restored" || bad "6: state not restored"
echo ok > "$W/oe_mode"
echo "-- 6b. login of the test account fails -> offline fallback in the gateway container (pass / BAD -> rollback / unknown -> WARN)"
mk_target K2 live; echo nologin > "$W/oe_mode"; run K2
[ "$(rcof K2)" = 0 ] && grep -q 'offline check in' "$W/K2.log" && [ "$(resjson K2 home_check)" = offline-pass ] && ok "6b: login failed -> offline check passed" || bad "6b: offline pass (rc=$(rcof K2))"
mk_target K3 live; run K3 FAKE_OFFLINE_HOME=BAD
[ "$(rcof K3)" != 0 ] && grep -q 'offline check: the gateway rules do not give non-admin users GET /Home' "$W/K3.log" && same_tree "$W/K3.sidecar.pre" "$W/K3/acl/sidecar" && ok "6b: offline BAD -> rollback" || bad "6b: offline BAD"
mk_target K4 live; run K4 FAKE_OFFLINE_HOME=
[ "$(rcof K4)" = 0 ] && [ "$(resjson K4 home_check)" = unverified ] && grep -q 'WARN GET /Home?lang= could not be verified' "$W/K4.log" && ok "6b: cannot verify live or offline -> WARN only (file check passed)" || bad "6b: unverified WARN"
mk_target K5 live; rm -f "$W/K5/secrets/acl_test_accounts.creds"; echo ok > "$W/oe_mode"; run K5 FAKE_UNIT=
[ "$(rcof K5)" = 0 ] && grep -q 'SKIP no credential line' "$W/K5.log" && [ "$(resjson K5 home_check)" = offline-pass ] && ok "6b: account/credentials missing -> offline fallback" || bad "6b: missing creds"
echo ok > "$W/oe_mode"

echo "== 7. rollback script restores file by file"
mk_target R live; run R
[ "$(rcof R)" = 0 ] && ok "7: apply rc=0" || bad "7: apply rc=$(rcof R)"
echo "LATER_KEY=added-after-apply" >> "$W/R/.env"
bash "$W/R/rollback-guardrails.sh" > "$W/R.rb.log" 2>&1; rrc=$?
[ $rrc = 0 ] && ok "7: rollback rc=0" || { bad "7: rollback rc=$rrc"; tail -5 "$W/R.rb.log"; }
same_tree "$W/R.sidecar.pre" "$W/R/acl/sidecar" && ok "7: sidecar tree incl. policy identical to the pre-apply copy" || bad "7: sidecar differs"
grep -q 'restored byte-identical' "$W/R.rb.log" && ok "7: rollback itself verified the sidecar tree" || bad "7: no self-check line"
cmp -s "$W/R.bridge.pre" "$W/R/de_bridge.py" && same_tree "$W/R.nginx.pre" "$W/R/acl/nginx" && ok "7: de_bridge.py + nginx includes restored" || bad "7: bridge/nginx"
for k in GUARD_STATUS_TOKEN GUARD_LLM_JUDGE GUARD_FAIL_MODE RATING_ENABLED GUARD_DEMO_MAX_SUSPEND_SECONDS; do grep -q "^$k=" "$W/R/.env" && bad "7: $k still in .env"; done
grep -q '^STATE=1$' "$W/R/.env" && grep -q '^OTHER=keep$' "$W/R/.env" && grep -q '^LATER_KEY=added-after-apply$' "$W/R/.env" && ok "7: keys added by the run removed; original and later-added lines kept" || bad "7: .env content"
[ ! -e "$W/R/judge-switch.sh" ] && [ ! -e "$W/R/compose.guardrails.yml" ] && cmp -s "$W/R.index.pre" "$W/R/fe-dist/index.html" && [ -f "$W/R/de-service/app/marker.py" ] && [ ! -e "$W/R/de-service/app/guardrails" ] && ok "7: judge-switch, overlay removed; index.html + de-service restored" || bad "7: leftovers"
grep -q 'compose.guardrails.yml' "$W/R/start.sh" && bad "7: start.sh still references the overlay" || ok "7: start.sh restored"
echo "-- 7b. test accounts created by this run are removed again (marker based)"
mk_target Q live; rm -f "$W/Q/secrets/acl_test_accounts.creds"; run Q FAKE_DB_OUT=""
grep -q '^acl_guard_t1=' "$W/Q/secrets/acl_test_accounts.creds" 2>/dev/null && ok "7b: credentials appended for the new account (not printed)" || bad "7b: no credential line (state: $(resjson Q test_accounts))"
grep -E "^(acl_guard_t1|acl_guard_t2)=" "$W/Q/secrets/acl_test_accounts.creds" 2>/dev/null | cut -d= -f2 | while read -r pw; do grep -qF "$pw" "$W/Q.log" && echo LEAK; done | grep -q LEAK && bad "7b: password in log" || ok "7b: generated passwords not in the log"
bash "$W/Q/rollback-guardrails.sh" > "$W/Q.rb.log" 2>&1; grep -q 'credential line for acl_guard_t1 removed' "$W/Q.rb.log" && ! grep -q '^acl_guard_t1=' "$W/Q/secrets/acl_test_accounts.creds" && ok "7b: rollback removed the credential line + account it created" || bad "7b: account rollback"

echo "== 8. DRY_RUN changes nothing"
mk_target DR custom; ( cd "$W/DR" && find . -type f | sort | xargs sha256sum ) > "$W/DR.tree.pre"
run DR DRY_RUN=1
( cd "$W/DR" && find . -type f | sort | xargs sha256sum ) > "$W/DR.tree.post"
[ "$(rcof DR)" = 0 ] && cmp -s "$W/DR.tree.pre" "$W/DR.tree.post" && [ ! -d "$W/DR/backups" ] && [ ! -d "$W/DR/.deploy.lock" ] && [ ! -e "$W/DR/logs/guardrails_result.json" ] && ok "8: DRY_RUN rc=0, every file in the target unchanged, no backup / lock / result" || bad "8: DRY_RUN modified something"
grep -q '/Home allowlist now' "$W/DR.log" && grep -q 'PLAN (v1.6.1): stage MERGES' "$W/DR.log" && grep -q 'check_home_lang.py' "$W/DR.log" && grep -q 'judge flag' "$W/DR.log" && ok "8: plan lists the allowlist merge, the Home live check, the judge flag" || bad "8: plan lines missing"
echo "-- 8b. preflight STOP cases keep everything unchanged"
mk_target D live; printf '{"status":"failed_rolled_back"}\n' > "$W/D/logs/deploy_m3m4_result.json"; run D
[ "$(rcof D)" != 0 ] && grep -q 'STOP: .*failed_rolled_back' "$W/D.log" && same_tree "$W/D.sidecar.pre" "$W/D/acl/sidecar" && [ ! -d "$W/D/backups" ] && ok "8b: failed M3/M4 result -> STOP, nothing changed" || bad "8b"

echo "== 9. multi-user login isolation (sidecar unit level: fake OE with session-fixation protection)"
( cd "$REPO" && "$PY" -m pytest tests/guardrails/test_sidecar_guard.py -q -k "many_users or no_cookie_jar or never_replays or explicit_cookie" 2>&1 | tail -3 ) > "$W/9.out"; cat "$W/9.out" | sed 's/^/    /'
grep -q ' passed' "$W/9.out" && ! grep -q 'failed' "$W/9.out" && ok "9: consecutive logins through the guard proxy never carry a previous user's JSESSIONID; Set-Cookie passes through; /session uses the explicit Cookie" || bad "9: sidecar isolation tests"
echo "-- 9b. the SAME tests against the packaged sidecar copy"
sed -E '/^[[:space:]]*# \[login-audit:begin /,/^[[:space:]]*# \[login-audit:end /d' "$REPO/deploy/access-control/sidecar/app.py" | cmp -s - "$PK/payload/sidecar/app.py" && cmp -s "$REPO/deploy/access-control/sidecar/guard_client.py" "$PK/payload/sidecar/guard_client.py" && cmp -s "$REPO/deploy/trial-full/de_bridge.py" "$PK/payload/de_bridge.py" && ok "9b: packaged sidecar app.py / guard_client.py / de_bridge.py are byte-identical to the tested sources" || bad "9b: packaged files differ from the tested sources"

echo "== 10. zh-TW locale package v3 stays intact (real snippets + chunk of the zh-TW package; importmap after <meta charset, locale block before the first module script, like the live site)"
ZHP="${ZHP:-/workspace/repos/oe-zh-tw-locale/deploy/zh-tw-locale/out/stage-v3/zh-tw-locale-pkg}"; ZCH=messages-zh_TW-cddd58243b.js
if [ ! -f "$ZHP/snippet_a.html" ] || [ ! -f "$ZHP/snippet_b.html" ] || [ ! -f "$ZHP/files/assets/$ZCH" ]; then bad "10: zh-TW package files not found under $ZHP"; else
blk_of(){ awk -v b="<!-- $2:begin -->" -v e="<!-- $2:end -->" 'index($0,b){on=1} on{print} index($0,e){on=0}' "$1"; }
inj_counts(){ for k in astai-google-login astai-hide-login-notice __DE_DISABLE_SSE__ 'localStorage.setItem("locale"' astai-branding-cleanup digital-mt-rename; do grep -c -F -- "$k" "$1"; done | tr '\n' ' '; }
refs_missing(){   # fetched files the index.html names (outside the importmap keys, which are only URL labels) + the importmap targets
  sed -e '/<!-- astai-zh-tw:begin -->/,/<!-- astai-zh-tw:end -->/d' -e '/<!-- astai-zh-tw-b:begin -->/,/<!-- astai-zh-tw-b:end -->/d' "$1/index.html" | grep -oE 'assets/[A-Za-z0-9_.-]+\.(js|css)' | sort -u | while read -r a; do [ -f "$1/$a" ] || echo "$a"; done
  blk_of "$1/index.html" astai-zh-tw | grep -oE ':"/assets/[A-Za-z0-9_.-]+\.js"' | tr -d ':"' | sed 's|^/||' | while read -r a; do [ -f "$1/$a" ] || echo "$a"; done; }
keys_cover(){     # every messages-zh-*.js the new widget bundle (Layout-lVZxEybG.js) imports for ./zh.json is a key of the importmap
  names="$(grep -o '"\./zh\.json":[^;]\{0,160\}' "$1/assets/Layout-lVZxEybG.js" | grep -o 'messages-zh-[A-Za-z0-9_-]*\.js')"; [ -n "$names" ] || return 1
  for n in $names; do blk_of "$1/index.html" astai-zh-tw | grep -qF "\"/assets/$n\":" || return 1; done; return 0; }
order_ok(){       # importmap line < first module script line and < first modulepreload line
  lm="$(grep -n 'type="importmap"' "$1" | head -1 | cut -d: -f1)"; lj="$(grep -n '<script type="module"' "$1" | head -1 | cut -d: -f1)"; lp="$(grep -n 'rel="modulepreload"' "$1" | head -1 | cut -d: -f1)"
  [ -n "$lm" ] && [ "$lm" -lt "$lj" ] && [ "$lm" -lt "$lp" ]; }
zh_install(){     # $1 target name  $2 importmap keys: both | old (only messages-zh-BdqYCq7cn.js) | extra (both + a key that equals an OLD name of rename_map.tsv)
  ti="$W/$1/fe-dist/index.html"
  case "$2" in
    both)  MAP='{"imports":{"/assets/messages-zh-BdqYCq7c.js":"/assets/'$ZCH'","/assets/messages-zh-BdqYCq7cn.js":"/assets/'$ZCH'"}}' ;;
    old)   MAP='{"imports":{"/assets/messages-zh-BdqYCq7cn.js":"/assets/'$ZCH'"}}' ;;
    extra) MAP='{"imports":{"/assets/messages-zh-BdqYCq7c.js":"/assets/'$ZCH'","/assets/messages-zh-BdqYCq7cn.js":"/assets/'$ZCH'","/assets/index-D19Hwa_R.js":"/assets/'$ZCH'","/assets/Layout-Be6x20k-n.js":"/assets/'$ZCH'"}}' ;;
  esac
  sed "s|@@IMPORTMAP@@|$MAP|" "$ZHP/snippet_a.html" > "$W/$1.snipA"; cp "$ZHP/files/assets/$ZCH" "$W/$1/fe-dist/assets/"
  awk -v fa="$W/$1.snipA" -v fb="$ZHP/snippet_b.html" '{ if (!b && index($0,"<script type=\"module\"")>0) { while ((getline l < fb)>0) print l; close(fb); b=1 } print; if (!a && index($0,"<meta charset")>0) { while ((getline l < fa)>0) print l; close(fa); a=1 } }' "$ti" > "$ti.zh" && cat "$ti.zh" > "$ti"; rm -f "$ti.zh"
  cp "$ti" "$W/$1.index.pre"; blk_of "$ti" astai-zh-tw > "$W/$1.blkA.pre"; blk_of "$ti" astai-zh-tw-b > "$W/$1.blkB.pre"; ( cd "$W/$1/fe-dist/assets" && sha256sum "$ZCH" ) > "$W/$1.chunk.pre"; inj_counts "$ti" > "$W/$1.inj.pre"; }
mk_zh(){ FEB0="$FEBASE"; FEBASE="$FEZH"; mk_target "$1" live; FEBASE="$FEB0"; zh_install "$1" "${2:-both}"; }
mk_zh Z1 both
order_ok "$W/Z1/fe-dist/index.html" && grep -q 'astai-branding-cleanup:begin' "$W/Z1/fe-dist/index.html" && grep -q 'digital-mt-rename:begin' "$W/Z1/fe-dist/index.html" && [ "$(grep -c -F '<!-- astai-zh-tw:begin -->' "$W/Z1/fe-dist/index.html")" = 1 ] && ok "10: fixture = zh-TW v3 (real snippets, importmap first) + branding-cleanup + digital-mt-rename, M3/M4 v4 policy" || bad "10: fixture"
echo "-- 10.1 apply on a site that already has zh-TW v3 (+ M3/M4 v4 + rename + branding-cleanup)"
run Z1; Z="$W/Z1/fe-dist"
[ "$(rcof Z1)" = 0 ] && ok "10.1: apply rc=0" || { bad "10.1: rc=$(rcof Z1)"; tail -8 "$W/Z1.log"; }
grep -q 'zh-TW locale package: PRESENT' "$W/Z1.log" && ok "10.1: preflight reports the zh-TW package as PRESENT" || bad "10.1: no PRESENT line"
grep -q 'widget assets: added [1-9][0-9]*, identical (skipped) [0-9]*, different content (NOT overwritten) 0' "$W/Z1.log" && ok "10.1: widget assets copied add-only (new files added, identical ones skipped, 0 conflicts)" || bad "10.1: add-only summary ($(grep 'widget assets:' "$W/Z1.log"))"
blk_of "$Z/index.html" astai-zh-tw > "$W/Z1.blkA.post"; blk_of "$Z/index.html" astai-zh-tw-b > "$W/Z1.blkB.post"
cmp -s "$W/Z1.blkA.pre" "$W/Z1.blkA.post" && cmp -s "$W/Z1.blkB.pre" "$W/Z1.blkB.post" && [ -s "$W/Z1.blkA.post" ] && [ -s "$W/Z1.blkB.post" ] && ok "10.1: both zh-TW blocks byte-identical (cmp) after apply" || bad "10.1: zh-TW block changed"
[ "$(grep -c -F '<!-- astai-zh-tw:begin -->' "$Z/index.html")$(grep -c -F '<!-- astai-zh-tw:end -->' "$Z/index.html")$(grep -c -F '<!-- astai-zh-tw-b:begin -->' "$Z/index.html")$(grep -c -F '<!-- astai-zh-tw-b:end -->' "$Z/index.html")" = 1111 ] && ok "10.1: exactly one begin/end per block" || bad "10.1: marker counts"
( cd "$Z/assets" && sha256sum -c "$W/Z1.chunk.pre" >/dev/null 2>&1 ) && ok "10.1: assets/$ZCH still there, sha256 unchanged" || bad "10.1: zh_TW chunk changed"
[ "$(inj_counts "$Z/index.html")" = "$(cat "$W/Z1.inj.pre")" ] && ok "10.1: existing injections unchanged (google-login / hide-notice / SSE / locale=en / branding-cleanup / digital-mt-rename counts: $(inj_counts "$Z/index.html"))" || bad "10.1: injection counts $(inj_counts "$Z/index.html") vs $(cat "$W/Z1.inj.pre")"
[ -z "$(refs_missing "$Z")" ] && ok "10.1: every file index.html fetches (and every importmap target) exists" || bad "10.1: missing: $(refs_missing "$Z")"
keys_cover "$Z" && ok "10.1: importmap keys cover the zh chunks the new widget bundle imports" || bad "10.1: importmap keys do not cover the new bundle"
order_ok "$Z/index.html" && ok "10.1: importmap still before the first module script and modulepreload" || bad "10.1: importmap order"
grep -q 'Layout-lVZxEybG.js' "$Z/index.html" && ! grep -q 'Layout-Be6x20k-n.js' "$Z/index.html" && ok "10.1: rename applied (new widget file names referenced outside the blocks)" || bad "10.1: rename not applied"
grep -q 'zh-TW locale preserved' "$W/Z1.log" && [ "$(resjson Z1 zh_tw)" = preserved ] && [ -z "$(resjson Z1 zh_tw_warn)" ] && [ "$(resjson Z1 status)" = ok ] && ok "10.1: zh-TW locale preserved (log line + result JSON zh_tw=preserved, no warn)" || bad "10.1: zh-TW verdict ($(cut -c1-400 "$W/Z1/logs/guardrails_result.json"))"
echo "-- 10.2 rollback of that deployment"
bash "$W/Z1/rollback-guardrails.sh" > "$W/Z1.rb.log" 2>&1; rrc=$?
[ $rrc = 0 ] && ok "10.2: rollback rc=0" || { bad "10.2: rollback rc=$rrc"; tail -4 "$W/Z1.rb.log"; }
blk_of "$Z/index.html" astai-zh-tw > "$W/Z1.blkA.rb"; blk_of "$Z/index.html" astai-zh-tw-b > "$W/Z1.blkB.rb"
cmp -s "$W/Z1.blkA.pre" "$W/Z1.blkA.rb" && cmp -s "$W/Z1.blkB.pre" "$W/Z1.blkB.rb" && ( cd "$Z/assets" && sha256sum -c "$W/Z1.chunk.pre" >/dev/null 2>&1 ) && ok "10.2: zh-TW blocks byte-identical and zh_TW chunk (same sha256) still there after rollback" || bad "10.2: zh-TW lost by rollback"
grep -q 'zh-TW locale preserved after rollback' "$W/Z1.rb.log" && ok "10.2: rollback printed its own zh-TW verification" || bad "10.2: no zh-TW line in the rollback log"
cmp -s "$W/Z1.index.pre" "$Z/index.html" && ok "10.2: index.html byte-identical to the pre-apply file (only the package's file-name substitutions reversed)" || bad "10.2: index.html differs from pre-apply"
same_tree "$W/Z1.sidecar.pre" "$W/Z1/acl/sidecar" && cmp -s "$W/Z1.env.pre" "$W/Z1/.env" && [ ! -e "$W/Z1/compose.guardrails.yml" ] && [ ! -e "$W/Z1/judge-switch.sh" ] && [ -f "$W/Z1/de-service/app/marker.py" ] && ok "10.2: other rollback checks hold (sidecar+policy, .env, overlay, tools, de-service)" || bad "10.2: other rollback state"
echo "-- 10.3 the widget step damages the zh-TW package -> detected, automatic rollback, back to byte-identical (fake cp as the test hook)"
mkdir -p "$W/binx"; cat > "$W/binx/cp" <<'C'
#!/bin/sh
/bin/cp "$@"; rc=$?
if [ -n "${FAKE_CP_CORRUPT:-}" ] && [ ! -e "$FAKE_CP_FLAG" ]; then
  for a in "$@"; do last="$a"; done
  case "$last" in */fe-dist/assets/*)
    : > "$FAKE_CP_FLAG"; ix="${last%%/fe-dist/*}/fe-dist/index.html"
    case "$FAKE_CP_CORRUPT" in
      blockB) sed 's/Storage.prototype.setItem = function/Storage.prototype.setItem = function \/*tampered*\//' "$ix" > "$ix.t" && cat "$ix.t" > "$ix"; rm -f "$ix.t" ;;
      endmark) sed 's/<!-- astai-zh-tw:end -->//' "$ix" > "$ix.t" && cat "$ix.t" > "$ix"; rm -f "$ix.t" ;;
      dupA) { cat "$ix"; echo '<!-- astai-zh-tw:begin -->x<!-- astai-zh-tw:end -->'; } > "$ix.t" && cat "$ix.t" > "$ix"; rm -f "$ix.t" ;;
      chunk) echo "// tampered" >> "${last%%/fe-dist/*}/fe-dist/assets/messages-zh_TW-cddd58243b.js" ;;
      order) { grep -v 'type="importmap"' "$ix"; } > "$ix.t" && cat "$ix.t" > "$ix"; rm -f "$ix.t" ;;
    esac ;;
  esac
fi
exit $rc
C
chmod +x "$W/binx/cp"
for v in blockB endmark dupA order; do
  mk_zh "ZN_$v" both; run "ZN_$v" PATH="$W/binx:$W/bin:$PATH" FAKE_CP_CORRUPT=$v FAKE_CP_FLAG="$W/ZN_$v.flag"
  [ "$(rcof ZN_$v)" != 0 ] && grep -q 'zh-TW locale package damaged by the widget step' "$W/ZN_$v.log" && [ "$(resjson ZN_$v status)" = rolled_back ] && ok "10.3[$v]: damage detected -> automatic rollback (rolled_back)" || { bad "10.3[$v]: not rolled back (rc=$(rcof ZN_$v))"; tail -4 "$W/ZN_$v.log"; }
  cmp -s "$W/ZN_$v.index.pre" "$W/ZN_$v/fe-dist/index.html" && same_tree "$W/ZN_$v.sidecar.pre" "$W/ZN_$v/acl/sidecar" && cmp -s "$W/ZN_$v.env.pre" "$W/ZN_$v/.env" && cmp -s "$W/ZN_$v.bridge.pre" "$W/ZN_$v/de_bridge.py" && ok "10.3[$v]: index.html (zh-TW blocks included), sidecar, .env, bridge byte-identical to before the apply" || bad "10.3[$v]: state after rollback differs"
done
mk_zh ZN_chunk both; run ZN_chunk PATH="$W/binx:$W/bin:$PATH" FAKE_CP_CORRUPT=chunk FAKE_CP_FLAG="$W/ZN_chunk.flag"
[ "$(rcof ZN_chunk)" != 0 ] && grep -q 'chunk messages-zh_TW-cddd58243b.js sha256 changed' "$W/ZN_chunk.log" && [ "$(resjson ZN_chunk status)" = rolled_back ] && grep -q 'WARN zh-TW locale package differs after rollback' "$W/ZN_chunk.log" && ok "10.3[chunk]: a changed zh_TW chunk is detected -> rollback; the rollback itself warns that the chunk (not ours) cannot be restored" || bad "10.3[chunk]"
cmp -s "$W/ZN_chunk.index.pre" "$W/ZN_chunk/fe-dist/index.html" && ok "10.3[chunk]: index.html byte-identical after rollback" || bad "10.3[chunk]: index.html"
echo "-- 10.3b the check functions on their own (zhtw_lib.sh sourced; detects each kind of damage)"
( . "$PK/zhtw_lib.sh"; U="$W/unit"; rm -rf "$U"; mkdir -p "$U"; ufail=0
  fresh(){ rm -rf "$U/fe"; mkdir -p "$U/fe"; cp -R "$W/Z1.fe.unit/." "$U/fe/"; }
  mkdir -p "$W/Z1.fe.unit/assets"; cp "$W/Z1.index.pre" "$W/Z1.fe.unit/index.html"; cp "$ZHP/files/assets/$ZCH" "$W/Z1.fe.unit/assets/"
  fresh; zh_snapshot "$U/fe" "$U/snap"; zh_verify "$U/fe" "$U/snap" && [ "$ZH_STATE" = preserved-warn ] || [ "$ZH_STATE" = preserved ] || { echo "   unit: clean state not accepted ($ZH_STATE $ZH_ERR)"; ufail=1; }
  chk(){ desc="$1"; shift; fresh; zh_snapshot "$U/fe" "$U/snap"; "$@"; if zh_verify "$U/fe" "$U/snap"; then echo "   unit: NOT detected: $desc"; ufail=1; else case "$ZH_ERR" in *"$EXPECT"*) ;; *) echo "   unit: $desc detected with unexpected reason: $ZH_ERR"; ufail=1;; esac; fi; }
  mut_text(){ sed 's/Storage.prototype.setItem = function/Storage.prototype.setItem = function \/**\//' "$U/fe/index.html" > "$U/t" && cat "$U/t" > "$U/fe/index.html"; }
  mut_dup(){ echo '<!-- astai-zh-tw-b:begin -->x<!-- astai-zh-tw-b:end -->' >> "$U/fe/index.html"; }
  mut_noend(){ sed 's/<!-- astai-zh-tw-b:end -->//' "$U/fe/index.html" > "$U/t" && cat "$U/t" > "$U/fe/index.html"; }
  mut_gone(){ rm -f "$U/fe/assets/$ZCH"; }
  mut_sha(){ echo x >> "$U/fe/assets/$ZCH"; }
  mut_order(){ grep -v 'type="importmap"' "$U/fe/index.html" > "$U/t" && cat "$U/t" > "$U/fe/index.html"; }
  mut_rename_in_block(){ zh_subst "messages-zh-BdqYCq7c.js" "messages-zh-NEW.js" "$U/fe/index.html" > "$U/t" && cat "$U/t" > "$U/fe/index.html"; }
  EXPECT="text changed"; chk "block text changed" mut_text
  EXPECT="count changed"; chk "duplicate block" mut_dup
  EXPECT="count changed"; chk "end marker removed" mut_noend
  EXPECT="is gone"; chk "chunk deleted" mut_gone
  EXPECT="sha256 changed"; chk "chunk modified" mut_sha
  EXPECT="importmap"; chk "importmap removed" mut_order
  # protection of the substitution helper: a rename whose OLD name sits inside the block must not touch the block
  fresh; zh_snapshot "$U/fe" "$U/snap"; mut_rename_in_block; zh_verify "$U/fe" "$U/snap" || { echo "   unit: zh_subst altered a protected block ($ZH_ERR)"; ufail=1; }
  # no zh-TW package at all
  rm -rf "$U/fe2"; mkdir -p "$U/fe2/assets"; sed -e '/astai-zh-tw:begin/,/astai-zh-tw:end/d' -e '/astai-zh-tw-b:begin/,/astai-zh-tw-b:end/d' "$W/Z1.index.pre" > "$U/fe2/index.html"; zh_snapshot "$U/fe2" "$U/snap2"; zh_verify "$U/fe2" "$U/snap2" && [ "$ZH_STATE" = not-present ] || { echo "   unit: absent package not reported as not-present ($ZH_STATE)"; ufail=1; }
  exit $ufail ) > "$W/10.3b.out" 2>&1 && ok "10.3b: zh_verify detects altered block text / duplicate block / missing end marker / deleted chunk / modified chunk / importmap removed; zh_subst leaves a block alone even when a rename 'old' name is inside it; absent package = not-present" || { bad "10.3b: check function unit tests"; cat "$W/10.3b.out"; }
echo "-- 10.3c a rename_map OLD name inside the zh-TW importmap (extra keys index-D19Hwa_R.js / Layout-Be6x20k-n.js) is NOT substituted"
mk_zh ZX extra; run ZX; Zx="$W/ZX/fe-dist"
blk_of "$Zx/index.html" astai-zh-tw > "$W/ZX.blkA.post"
[ "$(rcof ZX)" = 0 ] && cmp -s "$W/ZX.blkA.pre" "$W/ZX.blkA.post" && grep -q '"/assets/index-D19Hwa_R.js"' "$W/ZX.blkA.post" && grep -q 'Layout-lVZxEybG.js' "$Zx/index.html" && ! sed -e '/astai-zh-tw:begin/,/astai-zh-tw:end/d' "$Zx/index.html" | grep -q 'Layout-Be6x20k-n.js' && [ -z "$(refs_missing "$Zx")" ] && [ "$(resjson ZX zh_tw)" = preserved ] && ok "10.3c: old names inside the block kept verbatim, same names outside the block renamed, no false 'missing asset' from importmap keys" || { bad "10.3c: rc=$(rcof ZX)"; grep -E 'FAILED|STOP|references|legacy' "$W/ZX.log" | head -5; }
bash "$W/ZX/rollback-guardrails.sh" > "$W/ZX.rb.log" 2>&1; cmp -s "$W/ZX.index.pre" "$Zx/index.html" && ok "10.3c: rollback also leaves the block alone (index.html byte-identical to the pre-apply file)" || bad "10.3c: rollback altered the block / index"
echo "-- 10.4 importmap lacks a key the new widget bundle imports (only the older ...BdqYCq7cn.js is mapped) -> WARN, apply succeeds, recorded in the result JSON"
mk_zh Z4 old; run Z4; Z4d="$W/Z4/fe-dist"
blk_of "$Z4d/index.html" astai-zh-tw > "$W/Z4.blkA.post"
[ "$(rcof Z4)" = 0 ] && [ "$(resjson Z4 status)" = ok ] && ok "10.4: apply rc=0, status ok (no rollback)" || { bad "10.4: rc=$(rcof Z4)"; tail -5 "$W/Z4.log"; }
grep -q 'WARN zh-TW: .*importmap has no key for: messages-zh-BdqYCq7c.js' "$W/Z4.log" && grep -q 'run apply_zh_tw.sh' "$W/Z4.log" && ok "10.4: explicit WARN names the missing key and tells the operator to re-run apply_zh_tw.sh" || bad "10.4: WARN text"
[ "$(resjson Z4 zh_tw)" = preserved-warn ] && [ "$(resjson Z4 zh_tw_missing_importmap_keys)" = messages-zh-BdqYCq7c.js ] && ok "10.4: result JSON zh_tw=preserved-warn, zh_tw_missing_importmap_keys=messages-zh-BdqYCq7c.js" || bad "10.4: result JSON ($(cut -c1-500 "$W/Z4/logs/guardrails_result.json"))"
cmp -s "$W/Z4.blkA.pre" "$W/Z4.blkA.post" && ok "10.4: the package did not 'fix' (modify) the importmap" || bad "10.4: importmap modified"
echo "-- 10.5 site without the zh-TW package -> normal pass"
FEB0="$FEBASE"; FEBASE="$FEZH"; mk_target Z5 live; FEBASE="$FEB0"; run Z5
[ "$(rcof Z5)" = 0 ] && grep -q 'zh-TW locale package: not present' "$W/Z5.log" && [ "$(resjson Z5 zh_tw)" = not-present ] && [ "$(resjson Z5 status)" = ok ] && ! grep -q 'WARN zh-TW' "$W/Z5.log" && ok "10.5: no zh-TW package -> rc=0, log 'zh-TW locale package: not present', result zh_tw=not-present, no WARN" || { bad "10.5: rc=$(rcof Z5)"; tail -5 "$W/Z5.log"; }
echo "-- 10.6 add-only widget assets (same name + same content skipped; same name + different content = WARN, not overwritten)"
mk_zh Z6 both; echo "different content that must survive" > "$W/Z6/fe-dist/assets/Layout-lVZxEybG.js"; cp "$PK/payload/frontend/files/assets/AnalyzersPage-DJn4H8_V.js" "$W/Z6/fe-dist/assets/"; cp "$W/Z6/fe-dist/assets/Layout-lVZxEybG.js" "$W/Z6.layout.pre"
run Z6
[ "$(rcof Z6)" = 0 ] && cmp -s "$W/Z6.layout.pre" "$W/Z6/fe-dist/assets/Layout-lVZxEybG.js" && grep -q 'WARN .*Layout-lVZxEybG.js exists with DIFFERENT content: left as is' "$W/Z6.log" && grep -q 'identical (skipped) [1-9][0-9]*, different content (NOT overwritten) 1' "$W/Z6.log" && [ "$(resjson Z6 fe_asset_conflicts)" = Layout-lVZxEybG.js ] && ok "10.6: different-content asset kept + WARN + result JSON fe_asset_conflicts; identical asset skipped" || { bad "10.6: rc=$(rcof Z6)"; grep -E 'widget assets|WARN' "$W/Z6.log" | head -5; }
echo "-- 10.7 DRY_RUN plan lists the zh-TW check and changes nothing"
mk_zh ZD both; ( cd "$W/ZD" && find . -type f | sort | xargs sha256sum ) > "$W/ZD.tree.pre"; run ZD DRY_RUN=1; ( cd "$W/ZD" && find . -type f | sort | xargs sha256sum ) > "$W/ZD.tree.post"
[ "$(rcof ZD)" = 0 ] && cmp -s "$W/ZD.tree.pre" "$W/ZD.tree.post" && grep -q 'PLAN (v1.6.1, zh-TW coexistence)' "$W/ZD.log" && grep -q 'astai-zh-tw:begin' "$W/ZD.log" && grep -q 'zh-TW locale package: PRESENT' "$W/ZD.log" && ok "10.7: DRY_RUN lists the zh-TW preserve/verify plan + current state, nothing modified" || bad "10.7: DRY_RUN"
mk_target ZE live; run ZE DRY_RUN=1; grep -q 'zh-TW locale package: not present' "$W/ZE.log" && [ "$(rcof ZE)" = 0 ] && ok "10.7: DRY_RUN without zh-TW package: 'not present', rc=0" || bad "10.7: DRY_RUN absent"
fi

echo "== 11. v1.6.2: the DE program that enters the service contains the 'named entity not found' fix"
EC="$PK/payload/digital-employee-app/app/analytics/entity_check.py"
[ -s "$EC" ] && grep -q 'def extract_entities' "$EC" && grep -q '_entity_not_found' "$PK/payload/digital-employee-app/app/api/orchestrator.py" && grep -q 'def entity_exists' "$PK/payload/digital-employee-app/app/analytics/templates.py" && ok "11: payload carries entity_check.py + orchestrator hook + AnalyticsEngine.entity_exists" || bad "11: payload lacks the fix"
mk_target N live; run N
[ "$(rcof N)" = 0 ] && cmp -s "$EC" "$W/N/de-service/app/analytics/entity_check.py" && grep -q '_entity_not_found' "$W/N/de-service/app/api/orchestrator.py" && grep -q 'def entity_exists' "$W/N/de-service/app/analytics/templates.py" && ok "11: after apply the DE program (de-service/app) contains the fix files (identical to payload)" || bad "11: applied DE tree lacks the fix (rc=$(rcof N))"
( cd "$W/N/de-service/app" && grep -q '^from app.analytics.entity_check import' api/orchestrator.py && "$PY" -I -c "import ast,sys;[ast.parse(open(f).read()) for f in ('analytics/entity_check.py','analytics/templates.py','api/orchestrator.py')]" ) && ok "11: applied DE files parse (python ast)" || bad "11: applied DE files do not parse"
mk_target NR custom; run NR FAKE_LOGIN_FAIL_ONCE="$W/NR.once"
[ "$(resjson NR status)" = rolled_back ] && [ ! -e "$W/NR/de-service/app/analytics/entity_check.py" ] && [ -f "$W/NR/de-service/app/marker.py" ] && ok "11: failed apply -> rollback removes the fix files, previous DE tree restored" || bad "11: rollback did not restore the DE tree"
mk_target ND live; run ND DRY_RUN=1
[ "$(rcof ND)" = 0 ] && grep -q 'PLAN (v1.6.2)' "$W/ND.log" && grep -q 'entity_check.py' "$W/ND.log" && [ ! -e "$W/ND/de-service/app/analytics/entity_check.py" ] && ok "11: DRY_RUN lists the v1.6.2 DE change and writes nothing" || bad "11: DRY_RUN"

echo "RESULT pass=$PASS fails=$FAIL"; [ $FAIL = 0 ]
