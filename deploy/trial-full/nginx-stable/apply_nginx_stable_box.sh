#!/bin/bash
# Switch the box proxy container (oe-full-proxy-1) from nginx 1.15.12 to the official nginx stable image (T33-B2-09).
# usage: apply_nginx_stable_box.sh [--dry-run]        (DRY_RUN=1 same)  - dry-run does everything except recreating the container
# Not touched: live nginx-full.conf, live acl/nginx, every other container.  No login is performed (health checks are unauthenticated).
# Failure at any step after the switch -> automatic rollback (rollback_nginx_stable_box.sh).  Secrets are never printed.
set -u
BOX=${BOX:-/workspace/trial-site-full}
DEPLOY=${DEPLOY:-/workspace/main-test-1210/deploy}
SRC=${NGX_SRC:-/workspace/main-test-1210/nginx-wt/deploy/trial-full}      # repo dir with compose.nginx-stable.yml + nginx-stable/
IMG=nginx@sha256:f0727776f9401cbf050049551a438f4a5343b007220b14c9432af54a0bb9a849
WANT_VER=1.30.9
PORT=${PORT:-18443}
CT=oe-full-proxy-1
DC="$DEPLOY/dc-box"
D="sudo -n docker"
TS=$(date +%Y%m%d-%H%M%S)
BK=$BOX/backups/nginx-stable-$TS
DRY=${DRY_RUN:-0}; [ "${1:-}" = "--dry-run" ] && DRY=1
log(){ echo "[$(date +%H:%M:%S)] $*"; }
die(){ log "STOP: $*"; exit 1; }
rollback(){ log "ROLLBACK: $*"; BACKUP_DIR=$BK bash "$SRC/nginx-stable/rollback_nginx_stable_box.sh"; exit 2; }

# ---- 0. preflight (nothing modified yet)
[ -x "$DC" ] || die "dc-box missing"
[ -f "$SRC/compose.nginx-stable.yml" ] && [ -f "$SRC/nginx-stable/nginx_stable.py" ] || die "overlay / transformer missing in $SRC"
$D inspect "$CT" >/dev/null 2>&1 || die "$CT not found"
log "current proxy: $($D exec $CT nginx -v 2>&1)"
if ! $D image inspect "$IMG" >/dev/null 2>&1; then
  log "image not local -> docker pull (needs registry access; offline hosts: docker load a saved tar first)"
  $D pull "$IMG" >/dev/null 2>&1 || die "cannot pull $IMG"
fi
V=$($D run --rm --entrypoint nginx "$IMG" -v 2>&1) ; log "target image: $V"
echo "$V" | grep -q "nginx/$WANT_VER" || die "image is not nginx/$WANT_VER"
python3 -I "$SRC/nginx-stable/nginx_stable.py" check "$BOX/acl/nginx/server.inc" >/dev/null 2>&1 && log "note: live server.inc already stable-form"
log "trusted proxies for CF-Connecting-IP (OWC3-03): ${NGX_TRUSTED_PROXIES:-${DE_TRUSTED_PROXY_CIDRS:-<none: header never believed>}}"

# ---- 1. stage new files (separate dir; live files untouched)
STAGE=$BOX/nginx-stable
mkdir -p "$STAGE/acl" || die "cannot create $STAGE"
python3 -I "$SRC/nginx-stable/nginx_stable.py" conf "$BOX/nginx-full.conf" "$STAGE/nginx-full.conf" || die "conf transform"
python3 -I "$SRC/nginx-stable/nginx_stable.py" inc "$BOX/acl/nginx/server.inc" "$STAGE/acl/server.inc" || die "inc transform"
python3 -I "$SRC/nginx-stable/nginx_stable.py" headers "$STAGE/acl/security_headers.inc" || die "security headers include (T33-SAST-07)"
for f in auth_request.inc de_identity.inc; do cp "$BOX/acl/nginx/$f" "$STAGE/acl/$f" || die "copy $f"; done
python3 -I "$SRC/nginx-stable/nginx_stable.py" check "$STAGE/nginx-full.conf" "$STAGE/acl/server.inc" || die "stage check"
install -m 0644 "$SRC/compose.nginx-stable.yml" "$BOX/compose.nginx-stable.yml" || die "overlay copy"

# ---- 2. nginx -t with the real mounts in a throw-away container (same network, no ports)
$D run --rm --entrypoint /bin/sh -e OE_HTTPS_PORT=443 --network oe-full_default \
  -v "$STAGE/nginx-full.conf:/etc/nginx/nginx.conf.template:ro" -v "$STAGE/acl:/etc/nginx/acl:ro" \
  -v oe-full_certs-vol:/etc/nginx/certs:ro -v oe-full_keys-vol:/etc/nginx/keys:ro "$IMG" \
  -c "envsubst '\$OE_HTTPS_PORT' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && nginx -t" 2>&1 | tail -2
