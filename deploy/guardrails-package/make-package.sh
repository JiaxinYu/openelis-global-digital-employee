#!/usr/bin/env bash
# Build deploy-guardrails-v<VERSION>.tgz (+ deploy-guardrails.tgz alias if absent).  Never overwrites an existing file.
# usage: make-package.sh <out_dir>
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"; OUT="${1:?out dir}"; V="$(cat "$HERE/VERSION")"
W="$(mktemp -d)"; P="$W/deploy-guardrails"; mkdir -p "$P/payload/sidecar" "$P/payload/nginx" "$P/payload/digital-employee-app" "$P/payload/migrations" "$P/docs"
cp "$HERE/apply.sh" "$HERE/compose.guardrails.yml" "$HERE/rollback-guardrails.sh.tpl" "$HERE/VERSION" "$P/"
cp -R "$HERE/docs/." "$P/docs/"
cp -R "$REPO/services/digital-employee/app" "$P/payload/digital-employee-app/app"
find "$P/payload" -name __pycache__ -type d -prune -exec rm -rf {} +; find "$P/payload" -name '*.pyc' -delete
cp "$REPO"/services/digital-employee/migrations/*.sql "$P/payload/migrations/"
cp "$REPO/deploy/trial-full/de_bridge.py" "$P/payload/de_bridge.py"
cp -R "$REPO/deploy/access-control/sidecar/." "$P/payload/sidecar/"
cp "$REPO/deploy/access-control/nginx/server.inc" "$REPO/deploy/access-control/nginx/auth_request.inc" "$P/payload/nginx/"
( cd "$P" && find . -type f ! -name MANIFEST.sha256 | sort | xargs shasum -a 256 > MANIFEST.sha256 2>/dev/null || find . -type f ! -name MANIFEST.sha256 | sort | xargs sha256sum > MANIFEST.sha256 )
mkdir -p "$OUT"; T="$OUT/deploy-guardrails-v$V.tgz"
[ -e "$T" ] && { echo "refusing to overwrite $T (bump VERSION)"; exit 1; }
tar czf "$T" -C "$W" deploy-guardrails
[ -e "$OUT/deploy-guardrails.tgz" ] || cp "$T" "$OUT/deploy-guardrails.tgz"
rm -rf "$W"; echo "$T"
