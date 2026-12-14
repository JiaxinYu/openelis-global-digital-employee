#!/bin/bash
# deploy-medgemma-trial_v2 / switch-llm_v2.sh - which LLM the Digital MT uses, WITHOUT a rebuild (recreates only the DE api container).
#   /bin/bash ~/astai-trial/switch-llm_v2.sh status          provider the running DE api uses (env value only; never a key) - read-only
#   /bin/bash ~/astai-trial/switch-llm_v2.sh azure           ONE-command rollback to Azure OpenAI: DE api recreated with the running compose files only (overlay left out)
#   /bin/bash ~/astai-trial/switch-llm_v2.sh local           own MedGemma 2: DE api recreated with the running compose files + compose.local-llm-1214.yml (+ fallback overlay if on)
#   /bin/bash ~/astai-trial/switch-llm_v2.sh fallback on|off LOCAL_LLM_FALLBACK_TO_AZURE via the tiny overlay compose.local-llm-fallback-1214.yml (applied now if local is active)
# Health inside the api container = lib/de_health_v2.sh (installed as medgemma-1214-de_health_v2.sh next to this script): root /health "200 ok" = liveness.
#   The root /health never carries assistant_ready (v1 waited for it and could never succeed); model readiness shows through the site.
#   'local' additionally waits until the api container reaches the gateway with the mounted key (GET $LOCAL_LLM_BASE_URL/models -> 200; only the status is shown).
# The overlay files stay on disk in both modes; no env file / existing compose file / secret is modified.  hm1212-mode.override.yml (shadow) is kept when present.
# A failed 'local' goes back to Azure automatically.  Uses the deploy lock.  bash 3.2 compatible.  Never prints a secret.
# Env: ASTAI_DIR (~/astai-trial)  DOCKER  COMPOSE_CMD  GW_CT/API_CT/DB_CT  LOCK_TRIES  LOCK_SLEEP  WAIT_TRIES (60 x 3 s)  DE_HEALTH_TRIES (20)  DE_HEALTH_SLEEP (3)
set -u
umask 022
export PATH="/usr/local/bin:/opt/homebrew/bin:/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH"
[ -z "${DOCKER_HOST:-}" ] && [ -S "$HOME/.orbstack/run/docker.sock" ] && export DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
SELF="$(cd "$(dirname "$0")" && pwd)"
CMD="${1:-status}"; ARG="${2:-}"
GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"
T="${ASTAI_DIR:-$HOME/astai-trial}"; D="${DOCKER:-docker}"
if [ -n "${COMPOSE_CMD:-}" ]; then DC="$COMPOSE_CMD"; elif docker compose version >/dev/null 2>&1; then DC="docker compose"; else DC="docker-compose"; fi
OV="$T/compose.local-llm-1214.yml"; FB="$T/compose.local-llm-fallback-1214.yml"; KN="$T/local-llm-1214.env"; SEC="$T/secrets/local_llm_key"; MODE_OV="$T/hm1212-mode.override.yml"
LOCK="$T/.deploy.lock"; HAVE_LOCK=0; LOGF="$T/logs/medgemma_1214_switch.log"; UPLOG="$T/logs/medgemma_1214_switch_up.log"
say(){ echo "[switch] $*"; }
HLF=""; for f in "$SELF/medgemma-1214-de_health_v2.sh" "$SELF/lib/de_health_v2.sh" "$T/medgemma-1214-de_health_v2.sh"; do [ -f "$f" ] && { HLF="$f"; break; }; done
[ -n "$HLF" ] || { say "STOP: helper medgemma-1214-de_health_v2.sh not found next to this script - nothing was changed"; exit 2; }
. "$HLF"
DE_HEALTH=""; DE_UPSTREAM=""
note(){ mkdir -p "$T/logs" 2>/dev/null && echo "$(date +%Y-%m-%dT%H:%M:%S%z) $*" >> "$LOGF" 2>/dev/null; }
release(){ if [ "$HAVE_LOCK" = 1 ]; then rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; HAVE_LOCK=0; fi; return 0; }
trap release EXIT
[ -d "$T" ] || { say "STOP: $T does not exist (ASTAI_DIR?)"; exit 2; }
$D version >/dev/null 2>&1 || { say "STOP: docker is not reachable (OrbStack running?)"; exit 2; }
lbl(){ $D inspect "$GW_CT" --format "{{index .Config.Labels \"$1\"}}" 2>/dev/null; }
health(){ $D inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null; }
svc_of(){ $D inspect "$1" --format '{{index .Config.Labels "com.docker.compose.service"}}' 2>/dev/null; }
ctenv_val(){ $D inspect "$1" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n "s/^$2=//p" | head -1; }      # ONLY non-secret keys
api_cfiles(){ $D inspect "$API_CT" --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' 2>/dev/null; }
spool_lines(){ $D exec "$API_CT" sh -c 'f=/tmp/oe_de_audit_spool.jsonl; if [ -f $f ]; then wc -l < $f | tr -d " "; else echo absent; fi' 2>/dev/null | tail -1; }
knobs_clean(){ ! grep -Eiq '^[[:space:]]*LOCAL_LLM_API_KEY[[:space:]]*=|[0-9a-f]{40,}|(api[_-]?key|token|secret|password)[[:space:]]*=' "$1" 2>/dev/null; }
load_labels(){
  PROJ="$(lbl com.docker.compose.project)"; CFILES="$(lbl com.docker.compose.project.config_files)"; EFILES="$(lbl com.docker.compose.project.environment_file)"; WD="$(lbl com.docker.compose.project.working_dir)"
  [ -n "$PROJ" ] && [ -n "$CFILES" ] || { say "$GW_CT has no compose labels - cannot reproduce its compose stack safely"; return 1; }
  FARGS=""; EARGS=""; CF_LIST=""; local OLDIFS="$IFS" f; IFS=,
  for f in $CFILES; do [ -f "$f" ] || { IFS="$OLDIFS"; say "compose file $f (from labels) missing"; return 1; }; FARGS="$FARGS -f $f"; CF_LIST="$CF_LIST $f"; done
  for f in $EFILES; do [ -n "$f" ] && { [ -f "$f" ] || { IFS="$OLDIFS"; say "env file $f (from labels) missing"; return 1; }; EARGS="$EARGS --env-file $f"; }; done
  IFS="$OLDIFS"; [ -n "$WD" ] || WD="$T"
  return 0
}
dc(){ ( cd "$WD" && $DC -p "$PROJ" $EARGS $FARGS "$@" ); }
wait_healthy(){   # docker health of the api, then its root /health "200 ok" (liveness; NOT assistant_ready)
  local i=0; while [ "$(health "$API_CT")" != healthy ]; do i=$((i+1)); [ $i -gt "${WAIT_TRIES:-60}" ] && return 1; sleep 3; done
  de_health_wait "${DE_HEALTH_TRIES:-20}"
}
active(){ case ",$(api_cfiles)," in *",$OV,"*) echo local ;; *) echo azure ;; esac; }
status(){
  local p fb r u=""; p="$(ctenv_val "$API_CT" LLM_PROVIDER)"; fb="$(ctenv_val "$API_CT" LOCAL_LLM_FALLBACK_TO_AZURE)"; r="$(de_health)"
  [ "$p" = local_openai ] && u="   gateway from the api container: $(de_upstream) (GET /models; 200 = reachable, key accepted)"
  say "running DE api: LLM_PROVIDER=${p:-<unset>}   overlay in use: $(active)   LOCAL_LLM_FALLBACK_TO_AZURE=${fb:-<unset>}   tools: $(ctenv_val "$API_CT" LOCAL_LLM_TOOLS)"
  say "liveness: root /health inside the api container = ${r:-no answer} (200 ok = up; model readiness is shown by the site, not here)$u"
  say "files: compose.local-llm-1214.yml $( [ -f "$OV" ] && echo present || echo absent ), fallback overlay $( [ -f "$FB" ] && echo present '(on)' || echo absent '(off)' ), local-llm-1214.env $( [ -f "$KN" ] && echo present || echo absent ), secrets/local_llm_key $( [ -f "$SEC" ] && echo present || echo absent )"
  [ -n "$p" ] || return 1; return 0
}
take_lock(){
  local n=0; until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt "${LOCK_TRIES:-60}" ] && { say "STOP: deploy lock $LOCK busy ($(cat "$LOCK/owner" 2>/dev/null)) - nothing was changed"; exit 2; }; say "deploy lock busy - waiting"; sleep "${LOCK_SLEEP:-10}"; done
  HAVE_LOCK=1; echo "switch-llm_v2 $CMD pid=$$" > "$LOCK/owner"
}
prep(){
  take_lock
  load_labels || { say "STOP: cannot reproduce the compose stack - nothing was changed"; exit 2; }
  for ov in compose.owasp-1211.yml compose.mfa-1211.yml; do case " $CF_LIST " in *"/$ov "*) ;; *) say "STOP: overlay $ov is NOT in the running compose stack - nothing was changed"; exit 2 ;; esac; done
  API_SVC="$(svc_of "$API_CT")"; [ -n "$API_SVC" ] || { say "STOP: cannot read the compose service name - nothing was changed"; exit 2; }
  local sp; sp="$(spool_lines)"; case "$sp" in absent|0) ;; *) say "STOP: DE oe_audit spool has ${sp:-unknown} line(s) - recreating the DE api would lose them; wait and re-run. Nothing was changed"; exit 2 ;; esac
  SHADOW=""; [ -f "$MODE_OV" ] && SHADOW="-f $MODE_OV"
}
to_azure(){   # running compose files only (+ shadow file if present)
  dc $SHADOW up -d --no-deps --force-recreate "$API_SVC" >> "$UPLOG" 2>&1 && wait_healthy
}
to_local(){
  local x="-f $OV"; [ -f "$FB" ] && x="$x -f $FB"
  dc $x $SHADOW up -d --no-deps --force-recreate "$API_SVC" >> "$UPLOG" 2>&1 && wait_healthy
}
need_local_files(){
  [ -f "$OV" ] && [ -f "$KN" ] && [ -f "$SEC" ] || { say "STOP: compose.local-llm-1214.yml / local-llm-1214.env / secrets/local_llm_key missing (deploy-medgemma-trial_v2 apply.sh not run?) - nothing was changed"; exit 2; }
  knobs_clean "$KN" || { say "STOP: $KN contains something that looks like a key / token - remove it; nothing was changed"; exit 2; }
}
case "$CMD" in
  status) status; exit $? ;;
  azure)
    prep
    if [ "$(active)" = azure ] && [ "$(ctenv_val "$API_CT" LLM_PROVIDER)" != local_openai ]; then say "already azure - nothing to do"; status; exit 0; fi
    note "switch to azure requested (was $(active))"; : > "$UPLOG"
    if to_azure && [ "$(active)" = azure ] && [ "$(ctenv_val "$API_CT" LLM_PROVIDER)" != local_openai ]; then note "now azure"; say "OK: DE api is back on the Azure settings of the running compose files (no rebuild; root /health $DE_HEALTH)"; status; exit 0; fi
    say "ERROR: azure did not come up cleanly (root /health ${DE_HEALTH:-no answer}; see $UPLOG)"; note "azure FAILED"; status; exit 1 ;;
  local)
    need_local_files; prep
    if [ "$(active)" = local ] && [ "$(ctenv_val "$API_CT" LLM_PROVIDER)" = local_openai ] && [ "${FORCE_AGAIN:-0}" != 1 ]; then say "already local - nothing to do (FORCE_AGAIN=1 recreates anyway, e.g. after editing local-llm-1214.env)"; status; exit 0; fi
    note "switch to local requested (was $(active))"; : > "$UPLOG"; DE_UPSTREAM=""
    if to_local && [ "$(active)" = local ] && [ "$(ctenv_val "$API_CT" LLM_PROVIDER)" = local_openai ]; then
      if de_upstream_wait "${DE_HEALTH_TRIES:-20}"; then note "now local"; say "OK: DE api uses the own MedGemma 2 (LLM_PROVIDER=local_openai; root /health $DE_HEALTH; gateway GET /models $DE_UPSTREAM from the api container; no rebuild)"; status; exit 0; fi
    fi
    say "local did not come up (root /health ${DE_HEALTH:-no answer}; gateway from the api container ${DE_UPSTREAM:-not checked}; see $UPLOG) - going back to azure"; to_azure; note "local FAILED, back to $(active)"; status; exit 1 ;;
  fallback)
    case "$ARG" in on|off) ;; *) echo "usage: $0 fallback on|off"; exit 2 ;; esac
    need_local_files; prep
    if [ "$ARG" = on ]; then
      { echo "# medgemma-switch-1214: LOCAL_LLM_FALLBACK_TO_AZURE on (written by switch-llm_v2.sh fallback on; removed by fallback off).  Not a secret."
        echo "services:"; echo "  $API_SVC:"; echo "    environment:"; echo "      LOCAL_LLM_FALLBACK_TO_AZURE: \"true\""; } > "$FB.tmp" && mv "$FB.tmp" "$FB" || { say "STOP: cannot write $FB"; exit 2; }
    else rm -f "$FB"; fi
    note "fallback $ARG"
    if [ "$(active)" = local ]; then
      : > "$UPLOG"
      if to_local && [ "$(ctenv_val "$API_CT" LOCAL_LLM_FALLBACK_TO_AZURE)" = "$( [ "$ARG" = on ] && echo true || echo false )" ]; then say "OK: fallback $ARG (DE api recreated)"; status; exit 0; fi
      say "ERROR: DE api did not take the fallback setting (see $UPLOG)"; status; exit 1
    fi
    say "OK: fallback $ARG recorded - takes effect at the next 'switch-llm_v2.sh local' (Azure is active now)"; status; exit 0 ;;
  *) echo "usage: $0 status|azure|local|fallback on|off"; exit 2 ;;
esac
