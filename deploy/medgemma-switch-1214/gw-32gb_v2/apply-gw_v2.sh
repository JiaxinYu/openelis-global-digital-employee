#!/bin/bash
# deploy-medgemma-gw_v2 / apply-gw_v2.sh - 32GB Mac mini (user walley, tailnet 100.80.13.64): start the authenticated gateway mg_gateway_v1.py
# in front of oMLX.   oMLX itself (127.0.0.1:11711, its start script, launchd) is NEVER touched.   Synthetic data only.  Never prints a key.
#   cd ~ && echo "<sha256>  deploy-medgemma-gw_v2.tgz" | shasum -a 256 -c - && tar xzf deploy-medgemma-gw_v2.tgz
#   PROBE_ONLY=1 /bin/bash deploy-medgemma-gw_v2/apply-gw_v2.sh     STEP 1: read-only capability probe of oMLX (tools / streaming); writes ONLY ~/astai-medgemma-gw/run/probe_caps_<ts>.json
#   DRY_RUN=1 /bin/bash deploy-medgemma-gw_v2/apply-gw_v2.sh        read-only preflight
#   /bin/bash deploy-medgemma-gw_v2/apply-gw_v2.sh                  install + start (nohup, pidfile) + smoke tests; re-runnable (a running gateway of ours: ALREADY APPLIED, re-check only)
# v2 (the 32GB Mac has no Xcode Command Line Tools: /usr/bin/python3 is only a stub; v1 failed on python3 and on the python-based CIDR / key checks):
#   python3 is chosen by py3-select_v2.sh: PY3 if set; else /usr/bin/python3 only when the CLT are installed (xcode-select -p; the stub is never run) and it is >= 3.8;
#   else oMLX's bundled cpython (wrapper work/py3-omlx_v2.sh in this package dir exports PYTHONHOME); else STOP with one message naming both ways out.
#   The SAME interpreter runs every python check, the capability probe, the smoke test and the gateway process itself.  The key-format check strips the trailing
#   newline and never prints the key.
# What it creates (and nothing else):  ~/astai-medgemma-gw/{gw.key (600; only if absent), mg_gateway_v1.py, logs/, run/}  and one background python process.
# Key: from the package file secret/gw.key (preferred) or generated with openssl rand -hex 32; only its fingerprint (first 8 hex of sha256) is printed.
#   An existing ~/astai-medgemma-gw/gw.key with a DIFFERENT fingerprint -> STOP (nothing changed) unless REPLACE_KEY=1 (old key kept as gw.key.prev-<ts>).
# bash 3.2 + BSD userland compatible (no mapfile / assoc arrays / ${x,,} / sed -i / readlink -f / timeout / date -d / stat -c).
# Env (all optional): DRY_RUN=1  GW_HOME (~/astai-medgemma-gw)  BIND_IP (100.80.13.64)  GW_PORT (11712)  UPSTREAM (http://127.0.0.1:11711)
#   MODEL (medgemma-2-26B-A4B-it-4bit)  PY3 (auto, see above)  OMLX_PY_DIR (the oMLX cpython-3.11 dir)  REPLACE_KEY=1  SKIP_CHAT=1 (smoke without the tiny chat)  INJECT_FAIL=smoke
#   PROBE_ONLY=1 (only the capability probe, then exit)  SKIP_PROBE=1 (no probe).  The probe (probe-caps_v1.py) is the FIRST step after the preflight, before anything
#   is created or started; its findings are informational (RECOMMEND LOCAL_LLM_TOOLS=...) and never block the install - only an unreachable oMLX stops.
set -u
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
DRY_RUN="${DRY_RUN:-0}"; INJECT_FAIL="${INJECT_FAIL:-}"
GW_HOME="${GW_HOME:-$HOME/astai-medgemma-gw}"; BIND_IP="${BIND_IP:-100.80.13.64}"; GW_PORT="${GW_PORT:-11712}"
UPSTREAM="${UPSTREAM:-http://127.0.0.1:11711}"; MODEL="${MODEL:-medgemma-2-26B-A4B-it-4bit}"
. "$HERE/py3-select_v2.sh"
VERSION="$(head -1 "$HERE/VERSION" 2>/dev/null)"
KEYF="$GW_HOME/gw.key"; PIDF="$GW_HOME/run/mg_gateway.pid"; GWLOG="$GW_HOME/logs/mg_gateway.log"; OUTLOG="$GW_HOME/logs/mg_gateway.out"
TS="$(date +%Y%m%d-%H%M%S)"; LOCK="$GW_HOME.lock"; HAVE_LOCK=0; BAD=0; STOPS=""
PROBE_JSON="$GW_HOME/run/probe_caps_$TS.json"; PROBE_TXT=""; PRC=""
say(){ echo "[gw] $*"; }
pass(){ echo "PASS $*"; }
fail(){ echo "FAIL $*"; BAD=$((BAD+1)); }
stop_why(){ STOPS="$STOPS$*; "; echo "FAIL preflight: $*"; }
sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
fp(){ "$PY3" -I "$HERE/mg_gateway_v1.py" --fingerprint --key-file "$1" 2>/dev/null; }      # first 8 hex of sha256(key) - never the key
keychk(){   # "ok" when the file holds exactly 64 lowercase hex (ONE trailing newline / CRLF stripped) - prints only ok / bad, never the key
  "$PY3" -I -c 'import re,sys
k=open(sys.argv[1],"rb").read()
k=k[:-1] if k.endswith(b"\n") else k
k=k[:-1] if k.endswith(b"\r") else k
print("ok" if re.fullmatch(rb"[0-9a-f]{64}", k) else "bad")' "$1" 2>/dev/null | tr -d '\r' | tail -1
}
release(){ if [ "$HAVE_LOCK" = 1 ]; then rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null; HAVE_LOCK=0; fi; return 0; }
trap release EXIT
code(){ curl -s -m "${2:-5}" -o /dev/null -w '%{http_code}' "$1" 2>/dev/null; }
listeners(){   # "addr:port" lines of TCP listeners on GW_PORT (lsof; netstat as fallback)
  if command -v lsof >/dev/null 2>&1; then lsof -nP -iTCP:"$GW_PORT" -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $9}' | sort -u
  else netstat -an 2>/dev/null | awk -v p="$GW_PORT" '$NF=="LISTEN" || $6=="LISTEN" {print $4}' | grep -E "[.:]$GW_PORT\$" | sort -u; fi
}
our_pid(){   # pid from the pidfile, only when that process really is our gateway
  local p; p="$(cat "$PIDF" 2>/dev/null | tr -d '[:space:]')"
  case "$p" in ''|*[!0-9]*) return 1 ;; esac
  kill -0 "$p" 2>/dev/null || return 1
  ps -p "$p" -o command= 2>/dev/null | grep -q 'mg_gateway_v1\.py' || return 1
  echo "$p"
}
smoke(){   # PASS/FAIL lines from the client side of mg_gateway_v1.py (key read from the file by python; never on a command line)
  local chat="--chat"; [ "${SKIP_CHAT:-0}" = 1 ] && chat=""
  "$PY3" -I "$HERE/mg_gateway_v1.py" --smoke $chat --url "http://$BIND_IP:$GW_PORT" --key-file "$KEYF" --model "$MODEL" 2>&1
}
bind_check(){
  local l; l="$(listeners | tr '\n' ' ')"
  case "$l" in
    "$BIND_IP:$GW_PORT ") pass "gateway listens on $BIND_IP:$GW_PORT only" ;;
    *) fail "bind check: listeners on port $GW_PORT = '${l:-none}' (want only $BIND_IP:$GW_PORT)" ;;
  esac
}
run_probe(){   # read-only requests to oMLX (synthetic prompts); the only thing written is $PROBE_JSON (dir created only now)
  mkdir -p "$GW_HOME/run" && chmod 700 "$GW_HOME" "$GW_HOME/run" || { echo "FAIL cannot create $GW_HOME/run"; PRC=2; return; }
  say "== capability probe of oMLX (read-only, synthetic prompts, < 4 min) -> $PROBE_JSON"
  PROBE_TXT="$("$PY3" -I "$HERE/probe-caps_v1.py" --base "$UPSTREAM" --model "$MODEL" --out "$PROBE_JSON" 2>&1)"; PRC=$?
  echo "$PROBE_TXT"
}
probe_summary(){
  [ -n "$PROBE_TXT" ] || { [ "${SKIP_PROBE:-0}" = 1 ] && echo "PROBE  INFO  capability probe skipped (SKIP_PROBE=1)"; return 0; }
  echo "---- capability probe of oMLX (informational; full result $PROBE_JSON) ----"
  echo "$PROBE_TXT" | grep -E '^(PROBE|RECOMMEND) '
}
gw_start(){
  mkdir -p "$GW_HOME/run" "$GW_HOME/logs" || return 1
  nohup "$PY3" -I "$GW_HOME/mg_gateway_v1.py" --bind "$BIND_IP" --port "$GW_PORT" --upstream "$UPSTREAM" --key-file "$KEYF" --model "$MODEL" \
    --pid-file "$PIDF" --log-file "$GWLOG" >> "$OUTLOG" 2>&1 < /dev/null &
  local i=0; while [ $i -lt 20 ]; do [ -n "$(our_pid)" ] && [ -n "$(listeners)" ] && return 0; i=$((i+1)); sleep 0.5; done
  return 1
}

