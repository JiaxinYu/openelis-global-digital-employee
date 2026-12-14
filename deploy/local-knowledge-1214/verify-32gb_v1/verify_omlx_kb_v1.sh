#!/bin/bash
# local-knowledge-1214 / verify_omlx_kb_v1.sh - 32GB Mac mini: READ-ONLY check whether the running oMLX can serve the
# local knowledge base (embeddings + rerank), which models are present, memory headroom and latency.
# Synthetic inputs only.  Never downloads anything, never changes oMLX, never prints a key.  No document text is sent.
#
#   /bin/bash verify_omlx_kb_v1.sh --dry-run            planned steps only (touches nothing, no network, no python run)
#   /bin/bash verify_omlx_kb_v1.sh                      run steps 1-6 against oMLX on 127.0.0.1
#   /bin/bash verify_omlx_kb_v1.sh --download-models    additionally PRINT the planned model download commands (never run)
#
# Steps: (1) oMLX version (app Info.plist) + GET /v1/models  (2) probe POST /v1/embeddings + /v1/rerank (synthetic)
#        (3) required model dirs present?  (4) memory headroom before/after one warm embedding call
#        (5) latency: 10 embedding calls (min/median/max) + 1 rerank  (6) report <report-dir>/verify_report_<UTC ts>_v1.txt
# Verdict policy (policy choices, not measurements; tunable): free+inactive < 3 GB WARN (--mem-warn-gb),
#   < 1.5 GB FAIL (--mem-fail-gb); embeddings not served FAIL; rerank not served / model dir missing WARN.
# UNVERIFIED: that oMLX 0.8.5 serves /v1/embeddings and /v1/rerank; the exact model ids / HF repo ids.
#
# Exit codes: 0 all OK | 1 WARN | 2 FAIL (a probe failed / memory FAIL) | 3 usage error | 4 no usable python
# Python: oMLX's bundled CPython (inside oMLX.app, with a PYTHONHOME wrapper if needed), else /usr/bin/python3 >= 3.9.
# bash 3.2 / zsh compatible: no arrays, no mapfile, no process substitution, no GNU-only flags.
set -u
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"
HELPER="$HERE/verify_omlx_kb_helper_v1.py"
SCRIPT_VERSION="verify_omlx_kb_v1 (local-knowledge-1214)"

DRY_RUN=0; DOWNLOAD=0
OMLX_URL="http://127.0.0.1:11711"; OMLX_KEY_FILE=""
EMBED_MODEL="Qwen3-Embedding-0.6B-4bit-DWQ"; RERANK_MODEL="Qwen3-Reranker-0.6B-4bit"     # placeholders, ids UNVERIFIED
MODELS_DIRS=""; REPORT_DIR="${HOME}/astai-local-kb"; MEM_WARN_GB="3"; MEM_FAIL_GB="1.5"
NL='
'

usage(){
  cat <<'EOF'
verify_omlx_kb_v1.sh - read-only oMLX check for the local knowledge base (32GB Mac). Synthetic inputs only.

Usage: /bin/bash verify_omlx_kb_v1.sh [options]
  --dry-run              print the planned steps only; touches nothing, no network, no python run
  --download-models      only PRINT the planned model download commands for the owner (never runs them)
  --omlx-url URL         oMLX base URL, loopback http only (default http://127.0.0.1:11711)
  --omlx-key-file F      optional file holding the key oMLX wants (read by python, never printed)
  --embed-model ID       embedding model id (default Qwen3-Embedding-0.6B-4bit-DWQ; UNVERIFIED placeholder)
  --rerank-model ID      reranker model id (default Qwen3-Reranker-0.6B-4bit; UNVERIFIED placeholder)
  --models-dir D         model directory to search (repeatable; default ~/.omlx/models plus other plausible dirs)
  --report-dir D         where the report goes (default ~/astai-local-kb); never overwrites a report
  --mem-warn-gb N        free+inactive below N GB -> WARN (default 3; a policy value)
  --mem-fail-gb N        free+inactive below N GB -> FAIL (default 1.5; a policy value)
  -h, --help             this help

Exit codes:
  0  all OK
  1  WARN (e.g. rerank not served, model dir missing, memory below the WARN threshold)
  2  FAIL (a probe failed, e.g. embeddings not served / oMLX unreachable, or memory below the FAIL threshold)
  3  usage error
  4  no usable python (oMLX bundled CPython or /usr/bin/python3 >= 3.9)
EOF
}
usage_err(){ printf 'usage error: %s (see --help)\n' "$*" >&2; exit 3; }
need_val(){ [ "$2" -ge 2 ] || usage_err "$1 needs a value"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --download-models) DOWNLOAD=1 ;;
    --omlx-url) need_val "$1" $#; OMLX_URL="$2"; shift ;;
    --omlx-key-file) need_val "$1" $#; OMLX_KEY_FILE="$2"; shift ;;
    --embed-model) need_val "$1" $#; EMBED_MODEL="$2"; shift ;;
    --rerank-model) need_val "$1" $#; RERANK_MODEL="$2"; shift ;;
    --models-dir) need_val "$1" $#; MODELS_DIRS="${MODELS_DIRS}${2}${NL}"; shift ;;
    --report-dir) need_val "$1" $#; REPORT_DIR="$2"; shift ;;
    --mem-warn-gb) need_val "$1" $#; MEM_WARN_GB="$2"; shift ;;
    --mem-fail-gb) need_val "$1" $#; MEM_FAIL_GB="$2"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage_err "unknown argument '$1'" ;;
  esac
  shift
