#!/bin/bash
# Gray-zone LLM judge (guardrails v1.6.0) - DELTA package on top of guardrails v1.5.1.   Run with /bin/bash (macOS bash 3.2 compatible; no bash 4 syntax; BSD userland).
#   mkdir -p ~/astai-trial/judge && tar xzf <deploy-guardrails-judge-v1.6.0.tgz> -C ~/astai-trial/judge && /bin/bash ~/astai-trial/judge/deploy-guardrails-judge/apply.sh
# Env: PROFILE=mac|box (default mac, same convention as v1.5.1)  DRY_RUN=1 (read-only checks + plan)  JUDGE=on|off (set the flag now; default: keep the current value, first install = OFF)
#      ASTAI_DIR (default ~/astai-trial)  HEALTH_TRIES (default 40) HEALTH_SLEEP (default 3)
# What it does: checks that every file it will replace is byte-identical (sha256) to the v1.5.1 package, backs those files up to backups/pre-judge-<ts>/, replaces only the changed DE app files
# (+ compose.guardrails.yml), writes GUARD_LLM_JUDGE=0 (OFF) to .env unless JUDGE=on, rebuilds/recreates ONLY the DE api, health-checks, and rolls back automatically on any failure.
# Never prints secrets (.env is only touched on its GUARD_LLM_JUDGE line).  Already v1.6.0 -> idempotent (no rebuild).
set -u
PROFILE="${PROFILE:-mac}"; DRY_RUN="${DRY_RUN:-0}"; JUDGE="${JUDGE:-}"
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ "$PROFILE" = box ]; then
  T="${ASTAI_DIR:-/workspace/trial-site-full}"; D="${DOCKER:-sudo docker}"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"
  ISO="${ISO:-/workspace/trial-site-macmini/isolation}"
  BASE_FILE="${BASE_FILE:-compose.full.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"; PROJECT_ARGS="${PROJECT_ARGS:--p oe-full}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env --env-file $ISO/m1m2/box_acl.env --env-file $ISO/m3m4/box_m3m4.env}"
  COMPOSE_FILES="${COMPOSE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.m3m4.box.yml -f compose.guardrails.yml -f compose.guardrails.box.yml}"
  BUILD_DE=0; APPREL="guardrails/de-app"          # box: the DE app is the read-only bind mount of the staged copy (compose.guardrails.box.yml): no image build
else
  export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  T="${ASTAI_DIR:-$HOME/astai-trial}"; D="${DOCKER:-docker}"; PUB="${PUBLIC_URL:-https://trial.astai.me}"
  BASE_FILE="${BASE_FILE:-compose.mac.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-docker-compose}"; PROJECT_ARGS="${PROJECT_ARGS:-}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env}"
  COMPOSE_FILES="${COMPOSE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.guardrails.yml}"
  BUILD_DE=1; APPREL="de-service/app"             # mac: the DE image is BUILT from ./de-service (build: section on digital-employee-migrate; api reuses the image)
