#!/bin/bash
# deploy-hide-model-1212 (v2): switch BOTH disclosure checks of the Digital MT - the input-side refusal and the output-side check - between shadow and enforce, without a rebuild.
#   /bin/bash ~/astai-trial/disclosure-mode.sh status          what the running DE api uses now (read-only)
#   /bin/bash ~/astai-trial/disclosure-mode.sh shadow          audit only: a reply that WOULD be blocked is sent as it is (DISCLOSURE_OUTPUT_SHADOW) and a question that WOULD be refused goes to the model (DISCLOSURE_INPUT_WOULD_REFUSE)
#   /bin/bash ~/astai-trial/disclosure-mode.sh enforce         package default: such a reply is replaced (DISCLOSURE_OUTPUT_BLOCK) and such a question gets the fixed refusal (DISCLOSURE_INPUT_REFUSED)
#   /bin/bash ~/astai-trial/disclosure-mode.sh report [days]   how many replies were blocked / would have been blocked (rule ids only, no reply text), default 7 days (read-only)
# How: the DE api reads the environment variables DE_DISCLOSURE_GUARD (enforce | shadow) and DE_DISCLOSURE_INPUT (on = enforce | shadow).  The compose files list the DE api's variables one by one, so a line in .env would
# not reach the container.  "shadow" therefore writes ONE small extra override file (hm1212-mode.override.yml, only these two variables for the DE api) and recreates the DE api +
# de-bridge with the compose files of the running stack PLUS that file; "enforce" recreates them with the compose files of the running stack only and deletes the file.
# No env file and no existing compose file is modified; the image is not rebuilt; gateway / proxy / database are not touched.
# What shadow does NOT change: the user-facing API still carries no model / vendor / privacy-mode field, /docs stays off, the administrator endpoint stays administrator-only,
# WARNING (review M5): in shadow NOTHING in the chat text is stopped - if the real model names itself or recites its instructions, the user sees it.  Use shadow only for a limited observation period.
# Note: any deploy package that recreates the DE api (it uses the compose files recorded on the gateway container) brings the mode back to enforce - run "shadow" again afterwards.
# bash 3.2 + BSD userland compatible.  Never prints a secret.   Env: PROFILE=mac|box, ASTAI_DIR, DOCKER, COMPOSE_CMD, GW_CT/API_CT/BR_CT/DB_CT, LOCK_TRIES, LOCK_SLEEP
set -u
umask 022
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
CMD="${1:-status}"; PROFILE="${PROFILE:-mac}"
GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; BR_CT="${BR_CT:-oe-full-de-bridge-1}"; DB="${DB_CT:-oe-full-db.openelis.org-1}"
case "$PROFILE" in
  mac) export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH"
       [ -z "${DOCKER_HOST:-}" ] && [ -S "$HOME/.orbstack/run/docker.sock" ] && export DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
       T="${ASTAI_DIR:-$HOME/astai-trial}"; D="${DOCKER:-docker}"
       if [ -n "${COMPOSE_CMD:-}" ]; then DC="$COMPOSE_CMD"; elif docker compose version >/dev/null 2>&1; then DC="docker compose"; else DC="docker-compose"; fi ;;
  box) T="${ASTAI_DIR:-/workspace/trial-site-full}"; D="${DOCKER:-sudo -n docker}"
       DC="${COMPOSE_CMD:-sudo -n env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}" ;;
  *) echo "[mode] unknown PROFILE=$PROFILE (mac|box)"; exit 2 ;;