done

case "$OMLX_URL" in
  http://127.0.0.1:[0-9]*|http://localhost:[0-9]*|"http://[::1]:"[0-9]*) ;;
  *) usage_err "--omlx-url must be http://127.0.0.1:<port> (loopback only)" ;;
esac
for v in "$EMBED_MODEL" "$RERANK_MODEL"; do
  case "$v" in ''|*[!A-Za-z0-9._/-]*) usage_err "model ids may only contain A-Z a-z 0-9 . _ / -" ;; esac
done
for v in "$MEM_WARN_GB" "$MEM_FAIL_GB"; do
  case "$v" in ''|*[!0-9.]*|*.*.*|.) usage_err "memory thresholds must be numbers (GB)" ;; esac
done
[ -n "$REPORT_DIR" ] || usage_err "--report-dir is empty"
if [ -z "$MODELS_DIRS" ]; then
  MODELS_DIRS="$HOME/.omlx/models${NL}$HOME/Library/Application Support/oMLX/models${NL}$HOME/Library/Application Support/omlx/models${NL}$HOME/.cache/huggingface/hub${NL}$HOME/models${NL}"
fi
APPS="/Applications/oMLX.app${NL}$HOME/Applications/oMLX.app${NL}"
KEY_STATE=none; [ -n "$OMLX_KEY_FILE" ] && KEY_STATE=given      # only this word is ever shown, never the path or content

# ------------------------------------------------------------------ output (stdout + report file once it exists)
REPORT_FILE=""; N_WARN=0; N_FAIL=0
emit(){   # every line goes through here; WARN / FAIL lines are counted
  case "$1" in WARN\ *) N_WARN=$((N_WARN+1)) ;; FAIL\ *) N_FAIL=$((N_FAIL+1)) ;; esac
  printf '%s\n' "$1"
  if [ -n "$REPORT_FILE" ]; then printf '%s\n' "$1" >> "$REPORT_FILE"; fi
}

# ------------------------------------------------------------------ python detection
PY=""; PY_HOME=""
py_check='import sys, json, http.client, subprocess; sys.exit(0 if sys.version_info[:2] >= (3, 9) else 1)'
try_py(){   # $1 = interpreter; sets PY / PY_HOME when usable (plain, else with PYTHONHOME = <prefix>)
  [ -x "$1" ] || return 1
  if "$1" -I -c "$py_check" >/dev/null 2>&1; then PY="$1"; PY_HOME=""; return 0; fi
  h="$(dirname "$(dirname "$1")")"
  if env -u PYTHONPATH PYTHONHOME="$h" "$1" -s -c "$py_check" >/dev/null 2>&1; then PY="$1"; PY_HOME="$h"; return 0; fi
  return 1
}
bundled_candidates(){   # python3* interpreters inside oMLX.app bundles (one path per line)
  while IFS= read -r app; do
    [ -n "$app" ] && [ -d "$app/Contents" ] || continue
    printf '%s\n' "$app/Contents/Frameworks/Python.framework/Versions/3.11/bin/python3.11"
    find "$app/Contents" -maxdepth 7 -path '*/bin/python3*' \( -type f -o -type l \) 2>/dev/null | grep -E '/python3(\.[0-9]+)?$'
  done <<EOF
$APPS
EOF
}
clt_python_ok(){   # /usr/bin/python3 on macOS is a stub that pops an install dialog without the Command Line Tools
  [ "$(uname -s)" != Darwin ] && return 0
  xcode-select -p >/dev/null 2>&1
}
find_python(){
  if [ -n "${KBV_PYTHON:-}" ]; then try_py "$KBV_PYTHON"; return $?; fi      # explicit override (tests / owner)
  while IFS= read -r c; do
    [ -n "$c" ] || continue
    try_py "$c" && return 0
  done <<EOF
$(bundled_candidates)
EOF
  if [ -x /usr/bin/python3 ] && clt_python_ok && try_py /usr/bin/python3; then return 0; fi
  return 1
}
run_py(){
  if [ -n "$PY_HOME" ]; then env -u PYTHONPATH PYTHONHOME="$PY_HOME" "$PY" -s "$@"; else "$PY" -I "$@"; fi
}

