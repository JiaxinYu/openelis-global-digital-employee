#!/bin/bash
# deploy-medgemma-trial_v2 / apply.sh: switch the Digital MT (數位醫檢師) on the 16GB Mac mini trial site from Azure OpenAI to our own MedGemma 2
# (LLM_PROVIDER=local_openai -> authenticated gateway http://100.80.13.64:11712/v1 on the 32GB Mac mini).   Synthetic data only.  Never prints a secret.
#   cd ~ && echo "<sha256>  deploy-medgemma-trial_v2.tgz" | shasum -a 256 -c - && tar xzf deploy-medgemma-trial_v2.tgz && DRY_RUN=1 /bin/bash deploy-medgemma-trial_v2/apply.sh   (read-only preflight)
#   /bin/bash deploy-medgemma-trial_v2/start.sh && /bin/bash deploy-medgemma-trial_v2/wait.sh 420                                                                (apply in the background, nohup)
# v2 (after the v1 run on the real site, 2026-12-14):
#   - in-container health = lib/de_health_v2.sh: root /health "200 ok" (liveness).  v1 waited for assistant_ready there, a field the root /health never has
#     ("200 None" on every image) -> false FAIL + automatic rollback.  Model readiness (assistant_ready true) is checked ONLY through the site (lib/mg_verify_v2.py).
#   - the DE payload sanitizes every audit view (also the administrator one): no provider / model / host names.
#   - LOCAL_LLM_TOOLS default native (env LOCAL_LLM_TOOLS overrides; an existing local-llm-1214.env wins and is reported in a NOTE).
#   - applies cleanly over the leftovers of a v1 run (knob file / overlay / key / switch-llm_v1.sh / rollback-medgemma-1214_v1.sh / stale image tags);
#     the v1 scripts are backed up into the new backup dir and removed (a stale v1 rollback cannot be used by accident; every rollback puts them back).
# What it changes (and nothing else):
#   DE api + de-bridge : de-service/app replaced by payload/de-app, DE image rebuilt (layer cache) and re-tagged; api + bridge recreated.
#   files in ~/astai-trial : secrets/local_llm_key (600, from the package), local-llm-1214.env (non-secret LOCAL_LLM_* knobs; NEVER the key; kept when present),
#               compose.local-llm-1214.yml (overlay), switch-llm_v2.sh, rollback-medgemma-1214_v2.sh, medgemma-1214-de_health_v2.sh (helper of both);
#               switch-llm_v1.sh / rollback-medgemma-1214_v1.sh removed (copies in the backup dir).
# What it never touches: .env / every env file, secrets/llm_api_key, every existing compose file (incl. owasp + mfa overlays), Azure settings, ACL_MFA, gateway, proxy, front end, nginx, acl/.
#   (checked: sha256 of all of them before == after).   Azure stays the code default: removing the overlay (switch-llm_v2.sh azure) is the one-command rollback.
#   Database: two throw-away SYNTHETIC accounts (mg1214_t1_<random>, mg1214_adm_<random>) are created for the verification and deleted again; append-only audit rows stay.
# Connectivity preflight: a throw-away container of the ALREADY deployed DE image (no pull, no new image) on the DE network calls the gateway with the package key
#   (mounted read-only; never echoed): unauthenticated 401, GET /models 200, 1-token synthetic chat 200.  Unreachable -> STOP, nothing changed, fallback advice (RUNBOOK section 6).
# bash 3.2 + BSD userland compatible (no mapfile / assoc arrays / ${x,,} / tail --pid / sed -i / readlink -f / timeout / date -d / stat -c).  Run it with /bin/bash (also from zsh).
# Env (optional): DRY_RUN=1  ASTAI_DIR (~/astai-trial)  OW_BG=1 (start.sh)  LOCK_TRIES (60 x 10 s)  LOCK_SLEEP  FORCE_AGAIN=1  UNIT_NAME (Microbiology)  ALLOW_MFA_ON=1
#   LOCAL_LLM_BASE_URL (http://100.80.13.64:11712/v1)  LOCAL_LLM_MODEL  LOCAL_LLM_TIMEOUT_SECONDS (75)  LOCAL_LLM_TOOLS (native)   - written to a NEW local-llm-1214.env
#   INJECT_FAIL=build|conn|api-health|verify|signal|synth  (rollback tests only)   HEALTH_TRIES (60 x 3 s)  DE_HEALTH_TRIES (20)  DE_HEALTH_SLEEP (3)  MG_READY_WAIT (120 s)
#   Simulation knobs: DOCKER, COMPOSE_CMD, GW_CT/API_CT/BR_CT/DB_CT, APPREL, FRONT_URL (http://127.0.0.1:18082), PY3 (python3)
set -u
DRY_RUN="${DRY_RUN:-0}"; INJECT_FAIL="${INJECT_FAIL:-}"
HERE="$(cd "$(dirname "$0")" && pwd)"; PY3="${PY3:-python3}"
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
VERSION="$(head -1 "$HERE/VERSION" 2>/dev/null)"
GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; BR_CT="${BR_CT:-oe-full-de-bridge-1}"; DB="${DB_CT:-oe-full-db.openelis.org-1}"
export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH"
[ -z "${DOCKER_HOST:-}" ] && [ -S "$HOME/.orbstack/run/docker.sock" ] && export DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
T="${ASTAI_DIR:-$HOME/astai-trial}"; D="${DOCKER:-docker}"
if [ -n "${COMPOSE_CMD:-}" ]; then DC="$COMPOSE_CMD"; elif docker compose version >/dev/null 2>&1; then DC="docker compose"; else DC="docker-compose"; fi
APPREL="${APPREL:-de-service/app}"; DEROOT="$(dirname "$APPREL")"; FRONT_URL="${FRONT_URL:-http://127.0.0.1:18082}"
# ---- the env contract (non-secret values; the key travels only as a file)
TOOLS_DEFAULT=native
L_BASE="${LOCAL_LLM_BASE_URL:-http://100.80.13.64:11712/v1}"; L_MODEL="${LOCAL_LLM_MODEL:-medgemma-2-26B-A4B-it-4bit}"; L_TIMEOUT="${LOCAL_LLM_TIMEOUT_SECONDS:-75}"
L_TOOLS="${LOCAL_LLM_TOOLS:-$TOOLS_DEFAULT}"; TOOLS_SRC=package-default; [ -n "${LOCAL_LLM_TOOLS:-}" ] && TOOLS_SRC=env
OV="$T/compose.local-llm-1214.yml"; FB="$T/compose.local-llm-fallback-1214.yml"; KN="$T/local-llm-1214.env"; SEC="$T/secrets/local_llm_key"; AZSEC="$T/secrets/llm_api_key"
MODE_OV="$T/hm1212-mode.override.yml"; PKEY="$HERE/secret/local_llm_key"
RB="$T/rollback-medgemma-1214_v2.sh"; SW="$T/switch-llm_v2.sh"; HL="$T/medgemma-1214-de_health_v2.sh"; RB1="$T/rollback-medgemma-1214_v1.sh"; SW1="$T/switch-llm_v1.sh"
TS="$(date +%Y%m%d-%H%M%S)"; BK="$T/backups/medgemma-switch-1214-$TS"
[ -e "$BK" ] && { TS="$TS-$$"; BK="$T/backups/medgemma-switch-1214-$TS"; }      # unique per run, also for two runs in the same second
LOCK="$T/.deploy.lock"; RES="$T/logs/medgemma_1214_result.json"; LOG="${OW_LOG:-$T/logs/medgemma_1214_$TS.log}"
HAVE_LOCK=0; STEPS=""; STOPS=""; ROLLED=""; MFA_BEFORE=""; MFA_AFTER=""; UNIT_NAME="${UNIT_NAME:-Microbiology}"; MICRO_ID=""; SYNTH_MADE=0; PROV_BEFORE=""; PROV_AFTER=""; CONN=""
HEALTH0=""; HEALTH1=""; LEFTOVERS=""
say(){ echo "[mg] $*"; }
step(){ STEPS="$STEPS$1;"; say "-- $1"; }
sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
shastdin(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum | awk '{print $1}'; else shasum -a 256 | awk '{print $1}'; fi; }
treehash(){ ( cd "$1" 2>/dev/null && find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' | LC_ALL=C sort | while read -r f; do echo "$(sha "$f")  $f"; done ) | shastdin; }
W1="$(mktemp "${TMPDIR:-/tmp}/mg1214.XXXXXX")"; CHK_FILE="$W1.chk"; TIMES="$W1.times"; : > "$CHK_FILE"; : > "$TIMES"
SYNTH_SFX="$(openssl rand -hex 3 2>/dev/null)"; case "$SYNTH_SFX" in [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;; *) SYNTH_SFX="$(printf '%06x' $(( (RANDOM * 32768 + RANDOM) % 16777216 )))" ;; esac
SYNTH_T1="mg1214_t1_$SYNTH_SFX"; SYNTH_ADM="mg1214_adm_$SYNTH_SFX"
. "$HERE/lib/synth_v1.sh"
. "$HERE/lib/de_health_v2.sh"
DE_HEALTH=""; DE_UPSTREAM=""
chk(){ printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" >> "$CHK_FILE"; if [ "$2" = PASS ]; then say "  PASS  $1${3:+ ($3)}"; else say "  FAIL  $1${3:+ ($3)}"; fi; }
write_result(){
  local out="$RES"; [ "$DRY_RUN" = 1 ] && out="$T/logs/medgemma_1214_dryrun.json"
  mkdir -p "$T/logs" 2>/dev/null
  OW_TIME="$(date +%Y-%m-%dT%H:%M:%S%z)" OW_VERSION="$VERSION" OW_DRY="$DRY_RUN" OW_STEPS="$STEPS" OW_BK="$BK" OW_LOG="$LOG" OW_CHK="$CHK_FILE" OW_TIMES="$TIMES" OW_STOPS="$STOPS" \
  OW_ROLLED="$ROLLED" OW_MFA_BEFORE="$MFA_BEFORE" OW_MFA_AFTER="$MFA_AFTER" OW_PROV_BEFORE="$PROV_BEFORE" OW_PROV_AFTER="$PROV_AFTER" OW_CONN="$CONN" \
  OW_TOOLS_DEFAULT="$TOOLS_DEFAULT" OW_TOOLS="$L_TOOLS" OW_TOOLS_SRC="$TOOLS_SRC" OW_HEALTH_BEFORE="$HEALTH0" OW_HEALTH_AFTER="$HEALTH1" OW_LEFTOVERS="$LEFTOVERS" \
  OW_STATUS="$1" OW_MESSAGE="$2" OW_OUT="$out" "$PY3" -I "$HERE/lib/result_v2.py" 2>/dev/null || say "WARN: could not write $out"
}
release(){ if [ "$HAVE_LOCK" = 1 ]; then rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; HAVE_LOCK=0; fi; return 0; }
cleanup(){ rm -f "$W1" "$CHK_FILE" "$TIMES" "$W1.man" "$W1.mv" "$W1.api.names" "$W1.api.expect" "$W1.inv.after" "$W1.synerr"; release; }
trap cleanup EXIT
[ -d "$T" ] || { say "STOP: $T does not exist (ASTAI_DIR?) - nothing was modified"; exit 2; }
if [ "$DRY_RUN" != 1 ] && [ "${OW_BG:-0}" != 1 ]; then mkdir -p "$T/logs" 2>/dev/null && exec > >(tee -a "$LOG") 2>&1; fi
fail_stop(){ STOPS="$STOPS$*|||"; say "STOP: $*"; chk "preflight: $(echo "$*" | cut -c1-60)" FAIL "$*"; }
hard_stop(){ fail_stop "$@"; stop_now; }
stop_now(){
  if [ "$DRY_RUN" = 1 ]; then say "DRY_RUN RESULT: STOP (${STOPS//|||/ ; }) - nothing was modified"; write_result dry_run_stop "${STOPS//|||/ ; }"
  else say "STOP (nothing was changed): ${STOPS//|||/ ; }"; write_result stopped_nothing_changed "${STOPS//|||/ ; }"; fi
  cleanup; trap - EXIT; exit 2
}
lbl(){ $D inspect "$GW_CT" --format "{{index .Config.Labels \"$1\"}}" 2>/dev/null; }
health(){ $D inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null; }
running(){ [ "$($D inspect -f '{{.State.Running}}' "$1" 2>/dev/null | tr -d '[:space:]')" = true ]; }
svc_of(){ $D inspect "$1" --format '{{index .Config.Labels "com.docker.compose.service"}}' 2>/dev/null; }
api_cfiles(){ $D inspect "$API_CT" --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' 2>/dev/null; }
load_labels(){
  PROJ="$(lbl com.docker.compose.project)"; CFILES="$(lbl com.docker.compose.project.config_files)"; EFILES="$(lbl com.docker.compose.project.environment_file)"; WD="$(lbl com.docker.compose.project.working_dir)"
  [ -n "$PROJ" ] && [ -n "$CFILES" ] || { say "$GW_CT has no compose labels - cannot reproduce its compose stack safely"; return 1; }
  FARGS=""; EARGS=""; ENV_LIST=""; CF_LIST=""; local OLDIFS="$IFS" f; IFS=,
  for f in $CFILES; do [ -f "$f" ] || { IFS="$OLDIFS"; say "compose file $f (from labels) missing"; return 1; }; FARGS="$FARGS -f $f"; CF_LIST="$CF_LIST $f"; done
  for f in $EFILES; do [ -n "$f" ] && { [ -f "$f" ] || { IFS="$OLDIFS"; say "env file $f (from labels) missing"; return 1; }; EARGS="$EARGS --env-file $f"; ENV_LIST="$ENV_LIST $f"; }; done
  IFS="$OLDIFS"; [ -n "$WD" ] || WD="$T"
  return 0
}
dc(){ ( cd "$WD" && $DC -p "$PROJ" $EARGS $FARGS "$@" ); }
chain_db(){ $D exec -i "$DB" psql -X -q -At -U admin -d oe_audit -c "select * from audit.verify_chain();" 2>/dev/null </dev/null | head -1 | awk -F'|' 'NF>=2{print $1"|"$2}'; }
spool_lines(){ $D exec "$API_CT" sh -c 'f=/tmp/oe_de_audit_spool.jsonl; if [ -f $f ]; then wc -l < $f | tr -d " "; else echo absent; fi' 2>/dev/null | tail -1; }
CURL="curl -sk -m 25"
http_code(){ $CURL -o /dev/null -w '%{http_code}' "$@" 2>/dev/null; }
ctenv_val(){ $D inspect "$1" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n "s/^$2=//p" | head -1; }   # ONLY non-secret keys (ACL_MFA, LLM_PROVIDER, LOCAL_LLM_FALLBACK_TO_AZURE)
env_names(){ $D inspect "$1" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' | LC_ALL=C sort; }
# hashes of everything this package must NOT change: env files + compose files of the stack, the Azure key file, acl/, nginx stages, every other compose*.yml (values hashed, never shown)
invariants(){
  local f
  for f in $ENV_LIST $CF_LIST; do [ -f "$f" ] && echo "$(sha "$f")  $f"; done
  [ -f "$AZSEC" ] && echo "$(sha "$AZSEC")  secrets/llm_api_key"
  [ -f "$T/.env" ] && echo "$(sha "$T/.env")  .env"
  ( cd "$T" && find acl nginx-full.conf nginx-stable-* compose*.yml -type f ! -name '*.pyc' ! -name 'compose.local-llm-*' 2>/dev/null | LC_ALL=C sort | while read -r f; do echo "$(sha "$f")  $f"; done )
}
# knob file: the non-secret LOCAL_LLM_* values (the key is ONLY /run/secrets/local_llm_key)
write_knobs(){
  { echo "# medgemma-switch-1214: non-secret settings of LLM_PROVIDER=local_openai for the DE api (read via compose.local-llm-1214.yml env_file)."
    echo "# NEVER put a key, token or password here - the key is the file secrets/local_llm_key (mounted as /run/secrets/local_llm_key)."
    echo "# After an edit: FORCE_AGAIN=1 /bin/bash ~/astai-trial/switch-llm_v2.sh local   (recreates only the DE api)"
    echo "# LOCAL_LLM_TOOLS: native (deploy-medgemma-trial_v2 default) | auto (native, prompt mode after an HTTP 400/422 about tools) | prompt"
    echo "LOCAL_LLM_BASE_URL=$L_BASE"; echo "LOCAL_LLM_MODEL=$L_MODEL"; echo "LOCAL_LLM_TIMEOUT_SECONDS=$L_TIMEOUT"; echo "LOCAL_LLM_CONNECT_TIMEOUT_SECONDS=5"
    echo "LOCAL_LLM_MAX_TOKENS=768"; echo "LOCAL_LLM_TEMPERATURE=0.1"; echo "LOCAL_LLM_TOOLS=$L_TOOLS"; echo "LOCAL_LLM_MAX_CONCURRENCY=1"; echo "LOCAL_LLM_QUEUE_WAIT_SECONDS=20"
    echo "LOCAL_LLM_MAX_QUEUE=3"; echo "LOCAL_LLM_FALLBACK_TO_AZURE=false"; echo "LOCAL_LLM_PHI_REDACTION=on"; echo "LOCAL_LLM_READY_CACHE_SECONDS=15"; } > "$1"
}
knobs_clean(){ ! grep -Eiq '^[[:space:]]*LOCAL_LLM_API_KEY[[:space:]]*=|[0-9a-f]{40,}|(api[_-]?key|token|secret|password)[[:space:]]*=' "$1" 2>/dev/null; }
write_overlay(){
  { echo "# medgemma-switch-1214: DE api -> own MedGemma 2 via the authenticated gateway (LLM_PROVIDER=local_openai).  Written by deploy-medgemma-trial_v2."
    echo "# Not a secret.  Remove it from the stack (back to Azure, one command):  /bin/bash $T/switch-llm_v2.sh azure"
    echo "services:"; echo "  $API_SVC:"; echo "    env_file:"; echo "      - $KN"; echo "    environment:"; echo "      LLM_PROVIDER: \"local_openai\""
    echo "      LOCAL_LLM_API_KEY_FILE: \"/run/secrets/local_llm_key\""; echo "    secrets:"; echo "      - source: local_llm_key"; echo "        target: local_llm_key"
    echo "secrets:"; echo "  local_llm_key:"; echo "    file: $SEC"; } > "$1"
}
conn_probe(){   # throw-away container of the deployed DE image on the DE network; the key is a read-only file mount (never an argument / env / output)
  local net; net="$($D inspect "$API_CT" --format '{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}' 2>/dev/null | head -1)"
  [ "$INJECT_FAIL" = conn ] && { echo "noauth=ERR:URLError models=ERR:URLError listed=no chat=- (injected)"; return 1; }
  $D run --rm -i ${net:+--network "$net"} -v "$PKEY:/run/secrets/local_llm_key:ro" --entrypoint python "$IMG" - "$L_BASE" /run/secrets/local_llm_key "$L_MODEL" < "$HERE/lib/mg_conn_v1.py" 2>/dev/null | tr -d '\r' | tail -1
}
rollback(){
  trap '' INT TERM HUP; SWITCHING=0
  say "ROLLBACK: $1"; step "rollback"; ROLLED=attempted
  [ "$SYNTH_MADE" = 1 ] && { synth_cleanup >/dev/null 2>&1; SYNTH_MADE=0; say "synthetic verification accounts removed (left: $(synth_left))"; }
  if OW_RB_LOCK_HELD=1 ASTAI_DIR="$T" DOCKER="$D" COMPOSE_CMD="$DC" /bin/bash "$HERE/rollback-medgemma-1214_v2.sh" "$BK"; then
    $D rmi "mg-de-build:$TS" >/dev/null 2>&1
    ROLLED=yes; PROV_AFTER="$(ctenv_val "$API_CT" LLM_PROVIDER)"; HEALTH1="$(de_health)"; say "RESULT: rolled back ($1)"; write_result rolled_back "$1"; cleanup; trap - EXIT; exit 3
  fi
  ROLLED=failed; say "RESULT: ROLLBACK FAILED - run: /bin/bash $RB $BK   (RUNBOOK section 7)"; write_result rollback_failed "$1"; cleanup; trap - EXIT; exit 4
}
SWITCHING=0; PREV_LATEST=""; HAD_LATEST=no; CTX=""; PRE_TAG=""; BACKED_UP=0; HAD_RB=yes; HAD_HL=yes
unbackup(){   # nothing was switched: the site is left exactly as it was (the v1 scripts are only removed in the switch phase)
  [ "$BACKED_UP" = 1 ] || return 0
  [ -n "$CTX" ] && rm -rf "${CTX:?}"
  $D rmi "mg-de-build:$TS" >/dev/null 2>&1; [ -n "$PRE_TAG" ] && $D rmi "$PRE_TAG" >/dev/null 2>&1
  if [ "$HAD_LATEST" = yes ]; then echo "$PREV_LATEST" > "$T/backups/medgemma-switch-1214-latest"; else rm -f "$T/backups/medgemma-switch-1214-latest"; fi
  [ "$HAD_RB" = no ] && rm -f "$RB"
  [ "$HAD_HL" = no ] && rm -f "$HL"
  BACKED_UP=0; return 0
}
on_signal(){ trap '' INT TERM HUP; if [ "$SWITCHING" = 1 ]; then rollback "interrupted by a signal"; fi; [ "$SYNTH_MADE" = 1 ] && synth_cleanup >/dev/null 2>&1; unbackup; STOPS="${STOPS}interrupted by a signal|||"; stop_now; }
trap on_signal INT TERM HUP

# ================================================================ 1. lock
say "deploy-medgemma-trial_v2 $VERSION  T=$T  dry_run=$DRY_RUN"
if [ "$DRY_RUN" != 1 ]; then
  step "lock"
  n=0; until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt "${LOCK_TRIES:-60}" ] && hard_stop "deploy lock $LOCK busy ($(cat "$LOCK/owner" 2>/dev/null)) after $((n*${LOCK_SLEEP:-10})) s"; say "deploy lock busy ($(cat "$LOCK/owner" 2>/dev/null)) - waiting"; sleep "${LOCK_SLEEP:-10}"; done
  HAVE_LOCK=1; echo "deploy-medgemma-trial_v2 apply pid=$$ $TS" > "$LOCK/owner"
elif [ -d "$LOCK" ]; then say "NOTE: $LOCK exists now ($(cat "$LOCK/owner" 2>/dev/null)); a real apply waits for it (10 s steps, 10 min)"; fi

# ================================================================ 2. preflight (read-only)
step "preflight"
if [ -f "$HERE/MANIFEST.sha256" ]; then
  ( cd "$HERE" && while read -r s f; do [ "$(sha "$f" 2>/dev/null)" = "$s" ] || echo "$f"; done < MANIFEST.sha256 ) > "$W1.man"
  if [ -s "$W1.man" ]; then fail_stop "package file(s) do not match MANIFEST.sha256: $(head -3 "$W1.man" | tr '\n' ' ')"; else chk "package files match MANIFEST.sha256" PASS "$(wc -l < "$HERE/MANIFEST.sha256" | tr -d ' ') files"; fi
else fail_stop "MANIFEST.sha256 missing in the package"; fi
$D version >/dev/null 2>&1 || hard_stop "docker is not reachable (OrbStack running?)"
$DC version >/dev/null 2>&1 || hard_stop "compose is not available ($DC)"
for c in "$GW_CT" "$API_CT" "$BR_CT" "$DB"; do running "$c" || fail_stop "container $c is not running"; done
[ -z "$STOPS" ] || stop_now
load_labels || hard_stop "cannot reproduce the compose stack from the gateway labels"
chk "compose stack reproduced from the container labels" PASS "project=$PROJ"
for ov in compose.owasp-1211.yml compose.mfa-1211.yml; do
  case " $CF_LIST " in *"/$ov "*) chk "overlay $ov is part of the running stack" PASS ;; *) fail_stop "overlay $ov is NOT in the running compose stack" ;; esac
  [ -f "$T/$ov" ] || fail_stop "$T/$ov missing"
done
API_SVC="$(svc_of "$API_CT")"; BR_SVC="$(svc_of "$BR_CT")"
[ -n "$API_SVC" ] && [ -n "$BR_SVC" ] || fail_stop "cannot read the compose service names of the api / bridge containers"
if [ "$(health "$API_CT")" = healthy ] && [ "$(health "$BR_CT")" = healthy ]; then chk "DE api + de-bridge healthy (pre-change)" PASS; else fail_stop "DE api / de-bridge not healthy before the change (api=$(health "$API_CT") bridge=$(health "$BR_CT"))"; fi
HEALTH0="$(de_health)"
if de_health_ok "$HEALTH0"; then chk "DE api root /health inside the container answers 200 ok (pre-change; liveness only, no assistant_ready there)" PASS "$HEALTH0"
else fail_stop "DE api root /health inside the container answers '${HEALTH0:-no answer}' before the change (want '200 ok')"; fi
GW_ID0="$($D inspect -f '{{.Id}}' "$GW_CT" 2>/dev/null)"
MFA_BEFORE="$(ctenv_val "$GW_CT" ACL_MFA)"; [ -n "$MFA_BEFORE" ] || MFA_BEFORE="(unset)"
if [ "$MFA_BEFORE" = off ]; then chk "gateway ACL_MFA=off (kept as is)" PASS
elif [ "${ALLOW_MFA_ON:-0}" = 1 ]; then say "NOTE: ACL_MFA is '$MFA_BEFORE' and ALLOW_MFA_ON=1 - kept; the tool question is asked by the ordinary synthetic user"
else fail_stop "gateway ACL_MFA is '$MFA_BEFORE', expected 'off' (the verification signs in a synthetic administrator without a second factor)"; fi
PROV_BEFORE="$(ctenv_val "$API_CT" LLM_PROVIDER)"; say "DE api LLM_PROVIDER now: ${PROV_BEFORE:-<unset>}"
API_CF0="$(api_cfiles)"
[ -e "$T/$APPREL/main.py" ] || fail_stop "$T/$APPREL/main.py missing"
[ -f "$T/$APPREL/privacy/disclosure_guard.py" ] && chk "deployed DE tree has the hide-model guard (deploy-hide-model-1212 applied)" PASS || fail_stop "deployed DE tree has no privacy/disclosure_guard.py - apply deploy-hide-model-1212_v3 first"
[ -d "$HERE/payload/de-app" ] && [ -f "$HERE/payload/de-build/Dockerfile" ] && [ -d "$HERE/payload/migrations" ] || fail_stop "package payload incomplete"
for f in Dockerfile requirements.txt entrypoint.sh; do [ -f "$HERE/payload/de-build/$f" ] || fail_stop "payload de-build/$f missing"; done
[ -f "$HERE/payload/de-app/privacy/disclosure_guard.py" ] && [ -f "$HERE/payload/de-app/llm/prompt_policy.py" ] && chk "payload keeps the hide-model guard layer (disclosure_guard + prompt_policy)" PASS || fail_stop "payload has no disclosure guard (wrong payload)"
grep -q 'local_openai' "$HERE/payload/de-app/core/config.py" 2>/dev/null && grep -rqs 'local_openai' "$HERE/payload/de-app/llm" && chk "payload DE code knows LLM_PROVIDER=local_openai" PASS || fail_stop "payload DE code has no local_openai provider (wrong commit packaged)"
grep -q 'sanitize_audit_entry' "$HERE/payload/de-app/audit/service.py" 2>/dev/null && chk "payload DE code sanitizes every audit view (no provider / model / host names, also for administrators)" PASS || fail_stop "payload DE code has no audit-view sanitizer (wrong commit packaged)"
[ -f "$AZSEC" ] && chk "Azure key file secrets/llm_api_key present (kept, never read)" PASS || fail_stop "$AZSEC missing - the Azure rollback path would not work"
if [ -f "$PKEY" ]; then chmod 600 "$PKEY" 2>/dev/null; grep -Eq '^[0-9a-f]{64}$' "$PKEY" && chk "package key file secret/local_llm_key present (64 hex, 600; not shown)" PASS || fail_stop "package secret/local_llm_key is not a 64-hex key"
else fail_stop "package secret/local_llm_key missing"; fi
[ -d "$T/secrets" ] && [ -w "$T/secrets" ] || fail_stop "$T/secrets missing or not writable"
# ---- leftovers of an earlier (v1) run: every combination is handled; names only, values never shown
for f in "$SEC" "$KN" "$OV" "$FB" "$SW1" "$RB1"; do [ -f "$f" ] && LEFTOVERS="$LEFTOVERS ${f#$T/}"; done
case ",$API_CF0," in *",$OV,"*) OV_ACTIVE=yes ;; *) OV_ACTIVE=no ;; esac
[ -n "$LEFTOVERS" ] && say "NOTE: files of an earlier run present:$LEFTOVERS (overlay in use by the running api: $OV_ACTIVE) - each one is backed up and handled below"
[ -f "$SEC" ] && say "NOTE: secrets/local_llm_key exists - backed up, then replaced by the package key (fingerprint check: the gateway accepts the package key, see connectivity preflight)"
[ -f "$OV" ] && say "NOTE: compose.local-llm-1214.yml exists - backed up, then rewritten by this package"
[ -f "$SW1" ] || [ -f "$RB1" ] && say "NOTE: v1 scripts present ($( [ -f "$SW1" ] && echo switch-llm_v1.sh ) $( [ -f "$RB1" ] && echo rollback-medgemma-1214_v1.sh )) - copied into the backup dir and REMOVED at the switch (v2 scripts replace them; every rollback puts them back)"
STALE="$($D images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep -E ':pre-mg-1214-|^mg-de-build:' | LC_ALL=C sort | tr '\n' ' ')"
[ -n "$STALE" ] && say "NOTE: image tags of an earlier run present: $STALE- kept, not used by v2 (this run uses its own $TS tags; remove old ones later with docker rmi <tag>)"
kv(){ sed -n "s/^$2=//p" "$1" 2>/dev/null | tail -1 | tr -d '\r'; }      # non-secret knob values only
if [ -f "$KN" ]; then
  if knobs_clean "$KN"; then
    L_BASE="$(kv "$KN" LOCAL_LLM_BASE_URL)"; L_MODEL="$(kv "$KN" LOCAL_LLM_MODEL)"; L_TOOLS="$(kv "$KN" LOCAL_LLM_TOOLS)"; TOOLS_SRC=knob-file
    [ -n "$L_BASE" ] && [ -n "$L_MODEL" ] && [ -n "$L_TOOLS" ] || fail_stop "$KN lacks LOCAL_LLM_BASE_URL / LOCAL_LLM_MODEL / LOCAL_LLM_TOOLS"
    say "NOTE: $KN exists (kept as it is; operator-edited values win): base $L_BASE, model $L_MODEL"
    if [ "$L_TOOLS" = "$TOOLS_DEFAULT" ]; then say "NOTE: effective LOCAL_LLM_TOOLS=$L_TOOLS (from $KN; same as the v2 package default)"
    else say "NOTE: effective LOCAL_LLM_TOOLS=$L_TOOLS (from $KN) - NOT the v2 package default '$TOOLS_DEFAULT'.  To use $TOOLS_DEFAULT: edit that line (or remove the file) and re-run"; fi
    [ -n "${LOCAL_LLM_TOOLS:-}" ] && [ "${LOCAL_LLM_TOOLS}" != "$L_TOOLS" ] && say "NOTE: env LOCAL_LLM_TOOLS=$LOCAL_LLM_TOOLS is ignored - the existing $KN wins"
    grep -q 'switch-llm_v1\.sh' "$KN" 2>/dev/null && say "NOTE: comment lines in $KN still name switch-llm_v1.sh - use switch-llm_v2.sh"
  else fail_stop "$KN contains something that looks like a key / token - remove it (the key belongs ONLY in secrets/local_llm_key)"; fi
