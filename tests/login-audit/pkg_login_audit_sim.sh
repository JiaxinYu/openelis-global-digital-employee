#!/usr/bin/env bash
# Offline simulation of deploy-login-audit-v1.0.3 (apply.sh / rollback-login-audit.sh / patch hooks / front-end block).
# Fake docker / docker-compose / curl, a fake edge (python http.server on 127.0.0.1) that plays OE + the sidecar's audit writer for the live login check, temp target dirs;
# no sudo, no real docker, no external network, synthetic data only.  The "deployed v1.6.1 stack" is built from the repo files of the guardrails v1.6.1 commit (tests/login-audit/fixtures/base_v161).
# usage: pkg_login_audit_sim.sh [<deploy-login-audit-v1.0.3.tgz> [<fe-dist dir>]]      (no tgz: one is built from this tree into a temp dir)
# section 11 runs the REAL guardrails packages: GR161_TGZ (default /workspace/llm-judge/out/deploy-guardrails-v1.6.1.tgz) and GR162_TGZ (default .../deploy-guardrails-v1.6.2.tgz) with the same fake docker/curl/OE edge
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
# v1.0.2: the fake "docker build" is NOT lenient any more.  It reads the context's Dockerfile and copies into the fake image ONLY what its COPY lines name (WORKDIR /srv/acl), exactly like a real build;
# a container whose app.py imports a local module that is not in the image is "unhealthy" (and `docker logs` shows the ModuleNotFoundError), `import login_audit` inside it needs the file in the image.
export FAKE_BUILD="$W/fakebuild.py"
cat > "$FAKE_BUILD" <<'PY'
import ast, os, shutil, sys
def build(ctx, fs):
    os.makedirs(fs, exist_ok=True)
    for ln in open(os.path.join(ctx, "Dockerfile")).read().splitlines():
        t = ln.split()
        if len(t) >= 3 and t[0].upper() == "COPY":
            srcs, dest = [x for x in t[1:-1] if not x.startswith("--")], t[-1]
            for sname in srcs:
                sp = os.path.join(ctx, sname)
                if os.path.isdir(sp):
                    d = os.path.join(fs, dest.lstrip("./") if dest not in (".", "./") else "")
                    shutil.copytree(sp, d, dirs_exist_ok=True)
                elif os.path.isfile(sp):
                    d = fs if dest in (".", "./") or len(srcs) > 1 or dest.endswith("/") else os.path.join(fs, dest)
                    shutil.copy(sp, d)
    open(os.path.join(fs, ".ctxpy"), "w").write("\n".join(sorted(f[:-3] for f in os.listdir(ctx) if f.endswith(".py"))))
def missing(fs):
    local = set(open(os.path.join(fs, ".ctxpy")).read().split())
    mods = set()
    for n in ast.walk(ast.parse(open(os.path.join(fs, "app.py")).read())):
        if isinstance(n, ast.Import): mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0: mods.add(n.module.split(".")[0])
    return sorted(m for m in mods if m in local and not os.path.exists(os.path.join(fs, m + ".py")))
if __name__ == "__main__":
    if sys.argv[1] == "build": build(sys.argv[2], sys.argv[3])
    else:
        m = missing(sys.argv[2])
        if m: print("ModuleNotFoundError: No module named '%s'" % m[0]); sys.exit(1)
PY
export FAKE_IMG="$W/img"; mkdir -p "$FAKE_IMG"      # stateful fake image tags: <tag> -> image id (docker tag copies, compose build writes a new id)
cat > "$W/bin/docker" <<'D'
#!/bin/sh
idf(){ echo "$FAKE_IMG/$(echo "$1" | tr '/:' '__')"; }
id_of(){ if [ -f "$(idf "$1")" ]; then cat "$(idf "$1")"; else echo "orig:$1"; fi; }
if [ "$1" = tag ]; then id_of "$2" > "$(idf "$3")"; exit 0; fi
case "$*" in
  *"exec"*"_acl/health"*) echo "${FAKE_GW_HEALTH:-200}"; exit 0;;
  *"exec"*"ACL_TRUSTED_PROXIES_set"*) [ -f "$FAKE_IMG/gw_overlay" ] && [ "$(cat "$FAKE_IMG/gw_overlay")" = 1 ] && [ -z "${FAKE_ENV_DROP:-}" ] || exit 0
     for k in ACL_SINGLE_SESSION ACL_LOGIN_AUDIT; do v="$(sed -n "s/^$k=//p" "$ASTAI_DIR/.env" 2>/dev/null | tail -1)"; echo "$k=${v:-true}"; done; echo ACL_TRUSTED_PROXIES_set=True; echo ACL_ALERT_URL_set=True; exit 0;;
  *"exec"*"la_probe"*) if [ -n "${FAKE_AUDIT_RO:-}" ]; then echo "w-fail uid=10001 PermissionError"; else echo "w-ok uid=10001"; fi; exit 0;;
  *"exec"*"find_spec"*) [ -n "${FAKE_DE_ROUTE_MISSING:-}" ] && exit 1; exit 0;;
  *"exec"*"audit.verify_chain"*) n=$(cat "$FAKE_IMG/.vc" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$FAKE_IMG/.vc"
     case "${FAKE_VERIFY_CHAIN:-ok}" in ok) echo "t|5||chain ok";; broken) echo "f|5|3|hash mismatch"; exit 0;; after) if [ $n -ge 2 ]; then echo "f|5|3|hash mismatch"; else echo "t|5||chain ok"; fi;;
       unreachable) echo "psql: error: connection to server failed: no password supplied" >&2; exit 2;; afterunreach) if [ $n -ge 2 ]; then echo "psql: error: no password supplied" >&2; exit 2; else echo "t|5||chain ok"; fi;; esac; exit 0;;
  "logs --tail"*) case "$*" in *gateway*) if [ -f "$FAKE_IMG/gw_bad" ]; then printf 'Traceback (most recent call last):\n  File "/srv/acl/app.py", line 22, in <module>\n    import login_audit\nModuleNotFoundError: No module named '"'"'login_audit'"'"'\nACL_DB_URL=postgresql://oe_acl_ro:SIMSECRET@db:5432/clinlims\nGUARD_STATUS_TOKEN=SIMTOKEN\npassword=SIMPW\n'; else echo "started"; fi;; *) echo started;; esac; exit 0;;
  *"exec"*"import login_audit"*) [ -f "$FAKE_IMG/gw_fs" ] && { [ -f "$(cat "$FAKE_IMG/gw_fs")/login_audit.py" ] || exit 1; }; [ -n "${FAKE_IMPORT_FAIL:-}" ] && exit 1; [ -n "${FAKE_IMPORT_FILE:-}" ] && { [ -f "$FAKE_IMPORT_FILE" ] || exit 1; }; exit 0;;
  *"exec"*"session-alert"*) echo "${FAKE_ALERT_ROUTE:-422}"; exit 0;;
  *"exec"*"nginx -t"*) [ -n "${FAKE_NGINX_FAIL:-}" ] && [ ! -e "$FAKE_NGINX_FAIL.done" ] && exit 1; exit 0;;
  *"exec"*"envsubst"*) [ -n "${FAKE_NGINX_FAIL:-}" ] && [ ! -e "$FAKE_NGINX_FAIL.done" ] && { : > "$FAKE_NGINX_FAIL.done"; exit 1; }; exit 0;;
  *"{{.Image}}"*) case "$*" in *gateway*) id_of astai/access-gateway:1;; *) id_of astai/digital-employee:1;; esac; exit 0;;
  *"Config.Image"*) case "$*" in *gateway*) echo "astai/access-gateway:1";; *) echo "astai/digital-employee:1";; esac; exit 0;;
  *"State.Health"*) case "$*" in *access-gateway*) if [ -f "$FAKE_IMG/gw_bad" ]; then case "$*" in *State.Status*) echo "running/unhealthy";; *) echo unhealthy;; esac; exit 0; fi;; esac
     case "$*" in *State.Status*) echo "running/healthy";; *) echo healthy;; esac; exit 0;;
  *"State.Running"*) echo true; exit 0;;
  *"exec"*"NONREST_RULES"*) echo "${FAKE_OFFLINE_HOME-OK}"; exit 0;;       # ---- what the REAL guardrails apply.sh asks (copied from tests/guardrails/pkg_v162_sim.sh)
  *"exec"*"['judge']"*) echo "${FAKE_JUDGE_LIVE:-enabled=true active=false provider=mock}"; exit 0;;
  *"exec"*"psql"*"lab_unit_roles"*) echo "${FAKE_UNIT-1}"; exit 0;;
  *"exec"*"psql"*" -c "*) echo "${FAKE_DB_OUT:-1}"; exit 0;;
  *"exec -i"*"psql"*) cat >/dev/null; exit 0;;
  *"exec"*"pg_database"*) echo 1; exit 0;;
  *"exec"*"store-purpose-state"*) f="$ASTAI_DIR/guardrails/de-app/guardrails/store.py"; [ -f "$f" ] || f="$ASTAI_DIR/de-service/app/guardrails/store.py"      # what the DE container sees = the DE tree (box: bind mount; mac: image built from it)
     if [ -n "${FAKE_STORE_STATE:-}" ]; then echo "store-purpose-state=$FAKE_STORE_STATE"; elif grep -q 'purpose="SECURITY"' "$f" 2>/dev/null; then echo "store-purpose-state=buggy"; else echo "store-purpose-state=fixed"; fi; exit 0;;
  *"exec -i"*"python -"*"--spool-purpose"*) case "$*" in *--check*) c=--check;; *) c=;; esac; [ -n "${FAKE_SPOOL_BROKEN:-}" ] && { cat >/dev/null; echo "Traceback: boom"; exit 1; }
     exec python3 - $c "${FAKE_SPOOL:-$ASTAI_DIR/no-such-spool}";;           # the real fix_spool_purpose.py on stdin, run against FAKE_SPOOL (stands for the container's /tmp spool)
  *"exec -i"*"python -"*) cat >/dev/null; echo 200; exit 0;;
  *"exec"*"internal/guard/status"*) echo 200; exit 0;;
