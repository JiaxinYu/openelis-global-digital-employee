#!/usr/bin/env bash
# Offline simulation of deploy-guardrails apply.sh (fake docker / docker-compose / curl, temp target dir; touches nothing real).
# usage: pkg_apply_sim.sh <deploy-guardrails.tgz> <base_fe_pre_branding> <base_fe_branding_live> [live_index_snapshot.html] [digital-mt-rename-pkg dir]
#   base_fe_pre_branding   : a fe-dist dir WITHOUT branding-cleanup (e.g. the trial-site-full fe-dist)
#   base_fe_branding_live  : a fe-dist dir WITH branding-cleanup applied (e.g. /workspace/branding-cleanup/sim/astai-trial/fe-dist)
set -u
TGZ="$(cd "$(dirname "${1:?tgz}")" && pwd)/$(basename "$1")"; PRE="${2:?}"; POST="${3:?}"; SNAP="${4:-}"; RENPKG="${5:-$(cd "$(dirname "$0")/../.." && pwd)/deploy/trial-macmini/digital-mt-rename-pkg}"
CHK="$(cd "$(dirname "$0")/../.." && pwd)/deploy/guardrails-package/check_widget_names.py"
W="$(mktemp -d)"; FAIL=0
ok(){ echo "  PASS $*"; }; bad(){ echo "  FAIL $*"; FAIL=$((FAIL+1)); }
mkdir -p "$W/bin" "$W/pkg"; tar xzf "$TGZ" -C "$W/pkg"
cat > "$W/bin/docker" <<'D'
#!/bin/sh
case "$*" in
  *"exec"*"psql"*" -c "*) echo "${FAKE_DB_OUT:-1}"; exit 0;;
  *"exec -i"*"psql"*) cat >/dev/null; exit 0;;
  *"exec"*"pg_database"*) echo 1; exit 0;;
  *"exec -i"*"python -"*) cat >/dev/null; echo 200; exit 0;;
  *"exec"*"internal/guard/status"*) echo 200; exit 0;;
  *"State.Running"*) echo true; exit 0;;
  *"inspect"*) echo healthy; exit 0;;
  *"exec"*"psql"*) echo "${FAKE_DB_OUT:-1}"; exit 0;;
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
case "$*" in *"/admin/guard/alerts"*|*"/rating/status"*) echo 401;; *) echo 200;; esac
D
chmod +x "$W/bin/"*
mk_target(){  # $1 name $2 fe base [$3 m3m4 result status, default success]
  T="$W/$1"; mkdir -p "$T/acl/sidecar" "$T/acl/nginx" "$T/logs" "$T/secrets" "$T/de-service/app" "$T/de-service/migrations"; : > "$T/compose.m3m4.yml"; echo "# bridge" > "$T/de_bridge.py"
  echo "m3m4-app" > "$T/de-service/app/marker.py"; echo "-- 003" > "$T/de-service/migrations/003_bridge_nonces.sql"; echo "# de_identity" > "$T/acl/nginx/de_identity.inc"; echo "m3m4-server" > "$T/acl/nginx/server.inc"
  [ "${3:-success}" = none ] || printf '{"status":"%s"}\n' "${3:-success}" > "$T/logs/deploy_m3m4_result.json"; echo "STATE=1" > "$T/.env"; chmod 600 "$T/.env"
  printf '#!/bin/sh\ndocker-compose -f compose.m3m4.yml up\n' > "$T/start.sh"; cp -R "$2" "$T/fe-dist"
}
run(){ # $1 target name -> log in $W/$1.log, rc in $W/$1.rc
  ( cd "$W" && PATH="$W/bin:$PATH" ASTAI_DIR="$W/$1" HOME="$W/home_$1" PROFILE=mac COMPOSE_LOG="$W/$1.compose" PUBLIC_URL=https://example.invalid bash "$W/pkg/deploy-guardrails/apply.sh" > "$W/$1.log" 2>&1; echo $? > "$W/$1.rc" )
}
check_m3m4_stack(){ # $1 target: compose order, DE build, tree replaced, M3/M4 files preserved
  T="$W/$1"
  grep -q -- '-f compose.mac.yml -f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml' "$W/$1.compose" && ok "$1: compose stack order acl -> m3m4 -> guardrails" || bad "$1: compose order wrong"
  grep -q 'build digital-employee-migrate digital-employee-api' "$W/$1.compose" && ok "$1: DE image built via digital-employee-migrate+api" || bad "$1: DE build missing"
  [ -f "$T/de-service/app/guardrails/engine.py" ] && [ -f "$T/de-service/migrations/005_weekly_rating.sql" ] && [ ! -e "$T/de-service/app/marker.py" ] && ok "$1: de-service build tree replaced with guardrails app+migrations" || bad "$1: de-service tree"
  [ -f "$T/acl/nginx/de_identity.inc" ] && ok "$1: M3/M4 de_identity.inc preserved" || bad "$1: de_identity.inc lost"
  [ -f "$T/compose.guardrails.yml" ] && ! grep -q '/app/app' "$T/compose.guardrails.yml" && ok "$1: mac overlay has no app bind-mount (image carries the code)" || bad "$1: overlay mounts app"
  [ ! -d "$T/.deploy.lock" ] && ok "$1: lock released" || bad "$1: lock left"
}
check_common(){ # $1 target: index.html only changed on asset-name lines; all refs exist; markers kept; bundle contents
  T="$W/$1"; fe="$T/fe-dist"
  [ -s "$W/$1.base.html" ] && diff <(sed "/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/d" "$W/$1.base.html") <(sed "/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/d" "$fe/index.html") | grep '^[<>]' | grep -vq 'assets/' && bad "$1: index.html changed outside asset references" || ok "$1: index.html edited only on asset references (manual patches intact)"
  for m in __DE_DISABLE_SSE__ astai-google-login_v2.js; do if grep -q "$m" "$W/$1.base.html"; then grep -q "$m" "$fe/index.html" && ok "$1: kept $m" || bad "$1: lost $m"; fi; done
  miss=0; for a in $(grep -oE 'assets/[A-Za-z0-9_.-]+\.(js|css)' "$fe/index.html" | sort -u); do [ -f "$fe/$a" ] || miss=1; done; [ $miss = 0 ] && ok "$1: all index.html references exist" || bad "$1: missing referenced asset"
  grep -lq 'width:112px' "$fe/$(grep -oE "assets/index-[A-Za-z0-9_.-]+\.css" "$fe/index.html" | head -1)" 2>/dev/null && ok "$1: launcher 112px (2x) in CSS" || bad "$1: launcher size not in CSS"
  grep -l 'de-guard-lock' "$fe"/assets/*.css >/dev/null 2>&1 && ok "$1: suspension lock style in bundle" || bad "$1: no lock style"
  grep -l 'de-rating' "$fe"/assets/*.css >/dev/null 2>&1 && ok "$1: weekly rating style in bundle" || bad "$1: no rating style"
  grep -lE 'GUARD_SUSPENDED|rating/status' "$fe"/assets/*.js >/dev/null 2>&1 && ok "$1: lock/rating code in JS bundle" || bad "$1: lock/rating code missing"
  (cd "$fe" && grep -lE "images/openelis_logo" $(grep -oE "assets/[A-Za-z0-9_.-]+\.js" index.html | sort -u) >/dev/null 2>&1) && bad "$1: bundle still references OpenELIS logo" || ok "$1: no OpenELIS logo reference in new bundle"
  python3 "$CHK" "$fe" --index >"$W/$1.names.json" && ok "$1: deployed bundle (index closure) has NO legacy assistant name / header subtitle, has 數位醫檢師 + Digital MT" || bad "$1: legacy name or subtitle in deployed bundle ($(python3 -c "import json;print([h['match'] for h in json.load(open('$W/$1.names.json'))['legacy_hits']][:5])" 2>/dev/null))"
  grep -rqF -e "OpenELIS Clinical Assistant" -e "OpenELIS 臨床檢驗助理" $(grep -oE 'assets/[A-Za-z0-9_.-]+\.(js|css)' "$fe/index.html" | sort -u | sed "s|^|$fe/|") && bad "$1: subtitle string present in referenced assets" || ok "$1: grep: no subtitle string (OpenELIS Clinical Assistant / OpenELIS 臨床檢驗助理) in referenced assets"
  [ -f "$fe/images/astai-header-logo-v1.png" ] && [ -f "$fe/images/astai-login-logo-v1.png" ] && ok "$1: astai logos present" || bad "$1: astai logos missing"
}
echo "== A: live = before branding-cleanup"
mk_target A "$PRE"; cp "$W/A/fe-dist/index.html" "$W/A.base.html"; run A
[ "$(cat "$W/A.rc")" = 0 ] && ok "A: apply rc=0" || { bad "A: apply rc=$(cat "$W/A.rc")"; tail -5 "$W/A.log"; }
grep -q 'branding-cleanup on target: NOT deployed' "$W/A.log" && ok "A: branding state detected (not deployed)" || bad "A: branding detection"
check_common A
check_m3m4_stack A
echo "== B: live = branding-cleanup deployed"
mk_target B "$POST"; cp "$W/B/fe-dist/index.html" "$W/B.base.html"; for f in images/favicon-16x16.png images/openelis_logo.png images/openelis_logo_full.png images/astai-favicon-blank-v1.png; do [ -f "$W/B/fe-dist/$f" ] && cp "$W/B/fe-dist/$f" "$W/B.keep.$(basename $f)"; done; run B
[ "$(cat "$W/B.rc")" = 0 ] && ok "B: apply rc=0" || { bad "B: apply rc=$(cat "$W/B.rc")"; tail -5 "$W/B.log"; }
grep -q 'branding-cleanup on target: deployed' "$W/B.log" && ok "B: branding state detected (deployed)" || bad "B: branding detection"
grep -q 'astai-branding-cleanup:begin' "$W/B/fe-dist/index.html" && ok "B: branding injection retained" || bad "B: branding injection lost"
for f in favicon-16x16.png openelis_logo.png openelis_logo_full.png astai-favicon-blank-v1.png; do [ -f "$W/B.keep.$f" ] && { cmp -s "$W/B.keep.$f" "$W/B/fe-dist/images/$f" && ok "B: images/$f unchanged (blank favicon / replaced logos kept)" || bad "B: images/$f changed"; }; done
check_common B
check_m3m4_stack B
echo "== A2: re-apply is idempotent (state applied)"
mkdir -p "$W/A.l1"; mv "$W/A.log" "$W/A.log.1"; rmdir "$W/A/.deploy.lock" 2>/dev/null; run A; grep -q 'already applied' "$W/A.log" && ok "A2: widget already applied" || bad "A2: not idempotent"
echo "== C: unknown live build -> front end skipped with WARN, server side proceeds"
mk_target C "$PRE"; sed -i.bak 's/index-CPqsb2Wb/index-UnknownXX/g' "$W/C/fe-dist/index.html"; cp "$W/C/fe-dist/index.html" "$W/C.base.html"; run C
[ "$(cat "$W/C.rc")" = 0 ] && ok "C: apply rc=0 (server side done)" || bad "C: rc=$(cat "$W/C.rc")"
grep -q 'WARN widget UI NOT updated' "$W/C.log" && ok "C: WARN printed" || bad "C: no WARN"
cmp -s "$W/C.base.html" "$W/C/fe-dist/index.html" && ok "C: index.html untouched" || bad "C: index.html modified"
if [ -n "$SNAP" ] && [ -f "$SNAP" ]; then
echo "== G: live = the REAL live index.html snapshot (branding deployed) + digital-mt-rename injection ALREADY deployed"
mk_target G "$POST"; cp "$SNAP" "$W/G/fe-dist/index.html"
( ASTAI_ROOT="$W/G" LOCK_MAX_WAIT_SEC=5 bash "$RENPKG/apply_digital_mt_rename.sh" >"$W/G.ren.log" 2>&1 ); grep -q 'astai-digital-mt-rename:begin' "$W/G/fe-dist/index.html" && ok "G: rename injection applied to the live snapshot (their apply script)" || { bad "G: could not apply rename pkg"; tail -3 "$W/G.ren.log"; }
cp "$W/G/fe-dist/index.html" "$W/G.base.html"; run G
[ "$(cat "$W/G.rc")" = 0 ] && ok "G: guardrails apply rc=0" || { bad "G: rc=$(cat "$W/G.rc")"; tail -5 "$W/G.log"; }
check_common G
awk '/astai-digital-mt-rename:begin/,/astai-digital-mt-rename:end/' "$W/G/fe-dist/index.html" | cmp -s - "$RENPKG/snippet.html" && ok "G: rename injection block byte-identical to its package snippet (coexists)" || bad "G: injection block changed"
grep -q 'astai-branding-cleanup:begin' "$W/G/fe-dist/index.html" && ok "G: branding injection kept" || bad "G: branding block lost"
( ASTAI_ROOT="$W/G" LOCK_MAX_WAIT_SEC=5 bash "$RENPKG/apply_digital_mt_rename.sh" >"$W/G.ren2.log" 2>&1 ); grep -q 'already applied' "$W/G.ren2.log" && ok "G: rename pkg re-apply after ours = 'already applied' (no conflict)" || bad "G: rename re-apply conflict"
echo "-- G rollback of OUR package keeps their injection, restores old file names"
( cd "$W" && PATH="$W/bin:$PATH" ASTAI_DIR="$W/G" HOME="$W/home_G" PROFILE=mac COMPOSE_LOG="$W/G.compose" PUBLIC_URL=https://example.invalid GUARD_LOCK_HELD=0 bash "$W/G/rollback-guardrails.sh" >"$W/G.rb.log" 2>&1 ); 
grep -q 'astai-digital-mt-rename:begin' "$W/G/fe-dist/index.html" && ok "G: rollback kept the rename injection" || bad "G: rollback dropped the rename injection"
python3 - "$W/G.base.html" "$W/G/fe-dist/index.html" <<'PYC' && ok "G: after rollback index.html is byte-identical to the pre-apply state" || bad "G: rollback index.html differs from pre-apply"
import sys; sys.exit(0 if open(sys.argv[1],'rb').read()==open(sys.argv[2],'rb').read() else 1)
PYC
echo "== H: ours first, THEN the rename pkg, THEN our rollback (injection added between apply and rollback must survive)"
mk_target H "$POST"; cp "$SNAP" "$W/H/fe-dist/index.html"; cp "$W/H/fe-dist/index.html" "$W/H.base.html"; run H
( ASTAI_ROOT="$W/H" LOCK_MAX_WAIT_SEC=5 bash "$RENPKG/apply_digital_mt_rename.sh" >"$W/H.ren.log" 2>&1 )
grep -q 'astai-digital-mt-rename:begin' "$W/H/fe-dist/index.html" && ok "H: rename pkg applied on top of ours" || bad "H: rename apply failed"
check_common H
( cd "$W" && PATH="$W/bin:$PATH" ASTAI_DIR="$W/H" HOME="$W/home_H" PROFILE=mac COMPOSE_LOG="$W/H.compose" PUBLIC_URL=https://example.invalid bash "$W/H/rollback-guardrails.sh" >"$W/H.rb.log" 2>&1 )
grep -q 'astai-digital-mt-rename:begin' "$W/H/fe-dist/index.html" && ok "H: our rollback kept the later injection" || bad "H: our rollback removed the later injection"
( ASTAI_ROOT="$W/H" LOCK_MAX_WAIT_SEC=5 bash "$RENPKG/rollback_digital_mt_rename.sh" >"$W/H.ren.rb.log" 2>&1 )
cmp -s "$W/H.base.html" "$W/H/fe-dist/index.html" && ok "H: after both rollbacks index.html == state before everything" || bad "H: final index.html differs from the original live snapshot"
fi
echo "== D: M3/M4 last result = failed -> STOP, nothing changed"
mk_target D "$PRE" failed_rolled_back; cp "$W/D/fe-dist/index.html" "$W/D.base.html"; run D
[ "$(cat "$W/D.rc")" != 0 ] && grep -q 'STOP: .*failed_rolled_back' "$W/D.log" && ok "D: STOP on failed M3/M4 result" || bad "D: did not stop"
cmp -s "$W/D.base.html" "$W/D/fe-dist/index.html" && [ -f "$W/D/de-service/app/marker.py" ] && [ ! -d "$W/D/.deploy.lock" ] && ok "D: nothing changed, lock released" || bad "D: state changed"
echo "== E: no result JSON (compose.m3m4.yml + oe_audit only) and dry_run_ok result -> proceeds"
mk_target E "$PRE" none; run E; [ "$(cat "$W/E.rc")" = 0 ] && grep -q 'relying on compose.m3m4.yml' "$W/E.log" && ok "E: marker fallback" || bad "E: fallback rc=$(cat "$W/E.rc")"
mk_target E2 "$PRE" dry_run_ok; run E2; [ "$(cat "$W/E2.rc")" = 0 ] && ok "E2: dry_run_ok result tolerated with WARN" || bad "E2"
echo "== F: build failure -> automatic rollback restores de-service, bridge, nginx, index.html, lock"
mk_target F "$PRE"; cp "$W/F/fe-dist/index.html" "$W/F.base.html"; cat > "$W/bin/docker-compose.fail" <<'D'
#!/bin/sh
case "$*" in *"build digital-employee"*) exit 1;; esac
exit 0
D
cp "$W/bin/docker-compose" "$W/bin/docker-compose.ok"; cp "$W/bin/docker-compose.fail" "$W/bin/docker-compose"; run F; cp "$W/bin/docker-compose.ok" "$W/bin/docker-compose"
[ "$(cat "$W/F.rc")" != 0 ] && grep -q 'automatic rollback' "$W/F.log" && ok "F: failure triggers rollback" || bad "F: no rollback (rc=$(cat "$W/F.rc"))"
[ -f "$W/F/de-service/app/marker.py" ] && [ ! -e "$W/F/de-service/app/guardrails" ] && ok "F: de-service restored to the M3/M4 tree" || bad "F: de-service not restored"
grep -qx '# bridge' "$W/F/de_bridge.py" && grep -qx 'm3m4-server' "$W/F/acl/nginx/server.inc" && ok "F: de_bridge.py + nginx include restored" || bad "F: files not restored"
cmp -s "$W/F.base.html" "$W/F/fe-dist/index.html" && ok "F: index.html as before" || bad "F: index.html differs"
[ ! -d "$W/F/.deploy.lock" ] && ok "F: lock released" || bad "F: lock left"
rm -rf "$W"; echo "RESULT fails=$FAIL"; [ $FAIL = 0 ]
