#!/bin/bash
# deploy-hide-model-1212 rollback: ONE command back to the state before apply.sh (= the deployed ui-1211 v3 state).   /bin/bash ~/astai-trial/rollback-hide-model-1212.sh [<backup dir>]   (default: the latest backup)
# Restores: de-service tree, de_bridge.py (in place), the DE image tag (pre-change image), fe-dist index.html + remoteEntry (in place) and removes the assets this package added; removes disclosure-mode.sh and its
# shadow overlay (hm1212-mode.override.yml) when they were not there before - when the site WAS in shadow before the apply, the overlay is restored and the DE api comes back in shadow (review L12); recreates DE api + de-bridge.  Env files, compose files (owasp + mfa overlays), gateway, proxy and ACL_MFA are never touched.  bash 3.2 compatible.  Never prints a secret.
set -u
umask 022
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
case "${PROFILE:-mac}" in box) T0="${ASTAI_DIR:-/workspace/trial-site-full}" ;; *) export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH"; T0="${ASTAI_DIR:-$HOME/astai-trial}"
   [ -z "${DOCKER_HOST:-}" ] && [ -S "$HOME/.orbstack/run/docker.sock" ] && export DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock" ;; esac
BK="${1:-$(cat "$T0/backups/hide-model-1212-latest" 2>/dev/null)}"; [ -f "$BK/state.env" ] || { echo "[rollback] STOP: no backup state ($BK/state.env) - give the backup dir as argument"; exit 2; }
. "$BK/state.env"; T="${ASTAI_DIR:-$T}"; D="${DOCKER:-$D}"; DC="${COMPOSE_CMD:-$DC}"
LOCK="$T/.deploy.lock"; HAVE_LOCK=0; BAD=0; W1="$(mktemp "${TMPDIR:-/tmp}/hm-rb.XXXXXX")"
say(){ echo "[rollback] $*"; }
sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
release(){ if [ "$HAVE_LOCK" = 1 ]; then rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; HAVE_LOCK=0; fi; rm -f "$W1" "$W1".*; return 0; }
trap release EXIT
if [ "${OW_RB_LOCK_HELD:-0}" != 1 ]; then
  n=0; until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt "${LOCK_TRIES:-60}" ] && { say "deploy lock busy ($(cat "$LOCK/owner" 2>/dev/null)) - giving up"; exit 1; }; sleep 10; done
  HAVE_LOCK=1; echo "rollback-hide-model-1212 pid=$$" > "$LOCK/owner"
fi
health(){ $D inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null; }
dc(){ ( cd "$WD" && $DC -p "$PROJ" $EARGS $FARGS "$@" ); }
http_code(){ curl -sk -m 25 -o /dev/null -w '%{http_code}' "$@" 2>/dev/null; }
say "restoring files from $BK"
rm -rf "${T:?}/${DEROOT:?}" && tar xzf "$BK/deroot.tgz" -C "$T" || { say "ERROR: de-service tree restore"; BAD=1; }
cat "$BK/de_bridge.py" > "$T/$BRREL" || { say "ERROR: de_bridge.py restore"; BAD=1; }                      # in place: same inode as the single-file bind mount
cat "$BK/fe/index.html" > "$FE_DIST/index.html" || { say "ERROR: index.html restore"; BAD=1; }              # in place
for f in remoteEntry.js remoteEntry.js.map; do [ -f "$BK/fe/$f" ] && { cat "$BK/fe/$f" > "$FE_DIST/$f" || { say "ERROR: $f restore"; BAD=1; }; }; done
if [ -f "$BK/fe/added.txt" ]; then while read -r f; do [ -n "$f" ] && rm -f "$FE_DIST/$f"; done < "$BK/fe/added.txt"; say "removed $(wc -l < "$BK/fe/added.txt" | tr -d ' ') asset file(s) added by the package"; fi
# the shadow / enforce switch belongs to this package.  Site in shadow before the apply (HAD_MODE_OV=yes): the overlay is put back and the api is recreated WITH it (review L12);
# otherwise the overlay is removed and the api is recreated without it.  The script itself is removed only when it was not there before.
MODE_OV="${MODE_OV:-$T/hm1212-mode.override.yml}"; OVARG=""
if [ "${HAD_MODE_OV:-no}" = yes ] && [ -f "$BK/hm1212-mode.override.yml.before" ]; then
  cp -p "$BK/hm1212-mode.override.yml.before" "$MODE_OV" && OVARG="-f $MODE_OV" || { say "ERROR: shadow overlay restore"; BAD=1; }
  say "the site was in shadow before the apply: $MODE_OV restored, the DE api is recreated with it"