# ------------------------------------------------------------------ helpers for steps 1 and 3
omlx_version(){   # CFBundleShortVersionString of the first oMLX.app found, else "unknown"
  while IFS= read -r app; do
    [ -n "$app" ] && [ -f "$app/Contents/Info.plist" ] || continue
    v=""
    [ -x /usr/libexec/PlistBuddy ] && v="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$app/Contents/Info.plist" 2>/dev/null)"
    [ -z "$v" ] && command -v defaults >/dev/null 2>&1 && v="$(defaults read "$app/Contents/Info" CFBundleShortVersionString 2>/dev/null)"
    printf '%s (%s)\n' "${v:-unknown}" "$app"; return 0
  done <<EOF
$APPS
EOF
  printf 'unknown (oMLX.app not found in /Applications or ~/Applications)\n'
}
find_model(){   # $1 = exact id, $2 = extended regex of acceptable names, $3 = regex to exclude -> first matching dir or empty
  base="$(basename "$1")"
  while IFS= read -r d; do
    [ -n "$d" ] && [ -d "$d" ] || continue
    hit="$(find "$d" -maxdepth 3 \( -type d -o -type l \) 2>/dev/null | grep -Fi -- "$base" | head -1)"
    [ -z "$hit" ] && hit="$(find "$d" -maxdepth 3 \( -type d -o -type l \) 2>/dev/null | grep -Ei -- "$2" | grep -Eiv -- "$3" | head -1)"
    if [ -n "$hit" ]; then printf '%s\n' "$hit"; return 0; fi
  done <<EOF
$MODELS_DIRS
EOF
  return 1
}
download_plan(){   # PRINT only - this script never downloads
  first_dir="$(printf '%s' "$MODELS_DIRS" | head -1)"
  emit "INFO download plan (NOT run; for the owner to review and run by hand; HF repo ids UNVERIFIED - check the model card / oMLX's own model manager first):"
  emit "INFO   huggingface-cli download mlx-community/$EMBED_MODEL --local-dir \"$first_dir/$EMBED_MODEL\""
  emit "INFO   huggingface-cli download mlx-community/$RERANK_MODEL --local-dir \"$first_dir/$RERANK_MODEL\""
  emit "INFO   alternatives: an MLX build of bge-m3 (embedding) / bge-reranker-v2-m3 (reranker); restart or reload oMLX afterwards (UNVERIFIED)"
}

# ================================================================== dry run: plan only
if [ "$DRY_RUN" = 1 ]; then
  emit "[verify-kb] $SCRIPT_VERSION  DRY-RUN: nothing is executed or created, no network"
  cands="$(bundled_candidates | while IFS= read -r c; do [ -x "$c" ] && printf '%s ' "$c"; done)"
  emit "PLAN step 0: python = oMLX bundled CPython (found: ${cands:-none}) else /usr/bin/python3 >= 3.9 (present: $([ -x /usr/bin/python3 ] && echo yes || echo no)); none -> exit 4"
  emit "PLAN step 1: oMLX version from oMLX.app Contents/Info.plist (PlistBuddy / defaults); GET $OMLX_URL/v1/models (key file: $KEY_STATE)"
  emit "PLAN step 2: POST /v1/embeddings (model $EMBED_MODEL, 2 synthetic sentences) and POST /v1/rerank (model $RERANK_MODEL, 2 synthetic passages); 404/405 => not exposed; oMLX 0.8.5 support UNVERIFIED"
  emit "PLAN step 3: look for embedding (Qwen3-Embedding-0.6B / bge-m3) and reranker (Qwen3-Reranker-0.6B / bge-reranker-v2-m3) model dirs under: $(printf '%s' "$MODELS_DIRS" | tr '\n' ';')"
  emit "PLAN step 4: memory: sysctl hw.memsize, vm_stat free+inactive, memory_pressure -Q, oMLX RSS (ps) before/after one warm embedding call; WARN < $MEM_WARN_GB GB, FAIL < $MEM_FAIL_GB GB (policy values)"
  emit "PLAN step 5: latency: 10 synthetic embedding calls (min/median/max ms) + 1 rerank call"
  emit "PLAN step 6: report $REPORT_DIR/verify_report_<UTC ts>_v1.txt (dir created 700; never overwrites; no secrets, no document text)"
  [ "$DOWNLOAD" = 1 ] && download_plan
  emit "DRY-RUN RESULT: OK - nothing was executed or created"
  exit 0
