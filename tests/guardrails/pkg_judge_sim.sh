#!/bin/bash
# Offline simulation of deploy-guardrails-judge apply.sh / rollback-judge.sh / judge-switch.sh (fake docker / docker-compose / curl, temp target dirs; touches nothing real, no network).
# usage: pkg_judge_sim.sh <deploy-guardrails-judge-v1.6.0.tgz> <deploy-guardrails-v1.5.1.tgz>
set -u
TGZ="$(cd "$(dirname "${1:?judge tgz}")" && pwd)/$(basename "$1")"; BASETGZ="$(cd "$(dirname "${2:?v1.5.1 tgz}")" && pwd)/$(basename "$2")"
SRC="$(cd "$(dirname "$0")/../.." && pwd)/deploy/guardrails-judge-package"
W="$(mktemp -d)"; FAIL=0; PASS=0
ok(){ echo "  PASS $*"; PASS=$((PASS+1)); }; bad(){ echo "  FAIL $*"; FAIL=$((FAIL+1)); }
sha(){ sha256sum "$1" | cut -d' ' -f1; }
mkdir -p "$W/bin" "$W/pkg" "$W/base"; tar xzf "$TGZ" -C "$W/pkg"; tar xzf "$BASETGZ" -C "$W/base"
PK="$W/pkg/deploy-guardrails-judge"; BASEAPP="$W/base/deploy-guardrails/payload/digital-employee-app/app"
cat > "$W/bin/docker" <<'D'
#!/bin/sh
# fake docker: health / status answers are driven by the target's .env (GUARD_LLM_JUDGE) and FAKE_* variables
flag(){ v=$(sed -n 's/^GUARD_LLM_JUDGE=//p' "$ASTAI_DIR/.env" 2>/dev/null | tail -1); case "$v" in 1|true|on) echo true;; *) echo false;; esac; }
case "$*" in
  *"internal/guard/status"*"active="*) echo "enabled=$(flag) active=false"; exit 0;;
  *"internal/guard/status"*) if [ -n "${FAKE_STATUS_WRONG:-}" ]; then if [ "$(flag)" = true ]; then echo false; else echo true; fi; else flag; fi; exit 0;;
  *"Config.Image"*) echo "oe-full-digital-employee-api:latest"; exit 0;;
  *"State.Running"*) echo true; exit 0;;
  *"Health.Status"*) echo healthy; exit 0;;