say "deploy-medgemma-gw_v2 ${VERSION:-?}  home=$GW_HOME  bind=$BIND_IP:$GW_PORT  upstream=$UPSTREAM  dry_run=$DRY_RUN  probe_only=${PROBE_ONLY:-0}"
# ================================================================ python3 (fail fast: every check below, the probe and the gateway need it)
if py3_select; then pass "python3 $PY3_VER: $PY3_DESC"
else echo "FAIL python3: $PY3_WHY"; echo "RESULT: STOP - nothing was changed"; exit 2; fi
# ================================================================ PROBE_ONLY: just the capability probe (no lock, nothing created except the probe result file)
if [ "${PROBE_ONLY:-0}" = 1 ]; then
  case "$UPSTREAM" in http://127.0.0.1:*|http://localhost:*) ;; *) echo "FAIL UPSTREAM must be http://127.0.0.1:<port>"; exit 2 ;; esac
  run_probe
  if [ "$PRC" = 2 ]; then echo "RESULT: STOP - oMLX is not reachable on $UPSTREAM (start oMLX first); nothing changed except $PROBE_JSON"; exit 2; fi
  echo "RESULT: PROBE_ONLY done - nothing changed except $PROBE_JSON (rc $PRC)"
  probe_summary | grep '^RECOMMEND '
  exit 0
