#!/bin/bash
# medgemma-switch-1214 v2: builds the two deploy tarballs OUTSIDE the repo (never commit them - they contain the shared key file):
#   $OUT/deploy-medgemma-gw_v2.tgz      (32GB Mac mini: gw-32gb_v2/ + secret/gw.key)
#   $OUT/deploy-medgemma-trial_v2.tgz   (16GB Mac mini: trial-16gb_v2/ + payload/ (DE app of COMMIT) + secret/local_llm_key)
# The shared key is generated ONCE (openssl rand -hex 32) into $KEY_FILE (600, dir 700) and reused afterwards (same key file as v1: the running gateway keeps it).
# It is NEVER printed: only its fingerprint (first 8 hex of sha256 of the key) and the tarballs' sha256 are printed.  MANIFEST.sha256 lists the key file by hash only.
#   W (/workspace/medgemma-switch-1214)  OUT ($W/dist)  KEY_FILE ($W/secrets/gw.key)
#   COMMIT (HEAD; the DE payload is the git archive of that commit)  or  DE_SRC_DIR=<dir with app/ migrations/ Dockerfile requirements.txt requirements.lock.txt entrypoint.sh>
#   ALLOW_NO_LOCAL=1  only for script tests: accept a payload without the local_openai provider / without the audit-view sanitizer
# v2: the payload must also carry the audit-view sanitizer (app/audit/service.py sanitize_audit_entry) - the trial apply v2 stops without it.
# An existing tarball in $OUT is never overwritten (choose another OUT).  Runs on the build box (GNU or BSD tools).
set -eu
umask 022
HERE="$(cd "$(dirname "$0")" && pwd)"
W="${W:-/workspace/medgemma-switch-1214}"; OUT="${OUT:-$W/dist}"; KEY_FILE="${KEY_FILE:-$W/secrets/gw.key}"
GWT="deploy-medgemma-gw_v2"; TRT="deploy-medgemma-trial_v2"
sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
die(){ echo "[build] STOP: $*" >&2; exit 1; }
for t in "$GWT" "$TRT"; do [ -e "$OUT/$t.tgz" ] && die "$OUT/$t.tgz exists - not overwriting (use another OUT=...)"; done
STG="$(mktemp -d "${TMPDIR:-/tmp}/mg1214-build.XXXXXX")"
trap 'rm -rf "$STG"' EXIT      # the stage holds key copies: always removed
# ---------------------------------------------------------------- DE payload source
if [ -n "${DE_SRC_DIR:-}" ]; then
  SRC="$DE_SRC_DIR"; REV="dir:$(basename "$SRC")"
else
  R="$(git -C "$HERE" rev-parse --show-toplevel)"; REV="$(git -C "$R" rev-parse --short=7 "${COMMIT:-HEAD}")"
  mkdir -p "$STG/checkout"; git -C "$R" archive "$REV" services/digital-employee | tar xf - -C "$STG/checkout"; SRC="$STG/checkout/services/digital-employee"
fi
for f in app migrations Dockerfile requirements.txt requirements.lock.txt entrypoint.sh; do [ -e "$SRC/$f" ] || die "DE source $SRC has no $f"; done
[ -f "$SRC/app/privacy/disclosure_guard.py" ] && [ -f "$SRC/app/llm/prompt_policy.py" ] || die "DE source has no hide-model guard layer"
if ! { grep -q local_openai "$SRC/app/core/config.py" && grep -rqs local_openai "$SRC/app/llm"; }; then
  [ "${ALLOW_NO_LOCAL:-0}" = 1 ] || die "DE source ($REV) has no local_openai provider - package the commit that has it (COMMIT=...)"
  echo "[build] WARNING: payload without local_openai (ALLOW_NO_LOCAL=1, test only) - apply.sh on a site would STOP on it"
fi
if ! grep -q sanitize_audit_entry "$SRC/app/audit/service.py" 2>/dev/null; then
  [ "${ALLOW_NO_LOCAL:-0}" = 1 ] || die "DE source ($REV) has no audit-view sanitizer (app/audit/service.py sanitize_audit_entry) - package the commit that has it (COMMIT=...)"
  echo "[build] WARNING: payload without the audit-view sanitizer (ALLOW_NO_LOCAL=1, test only) - apply.sh v2 on a site would STOP on it"