[ "${PIPESTATUS[0]}" = 0 ] || die "nginx -t failed on the new image (nothing switched)"
if [ "$DRY" = 1 ]; then log "DRY-RUN complete: staged in $STAGE, nginx -t OK, container NOT recreated"; exit 0; fi

# ---- 3. backup (config + image id + container facts)
mkdir -p "$BK" && cp -p "$BOX/nginx-full.conf" "$BK/" && cp -rp "$BOX/acl/nginx" "$BK/acl-nginx" || die "backup"
$D inspect "$CT" --format '{{.Image}}' > "$BK/old_image_id.txt"
$D inspect "$CT" --format '{{.Config.Image}}' > "$BK/old_image_name.txt"
$D tag "$(cat "$BK/old_image_id.txt")" "oe-proxy-pre-nginx-stable:$TS" >/dev/null 2>&1 || true
sha256sum "$BOX/nginx-full.conf" "$BOX/acl/nginx/"*.inc > "$BK/sha256.txt"
echo "$BK" > "$BOX/backups/nginx-stable-LAST"
log "backup: $BK (old image $(cut -c1-19 "$BK/old_image_id.txt"), tagged oe-proxy-pre-nginx-stable:$TS)"

# ---- 4. switch
log "recreating proxy on the stable image"
"$DC" -f "$BOX/compose.nginx-stable.yml" up -d --no-deps --force-recreate proxy >/dev/null 2>&1 || rollback "compose up failed"

# ---- 5. verify (unauthenticated); any failure -> rollback
sleep 3; ok=0
for i in 1 2 3 4 5 6 7 8 9 10; do
  c=$(curl -sk -o /dev/null -w '%{http_code}' -m 5 "https://127.0.0.1:$PORT/"); [ "$c" = 200 ] && { ok=1; break; }; sleep 3; done
[ $ok = 1 ] || rollback "home page not 200 after switch"
$D exec "$CT" nginx -v 2>&1 | grep -q "nginx/$WANT_VER" || rollback "running proxy is not $WANT_VER"
$D exec "$CT" nginx -t >/dev/null 2>&1 || rollback "nginx -t inside the running container"
c=$(curl -sk -o /dev/null -w '%{http_code}' -m 8 "https://127.0.0.1:$PORT/api/OpenELIS-Global/session"); [ "$c" = 200 ] || rollback "session endpoint $c"
c=$(curl -sk -o /dev/null -w '%{http_code}' -m 8 -X POST -H 'Content-Type: application/json' -d '{}' "https://127.0.0.1:$PORT/api/OpenELIS-Global/rest/digital-employee/chat"); [ "$c" = 401 ] || rollback "unauthenticated DE chat expected 401, got $c"
c=$(curl -sk -o /dev/null -w '%{http_code}' -m 8 "https://127.0.0.1:$PORT/api/OpenELIS-Global/rest/fhir/Patient"); [ "$c" = 403 ] || rollback "fhir edge block expected 403, got $c"
c=$(printf 'GET / HTTP/1.1\r\nHost: a.example\r\nHost: b.example\r\nConnection: close\r\n\r\n' | python3 -I -c "
import socket,ssl,sys
x=ssl.create_default_context(); x.check_hostname=False; x.verify_mode=ssl.CERT_NONE
s=x.wrap_socket(socket.create_connection(('127.0.0.1',$PORT),timeout=8)); s.sendall(sys.stdin.buffer.read()); print(s.recv(64).split()[1].decode())"); [ "$c" = 400 ] || rollback "duplicate Host expected 400, got $c"
c=$(curl -sk -o /dev/null -w '%{http_code}' -m 8 -H 'Host: a"b' "https://127.0.0.1:$PORT/"); [ "$c" = 400 ] || rollback "illegal Host expected 400, got $c"
H=$(curl -skI -m 8 "https://127.0.0.1:$PORT/"); for h in 'strict-transport-security:' 'x-content-type-options: nosniff' 'x-frame-options: SAMEORIGIN' 'referrer-policy:' 'permissions-policy:'; do echo "$H" | grep -qi "^$h" || rollback "T33-SAST-07 header missing: $h"; done
echo "$H" | grep -qi '^server: nginx/' && rollback "T33-SAST-07 Server header still shows a version"
c=$(curl -skI -m 8 "https://127.0.0.1:$PORT/api/OpenELIS-Global/rest/fhir/Patient" | grep -ci '^x-frame-options: SAMEORIGIN'); [ "$c" = 1 ] || rollback "T33-SAST-07 header missing on the /fhir location (add_header inheritance)"
for s in access-gateway de-bridge digital-employee-api; do
  $D ps --format '{{.Names}} {{.Status}}' | grep -q "oe-full-$s-1 .*healthy" || rollback "$s not healthy after switch"; done
log "APPLIED nginx $WANT_VER ($IMG). backup=$BK . Run the login-based regression (e2e_single_session, guard-live) next; rollback: rollback_nginx_stable_box.sh"
