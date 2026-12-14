# de_health_v2.sh - deploy-medgemma-trial_v2: the ONE shared in-container check of the DE api, sourced by apply.sh, rollback-medgemma-1214_v2.sh and
# switch-llm_v2.sh (installed next to them as ~/astai-trial/medgemma-1214-de_health_v2.sh).  Needs: $D (docker command), $API_CT.  bash 3.2 compatible.
#
# de_health        prints "<http status> <status field>" of the PUBLIC root endpoint http://127.0.0.1:8000/health inside the api container
#                  (app/main.py public_health = {status, service, version, database_ok}).  "200 ok" = healthy (liveness + database).
#                  "000 -" = no HTTP answer; empty = the exec itself failed (container not running).
# WHY (v1 defect, 2026-12-14 trial site): v1 waited for "200 True" from that URL, reading a field assistant_ready that the root /health NEVER has
#   (hide-model design: it exists only on the authenticated /internal/v1/health).  Every image answers "200 None" there, so the in-container check
#   could never pass.  Model readiness (assistant_ready true) is verified ONLY through the site by lib/mg_verify_v2.py (authoritative; waits MG_READY_WAIT).
#
# de_upstream      (local provider) GET "$LOCAL_LLM_BASE_URL/models" from INSIDE the api container with the mounted key /run/secrets/local_llm_key
#                  (read by python in the container; never printed, never an argument value).  Prints only the HTTP status (200 = reachable + key
#                  accepted), or nokey / nourl / ERR:<exception class>.
de_health(){
  $D exec "$API_CT" python -c 'import json,urllib.request,urllib.error
try:
    r=urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=5); c=r.status; b=r.read()
except urllib.error.HTTPError as e:
    c=e.code; b=e.read()
except Exception:
    c=0; b=b""
try:
    s=json.loads(b.decode("utf-8","replace")).get("status") or "-"
except Exception:
    s="-"
print("%03d %s" % (c, s))' 2>/dev/null | tr -d '\r' | tail -1
}
de_health_ok(){ [ "$1" = "200 ok" ]; }
de_health_rank(){ case "$1" in "200 ok") echo 2 ;; "200 "*) echo 1 ;; *) echo 0 ;; esac; }   # 200 ok > 200 degraded > anything else
de_health_wait(){   # $1 tries (default 20) x DE_HEALTH_SLEEP s (3) ; sets DE_HEALTH ; 0 when "200 ok"
  local i=0; DE_HEALTH=""
  while :; do
    DE_HEALTH="$(de_health)"; [ "$DE_HEALTH" = "200 ok" ] && return 0
    i=$((i+1)); [ $i -ge "${1:-20}" ] && return 1; sleep "${DE_HEALTH_SLEEP:-3}"
  done
}
de_upstream(){
  $D exec -i "$API_CT" python - /run/secrets/local_llm_key 2>/dev/null <<'PY' | tr -d '\r' | tail -1
import os, sys, urllib.error, urllib.request
base = (os.environ.get("LOCAL_LLM_BASE_URL") or "").rstrip("/")
try:
    with open(sys.argv[1]) as f:
        key = f.read().strip()
except OSError:
    key = ""
if not key:
    print("nokey")
elif not base:
    print("nourl")
else:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(base + "/models", headers={"Authorization": "Bearer " + key})
    try:
        print(op.open(req, timeout=8).status)
    except urllib.error.HTTPError as e:
        print(e.code)
    except Exception as e:
        print("ERR:" + type(e).__name__)
PY
}
de_upstream_wait(){   # $1 tries (default 10) x DE_HEALTH_SLEEP s ; sets DE_UPSTREAM ; 0 when 200
  local i=0; DE_UPSTREAM=""
  while :; do
    DE_UPSTREAM="$(de_upstream)"; [ "$DE_UPSTREAM" = 200 ] && return 0
    i=$((i+1)); [ $i -ge "${1:-10}" ] && return 1; sleep "${DE_HEALTH_SLEEP:-3}"
  done
}