esac
OV="$T/hm1212-mode.override.yml"; LOCK="$T/.deploy.lock"; HAVE_LOCK=0; LOGF="$T/logs/hide_model_1212_mode.log"
say(){ echo "[mode] $*"; }
note(){ mkdir -p "$T/logs" 2>/dev/null && echo "$(date +%Y-%m-%dT%H:%M:%S%z) $*" >> "$LOGF" 2>/dev/null; }
release(){ if [ "$HAVE_LOCK" = 1 ]; then rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; HAVE_LOCK=0; fi; return 0; }
trap release EXIT
[ -d "$T" ] || { say "STOP: $T does not exist (ASTAI_DIR?)"; exit 2; }
$D version >/dev/null 2>&1 || { say "STOP: docker is not reachable (OrbStack running?)"; exit 2; }
lbl(){ $D inspect "$GW_CT" --format "{{index .Config.Labels \"$1\"}}" 2>/dev/null; }
health(){ $D inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null; }
svc_of(){ $D inspect "$1" --format '{{index .Config.Labels "com.docker.compose.service"}}' 2>/dev/null; }
effective(){ $D exec "$API_CT" python -c 'from app.core.config import get_settings as g;print(g().de_disclosure_guard)' 2>/dev/null | tr -d '\r' | tail -1; }
effective_in(){ $D exec "$API_CT" python -c 'from app.core.config import get_settings as g;from app.privacy import disclosure_guard as dg;print(dg.input_mode(g().de_disclosure_input))' 2>/dev/null | tr -d '\r' | tail -1; }      # on (= enforce) | shadow | off
both(){ case "$(effective)/$(effective_in)" in enforce/on) echo enforce ;; shadow/shadow) echo shadow ;; *) echo "mixed($(effective)/$(effective_in))" ;; esac; }
has_code(){ $D exec "$API_CT" python -c 'from app.privacy import disclosure_guard as dg;print(",".join(dg.MODES))' 2>/dev/null | tr -d '\r' | tail -1; }
de_health(){ $D exec "$API_CT" python -c 'import urllib.request;print(urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=5).status)' 2>/dev/null | tail -1; }
spool_lines(){ $D exec "$API_CT" sh -c 'f=/tmp/oe_de_audit_spool.jsonl; if [ -f $f ]; then wc -l < $f | tr -d " "; else echo absent; fi' 2>/dev/null | tail -1; }
ctenv_val(){ $D inspect "$1" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n "s/^$2=//p" | head -1; }      # ONLY for the non-secret key DE_DISCLOSURE_GUARD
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
wait_healthy(){ local c i; for c in "$API_CT" "$BR_CT"; do i=0; while [ "$(health "$c")" != healthy ]; do i=$((i+1)); [ $i -gt 60 ] && return 1; sleep 3; done; done; return 0; }
status(){
  local eff env ein envi; eff="$(effective)"; env="$(ctenv_val "$API_CT" DE_DISCLOSURE_GUARD)"; ein="$(effective_in)"; envi="$(ctenv_val "$API_CT" DE_DISCLOSURE_INPUT)"
  say "running DE api: output-side disclosure check = ${eff:-unknown}   (container env DE_DISCLOSURE_GUARD=${env:-<not set: code default enforce>}; override file $( [ -f "$OV" ] && echo present || echo absent ))"
  say "running DE api: input-side refusal           = ${ein:-unknown}   (on = enforce; container env DE_DISCLOSURE_INPUT=${envi:-<not set: code default on>})"
  [ "$eff" = shadow ] || [ "$ein" = shadow ] && say "NOTE: shadow = observe only. A reply in which the model names itself or recites its instructions IS shown to the user; the API fields stay removed either way."
  case "$eff" in enforce|shadow) return 0 ;; *) say "the DE api does not answer or does not have the hide-model code (deploy-hide-model-1212 applied?)"; return 1 ;; esac
}
report(){
  local days="${1:-7}"; case "$days" in ''|*[!0-9]*) days=7 ;; esac
  say "last $days day(s), agent_meta.audit_logs (action, rule ids, count; no reply text is stored in these rows):"
  $D exec -i "$DB" psql -X -q -At -F ' | ' -U postgres -d clinlims -c "select action_type, coalesce(input_summary->>'rules', input_summary->>'rule_ids', '-'), count(*) from agent_meta.audit_logs where action_type in ('DISCLOSURE_OUTPUT_SHADOW','DISCLOSURE_OUTPUT_BLOCK','DISCLOSURE_INPUT_REFUSED','DISCLOSURE_INPUT_WOULD_REFUSE') and timestamp > now() - interval '$days days' group by 1,2 order by 1,3 desc" 2>/dev/null | sed 's/^/[mode]   /'
  say "DISCLOSURE_OUTPUT_SHADOW = replies that enforce WOULD have replaced; DISCLOSURE_INPUT_WOULD_REFUSE = questions that enforce WOULD have refused. Look at them (administrator audit view) before switching to enforce."
}
switch(){   # $1 = shadow | enforce
  local want="$1" n=0 API_SVC BR_SVC sp same ov
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt "${LOCK_TRIES:-60}" ] && { say "STOP: deploy lock $LOCK busy ($(cat "$LOCK/owner" 2>/dev/null)) - nothing was changed"; exit 2; }; say "deploy lock busy ($(cat "$LOCK/owner" 2>/dev/null)) - waiting"; sleep "${LOCK_SLEEP:-10}"; done
  HAVE_LOCK=1; echo "disclosure-mode $want pid=$$" > "$LOCK/owner"
  load_labels || { say "STOP: cannot reproduce the compose stack - nothing was changed"; exit 2; }
  for ov in compose.owasp-1211.yml compose.mfa-1211.yml; do case " $CF_LIST " in *"/$ov "*) ;; *) say "STOP: overlay $ov is NOT in the running compose stack - nothing was changed"; exit 2 ;; esac; done
  API_SVC="$(svc_of "$API_CT")"; BR_SVC="$(svc_of "$BR_CT")"; [ -n "$API_SVC" ] && [ -n "$BR_SVC" ] || { say "STOP: cannot read the compose service names - nothing was changed"; exit 2; }
  case "$(has_code)" in enforce,shadow,off) ;; *) say "STOP: the running DE api has no disclosure guard (deploy-hide-model-1212 is not applied) - nothing was changed"; exit 2 ;; esac
  [ "$(health "$API_CT")" = healthy ] && [ "$(health "$BR_CT")" = healthy ] || { say "STOP: DE api / de-bridge not healthy - nothing was changed"; exit 2; }
  sp="$(spool_lines)"; case "$sp" in absent|0) ;; *) say "STOP: DE oe_audit spool has ${sp:-unknown} line(s) - recreating the DE api would lose them; wait and re-run. Nothing was changed"; exit 2 ;; esac
  same=no
  if [ "$(both)" = "$want" ]; then
    if [ "$want" = shadow ] && [ -f "$OV" ]; then same=yes; fi
    if [ "$want" = enforce ] && [ ! -f "$OV" ]; then same=yes; fi
  fi
  if [ "$same" = yes ]; then say "already $want - nothing to do"; status; exit 0; fi
  note "switch to $want requested (was $(both))"
  if [ "$want" = shadow ]; then
    { echo "# hide-model-1212: output-side disclosure check mode of the Digital MT.  Written by disclosure-mode.sh shadow; removed by disclosure-mode.sh enforce."
      echo "# Only these TWO variables for the DE api (output-side check + input-side refusal).  Not a secret."
      echo "services:"; echo "  $API_SVC:"; echo "    environment:"; echo "      DE_DISCLOSURE_GUARD: \"shadow\""; echo "      DE_DISCLOSURE_INPUT: \"shadow\""; } > "$OV" || { say "STOP: cannot write $OV - nothing was changed"; exit 2; }
    dc -f "$OV" up -d --no-deps --force-recreate "$API_SVC" "$BR_SVC" > "$T/logs/hide_model_1212_mode_up.log" 2>&1 && wait_healthy && [ "$(both)" = shadow ] && [ "$(de_health)" = 200 ] || {
      say "shadow did not come up (see $T/logs/hide_model_1212_mode_up.log) - going back to enforce"; rm -f "$OV"
      dc up -d --no-deps --force-recreate "$API_SVC" "$BR_SVC" >> "$T/logs/hide_model_1212_mode_up.log" 2>&1; wait_healthy
      note "shadow FAILED, back to $(both)"; status; exit 1; }
  else
    dc up -d --no-deps --force-recreate "$API_SVC" "$BR_SVC" > "$T/logs/hide_model_1212_mode_up.log" 2>&1 && wait_healthy && [ "$(both)" = enforce ] && [ "$(de_health)" = 200 ] || { say "ERROR: enforce did not come up cleanly (see $T/logs/hide_model_1212_mode_up.log)"; note "enforce FAILED"; status; exit 1; }
    rm -f "$OV"
  fi
  for ov in compose.owasp-1211.yml compose.mfa-1211.yml; do
    $D inspect "$API_CT" --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' 2>/dev/null | tr ',' '\n' | grep -q "/$ov\$" || { say "ERROR: recreated DE api is not built with $ov"; exit 1; }
  done
  note "now $(both)"; say "OK: input-side refusal and output-side disclosure check are now $(both) (DE api + de-bridge recreated, image not rebuilt, env / compose files untouched)"
  status
}
case "$CMD" in
  status) status ;;
  report) report "${2:-7}" ;;
  shadow|enforce) switch "$CMD" ;;
  *) echo "usage: $0 status|shadow|enforce|report [days]"; exit 2 ;;
esac