else say "LOCAL_LLM_TOOLS=$L_TOOLS ($TOOLS_SRC) will be written to a new $KN"; fi
case "$L_TOOLS" in auto|native|prompt) ;; *) fail_stop "LOCAL_LLM_TOOLS='$L_TOOLS' is not one of auto / native / prompt" ;; esac
IMG="$($D inspect "$API_CT" --format '{{.Config.Image}}' 2>/dev/null)"; BRIMG="$($D inspect "$BR_CT" --format '{{.Config.Image}}' 2>/dev/null)"
[ -n "$IMG" ] && [ "$IMG" = "$BRIMG" ] && chk "DE api and de-bridge share the image $IMG" PASS || fail_stop "DE api image '$IMG' and bridge image '$BRIMG' differ (unexpected layout)"
IMG_ID0="$($D image inspect -f '{{.Id}}' "$IMG" 2>/dev/null)"; [ -n "$IMG_ID0" ] || fail_stop "image $IMG not found"
[ -f "$T/$DEROOT/requirements.lock.txt" ] && cmp -s "$T/$DEROOT/requirements.lock.txt" "$HERE/payload/de-build/requirements.lock.txt" && cmp -s "$T/$DEROOT/Dockerfile" "$HERE/payload/de-build/Dockerfile" \
  && chk "DE build files identical to the deployed ones -> layer cache reused, no downloads" PASS || say "NOTE: DE build files differ from the deployed ones (the build may download packages)"