fi
# ================================================================ lock
mkdir -p "$(dirname "$GW_HOME")" 2>/dev/null
if [ "$DRY_RUN" != 1 ]; then
  mkdir "$LOCK" 2>/dev/null || { echo "FAIL lock $LOCK busy ($(cat "$LOCK/owner" 2>/dev/null)) - nothing changed"; exit 2; }
  HAVE_LOCK=1; echo "apply-gw_v2 pid=$$ $TS" > "$LOCK/owner"
fi
# ================================================================ preflight (read-only)
if [ -f "$HERE/MANIFEST.sha256" ]; then
  n=0; while read -r s f; do [ "$(cd "$HERE" && sha "$f" 2>/dev/null)" = "$s" ] || n=$((n+1)); done < "$HERE/MANIFEST.sha256"
  [ "$n" = 0 ] && pass "package files match MANIFEST.sha256" || stop_why "$n package file(s) do not match MANIFEST.sha256"
else stop_why "MANIFEST.sha256 missing in the package"; fi
command -v curl >/dev/null 2>&1 || stop_why "curl missing"
c="$(code "$UPSTREAM/v1/models" 5)"; [ "$c" = 200 ] && pass "oMLX answers on $UPSTREAM/v1/models (200; not changed by this package)" || stop_why "oMLX does not answer on $UPSTREAM/v1/models (got '${c:-none}') - start oMLX first"
case "$UPSTREAM" in http://127.0.0.1:*|http://localhost:*) ;; *) stop_why "UPSTREAM must be http://127.0.0.1:<port>" ;; esac
"$PY3" -I -c 'import sys,ipaddress as i;a=i.ip_address(sys.argv[1]);sys.exit(0 if (a in i.ip_network("100.64.0.0/10") or a.is_loopback) else 1)' "$BIND_IP" 2>/dev/null \
  && pass "bind address $BIND_IP is a tailnet / loopback address" || stop_why "bind address $BIND_IP is not a tailnet (100.64.0.0/10) address - refusing (no 0.0.0.0 / LAN)"
