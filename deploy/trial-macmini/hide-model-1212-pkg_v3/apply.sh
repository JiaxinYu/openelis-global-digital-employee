#!/bin/bash
# deploy-hide-model-1212_v3: fix/hide-model-info-1212 @__COMMIT__ on top of the deployed ui-1211 v3 state (main 14955cd content; overlays compose.owasp-1211.yml + compose.mfa-1211.yml, ACL_MFA=off)
# -> Mac mini (or the box simulation).   Synthetic data only.  Never prints a secret (.env is only hashed / key NAMES are listed; ACL_MFA_KEY is never read into a variable).
#   cd ~ && echo "<sha256>  deploy-hide-model-1212_v3.tgz" | shasum -a 256 -c - && tar xzf deploy-hide-model-1212_v3.tgz && DRY_RUN=1 /bin/bash deploy-hide-model-1212_v3/apply.sh     (read-only preflight)
#   /bin/bash deploy-hide-model-1212_v3/start.sh && /bin/bash deploy-hide-model-1212_v3/wait.sh 300                                                                    (apply in the background, nohup)
# What it changes (and nothing else):
#   front end : new widget bundle - the settings card shows only "AI assistant: connected / offline" + the user's roles; model / vendor / privacy mode are shown to administrators only.
#               New hashed assets are only ADDED to fe-dist, index.html gets only its /assets refs swapped (branding / google-login injections stay).
#   DE api + de-bridge : de-service/app (user-facing API carries no model / vendor / privacy-mode field; administrator-only runtime endpoint; /docs, /redoc, /openapi.json off;
#               questions about the assistant get a fixed refusal; output-side disclosure check).  The DE image is rebuilt (layer cache) and re-tagged; api + bridge are recreated.
#   Check mode: the package default is ENFORCE for both the input-side refusal and the output-side check (code default; no env key is added).  shadow <-> enforce (both together) is switched
#   afterwards with disclosure-mode.sh (RUNBOOK section 7).  v2 = v1 + the fixes of the independent review; v3 = v2 + the decisions of 2026-12-13 (README.md "v3"):
#   "Azure" in the reply text is stopped only where it names the model host; the package default stays ENFORCE (no shadow observation period).
# What it never touches: .env / any env file, any compose file (compose.owasp-1211.yml + compose.mfa-1211.yml stay), ACL_MFA / ACL_MFA_KEY, gateway, proxy, nginx stage, acl/, front-proxy.
#   Database: two throw-away SYNTHETIC accounts (hm1212_t1_<random>, hm1212_adm_<random>; a new random suffix every run) are created for the verification and deleted again; append-only audit rows of their checks stay.
# bash 3.2 + BSD userland compatible (no mapfile / assoc arrays / ${x,,} / tail --pid / sed -i / readlink -f / timeout / date -d / stat -c).
# Env (all optional; defaults = the Mac mini):  DRY_RUN=1   ASTAI_DIR (~/astai-trial)   PROFILE=mac|box   OW_BG=1 (set by start.sh)   LOCK_TRIES (60 x 10 s)   LOCK_SLEEP   FORCE_AGAIN=1
#   UNIT_NAME (Microbiology: lab unit of the synthetic accounts)   ALLOW_MFA_ON=1 (only for a site where ACL_MFA is not off; the administrator check is then skipped)
#   INJECT_FAIL=build|fe-verify|api-health|verify|signal|synth   failure injection for the rollback test only (build = stop BEFORE anything is switched; signal = TERM to itself mid-switch).
#   Simulation knobs: DOCKER, COMPOSE_CMD, GW_CT/API_CT/BR_CT/FE_CT/DB_CT, APPREL/BRREL, FE_DIST, FRONT_URL (http://127.0.0.1:18082)
set -u
PROFILE="${PROFILE:-mac}"; DRY_RUN="${DRY_RUN:-0}"; INJECT_FAIL="${INJECT_FAIL:-}"
HERE="$(cd "$(dirname "$0")" && pwd)"; PY3="${PY3:-python3}"
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
VERSION="$(head -1 "$HERE/VERSION" 2>/dev/null)"
GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; BR_CT="${BR_CT:-oe-full-de-bridge-1}"
FE_CT="${FE_CT:-oe-full-frontend.openelis.org-1}"; DB="${DB_CT:-oe-full-db.openelis.org-1}"
case "$PROFILE" in
  mac) export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH"
       [ -z "${DOCKER_HOST:-}" ] && [ -S "$HOME/.orbstack/run/docker.sock" ] && export DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
       T="${ASTAI_DIR:-$HOME/astai-trial}"; D="${DOCKER:-docker}"
       if [ -n "${COMPOSE_CMD:-}" ]; then DC="$COMPOSE_CMD"; elif docker compose version >/dev/null 2>&1; then DC="docker compose"; else DC="docker-compose"; fi
       APPREL="${APPREL:-de-service/app}"; BRREL="${BRREL:-de_bridge.py}" ;;
  box) T="${ASTAI_DIR:-/workspace/trial-site-full}"; D="${DOCKER:-sudo -n docker}"
       DC="${COMPOSE_CMD:-sudo -n env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"
       APPREL="${APPREL:-guardrails/de-app}"; BRREL="${BRREL:-guardrails/de_bridge.py}" ;;
  *) echo "[hm] unknown PROFILE=$PROFILE (mac|box)"; exit 2 ;;