FREEK="$(df -Pk "$T" 2>/dev/null | awk 'NR==2{print $4}')"; [ "${FREEK:-0}" -ge 3145728 ] 2>/dev/null && chk "disk space under $T" PASS "$((FREEK/1024)) MB free" || fail_stop "less than 3 GB free under $T (${FREEK:-?} KB)"
command -v curl >/dev/null 2>&1 && command -v "$PY3" >/dev/null 2>&1 && command -v openssl >/dev/null 2>&1 || fail_stop "curl / python3 ($PY3) / openssl missing on this host"
MICRO_ID="$(psql_pg -c "select id from clinlims.test_section where lower(trim(name))=lower('$UNIT_NAME')" 2>/dev/null | tr -d '[:space:]')"
case "$MICRO_ID" in ''|*[!0-9]*) fail_stop "lab unit '$UNIT_NAME' not found (exactly one row) in clinlims.test_section; set UNIT_NAME"; MICRO_ID="" ;; *) chk "$UNIT_NAME resolves to test_section id $MICRO_ID (unit of the synthetic accounts)" PASS ;; esac
NROLE="$(psql_pg -c "select count(*) from clinlims.system_role where trim(name) in ('Reception','Results','Global Administrator')" 2>/dev/null | tr -d '[:space:]')"
[ "$NROLE" = 3 ] && chk "roles Reception / Results / Global Administrator exist" PASS || fail_stop "expected the roles Reception, Results and Global Administrator (found ${NROLE:-?})"
SP="$(spool_lines)"; say "DE oe_audit spool: ${SP:-unknown}"
CH0="$(chain_db)"; say "oe_audit verify_chain (before): ${CH0:-no answer}"
CODE="$(http_code "$FRONT_URL/")"; [ "$CODE" = 200 ] && chk "front URL $FRONT_URL/ answers 200 (pre-change)" PASS || fail_stop "front URL $FRONT_URL/ answers '$CODE' (want 200)"
if [ -d "$T/backups" ]; then [ -w "$T/backups" ] || fail_stop "$T/backups not writable"; else [ -w "$T" ] || fail_stop "$T not writable (cannot create backups/)"; fi
[ -f "$MODE_OV" ] && say "NOTE: $MODE_OV exists (disclosure-mode shadow): it is kept in every recreate of this package"
[ -z "$STOPS" ] || stop_now
# ---- connectivity preflight (also in the dry-run): the DE network must reach the gateway with the package key
step "connectivity preflight"
CONN="$(conn_probe)"
case "$CONN" in
  "noauth=401 models=200 listed=yes chat=200 "*) chk "DE network reaches the gateway: unauthenticated 401, GET /models 200 (model listed), 1-token synthetic chat 200" PASS "$CONN" ;;
  *) fail_stop "the DE network cannot use the gateway $L_BASE (${CONN:-no answer from the probe container})"
     say "FALLBACK ADVICE (nothing was changed; the site stays on ${PROV_BEFORE:-its current provider}):"
     say "  1) 32GB Mac (walley): is the gateway up?  /bin/bash ~/deploy-medgemma-gw_v2/apply-gw_v2.sh  (expect RESULT: OK)"
     say "  2) here: Tailscale running on this Mac + OrbStack routing to the tailnet (RUNBOOK section 6, option 1)"
     say "  3) if containers cannot route to 100.64.0.0/10: a host-side forwarder on the docker bridge gateway IP (RUNBOOK section 6, option 2; not part of this package)"
     stop_now ;;
