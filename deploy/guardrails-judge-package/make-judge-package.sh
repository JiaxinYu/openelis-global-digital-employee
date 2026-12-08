#!/usr/bin/env bash
# Build deploy-guardrails-judge-v<VERSION>.tgz: a DELTA package (v1.5.1 -> v1.6.0).  Never overwrites an existing file.  One tarball, top directory deploy-guardrails-judge/.
# usage: [BASE_TGZ=<deploy-guardrails-v1.5.1.tgz>] make-judge-package.sh <out_dir>
# The delta = every file of services/digital-employee/app that differs from (or is absent in) the v1.5.1 package payload, plus compose.guardrails.yml.  The base tarball is checked against its known
# sha256 and the repo tree is checked to contain NO deletion relative to it (a delta can only add / replace).  BASE_v1.5.1.sha256 lists the sha256 the target must currently have.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"; OUT="${1:?out dir}"; V="$(cat "$HERE/../guardrails-package/VERSION")"
BASE_TGZ="${BASE_TGZ:-/workspace/trial-site-macmini/guardrails/deploy-guardrails-v1.5.1.tgz}"
BASE_TGZ_SHA="f04c1c8b8e2589ab045f7df08e5b10ee0384c4d8149b4f43d7446416192155fa"
sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d" " -f1; else shasum -a 256 "$1" | cut -d" " -f1; fi; }
[ -f "$BASE_TGZ" ] || { echo "base package $BASE_TGZ not found" >&2; exit 1; }
[ "$(sha "$BASE_TGZ")" = "$BASE_TGZ_SHA" ] || { echo "base package sha256 mismatch (expected $BASE_TGZ_SHA)" >&2; exit 1; }
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
mkdir -p "$W/base"; tar xzf "$BASE_TGZ" -C "$W/base"
BAPP="$W/base/deploy-guardrails/payload/digital-employee-app/app"; NAPP="$REPO/services/digital-employee/app"
P="$W/deploy-guardrails-judge"; mkdir -p "$P/payload/app" "$P/docs"
clean(){ ( cd "$1" && find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' | sed 's|^\./||' | LC_ALL=C sort ); }
clean "$BAPP" > "$W/base.list"; clean "$NAPP" > "$W/new.list"
if [ -n "$(LC_ALL=C comm -23 "$W/base.list" "$W/new.list")" ]; then echo "repo app DELETES files that v1.5.1 has - a delta package cannot delete: $(LC_ALL=C comm -23 "$W/base.list" "$W/new.list" | head -3)" >&2; exit 1; fi
: > "$P/FILES.list"; : > "$P/BASE_v1.5.1.sha256"; : > "$P/NEW_v$V.sha256"
while IFS= read -r f; do
  if [ -f "$BAPP/$f" ]; then
    [ "$(sha "$BAPP/$f")" = "$(sha "$NAPP/$f")" ] && continue
    printf 'R app/%s\n' "$f" >> "$P/FILES.list"; printf '%s  app/%s\n' "$(sha "$BAPP/$f")" "$f" >> "$P/BASE_v1.5.1.sha256"
  else
    printf 'A app/%s\n' "$f" >> "$P/FILES.list"
  fi
  mkdir -p "$P/payload/app/$(dirname "$f")"; cp "$NAPP/$f" "$P/payload/app/$f"; printf '%s  app/%s\n' "$(sha "$NAPP/$f")" "$f" >> "$P/NEW_v$V.sha256"
done < "$W/new.list"
# compose.guardrails.yml (T-level file; single source = guardrails-package)
cp "$HERE/../guardrails-package/compose.guardrails.yml" "$P/compose.guardrails.yml"
printf 'R compose.guardrails.yml\n' >> "$P/FILES.list"
printf '%s  compose.guardrails.yml\n' "$(sha "$W/base/deploy-guardrails/compose.guardrails.yml")" >> "$P/BASE_v1.5.1.sha256"
printf '%s  compose.guardrails.yml\n' "$(sha "$P/compose.guardrails.yml")" >> "$P/NEW_v$V.sha256"
cp "$HERE/apply.sh" "$HERE/rollback-judge.sh.tpl" "$HERE/judge-switch.sh.tpl" "$P/"; cp "$HERE/docs/"* "$P/docs/"; printf '%s\n' "$V" > "$P/VERSION"; printf '1.5.1\n' > "$P/BASE_VERSION"
# MANIFEST: human-readable list of what is replaced / added (R = replace file that must equal v1.5.1, A = add new file); MANIFEST.sha256: integrity of every file of this package
{ echo "deploy-guardrails-judge v$V  (delta on top of guardrails v1.5.1; base package sha256 $BASE_TGZ_SHA)"; echo "R = replaces a v1.5.1 file (target sha256 must equal BASE_v1.5.1.sha256), A = adds a new file"; cat "$P/FILES.list"; } > "$P/MANIFEST"
( cd "$P" && find . -type f ! -name MANIFEST.sha256 | LC_ALL=C sort | while IFS= read -r f; do printf '%s  %s\n' "$(sha "$f")" "$f"; done > MANIFEST.sha256 )
mkdir -p "$OUT"; T="$OUT/deploy-guardrails-judge-v$V.tgz"
[ -e "$T" ] && { echo "refusing to overwrite $T (bump VERSION)" >&2; exit 1; }
tar czf "$T" -C "$W" deploy-guardrails-judge
echo "$T"