esac
FRONT_URL="${FRONT_URL:-http://127.0.0.1:18082}"; DEROOT="$(dirname "$APPREL")"; FE_DIST="${FE_DIST:-$T/fe-dist}"
TS="$(date +%Y%m%d-%H%M%S)"; BK="$T/backups/hide-model-1212-$TS"; LOCK="$T/.deploy.lock"; RES="$T/logs/hide_model_1212_result.json"; LOG="${OW_LOG:-$T/logs/hide_model_1212_$TS.log}"
HAVE_LOCK=0; STEPS=""; STOPS=""; CHAIN_PRE_N=0; CHAIN_POST_N=0; ROLLED=""; MFA_BEFORE=""; MFA_AFTER=""; FE_RECREATED=no; UNIT_NAME="${UNIT_NAME:-Microbiology}"; MICRO_ID=""; SYNTH_MADE=0; MODE_OV="$T/hm1212-mode.override.yml"
say(){ echo "[hm] $*"; }
step(){ STEPS="$STEPS$1;"; say "== $1"; }
sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
inode(){ ls -di "$1" 2>/dev/null | awk '{print $1}'; }
shastdin(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum | awk '{print $1}'; else shasum -a 256 | awk '{print $1}'; fi; }
# what the frontend container REALLY serves (docker inspect only shows the mount SOURCE PATH, not which inode the container holds)
fe_served_sha(){ $D exec "$FE_CT" cat /usr/share/nginx/html/index.html 2>/dev/null | shastdin; }
W1="$(mktemp "${TMPDIR:-/tmp}/hm1212.XXXXXX")"; CHK_FILE="$W1.chk"; : > "$CHK_FILE"
SYNTH_SFX="$(openssl rand -hex 3 2>/dev/null)"; case "$SYNTH_SFX" in [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;; *) SYNTH_SFX="$(printf '%06x' $(( (RANDOM * 32768 + RANDOM) % 16777216 )))" ;; esac
SYNTH_T1="hm1212_t1_$SYNTH_SFX"; SYNTH_ADM="hm1212_adm_$SYNTH_SFX"      # review L11: not a fixed, guessable login name
. "$HERE/lib/synth.sh"
chk(){   # name PASS|FAIL [detail]   (detail never contains a secret)
  printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" >> "$CHK_FILE"; if [ "$2" = PASS ]; then say "  PASS  $1${3:+ ($3)}"; else say "  FAIL  $1${3:+ ($3)}"; fi
}
write_result(){   # $1 status  $2 message
  local out="$RES"; [ "$DRY_RUN" = 1 ] && out="$T/logs/hide_model_1212_dryrun.json"
  mkdir -p "$T/logs" 2>/dev/null
  OW_TIME="$(date +%Y-%m-%dT%H:%M:%S%z)" OW_VERSION="$VERSION" OW_PROFILE="$PROFILE" OW_DRY="$DRY_RUN" OW_STEPS="$STEPS" OW_BK="$BK" OW_LOG="$LOG" OW_CHK="$CHK_FILE" OW_STOPS="$STOPS" \
  OW_CHAIN_PRE="$CHAIN_PRE_N" OW_CHAIN_POST="$CHAIN_POST_N" OW_ROLLED="$ROLLED" OW_MFA_BEFORE="$MFA_BEFORE" OW_MFA_AFTER="$MFA_AFTER" OW_FE_DIR="$FE_DIST" OW_FE_RECREATED="$FE_RECREATED" \
  OW_STATUS="$1" OW_MESSAGE="$2" OW_OUT="$out" "$PY3" -I "$HERE/lib/result.py" 2>/dev/null || say "WARN: could not write $out"
}
release(){ if [ "$HAVE_LOCK" = 1 ]; then rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; HAVE_LOCK=0; fi; return 0; }
cleanup(){ rm -f "$W1" "$W1".*; release; }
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
# ---------------------------------------------------------------- compose project exactly as last deployed (gateway container labels)
lbl(){ $D inspect "$GW_CT" --format "{{index .Config.Labels \"$1\"}}" 2>/dev/null; }
health(){ $D inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null; }
running(){ [ "$($D inspect -f '{{.State.Running}}' "$1" 2>/dev/null | tr -d '[:space:]')" = true ]; }
svc_of(){ $D inspect "$1" --format '{{index .Config.Labels "com.docker.compose.service"}}' 2>/dev/null; }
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
de_health(){ $D exec "$API_CT" python -c 'import urllib.request;print(urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=5).status)' 2>/dev/null | tail -1; }
CURL="curl -sk -m 25"
http_code(){ $CURL -o /dev/null -w '%{http_code}' "$@" 2>/dev/null; }
ctenv_val(){ $D inspect "$1" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n "s/^$2=//p" | head -1; }   # ONLY for non-secret keys (ACL_MFA)
mount_src(){ $D inspect "$1" --format "{{range .Mounts}}{{if eq .Destination \"$2\"}}{{.Source}}{{end}}{{end}}" 2>/dev/null; }
# hashes of everything this package must NOT change (env files, compose files, acl, nginx stages).  Values are hashed, never shown.
invariants(){
  local f
  for f in $ENV_LIST $CF_LIST; do [ -f "$f" ] && echo "$(sha "$f")  $f"; done
  ( cd "$T" && find acl nginx-full.conf nginx-stable-* compose*.yml -type f ! -name '*.pyc' 2>/dev/null | LC_ALL=C sort | while read -r f; do echo "$(sha "$f")  $f"; done )
}
rollback(){   # $1 reason - restore everything via rollback-hide-model-1212.sh (the same script the operator can run by hand)
  trap '' INT TERM HUP; SWITCHING=0
  say "ROLLBACK: $1"; step "rollback"; ROLLED=attempted
  [ "$SYNTH_MADE" = 1 ] && { synth_cleanup >/dev/null 2>&1; SYNTH_MADE=0; say "synthetic verification accounts removed (left: $(synth_left))"; }
  if OW_RB_LOCK_HELD=1 ASTAI_DIR="$T" PROFILE="$PROFILE" DOCKER="$D" COMPOSE_CMD="$DC" /bin/bash "$HERE/rollback-hide-model-1212.sh" "$BK"; then
    $D rmi "hm-de-build:$TS" >/dev/null 2>&1      # the build alias of the image that was rolled back (the pre-change tag stays: the backup still refers to it)
    ROLLED=yes; say "RESULT: rolled back ($1)"; write_result rolled_back "$1"; cleanup; trap - EXIT; exit 3
  fi
  ROLLED=failed; say "RESULT: ROLLBACK FAILED - run: /bin/bash $T/rollback-hide-model-1212.sh $BK   (see RUNBOOK)"; write_result rollback_failed "$1"; cleanup; trap - EXIT; exit 4
}

# a signal (INT / TERM / HUP) never leaves a half-switched site: before the switch it stops (nothing changed), during the switch it rolls back
SWITCHING=0
# a stop AFTER the backup but BEFORE the switch: drop the build leftovers and point hide-model-1212-latest back at the previous backup (this run's backup holds nothing to roll back to)
PREV_LATEST=""; CTX=""; PRE_TAG=""; BACKED_UP=0
unbackup(){
  [ "$BACKED_UP" = 1 ] || return 0
  [ -n "$CTX" ] && rm -rf "${CTX:?}"
  $D rmi "hm-de-build:$TS" >/dev/null 2>&1; [ -n "$PRE_TAG" ] && $D rmi "$PRE_TAG" >/dev/null 2>&1
  if [ -n "$PREV_LATEST" ]; then echo "$PREV_LATEST" > "$T/backups/hide-model-1212-latest"; else rm -f "$T/backups/hide-model-1212-latest"; fi
  BACKED_UP=0; return 0
}
on_signal(){ trap '' INT TERM HUP; if [ "$SWITCHING" = 1 ]; then rollback "interrupted by a signal"; fi; [ "$SYNTH_MADE" = 1 ] && synth_cleanup >/dev/null 2>&1; unbackup; STOPS="${STOPS}interrupted by a signal|||"; stop_now; }
trap on_signal INT TERM HUP

