# shared helpers (bash 3.2 compatible): sourced by apply.sh and rollback-superseded-ui-1218.sh
export PATH="/Applications/OrbStack.app/Contents/MacOS/xbin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin"
export DOCKER_HOST="unix://$HOME/.orbstack/run/docker.sock"
D="${ASTAI_DIR:-$HOME/astai-trial}"
GW=oe-full-access-gateway-1; PX=oe-full-proxy-1
OLD_TAG="astai/access-gateway:pre-superseded-ui-1218"; CUR_TAG="astai/access-gateway:1"
say() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }
die() { say "STOP: $*"; exit 2; }
# compose invocation exactly as the running gateway container was created (project, working dir, file list)
compose_args() {
  PROJ=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' $GW 2>/dev/null)
  FILES=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' $GW 2>/dev/null)
  [ -n "$PROJ" ] && [ -n "$FILES" ] || return 1
  CARGS="-p $PROJ --env-file $D/.env"
  OLDIFS=$IFS; IFS=,; for f in $FILES; do CARGS="$CARGS -f $f"; done; IFS=$OLDIFS
}
ngx_dir() {   # host dir mounted as /etc/nginx/acl in the running proxy
  docker inspect -f '{{range .Mounts}}{{if eq .Destination "/etc/nginx/acl"}}{{.Source}}{{end}}{{end}}' $PX 2>/dev/null
}
put() { cat "$1" > "$2"; }        # write IN PLACE (same inode: fe-dist/index.html is bind-mounted)
wait_healthy() {  # $1 container, $2 seconds
  i=0; while [ $i -lt "$2" ]; do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" = healthy ] && return 0
    sleep 3; i=$((i + 3)); done; return 1
}