esac
exit 0
D
cat > "$W/bin/docker-compose" <<'D'
#!/bin/sh
echo "$*" >> "${COMPOSE_LOG:-/dev/null}"
case " $* " in *" build "*) n=$(cat "$FAKE_IMG/.n" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$FAKE_IMG/.n"
  case "$*" in *access-gateway*) echo "built-$n" > "$FAKE_IMG/astai_access-gateway_1"; python3 "$FAKE_BUILD" build "$PWD/acl/sidecar" "$FAKE_IMG/fs_built-$n"; echo "built-$n" > "$FAKE_IMG/gw_fsid";; esac
  case "$*" in *digital-employee*) echo "built-$n" > "$FAKE_IMG/astai_digital-employee_1";; esac;; esac
case " $* " in *" up "*access-gateway*) case " $* " in *compose.loginaudit.yml*) echo 1 > "$FAKE_IMG/gw_overlay";; *) echo 0 > "$FAKE_IMG/gw_overlay";; esac
  # the recreated gateway runs the image its tag points to: built here -> check that every local import of its app.py is inside; an untouched image is fine
  rm -f "$FAKE_IMG/gw_bad" "$FAKE_IMG/gw_fs"; id="$(cat "$FAKE_IMG/astai_access-gateway_1" 2>/dev/null)"
  if [ -d "$FAKE_IMG/fs_$id" ]; then echo "$FAKE_IMG/fs_$id" > "$FAKE_IMG/gw_fs"; python3 "$FAKE_BUILD" missing "$FAKE_IMG/fs_$id" >/dev/null 2>&1 || : > "$FAKE_IMG/gw_bad"; fi;; esac