esac
# ---- ALREADY APPLIED: this DE code runs with the overlay, provider local_openai and the same key
ALREADY=no
[ "$OV_ACTIVE" = yes ] && [ "$PROV_BEFORE" = local_openai ] && [ "$(treehash "$HERE/payload/de-app")" = "$(treehash "$T/$APPREL")" ] && cmp -s "$PKEY" "$SEC" && [ -f "$SW" ] && [ -f "$RB" ] && ALREADY=yes
if [ "$ALREADY" = yes ] && [ "${FORCE_AGAIN:-0}" != 1 ]; then
  say "ALREADY APPLIED: this DE code runs with LLM_PROVIDER=local_openai and compose.local-llm-1214.yml - nothing to do (FORCE_AGAIN=1 repeats the deploy)"
  PROV_AFTER="$PROV_BEFORE"; HEALTH1="$HEALTH0"; write_result already_applied "DE code + local_openai overlay already deployed"; exit 0
fi
case "$SP" in absent|0) ;; *) fail_stop "DE oe_audit spool has ${SP:-unknown} line(s) - recreating the DE api would lose them. Wait and re-run" ;; esac
case "$CH0" in t\|*) ;; *) fail_stop "oe_audit chain is not OK before the change (${CH0:-no answer})" ;; esac
if [ "$DRY_RUN" = 1 ]; then
  say "PLAN: lock $LOCK ; backup -> $BK ; build DE image (layer cache) ; de-service/app replaced ; image re-tagged as $IMG"
  say "PLAN: files secrets/local_llm_key (600), local-llm-1214.env ($( [ -f "$KN" ] && echo "kept" || echo "new" ); tools $L_TOOLS), compose.local-llm-1214.yml ; switch-llm_v2.sh, rollback-medgemma-1214_v2.sh ; recreate $API_SVC + $BR_SVC with the running compose files + the overlay"
  [ -f "$SW1" ] || [ -f "$RB1" ] && say "PLAN: v1 scripts backed up into $BK/files and removed"
  say "PLAN: verify (root /health 200 ok in the container, api reaches the gateway with the mounted key, provider local_openai, guard enforce, invariants unchanged) + synthetic accounts through the site: model readiness (assistant_ready), Chinese question, tool question, disclosure refusal, no model/host names (also the administrator audit view); any failure -> automatic rollback (exit 3)"
  [ -z "$STOPS" ] || stop_now
  say "DRY_RUN RESULT: OK - nothing was modified"; write_result dry_run_ok "preflight ok ($CONN)"; exit 0
