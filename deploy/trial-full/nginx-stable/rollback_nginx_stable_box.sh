#!/bin/bash
# Roll the box proxy back to the pre-upgrade image (itechuw/openelis-global-2-proxy, nginx 1.15.12) and the live config.
# usage: rollback_nginx_stable_box.sh            (BACKUP_DIR=<dir> to choose a backup; default = last apply)
# Rollback = recreate proxy WITHOUT compose.nginx-stable.yml: compose.full.yml still names the old image and mounts the live (untouched) nginx-full.conf / acl/nginx.
set -u
BOX=${BOX:-/workspace/trial-site-full}; DEPLOY=${DEPLOY:-/workspace/main-test-1210/deploy}; PORT=${PORT:-18443}; CT=oe-full-proxy-1
D="sudo -n docker"; DC="$DEPLOY/dc-box"
log(){ echo "[$(date +%H:%M:%S)] $*"; }
BK=${BACKUP_DIR:-$(cat "$BOX/backups/nginx-stable-LAST" 2>/dev/null)}
[ -n "$BK" ] && [ -d "$BK" ] || log "WARN: no backup dir (rollback still possible: live files were never modified)"
if [ -n "$BK" ] && [ -f "$BK/sha256.txt" ]; then
  # live files are never written by apply; if somebody changed them, restore from the backup (in place: single-file bind mount)
  ( cd / && sha256sum -c "$BK/sha256.txt" >/dev/null 2>&1 ) || { log "live config differs from backup -> restoring from backup"
    cat "$BK/nginx-full.conf" > "$BOX/nginx-full.conf"; for f in "$BK"/acl-nginx/*.inc; do cat "$f" > "$BOX/acl/nginx/$(basename "$f")"; done; }
fi
"$DC" up -d --no-deps --force-recreate proxy >/dev/null 2>&1 || { log "STOP: compose up failed"; exit 1; }
ok=0; for i in 1 2 3 4 5 6 7 8 9 10; do sleep 3; c=$(curl -sk -o /dev/null -w '%{http_code}' -m 5 "https://127.0.0.1:$PORT/"); [ "$c" = 200 ] && { ok=1; break; }; done
v=$($D exec "$CT" nginx -v 2>&1)
log "proxy now: $v ; home=$c"
echo "$v" | grep -q 'nginx/1.15.12' && [ $ok = 1 ] && { log "ROLLED BACK OK"; exit 0; }
log "STOP: rollback verification failed"; exit 1
