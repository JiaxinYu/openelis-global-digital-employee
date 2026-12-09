#!/usr/bin/env bash
# Roll back the guardrails deployment to the state captured in the backup dir (installed by apply.sh).  bash 3.2 compatible.
# usage: rollback-guardrails.sh [backup_dir]      (default: the newest ~/astai-trial/backups/guardrails-*)
# v1.6.1: the sidecar tree INCLUDING policy/ is restored byte-for-byte (verified with cmp); only the .env keys this run added are removed (a whole-file restore only when GUARD_LLM_JUDGE was overridden);
# compose overlays / host tools that existed before the run are put back instead of deleted; judge-switch.sh and check_home_lang.py are removed (or restored).
# zh-TW locale package (v3) coexistence: the file-name reversal skips its two index.html blocks, messages-zh_TW chunks are never removed, and the rollback verifies both against the snapshot apply.sh took (backup dir zhtw/).
# Restores: de_bridge.py, access-gateway sidecar + nginx includes, .env, start.sh, fe-dist/index.html (the guardrails file-name substitutions are reversed in place; later injections are kept), removes the guardrails/rating overlay (DE api falls back to its image code), removes guard-admin.sh, and removes the test accounts acl_guard_t1/t2 (+ their credential lines) that this deployment created.
# DB tables agent_meta.guard_* and agent_meta.weekly_rating* are additive and are kept (harmless when the code is rolled back; ratings are not lost); drop them by hand only if wanted.
set -u
PROFILE="${PROFILE:-@PROFILE@}"
T="${ASTAI_DIR:-@TARGET@}"
# same stack definition as apply.sh / deploy-m3m4 (overridable through the same variables)
if [ "$PROFILE" = box ]; then D="${DOCKER:-sudo docker}"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; ISO="${ISO:-/workspace/trial-site-macmini/isolation}"
  BASE_FILE="${BASE_FILE:-compose.full.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-sudo env LLM_PROVIDER=mock LLM_MODEL=mock-v1 LLM_HTTPS_PROXY= docker compose}"; PROJECT_ARGS="${PROJECT_ARGS:--p oe-full}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env --env-file $ISO/m1m2/box_acl.env --env-file $ISO/m3m4/box_m3m4.env}"
  PRE_FILES="${PRE_FILES:--f compose.acl.yml -f compose.m3m4.yml -f compose.m3m4.box.yml}"
else export PATH=/Applications/OrbStack.app/Contents/MacOS/xbin:$PATH; export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.orbstack/run/docker.sock}"
  D="${DOCKER:-docker}"; PUB="${PUBLIC_URL:-https://127.0.0.1:18443}"; BASE_FILE="${BASE_FILE:-compose.mac.yml}"; COMPOSE_CMD="${COMPOSE_CMD:-docker-compose}"; PROJECT_ARGS="${PROJECT_ARGS:-}"
  ENV_ARGS="${ENV_ARGS:---env-file $T/.env}"; PRE_FILES="${PRE_FILES:--f compose.acl.yml -f compose.m3m4.yml}"; fi
DK="$D"
NGX_CT="${NGX_CT:-oe-full-proxy-1}"; GW_CT="${GW_CT:-oe-full-access-gateway-1}"; API_CT="${API_CT:-oe-full-digital-employee-api-1}"; BR_CT="${BR_CT:-oe-full-de-bridge-1}"; DB="${DB_CT:-oe-full-db.openelis.org-1}"
dcp(){ ( cd "$T" && $COMPOSE_CMD $PROJECT_ARGS $ENV_ARGS -f "$BASE_FILE" $PRE_FILES "$@" ); }     # the stack WITHOUT the guardrails overlay (the state before apply)
cd "$T" || exit 1
B="${1:-$(ls -1d "$T"/backups/guardrails-* 2>/dev/null | tail -1)}"
[ -n "$B" ] && [ -d "$B" ] || { echo "[rollback] no backup dir found"; exit 1; }
say(){ echo "[rollback] $*"; }
LOCK="$T/.deploy.lock"; n=0
if [ "${GUARD_LOCK_HELD:-0}" != 1 ]; then      # apply.sh already holds the lock when it calls us for an automatic rollback
  until mkdir "$LOCK" 2>/dev/null; do n=$((n+1)); [ $n -gt 60 ] && { say "lock busy >10min, give up"; exit 1; }; sleep 10; done
  echo "rollback-guardrails pid=$$" > "$LOCK/owner" 2>/dev/null
  trap 'rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null' EXIT