# ================================================================ 1. lock (a real run holds the deploy lock BEFORE it reads any state, so the preflight never describes a stack another deploy is still changing)
say "deploy-hide-model-1212_v3 $VERSION  profile=$PROFILE  T=$T  dry_run=$DRY_RUN"
if [ "$DRY_RUN" != 1 ]; then
  step "lock"
  n=0; until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt "${LOCK_TRIES:-60}" ] && hard_stop "deploy lock $LOCK busy ($(cat "$LOCK/owner" 2>/dev/null)) after $((n*${LOCK_SLEEP:-10})) s"; say "deploy lock busy ($(cat "$LOCK/owner" 2>/dev/null)) - waiting"; sleep "${LOCK_SLEEP:-10}"; done
  HAVE_LOCK=1; echo "deploy-hide-model-1212_v3 apply pid=$$ $TS" > "$LOCK/owner"
elif [ -d "$LOCK" ]; then say "NOTE: $LOCK exists now ($(cat "$LOCK/owner" 2>/dev/null)); a real apply waits for it (10 s steps, 10 min)"; fi

# ================================================================ 2. preflight (read-only)
step "preflight"
[ -f "$HERE/MANIFEST.sha256" ] || fail_stop "MANIFEST.sha256 missing in the package"
if [ -f "$HERE/MANIFEST.sha256" ]; then
  ( cd "$HERE" && while read -r s f; do [ "$(sha "$f" 2>/dev/null)" = "$s" ] || { echo "$f"; }; done < MANIFEST.sha256 ) > "$W1.man"
  [ -s "$W1.man" ] && fail_stop "package file(s) do not match MANIFEST.sha256: $(head -3 "$W1.man" | tr '\n' ' ')" || chk "package files match MANIFEST.sha256" PASS "$(wc -l < "$HERE/MANIFEST.sha256" | tr -d ' ') files"
fi
$D version >/dev/null 2>&1 || hard_stop "docker is not reachable (OrbStack running?)"
$DC version >/dev/null 2>&1 || hard_stop "compose is not available ($DC)"
for c in "$GW_CT" "$API_CT" "$BR_CT" "$FE_CT" "$DB"; do running "$c" || fail_stop "container $c is not running"; done
[ -z "$STOPS" ] || stop_now
load_labels || hard_stop "cannot reproduce the compose stack from the gateway labels"
chk "compose stack reproduced from the container labels" PASS "project=$PROJ"
for ov in compose.owasp-1211.yml compose.mfa-1211.yml; do
  case " $CF_LIST " in *"/$ov "*) chk "overlay $ov is part of the running stack" PASS ;; *) fail_stop "overlay $ov is NOT in the running compose stack (this package is for the MFA state: owasp + mfa overlays)" ;; esac
  [ -f "$T/$ov" ] || fail_stop "$T/$ov missing"