fi
# ---------------------------------------------------------------- the shared key (once; never printed)
if [ ! -f "$KEY_FILE" ]; then
  mkdir -p "$(dirname "$KEY_FILE")"; chmod 700 "$(dirname "$KEY_FILE")"
  ( umask 077; openssl rand -hex 32 > "$KEY_FILE.tmp" ) && mv "$KEY_FILE.tmp" "$KEY_FILE" || die "openssl rand failed"
  echo "[build] new shared key generated in $KEY_FILE (600)"
else echo "[build] reusing the shared key $KEY_FILE"; fi
chmod 600 "$KEY_FILE"
grep -Eq '^[0-9a-f]{64}$' "$KEY_FILE" || die "$KEY_FILE is not a 64-hex key"
FP="$(python3 -I -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read().strip()).hexdigest()[:8])' "$KEY_FILE")"
put_key(){ mkdir -p "$1/secret"; chmod 700 "$1/secret"; ( umask 077; cp "$KEY_FILE" "$1/secret/$2" ); chmod 600 "$1/secret/$2"; }
manifest(){ ( cd "$1" && find . -type f ! -name MANIFEST.sha256 ! -name '*.pyc' | LC_ALL=C sort | while read -r f; do echo "$(sha "$f")  $f"; done > MANIFEST.sha256 ); }
# ---------------------------------------------------------------- 32GB gateway package
P="$STG/$GWT"; mkdir -p "$P"
( cd "$HERE/gw-32gb_v2" && tar cf - --exclude=__pycache__ --exclude='*.pyc' --exclude=VERSION . ) | tar xf - -C "$P"
for f in mg_gateway_v1.py probe-caps_v1.py apply-gw_v2.sh stop-gw_v1.sh rollback-gw_v1.sh py3-select_v2.sh; do [ -f "$P/$f" ] || die "gw-32gb_v2 has no $f"; done
put_key "$P" gw.key
echo "$GWT v2 (medgemma-switch-1214 @$REV; authenticated gateway 100.80.13.64:11712 -> oMLX 127.0.0.1:11711; python3 auto-selected (Xcode CLT or the oMLX bundled cpython); key fingerprint $FP)" > "$P/VERSION"
chmod 755 "$P"/*.sh "$P"/*.py; manifest "$P"      # MANIFEST lists every file incl. probe-caps_v1.py (key file by hash only)
# ---------------------------------------------------------------- 16GB trial package
P="$STG/$TRT"; mkdir -p "$P"
( cd "$HERE/trial-16gb_v2" && tar cf - --exclude=__pycache__ --exclude='*.pyc' --exclude=VERSION --exclude=payload . ) | tar xf - -C "$P"
for f in apply.sh start.sh wait.sh switch-llm_v2.sh rollback-medgemma-1214_v2.sh lib/de_health_v2.sh lib/mg_verify_v2.py lib/result_v2.py lib/mg_conn_v1.py lib/synth_v1.sh; do [ -f "$P/$f" ] || die "trial-16gb_v2 has no $f"; done
mkdir -p "$P/payload/de-app" "$P/payload/migrations" "$P/payload/de-build"
( cd "$SRC/app" && tar cf - --exclude=__pycache__ --exclude='*.pyc' . ) | tar xf - -C "$P/payload/de-app"
cp "$SRC"/migrations/*.sql "$P/payload/migrations/" 2>/dev/null || true
for f in Dockerfile requirements.txt requirements.lock.txt entrypoint.sh; do cp "$SRC/$f" "$P/payload/de-build/$f"; done
put_key "$P" local_llm_key
echo "$TRT v2 (medgemma-switch-1214 @$REV; LLM_PROVIDER=local_openai via the gateway, LOCAL_LLM_TOOLS default native, Azure = switch-llm_v2.sh azure; key fingerprint $FP)" > "$P/VERSION"
chmod 755 "$P"/*.sh; chmod -R u+rwX,go+rX "$P/payload" "$P/lib"; manifest "$P"
# ---------------------------------------------------------------- tarballs (600: they contain the key)
mkdir -p "$OUT"
for t in "$GWT" "$TRT"; do
  ( cd "$STG" && umask 077 && tar czf "$OUT/$t.tgz.tmp" --exclude=__pycache__ --exclude='*.pyc' "$t" ) && mv "$OUT/$t.tgz.tmp" "$OUT/$t.tgz"
  chmod 600 "$OUT/$t.tgz"
  ( cd "$OUT" && echo "$(sha "$t.tgz")  $t.tgz" > "$t.tgz.sha256" )
  cat "$OUT/$t.tgz.sha256"
done
echo "[build] key fingerprint $FP (both packages); payload $REV; tarballs in $OUT are 600 - they CONTAIN the key: copy them only to the two Mac minis"
