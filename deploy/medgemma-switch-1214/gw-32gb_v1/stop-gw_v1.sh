#!/bin/bash
# deploy-medgemma-gw_v1 / stop-gw_v1.sh - stop the medgemma gateway (32GB Mac mini).  oMLX is NEVER touched.
#   /bin/bash ~/astai-medgemma-gw/stop-gw_v1.sh            stop by pidfile (the command line is verified before kill), remove run files, keep gw.key + logs
#   /bin/bash ~/astai-medgemma-gw/stop-gw_v1.sh --purge    ... and also delete gw.key (the 16GB side then gets no answer until a new key is installed on both sides)
# Verifies afterwards that the port is closed.  bash 3.2 compatible.  Never prints a key.   Env: GW_HOME (~/astai-medgemma-gw)  GW_PORT (11712)
set -u
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
GW_HOME="${GW_HOME:-$HOME/astai-medgemma-gw}"; GW_PORT="${GW_PORT:-11712}"; PIDF="$GW_HOME/run/mg_gateway.pid"; PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1
say(){ echo "[gw-stop] $*"; }
listeners(){
  if command -v lsof >/dev/null 2>&1; then lsof -nP -iTCP:"$GW_PORT" -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $9}' | sort -u
  else netstat -an 2>/dev/null | awk '$NF=="LISTEN" || $6=="LISTEN" {print $4}' | grep -E "[.:]$GW_PORT\$" | sort -u; fi
}
P="$(cat "$PIDF" 2>/dev/null | tr -d '[:space:]')"
case "$P" in
  ''|*[!0-9]*) say "no pidfile ($PIDF) - gateway not running from this home" ;;
  *)
    if ! kill -0 "$P" 2>/dev/null; then say "pid $P from the pidfile is not running (stale pidfile)"
    elif ps -p "$P" -o command= 2>/dev/null | grep -q 'mg_gateway_v1\.py'; then
      kill -TERM "$P" 2>/dev/null; i=0; while kill -0 "$P" 2>/dev/null; do i=$((i+1)); [ $i -gt 20 ] && { kill -KILL "$P" 2>/dev/null; break; }; sleep 0.5; done
      say "stopped gateway pid $P"
    else say "pid $P is NOT mg_gateway_v1.py - not killed (stale pidfile reused by another process)"; fi ;;
esac
rm -f "$PIDF"
if [ "$PURGE" = 1 ]; then rm -f "$GW_HOME/gw.key"; say "gw.key deleted (--purge)"; fi
i=0; while [ -n "$(listeners)" ] && [ $i -lt 10 ]; do sleep 0.5; i=$((i+1)); done
L="$(listeners | tr '\n' ' ')"
if [ -z "$L" ]; then echo "PASS port $GW_PORT closed"; exit 0; fi
echo "FAIL port $GW_PORT still has listeners: $L"; exit 1