fi
APPDIR="$T/$APPREL"
GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; BR_CT="${BR_CT:-oe-full-de-bridge-1}"
HEALTH_TRIES="${HEALTH_TRIES:-40}"; HEALTH_SLEEP="${HEALTH_SLEEP:-3}"
TS="$(date +%Y%m%d-%H%M%S)"; BK="$T/backups/pre-judge-$TS"; LOCK="$T/.deploy.lock"; RES="$T/logs/guardrails_judge_result.json"; LOG="$T/logs/guardrails_judge_apply_$TS.log"
MARKER="$T/.guardrails_judge_version"
V="$(cat "$HERE/VERSION" 2>/dev/null)"; STEPS=""; HAVE_LOCK=0; CHANGED=0
say(){ echo "[judge] $*"; }
step(){ STEPS="$STEPS$1;"; say "$1"; }
sha(){ if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1; else sha256sum "$1" | cut -d' ' -f1; fi; }
tgt(){ case "$1" in app/*) echo "$APPDIR/${1#app/}";; *) echo "$T/$1";; esac; }       # package-relative path -> path on the target
write_result(){   # $1 status $2 message
  [ "$DRY_RUN" = 1 ] && return 0
  mkdir -p "$T/logs"
  printf '{"time":"%s","version":"%s","base":"1.5.1","status":"%s","message":"%s","steps":"%s","backup":"%s","judge_flag":"%s"}\n' "$(date +%Y-%m-%dT%H:%M:%S%z)" "$V" "$1" "$2" "$STEPS" "$BK" "$(cur_flag)" > "$RES"
}
dc(){ ( cd "$T" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $COMPOSE_FILES "$@" ); }
cur_flag(){ v="$(sed -n 's/^GUARD_LLM_JUDGE=//p' "$T/.env" 2>/dev/null | tail -1 | tr -d '[:space:]')"; case "$v" in 1|true|on) echo 1;; *) echo 0;; esac; }
set_flag(){   # $1 0|1 : only the GUARD_LLM_JUDGE line of .env is touched (other lines copied through unread by humans, never printed)
  ( umask 077; grep -v '^GUARD_LLM_JUDGE=' "$T/.env" > "$T/.env.judge.$$" 2>/dev/null; printf 'GUARD_LLM_JUDGE=%s\n' "$1" >> "$T/.env.judge.$$"; cat "$T/.env.judge.$$" > "$T/.env"; rm -f "$T/.env.judge.$$" ); chmod 600 "$T/.env"
}
rollback(){ say "FAILED ($1) -> automatic rollback"; if [ "$CHANGED" = 1 ] && [ -x "$T/rollback-judge.sh" ]; then GUARD_LOCK_HELD=1 /bin/bash "$T/rollback-judge.sh" "$BK" || say "rollback script reported errors"; write_result rolled_back "$1"; else write_result failed_nothing_changed "$1"; fi; exit 1; }
release(){ [ "$HAVE_LOCK" = 1 ] && { rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; }; return 0; }
trap release EXIT

# ---- 0. arguments
WANT=""
case "$(printf '%s' "$JUDGE" | tr 'A-Z' 'a-z')" in
  "") WANT="" ;;
  on|1|true|yes) WANT=1 ;;
  off|0|false|no) WANT=0 ;;
  *) echo "[judge] STOP: JUDGE must be on or off (got '$JUDGE')"; exit 2 ;;
esac

# ---- 1. lock (mkdir is atomic; wait <= 10 min)
if [ "$DRY_RUN" = 1 ]; then say "DRY_RUN=1 PROFILE=$PROFILE: no lock taken, no change will be made"
else
  mkdir -p "$T" 2>/dev/null; n=0
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "deploy lock busy for 10 min - giving up"; exit 1; }; sleep 10; done
  HAVE_LOCK=1; echo "guardrails-judge pid=$$ ts=$TS" > "$LOCK/owner" 2>/dev/null; step "lock"
fi

# ---- 2. preflight (read-only)
step "preflight"
[ -d "$T" ] || { say "target dir $T missing"; exit 1; }
for f in FILES.list BASE_v1.5.1.sha256 NEW_v$V.sha256 MANIFEST MANIFEST.sha256 VERSION compose.guardrails.yml rollback-judge.sh.tpl judge-switch.sh.tpl; do [ -e "$HERE/$f" ] || { say "STOP: package incomplete ($f)"; exit 1; }; done
( cd "$HERE" && { shasum -a 256 -c MANIFEST.sha256 >/dev/null 2>&1 || sha256sum -c MANIFEST.sha256 >/dev/null 2>&1; } ) || { say "STOP: MANIFEST.sha256 check failed (package damaged)"; exit 1; }
[ -f "$T/compose.guardrails.yml" ] || { say "STOP: $T/compose.guardrails.yml missing - guardrails v1.5.1 is not deployed; apply it first"; exit 1; }
[ -d "$APPDIR/guardrails" ] || { say "STOP: $APPDIR/guardrails missing - guardrails v1.5.1 is not deployed ($PROFILE profile)"; exit 1; }
[ -f "$T/.env" ] || { say "STOP: $T/.env missing"; exit 1; }
# every file this package replaces must be byte-identical to v1.5.1 (or already v1.6.0 = idempotent); every file it adds must be absent (or already v1.6.0)
N_BASE=0; N_NEW=0; BAD=""
while read -r kind rel; do
  [ -n "$kind" ] || continue
  f="$(tgt "$rel")"; newsha="$(awk -v r="$rel" '$2==r{print $1}' "$HERE/NEW_v$V.sha256")"; basesha="$(awk -v r="$rel" '$2==r{print $1}' "$HERE/BASE_v1.5.1.sha256")"
  [ -n "$newsha" ] || { say "STOP: package incomplete (no NEW sha for $rel)"; exit 1; }
  if [ -f "$f" ]; then cur="$(sha "$f")"; else cur="-"; fi
  if [ "$cur" = "$newsha" ]; then N_NEW=$((N_NEW+1))
  elif [ "$kind" = R ] && [ "$cur" = "$basesha" ]; then N_BASE=$((N_BASE+1))
  elif [ "$kind" = A ] && [ "$cur" = "-" ]; then N_BASE=$((N_BASE+1))
  else BAD="$BAD $rel"; fi
done < "$HERE/FILES.list"
if [ -n "$BAD" ]; then
  say "STOP: the target is not the v1.5.1 guardrails package (sha256 mismatch; nothing was changed) in:$BAD"
  say "      expected the files of deploy-guardrails-v1.5.1.tgz (sha256 f04c1c8b...55fa).  Re-apply v1.5.1 first, or run rollback-judge.sh if a previous judge deployment was interrupted."
  exit 1
fi
TOTAL=$((N_BASE+N_NEW))
if [ $N_NEW = $TOTAL ]; then STATE=v1.6.0; elif [ $N_BASE = $TOTAL ]; then STATE=v1.5.1; else STATE=partial; fi
if [ "$STATE" = partial ]; then say "STOP: $N_NEW of $TOTAL files are already v1.6.0, the rest v1.5.1 (interrupted run?) - run rollback-judge.sh (or restore from backups/pre-judge-*) first"; exit 1; fi
say "preflight OK (state: $STATE; $TOTAL files; package integrity OK; JUDGE=${JUDGE:-unchanged})"

if [ "$DRY_RUN" = 1 ]; then
  say "PLAN: backup the $TOTAL file(s) listed in MANIFEST + .env flag line -> $BK ; replace them in $APPDIR (+ $T/compose.guardrails.yml) ; GUARD_LLM_JUDGE=${WANT:-0 (kept if already set)} in .env ; $( [ "$BUILD_DE" = 1 ] && echo "rebuild the DE image (digital-employee-migrate + api)" || echo "no image build (bind-mounted staged copy)" ) ; recreate ONLY digital-employee-api ; health checks ; install $T/rollback-judge.sh and $T/judge-switch.sh"
  [ "$STATE" = v1.6.0 ] && say "PLAN: already v1.6.0 - only the flag would be changed (if JUDGE differs); no rebuild"
  say "DRY_RUN complete: nothing modified"; exit 0
fi

health(){   # 0 = ok.  $1 = expected judge flag (0|1)
  ok=0; i=0
  while [ $i -lt "$HEALTH_TRIES" ]; do
    bad=0; for c in "$GW_CT" "$API_CT" "$BR_CT"; do s=$($D inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null); [ "$s" = healthy ] || bad=1; done
    [ $bad = 0 ] && { ok=1; break; }; i=$((i+1)); sleep "$HEALTH_SLEEP"
  done
  [ $ok = 1 ] || { say "containers not healthy"; return 1; }
  c=$(curl -sk -m 20 -o /dev/null -w '%{http_code}' "$PUB/login"); [ "$c" = 200 ] || { say "public URL HTTP $c"; return 1; }
  # machine status endpoint inside the DE container (token read from the container env, never printed): must answer 200 and report the judge flag
  js=$($D exec "$API_CT" python -c "import os,json,urllib.request as u;r=u.Request('http://127.0.0.1:8000/internal/guard/status?login=health_probe',headers={'X-Guard-Token':os.environ['GUARD_STATUS_TOKEN']});d=json.loads(u.urlopen(r,timeout=5).read());print(str(d['judge']['enabled']).lower())" 2>/dev/null)
  case "$1:$js" in 1:true|0:false) : ;; *) say "guard status reports judge.enabled='$js', expected flag $1"; return 1 ;; esac
  return 0
}
restart_api(){ dc up -d --no-deps --no-build --force-recreate digital-employee-api >>"$BK/up.log" 2>&1; }

# ---- 3. already v1.6.0: idempotent (only the flag may change)
if [ "$STATE" = v1.6.0 ]; then
  say "already v1.6.0 - files unchanged, no rebuild"
  mkdir -p "$T/logs"
  exec > >(tee -a "$LOG") 2>&1
  if [ -n "$WANT" ] && [ "$WANT" != "$(cur_flag)" ]; then
    step "flag"; mkdir -p "$T/backups"; BK="$T/backups/pre-judge-$TS"; mkdir -p "$BK"; prev="$(cur_flag)"; set_flag "$WANT"
    restart_api || { set_flag "$prev"; restart_api; say "FAILED to restart DE api; flag restored"; exit 1; }
    health "$WANT" || { set_flag "$prev"; restart_api; say "FAILED health check; flag restored to $prev"; exit 1; }
    say "GUARD_LLM_JUDGE=$WANT applied (DE api recreated)"
  else say "nothing to do (flag GUARD_LLM_JUDGE=$(cur_flag))"; fi
  write_result ok "already_v1.6.0"; exit 0
fi
exec > >(tee -a "$LOG") 2>&1
cd "$T" || exit 1

# ---- 4. backup (only what will be replaced + the flag line); rollback script installed BEFORE any change
step "backup"; mkdir -p "$BK/files" "$T/logs"
: > "$BK/added.list"
while read -r kind rel; do
  [ -n "$kind" ] || continue
  f="$(tgt "$rel")"
  if [ "$kind" = R ]; then mkdir -p "$BK/files/$(dirname "$rel")"; cp -p "$f" "$BK/files/$rel"; else echo "$rel" >> "$BK/added.list"; fi
done < "$HERE/FILES.list"
cp "$HERE/FILES.list" "$HERE/BASE_v1.5.1.sha256" "$BK/"
sed -n 's/^GUARD_LLM_JUDGE=//p' .env | tail -1 > "$BK/flag.prev"; [ -s "$BK/flag.prev" ] && echo 1 > "$BK/flag.had" || rm -f "$BK/flag.prev"
GW_IMG="$($D inspect -f '{{.Config.Image}}' "$GW_CT" 2>/dev/null)"; API_IMG="$($D inspect -f '{{.Config.Image}}' "$API_CT" 2>/dev/null)"
[ -n "$API_IMG" ] && $D tag "$API_IMG" "${API_IMG%%:*}:pre-judge-$TS" 2>/dev/null
printf '{"ts":"%s","api_image":"%s","profile":"%s","build_de":%s}\n' "$TS" "$API_IMG" "$PROFILE" "$BUILD_DE" > "$BK/state.json"
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/rollback-judge.sh.tpl" > "$T/rollback-judge.sh"; chmod 755 "$T/rollback-judge.sh"
CHANGED=1

# ---- 5. stage: replace / add the DE app files, compose override, flag, switch script, version marker
step "stage"
while read -r kind rel; do
  [ -n "$kind" ] || continue
  case "$rel" in app/*) src="$HERE/payload/$rel";; *) src="$HERE/$rel";; esac
  f="$(tgt "$rel")"; mkdir -p "$(dirname "$f")"; cat "$src" > "$f" || rollback "copy $rel"
done < "$HERE/FILES.list"
find "$APPDIR" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null
if [ -n "$WANT" ]; then set_flag "$WANT"; elif ! grep -q '^GUARD_LLM_JUDGE=' .env; then set_flag 0; fi       # first install: OFF
sed -e "s|@TARGET@|$T|" -e "s|@PROFILE@|$PROFILE|" "$HERE/judge-switch.sh.tpl" > "$T/judge-switch.sh"; chmod 755 "$T/judge-switch.sh"
printf '%s\n' "$V" > "$MARKER"

# ---- 6. build (mac) + recreate ONLY the DE api
step "build-recreate"
if [ "$BUILD_DE" = 1 ]; then dc build digital-employee-migrate digital-employee-api >"$BK/build.log" 2>&1 || rollback "build digital-employee-migrate/api image"; fi
restart_api || rollback "compose up digital-employee-api"
j=0; while [ $j -lt 30 ]; do [ "$($D inspect -f '{{.State.Running}}' "$API_CT" 2>/dev/null)" = true ] && break; j=$((j+1)); sleep "$HEALTH_SLEEP"; done
for f in app/guardrails/judge.py app/guardrails/grayzone.py app/llm/judge_transport.py app/guardrails/engine.py; do
  $D exec "$API_CT" test -f "/app/$f" >/dev/null 2>&1 || rollback "running DE api has no /app/$f (image not rebuilt / mount missing)"
done

# ---- 7. health
step "health"
health "$(cur_flag)" || rollback "health check failed"
step "done"; write_result ok "applied"
say "OK v$V applied (judge flag: $(cur_flag); 0 = OFF).  result: $RES ; backup: $BK"
say "switch:   /bin/bash $T/judge-switch.sh on|off      rollback to v1.5.1: /bin/bash $T/rollback-judge.sh"
