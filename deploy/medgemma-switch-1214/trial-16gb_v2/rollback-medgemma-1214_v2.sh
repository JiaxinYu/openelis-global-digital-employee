#!/bin/bash
# deploy-medgemma-trial_v2 rollback: back to the state before apply.sh (normally: Azure OpenAI, the code that ran before).
#   /bin/bash ~/astai-trial/rollback-medgemma-1214_v2.sh [<backup dir>]      (default: ~/astai-trial/backups/medgemma-switch-1214-latest)
# Restores: de-service tree, the DE image tag (pre-change image), and the package's own files to their pre-apply state (compose.local-llm-1214.yml,
#   compose.local-llm-fallback-1214.yml, local-llm-1214.env, secrets/local_llm_key: removed when they were not there before, restored otherwise;
#   switch-llm_v1.sh / rollback-medgemma-1214_v1.sh put back when they were there before; switch-llm_v2.sh removed unless it was there before);
#   recreates DE api + de-bridge with the compose files of the running stack (+ the overlays the api ran with before) and verifies:
#   image, provider env = before, env key set = before, root /health inside the api container "200 ok" (lib/de_health_v2.sh; never assistant_ready - the
#   root /health has no such field; v1 waited for it and always reported "FAIL ... (200 None)"), Azure config hashes unchanged, gateway untouched.
# Also accepts a backup dir written by deploy-medgemma-trial_v1 (its state.env has no v2 fields).
# Env files, secrets/llm_api_key, the existing compose files, gateway, proxy, ACL_MFA are never touched.  bash 3.2 compatible.  Never prints a secret.
set -u
umask 022
export PATH="/usr/local/bin:/opt/homebrew/bin:/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH"
SELF="$(cd "$(dirname "$0")" && pwd)"
T0="${ASTAI_DIR:-$HOME/astai-trial}"
[ -z "${DOCKER_HOST:-}" ] && [ -S "$HOME/.orbstack/run/docker.sock" ] && export DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
BK="${1:-$(cat "$T0/backups/medgemma-switch-1214-latest" 2>/dev/null)}"; [ -f "$BK/state.env" ] || { echo "[rollback] STOP: no backup state ($BK/state.env) - give the backup dir as argument"; exit 2; }
STATE_V=1; HEALTH_BEFORE=""; HAD_SW1=""; HAD_RB1=""; HAD_SW2=""
. "$BK/state.env"; T="${ASTAI_DIR:-$T}"; D="${DOCKER:-$D}"; DC="${COMPOSE_CMD:-$DC}"
SW="$T/switch-llm_v2.sh"; SW1="$T/switch-llm_v1.sh"; RB1="$T/rollback-medgemma-1214_v1.sh"
HLF=""; for f in "$SELF/lib/de_health_v2.sh" "$SELF/medgemma-1214-de_health_v2.sh" "$T/medgemma-1214-de_health_v2.sh"; do [ -f "$f" ] && { HLF="$f"; break; }; done
[ -n "$HLF" ] || { echo "[rollback] STOP: helper medgemma-1214-de_health_v2.sh not found next to this script - nothing was changed"; exit 2; }
. "$HLF"
DE_HEALTH=""
LOCK="$T/.deploy.lock"; HAVE_LOCK=0; BAD=0; W1="$(mktemp "${TMPDIR:-/tmp}/mg-rb.XXXXXX")"
say(){ echo "[rollback] $*"; }
sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
release(){ if [ "$HAVE_LOCK" = 1 ]; then rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; HAVE_LOCK=0; fi; rm -f "$W1" "$W1.a" "$W1.inv"; return 0; }
trap release EXIT
if [ "${OW_RB_LOCK_HELD:-0}" != 1 ]; then
  n=0; until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt "${LOCK_TRIES:-60}" ] && { say "deploy lock busy ($(cat "$LOCK/owner" 2>/dev/null)) - giving up"; exit 1; }; sleep "${LOCK_SLEEP:-10}"; done
  HAVE_LOCK=1; echo "rollback-medgemma-1214_v2 pid=$$" > "$LOCK/owner"
fi
health(){ $D inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null; }
dc(){ ( cd "$WD" && $DC -p "$PROJ" $EARGS $FARGS "$@" ); }
ctenv_val(){ $D inspect "$1" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n "s/^$2=//p" | head -1; }
invariants(){
  local f
  for f in $ENV_LIST $CF_LIST; do [ -f "$f" ] && echo "$(sha "$f")  $f"; done
  [ -f "$AZSEC" ] && echo "$(sha "$AZSEC")  secrets/llm_api_key"
  [ -f "$T/.env" ] && echo "$(sha "$T/.env")  .env"
  ( cd "$T" && find acl nginx-full.conf nginx-stable-* compose*.yml -type f ! -name '*.pyc' ! -name 'compose.local-llm-*' 2>/dev/null | LC_ALL=C sort | while read -r f; do echo "$(sha "$f")  $f"; done )
}
restore(){   # $1 HAD_x  $2 backup copy  $3 target  $4 mode
  if [ "$1" = yes ]; then cp -p "$2" "$3" && chmod "$4" "$3" || { say "ERROR: restore $3"; BAD=1; }
  else rm -f "$3" || { say "ERROR: remove $3"; BAD=1; }; fi
}
say "restoring from $BK (state v$STATE_V)"
rm -rf "${T:?}/${DEROOT:?}" && tar xzf "$BK/deroot.tgz" -C "$T" || { say "ERROR: de-service tree restore"; BAD=1; }
restore "$HAD_OV" "$BK/files/ov" "$OV" 644
restore "$HAD_FB" "$BK/files/fb" "$FB" 644
restore "$HAD_KN" "$BK/files/kn" "$KN" 644
restore "$HAD_SEC" "$BK/files/sec" "$SEC" 600
if [ "$STATE_V" = 2 ]; then
  restore "$HAD_SW1" "$BK/files/switch-llm_v1.sh" "$SW1" 755
  restore "$HAD_RB1" "$BK/files/rollback-medgemma-1214_v1.sh" "$RB1" 755
  restore "$HAD_SW2" "$BK/files/switch-llm_v2.sh" "$SW" 755
  [ "$HAD_SW1" = yes ] || [ "$HAD_RB1" = yes ] && say "v1 scripts put back as they were before the apply"