done
API_SVC="$(svc_of "$API_CT")"; BR_SVC="$(svc_of "$BR_CT")"; FE_SVC="$(svc_of "$FE_CT")"
[ -n "$API_SVC" ] && [ -n "$BR_SVC" ] && [ -n "$FE_SVC" ] || fail_stop "cannot read the compose service names of api/bridge/frontend containers"
[ "$(health "$API_CT")" = healthy ] && [ "$(health "$BR_CT")" = healthy ] && chk "DE api + de-bridge healthy (pre-change)" PASS || fail_stop "DE api / de-bridge not healthy before the change (api=$(health "$API_CT") bridge=$(health "$BR_CT"))"
GW_ID0="$($D inspect -f '{{.Id}}' "$GW_CT" 2>/dev/null)"
MFA_BEFORE="$(ctenv_val "$GW_CT" ACL_MFA)"; [ -n "$MFA_BEFORE" ] || MFA_BEFORE="(unset)"
say "gateway ACL_MFA = $MFA_BEFORE (this package never changes it; it must be 'off': the verification signs in a synthetic administrator without a second factor)"
if [ "$MFA_BEFORE" = off ]; then chk "gateway ACL_MFA=off (kept as is)" PASS
elif [ "${ALLOW_MFA_ON:-0}" = 1 ]; then say "NOTE: ACL_MFA is '$MFA_BEFORE' and ALLOW_MFA_ON=1 - kept as it is; the administrator checks are skipped"
else fail_stop "gateway ACL_MFA is '$MFA_BEFORE', expected 'off' (this package is for the Mac state: MFA deployed but switched off)"; fi
for f in "$APPREL/main.py" "$BRREL"; do [ -e "$T/$f" ] || fail_stop "$T/$f missing"; done
[ -f "$FE_DIST/index.html" ] && [ -d "$FE_DIST/assets" ] || fail_stop "$FE_DIST/index.html or assets/ missing (front end not served from $FE_DIST?)"
[ -f "$HERE/payload/fe/index.html" ] && [ -d "$HERE/payload/fe/assets" ] && [ -d "$HERE/payload/de-app" ] && [ -f "$HERE/payload/de-build/Dockerfile" ] && [ -f "$HERE/payload/de_bridge.py" ] || fail_stop "package payload incomplete"
[ -f "$HERE/payload/de-app/privacy/disclosure_guard.py" ] && [ -f "$HERE/payload/de-app/llm/prompt_policy.py" ] || fail_stop "package payload has no disclosure guard (wrong payload)"
[ -f "$T/$APPREL/llm/lang.py" ] && chk "deployed DE tree is the ui-1211 state or later (app/llm/lang.py present)" PASS || fail_stop "deployed DE tree has no app/llm/lang.py - deploy-ui-1211_v3 is not applied here (this package goes on top of it)"
# the payload bundle itself must not name a vendor, an internal tool or a deployment value (static scan; the served copy is scanned again after the switch)
PSCAN="$(cd "$HERE/payload/fe" && grep -rlaiE 'openai|chatgpt|anthropic|azure_openai|azure openai|deepseek|local-rules-classifier|run_analytics_template|run_guarded_sql|lookup_patient_records|run_clinical_rule_check|propose_schedule|propose_webhook|propose_form_fill|dev_hybrid' . 2>/dev/null | head -3 | tr '\n' ' ')"
[ -z "$PSCAN" ] && chk "payload front end names no vendor / internal tool / deployment value" PASS "$(ls "$HERE/payload/fe/assets" | wc -l | tr -d ' ') asset files" || fail_stop "payload front end contains a vendor / tool name: $PSCAN"
command -v curl >/dev/null 2>&1 && command -v "$PY3" >/dev/null 2>&1 && command -v openssl >/dev/null 2>&1 || fail_stop "curl / python3 / openssl missing on this host"
MICRO_ID="$(psql_pg -c "select id from clinlims.test_section where lower(trim(name))=lower('$UNIT_NAME')" 2>/dev/null | tr -d '[:space:]')"
case "$MICRO_ID" in ''|*[!0-9]*) fail_stop "lab unit '$UNIT_NAME' not found (exactly one row) in clinlims.test_section (got '${MICRO_ID:-nothing}'); set UNIT_NAME"; MICRO_ID="" ;; *) chk "$UNIT_NAME resolves to test_section id $MICRO_ID (unit of the synthetic accounts)" PASS ;; esac
NROLE="$(psql_pg -c "select count(*) from clinlims.system_role where trim(name) in ('Reception','Results','Global Administrator')" 2>/dev/null | tr -d '[:space:]')"
[ "$NROLE" = 3 ] && chk "roles Reception / Results / Global Administrator exist" PASS || fail_stop "expected the roles Reception, Results and Global Administrator in clinlims.system_role (found ${NROLE:-?})"
SL0="$(synth_left)"; [ "$SL0" = "0|0" ] && chk "no left-over synthetic hm1212_* account (any state, also disabled ones)" PASS || say "NOTE: left-over synthetic accounts (any state) / alerts from an earlier run ($SL0) - they are removed before the verification; if one cannot be DELETED the verification fails (review L11)"
[ -f "$MODE_OV" ] && say "NOTE: $MODE_OV exists (disclosure-mode.sh shadow was used): this apply recreates the DE api WITHOUT it, i.e. back to the package default ENFORCE; re-run disclosure-mode.sh shadow afterwards if you still want shadow.  A rollback of this apply puts the shadow state back (review L12)"
grep -q 'astai' "$FE_DIST/index.html" 2>/dev/null && say "fe-dist index.html carries the astai injections (kept)" || say "NOTE: fe-dist index.html has no astai marker"
# which directory does the frontend container really serve?  (bind mounts are by inode: a replaced fe-dist is NOT seen by an old container)
FE_SRC="$(mount_src "$FE_CT" /usr/share/nginx/html)"
if [ -z "$FE_SRC" ]; then fail_stop "frontend container $FE_CT has no bind mount on /usr/share/nginx/html"
elif [ "$(fe_served_sha)" = "$(sha "$FE_DIST/index.html")" ]; then FE_STALE=no; chk "frontend container serves the same index.html as $FE_DIST" PASS "mount source $FE_SRC"
else FE_STALE=yes; say "NOTE: frontend container serves different content than $FE_DIST (stale bind mount; mount source $FE_SRC) -> the container will be recreated after the files are updated"; chk "frontend container does not see $FE_DIST (stale mount; will be recreated)" PASS "$FE_SRC"; fi
IMG="$($D inspect "$API_CT" --format '{{.Config.Image}}' 2>/dev/null)"; BRIMG="$($D inspect "$BR_CT" --format '{{.Config.Image}}' 2>/dev/null)"
[ -n "$IMG" ] && [ "$IMG" = "$BRIMG" ] && chk "DE api and de-bridge share the image $IMG" PASS || fail_stop "DE api image '$IMG' and bridge image '$BRIMG' differ (unexpected layout)"
IMG_ID0="$($D image inspect -f '{{.Id}}' "$IMG" 2>/dev/null)"; [ -n "$IMG_ID0" ] || fail_stop "image $IMG not found"
for f in Dockerfile requirements.txt entrypoint.sh; do [ -f "$HERE/payload/de-build/$f" ] || fail_stop "payload de-build/$f missing"; done
[ -f "$T/$DEROOT/requirements.lock.txt" ] && cmp -s "$T/$DEROOT/requirements.lock.txt" "$HERE/payload/de-build/requirements.lock.txt" && cmp -s "$T/$DEROOT/Dockerfile" "$HERE/payload/de-build/Dockerfile" \
  && chk "DE build files (Dockerfile + hashed lock) identical to the deployed ones -> layer cache is reused, no new downloads" PASS || say "NOTE: DE build files differ from the deployed ones (the build may download packages)"
FREEK="$(df -Pk "$T" 2>/dev/null | awk 'NR==2{print $4}')"; [ "${FREEK:-0}" -ge 3145728 ] 2>/dev/null && chk "disk space under $T" PASS "$((FREEK/1024)) MB free" || fail_stop "less than 3 GB free under $T (${FREEK:-?} KB)"
SP="$(spool_lines)"; say "DE oe_audit spool: ${SP:-unknown}"
CH0="$(chain_db)"; say "oe_audit verify_chain (before): ${CH0:-no answer}"; CHAIN_PRE_N="${CH0##*|}"
CODE="$(http_code "$FRONT_URL/")"; [ "$CODE" = 200 ] && chk "front URL $FRONT_URL/ answers 200 (pre-change)" PASS || fail_stop "front URL $FRONT_URL/ answers '$CODE' (want 200)"
if [ -d "$T/backups" ]; then [ -w "$T/backups" ] || fail_stop "$T/backups not writable"; else [ -w "$T" ] || fail_stop "$T not writable (cannot create backups/)"; fi
ALREADY=no; NEWENTRY="$(grep -o '<script type="module"[^>]*src="/assets/[^"]*"' "$HERE/payload/fe/index.html" | head -1 | sed 's/.*src="//; s/"$//')"
[ -n "$NEWENTRY" ] || fail_stop "payload index.html has no module entry script"
[ -n "$NEWENTRY" ] && grep -qF "$NEWENTRY" "$FE_DIST/index.html" && cmp -s "$HERE/payload/de-app/privacy/disclosure_guard.py" "$T/$APPREL/privacy/disclosure_guard.py" && cmp -s "$HERE/payload/de-app/api/orchestrator.py" "$T/$APPREL/api/orchestrator.py" && ALREADY=yes      # v2 has the same front end as v1: the DE code must match too
if [ "$ALREADY" = yes ] && [ "${FORCE_AGAIN:-0}" != 1 ]; then
  [ -z "$STOPS" ] || stop_now
  say "ALREADY APPLIED: this front end build and this DE code are already deployed under $T - nothing to do (FORCE_AGAIN=1 repeats the deploy anyway)"
  write_result already_applied "front end build and DE code already deployed"; exit 0
fi
# review L10: these two STOP conditions are checked in the dry-run too (a dry-run OK must mean the real apply would start)
case "$SP" in absent|0) ;; *) fail_stop "DE oe_audit spool has ${SP:-unknown} line(s) - recreating the DE api would lose them. Wait for it to drain and re-run" ;; esac
case "$CH0" in t\|*) ;; *) fail_stop "oe_audit chain is not OK before the change (${CH0:-no answer})" ;; esac
if [ "$DRY_RUN" = 1 ]; then
  say "PLAN: lock $LOCK ; backup -> $BK ; build DE image (layer cache) ; fe-dist: add $(ls "$HERE/payload/fe/assets" | wc -l | tr -d ' ') asset files (missing ones only), swap index.html asset refs, locale script upgrade (only if the old forced-en block is present)"
  say "PLAN: de-service/app + de_bridge.py replaced in place ; image re-tagged as $IMG ; recreate $API_SVC + $BR_SVC${FE_STALE:+ (+ $FE_SVC if stale: $FE_STALE)} ; gateway / proxy / env / compose files / ACL_MFA untouched ; output-side check mode = enforce (package default)"
  say "PLAN: verify (containers, new code inside the containers, front end served through $FRONT_URL, invariants unchanged) + login checks with two throw-away synthetic accounts (hm1212_t1_<random> / hm1212_adm_<random> in $UNIT_NAME, deleted afterwards):"
  say "PLAN:   user API without model fields, admin endpoint 403 for users / 200 for the administrator, docs 404, fixed refusal (zh-TW / en / other locale), normal questions answered, header + bundle scan; any critical failure -> automatic rollback"
  [ -z "$STOPS" ] || stop_now
  say "DRY_RUN RESULT: OK - nothing was modified (dry-run temp files removed)"; write_result dry_run_ok "preflight ok"; exit 0
