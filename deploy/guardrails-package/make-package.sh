#!/usr/bin/env bash
# Build deploy-guardrails-v<VERSION>.tgz (+ deploy-guardrails.tgz alias if absent).  Never overwrites an existing file.
# usage: [FE_DIST=<vite build dir> FE_BASE_DIST=<currently deployed build dir>] make-package.sh <out_dir>
#   FE_DIST (+FE_BASE_DIST) add the widget front-end (weekly rating UI).  Without FE_DIST the package is server-side only and the build FAILS unless FE_OPTIONAL=1.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"; OUT="${1:?out dir}"; V="$(cat "$HERE/VERSION")"
W="$(mktemp -d)"; P="$W/deploy-guardrails"; mkdir -p "$P/payload/sidecar" "$P/payload/nginx" "$P/payload/digital-employee-app" "$P/payload/migrations" "$P/docs"
cp "$HERE/apply.sh" "$HERE/compose.guardrails.yml" "$HERE/compose.guardrails.box.yml" "$HERE/make-frontend-delta.py" "$HERE/check_widget_names.py" "$HERE/rollback-guardrails.sh.tpl" "$HERE/guard-admin.sh.tpl" "$HERE/VERSION" "$P/"
mkdir -p "$P/accounts"; cp "$HERE/accounts/"*.tpl "$P/accounts/"
cp -R "$HERE/docs/." "$P/docs/"
cp -R "$REPO/services/digital-employee/app" "$P/payload/digital-employee-app/app"
find "$P/payload" -name __pycache__ -type d -prune -exec rm -rf {} +; find "$P/payload" -name '*.pyc' -delete
cp "$REPO"/services/digital-employee/migrations/*.sql "$P/payload/migrations/"
cp "$REPO/deploy/trial-full/de_bridge.py" "$P/payload/de_bridge.py"
cp -R "$REPO/deploy/access-control/sidecar/." "$P/payload/sidecar/"
cp "$REPO/deploy/access-control/nginx/server.inc" "$REPO/deploy/access-control/nginx/auth_request.inc" "$P/payload/nginx/"
mkdir -p "$P/payload/frontend"
if [ -n "${FE_DIST:-}" ]; then
  python3 "$HERE/check_widget_names.py" "$FE_DIST" >/dev/null || { echo "FE_DIST contains a legacy assistant name or the removed header subtitle (run check_widget_names.py $FE_DIST)" >&2; exit 1; }
  python3 "$HERE/make-frontend-delta.py" "$FE_DIST" "${FE_BASE_DIST:?FE_BASE_DIST (build(s) currently deployed, colon separated) is required with FE_DIST}" "$W/fe" || { echo "front-end delta failed" >&2; exit 1; }
  cp -R "$W/fe/." "$P/payload/frontend/"
elif [ "${FE_OPTIONAL:-0}" = 1 ]; then : > "$P/payload/frontend/rename_map.tsv"; echo "WARN: package built WITHOUT the widget front-end" >&2
else echo "FE_DIST not set (use FE_OPTIONAL=1 for a server-side-only package)" >&2; exit 1; fi
( cd "$P" && find . -type f ! -name MANIFEST.sha256 | sort | xargs shasum -a 256 > MANIFEST.sha256 2>/dev/null || find . -type f ! -name MANIFEST.sha256 | sort | xargs sha256sum > MANIFEST.sha256 )
mkdir -p "$OUT"; T="$OUT/deploy-guardrails-v$V.tgz"
[ -e "$T" ] && { echo "refusing to overwrite $T (bump VERSION)"; exit 1; }
tar czf "$T" -C "$W" deploy-guardrails
[ -e "$OUT/deploy-guardrails.tgz" ] || cp "$T" "$OUT/deploy-guardrails.tgz"
rm -rf "$W"; echo "$T"