esac
exit 0
D
cat > "$W/bin/docker-compose" <<'D'
#!/bin/sh
echo "$*" >> "${COMPOSE_LOG:-/dev/null}"
case "$*" in *build*) [ -n "${FAKE_BUILD_FAIL:-}" ] && exit 1;; esac
exit 0
D
cat > "$W/bin/curl" <<'D'
#!/bin/sh
echo 200
D
chmod +x "$W/bin/"*
mk_target(){   # $1 name [$2 profile mac|box]
  T="$W/$1"; P="${2:-mac}"; if [ "$P" = box ]; then A="$T/guardrails/de-app"; else A="$T/de-service/app"; fi
  mkdir -p "$A" "$T/logs" "$T/acl/sidecar"; cp -R "$BASEAPP/." "$A/"; cp "$W/base/deploy-guardrails/compose.guardrails.yml" "$T/compose.guardrails.yml"
  printf 'OE_SIM=1\nGUARD_STATUS_TOKEN=fake-sim-token-not-a-secret\nLLM_API_KEY_FILE=/nonexistent\n' > "$T/.env"; chmod 600 "$T/.env"
  printf '{"version":"1.5.1","status":"ok"}\n' > "$T/logs/guardrails_result.json"
}
snap(){ ( cd "$1" && find . -type f ! -path './backups/*' ! -path './logs/guardrails_judge*' ! -path './.deploy.lock/*' ! -name 'judge-switch.sh' ! -name 'rollback-judge.sh' ! -name '.guardrails_judge_version' | LC_ALL=C sort | while read -r f; do printf '%s %s\n' "$(sha "$f")" "$f"; done ); }
run(){ # $1 target name, extra env via caller; -> $W/$1.log / .rc
  ( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/$1" HOME="$W/home_$1" PROFILE="${PROF:-mac}" ${DOCKER_ENV:-} COMPOSE_LOG="$W/$1.compose" PUBLIC_URL=https://example.invalid HEALTH_TRIES=2 HEALTH_SLEEP=0 \
      /bin/bash "$PK/apply.sh" > "$W/$1.log" 2>&1; echo $? > "$W/$1.rc" )
}
envf(){ sed -n 's/^GUARD_LLM_JUDGE=//p' "$W/$1/.env" | tail -1; }
all_new(){ n=0; while read -r sum rel; do [ -n "$sum" ] || continue; case "$rel" in app/*) f="$W/$1/$2/${rel#app/}";; *) f="$W/$1/$rel";; esac; [ -f "$f" ] && [ "$(sha "$f")" = "$sum" ] || n=$((n+1)); done < "$PK/NEW_v1.6.0.sha256"; echo $n; }
all_base(){   # compare with the REAL v1.5.1 package files (not with our own lists): replaced files identical to the base tgz, added files absent
  n=0; while read -r kind rel; do [ -n "$kind" ] || continue
    case "$rel" in app/*) f="$W/$1/$2/${rel#app/}"; b="$BASEAPP/${rel#app/}";; *) f="$W/$1/$rel"; b="$W/base/deploy-guardrails/$rel";; esac
    if [ "$kind" = R ]; then [ -f "$f" ] && [ "$(sha "$f")" = "$(sha "$b")" ] || n=$((n+1)); else [ ! -e "$f" ] || n=$((n+1)); fi
  done < "$PK/FILES.list"; echo $n; }

echo "== 0: tarball integrity (MANIFEST.sha256) and contents"
( cd "$PK" && sha256sum -c MANIFEST.sha256 >"$W/manifest.out" 2>&1 ) && ok "MANIFEST.sha256 verifies ($(wc -l < "$PK/MANIFEST.sha256" | tr -d ' ') files)" || bad "MANIFEST.sha256 check"
[ "$(cat "$PK/VERSION")" = 1.6.0 ] && [ "$(cat "$PK/BASE_VERSION")" = 1.5.1 ] && ok "VERSION 1.6.0 on BASE_VERSION 1.5.1" || bad "VERSION files"
[ "$(sha256sum "$BASETGZ" | cut -d' ' -f1)" = f04c1c8b8e2589ab045f7df08e5b10ee0384c4d8149b4f43d7446416192155fa ] && ok "base tgz is the v1.5.1 package (sha256 f04c1c8b...55fa)" || bad "base tgz sha"
echo "   MANIFEST:"; sed 's/^/     /' "$PK/MANIFEST"
[ "$(ls "$W/pkg")" = deploy-guardrails-judge ] && ok "single top-level directory" || bad "layout"
echo "== 1: apply on a v1.5.1 base (mac), default = judge OFF"
mk_target m1; snap "$W/m1" > "$W/m1.before"; run m1
[ "$(cat "$W/m1.rc")" = 0 ] && ok "apply rc=0" || { bad "apply rc=$(cat "$W/m1.rc")"; tail -8 "$W/m1.log"; }
[ "$(all_new m1 de-service/app)" = 0 ] && ok "every replaced/added file == v1.6.0 sha256" || bad "files differ from NEW list"
[ "$(envf m1)" = 0 ] && ok ".env GUARD_LLM_JUDGE=0 (OFF)" || bad ".env flag = '$(envf m1)'"
grep -q '^OE_SIM=1$' "$W/m1/.env" && grep -q '^GUARD_STATUS_TOKEN=' "$W/m1/.env" && [ "$(stat -c %a "$W/m1/.env" 2>/dev/null || stat -f %Lp "$W/m1/.env")" = 600 ] && ok ".env: other lines kept, mode 600" || bad ".env other lines / mode"
grep -q 'GUARD_LLM_JUDGE=${GUARD_LLM_JUDGE:-0}' "$W/m1/compose.guardrails.yml" && ok "compose override has GUARD_LLM_JUDGE=\${GUARD_LLM_JUDGE:-0}" || bad "compose override"
[ "$(cat "$W/m1/.guardrails_judge_version")" = 1.6.0 ] && [ -x "$W/m1/judge-switch.sh" ] && [ -x "$W/m1/rollback-judge.sh" ] && ok "marker + judge-switch.sh + rollback-judge.sh installed" || bad "installed helpers"
grep -q 'build digital-employee-migrate digital-employee-api' "$W/m1.compose" && grep -q 'up -d --no-deps --no-build --force-recreate digital-employee-api' "$W/m1.compose" && ok "mac: DE image rebuilt, DE api recreated" || bad "compose calls"
! grep -E 'de-bridge|access-gateway|nginx' "$W/m1.compose" >/dev/null && ok "only the DE api was touched (no bridge / gateway / nginx)" || bad "other services touched"
! grep -q 'fake-sim-token' "$W/m1.log" && ok "log does not contain the token" || bad "token printed"
BKD="$(ls -d "$W"/m1/backups/pre-judge-* | head -1)"
[ -f "$BKD/files/app/guardrails/engine.py" ] && [ "$(sha "$BKD/files/app/guardrails/engine.py")" = "$(sha "$BASEAPP/guardrails/engine.py")" ] && ok "backup holds the v1.5.1 engine.py" || bad "backup content"
[ ! -d "$W/m1/.deploy.lock" ] && grep -q '"status":"ok"' "$W/m1/logs/guardrails_judge_result.json" && ok "lock released, result JSON ok" || bad "lock/result"
grep -q '"version":"1.5.1"' "$W/m1/logs/guardrails_result.json" && ok "v1.5.1 result JSON untouched" || bad "v1.5.1 result JSON changed"
echo "== 2: JUDGE=on at apply time"
mk_target m2; DOCKER_ENV="JUDGE=on" run m2
[ "$(cat "$W/m2.rc")" = 0 ] && [ "$(envf m2)" = 1 ] && grep -q 'judge flag: 1' "$W/m2.log" && ok "JUDGE=on -> .env GUARD_LLM_JUDGE=1, health check confirmed enabled=true" || { bad "JUDGE=on (rc=$(cat "$W/m2.rc") flag=$(envf m2))"; tail -5 "$W/m2.log"; }
mk_target m2b; DOCKER_ENV="JUDGE=maybe" run m2b; [ "$(cat "$W/m2b.rc")" != 0 ] && [ -z "$(envf m2b)" ] && ok "invalid JUDGE value rejected before any change" || bad "JUDGE=maybe accepted"
echo "== 3: base sha256 mismatch -> abort, nothing changed"
mk_target m3; echo "# local hotfix" >> "$W/m3/de-service/app/guardrails/engine.py"; snap "$W/m3" > "$W/m3.before"; run m3; snap "$W/m3" > "$W/m3.after"
[ "$(cat "$W/m3.rc")" != 0 ] && grep -q 'sha256 mismatch' "$W/m3.log" && grep -q 'guardrails/engine.py' "$W/m3.log" && ok "STOP with sha256 mismatch naming the file" || bad "no stop"
cmp -s "$W/m3.before" "$W/m3.after" && [ ! -d "$W/m3/backups" ] && [ ! -d "$W/m3/.deploy.lock" ] && [ ! -e "$W/m3/.guardrails_judge_version" ] && [ -z "$(envf m3)" ] && ok "no file changed (tree snapshot identical), no backup, no lock, no flag" || bad "state changed"
[ ! -s "$W/m3.compose" ] 2>/dev/null && ok "no docker-compose call" || bad "compose called"
mk_target m3b; rm -f "$W/m3b/compose.guardrails.yml"; run m3b; [ "$(cat "$W/m3b.rc")" != 0 ] && grep -q 'v1.5.1 is not deployed' "$W/m3b.log" && ok "v1.5.1 not deployed -> STOP" || bad "missing compose.guardrails.yml accepted"
mk_target m3c; run m3c; cp "$W/m3c/de-service/app/guardrails/judge.py" "$W/judge.keep"; echo "#" >> "$W/m3c/de-service/app/guardrails/engine.py"; rm -rf "$W/m3c/.deploy.lock"; run m3c; [ "$(cat "$W/m3c.rc")" != 0 ] && grep -q 'sha256 mismatch' "$W/m3c.log" && ok "v1.6.0 target with a locally modified file -> STOP" || bad "modified v1.6.0 accepted"
echo "== 4: re-apply is idempotent; flag switch"
snap "$W/m1" > "$W/m1.s1"; : > "$W/m1.compose"; run m1
[ "$(cat "$W/m1.rc")" = 0 ] && grep -q 'already v1.6.0' "$W/m1.log" && ok "second apply: already v1.6.0" || bad "not idempotent (rc=$(cat "$W/m1.rc"))"
snap "$W/m1" > "$W/m1.s2"; cmp -s "$W/m1.s1" "$W/m1.s2" && [ ! -s "$W/m1.compose" ] && ok "tree unchanged, no build, no container recreate" || bad "idempotent run changed things"
DOCKER_ENV="JUDGE=on" run m1; [ "$(envf m1)" = 1 ] && grep -q -- '--force-recreate digital-employee-api' "$W/m1.compose" && ! grep -qE '(^| )build ' "$W/m1.compose" && ok "re-apply with JUDGE=on flips the flag (recreate only, no build)" || bad "flag flip on re-apply"
PATHX="$W/bin:$PATH"; sw(){ env PATH="$PATHX" ASTAI_DIR="$W/m1" HOME="$W/home_m1" PROFILE=mac COMPOSE_LOG="$W/m1.compose" HEALTH_TRIES=2 HEALTH_SLEEP=0 /bin/bash "$W/m1/judge-switch.sh" "$@" 2>&1; }
sw off > "$W/sw_off.log"; tail -1 "$W/sw_off.log" | grep -q "judge off: OK" && [ "$(envf m1)" = 0 ] && ok "judge-switch.sh off -> flag 0, live enabled=false" || { bad "switch off"; cat "$W/sw_off.log"; }
sw on | grep -q 'judge on: OK' && [ "$(envf m1)" = 1 ] && ok "judge-switch.sh on -> flag 1, live enabled=true" || bad "switch on"
sw status | grep -q 'GUARD_LLM_JUDGE=1' && ok "judge-switch.sh status" || bad "switch status"
echo "== 5: health check failure -> automatic rollback to v1.5.1"
mk_target m5; snap "$W/m5" > "$W/m5.before"; DOCKER_ENV="FAKE_STATUS_WRONG=1 JUDGE=on" run m5
[ "$(cat "$W/m5.rc")" != 0 ] && grep -q 'automatic rollback' "$W/m5.log" && ok "failure triggers automatic rollback" || { bad "no rollback (rc=$(cat "$W/m5.rc"))"; tail -6 "$W/m5.log"; }
[ "$(all_base m5 de-service/app)" = 0 ] && ok "every file sha256 == v1.5.1 package file; added files removed" || bad "files not back to v1.5.1"
snap "$W/m5" > "$W/m5.after"; cmp -s "$W/m5.before" "$W/m5.after" && ok "whole tree identical to the pre-apply snapshot" || { bad "tree differs from pre-apply"; diff "$W/m5.before" "$W/m5.after" | head -5; }
[ -z "$(envf m5)" ] && [ ! -e "$W/m5/.guardrails_judge_version" ] && [ ! -e "$W/m5/judge-switch.sh" ] && [ ! -d "$W/m5/.deploy.lock" ] && ok "flag removed from .env, marker + switch removed, lock released" || bad "leftovers"
grep -q 'verified:' "$W/m5.log" && grep -q '"status":"rolled_back"' "$W/m5/logs/guardrails_judge_result.json" && ok "rollback verified itself; result JSON rolled_back" || bad "rollback verification / result"
mk_target m5b; snap "$W/m5b" > "$W/m5b.before"; DOCKER_ENV="FAKE_BUILD_FAIL=1" run m5b; snap "$W/m5b" > "$W/m5b.after"
[ "$(cat "$W/m5b.rc")" != 0 ] && grep -q 'automatic rollback' "$W/m5b.log" && cmp -s "$W/m5b.before" "$W/m5b.after" && ok "image build failure -> automatic rollback, tree identical to v1.5.1 state" || bad "build failure handling"
echo "== 6: rollback-judge.sh after a successful apply (JUDGE=on, so the flag line must be removed too)"
mk_target m6; DOCKER_ENV="JUDGE=on" run m6
( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/m6" HOME="$W/home_m6" PROFILE=mac COMPOSE_LOG="$W/m6.compose" PUBLIC_URL=https://example.invalid HEALTH_TRIES=2 HEALTH_SLEEP=0 /bin/bash "$W/m6/rollback-judge.sh" > "$W/m6.rb.log" 2>&1; echo $? > "$W/m6.rb.rc" )
[ "$(cat "$W/m6.rb.rc")" = 0 ] && grep -q 'verified: .* sha256-identical to v1.5.1' "$W/m6.rb.log" && ok "rollback-judge.sh rc=0 and printed its verification" || { bad "rollback rc=$(cat "$W/m6.rb.rc")"; tail -5 "$W/m6.rb.log"; }
[ "$(all_base m6 de-service/app)" = 0 ] && ok "per-file sha256 back to the v1.5.1 package (independent check against the base tgz)" || bad "per-file check"
mk_target m6ref
snap "$W/m6" | LC_ALL=C sort > "$W/m6.after"; snap "$W/m6ref" | LC_ALL=C sort > "$W/m6ref.snap"; diff <(grep -v 'guardrails_result.json\|\.env' "$W/m6.after") <(grep -v 'guardrails_result.json\|\.env' "$W/m6ref.snap") >/dev/null && ok "tree (excluding .env/logs) identical to a pristine v1.5.1 target" || bad "tree differs from pristine v1.5.1"
[ -z "$(envf m6)" ] && grep -q '^OE_SIM=1$' "$W/m6/.env" && ok ".env: judge line gone, other lines kept" || bad ".env after rollback"
echo "== 7: syntax / bash 3.2 compatibility"
for f in "$SRC/apply.sh" "$SRC/make-judge-package.sh" "$PK/apply.sh"; do /bin/bash -n "$f" && ok "bash -n $(basename "$(dirname "$f")")/$(basename "$f")" || bad "syntax $f"; done
for t in rollback-judge.sh.tpl judge-switch.sh.tpl; do sed -e 's|@TARGET@|/tmp/x|' -e 's|@PROFILE@|mac|' "$PK/$t" > "$W/$t.sh"; /bin/bash -n "$W/$t.sh" && ok "bash -n $t (rendered)" || bad "syntax $t"; done
[ "$(head -1 "$PK/apply.sh")" = '#!/bin/bash' ] && ok "apply.sh shebang is /bin/bash" || bad "shebang"
LINT='declare -A|typeset -A|local -n|mapfile|readarray|\$\{[A-Za-z_0-9]+(,,|\^\^|,|\^)\}|&>>|\|&|coproc|\[\[ -v |\$EPOCHSECONDS|\$EPOCHREALTIME|printf .*%\(|;&|;;&|\$\{!|\$BASH_VERSINFO\[0\] *>=? *4|wait -n|read -[a-zA-Z]*i |globstar|lastpipe'
found=""; for f in "$PK/apply.sh" "$PK/rollback-judge.sh.tpl" "$PK/judge-switch.sh.tpl"; do grep -nE "$LINT" "$f" | grep -v '^[0-9]*:#' && found=1; done
[ -z "$found" ] && ok "no bash-4-only syntax (associative arrays, mapfile/readarray, \${var,,} \${var^^}, &>>, |&, coproc, [[ -v, wait -n ...)" || bad "bash 4 syntax found"
command -v shellcheck >/dev/null 2>&1 && { shellcheck -s bash -S warning "$PK/apply.sh" >"$W/sc.out" 2>&1 && ok "shellcheck clean (warning level)" || { echo "  INFO shellcheck findings:"; head -20 "$W/sc.out"; }; } || echo "  INFO shellcheck not installed: grep-based bash 3.2 lint above"
[ -n "${BASH32:-}" ] && [ -x "$BASH32" ] && { "$BASH32" -n "$PK/apply.sh" && ok "bash 3.2 binary ($BASH32) -n apply.sh" || bad "bash 3.2 syntax"; } || echo "  INFO no bash 3.2 binary available (set BASH32=/path/to/bash-3.2 to also run its parser)"
echo "== 8: box profile (staged copy under guardrails/de-app, no image build)"
mk_target b1 box; PROF=box DOCKER_ENV="DOCKER=docker COMPOSE_CMD=docker-compose" run b1
[ "$(cat "$W/b1.rc")" = 0 ] && [ "$(all_new b1 guardrails/de-app)" = 0 ] && [ "$(envf b1)" = 0 ] && ok "box: apply rc=0, files in guardrails/de-app == v1.6.0, flag OFF" || { bad "box apply (rc=$(cat "$W/b1.rc"))"; tail -5 "$W/b1.log"; }
! grep -qE '(^| )build ' "$W/b1.compose" && grep -q 'compose.guardrails.box.yml' "$W/b1.compose" && ok "box: no image build; stack includes compose.guardrails.box.yml" || bad "box compose calls"
( cd "$W" && env PATH="$W/bin:$PATH" ASTAI_DIR="$W/b1" PROFILE=box DOCKER=docker COMPOSE_CMD=docker-compose COMPOSE_LOG="$W/b1.compose" PUBLIC_URL=https://example.invalid HEALTH_TRIES=2 HEALTH_SLEEP=0 /bin/bash "$W/b1/rollback-judge.sh" > "$W/b1.rb.log" 2>&1 ); [ "$(all_base b1 guardrails/de-app)" = 0 ] && grep -q 'verified:' "$W/b1.rb.log" && ok "box: rollback verified back to v1.5.1" || bad "box rollback"
echo "== 9: DRY_RUN changes nothing"
mk_target d1; snap "$W/d1" > "$W/d1.before"; DOCKER_ENV="DRY_RUN=1" run d1; snap "$W/d1" > "$W/d1.after"
[ "$(cat "$W/d1.rc")" = 0 ] && grep -q 'DRY_RUN complete: nothing modified' "$W/d1.log" && cmp -s "$W/d1.before" "$W/d1.after" && [ ! -d "$W/d1/backups" ] && [ ! -s "$W/d1.compose" ] && ok "DRY_RUN: plan printed, nothing modified" || bad "DRY_RUN"
echo "RESULT pass=$PASS fails=$FAIL"
rm -rf "$W"; [ $FAIL = 0 ]