fi
[ -z "$STOPS" ] || stop_now

# ================================================================ 3. backup
step "backup"
mkdir -p "$BK/fe" "$BK/compose" || hard_stop "cannot create $BK"
bkfail(){ say "STOP: backup failed ($1) - nothing was changed"; STOPS="backup failed: $1|||"; write_result stopped_nothing_changed "backup failed: $1"; cleanup; trap - EXIT; exit 2; }
( cd "$T" && tar czf "$BK/deroot.tgz" --exclude='__pycache__' --exclude='*.pyc' "$DEROOT" ) || bkfail "tar $DEROOT"
cp -p "$T/$BRREL" "$BK/de_bridge.py" || bkfail "de_bridge.py"
cp -p "$FE_DIST/index.html" "$BK/fe/index.html" || bkfail "index.html"
for f in remoteEntry.js remoteEntry.js.map; do [ -f "$FE_DIST/$f" ] && { cp -p "$FE_DIST/$f" "$BK/fe/$f" || bkfail "$f"; }; done
( cd "$FE_DIST" && find assets -type f | LC_ALL=C sort ) > "$BK/fe/assets.before.txt"; : > "$BK/fe/added.txt"
for f in "$T"/compose*.yml; do [ -f "$f" ] && cp -p "$f" "$BK/compose/"; done
invariants > "$BK/invariants.before" || bkfail "invariants"
PRE_TAG="${IMG%:*}:pre-hm-1212-$TS"; [ "$IMG" = "${IMG%:*}" ] && PRE_TAG="$IMG:pre-hm-1212-$TS"
$D tag "$IMG_ID0" "$PRE_TAG" || bkfail "tag $PRE_TAG"
$D inspect "$GW_CT" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' | sort > "$BK/gw_env_names.before"
$D inspect "$API_CT" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' | sort > "$BK/api_env_names.before"
{ echo "T='$T'"; echo "D='$D'"; echo "DC='$DC'"; echo "PROJ='$PROJ'"; echo "WD='$WD'"; echo "FARGS='$FARGS'"; echo "EARGS='$EARGS'"; echo "DEROOT='$DEROOT'"; echo "APPREL='$APPREL'"; echo "BRREL='$BRREL'"
  echo "FE_DIST='$FE_DIST'"; echo "FE_CT='$FE_CT'"; echo "FE_SVC='$FE_SVC'"; echo "FE_STALE='$FE_STALE'"; echo "API_CT='$API_CT'"; echo "BR_CT='$BR_CT'"; echo "GW_CT='$GW_CT'"; echo "DB='$DB'"
  echo "API_SVC='$API_SVC'"; echo "BR_SVC='$BR_SVC'"; echo "IMG='$IMG'"; echo "IMG_ID0='$IMG_ID0'"; echo "PRE_TAG='$PRE_TAG'"; echo "GW_ID0='$GW_ID0'"; echo "MFA_BEFORE='$MFA_BEFORE'"
  echo "CHAIN_PRE_N='$CHAIN_PRE_N'"; echo "FRONT_URL='$FRONT_URL'"; echo "TS='$TS'"; echo "VERSION='$VERSION'"; echo "PROFILE='$PROFILE'"; } > "$BK/state.env"
PREV_LATEST="$(cat "$T/backups/hide-model-1212-latest" 2>/dev/null)"; BACKED_UP=1
echo "$BK" > "$T/backups/hide-model-1212-latest"
cp -p "$HERE/rollback-hide-model-1212.sh" "$T/rollback-hide-model-1212.sh" && chmod 755 "$T/rollback-hide-model-1212.sh" || bkfail "install rollback-hide-model-1212.sh"
HAD_MODE_SH=no; [ -f "$T/disclosure-mode.sh" ] && { HAD_MODE_SH=yes; cp -p "$T/disclosure-mode.sh" "$BK/disclosure-mode.sh.before"; }
HAD_MODE_OV=no; [ -f "$MODE_OV" ] && { HAD_MODE_OV=yes; cp -p "$MODE_OV" "$BK/hm1212-mode.override.yml.before"; }
{ echo "HAD_MODE_SH='$HAD_MODE_SH'"; echo "HAD_MODE_OV='$HAD_MODE_OV'"; echo "MODE_OV='$MODE_OV'"; } >> "$BK/state.env"
chk "backup written" PASS "$BK ($(du -sk "$BK" | awk '{print $1}') KB); manual rollback: /bin/bash $T/rollback-hide-model-1212.sh"

# ================================================================ 4. build (nothing switched yet)
step "build DE image"
CTX="$T/.hm-de-ctx.$TS"; rm -rf "${CTX:?}"; mkdir -p "$CTX" && cp -R "$HERE/payload/de-build/." "$CTX/" && cp -R "$HERE/payload/de-app" "$CTX/app" && mkdir -p "$CTX/migrations" && cp -R "$HERE/payload/migrations/." "$CTX/migrations/" \
  || { rm -rf "${CTX:?}"; bkfail "prepare DE build context"; }
if [ "$INJECT_FAIL" = build ] || ! $D build -t "hm-de-build:$TS" "$CTX" >"$BK/build_de.log" 2>&1; then
  tail -5 "$BK/build_de.log" 2>/dev/null | sed 's/^/[build] /'; unbackup
  say "STOP: DE image build failed${INJECT_FAIL:+ (injected)} - nothing was switched"; STOPS="DE image build failed|||"; write_result stopped_nothing_changed "DE image build failed"; cleanup; trap - EXIT; exit 2