fi
say "restoring from $B"
[ -f "$B/de_bridge.py" ] && cat "$B/de_bridge.py" > "$T/de_bridge.py"          # in place: keep the bind-mounted inode
# acl/nginx is a bind-mounted DIRECTORY: restore the files IN PLACE (replacing the directory would leave the proxy container on a stale mount); sidecar is only a build context
[ -d "$B/acl-sidecar" ] && { rm -rf "$T/acl/sidecar"; cp -R "$B/acl-sidecar" "$T/acl/sidecar"; if diff -r "$B/acl-sidecar" "$T/acl/sidecar" >/dev/null 2>&1; then say "sidecar tree incl. policy/ restored byte-identical to the backup"; else say "WARN restored sidecar tree differs from the backup"; fi; }
[ -d "$B/acl-nginx" ] && cp -Rp "$B/acl-nginx/." "$T/acl/nginx/"
# DE build tree (mac): restore IN PLACE from the backup tgz and delete files that were not in it
if [ -f "$B/de-service.tgz" ]; then
  a="$(mktemp)"; b="$(mktemp)"; tar tzf "$B/de-service.tgz" | grep -v '/$' | sort > "$a"; [ -d de-service ] && find de-service -type f | sort > "$b" || : > "$b"
  comm -13 "$a" "$b" | while read -r f; do rm -f "$f"; done; tar xzf "$B/de-service.tgz" && { find de-service -type d -empty -delete 2>/dev/null; say "restored de-service/"; }; rm -f "$a" "$b"
fi
if [ -f "$B/env-added.txt" ] && [ ! -s "$B/env-judge-old.txt" ] && [ -f "$T/.env" ]; then      # remove exactly the keys this run appended (later changes by other tools survive)
  while read -r k; do [ -n "$k" ] || continue; grep -v "^$k=" "$T/.env" > "$T/.env.rb$$"; cat "$T/.env.rb$$" > "$T/.env"; rm -f "$T/.env.rb$$"; done < "$B/env-added.txt"
  chmod 600 "$T/.env"; if [ -f "$B/.env" ] && cmp -s "$B/.env" "$T/.env"; then say ".env: keys added by the deployment removed (identical to the pre-deployment file)"; else say ".env: keys added by the deployment removed (other changes made since were kept)"; fi
elif [ -f "$B/.env" ]; then cp -p "$B/.env" "$T/.env"; chmod 600 "$T/.env"; say ".env restored from the backup copy"; fi
[ -f "$B/start.sh" ] && cp -p "$B/start.sh" "$T/start.sh"
# widget: reverse EXACTLY the file-name substitutions apply.sh made (fe-applied.tsv, new->old).  Anything else added to index.html since (e.g. the digital-mt-rename injection block, branding-cleanup)
# is kept; added hashed assets stay on disk, unreferenced.  If nothing was recorded, or the result cannot be proven consistent, fall back to the saved whole-file copy only when index.html is otherwise unchanged.
# The two zh-TW locale blocks (<!-- astai-zh-tw:begin/end -->, <!-- astai-zh-tw-b:begin/end -->) are never touched by the reversal (zh_subst skips them); assets/messages-zh_TW-*.js is never deleted.
if [ -f "$B/zhtw_lib.sh" ]; then . "$B/zhtw_lib.sh"; else zh_subst(){ sed "s|$(printf '%s' "$1" | sed 's/[.[\*^$]/\\&/g')|$2|g" "$3"; }; zh_strip(){ cat "$1"; }; fi
if [ -d "$T/fe-dist" ] && [ -f "$T/fe-dist/index.html" ]; then
  if [ "${GUARD_RB_RESTORE_INDEX:-0}" = 1 ] && [ -f "$B/fe-index.html" ]; then      # automatic rollback inside the apply (deploy lock held, nothing else edited index.html): the whole pre-run file is the safest state
    cp -p "$B/fe-index.html" "$T/fe-dist/index.html"; say "fe-dist/index.html restored whole from the pre-deployment copy (automatic rollback; includes the original zh-TW blocks)"
  elif [ -s "$B/fe-applied.tsv" ]; then
    while IFS="$(printf '\t')" read -r old new; do
      [ -n "$new" ] || continue
      zh_strip "$T/fe-dist/index.html" | grep -qF "$new" && { zh_subst "$new" "$old" "$T/fe-dist/index.html" > "$T/fe-dist/index.html.rb" && cat "$T/fe-dist/index.html.rb" > "$T/fe-dist/index.html"; rm -f "$T/fe-dist/index.html.rb"; }
    done < "$B/fe-applied.tsv"
    if [ -f "$B/fe-index.html" ] && cmp -s "$B/fe-index.html" "$T/fe-dist/index.html"; then say "fe-dist/index.html is byte-identical to the pre-deployment copy"; else say "fe-dist/index.html: guardrails file names reverted; other changes made since the deployment were kept (expected when another package injected into it)"; fi
  elif [ -f "$B/fe-index.html" ]; then say "no widget substitutions recorded (front end was not changed by this deployment): index.html left as is"; fi