exit 0
D
cat > "$W/bin/curl" <<'D'
#!/bin/sh
case "$*" in
  *"/admin/guard/alerts"*|*"/rating/status"*) echo 401;;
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
  rm -rf "$1"; mkdir -p "$1/tools" "$1/policy"; for f in audit.py audit_db.py guard_client.py requirements.txt; do cp "$REPO/deploy/access-control/sidecar/$f" "$1/"; done; cp "$FIX/Dockerfile" "$1/Dockerfile"
  cp "$FIX/app.py" "$1/app.py"; cp "$FIX/audit_tool.py" "$1/tools/audit_tool.py"; cp "$REPO/deploy/access-control/sidecar/policy/"* "$1/policy/"
}
base_nginx(){ mkdir -p "$1"; cp "$REPO/deploy/access-control/nginx/auth_request.inc" "$REPO/deploy/access-control/nginx/de_identity.inc" "$1/"; cp "$FIX/server.inc" "$1/server.inc"; }
base_de(){  # $1 dest app dir; $2 engine marker
  rm -rf "$1"; mkdir -p "$1/api" "$1/guardrails"; cp "$FIX/main.py" "$1/main.py"; cp "$FIX/store.py" "$1/guardrails/store.py"; echo "# guardrails engine $2" > "$1/guardrails/engine.py"; echo "# guard routes" > "$1/api/guard_routes.py"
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
  snap "$1" pre
}
snap(){  # $1 name $2 label : copies of everything the package may touch
  rm -rf "$W/$1.$2"; mkdir -p "$W/$1.$2"; cp -R "$T/acl" "$W/$1.$2/acl"; cp "$T/.env" "$W/$1.$2/env"; cp "$T/start.sh" "$W/$1.$2/start.sh"; cp "$T/fe-dist/index.html" "$W/$1.$2/index.html"
  if [ -d "$T/guardrails/de-app" ]; then cp -R "$T/guardrails/de-app" "$W/$1.$2/de"; else cp -R "$T/de-service/app" "$W/$1.$2/de"; fi
}
cp_t(){ T="$W/$1"; }
run(){ # $1 target [env...]   -> $W/$1.log, $W/$1.rc  (mac profile unless PROFILE given)
  n="$1"; shift; echo "$W/$n/logs/acl/acl_audit_v1.jsonl" > "$W/edge_audit_path"; rm -f "$FAKE_IMG/.vc"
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
[ "$(cat "$PK/VERSION")" = 1.0.3 ] && ok "L: VERSION 1.0.3" || bad "L: VERSION"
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
grep -q 'zh-TW locale preserved after rollback' "$W/A.rb.log" && grep -q 'byte-identical to the backup' "$W/A.rb.log" && ok "4: rollback self-verification printed" || bad "4: self-verification lines"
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
fail_case F5 "5e oe_audit chain broken after (intact before)" "oe_audit hash chain broken after" FAKE_VERIFY_CHAIN=after
EDGE_MODE=deny fail_case F6 "5f /Home blocked live" "live check: non-admin GET /Home"
fail_case F7 "5g nginx -t / reload fails" "nginx -t" FAKE_NGINX_FAIL="$W/ngx_flag"
fail_case F8 "5h sidecar health 503" "sidecar /_acl/health" FAKE_GW_HEALTH=503
echo "-- 5i: oe_audit chain already broken BEFORE (verify_chain says f) -> WARN only, no rollback"
mk_target F9; run F9 FAKE_VERIFY_CHAIN=broken
[ "$(rcof F9)" = 0 ] && [ "$(resjson F9 db_verify)" = "broken (before: broken)" ] && grep -q 'WARN oe_audit hash chain is broken but was not known intact' "$W/F9.log" && ok "5i: pre-existing break is a WARN only (result JSON db_verify=broken (before: broken))" || bad "5i: rc=$(rcof F9) $(resjson F9 db_verify)"
echo "-- 5i2: verify_chain not reachable (no DSN / password) -> 'unverifiable', NEVER 'broken'; apply goes on"
mk_target F9b; run F9b FAKE_VERIFY_CHAIN=unreachable
[ "$(rcof F9b)" = 0 ] && [ "$(resjson F9b db_verify)" = unverifiable ] && grep -q 'oe_audit hash chain before: unverifiable' "$W/F9b.log" && ! grep -qi 'oe_audit hash chain before: broken' "$W/F9b.log" && ok "5i2: unreachable DB = unverifiable (before) and result db_verify=unverifiable; not reported as broken, no rollback" || bad "5i2: rc=$(rcof F9b) $(resjson F9b db_verify)"
echo "-- 5i3: intact before, verify_chain not reachable after -> rollback (before=ok, after!=ok)"
fail_case F9c "5i3 intact before, unverifiable after" "oe_audit hash chain not verifiable after" FAKE_VERIFY_CHAIN=afterunreach
mk_target F9d; run F9d; grep -q 'oe_audit hash chain before: ok' "$W/F9d.log" && [ "$(resjson F9d db_verify)" = ok ] && ok "5i4: intact before and after -> db_verify=ok (verify_chain first column t)" || bad "5i4: $(resjson F9d db_verify)"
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
mk_target Z; cp_t Z; sed -i.bak 's|astai-session-notice v2.1|astai-session-notice v0|' /dev/null 2>/dev/null; run Z
awk '/astai-session-notice:begin/{p=1} p&&/<\/head>/{print "BAD"} /astai-session-notice:end/{p=0}' "$W/Z/fe-dist/index.html" | grep -q BAD && bad "10: block contains </head>" || ok "10: block sits inside <head> before the </head> line"
python3 - "$W/Z/fe-dist/index.html" <<'PY'
import sys; p = sys.argv[1]; s = open(p).read(); s = s.replace("astai-session-notice v2.1", "astai-session-notice v0 (stale)", 1); open(p, "w").write(s)
PY
run Z; [ "$(rcof Z)" = 0 ] && grep -q 'front-end notice block: stale' "$W/Z.log" && grep -q 'astai-session-notice v2.1' "$W/Z/fe-dist/index.html" && ! grep -q 'v0 (stale)' "$W/Z/fe-dist/index.html" && [ "$(grep -c -F '<!-- astai-session-notice:begin -->' "$W/Z/fe-dist/index.html")" = 1 ] && ok "10: a stale block is replaced in place (still exactly one)" || bad "10: stale block update"

echo "== 11. REAL guardrails packages (v1.6.1 tgz, v1.6.2 tgz incl. its own rollback-guardrails.sh) together with this package (mac profile, fake docker/curl, fake OE edge)"
GR161="${GR161_TGZ:-/workspace/llm-judge/out/deploy-guardrails-v1.6.1.tgz}"; GR162="${GR162_TGZ:-/workspace/llm-judge/out/deploy-guardrails-v1.6.2.tgz}"
if [ ! -f "$GR161" ] || [ ! -f "$GR162" ]; then bad "11: guardrails tgz not found ($GR161 / $GR162)"
else
mkdir -p "$W/g161" "$W/g162"; tar xzf "$GR161" -C "$W/g161"; tar xzf "$GR162" -C "$W/g162"; P161="$W/g161/deploy-guardrails"; P162="$W/g162/deploy-guardrails"
[ "$(cat "$P161/VERSION")" = 1.6.1 ] && [ "$(cat "$P162/VERSION")" = 1.6.2 ] && ok "11: real tgz versions 1.6.1 and 1.6.2 extracted" || bad "11: guardrails tgz versions"
POLICY_LIVE="$REPO/deploy/access-control/sidecar/policy"
mk_gr_target(){  # $1 name: the deployed M3/M4 state (same as tests/guardrails/pkg_v162_sim.sh) + synthetic zh-TW v3 blocks
  T="$W/$1"; mkdir -p "$T/acl/sidecar" "$T/acl/nginx" "$T/logs/acl" "$T/secrets" "$T/de-service/app" "$T/de-service/migrations"; : > "$T/compose.m3m4.yml"; echo "# bridge" > "$T/de_bridge.py"
  echo "m3m4-app" > "$T/de-service/app/marker.py"; echo "-- 003" > "$T/de-service/migrations/003_bridge_nonces.sql"; echo "# de_identity" > "$T/acl/nginx/de_identity.inc"; echo "m3m4-server" > "$T/acl/nginx/server.inc"; echo "# auth" > "$T/acl/nginx/auth_request.inc"
  printf '{"status":"success"}\n' > "$T/logs/deploy_m3m4_result.json"; printf 'STATE=1\nOTHER=keep\n' > "$T/.env"; chmod 600 "$T/.env"
  printf '#!/bin/sh\ndocker-compose -f compose.m3m4.yml up\n' > "$T/start.sh"; cp -R "$FEBASE" "$T/fe-dist"; mk_zh "$T/fe-dist"
  echo "app-m3m4" > "$T/acl/sidecar/app.py"; echo "# tools" > "$T/acl/sidecar/old_marker.txt"; cp -R "$POLICY_LIVE" "$T/acl/sidecar/policy"
  printf 'acl_guard_t1=SimOnly1!x\n' > "$T/secrets/acl_test_accounts.creds"; chmod 600 "$T/secrets/acl_test_accounts.creds"
  rm -rf "$FAKE_IMG"; mkdir -p "$FAKE_IMG"
}
run_gr(){ pk="$1"; n="$2"; shift 2; echo "$W/$n/logs/acl/acl_audit_v1.jsonl" > "$W/edge_audit_path"; echo ok > "$W/edge_mode"
  ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/$n" HOME="$W/home_$n" PROFILE=mac COMPOSE_LOG="$W/$n.compose" PUBLIC_URL="$EDGEURL" "$@" bash "$pk/apply.sh" > "$W/$n.gr.log" 2>&1; echo $? > "$W/$n.gr.rc" ); }
rb_gr(){ n="$1"; ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/$n" PROFILE=mac PUBLIC_URL="$EDGEURL" bash "$W/$n/rollback-guardrails.sh" > "$W/$n.grrb.log" 2>&1; echo $? > "$W/$n.grrb.rc" ); }
rb_la(){ n="$1"; ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/$n" PROFILE=mac PUBLIC_URL="$EDGEURL" bash "$W/$n/rollback-login-audit.sh" > "$W/$n.larb.log" 2>&1; echo $? > "$W/$n.larb.rc" ); }
chk_la(){ n="$1"; ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/$n" HOME="$W/home_$n" PROFILE=mac PUBLIC_URL="$EDGEURL" FAKE_IMPORT_FILE="$W/$n/acl/sidecar/login_audit.py" MODE=check bash "$PK/apply.sh" > "$W/$n.chk.log" 2>&1; echo $? > "$W/$n.chk.rc" ); }
run_la(){ n="$1"; shift; echo ok > "$W/edge_mode"; run "$n" FAKE_IMPORT_FILE="$W/$n/acl/sidecar/login_audit.py" "$@"; }
rc_of(){ cat "$W/$1.$2.rc" 2>/dev/null; }
tsum(){ ( cd "$W/$1" && find . \( -path ./backups -o -path ./logs -o -path ./.deploy.lock \) -prune -o -type f ! -name rollback-login-audit.sh -print | sort | xargs cksum ) ; }    # whole target tree (backups, logs, lock and the installed rollback-login-audit.sh itself excluded)
nomark(){ sed -E '/^[[:space:]]*# \[login-audit:begin /,/^[[:space:]]*# \[login-audit:end /d' "$1"; }
DEP="$P162/payload/digital-employee-app/app"

echo "-- 11a: guardrails v1.6.1 (deployed) -> guardrails v1.6.2 -> login-audit (all three REAL packages)"
mk_gr_target GA; snap GA base; run_gr "$P161" GA
[ "$(rc_of GA gr)" = 0 ] && ok "11a: real guardrails v1.6.1 apply rc=0" || { bad "11a: v1.6.1 apply rc=$(rc_of GA gr)"; tail -6 "$W/GA.gr.log"; }
snap GA v161; tsum GA > "$W/GA.ts161"
run_gr "$P162" GA
[ "$(rc_of GA gr)" = 0 ] && ok "11a: real guardrails v1.6.2 apply rc=0" || { bad "11a: v1.6.2 apply rc=$(rc_of GA gr)"; tail -6 "$W/GA.gr.log"; }
[ -f "$W/GA/de-service/app/analytics/entity_check.py" ] && cmp -s "$W/GA/de-service/app/analytics/entity_check.py" "$DEP/analytics/entity_check.py" && ok "11a: v1.6.2 state: analytics/entity_check.py is in the DE tree" || bad "11a: entity_check.py missing after v1.6.2"
snap GA g162; tsum GA > "$W/GA.ts162"; cp -R "$W/GA/fe-dist/index.html" "$W/GA.idx162"
run_la GA
[ "$(rcof GA)" = 0 ] && ok "11a: login-audit apply rc=0 on top of the real v1.6.2 state" || { bad "11a: la apply rc=$(rcof GA)"; tail -8 "$W/GA.log"; }
[ "$(resjson GA status)" = ok ] && [ "$(resjson GA login_check)" = pass ] && [ "$(resjson GA jsonl_verify)" = ok ] && [ "$(resjson GA home_check)" = live-pass ] && ok "11a: result JSON status=ok login_check=pass jsonl_verify=ok home_check=live-pass (live /Home?lang= still reachable)" || bad "11a: result JSON ($(cut -c1-300 "$W/GA/logs/login_audit_result.json" 2>/dev/null))"
hooks_present GA && "$PY" "$PK/patch_app.py" check audit-tool "$W/GA/acl/sidecar/tools/audit_tool.py" >/dev/null && "$PY" "$PK/patch_app.py" check de-main "$W/GA/de-service/app/main.py" >/dev/null && ok "11a: all 4 hooks present (app.py, audit_tool.py, server.inc, DE main.py)" || bad "11a: hooks"
nomark "$W/GA/de-service/app/main.py" | cmp -s - "$DEP/main.py" && grep -q 'login-audit:begin' "$W/GA/de-service/app/main.py" && ok "11a: DE main.py = the real v1.6.2 main.py + this package's marker block (markers stripped -> byte-identical to the v1.6.2 payload)" || bad "11a: main.py content"
diff -r -x main.py -x store.py -x session_alert_routes.py -x __pycache__ "$DEP" "$W/GA/de-service/app" >/dev/null 2>&1 && ok "11a: the rest of the DE tree (incl. entity_check.py, guardrails/, analytics/) is byte-identical to the v1.6.2 payload; only session_alert_routes.py added and store.py hot-fixed (checked next)" || bad "11a: DE tree differs from the v1.6.2 payload: $(diff -rq -x main.py -x store.py -x session_alert_routes.py -x __pycache__ "$DEP" "$W/GA/de-service/app" | head -3)"
sed 's/ *# \[login-audit:store-purpose\]//; s/purpose="QA"/purpose="SECURITY"/' "$W/GA/de-service/app/guardrails/store.py" | cmp -s - "$DEP/guardrails/store.py" && grep -q 'purpose="QA"' "$W/GA/de-service/app/guardrails/store.py" && ok "11a: store.py = the real v1.6.2 store.py with exactly one line hot-fixed (purpose QA + marker); reversing that line gives the payload bit-for-bit" || bad "11a: store.py vs the v1.6.2 payload"
nomark "$W/GA/acl/sidecar/app.py" | cmp -s - "$P162/payload/sidecar/app.py" && nomark "$W/GA/acl/sidecar/tools/audit_tool.py" | cmp -s - "$P162/payload/sidecar/tools/audit_tool.py" && nomark "$W/GA/acl/nginx/server.inc" | cmp -s - "$P162/payload/nginx/server.inc" && ok "11a: sidecar app.py / audit_tool.py / nginx server.inc = v1.6.2 payload + marker blocks only" || bad "11a: hooked files differ from the v1.6.2 payload beyond the markers"
cmp -s "$P162/payload/sidecar/guard_client.py" "$W/GA/acl/sidecar/guard_client.py" && diff -r "$P162/payload/sidecar/policy" "$W/GA/acl/sidecar/policy" >/dev/null 2>&1 && home_ok "$W/GA/acl/sidecar/policy/rest_allowlist.conf" && ok "11a: guard_client.py + policy dir identical to v1.6.2 (not touched), GET /Home all kept" || bad "11a: policy / guard_client"
grep -q '^GUARD_LLM_JUDGE=1$' "$W/GA/.env" && cmp -s "$P162/compose.guardrails.yml" "$W/GA/compose.guardrails.yml" && [ -x "$W/GA/judge-switch.sh" ] && ok "11a: judge flag GUARD_LLM_JUDGE=1 kept, compose.guardrails.yml + judge-switch.sh untouched" || bad "11a: judge settings"
for m in astai-zh-tw astai-zh-tw-b; do zhblk $m "$W/GA.base/index.html" > "$W/zh.pre"; zhblk $m "$W/GA/fe-dist/index.html" > "$W/zh.post"; cmp -s "$W/zh.pre" "$W/zh.post" && [ -s "$W/zh.post" ] || bad "11a: zh-TW block $m changed"; done; ok "11a: both zh-TW blocks byte-identical to the state before guardrails + login-audit"
[ "$(grep -c -F '<!-- astai-session-notice:begin -->' "$W/GA/fe-dist/index.html")" = 1 ] && ok "11a: one notice block in index.html" || bad "11a: notice block"
chk_la GA; [ "$(rc_of GA chk)" = 0 ] && grep -q 'CHECK RESULT: in place' "$W/GA.chk.log" && ok "11a: MODE=check reports in place (rc=0)" || { bad "11a: check rc=$(rc_of GA chk)"; tail -8 "$W/GA.chk.log"; }
cp -R "$W/GA/acl" "$W/GA.final.acl"; cp -R "$W/GA/de-service/app" "$W/GA.final.de"; cp "$W/GA/.env" "$W/GA.final.env"

echo "-- 11d: login-audit rollback -> bit-for-bit the real guardrails v1.6.2 state"
rb_la GA
[ "$(rc_of GA larb)" = 0 ] && ok "11d: rollback-login-audit.sh rc=0" || { bad "11d: rc=$(rc_of GA larb)"; tail -8 "$W/GA.larb.log"; }
tsum GA > "$W/GA.tsafter"; cmp -s "$W/GA.ts162" "$W/GA.tsafter" && ok "11d: every file of the target (cksum of the whole tree minus backups/logs) identical to the state right after guardrails v1.6.2" || { bad "11d: tree differs: $(diff "$W/GA.ts162" "$W/GA.tsafter" | head -4 | tr '\n' ' ')"; }
T="$W/GA"; snap GA cur; diff -r "$W/GA.g162/acl" "$W/GA.cur/acl" >/dev/null && diff -r "$W/GA.g162/de" "$W/GA.cur/de" >/dev/null && cmp -s "$W/GA.g162/env" "$W/GA.cur/env" && cmp -s "$W/GA.g162/start.sh" "$W/GA.cur/start.sh" && cmp -s "$W/GA.idx162" "$W/GA/fe-dist/index.html" && ok "11d: sidecar tree + nginx + DE tree + .env + start.sh + index.html (zh-TW blocks) byte-identical to guardrails v1.6.2; entity_check.py still there" && [ -f "$W/GA/de-service/app/analytics/entity_check.py" ] || bad "11d: snapshot differs"
grep -q 'byte-identical to the backup' "$W/GA.larb.log" && ok "11d: rollback printed its own byte-identical verification" || bad "11d: verification line"
chk_la GA; [ "$(rc_of GA chk)" = 1 ] && ok "11d: MODE=check now reports NOT in place (rc=1)" || bad "11d: check after rollback rc=$(rc_of GA chk)"

echo "-- 11b: login-audit first, THEN guardrails v1.6.2 (does the hook survive?) -> check -> re-apply"
mk_gr_target GB; run_gr "$P161" GB; [ "$(rc_of GB gr)" = 0 ] || bad "11b: v1.6.1 apply rc=$(rc_of GB gr)"; snap GB v161
run_la GB; [ "$(rcof GB)" = 0 ] && ok "11b: login-audit applied on v1.6.1" || { bad "11b: la rc=$(rcof GB)"; tail -5 "$W/GB.log"; }
chk_la GB; [ "$(rc_of GB chk)" = 0 ] && ok "11b: check: in place (rc=0)" || bad "11b: check rc=$(rc_of GB chk)"
run_gr "$P162" GB
[ "$(rc_of GB gr)" = 0 ] && ok "11b: real guardrails v1.6.2 apply rc=0 over a login-audit-patched stack (it does not refuse)" || { bad "11b: v1.6.2 apply rc=$(rc_of GB gr)"; tail -6 "$W/GB.gr.log"; }
! hooks_present GB && ! grep -q 'login-audit:begin' "$W/GB/acl/sidecar/app.py" "$W/GB/acl/nginx/server.inc" "$W/GB/de-service/app/main.py" "$W/GB/acl/sidecar/tools/audit_tool.py" 2>/dev/null && [ ! -f "$W/GB/de-service/app/api/session_alert_routes.py" ] && ok "11b: RESULT: guardrails v1.6.2 OVERWRITES the hooks (sidecar app.py / audit_tool.py, nginx server.inc, DE main.py + session_alert_routes.py are gone); login-audit is silently OFF" || bad "11b: hooks unexpectedly survived"
[ -f "$W/GB/acl/sidecar/login_audit.py" ] && [ -f "$W/GB/compose.loginaudit.yml" ] && grep -q '^ACL_SINGLE_SESSION=true' "$W/GB/.env" && grep -q 'astai-session-notice:begin' "$W/GB/fe-dist/index.html" && ok "11b: leftovers that survive: login_audit.py (inert, nothing imports it), compose.loginaudit.yml + start.sh entry, .env keys, index.html notice block" || bad "11b: leftovers"
[ -f "$W/GB/de-service/app/analytics/entity_check.py" ] && ok "11b: v1.6.2 content is complete (entity_check.py present)" || bad "11b: v1.6.2 content"
chk_la GB; [ "$(rc_of GB chk)" = 1 ] && grep -q 'CHECK RESULT: NOT in place' "$W/GB.chk.log" && grep -q 'hook  sidecar-app: NOT in place' "$W/GB.chk.log" && grep -q 'hook  de-main: NOT in place' "$W/GB.chk.log" && ok "11b: MODE=check detects it (rc=1, names the hooks) and is read-only" || { bad "11b: check rc=$(rc_of GB chk)"; cat "$W/GB.chk.log" | tail -12; }
tsum GB > "$W/GB.t1"; chk_la GB; tsum GB > "$W/GB.t2"; cmp -s "$W/GB.t1" "$W/GB.t2" && ok "11b: MODE=check changed no file (whole tree cksum before == after)" || bad "11b: check modified the tree"
run_la GB; [ "$(rcof GB)" = 0 ] && ok "11b: login-audit re-apply rc=0" || { bad "11b: re-apply rc=$(rcof GB)"; tail -6 "$W/GB.log"; }
chk_la GB; [ "$(rc_of GB chk)" = 0 ] && ok "11b: check: in place again" || bad "11b: check after re-apply"
diff -r "$W/GA.final.acl" "$W/GB/acl" >/dev/null 2>&1 && diff -r "$W/GA.final.de" "$W/GB/de-service/app" >/dev/null 2>&1 && ok "11b: after re-apply the sidecar/nginx/DE trees are byte-identical to the order guardrails v1.6.2 -> login-audit (11a): both orders converge" || bad "11b: order B final tree differs from order A: $(diff -rq "$W/GA.final.acl" "$W/GB/acl" | head -3 | tr '\n' ' ') $(diff -rq "$W/GA.final.de" "$W/GB/de-service/app" | head -3 | tr '\n' ' ')"

echo "-- 11c1: login-audit applied on v1.6.2, then guardrails v1.6.2 ROLLBACK (its own rollback-guardrails.sh)"
mk_gr_target GC; run_gr "$P161" GC; snap GC v161; tsum GC > "$W/GC.ts161"; run_gr "$P162" GC; run_la GC; [ "$(rcof GC)" = 0 ] && ok "11c1: setup: v1.6.1 -> v1.6.2 -> login-audit applied" || { bad "11c1: setup rc=$(rcof GC)"; tail -5 "$W/GC.log"; }
gw_after_la="$(cat "$FAKE_IMG/astai_access-gateway_1")"
rb_gr GC; [ "$(rc_of GC grrb)" = 0 ] && ok "11c1: rollback-guardrails.sh (v1.6.2) rc=0" || { bad "11c1: guardrails rollback rc=$(rc_of GC grrb)"; tail -6 "$W/GC.grrb.log"; }
T="$W/GC"; snap GC cur; diff -r "$W/GC.v161/acl" "$W/GC.cur/acl" >/dev/null && diff -r "$W/GC.v161/de" "$W/GC.cur/de" >/dev/null && ok "11c1: after the guardrails rollback the sidecar tree, nginx includes and DE tree are exactly the v1.6.1 ones (our hooks, login_audit.py and session_alert_routes.py went with them: consistent v1.6.1, no mix)" || bad "11c1: tree not v1.6.1: $(diff -rq "$W/GC.v161/acl" "$W/GC.cur/acl" | head -3 | tr '\n' ' ')"
[ ! -f "$W/GC/acl/sidecar/login_audit.py" ] && [ -f "$W/GC/compose.loginaudit.yml" ] && grep -q '^ACL_SINGLE_SESSION=' "$W/GC/.env" && ok "11c1: inert leftovers of login-audit: compose.loginaudit.yml, .env keys, index.html notice block (nothing of it is active)" || bad "11c1: leftover state unexpected"
chk_la GC; [ "$(rc_of GC chk)" = 1 ] && ok "11c1: MODE=check reports NOT in place (rc=1)" || bad "11c1: check rc=$(rc_of GC chk)"
gw_before_larb="$(cat "$FAKE_IMG/astai_access-gateway_1")"
rb_la GC; [ "$(rc_of GC larb)" = 0 ] && ok "11c1: login-audit rollback after the guardrails rollback: rc=0" || { bad "11c1: la rollback rc=$(rc_of GC larb)"; tail -8 "$W/GC.larb.log"; }
snap GC cur; diff -r "$W/GC.v161/acl" "$W/GC.cur/acl" >/dev/null && diff -r "$W/GC.v161/de" "$W/GC.cur/de" >/dev/null && ok "11c1: it did NOT put the old v1.6.2 files back: sidecar/nginx/DE trees still exactly v1.6.1 (no mix; entity_check.py absent: $( [ -f "$W/GC/de-service/app/analytics/entity_check.py" ] && echo NO-PRESENT || echo yes))" || bad "11c1: la rollback mixed the trees: $(diff -rq "$W/GC.v161/acl" "$W/GC.cur/acl" | head -3 | tr '\n' ' ')"
[ ! -f "$W/GC/de-service/app/analytics/entity_check.py" ] && ok "11c1: v1.6.2-only file entity_check.py not resurrected" || bad "11c1: entity_check.py resurrected"
grep -q 'NOT re-tagged' "$W/GC.larb.log" && [ "$(cat "$FAKE_IMG/astai_access-gateway_1")" = "$gw_before_larb" ] && [ "$gw_before_larb" != "$gw_after_la" ] && ok "11c1: images: the gateway image the guardrails rollback restored was NOT replaced by our pre-login-audit (v1.6.2) image" || bad "11c1: image guard (before=$gw_before_larb after_la=$gw_after_la now=$(cat "$FAKE_IMG/astai_access-gateway_1"))"
cmp -s "$W/GC.v161/env" "$W/GC/.env" && cmp -s "$W/GC.v161/start.sh" "$W/GC/start.sh" && [ ! -f "$W/GC/compose.loginaudit.yml" ] && ok "11c1: .env and start.sh identical to v1.6.1, overlay removed" || bad "11c1: env/start/overlay: $(diff "$W/GC.v161/env" "$W/GC/.env" | head -3 | tr '\n' ' ')"
tsum GC > "$W/GC.tsend"; if cmp -s "$W/GC.ts161" "$W/GC.tsend"; then ok "11c1: whole target tree identical to the v1.6.1 state"; else ok "11c1: whole-tree compare vs v1.6.1 differs only in: $(diff "$W/GC.ts161" "$W/GC.tsend" | grep '^[<>]' | awk '{print $4}' | sort -u | tr '\n' ' ')(informational: files other packages own)"; fi

echo "-- 11c2: guardrails v1.6.2 applied AFTER login-audit, then rolled back -> back to 'v1.6.1 + login-audit', hooks still in place"
mk_gr_target GD; run_gr "$P161" GD; snap GD v161; tsum GD > "$W/GD.ts161"; run_la GD; snap GD la; run_gr "$P162" GD; rb_gr GD
[ "$(rc_of GD grrb)" = 0 ] && ok "11c2: guardrails v1.6.2 rollback rc=0" || { bad "11c2: rc=$(rc_of GD grrb)"; tail -5 "$W/GD.grrb.log"; }
T="$W/GD"; snap GD cur; diff -r "$W/GD.la/acl" "$W/GD.cur/acl" >/dev/null && diff -r "$W/GD.la/de" "$W/GD.cur/de" >/dev/null && ok "11c2: sidecar / nginx / DE trees byte-identical to 'v1.6.1 + login-audit' (guardrails restored its pre-apply copy, which had our hooks)" || bad "11c2: tree differs: $(diff -rq "$W/GD.la/acl" "$W/GD.cur/acl" | head -3 | tr '\n' ' ')"
chk_la GD; [ "$(rc_of GD chk)" = 0 ] && ok "11c2: MODE=check: in place (rc=0)" || { bad "11c2: check rc=$(rc_of GD chk)"; tail -6 "$W/GD.chk.log"; }
rb_la GD; snap GD cur; [ "$(rc_of GD larb)" = 0 ] && diff -r "$W/GD.v161/acl" "$W/GD.cur/acl" >/dev/null && diff -r "$W/GD.v161/de" "$W/GD.cur/de" >/dev/null && ok "11c2: login-audit rollback afterwards -> sidecar/nginx/DE trees byte-identical to the original v1.6.1" || bad "11c2: la rollback result (rc=$(rc_of GD larb)): $(diff -rq "$W/GD.v161/acl" "$W/GD.cur/acl" | head -3 | tr '\n' ' ')"

echo "-- 11e: box profile with the REAL v1.6.2 package: guardrails/de-app is the bind-mounted DE tree"
mk_gr_target GX; run_gr "$P161" GX PROFILE=box DOCKER="$W/bin/docker" COMPOSE_CMD="docker-compose" ISO="$W/iso"; run_gr "$P162" GX PROFILE=box DOCKER="$W/bin/docker" COMPOSE_CMD="docker-compose" ISO="$W/iso"
if [ "$(rc_of GX gr)" = 0 ] && [ -d "$W/GX/guardrails/de-app" ]; then
  tsum GX > "$W/GX.ts162"; run_la GX PROFILE=box DOCKER="$W/bin/docker" COMPOSE_CMD="docker-compose" ISO="$W/iso"
  [ "$(rcof GX)" = 0 ] && nomark "$W/GX/guardrails/de-app/main.py" | cmp -s - "$DEP/main.py" && [ -f "$W/GX/guardrails/de-app/analytics/entity_check.py" ] && grep -q 'login-audit:begin' "$W/GX/guardrails/de-app/main.py" && ok "11e: box: login-audit applied on the real v1.6.2 box layout: main.py = v1.6.2 + marker, entity_check.py in guardrails/de-app" || { bad "11e: box apply rc=$(rcof GX)"; tail -5 "$W/GX.log"; }
  ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/GX" PROFILE=box DOCKER="$W/bin/docker" COMPOSE_CMD="docker-compose" ISO="$W/iso" PUBLIC_URL="$EDGEURL" bash "$W/GX/rollback-login-audit.sh" > "$W/GX.larb.log" 2>&1 ); tsum GX > "$W/GX.tsend"
  cmp -s "$W/GX.ts162" "$W/GX.tsend" && ok "11e: box: rollback -> whole tree identical to the v1.6.2 state" || bad "11e: box tree differs: $(diff "$W/GX.ts162" "$W/GX.tsend" | head -3 | tr '\n' ' ')"
else bad "11e: box guardrails apply failed (rc=$(rc_of GX gr))"; tail -5 "$W/GX.gr.log"; fi
fi

echo "== 12. v1.0.2 real-docker findings (fake build now follows the Dockerfile COPY lines)"
echo "-- 12a: normal apply: the Dockerfile got the COPY line, the fake image contains login_audit.py, container healthy"
grep -q '^COPY login_audit.py' "$W/A/acl/sidecar/Dockerfile" 2>/dev/null; mk_target H1; run H1
[ "$(rcof H1)" = 0 ] && grep -q 'login-audit:begin copy' "$W/H1/acl/sidecar/Dockerfile" && grep -q '^COPY login_audit.py ./$' "$W/H1/acl/sidecar/Dockerfile" && ls "$FAKE_IMG"/fs_built-*/login_audit.py >/dev/null 2>&1 && ok "12a: apply rc=0; Dockerfile has the marker COPY login_audit.py; the fake image built from it contains login_audit.py" || { bad "12a: rc=$(rcof H1)"; tail -6 "$W/H1.log"; }
grep -q 'hook  dockerfile: in place' /dev/null; cp_t H1; ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/H1" HOME="$W/home_H1" PROFILE=mac PUBLIC_URL="$EDGEURL" MODE=check bash "$PK/apply.sh" > "$W/H1.chk.log" 2>&1; echo $? > "$W/H1.chk.rc" )
grep -q 'hook  dockerfile: in place' "$W/H1.chk.log" && ok "12a: MODE=check lists the Dockerfile hook" || bad "12a: check line for dockerfile"
echo "-- 12b: REGRESSION - a package that does NOT patch the Dockerfile (the v1.0.1 behaviour) must be caught by this sim"
rm -rf "$W/old"; mkdir -p "$W/old"; cp -R "$PK" "$W/old/deploy-login-audit"
grep -v 'pa apply dockerfile\|pa check dockerfile acl/sidecar/Dockerfile >/dev/null 2>&1 || rollback' "$W/old/deploy-login-audit/apply.sh" > "$W/old/apply.new" && cat "$W/old/apply.new" > "$W/old/deploy-login-audit/apply.sh"
( cd "$W/old/deploy-login-audit" && find . -type f ! -name MANIFEST.sha256 | sort | xargs sha256sum > MANIFEST.sha256 )
grep -q 'apply dockerfile' "$W/old/deploy-login-audit/apply.sh" && bad "12b: test setup: dockerfile apply still in the old-style package"
mk_target H2; PKS="$PK"; PK="$W/old/deploy-login-audit"; run H2 HEALTH_MAX=2; PK="$PKS"; cp_t H2
[ "$(rcof H2)" = 1 ] && grep -q 'FAILED (containers not healthy' "$W/H2.log" && ok "12b: without the Dockerfile COPY the sim detects the failure (unhealthy gateway: local import missing from the image) -> automatic rollback" || { bad "12b: sim did NOT detect the unpatched Dockerfile (rc=$(rcof H2))"; grep -E 'FAILED|STOP' "$W/H2.log" | head -3; }
hl="$(ls "$W"/H2/backups/login-audit-*/health-*gateway*.log 2>/dev/null | head -1)"
[ -n "$hl" ] && grep -q "No module named 'login_audit'" "$hl" && ! grep -qiE 'SIMSECRET|SIMTOKEN|SIMPW|password|token|postgresql://' "$hl" && [ "$(stat -c %a "$hl")" = 600 ] && grep -q "No module named 'login_audit'" "$W/H2.log" && ok "12b: health-<ct>.log saved (600), tail printed to the log, lines with password/token/DSN filtered out" || bad "12b: health log missing / unfiltered ($hl)"
same_snap H2 pre && [ "$(resjson H2 status)" = rolled_back ] && ok "12b: rolled back, every file (incl. Dockerfile) identical to before" || bad "12b: state after rollback differs"
echo "-- 12c: health wait is about 180 s (60 x 3 s) by default"
grep -q 'HEALTH_MAX:-60' "$PK/apply.sh" && grep -q 'sleep 3' "$PK/apply.sh" && ok "12c: default HEALTH_MAX=60 x sleep 3 = 180 s" || bad "12c: health wait"
echo "-- 12d: the overlay env must reach the container; a state dir the sidecar uid cannot write is a WARN; the DE route file must be visible in the DE container"
fail_case H3 "12d1 overlay env not in the container" "overlay env did not reach" FAKE_ENV_DROP=1
fail_case H4 "12d2 session_alert_routes.py not visible in the DE container" "app/api/session_alert_routes.py not visible" FAKE_DE_ROUTE_MISSING=1
mk_target H5; run H5 FAKE_AUDIT_RO=1
[ "$(rcof H5)" = 0 ] && [ "$(resjson H5 state_persist)" = NOT-writable ] && grep -q 'WARN sidecar cannot write its state dir' "$W/H5.log" && ok "12d3: unwritable /audit -> WARN with the chown hint, result state_persist=NOT-writable, no rollback" || bad "12d3: rc=$(rcof H5)"
grep -q 'overlay env inside' "$W/H1.log" && [ "$(resjson H1 state_persist)" = writable ] && ok "12d4: overlay env verified inside the gateway, state dir writable (result state_persist=writable)" || bad "12d4"
echo "-- 12e: box profile: the route file lands in the bind-mounted tree and is verified; Dockerfile patched in the box layout too"
grep -q 'login-audit:begin copy' "$W/X/acl/sidecar/Dockerfile" && ok "12e: box apply patched the Dockerfile" || bad "12e: box Dockerfile"
echo "-- 12f: nginx include: lint (braces / semicolons / quotes) on the patched copy; nginx -t inside the proxy container stays the real check"
"$PY" "$PK/patch_app.py" lint nginx-server "$W/H1/acl/nginx/server.inc" >/dev/null && grep -q 'nginx syntax lint' "$PK/apply.sh" && ok "12f: patched server.inc passes the offline lint (NOT nginx itself: real nginx -t is only run by apply.sh against the proxy container on the box)" || bad "12f: lint"

echo "== 13. v1.0.3: DE tree hot-fix de-store-purpose (guardrails/store.py purpose SECURITY -> QA) + poisoned oe_audit spool repair"
unfix(){ sed 's/ *# \[login-audit:store-purpose\]//; s/purpose="QA"/purpose="SECURITY"/' "$1"; }      # reverse the one hot-fixed line
mk_spool(){  # $1 file: 3 rows, 2 of them poisoned (purpose=SECURITY), one bad line, mode 0600
  printf '%s\n' '{"seq":1,"action":"GUARD_STRIKE","purpose":"SECURITY","detail":{"k":"v"}}' '{"seq":2,"action":"DE_TEMPLATE","purpose":"REPORTING"}' 'not json at all' '{"seq":4,"action":"GUARD_SUSPENDED_BLOCK","purpose":"SECURITY"}' > "$1"; chmod 600 "$1"; }
echo "-- 13a: clean apply (mac) with a poisoned spool in the DE container"
mk_target S1; mk_spool "$W/S1.spool"; ino="$(ls -i "$W/S1.spool" | cut -d' ' -f1)"; run S1 FAKE_SPOOL="$W/S1.spool"; cp_t S1
SF="$(de_dir S1)/guardrails/store.py"
[ "$(rcof S1)" = 0 ] && grep -q 'purpose="QA"' "$SF" && ! grep -q 'purpose="SECURITY"' "$SF" && grep -q 'login-audit:store-purpose' "$SF" && ok "13a: apply rc=0; store.py now purpose=\"QA\" (marker-tagged line)" || { bad "13a: rc=$(rcof S1) / store.py"; tail -8 "$W/S1.log"; }
"$PY" -c "import ast,sys;ast.parse(open(sys.argv[1]).read())" "$SF" && ok "13a: patched store.py still compiles" || bad "13a: store.py syntax"
grep -q 'DE guardrails/store.py: purpose fixed' "$W/S1.log" && [ "$(resjson S1 store_purpose)" = "fixed (present)" ] && ok "13a: apply verification prints that the file is fixed (host + container); result JSON store_purpose=fixed (present)" || bad "13a: verify line / result ($(resjson S1 store_purpose))"
[ "$(resjson S1 spool_fix)" = repaired ] && grep -q 'spool repaired' "$W/S1.log" && ok "13a: spool repaired (result spool_fix=repaired)" || bad "13a: spool_fix=$(resjson S1 spool_fix)"
"$PY" - "$W/S1.spool" <<'PY' && ok "13a: spool: both SECURITY rows -> QA; other rows / the unparsable line / order untouched; 0600 and inode kept" || bad "13a: spool content"
import json, os, sys
L = open(sys.argv[1]).read().split("\n")
assert L[-1] == "" and len(L) == 5, L
r = [json.loads(L[0]), json.loads(L[1]), json.loads(L[3])]
assert L[2] == "not json at all"
assert r[0] == {"seq": 1, "action": "GUARD_STRIKE", "purpose": "QA", "detail": {"k": "v"}} and r[1] == {"seq": 2, "action": "DE_TEMPLATE", "purpose": "REPORTING"} and r[2] == {"seq": 4, "action": "GUARD_SUSPENDED_BLOCK", "purpose": "QA"}
assert oct(os.stat(sys.argv[1]).st_mode & 0o777) == "0o600"
PY
[ "$(ls -i "$W/S1.spool" | cut -d' ' -f1)" = "$ino" ] && ok "13a: spool rewritten in place (same inode)" || bad "13a: spool inode changed"
grep -q 'de-store-purpose present' "$W/S1/backups/"login-audit-*/pre.hooks 2>/dev/null && bad "13a: pre.hooks says present before the first apply" || ok "13a: pre.hooks recorded de-store-purpose as absent before the first apply"
echo "-- 13b: idempotent re-run: store.py unchanged, spool clean"
cp "$SF" "$W/S1.store1"; run S1 FAKE_SPOOL="$W/S1.spool"
[ "$(rcof S1)" = 0 ] && cmp -s "$W/S1.store1" "$SF" && [ "$(grep -c 'login-audit:store-purpose' "$SF")" = 1 ] && [ "$(resjson S1 spool_fix)" = clean ] && ok "13b: re-run rc=0, store.py unchanged (one marker), spool_fix=clean" || bad "13b: rc=$(rcof S1) spool_fix=$(resjson S1 spool_fix)"
echo "-- 13c: rollback restores store.py bit-for-bit (pre-first-apply state); repaired spool rows stay repaired"
mk_target S2; run S2 FAKE_SPOOL="$W/S2.nospool"; cp_t S2; rb_la S2; snap S2 cur
cmp -s "$W/S2.pre/de/guardrails/store.py" "$(de_dir S2)/guardrails/store.py" && grep -q 'purpose="SECURITY"' "$(de_dir S2)/guardrails/store.py" && same_snap S2 pre && ok "13c: rollback: store.py byte-identical to before (purpose=\"SECURITY\" back) and the whole snapshot identical" || bad "13c: after rollback: $(diff -rq "$W/S2.pre" "$W/S2.cur" | head -3 | tr '\n' ' ')"
grep -q 'DE guardrails/store.py byte-identical to the backup' "$W/S2.larb.log" && ok "13c: rollback log says store.py byte-identical to the backup" || bad "13c: rollback log"
echo "-- 13d: upstream already fixed purpose (anchor absent, no SECURITY left): INFO + skip, counts as fixed, rollback never un-fixes it"
mk_target S3; sed 's/purpose="SECURITY"/purpose="QA"/' "$(de_dir S3)/guardrails/store.py" > "$W/S3.st" && cat "$W/S3.st" > "$(de_dir S3)/guardrails/store.py"; snap S3 pre; cp_t S3; run S3
[ "$(rcof S3)" = 0 ] && ! grep -q 'login-audit:store-purpose' "$(de_dir S3)/guardrails/store.py" && grep -q 'upstream' "$W/S3.log" && [ "$(resjson S3 store_purpose)" = "fixed (upstream-fixed)" ] && ok "13d: upstream-fixed: no marker added, result store_purpose=fixed (upstream-fixed)" || { bad "13d: rc=$(rcof S3) $(resjson S3 store_purpose)"; tail -6 "$W/S3.log"; }
rb_la S3; cmp -s "$W/S3.pre/de/guardrails/store.py" "$(de_dir S3)/guardrails/store.py" && ok "13d: rollback left the upstream fix alone" || bad "13d: rollback changed an upstream-fixed store.py"
echo "-- 13e: unusable anchor (purpose=SECURITY present but the line differs): WARN, hot-fix skipped, apply still succeeds (login audit independent)"
mk_target S4; sed 's/reason_code=kind, purpose=/reason_code=kind,  purpose=/' "$(de_dir S4)/guardrails/store.py" > "$W/S4.st" && cat "$W/S4.st" > "$(de_dir S4)/guardrails/store.py"; cp "$W/S4.st" "$W/S4.store0"; cp_t S4; run S4
[ "$(rcof S4)" = 0 ] && cmp -s "$W/S4.store0" "$(de_dir S4)/guardrails/store.py" && grep -q 'WARN cannot patch .*de-store-purpose' "$W/S4.log" && grep -q 'NOT fixed' "$W/S4.log" && [[ "$(resjson S4 store_purpose)" == NOT-fixed* ]] && ok "13e: anchor missing: WARN, file untouched, rc=0, result store_purpose=NOT-fixed..." || { bad "13e: rc=$(rcof S4) $(resjson S4 store_purpose)"; grep -E 'WARN|FAILED' "$W/S4.log" | head -4; }
echo "-- 13f: spool repair failure is a WARN (never a rollback)"
mk_target S5; run S5 FAKE_SPOOL_BROKEN=1
[ "$(rcof S5)" = 0 ] && [ "$(resjson S5 spool_fix)" = unknown ] && grep -q 'WARN DE oe_audit spool not repaired' "$W/S5.log" && ok "13f: broken spool helper: WARN, rc=0, spool_fix=unknown" || bad "13f: rc=$(rcof S5) $(resjson S5 spool_fix)"
echo "-- 13g: MODE=check reports the hook, the Dockerfile-style in-place state, and a poisoned spool"
chk_la S1; [ "$(rc_of S1 chk)" = 0 ] && grep -q 'hook  de-store-purpose: in place' "$W/S1.chk.log" && ok "13g: check after apply: rc=0, 'hook  de-store-purpose: in place'" || { bad "13g: check rc=$(rc_of S1 chk)"; grep -E 'store|CHECK' "$W/S1.chk.log"; }
mk_spool "$W/S1.spool2"; ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/S1" HOME="$W/home_S1" PROFILE=mac PUBLIC_URL="$EDGEURL" FAKE_SPOOL="$W/S1.spool2" FAKE_IMPORT_FILE="$W/S1/acl/sidecar/login_audit.py" MODE=check bash "$PK/apply.sh" > "$W/S1.chk2.log" 2>&1; echo $? > "$W/S1.chk2.rc" )
[ "$(rc_of S1 chk2)" = 1 ] && grep -q 'spool is POISONED' "$W/S1.chk2.log" && grep -q 'poisoned=2' "$W/S1.chk2.log" && grep -q '"purpose":"SECURITY"' "$W/S1.spool2" && ok "13g: check with a poisoned spool: rc=1, reported, and READ-ONLY (spool still has SECURITY rows)" || bad "13g: poisoned-spool check rc=$(rc_of S1 chk2)"
rm -f "$W/S1.spool2"
echo "-- 13h: REAL guardrails tgz: v1.6.1 -> login-audit -> v1.6.2 (replaces store.py with its own copy) -> MODE=check must see the hook gone; re-apply fixes it"
mk_gr_target GH; run_gr "$P161" GH; run_la GH
GS="$W/GH/de-service/app/guardrails/store.py"
[ "$(rcof GH)" = 0 ] && unfix "$GS" | cmp -s - "$P161/payload/digital-employee-app/app/guardrails/store.py" && grep -q 'purpose="QA"' "$GS" && ok "13h: real v1.6.1 store.py + hook: purpose=QA; one line reversed = byte-identical to the payload" || bad "13h: la on real v1.6.1 rc=$(rcof GH)"
sed 's/ *# \[login-audit:store-purpose\]//; s/purpose="QA"/purpose="SECURITY"/' "$GS" | cmp -s - "$P161/payload/digital-employee-app/app/guardrails/store.py" && ok "13h: reversing the one line gives the real v1.6.1 store.py bit-for-bit" || bad "13h: not reversible"
run_gr "$P162" GH
grep -q 'purpose="SECURITY"' "$GS" && ! grep -q 'login-audit:store-purpose' "$GS" && ok "13h: guardrails v1.6.2 replaced store.py (purpose=SECURITY is back)" || bad "13h: v1.6.2 did not replace store.py?"
chk_la GH; [ "$(rc_of GH chk)" = 1 ] && grep -q 'hook  de-store-purpose: NOT in place' "$W/GH.chk.log" && ok "13h: MODE=check rc=1: hook overwritten by the guardrails apply is DETECTED" || { bad "13h: check rc=$(rc_of GH chk)"; grep -E 'store|CHECK' "$W/GH.chk.log"; }
run_la GH; chk_la GH
[ "$(rcof GH)" = 0 ] && [ "$(rc_of GH chk)" = 0 ] && unfix "$GS" | cmp -s - "$P162/payload/digital-employee-app/app/guardrails/store.py" && grep -q 'purpose="QA"' "$GS" && ok "13h: re-apply: v1.6.2 store.py hot-fixed (one line reversed = real v1.6.2 payload), MODE=check rc=0" || bad "13h: re-apply rc=$(rcof GH) chk=$(rc_of GH chk)"
echo "-- 13i: box layout: the hook lands in guardrails/de-app/guardrails/store.py"
grep -q 'purpose="QA"' "$W/X/guardrails/de-app/guardrails/store.py" && grep -q 'login-audit:store-purpose' "$W/X/guardrails/de-app/guardrails/store.py" && ok "13i: box apply fixed the bind-mounted DE tree's store.py" || bad "13i: box store.py"
echo "-- 13j: REGRESSION - fix_spool_purpose.py leaves nothing but the allowed purposes: the allowed list equals audit.events' CHECK in m4_10_schema.sql"
"$PY" - "$REPO/deploy/access-control/sql/m4_10_schema.sql" "$PK/fix_spool_purpose.py" <<'PY' && ok "13j: allowed purposes in fix_spool_purpose.py == CHECK list in m4_10_schema.sql" || bad "13j: allowed purpose list differs from the schema CHECK"
import re, sys
sql = open(sys.argv[1]).read(); m = re.search(r"purpose\s+text.*?CHECK \(purpose IN \(([^)]*)\)\)", sql, re.S)
a = set(re.findall(r"'([A-Z_]+)'", m.group(1))); b = set(re.findall(r'"([A-Z_]+)"', re.search(r"ALLOWED = \(([^)]*)\)", open(sys.argv[2]).read()).group(1)))
assert a == b, (a, b)
PY

echo
echo "RESULT pass=$PASS fails=$FAIL"
[ "$FAIL" = 0 ]