ifconfig 2>/dev/null | grep -q "inet $BIND_IP " && pass "tailnet IP $BIND_IP present on a local interface" || stop_why "tailnet IP $BIND_IP is not on any interface (Tailscale up?)"
OURPID="$(our_pid)"; L="$(listeners | tr '\n' ' ')"
if [ -z "$L" ]; then pass "port $GW_PORT free"
elif [ -n "$OURPID" ]; then pass "port $GW_PORT held by our gateway (pid $OURPID)"
else stop_why "port $GW_PORT is in use by something else ($L)"; fi
PKGKEY=""; [ -f "$HERE/secret/gw.key" ] && PKGKEY="$HERE/secret/gw.key"
if [ -n "$PKGKEY" ]; then
  chmod 600 "$PKGKEY" 2>/dev/null
  [ "$(keychk "$PKGKEY")" = ok ] && PKGFP="$(fp "$PKGKEY")" && [ -n "$PKGFP" ] && pass "package key file present (64 hex; fingerprint $PKGFP)" || stop_why "package secret/gw.key is not a 64-hex key (checked with $PY3)"
else command -v openssl >/dev/null 2>&1 && say "no package key: a new key will be generated with openssl rand" || stop_why "no package key and no openssl"; fi
KEYACT=install
if [ -f "$KEYF" ]; then
  CURFP="$(fp "$KEYF")"
  if [ -z "$CURFP" ]; then stop_why "$KEYF exists but is unreadable / not 600 / not a key"
  elif [ -n "$PKGKEY" ] && [ "$CURFP" != "${PKGFP:-}" ]; then
    if [ "${REPLACE_KEY:-0}" = 1 ]; then KEYACT=replace; say "NOTE: $KEYF fingerprint $CURFP differs from the package key $PKGFP - REPLACE_KEY=1: it will be replaced (old one kept as gw.key.prev-$TS)"
    else stop_why "$KEYF exists with fingerprint $CURFP, package key is $PKGFP (the 16GB side would get 401). Re-run with REPLACE_KEY=1 to replace it"; fi
  else KEYACT=keep; pass "existing $KEYF kept (fingerprint $CURFP)"; fi
fi
# ALREADY APPLIED: our gateway runs the same program with the same key
ALREADY=no
if [ -z "$STOPS" ] && [ -n "$OURPID" ] && [ "$KEYACT" = keep ] && [ -f "$GW_HOME/mg_gateway_v1.py" ] && cmp -s "$HERE/mg_gateway_v1.py" "$GW_HOME/mg_gateway_v1.py"; then
  ALREADY=yes; say "ALREADY APPLIED: gateway pid $OURPID runs this version with key fingerprint $CURFP - re-checking only"
fi
if [ -n "$STOPS" ]; then
  if [ "$DRY_RUN" = 1 ]; then say "DRY_RUN RESULT: STOP ($STOPS) - nothing was modified"; else say "STOP (nothing was changed): $STOPS"; fi
  exit 2
fi
if [ "$DRY_RUN" = 1 ]; then
  [ "$ALREADY" = yes ] && { say "DRY_RUN RESULT: OK (already applied) - nothing was modified"; exit 0; }
  say "PLAN: step 1 = capability probe of oMLX (read-only; result file $GW_HOME/run/probe_caps_<ts>.json; informational)$( [ "${SKIP_PROBE:-0}" = 1 ] && echo ' - SKIPPED (SKIP_PROBE=1)')"
  say "PLAN: create $GW_HOME/{logs,run} (700); key: $KEYACT; install mg_gateway_v1.py; start it with nohup on $BIND_IP:$GW_PORT -> $UPSTREAM; smoke tests (401 / models 200 / tiny chat 200 / bind check)"
  say "DRY_RUN RESULT: OK - nothing was modified"; exit 0
fi
# ================================================================ step 1: capability probe (before anything else is created or started; informational)
if [ "${SKIP_PROBE:-0}" = 1 ]; then say "capability probe skipped (SKIP_PROBE=1)"
else
  run_probe
  [ "$PRC" = 2 ] && { echo "RESULT: STOP - oMLX is not reachable on $UPSTREAM; nothing changed except $PROBE_JSON"; exit 2; }