fi

# ================================================================== real run
find_python || { printf 'FAIL no usable python: neither oMLX bundled CPython nor /usr/bin/python3 >= 3.9 (set KBV_PYTHON=/path/to/python3 to override)\n' >&2; exit 4; }
[ -f "$HELPER" ] || { printf 'FAIL helper missing: %s\n' "$HELPER" >&2; exit 2; }
if [ -n "$OMLX_KEY_FILE" ] && [ ! -r "$OMLX_KEY_FILE" ]; then usage_err "--omlx-key-file is not readable"; fi

mkdir -p "$REPORT_DIR" && chmod 700 "$REPORT_DIR" || { printf 'FAIL cannot create the report dir %s\n' "$REPORT_DIR" >&2; exit 2; }
TS="$(date -u +%Y%m%dT%H%M%SZ)"
cand="$REPORT_DIR/verify_report_${TS}_v1.txt"; i=1
while ! ( set -C; : > "$cand" ) 2>/dev/null; do      # noclobber: never overwrite an existing report
  i=$((i+1)); cand="$REPORT_DIR/verify_report_${TS}_v1_$i.txt"
  [ "$i" -gt 50 ] && { printf 'FAIL cannot create a new report file in %s\n' "$REPORT_DIR" >&2; exit 2; }
done
REPORT_FILE="$cand"; chmod 600 "$REPORT_FILE"

emit "[verify-kb] $SCRIPT_VERSION  $(date -u +%Y-%m-%dT%H:%M:%SZ)  omlx=$OMLX_URL  embed=$EMBED_MODEL  rerank=$RERANK_MODEL  key file: $KEY_STATE"
emit "INFO python: $PY$([ -n "$PY_HOME" ] && printf ' (PYTHONHOME wrapper)') $(run_py -c 'import sys;print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null)"
emit "INFO step1: oMLX version $(omlx_version)"

# ---- steps 1, 2, 4, 5 (python helper; synthetic inputs; key read by python from the file, never shown)
set -- --omlx-url "$OMLX_URL" --embed-model "$EMBED_MODEL" --rerank-model "$RERANK_MODEL" --mem-warn-gb "$MEM_WARN_GB" --mem-fail-gb "$MEM_FAIL_GB"
[ -n "$OMLX_KEY_FILE" ] && set -- "$@" --omlx-key-file "$OMLX_KEY_FILE"
HOUT="$(run_py "$HELPER" "$@" 2>&1)"; HRC=$?
while IFS= read -r line; do
  case "$line" in SUMMARY*|'') ;; *) emit "$line" ;; esac
done <<EOF
$HOUT
EOF
printf '%s\n' "$HOUT" | grep -q '^SUMMARY ' || emit "FAIL helper ended without a summary (rc $HRC)"

# ---- step 3: model directories (name match only; never downloads)
hit="$(find_model "$EMBED_MODEL" 'qwen3-embedding-0\.6b|bge-m3' 'rerank')"
if [ -n "$hit" ]; then emit "OK step3: embedding model dir found: $hit"; else emit "WARN step3: no embedding model dir (Qwen3-Embedding-0.6B / bge-m3 MLX) under the models dirs"; fi
hit="$(find_model "$RERANK_MODEL" 'qwen3-reranker-0\.6b|bge-reranker-v2-m3' '^$')"
if [ -n "$hit" ]; then emit "OK step3: reranker model dir found: $hit"; else emit "WARN step3: no reranker model dir (Qwen3-Reranker-0.6B / bge-reranker-v2-m3 MLX) under the models dirs"; fi
emit "INFO step3: searched: $(printf '%s' "$MODELS_DIRS" | tr '\n' ';')"
[ "$DOWNLOAD" = 1 ] && download_plan

# ---- step 6: verdict (the report file already holds every line above)
if [ "$N_FAIL" -gt 0 ]; then RC=2; V=FAIL; elif [ "$N_WARN" -gt 0 ]; then RC=1; V=WARN; else RC=0; V=OK; fi
emit "RESULT: $V (fail=$N_FAIL warn=$N_WARN) - report $REPORT_FILE ; exit $RC"
exit "$RC"