fi
[ -z "$STOPS" ] || stop_now

# ================================================================ 3. backup
step "backup"
mkdir -p "$BK/compose" "$BK/files" || hard_stop "cannot create $BK"
chmod 700 "$BK"
bkfail(){ unbackup; say "STOP: backup failed ($1) - nothing was changed"; STOPS="backup failed: $1|||"; write_result stopped_nothing_changed "backup failed: $1"; cleanup; trap - EXIT; exit 2; }
( cd "$T" && tar czf "$BK/deroot.tgz" --exclude='__pycache__' --exclude='*.pyc' "$DEROOT" ) || bkfail "tar $DEROOT"
for f in "$T"/compose*.yml; do [ -f "$f" ] && cp -p "$f" "$BK/compose/"; done
HAD_OV=no; HAD_FB=no; HAD_KN=no; HAD_SEC=no; HAD_SW1=no; HAD_RB1=no; HAD_SW2=no
[ -f "$OV" ] && { HAD_OV=yes; cp -p "$OV" "$BK/files/ov" || bkfail ov; }
[ -f "$FB" ] && { HAD_FB=yes; cp -p "$FB" "$BK/files/fb" || bkfail fb; }
[ -f "$KN" ] && { HAD_KN=yes; cp -p "$KN" "$BK/files/kn" || bkfail kn; }
[ -f "$SEC" ] && { HAD_SEC=yes; ( umask 077; cp -p "$SEC" "$BK/files/sec" ) || bkfail sec; chmod 600 "$BK/files/sec"; }
[ -f "$SW1" ] && { HAD_SW1=yes; cp -p "$SW1" "$BK/files/switch-llm_v1.sh" || bkfail "switch-llm_v1.sh"; }
[ -f "$RB1" ] && { HAD_RB1=yes; cp -p "$RB1" "$BK/files/rollback-medgemma-1214_v1.sh" || bkfail "rollback-medgemma-1214_v1.sh"; }
[ -f "$SW" ] && { HAD_SW2=yes; cp -p "$SW" "$BK/files/switch-llm_v2.sh" || bkfail "switch-llm_v2.sh"; }
invariants > "$BK/invariants.before" || bkfail "invariants"
PRE_TAG="${IMG%:*}:pre-mg-1214-$TS"; [ "$IMG" = "${IMG%:*}" ] && PRE_TAG="$IMG:pre-mg-1214-$TS"
$D tag "$IMG_ID0" "$PRE_TAG" || bkfail "tag $PRE_TAG"
env_names "$GW_CT" > "$BK/gw_env_names.before"; env_names "$API_CT" > "$BK/api_env_names.before"
# overlays the api was running with besides the stack files (e.g. an earlier local overlay, the shadow file): restored by the rollback
PRE_EXTRA=""; OLDIFS="$IFS"; IFS=,; for f in $API_CF0; do case " $CF_LIST " in *" $f "*) ;; *) [ -n "$f" ] && PRE_EXTRA="$PRE_EXTRA $f" ;; esac; done; IFS="$OLDIFS"
{ echo "STATE_V='2'"; echo "T='$T'"; echo "D='$D'"; echo "DC='$DC'"; echo "PROJ='$PROJ'"; echo "WD='$WD'"; echo "FARGS='$FARGS'"; echo "EARGS='$EARGS'"; echo "ENV_LIST='$ENV_LIST'"; echo "CF_LIST='$CF_LIST'"
  echo "DEROOT='$DEROOT'"; echo "APPREL='$APPREL'"; echo "API_CT='$API_CT'"; echo "BR_CT='$BR_CT'"; echo "GW_CT='$GW_CT'"; echo "DB='$DB'"; echo "API_SVC='$API_SVC'"; echo "BR_SVC='$BR_SVC'"
  echo "IMG='$IMG'"; echo "IMG_ID0='$IMG_ID0'"; echo "PRE_TAG='$PRE_TAG'"; echo "GW_ID0='$GW_ID0'"; echo "MFA_BEFORE='$MFA_BEFORE'"; echo "PROV_BEFORE='$PROV_BEFORE'"; echo "PRE_EXTRA='$PRE_EXTRA'"
  echo "OV='$OV'"; echo "FB='$FB'"; echo "KN='$KN'"; echo "SEC='$SEC'"; echo "AZSEC='$AZSEC'"; echo "HAD_OV='$HAD_OV'"; echo "HAD_FB='$HAD_FB'"; echo "HAD_KN='$HAD_KN'"; echo "HAD_SEC='$HAD_SEC'"
  echo "SW='$SW'"; echo "SW1='$SW1'"; echo "RB1='$RB1'"; echo "HAD_SW1='$HAD_SW1'"; echo "HAD_RB1='$HAD_RB1'"; echo "HAD_SW2='$HAD_SW2'"; echo "HEALTH_BEFORE='$HEALTH0'"
  echo "FRONT_URL='$FRONT_URL'"; echo "TS='$TS'"; echo "VERSION='$VERSION'"; } > "$BK/state.env"