fi
if [ "$ALREADY" = yes ]; then smoke; bind_check; probe_summary; exit 0; fi
# ================================================================ install
mkdir -p "$GW_HOME/logs" "$GW_HOME/run" && chmod 700 "$GW_HOME" "$GW_HOME/logs" "$GW_HOME/run" || { echo "FAIL cannot create $GW_HOME"; exit 2; }
case "$KEYACT" in
  replace) mv "$KEYF" "$KEYF.prev-$TS" || { echo "FAIL cannot keep the old key"; exit 2; } ;;
esac
if [ ! -f "$KEYF" ]; then
  if [ -n "$PKGKEY" ]; then cp "$PKGKEY" "$KEYF.tmp" && chmod 600 "$KEYF.tmp" && mv "$KEYF.tmp" "$KEYF" || { rm -f "$KEYF.tmp"; echo "FAIL install key"; exit 2; }
  else openssl rand -hex 32 > "$KEYF.tmp" 2>/dev/null && chmod 600 "$KEYF.tmp" && mv "$KEYF.tmp" "$KEYF" || { rm -f "$KEYF.tmp"; echo "FAIL generate key"; exit 2; }
       say "NOTE: key generated here - copy it to the 16GB side as secrets/local_llm_key (600) out of band; never paste it into a chat or a log"; fi
fi
chmod 600 "$KEYF"
KFP="$(fp "$KEYF")"; pass "key file $KEYF (600) fingerprint $KFP"
PREVPROG=""
if [ -n "$OURPID" ]; then      # an older gateway of ours runs: stop it (pidfile + command line verified) before the new one starts
  [ -f "$GW_HOME/mg_gateway_v1.py" ] && { cp -p "$GW_HOME/mg_gateway_v1.py" "$GW_HOME/mg_gateway_v1.py.prev-$TS"; PREVPROG="$GW_HOME/mg_gateway_v1.py.prev-$TS"; }
  GW_HOME="$GW_HOME" GW_PORT="$GW_PORT" /bin/bash "$HERE/stop-gw_v1.sh" >/dev/null 2>&1
fi
cp "$HERE/mg_gateway_v1.py" "$GW_HOME/mg_gateway_v1.py.tmp" && chmod 600 "$GW_HOME/mg_gateway_v1.py.tmp" && mv "$GW_HOME/mg_gateway_v1.py.tmp" "$GW_HOME/mg_gateway_v1.py" || { echo "FAIL install program"; exit 2; }
for f in stop-gw_v1.sh rollback-gw_v1.sh; do cp "$HERE/$f" "$GW_HOME/$f" && chmod 700 "$GW_HOME/$f"; done
# ================================================================ start + smoke
if gw_start; then pass "gateway started (pid $(our_pid), log $GWLOG)"; else fail "gateway did not start (see $OUTLOG)"; fi
if [ "$BAD" = 0 ]; then
  out="$(smoke)"; echo "$out"
  echo "$out" | grep -q '^FAIL' && BAD=$((BAD+1))
  [ "$INJECT_FAIL" = smoke ] && fail "injected smoke failure"
  bind_check
  grep -qF -f "$KEYF" "$GWLOG" "$OUTLOG" 2>/dev/null && fail "the key appears in a gateway log" || pass "no key in the gateway logs"
fi
if [ "$BAD" != 0 ]; then
  say "smoke tests failed - stopping the gateway again (oMLX untouched)"
  GW_HOME="$GW_HOME" GW_PORT="$GW_PORT" /bin/bash "$HERE/stop-gw_v1.sh" >/dev/null 2>&1
  if [ -n "$PREVPROG" ]; then cp -p "$PREVPROG" "$GW_HOME/mg_gateway_v1.py"; gw_start && say "previous gateway program restarted"; fi
  echo "RESULT: FAILED ($BAD) - gateway stopped; key fingerprint $KFP"; probe_summary; exit 3
fi
echo "RESULT: OK  gateway on $BIND_IP:$GW_PORT -> $UPSTREAM ; key fingerprint $KFP ; stop: /bin/bash $GW_HOME/stop-gw_v1.sh"
echo "NOTE: nohup, not launchd: after a reboot / logout run this apply again: /bin/bash $HERE/apply-gw_v2.sh   (python3 used: $PY3_DESC)"
probe_summary
exit 0