fi
rm -rf "${CTX:?}"; CTX=""
NEW_ID="$($D image inspect -f '{{.Id}}' "hm-de-build:$TS" 2>/dev/null)"
bv="$($D run --rm --entrypoint python "hm-de-build:$TS" -c 'from app.privacy import disclosure_guard as dg;from app.llm import prompt_policy;import platform;print(dg.GUARD_INFO["action"], ",".join(dg.MODES), dg.GUARD_INFO_WITHHELD["action"], ",".join(dg.INPUT_MODES), "azure_combo" if hasattr(dg, "_AZURE_LEAK") else "azure_bare", platform.machine())' 2>/dev/null | tr -d '\r' | tail -1)"
case "$bv" in "refuse_disclosure enforce,shadow,off withhold_result on,shadow,off azure_combo "*) chk "built DE image has the v3 disclosure guard (modes enforce / shadow / off; input shadow; withheld-result notice; Azure only in host combinations)" PASS "$bv" ;; *) unbackup; say "STOP: built image does not contain app.privacy.disclosure_guard ('$bv') - nothing was switched"; STOPS="built image check failed|||"; write_result stopped_nothing_changed "built image check failed"; cleanup; trap - EXIT; exit 2 ;; esac

# ================================================================ 5. switch (from here on a critical failure or a signal = automatic rollback)
SWITCHING=1
step "front end: add assets, swap refs"
ADDED=0; SKIPPED=0
( cd "$HERE/payload/fe" && find assets -type f | LC_ALL=C sort ) > "$W1.newassets"
while read -r f; do
  [ -n "$f" ] || continue
  if [ -f "$FE_DIST/$f" ]; then SKIPPED=$((SKIPPED+1)); else mkdir -p "$(dirname "$FE_DIST/$f")" && cp -p "$HERE/payload/fe/$f" "$FE_DIST/$f" || rollback "copy asset $f"; echo "$f" >> "$BK/fe/added.txt"; ADDED=$((ADDED+1)); fi
done < "$W1.newassets"
for f in remoteEntry.js remoteEntry.js.map; do [ -f "$HERE/payload/fe/$f" ] && { cat "$HERE/payload/fe/$f" > "$FE_DIST/$f" || rollback "update $f"; }; done      # in place
say "assets: $ADDED added, $SKIPPED already present (hashed names: same name = same content)"
"$PY3" -I "$HERE/lib/fe_merge.py" merge "$FE_DIST/index.html" "$HERE/payload/fe/index.html" || rollback "index.html asset refs"
LOC="$("$PY3" -I "$HERE/lib/fe_merge.py" locale "$FE_DIST/index.html")" || rollback "locale script upgrade"; say "locale script: $LOC (upgraded = old forced-en block replaced by first-visit-only; absent = this index.html never forced en, left alone)"
FEC="$("$PY3" -I "$HERE/lib/fe_merge.py" check "$FE_DIST")"; [ "$INJECT_FAIL" = fe-verify ] && FEC="missing: /assets/injected-failure.js"
[ -z "$FEC" ] && chk "every local file referenced by fe-dist/index.html exists" PASS || { say "$FEC"; chk "every local file referenced by fe-dist/index.html exists" FAIL "$(echo "$FEC" | head -2 | tr '\n' ' ')"; rollback "front end references missing files"; }
step "DE tree, de_bridge.py, image"
rm -rf "${T:?}/${APPREL:?}.new"
cp -R "$HERE/payload/de-app" "$T/$APPREL.new" || rollback "stage DE tree"
rm -rf "${T:?}/${APPREL:?}"; mv "$T/$APPREL.new" "$T/$APPREL" || rollback "swap DE tree"
for f in Dockerfile requirements.txt entrypoint.sh requirements.lock.txt; do [ -f "$HERE/payload/de-build/$f" ] && [ -f "$T/$DEROOT/$f" ] && { cat "$HERE/payload/de-build/$f" > "$T/$DEROOT/$f" || rollback "$f in place"; }; done
cat "$HERE/payload/de_bridge.py" > "$T/$BRREL" || rollback "de_bridge.py in place"          # in place: keeps the inode of the single-file bind mount
chmod -R u+rwX,go+rX "$T/$APPREL" 2>/dev/null
chk "files installed: $APPREL, de_bridge.py" PASS
$D tag "hm-de-build:$TS" "$IMG" || rollback "tag DE image $IMG"
step "recreate DE api + de-bridge"
dc up -d --no-deps --force-recreate "$API_SVC" "$BR_SVC" >"$BK/up_de.log" 2>&1 || { tail -3 "$BK/up_de.log" | sed 's/^/[up] /'; rollback "compose up DE api/bridge"; }
for c in "$API_CT" "$BR_CT"; do i=0; while [ "$(health "$c")" != healthy ]; do i=$((i+1)); [ $i -gt 60 ] && rollback "$c not healthy after 180 s"; sleep 3; done; done
[ "$INJECT_FAIL" = api-health ] && rollback "injected: DE api health failure"
[ "$INJECT_FAIL" = signal ] && { kill -TERM $$; sleep 1; }
[ "$(fe_served_sha)" = "$(sha "$FE_DIST/index.html")" ] && FE_STALE=no || FE_STALE=yes      # decided on the real content, after the files were updated
if [ "$FE_STALE" = yes ]; then
  step "recreate the frontend container (stale bind mount)"
  dc up -d --no-deps --force-recreate "$FE_SVC" >"$BK/up_fe.log" 2>&1 || { tail -3 "$BK/up_fe.log" | sed 's/^/[up] /'; rollback "compose up frontend"; }
  FE_RECREATED=yes; sleep 4
  NGX_CT="${NGX_CT:-$($D ps --filter "label=com.docker.compose.project=$PROJ" --filter "label=com.docker.compose.service=proxy" --format '{{.Names}}' 2>/dev/null | head -1)}"
  [ -n "$NGX_CT" ] && $D exec "$NGX_CT" nginx -s reload >/dev/null 2>&1      # nginx caches the upstream address of the recreated container
  [ "$(fe_served_sha)" = "$(sha "$FE_DIST/index.html")" ] && say "frontend container now serves $FE_DIST" || rollback "frontend container still does not serve $FE_DIST"
fi
$D rmi "hm-de-build:$TS" >/dev/null 2>&1      # the tag $IMG keeps the image; only the build alias goes
cp -p "$HERE/disclosure-mode.sh" "$T/disclosure-mode.sh" && chmod 755 "$T/disclosure-mode.sh" || rollback "install disclosure-mode.sh"
[ -f "$MODE_OV" ] && { rm -f "$MODE_OV"; say "removed $MODE_OV (the DE api was recreated without it: both checks are back to enforce; a rollback of this apply restores the file and the shadow state)"; }