[ -f "$T/backups/medgemma-switch-1214-latest" ] && { HAD_LATEST=yes; PREV_LATEST="$(cat "$T/backups/medgemma-switch-1214-latest" 2>/dev/null)"; }
BACKED_UP=1
echo "$BK" > "$T/backups/medgemma-switch-1214-latest"
[ -f "$RB" ] || HAD_RB=no
[ -f "$HL" ] || HAD_HL=no
cp -p "$HERE/lib/de_health_v2.sh" "$HL" && chmod 644 "$HL" || bkfail "install medgemma-1214-de_health_v2.sh"
cp -p "$HERE/rollback-medgemma-1214_v2.sh" "$RB" && chmod 755 "$RB" || bkfail "install rollback-medgemma-1214_v2.sh"
chk "backup written" PASS "$BK ($(du -sk "$BK" | awk '{print $1}') KB); manual rollback: /bin/bash $RB $BK"

# ================================================================ 4. build (nothing switched yet)
step "build DE image"
CTX="$T/.mg-de-ctx.$TS"; rm -rf "${CTX:?}"; mkdir -p "$CTX" && cp -R "$HERE/payload/de-build/." "$CTX/" && cp -R "$HERE/payload/de-app" "$CTX/app" && mkdir -p "$CTX/migrations" && cp -R "$HERE/payload/migrations/." "$CTX/migrations/" \
  || { rm -rf "${CTX:?}"; bkfail "prepare DE build context"; }