fi
# zh-TW locale package: the state recorded before the apply must still be there after the rollback (blocks byte-identical, chunks present with the same sha256).  Verification only; nothing is changed here.
if [ -f "$B/zhtw/present" ] && [ -f "$B/zhtw_lib.sh" ] && [ -f "$T/fe-dist/index.html" ]; then
  if [ "$(cat "$B/zhtw/present")" != 1 ]; then say "zh-TW locale package: was not present before this deployment (nothing to preserve)"
  elif ZH_SKIP_KEYS=1 zh_verify "$T/fe-dist" "$B/zhtw"; then say "zh-TW locale preserved after rollback: importmap + locale blocks byte-identical to the pre-deployment state, messages-zh_TW chunk(s) present with unchanged sha256"
  else say "WARN zh-TW locale package differs after rollback:$ZH_ERR -> run apply_zh_tw.sh of the zh-TW locale package again (idempotent)"; fi
fi
rm -f "$T/compose.guardrails.yml" "$T/compose.guardrails.box.yml" "$T/guard-admin.sh" "$T/judge-switch.sh" "$T/check_home_lang.py"; rm -rf "$T/guardrails"
for f in compose.guardrails.yml compose.guardrails.box.yml guard-admin.sh judge-switch.sh check_home_lang.py; do [ -f "$B/pre.$f" ] && { cp -p "$B/pre.$f" "$T/$f"; say "restored $f (existed before this run)"; }; done
[ -f "$B/pre.guardrails-dir.tgz" ] && tar xzf "$B/pre.guardrails-dir.tgz" -C "$T"
if [ -f "$B/pre.compose.guardrails.yml" ]; then PRE_FILES="$PRE_FILES -f compose.guardrails.yml"; [ -f "$B/pre.compose.guardrails.box.yml" ] && PRE_FILES="$PRE_FILES -f compose.guardrails.box.yml"; say "a guardrails overlay existed before this run: the previous stack definition includes it"; fi
# test accounts acl_guard_t1/t2 created by THIS deployment (marker files in the backup dir) and the credential lines it appended.  ROLLBACK_GUARD_ACCOUNTS=all removes both accounts + lines regardless.
CREDS="$T/secrets/acl_test_accounts.creds"; PSQLC="$DK exec -i $DB psql -X -q -t -A -v ON_ERROR_STOP=1 -U admin -d clinlims"
MARK="$T/.guard_test_accounts"
GA="$(sed -n 's/^acct://p' "$MARK" 2>/dev/null)"; GL="$(sed -n 's/^cred://p' "$MARK" 2>/dev/null)"
[ "${ROLLBACK_GUARD_ACCOUNTS:-}" = all ] && { GA="acl_guard_t1 acl_guard_t2"; GL="acl_guard_t1 acl_guard_t2"; }
for lg in $GA; do case "$lg" in acl_guard_t1|acl_guard_t2) ;; *) continue;; esac
  if [ -f "$B/remove_account.sql.tpl" ]; then t="$(cat "$B/remove_account.sql.tpl")"; t="${t//@LOGIN@/$lg}"; printf '%s\n' "$t" | $PSQLC >/dev/null 2>&1 && say "test account $lg removed (or disabled if it has history)" || say "WARN could not remove test account $lg"; fi
done
[ -n "$GA" ] && [ ! -f "$B/remove_account.sql.tpl" ] && say "WARN no remove_account.sql.tpl in $B: test accounts kept"
for lg in $GL; do case "$lg" in acl_guard_t1|acl_guard_t2) ;; *) continue;; esac
  if [ -f "$CREDS" ]; then grep -v "^$lg=" "$CREDS" > "$CREDS.tmp$$"; cat "$CREDS.tmp$$" > "$CREDS"; rm -f "$CREDS.tmp$$"; chmod 600 "$CREDS"; say "credential line for $lg removed"; fi
done
[ -n "$GA$GL" ] && rm -f "$MARK"
# images: put the pre-guardrails images back under their original names (retag, no rebuild); rebuild from the restored trees when a tag is missing
if [ -f "$B/state.json" ]; then
  python3 - "$B/state.json" > "$B/.retag.txt" <<'PY'
import json, sys
st = json.load(open(sys.argv[1]))
for k in ("gateway_image", "api_image"):
    img = st.get(k)
    if img: print(img.split(":")[0] if ":" in img.split("/")[-1] else img, img, st["ts"])
PY
  while read -r name full ts; do [ -n "$name" ] && { $D tag "$name:pre-guardrails-$ts" "$full" 2>/dev/null && say "image $full <- $name:pre-guardrails-$ts" || { say "WARN no pre-guardrails tag for $name: rebuilding from restored files"; case "$name" in *gateway*) dcp build access-gateway >/dev/null 2>&1;; *) dcp build digital-employee-migrate digital-employee-api >/dev/null 2>&1;; esac; }; }; done < "$B/.retag.txt"
  rm -f "$B/.retag.txt"
fi
dcp up -d --no-deps --no-build --force-recreate access-gateway >/dev/null 2>&1
$D exec "$NGX_CT" sh -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t && nginx -s reload" 2>&1 | tail -1
dcp up -d --no-build --force-recreate digital-employee-api de-bridge >/dev/null 2>&1
sleep 8
c=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' $PUB/login); say "login page HTTP $c"
[ "$c" = 200 ] && say "rollback done" || { say "rollback finished but health check failed ($c)"; exit 1; }