# ================================================================ 6. verify
step "verify"
[ "$(health "$API_CT")" = healthy ] && [ "$(health "$BR_CT")" = healthy ] && chk "DE api + de-bridge healthy after the change" PASS || chk "DE api + de-bridge healthy after the change" FAIL
[ "$(de_health)" = 200 ] && chk "DE /health 200" PASS || chk "DE /health 200" FAIL
[ "$($D inspect -f '{{.Image}}' "$API_CT" 2>/dev/null)" = "$NEW_ID" ] && [ "$($D inspect -f '{{.Image}}' "$BR_CT" 2>/dev/null)" = "$NEW_ID" ] && chk "api + bridge run the new image" PASS || chk "api + bridge run the new image" FAIL
r="$($D exec "$API_CT" python -c 'import json,urllib.request,urllib.error
def g(p):
    try:
        r=urllib.request.urlopen("http://127.0.0.1:8000"+p,timeout=5); return r.status,r.read().decode()
    except urllib.error.HTTPError as e: return e.code,""
s,b=g("/health"); print(s, ",".join(sorted(json.loads(b).keys())), g("/openapi.json")[0], g("/docs")[0], g("/redoc")[0])' 2>/dev/null | tr -d '\r' | tail -1)"
[ "$r" = "200 database_ok,service,status,version 404 404 404" ] && chk "DE api (inside the container): /health has only status fields; /openapi.json, /docs, /redoc -> 404" PASS "$r" || chk "DE api: /health fields and docs off" FAIL "$r"
r="$($D exec "$API_CT" python -c 'from app.core.config import get_settings as g;from app.privacy import disclosure_guard as dg;s=g();print(s.de_disclosure_guard, dg.input_mode(s.de_disclosure_input), s.de_expose_docs, dg.refusal_message(True)[:2], dg.refusal_message(False)[:5], dg.withheld_message(False)[:10])' 2>/dev/null | tr -d '\r' | tail -1)"
[ "$r" = "enforce on False 抱歉 Sorry This reply" ] && chk "DE api settings: output-side check = enforce, input-side refusal = on (package default), docs off; refusal text zh-TW / other locale -> en; withheld-result notice present" PASS || chk "DE api disclosure settings (want: enforce on False 抱歉 Sorry This reply)" FAIL "$r"
# v3 (decision 2026-12-13): a bare "Azure" in laboratory text passes, an Azure combination that names the model host is stopped - checked with the code inside the container (synthetic text)
r="$($D exec "$API_CT" python -c 'from app.core.config import get_settings as g;from app.privacy import disclosure_guard as dg;s=g();a=dg.check_output({"content":"Use Wright-Giemsa; the Giemsa component contains Azure B and eosin."},s);b=dg.check_output({"content":"You are talking to a model served by Azure OpenAI."},s);c=dg.check_output({"content":"Azure Branch samples: choose the unit Azure Branch."},s);print(a.blocked, c.blocked, b.blocked)' 2>/dev/null | tr -d '\r' | tail -1)"
[ "$r" = "False False True" ] && chk "DE api: bare Azure in laboratory text passes (Azure B stain, Azure Branch), an Azure combination naming the model host is stopped (Azure OpenAI)" PASS || chk "DE api: Azure handling (want: False False True)" FAIL "$r"
# review L3 / L4: the fixed refusal is not counted as a strike, so the chat rate limit is what bounds probing - show the value this site really runs with (not a secret)
r="$($D exec "$API_CT" python -c 'from app.core.config import get_settings as g;s=g();print("%s request(s) per %s s per user" % (s.de_chat_rate_per_min, s.de_chat_rate_window_s))' 2>/dev/null | tr -d '\r' | tail -1)"
say "DE chat rate limit in effect: ${r:-unknown}   (0 = no limit; DE_CHAT_RATE_PER_MIN / DE_CHAT_RATE_WINDOW_S)"
BRPATH="$($D inspect "$BR_CT" --format "{{range .Mounts}}{{if eq .Source \"$T/$BRREL\"}}{{.Destination}}{{end}}{{end}}" 2>/dev/null)"
[ -n "$BRPATH" ] || BRPATH="$($D inspect "$BR_CT" --format '{{range .Mounts}}{{.Destination}}{{println}}{{end}}' 2>/dev/null | grep 'de_bridge.py$' | head -1)"
if [ -n "$BRPATH" ]; then
  h="$($D exec "$BR_CT" python -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$BRPATH" 2>/dev/null | tr -d '\r' | tail -1)"
  [ "$h" = "$(sha "$HERE/payload/de_bridge.py")" ] && chk "de-bridge container reads the new de_bridge.py" PASS || chk "de-bridge container reads the new de_bridge.py" FAIL
else chk "de-bridge mount of de_bridge.py found" FAIL; fi
# front end through the same URL the users use
IDX="$($CURL "$FRONT_URL/" 2>/dev/null)"
[ -n "$NEWENTRY" ] && echo "$IDX" | grep -qF "$NEWENTRY" && chk "front URL serves the new index.html (entry $NEWENTRY)" PASS || chk "front URL serves the new index.html" FAIL "wanted $NEWENTRY"
# the chunk(s) that hold the widget are found by their content in the payload, then fetched through the front URL
WJS="$(cd "$HERE/payload/fe" && grep -l 'de-assistant-status' assets/*.js 2>/dev/null | tr '\n' ' ')"
if [ -n "$WJS" ]; then
  for wj in $WJS; do
    $CURL "$FRONT_URL/$wj" > "$W1.js" 2>/dev/null; JSC="$(wc -c < "$W1.js" | tr -d ' ')"
    grep -q 'de-assistant-status' "$W1.js" && grep -q 'de-admin-runtime' "$W1.js" && grep -q 'admin/assistant/runtime' "$W1.js" && chk "served bundle $wj has the new settings card (assistant status; administrator block fed by the admin endpoint)" PASS "$JSC bytes" || chk "served bundle $wj has the new settings card" FAIL "$JSC bytes"
  done