else
  [ "$HAD_OV" = yes ] || rm -f "$SW1"      # a v1 backup: same rule as rollback-medgemma-1214_v1.sh
fi
say "restoring the DE image tag"
$D tag "$PRE_TAG" "$IMG" || { say "ERROR: tag $PRE_TAG -> $IMG"; BAD=1; }
XARGS=""; for f in $PRE_EXTRA; do if [ -f "$f" ]; then XARGS="$XARGS -f $f"; else say "NOTE: overlay $f (active before) no longer exists - not used"; fi; done
say "recreating DE api + de-bridge with the compose files of the running stack${XARGS:+ + the overlays active before:$XARGS}"
dc $XARGS up -d --no-deps --force-recreate "$API_SVC" "$BR_SVC" >"$BK/rollback_up.log" 2>&1 || { say "ERROR: compose up (see $BK/rollback_up.log)"; BAD=1; }
for c in "$API_CT" "$BR_CT"; do i=0; while [ "$(health "$c")" != healthy ]; do i=$((i+1)); [ $i -gt "${HEALTH_TRIES:-60}" ] && { say "ERROR: $c not healthy after $((${HEALTH_TRIES:-60}*3)) s"; BAD=1; break; }; sleep 3; done; done
say "verification of the restored state:"
a="$($D image inspect -f '{{.Id}}' "$IMG" 2>/dev/null)"; [ "$a" = "$IMG_ID0" ] && say "  OK    image $IMG = pre-change image" || { say "  FAIL  image $IMG differs from the pre-change image"; BAD=1; }
for c in "$API_CT" "$BR_CT"; do [ "$($D inspect -f '{{.Image}}' "$c" 2>/dev/null)" = "$IMG_ID0" ] && say "  OK    $c runs the pre-change image" || { say "  FAIL  $c does not run the pre-change image"; BAD=1; }; done
p="$(ctenv_val "$API_CT" LLM_PROVIDER)"; [ "$p" = "$PROV_BEFORE" ] && say "  OK    DE api LLM_PROVIDER = before (${p:-<unset>})" || { say "  FAIL  DE api LLM_PROVIDER is '${p:-<unset>}', before '${PROV_BEFORE:-<unset>}'"; BAD=1; }
$D inspect "$API_CT" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' | LC_ALL=C sort > "$W1.a"
cmp -s "$W1.a" "$BK/api_env_names.before" && say "  OK    DE api env key set = before" || { say "  FAIL  DE api env key set differs"; BAD=1; }
invariants > "$W1.inv"; cmp -s "$W1.inv" "$BK/invariants.before" && say "  OK    Azure config / env / compose / acl / nginx files = before (sha256)" || { say "  FAIL  invariant files differ from before"; BAD=1; }
[ "$($D inspect -f '{{.Id}}' "$GW_CT" 2>/dev/null)" = "$GW_ID0" ] && say "  OK    gateway untouched (same container id)" || { say "  FAIL  gateway container changed"; BAD=1; }
# liveness of the restored api: root /health "200 ok" (model readiness is not a property of the rollback: Azure readiness shows in the site)
de_health_wait "${DE_HEALTH_TRIES:-20}"; r="$DE_HEALTH"
if de_health_ok "$r"; then say "  OK    DE api root /health 200 ok inside the container${HEALTH_BEFORE:+ (before the apply: $HEALTH_BEFORE)}"
elif [ -n "$HEALTH_BEFORE" ] && ! de_health_ok "$HEALTH_BEFORE" && [ "$(de_health_rank "$r")" -ge "$(de_health_rank "$HEALTH_BEFORE")" ]; then
  say "  OK    DE api root /health '$r' - not weaker than before the apply ('$HEALTH_BEFORE'; that state was already not 200 ok)"
else say "  FAIL  DE api root /health inside the container is '${r:-no answer}' (want 200 ok${HEALTH_BEFORE:+; before the apply: $HEALTH_BEFORE})"; BAD=1; fi
if [ "$BAD" = 0 ]; then say "ROLLBACK OK (provider ${PROV_BEFORE:-<unset>}; env / secrets/llm_api_key / compose files / ACL_MFA / database untouched)"; exit 0; fi
say "ROLLBACK FINISHED WITH ERRORS - see above"; exit 1
