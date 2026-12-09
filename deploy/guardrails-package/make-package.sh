#!/usr/bin/env bash
# Build the FULL package deploy-guardrails-v<VERSION>.tgz (top directory deploy-guardrails/).  Never overwrites an existing file.
# usage: [FE_PAYLOAD_FROM=<deploy-guardrails-v1.5.1.tgz> | FE_DIST=<vite build dir> FE_BASE_DIST=<currently deployed build dir>] make-package.sh <out_dir>
#   FE_PAYLOAD_FROM (v1.6.1): reuse the widget front-end of the already verified v1.5.1 package: the tgz is checked against its known sha256, then its payload/frontend directory is copied as is (no FE_DIST needed).
#   FE_DIST (+FE_BASE_DIST) build the widget delta from a vite build instead.  With neither the package is server-side only and the build FAILS unless FE_OPTIONAL=1.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"; OUT="${1:?out dir}"; V="$(cat "$HERE/VERSION")"
W="$(mktemp -d)"; P="$W/deploy-guardrails"; mkdir -p "$P/payload/sidecar" "$P/payload/nginx" "$P/payload/digital-employee-app" "$P/payload/migrations" "$P/docs"
FE_BASE_SHA="f04c1c8b8e2589ab045f7df08e5b10ee0384c4d8149b4f43d7446416192155fa"     # deploy-guardrails-v1.5.1.tgz (live-tested widget)
sha(){ if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d" " -f1; else shasum -a 256 "$1" | cut -d" " -f1; fi; }
cp "$HERE/apply.sh" "$HERE/compose.guardrails.yml" "$HERE/compose.guardrails.box.yml" "$HERE/make-frontend-delta.py" "$HERE/check_widget_names.py" "$HERE/check_home_lang.py" "$HERE/rollback-guardrails.sh.tpl" "$HERE/guard-admin.sh.tpl" "$HERE/judge-switch.sh.tpl" "$HERE/zhtw_lib.sh" "$HERE/VERSION" "$P/"
mkdir -p "$P/accounts"; cp "$HERE/accounts/"*.tpl "$P/accounts/"
cp -R "$HERE/docs/." "$P/docs/"
cp -R "$REPO/services/digital-employee/app" "$P/payload/digital-employee-app/app"
find "$P/payload" -name __pycache__ -type d -prune -exec rm -rf {} +; find "$P/payload" -name '*.pyc' -delete
cp "$REPO"/services/digital-employee/migrations/*.sql "$P/payload/migrations/"
cp "$REPO/deploy/trial-full/de_bridge.py" "$P/payload/de_bridge.py"
cp -R "$REPO/deploy/access-control/sidecar/." "$P/payload/sidecar/"
find "$P/payload/sidecar" -name __pycache__ -type d -prune -exec rm -rf {} +
cp "$REPO/deploy/access-control/nginx/server.inc" "$REPO/deploy/access-control/nginx/auth_request.inc" "$P/payload/nginx/"
mkdir -p "$P/payload/frontend"
if [ -n "${FE_PAYLOAD_FROM:-}" ]; then
  [ -f "$FE_PAYLOAD_FROM" ] || { echo "FE_PAYLOAD_FROM $FE_PAYLOAD_FROM not found" >&2; exit 1; }
  [ "$(sha "$FE_PAYLOAD_FROM")" = "$FE_BASE_SHA" ] || { echo "FE_PAYLOAD_FROM sha256 mismatch (expected $FE_BASE_SHA)" >&2; exit 1; }
  mkdir -p "$W/fe151"; tar xzf "$FE_PAYLOAD_FROM" -C "$W/fe151" deploy-guardrails/payload/frontend
  [ -s "$W/fe151/deploy-guardrails/payload/frontend/rename_map.tsv" ] || { echo "v1.5.1 package carries no widget front-end" >&2; exit 1; }
  rm -rf "$P/payload/frontend"; cp -R "$W/fe151/deploy-guardrails/payload/frontend" "$P/payload/frontend"
  python3 "$HERE/check_widget_names.py" "$P/payload/frontend/files" >/dev/null || { echo "reused widget payload fails check_widget_names.py" >&2; exit 1; }
elif [ -n "${FE_DIST:-}" ]; then
  python3 "$HERE/check_widget_names.py" "$FE_DIST" >/dev/null || { echo "FE_DIST contains a legacy assistant name or the removed header subtitle (run check_widget_names.py $FE_DIST)" >&2; exit 1; }
  python3 "$HERE/make-frontend-delta.py" "$FE_DIST" "${FE_BASE_DIST:?FE_BASE_DIST (build(s) currently deployed, colon separated) is required with FE_DIST}" "$W/fe" || { echo "front-end delta failed" >&2; exit 1; }
  cp -R "$W/fe/." "$P/payload/frontend/"
elif [ "${FE_OPTIONAL:-0}" = 1 ]; then : > "$P/payload/frontend/rename_map.tsv"; echo "WARN: package built WITHOUT the widget front-end" >&2
else echo "FE_DIST not set (use FE_OPTIONAL=1 for a server-side-only package)" >&2; exit 1; fi
( cd "$P" && find . -type f ! -name MANIFEST.sha256 | sort | xargs shasum -a 256 > MANIFEST.sha256 2>/dev/null || find . -type f ! -name MANIFEST.sha256 | sort | xargs sha256sum > MANIFEST.sha256 )
mkdir -p "$OUT"; T="$OUT/deploy-guardrails-v$V.tgz"
[ -e "$T" ] && { echo "refusing to overwrite $T (bump VERSION)"; exit 1; }
tar czf "$T" -C "$W" deploy-guardrails
rm -rf "$W"; echo "$T"