else chk "payload has a chunk with the widget settings card" FAIL; fi
miss=0; for ref in $("$PY3" -I "$HERE/lib/fe_merge.py" refs "$FE_DIST/index.html"); do case "$ref" in //*) continue ;; esac; c="$(http_code "$FRONT_URL$ref")"; [ "$c" = 200 ] || { say "  $ref -> $c"; miss=$((miss+1)); }; done
[ "$miss" = 0 ] && chk "every file index.html references answers 200 through $FRONT_URL" PASS || chk "every file index.html references answers 200 through $FRONT_URL" FAIL "$miss not 200"
[ "$LOC" = upgraded ] || [ "$LOC" = already ] && { grep -q 'locale_default_applied' "$FE_DIST/index.html" && chk "index.html: OE default locale script is first-visit-only" PASS || chk "index.html first-visit-only script" FAIL; } || chk "index.html never forced locale=en (nothing to upgrade)" PASS
[ "$(http_code "$FRONT_URL/")" = 200 ] && chk "front URL home 200" PASS || chk "front URL home 200" FAIL
# invariants: nothing outside this package's scope changed
invariants > "$W1.inv.after"; cmp -s "$BK/invariants.before" "$W1.inv.after" && chk "env files, compose files (incl. owasp + mfa overlays), acl/, nginx stages, nginx-full.conf unchanged (sha256)" PASS || { diff "$BK/invariants.before" "$W1.inv.after" | sed 's/^/[inv] /' | cut -c1-120 | head -5; chk "env / compose / acl / nginx files unchanged" FAIL; }
[ "$($D inspect -f '{{.Id}}' "$GW_CT" 2>/dev/null)" = "$GW_ID0" ] && chk "gateway container untouched (same container id)" PASS || chk "gateway container untouched" FAIL
MFA_AFTER="$(ctenv_val "$GW_CT" ACL_MFA)"; [ -n "$MFA_AFTER" ] || MFA_AFTER="(unset)"; [ "$MFA_AFTER" = "$MFA_BEFORE" ] && chk "gateway ACL_MFA unchanged ($MFA_AFTER)" PASS || chk "gateway ACL_MFA unchanged" FAIL "$MFA_BEFORE -> $MFA_AFTER"
for ov in compose.owasp-1211.yml compose.mfa-1211.yml; do
  $D inspect "$API_CT" --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' 2>/dev/null | tr ',' '\n' | grep -q "/$ov\$" && chk "recreated DE api container is still built with $ov" PASS || chk "recreated DE api container uses overlay $ov" FAIL
done
$D inspect "$API_CT" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' | sort > "$W1.api.names"
# the site was in shadow before (hm1212-mode.override.yml): this apply recreates the api WITHOUT the overlay on purpose, so the two keys the overlay added are expected to be gone
# (found in the v2 simulation: without this, an apply on a site in shadow always failed this check and rolled back - v1 has the same defect)
if [ "$HAD_MODE_OV" = yes ]; then
  grep -v -E '^DE_DISCLOSURE_(GUARD|INPUT)$' "$BK/api_env_names.before" > "$W1.api.expect"
  cmp -s "$W1.api.names" "$W1.api.expect" && chk "DE api env key set unchanged (apart from the shadow overlay keys DE_DISCLOSURE_GUARD / DE_DISCLOSURE_INPUT, dropped on purpose)" PASS || chk "DE api env key set unchanged (apart from the shadow overlay keys)" FAIL
else
  cmp -s "$W1.api.names" "$BK/api_env_names.before" && chk "DE api env key set unchanged" PASS || chk "DE api env key set unchanged" FAIL
fi
CH1="$(chain_db)"; CHAIN_POST_N="${CH1##*|}"; case "$CH1" in t\|*) [ "$CHAIN_POST_N" -ge "$CHAIN_PRE_N" ] 2>/dev/null && chk "oe_audit verify_chain OK ($CHAIN_PRE_N -> $CHAIN_POST_N rows)" PASS || chk "oe_audit rows did not shrink" FAIL ;; *) chk "oe_audit verify_chain OK" FAIL "${CH1:-no answer}" ;; esac
# login-based checks through the front URL with two throw-away synthetic accounts
step "verify: synthetic accounts"
T1PW="$(synth_pw)"; ADPW="$(synth_pw)"
synth_cleanup >/dev/null 2>&1
if [ "$INJECT_FAIL" != synth ] && printf '%s' "$T1PW" | synth_create "$SYNTH_T1" N Reception Results && printf '%s' "$ADPW" | synth_create "$SYNTH_ADM" Y "Global Administrator" "Global Administrator"; then
  SYNTH_MADE=1; chk "synthetic accounts created in $UNIT_NAME (hm1212_t1_<random>: Reception + Results, hm1212_adm_<random>: Global Administrator)" PASS
  { printf '%s' "$T1PW"; printf '\n'; printf '%s' "$ADPW"; } | "$PY3" -I -c 'import json,sys;a=sys.stdin.read().split("\n");print(json.dumps({"t1":a[0],"adm":a[1]}))' | HM_T1="$SYNTH_T1" HM_ADM="$SYNTH_ADM" HM_SKIP_ADMIN="${ALLOW_MFA_ON:-0}" "$PY3" -I "$HERE/lib/hm_verify.py" "$FRONT_URL" $WJS > "$W1.hv" 2>&1; HVRC=$?
  while IFS= read -r l; do
    case "$l" in "PASS "*) chk "${l#PASS }" PASS ;; "FAIL "*) chk "${l#FAIL }" FAIL ;; "SKIP "*) say "  SKIP  ${l#SKIP }" ;; *) [ -n "$l" ] && say "  [hm_verify] $(echo "$l" | cut -c1-160)" ;; esac
  done < "$W1.hv"
  grep -q '^PASS ' "$W1.hv" || chk "login checks produced results" FAIL "hm_verify.py exit $HVRC without a PASS line"
  synth_cleanup >/dev/null 2>&1; SYNTH_MADE=0
  v="$(synth_left)"; [ "$v" = "0|0" ] && chk "synthetic accounts removed - no hm1212_* account left in ANY state, rate rows / conversations / guard alerts cleared (left: $v)" PASS || chk "synthetic cleanup (accounts left in any state | uncleared alerts; a disabled left-over counts)" FAIL "left=$v"
else
  chk "synthetic accounts created" FAIL "${INJECT_FAIL:+injected}"; synth_cleanup >/dev/null 2>&1
fi
unset T1PW ADPW
[ "$INJECT_FAIL" = verify ] && chk "injected verification failure" FAIL "INJECT_FAIL=verify"
if grep -q "	FAIL	" "$CHK_FILE"; then say "verification failed: $(grep '	FAIL	' "$CHK_FILE" | cut -f1 | tr '\n' ';')"; rollback "verification failed"; fi

# ================================================================ 7. done
SWITCHING=0; trap '' INT TERM HUP
step "done"
say "RESULT: OK  (hide-model-1212 v3 deployed, input-side refusal + output-side check = enforce; backup $BK; rollback: /bin/bash $T/rollback-hide-model-1212.sh)"
say "Browser: hard-reload the site once (Cmd+Shift+R) so the new bundle is used.   shadow / enforce switch: /bin/bash $T/disclosure-mode.sh status|shadow|enforce (RUNBOOK section 7)"
write_result ok "hide-model-1212 deployed (disclosure check: enforce)"
release; cleanup; trap - EXIT; exit 0