if [ "$INJECT_FAIL" = build ] || ! $D build -t "mg-de-build:$TS" "$CTX" >"$BK/build_de.log" 2>&1; then
  tail -5 "$BK/build_de.log" 2>/dev/null | sed 's/^/[build] /'; unbackup
  say "STOP: DE image build failed${INJECT_FAIL:+ (injected)} - nothing was switched"; STOPS="DE image build failed|||"; write_result stopped_nothing_changed "DE image build failed"; cleanup; trap - EXIT; exit 2
fi
rm -rf "${CTX:?}"; CTX=""
NEW_ID="$($D image inspect -f '{{.Id}}' "mg-de-build:$TS" 2>/dev/null)"
bv="$($D run --rm --entrypoint python "mg-de-build:$TS" -c 'import inspect,platform;from app.llm import factory as f;from app.privacy import disclosure_guard as dg;from app.llm import prompt_policy;print("local_openai" in inspect.getsource(f), dg.GUARD_INFO["action"], ",".join(dg.MODES), platform.machine())' 2>/dev/null | tr -d '\r' | tail -1)"
case "$bv" in "True refuse_disclosure enforce,shadow,off "*) chk "built DE image has the local_openai provider and the hide-model guard (modes enforce / shadow / off)" PASS "$bv" ;;
  *) unbackup; say "STOP: built image check failed ('$bv') - nothing was switched"; STOPS="built image check failed|||"; write_result stopped_nothing_changed "built image check failed"; cleanup; trap - EXIT; exit 2 ;; esac

# ================================================================ 5. switch (from here on a failure or a signal = automatic rollback)
SWITCHING=1
step "DE tree, secret, knob file, overlay, image"
rm -rf "${T:?}/${APPREL:?}.new"
cp -R "$HERE/payload/de-app" "$T/$APPREL.new" || rollback "stage DE tree"
rm -rf "${T:?}/${APPREL:?}"; mv "$T/$APPREL.new" "$T/$APPREL" || rollback "swap DE tree"
for f in Dockerfile requirements.txt entrypoint.sh requirements.lock.txt; do [ -f "$HERE/payload/de-build/$f" ] && [ -f "$T/$DEROOT/$f" ] && { cat "$HERE/payload/de-build/$f" > "$T/$DEROOT/$f" || rollback "$f in place"; }; done
chmod -R u+rwX,go+rX "$T/$APPREL" 2>/dev/null
( umask 077; cp "$PKEY" "$SEC.tmp" ) && chmod 600 "$SEC.tmp" && mv "$SEC.tmp" "$SEC" || { rm -f "$SEC.tmp"; rollback "install secrets/local_llm_key"; }
[ -f "$KN" ] || { write_knobs "$KN.tmp" && chmod 644 "$KN.tmp" && mv "$KN.tmp" "$KN" || rollback "write $KN"; }
knobs_clean "$KN" || rollback "$KN contains a key-like value"
write_overlay "$OV.tmp" && chmod 644 "$OV.tmp" && mv "$OV.tmp" "$OV" || rollback "write $OV"
[ -f "$FB" ] && { rm -f "$FB"; say "fallback overlay removed (package default LOCAL_LLM_FALLBACK_TO_AZURE=false; the rollback puts it back)"; }
rm -f "$SW1" "$RB1" || rollback "remove the v1 scripts"
[ "$HAD_SW1" = yes ] || [ "$HAD_RB1" = yes ] && say "v1 scripts removed (copies: $BK/files; a rollback restores them)"
chk "files installed: $APPREL, secrets/local_llm_key (600), local-llm-1214.env, compose.local-llm-1214.yml; no v1 script left" PASS
$D tag "mg-de-build:$TS" "$IMG" || rollback "tag DE image $IMG"
step "recreate DE api + de-bridge (running compose files + overlay)"
XARGS="-f $OV"; [ -f "$MODE_OV" ] && XARGS="$XARGS -f $MODE_OV"
dc $XARGS up -d --no-deps --force-recreate "$API_SVC" "$BR_SVC" >"$BK/up_de.log" 2>&1 || { tail -3 "$BK/up_de.log" | sed 's/^/[up] /'; rollback "compose up DE api/bridge"; }
for c in "$API_CT" "$BR_CT"; do i=0; while [ "$(health "$c")" != healthy ]; do i=$((i+1)); [ $i -gt "${HEALTH_TRIES:-60}" ] && rollback "$c not healthy after $((${HEALTH_TRIES:-60}*3)) s"; sleep 3; done; done
[ "$INJECT_FAIL" = api-health ] && rollback "injected: DE api health failure"
[ "$INJECT_FAIL" = signal ] && { kill -TERM $$; sleep 1; }
$D rmi "mg-de-build:$TS" >/dev/null 2>&1
cp -p "$HERE/switch-llm_v2.sh" "$SW" && chmod 755 "$SW" || rollback "install switch-llm_v2.sh"