else rm -f "$MODE_OV"; fi
if [ "${HAD_MODE_SH:-no}" = yes ] && [ -f "$BK/disclosure-mode.sh.before" ]; then cat "$BK/disclosure-mode.sh.before" > "$T/disclosure-mode.sh"; else rm -f "$T/disclosure-mode.sh"; fi
say "restoring the DE image tag"
$D tag "$PRE_TAG" "$IMG" || { say "ERROR: tag $PRE_TAG -> $IMG"; BAD=1; }
say "recreating DE api + de-bridge with the compose files of the running stack (overlays unchanged)"
dc $OVARG up -d --no-deps --force-recreate "$API_SVC" "$BR_SVC" >"$BK/rollback_up.log" 2>&1 || { say "ERROR: compose up (see $BK/rollback_up.log)"; BAD=1; }
for c in "$API_CT" "$BR_CT"; do i=0; while [ "$(health "$c")" != healthy ]; do i=$((i+1)); [ $i -gt 60 ] && { say "ERROR: $c not healthy after 180 s"; BAD=1; break; }; sleep 3; done; done
sleep 2
say "verification of the restored state:"
a="$($D image inspect -f '{{.Id}}' "$IMG" 2>/dev/null)"; [ "$a" = "$IMG_ID0" ] && say "  OK    image $IMG = pre-change image" || { say "  FAIL  image $IMG differs from the pre-change image"; BAD=1; }
for c in "$API_CT" "$BR_CT"; do [ "$($D inspect -f '{{.Image}}' "$c" 2>/dev/null)" = "$IMG_ID0" ] && say "  OK    $c runs the pre-change image" || { say "  FAIL  $c does not run the pre-change image"; BAD=1; }; done
[ "$(sha "$BK/fe/index.html")" = "$(sha "$FE_DIST/index.html")" ] && say "  OK    fe-dist/index.html restored" || { say "  FAIL  fe-dist/index.html differs"; BAD=1; }
[ "$(sha "$BK/de_bridge.py")" = "$(sha "$T/$BRREL")" ] && say "  OK    de_bridge.py restored" || { say "  FAIL  de_bridge.py differs"; BAD=1; }
$D inspect "$API_CT" --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' | sort > "$W1.a"
if [ -n "$OVARG" ]; then grep -q '^DE_DISCLOSURE_GUARD$' "$W1.a" && say "  OK    DE api is back in shadow (DE_DISCLOSURE_GUARD set by the restored overlay)" || { say "  FAIL  shadow overlay restored but the DE api has no DE_DISCLOSURE_GUARD"; BAD=1; }; fi
cmp -s "$W1.a" "$BK/api_env_names.before" && say "  OK    DE api env key set = before" || { say "  FAIL  DE api env key set differs"; BAD=1; }
[ "$($D inspect -f '{{.Id}}' "$GW_CT" 2>/dev/null)" = "$GW_ID0" ] && say "  OK    gateway untouched (same container id)" || { say "  FAIL  gateway container changed"; BAD=1; }
[ "$($D exec "$API_CT" python -c 'import urllib.request;print(urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=5).status)' 2>/dev/null | tail -1)" = 200 ] && say "  OK    DE /health 200" || { say "  FAIL  DE /health"; BAD=1; }
i=0; c=""; while :; do c="$(http_code "$FRONT_URL/")"; [ "$c" = 200 ] && break; i=$((i+1)); [ $i -gt 20 ] && break; sleep 3; done
[ "$c" = 200 ] && say "  OK    front URL home 200" || { say "  FAIL  front URL home $c"; BAD=1; }
if [ "$BAD" = 0 ]; then say "ROLLBACK OK (env / compose files / ACL_MFA / database untouched)"; exit 0; fi
say "ROLLBACK FINISHED WITH ERRORS - see above"; exit 1
