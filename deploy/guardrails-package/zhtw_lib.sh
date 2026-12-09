# zh-TW locale package (astai-zh-tw v3) coexistence helpers.  SOURCED by apply.sh and (from the backup dir) by rollback-guardrails.sh; also unit-tested on its own.
# bash 3.2 / BSD userland compatible (POSIX awk, grep -o / -F / -c, sed without GNU extensions, no associative arrays, no mapfile).  Reads files only (writes only the snapshot dir / temp files you name).
# The zh-TW package injects into fe-dist/index.html:   <!-- astai-zh-tw:begin -->...<!-- astai-zh-tw:end -->   (importmap)   and   <!-- astai-zh-tw-b:begin -->...<!-- astai-zh-tw-b:end -->   (locale restore)
# and adds assets/messages-zh_TW-<hash>.js.  The guardrails package must leave all of that byte-for-byte alone.
ZH_MA="astai-zh-tw"; ZH_MB="astai-zh-tw-b"
ZH_ERR=""; ZH_WARN=""; ZH_STATE="not-run"; ZH_MISSING=""
zh_sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
zh_tmp(){ mktemp "${TMPDIR:-/tmp}/gr-zh.XXXXXX"; }
zh_cnt(){ n="$(grep -c -F -- "$1" "$2" 2>/dev/null)"; echo "${n:-0}"; }
# lines OUTSIDE the two marker blocks (the protected lines are dropped).  $1 = index.html
zh_strip(){
  awk 'index($0,"<!-- astai-zh-tw:begin -->")||index($0,"<!-- astai-zh-tw-b:begin -->"){prot=1}
       !prot{print}
       index($0,"<!-- astai-zh-tw:end -->")||index($0,"<!-- astai-zh-tw-b:end -->"){prot=0}' "$1"
}
# literal (non-regex) replacement of every $1 by $2 on all lines outside the two marker blocks; whole file on stdout.  $3 = index.html
zh_subst(){
  ZO="$1" ZN="$2" awk 'BEGIN{o=ENVIRON["ZO"]; n=ENVIRON["ZN"]; lo=length(o)}
       index($0,"<!-- astai-zh-tw:begin -->")||index($0,"<!-- astai-zh-tw-b:begin -->"){prot=1}
       { if (prot || lo==0) print; else { s=$0; out=""; while ((i=index(s,o))>0) { out=out substr(s,1,i-1) n; s=substr(s,i+lo) } print out s } }
       index($0,"<!-- astai-zh-tw:end -->")||index($0,"<!-- astai-zh-tw-b:end -->"){prot=0}' "$3"
}
# one block (begin..end lines inclusive).  $1 marker name  $2 index.html
zh_block(){ awk -v b="<!-- $1:begin -->" -v e="<!-- $1:end -->" 'index($0,b){on=1} on{print} index($0,e){on=0}' "$2"; }
# importmap must precede the first <script type="module" and the first modulepreload (same rule as apply_zh_tw.sh).  0 = ok
zh_order_ok(){
  lm="$(grep -n 'type="importmap"' "$1" | head -n 1 | cut -d: -f1)"; ls_="$(grep -n '<script type="module"' "$1" | head -n 1 | cut -d: -f1)"; lp="$(grep -n 'rel="modulepreload"' "$1" | head -n 1 | cut -d: -f1)"
  [ -n "$lm" ] || return 1
  [ -z "$ls_" ] || [ "$lm" -lt "$ls_" ] || return 1
  [ -z "$lp" ] || [ "$lm" -lt "$lp" ] || return 1
  return 0
}
# $1 fe-dist.  0 = a zh-TW package is (at least partly) installed: a marker block or a messages-zh_TW-*.js chunk
zh_present(){
  grep -qF -e "<!-- $ZH_MA:begin -->" -e "<!-- $ZH_MB:begin -->" "$1/index.html" 2>/dev/null && return 0
  ls "$1"/assets/messages-zh_TW-*.js >/dev/null 2>&1 && return 0
  return 1
}
# $1 fe-dist  $2 snapshot dir (created).  Records: present flag, the two blocks' original text, begin/end counts, importmap-order state, sha256 of every messages-zh_TW-*.js.
zh_snapshot(){
  mkdir -p "$2" || return 1; rm -f "$2"/*; idx="$1/index.html"
  if ! zh_present "$1"; then echo 0 > "$2/present"; return 0; fi
  echo 1 > "$2/present"
  for pair in "a:$ZH_MA" "b:$ZH_MB"; do
    k="${pair%%:*}"; m="${pair#*:}"; nb="$(zh_cnt "<!-- $m:begin -->" "$idx")"; ne="$(zh_cnt "<!-- $m:end -->" "$idx")"; echo "$nb $ne" > "$2/$k.cnt"
    if [ "$nb" != 0 ]; then zh_block "$m" "$idx" > "$2/$k.blk"; : > "$2/$k.has"; fi
  done
  zh_order_ok "$idx" && echo ok > "$2/order" || echo bad > "$2/order"
  : > "$2/chunks.sha"
  for f in "$1"/assets/messages-zh_TW-*.js; do [ -f "$f" ] && printf '%s  %s\n' "$(zh_sha "$f")" "$(basename "$f")" >> "$2/chunks.sha"; done
  return 0
}
# names of messages-zh-*.js that the bundles import for "./zh.json" (core + widget).  $1 fe-dist  $2 optional payload assets dir (the files this package adds)
zh_bundle_names(){
  { zh_strip "$1/index.html" | grep -oE 'assets/[A-Za-z0-9_.-]+\.js' | sed 's|^assets/||'; [ -n "${2:-}" ] && [ -d "${2:-}" ] && ls "$2" | grep '\.js$'; } | sort -u | while read -r n; do
    f="$1/assets/$n"; [ -f "$f" ] && grep -o '"\./zh\.json":[^;]\{0,160\}' "$f" 2>/dev/null | grep -o 'messages-zh-[A-Za-z0-9_-]*\.js'
  done | sort -u
}
# Verify against a snapshot.  $1 fe-dist  $2 snapshot dir  $3 optional payload assets dir  (ZH_SKIP_KEYS=1: skip the importmap-key check, used after a rollback)
# return 1 = HARD failure (a block / chunk the snapshot recorded changed, duplicated or went missing, or the importmap order broke) -> the caller rolls back; ZH_ERR says why
# return 0 otherwise; ZH_STATE = not-present | preserved | preserved-warn ; importmap keys the new bundle needs but the importmap lacks -> ZH_WARN / ZH_MISSING (WARN only: zh-TW users fall back to zh-CN until apply_zh_tw.sh is re-run)
zh_verify(){
  ZH_ERR=""; ZH_WARN=""; ZH_MISSING=""; ZH_STATE="not-present"; idx="$1/index.html"
  [ "$(cat "$2/present" 2>/dev/null)" = 1 ] || return 0
  ZH_STATE=preserved; vt="$(zh_tmp)"
  for pair in "a:$ZH_MA" "b:$ZH_MB"; do
    k="${pair%%:*}"; m="${pair#*:}"; pre="$(cat "$2/$k.cnt" 2>/dev/null)"; nb="$(zh_cnt "<!-- $m:begin -->" "$idx")"; ne="$(zh_cnt "<!-- $m:end -->" "$idx")"
    [ "$pre" = "1 1" ] || [ "$pre" = "0 0" ] || ZH_WARN="$ZH_WARN block $m had begin/end count $pre before this run (not caused by this package); "
    [ "$nb $ne" = "$pre" ] || ZH_ERR="$ZH_ERR block $m begin/end count changed ($pre -> $nb $ne);"
    if [ -f "$2/$k.has" ]; then
      zh_block "$m" "$idx" > "$vt"
      cmp -s "$vt" "$2/$k.blk" || ZH_ERR="$ZH_ERR block $m text changed (not byte-identical to the pre-run original);"
    fi
  done
  rm -f "$vt"
  while read -r sh n; do
    [ -n "$n" ] || continue
    if [ ! -f "$1/assets/$n" ]; then ZH_ERR="$ZH_ERR chunk $n is gone;"
    elif [ "$(zh_sha "$1/assets/$n")" != "$sh" ]; then ZH_ERR="$ZH_ERR chunk $n sha256 changed;"; fi
  done < "$2/chunks.sha"
  if [ -f "$2/a.has" ] && [ "$(cat "$2/order" 2>/dev/null)" = ok ]; then zh_order_ok "$idx" || ZH_ERR="$ZH_ERR importmap is no longer before the first module script / modulepreload;"; fi
  [ -z "$ZH_ERR" ] || { ZH_STATE=damaged; return 1; }
  if [ -f "$2/a.has" ] && [ "${ZH_SKIP_KEYS:-0}" != 1 ]; then
    blk="$(zh_block "$ZH_MA" "$idx")"
    for n in $(zh_bundle_names "$1" "${3:-}"); do
      printf '%s\n' "$blk" | grep -qF "\"/assets/$n\":" || ZH_MISSING="$ZH_MISSING $n"
    done
    ZH_MISSING="${ZH_MISSING# }"
    [ -z "$ZH_MISSING" ] || { ZH_STATE=preserved-warn; ZH_WARN="${ZH_WARN}importmap has no key for: $ZH_MISSING (the new widget bundle imports it; zh-TW users fall back to zh-CN) - re-run apply_zh_tw.sh from the zh-TW package (idempotent);"; }
  fi
  return 0
}
# human readable description (preflight / DRY_RUN).  $1 fe-dist
zh_describe(){
  if ! zh_present "$1"; then echo "zh-TW locale package: not present (no astai-zh-tw block, no messages-zh_TW chunk) - nothing to preserve"; return; fi
  na="$(zh_cnt "<!-- $ZH_MA:begin -->" "$1/index.html")"; nb="$(zh_cnt "<!-- $ZH_MB:begin -->" "$1/index.html")"; nc="$(ls "$1"/assets/messages-zh_TW-*.js 2>/dev/null | wc -l | tr -d ' ')"
  echo "zh-TW locale package: PRESENT (importmap block x$na, locale block x$nb, messages-zh_TW chunk(s) x$nc) - left untouched; checked again after the widget step"
}