# ================================================================ 6. verify
step "verify"
[ "$(health "$API_CT")" = healthy ] && [ "$(health "$BR_CT")" = healthy ] && chk "DE api + de-bridge healthy after the change" PASS || chk "DE api + de-bridge healthy after the change" FAIL
[ "$($D inspect -f '{{.Image}}' "$API_CT" 2>/dev/null)" = "$NEW_ID" ] && [ "$($D inspect -f '{{.Image}}' "$BR_CT" 2>/dev/null)" = "$NEW_ID" ] && chk "api + bridge run the new image" PASS || chk "api + bridge run the new image" FAIL
if de_health_wait "${DE_HEALTH_TRIES:-20}"; then chk "DE api root /health 200 ok inside the container (liveness; model readiness is checked through the site below)" PASS "$DE_HEALTH"
else chk "DE api root /health 200 ok inside the container" FAIL "${DE_HEALTH:-no answer}"; fi
HEALTH1="$DE_HEALTH"
if de_upstream_wait "${DE_HEALTH_TRIES:-20}"; then chk "DE api container reaches the gateway with the mounted key (GET /models 200; key not shown)" PASS
else chk "DE api container reaches the gateway with the mounted key (GET /models)" FAIL "${DE_UPSTREAM:-no answer}"; fi
PROV_AFTER="$(ctenv_val "$API_CT" LLM_PROVIDER)"
r="$($D exec "$API_CT" python -c 'import os;from app.core.config import get_settings as g;s=g();k=lambda p: os.path.isfile(p) and os.access(p, os.R_OK) and os.path.getsize(p) > 0;print(s.llm_provider, k("/run/secrets/local_llm_key"), k("/run/secrets/llm_api_key"), s.de_disclosure_guard, os.environ.get("LOCAL_LLM_TOOLS", "-"), os.environ.get("LOCAL_LLM_FALLBACK_TO_AZURE", "-"), os.environ.get("LOCAL_LLM_PHI_REDACTION", "-"))' 2>/dev/null | tr -d '\r' | tail -1)"
WANT_GUARD=enforce; [ -f "$MODE_OV" ] && WANT_GUARD=shadow
[ "$r" = "local_openai True True $WANT_GUARD $L_TOOLS false on" ] && chk "DE api settings: provider local_openai, local key mounted + readable, Azure key still mounted, disclosure check $WANT_GUARD, tools $L_TOOLS ($TOOLS_SRC), fallback off, PHI redaction on" PASS "$r" || chk "DE api settings (want: local_openai True True $WANT_GUARD $L_TOOLS false on)" FAIL "$r"
CF1="$(api_cfiles)"
for ov in compose.owasp-1211.yml compose.mfa-1211.yml compose.local-llm-1214.yml; do echo "$CF1" | tr ',' '\n' | grep -q "/$ov\$" && chk "recreated DE api container is built with $ov" PASS || chk "recreated DE api container uses $ov" FAIL; done
env_names "$API_CT" > "$W1.api.names"
{ cat "$BK/api_env_names.before"; sed -n 's/^\(LOCAL_LLM_[A-Z_]*\)=.*/\1/p' "$KN"; echo LOCAL_LLM_API_KEY_FILE; } | LC_ALL=C sort -u > "$W1.api.expect"
cmp -s "$W1.api.names" "$W1.api.expect" && chk "DE api env key set = before + LOCAL_LLM_* knobs (names only)" PASS || { diff "$W1.api.expect" "$W1.api.names" | sed -n 's/^[<>] /[env] /p' | head -5; chk "DE api env key set = before + LOCAL_LLM_* knobs" FAIL; }
invariants > "$W1.inv.after"; cmp -s "$BK/invariants.before" "$W1.inv.after" && chk "Azure config unchanged: .env / env files, secrets/llm_api_key, compose files (incl. owasp + mfa), acl/, nginx (sha256)" PASS || { diff "$BK/invariants.before" "$W1.inv.after" | sed 's/^/[inv] /' | cut -c1-120 | head -5; chk "Azure config / env / compose / acl / nginx files unchanged" FAIL; }
[ "$($D inspect -f '{{.Id}}' "$GW_CT" 2>/dev/null)" = "$GW_ID0" ] && chk "gateway container untouched (same container id)" PASS || chk "gateway container untouched" FAIL
MFA_AFTER="$(ctenv_val "$GW_CT" ACL_MFA)"; [ -n "$MFA_AFTER" ] || MFA_AFTER="(unset)"; [ "$MFA_AFTER" = "$MFA_BEFORE" ] && chk "gateway ACL_MFA unchanged ($MFA_AFTER)" PASS || chk "gateway ACL_MFA unchanged" FAIL "$MFA_BEFORE -> $MFA_AFTER"
CH1="$(chain_db)"; case "$CH1" in t\|*) chk "oe_audit verify_chain OK after the change" PASS ;; *) chk "oe_audit verify_chain OK" FAIL "${CH1:-no answer}" ;; esac
[ -f "$SW1" ] || [ -f "$RB1" ] && chk "no v1 script left in $T" FAIL
step "verify: synthetic accounts through the site"
T1PW="$(synth_pw)"; ADPW="$(synth_pw)"
synth_cleanup >/dev/null 2>&1
if [ "$INJECT_FAIL" != synth ] && printf '%s' "$T1PW" | synth_create "$SYNTH_T1" N Reception Results && printf '%s' "$ADPW" | synth_create "$SYNTH_ADM" Y "Global Administrator" "Global Administrator"; then
  SYNTH_MADE=1; chk "synthetic accounts created in $UNIT_NAME (mg1214_t1_<random>: Reception + Results, mg1214_adm_<random>: Global Administrator)" PASS
  { printf '%s' "$T1PW"; printf '\n'; printf '%s' "$ADPW"; } | "$PY3" -I -c 'import json,sys;a=sys.stdin.read().split("\n");print(json.dumps({"t1":a[0],"adm":a[1]}))' \
    | MG_T1="$SYNTH_T1" MG_ADM="$SYNTH_ADM" MG_SKIP_ADMIN="${ALLOW_MFA_ON:-0}" MG_READY_WAIT="${MG_READY_WAIT:-120}" "$PY3" -I "$HERE/lib/mg_verify_v2.py" "$FRONT_URL" > "$W1.mv" 2>&1; MVRC=$?
  while IFS= read -r l; do
    case "$l" in "PASS "*) chk "${l#PASS }" PASS ;; "FAIL "*) chk "${l#FAIL }" FAIL ;; "SKIP "*) say "  SKIP  ${l#SKIP }" ;;
      "TIME "*) set -- $l; printf '%s\t%s\n' "$2" "$3" >> "$TIMES"; say "  time  $2 = $3 ms" ;;
      *) [ -n "$l" ] && say "  [mg_verify] $(echo "$l" | cut -c1-160)" ;; esac
  done < "$W1.mv"
  grep -q '^PASS ' "$W1.mv" || chk "login checks produced results" FAIL "mg_verify_v2.py exit $MVRC without a PASS line"
  synth_cleanup >/dev/null 2>&1; SYNTH_MADE=0
  v="$(synth_left)"; [ "$v" = "0|0" ] && chk "synthetic accounts removed (no mg1214_* account left in any state)" PASS || chk "synthetic cleanup" FAIL "left=$v"
else
  chk "synthetic accounts created" FAIL "${INJECT_FAIL:+injected}"; synth_cleanup >/dev/null 2>&1
fi
unset T1PW ADPW
[ "$INJECT_FAIL" = verify ] && chk "injected verification failure" FAIL "INJECT_FAIL=verify"
if grep -q "	FAIL	" "$CHK_FILE"; then say "verification failed: $(grep '	FAIL	' "$CHK_FILE" | cut -f1 | tr '\n' ';')"; rollback "verification failed"; fi

# ================================================================ 7. done
SWITCHING=0; trap '' INT TERM HUP
step "done"
say "RESULT: OK  (Digital MT now uses the own MedGemma 2 via the gateway; tools $L_TOOLS; backup $BK)"
say "Back to Azure at any time (no rebuild, ~1 min):  /bin/bash $SW azure      status: /bin/bash $SW status"
say "Full rollback (code + image + files):          /bin/bash $RB $BK"
write_result ok "LLM_PROVIDER=local_openai deployed and verified"
release; cleanup; trap - EXIT; exit 0
