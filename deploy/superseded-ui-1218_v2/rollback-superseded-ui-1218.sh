#!/bin/bash
# one-line manual rollback:  /bin/bash ~/astai-trial/rollback-superseded-ui-1218.sh [backup dir]   (default: newest backup)
HERE=$(cd "$(dirname "$0")" && pwd)
if [ -f "$HERE/lib.sh" ]; then . "$HERE/lib.sh"; else . "$HERE/superseded-ui-1218-lib.sh"; fi
B="${1:-}"; [ -n "$B" ] || B=$(cat "$D/backups/superseded-ui-1218-latest" 2>/dev/null)
[ -d "$B" ] || die "no backup dir ($B)"
NG=$(cat "$B/ngx_dir" 2>/dev/null); [ -d "$NG" ] || NG=$(ngx_dir)
say "rollback from $B"
put "$B/app.py" "$D/acl/sidecar/app.py" && put "$B/login_audit.py" "$D/acl/sidecar/login_audit.py" || die "restore sidecar files failed"
put "$B/server.inc" "$NG/server.inc" || die "restore server.inc failed"
put "$B/index.html" "$D/fe-dist/index.html" || die "restore index.html failed"
if docker image inspect "$OLD_TAG" >/dev/null 2>&1; then docker tag "$OLD_TAG" "$CUR_TAG"; fi
compose_args || die "cannot read compose labels"
cd "$D" && docker compose $CARGS up -d --no-deps --no-build --force-recreate access-gateway >/dev/null 2>&1 || die "recreate gateway failed"
wait_healthy $GW 90 || say "WARN gateway not healthy yet"
docker exec $PX nginx -t >/dev/null 2>&1 && docker exec $PX nginx -s reload >/dev/null 2>&1 || say "WARN nginx reload failed"
c=$(curl -s -o /dev/null -m 15 -w '%{http_code}' https://trial.astai.me/login); say "login page HTTP $c"
[ "$c" = 200 ] && say "ROLLBACK OK" || { say "ROLLBACK DONE but login page != 200"; exit 4; }
