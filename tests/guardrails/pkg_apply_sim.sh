#!/usr/bin/env bash
# Offline simulation of deploy-guardrails apply.sh (fake docker / docker-compose / curl, temp target dir; touches nothing real).
# usage: pkg_apply_sim.sh <deploy-guardrails.tgz> <base_fe_pre_branding> <base_fe_branding_live>
#   base_fe_pre_branding   : a fe-dist dir WITHOUT branding-cleanup (e.g. the trial-site-full fe-dist)
#   base_fe_branding_live  : a fe-dist dir WITH branding-cleanup applied (e.g. /workspace/branding-cleanup/sim/astai-trial/fe-dist)
set -u
TGZ="$(cd "$(dirname "${1:?tgz}")" && pwd)/$(basename "$1")"; PRE="${2:?}"; POST="${3:?}"
W="$(mktemp -d)"; FAIL=0
ok(){ echo "  PASS $*"; }; bad(){ echo "  FAIL $*"; FAIL=$((FAIL+1)); }
mkdir -p "$W/bin" "$W/pkg"; tar xzf "$TGZ" -C "$W/pkg"
cat > "$W/bin/docker" <<'D'
#!/bin/sh
case "$*" in
  *"exec -i"*"psql"*) cat >/dev/null; exit 0;;
  *"exec"*"pg_database"*) echo 1; exit 0;;
  *"exec -i"*"python -"*) cat >/dev/null; echo 200; exit 0;;
  *"exec"*"internal/guard/status"*) echo 200; exit 0;;
  *"inspect"*) echo healthy; exit 0;;
  *"exec"*"psql"*) echo "${FAKE_DB_OUT:-1}"; exit 0;;
