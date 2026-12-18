#!/bin/bash
# superseded-ui-1218 v2: "sign in again" button + time/IP of the replacing sign-in.   DRY_RUN=1 -> read-only checks only.
HERE=$(cd "$(dirname "$0")" && pwd); . "$HERE/lib.sh"
TS=$(date +%Y%m%d-%H%M%S); OUT="$HERE/.stage-$TS"
say "== superseded-ui-1218 v2 (DRY_RUN=${DRY_RUN:-0})"
# ---- preflight (STOP = nothing changed, exit 2)
[ -f "$HERE/MANIFEST.sha256" ] && (cd "$HERE" && shasum -a 256 -c MANIFEST.sha256 >/dev/null 2>&1) || die "MANIFEST mismatch"
docker info >/dev/null 2>&1 || die "docker not reachable"
for c in $GW $PX; do [ "$(docker inspect -f '{{.State.Running}}' $c 2>/dev/null)" = true ] || die "$c not running"; done
NG=$(ngx_dir); [ -f "$NG/server.inc" ] || die "live nginx acl dir not found"
compose_args || die "compose labels unreadable"
[ -f "$D/acl/sidecar/login_audit.py" ] && [ -f "$D/fe-dist/index.html" ] || die "sidecar source / fe-dist missing"
[ "$(curl -s -o /dev/null -m 15 -w '%{http_code}' https://trial.astai.me/login)" = 200 ] || die "site not healthy before the change"
grep -q 'superseded-ui:begin' "$D/acl/sidecar/login_audit.py" && die "ALREADY APPLIED (sidecar)"
[ -e "$D/.deploy.lock" ] && die ".deploy.lock exists (another deploy running)"
python3 "$HERE/payload/patch_superseded_ui_v2.py" "$D" "$OUT" >/dev/null || { rm -rf "$OUT"; die "patch generation failed (anchor mismatch: files changed since this package was built)"; }
docker run --rm --network none --pull never -v "$OUT:/t:ro" --entrypoint python "$CUR_TAG" -c "import ast;[ast.parse(open('/t/'+f,encoding='utf-8').read()) for f in ('app.py','login_audit.py')]" || { rm -rf "$OUT"; die "patched python does not compile"; }
if [ "${DRY_RUN:-0}" = 1 ]; then rm -rf "$OUT"; say "DRY RUN OK (nothing changed)"; exit 0; fi
# ---- lock + backup
( set -C; echo $$ > "$D/.deploy.lock" ) 2>/dev/null || die "cannot take .deploy.lock"
trap 'rm -f "$D/.deploy.lock"' EXIT
B="$D/backups/superseded-ui-1218-$TS"; mkdir -p "$B" || die "backup dir"
cp "$D/acl/sidecar/app.py" "$D/acl/sidecar/login_audit.py" "$B/" && cp "$NG/server.inc" "$B/" && cp "$D/fe-dist/index.html" "$B/" || die "backup copy failed"
echo "$NG" > "$B/ngx_dir"; docker tag "$CUR_TAG" "$OLD_TAG" || die "tag old image"
echo "$B" > "$D/backups/superseded-ui-1218-latest"
cp "$HERE/rollback-superseded-ui-1218.sh" "$D/rollback-superseded-ui-1218.sh"; cp "$HERE/lib.sh" "$D/superseded-ui-1218-lib.sh"; chmod +x "$D/rollback-superseded-ui-1218.sh"
fail() { say "FAIL: $* -> automatic rollback"; /bin/bash "$HERE/rollback-superseded-ui-1218.sh" "$B"; rc=$?; rm -rf "$OUT"; [ $rc -eq 0 ] && exit 3 || exit 4; }
# ---- switch
put "$OUT/app.py" "$D/acl/sidecar/app.py" && put "$OUT/login_audit.py" "$D/acl/sidecar/login_audit.py" || fail "write sidecar files"
put "$OUT/server.inc" "$NG/server.inc" || fail "write server.inc"
put "$OUT/index.html" "$D/fe-dist/index.html" || fail "write index.html"
cd "$D" && docker compose $CARGS build access-gateway >/dev/null 2>&1 || fail "gateway image build"
docker compose $CARGS up -d --no-deps --no-build access-gateway >/dev/null 2>&1 || fail "gateway recreate"
wait_healthy $GW 90 || fail "gateway not healthy"
docker exec $PX nginx -t >/dev/null 2>&1 || fail "nginx -t"
docker exec $PX nginx -s reload >/dev/null 2>&1 || fail "nginx reload"
sleep 3
# ---- verify (external)
U=https://trial.astai.me
r=$(curl -s -m 15 "$U/api/OpenELIS-Global/gw-session/superseded"); [ "$r" = '{"superseded":false}' ] || fail "info endpoint answer: $r"
c=$(curl -s -o /dev/null -m 15 -w '%{http_code}' -X POST "$U/api/OpenELIS-Global/gw-session/relogin"); [ "$c" = 400 ] || fail "relogin w/o header expected 400, got $c"
curl -s -m 15 "$U/" | grep -q 'astai-session-notice v2.1' || fail "index.html v2 not served"
[ "$(curl -s -m 15 "$U/api/OpenELIS-Global/health")" = '{"status":"UP"}' ] || fail "health"
[ "$(curl -s -o /dev/null -m 15 -w '%{http_code}' "$U/login")" = 200 ] || fail "login page"
docker logs --tail 5 $GW 2>&1 | grep -q 'access-gateway up' || fail "gateway start line"
rm -rf "$OUT"
say "APPLY OK  backup=$B  rollback: /bin/bash ~/astai-trial/rollback-superseded-ui-1218.sh"