esac
exit 0
D
cat > "$W/bin/docker-compose" <<'D'
#!/bin/sh
exit 0
D
cat > "$W/bin/curl" <<'D'
#!/bin/sh
case "$*" in *"/admin/guard/alerts"*|*"/rating/status"*) echo 401;; *) echo 200;; esac
D
chmod +x "$W/bin/"*
mk_target(){  # $1 name $2 fe base
  T="$W/$1"; mkdir -p "$T/acl/sidecar" "$T/acl/nginx" "$T/logs" "$T/secrets"; : > "$T/compose.m3m4.yml"; echo "# bridge" > "$T/de_bridge.py"; echo "STATE=1" > "$T/.env"; chmod 600 "$T/.env"
  printf '#!/bin/sh\ndocker-compose -f compose.m3m4.yml up\n' > "$T/start.sh"; cp -R "$2" "$T/fe-dist"
}
run(){ # $1 target name -> log in $W/$1.log, rc in $W/$1.rc
  ( cd "$W" && PATH="$W/bin:$PATH" ASTAI_DIR="$W/$1" HOME="$W/home_$1" PROFILE=mac PUBLIC_URL=https://example.invalid bash "$W/pkg/deploy-guardrails/apply.sh" > "$W/$1.log" 2>&1; echo $? > "$W/$1.rc" )
}
check_common(){ # $1 target: index.html only changed on asset-name lines; all refs exist; markers kept; bundle contents
  T="$W/$1"; fe="$T/fe-dist"
  [ -s "$W/$1.base.html" ] && diff "$W/$1.base.html" "$fe/index.html" | grep '^[<>]' | grep -vq 'assets/' && bad "$1: index.html changed outside asset references" || ok "$1: index.html edited only on asset references (manual patches intact)"
  for m in __DE_DISABLE_SSE__ astai-google-login_v2.js; do if grep -q "$m" "$W/$1.base.html"; then grep -q "$m" "$fe/index.html" && ok "$1: kept $m" || bad "$1: lost $m"; fi; done
  miss=0; for a in $(grep -oE 'assets/[A-Za-z0-9_.-]+\.(js|css)' "$fe/index.html" | sort -u); do [ -f "$fe/$a" ] || miss=1; done; [ $miss = 0 ] && ok "$1: all index.html references exist" || bad "$1: missing referenced asset"
  grep -lq 'width:112px' "$fe/$(grep -oE "assets/index-[A-Za-z0-9_.-]+\.css" "$fe/index.html" | head -1)" 2>/dev/null && ok "$1: launcher 112px (2x) in CSS" || bad "$1: launcher size not in CSS"
  grep -l 'de-guard-lock' "$fe"/assets/*.css >/dev/null 2>&1 && ok "$1: suspension lock style in bundle" || bad "$1: no lock style"
  grep -l 'de-rating' "$fe"/assets/*.css >/dev/null 2>&1 && ok "$1: weekly rating style in bundle" || bad "$1: no rating style"
  grep -lE 'GUARD_SUSPENDED|rating/status' "$fe"/assets/*.js >/dev/null 2>&1 && ok "$1: lock/rating code in JS bundle" || bad "$1: lock/rating code missing"
  (cd "$fe" && grep -lE "images/openelis_logo" $(grep -oE "assets/[A-Za-z0-9_.-]+\.js" index.html | sort -u) >/dev/null 2>&1) && bad "$1: bundle still references OpenELIS logo" || ok "$1: no OpenELIS logo reference in new bundle"
  [ -f "$fe/images/astai-header-logo-v1.png" ] && [ -f "$fe/images/astai-login-logo-v1.png" ] && ok "$1: astai logos present" || bad "$1: astai logos missing"
}
echo "== A: live = before branding-cleanup"
mk_target A "$PRE"; cp "$W/A/fe-dist/index.html" "$W/A.base.html"; run A
[ "$(cat "$W/A.rc")" = 0 ] && ok "A: apply rc=0" || { bad "A: apply rc=$(cat "$W/A.rc")"; tail -5 "$W/A.log"; }
grep -q 'branding-cleanup on target: NOT deployed' "$W/A.log" && ok "A: branding state detected (not deployed)" || bad "A: branding detection"
check_common A
echo "== B: live = branding-cleanup deployed"
mk_target B "$POST"; cp "$W/B/fe-dist/index.html" "$W/B.base.html"; for f in images/favicon-16x16.png images/openelis_logo.png images/openelis_logo_full.png images/astai-favicon-blank-v1.png; do [ -f "$W/B/fe-dist/$f" ] && cp "$W/B/fe-dist/$f" "$W/B.keep.$(basename $f)"; done; run B
[ "$(cat "$W/B.rc")" = 0 ] && ok "B: apply rc=0" || { bad "B: apply rc=$(cat "$W/B.rc")"; tail -5 "$W/B.log"; }
grep -q 'branding-cleanup on target: deployed' "$W/B.log" && ok "B: branding state detected (deployed)" || bad "B: branding detection"
grep -q 'astai-branding-cleanup:begin' "$W/B/fe-dist/index.html" && ok "B: branding injection retained" || bad "B: branding injection lost"
for f in favicon-16x16.png openelis_logo.png openelis_logo_full.png astai-favicon-blank-v1.png; do [ -f "$W/B.keep.$f" ] && { cmp -s "$W/B.keep.$f" "$W/B/fe-dist/images/$f" && ok "B: images/$f unchanged (blank favicon / replaced logos kept)" || bad "B: images/$f changed"; }; done
check_common B
echo "== A2: re-apply is idempotent (state applied)"
mkdir -p "$W/A.l1"; mv "$W/A.log" "$W/A.log.1"; rmdir "$W/A/.deploy.lock" 2>/dev/null; run A; grep -q 'already applied' "$W/A.log" && ok "A2: widget already applied" || bad "A2: not idempotent"
echo "== C: unknown live build -> front end skipped with WARN, server side proceeds"
mk_target C "$PRE"; sed -i.bak 's/index-CPqsb2Wb/index-UnknownXX/g' "$W/C/fe-dist/index.html"; cp "$W/C/fe-dist/index.html" "$W/C.base.html"; run C
[ "$(cat "$W/C.rc")" = 0 ] && ok "C: apply rc=0 (server side done)" || bad "C: rc=$(cat "$W/C.rc")"
grep -q 'WARN widget UI NOT updated' "$W/C.log" && ok "C: WARN printed" || bad "C: no WARN"
cmp -s "$W/C.base.html" "$W/C/fe-dist/index.html" && ok "C: index.html untouched" || bad "C: index.html modified"
rm -rf "$W"; echo "RESULT fails=$FAIL"; [ $FAIL = 0 ]
