#!/usr/bin/env bash
# Build deploy-login-audit-v<VERSION>.tgz (top directory deploy-login-audit/, MANIFEST.sha256 inside).  Never overwrites an existing file.   usage: make-package.sh <out_dir>
# Single source: login_audit.py / session_alert_routes.py / the front-end block are copied from the repo tree at build time; zhtw_lib.sh and check_home_lang.py come from deploy/guardrails-package.
# No guardrails decision file (engine.py, rules*.py, ...) and no de_bridge.py / policy file is carried: the package is incremental.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"; OUT="${1:?out dir}"; V="$(cat "$HERE/VERSION")"
W="$(mktemp -d)"; P="$W/deploy-login-audit"; mkdir -p "$P/payload/sidecar" "$P/payload/de" "$P/payload/frontend" "$P/docs" "$P/e2e"
cp "$HERE/apply.sh" "$HERE/rollback-login-audit.sh.tpl" "$HERE/patch_app.py" "$HERE/fix_spool_purpose.py" "$HERE/compose.loginaudit.yml" "$HERE/check_login_audit.py" "$HERE/VERSION" "$P/"
cp "$REPO/deploy/guardrails-package/zhtw_lib.sh" "$REPO/deploy/guardrails-package/check_home_lang.py" "$P/"
cp "$REPO/deploy/access-control/sidecar/login_audit.py" "$P/payload/sidecar/"
cp "$REPO/services/digital-employee/app/api/session_alert_routes.py" "$P/payload/de/"
cp "$HERE/payload/frontend/session-notice.block.html" "$P/payload/frontend/"
cp "$HERE/e2e/"* "$P/e2e/"; cp -R "$HERE/docs/." "$P/docs/"
find "$P" -name __pycache__ -type d -prune -exec rm -rf {} +
( cd "$P" && { find . -type f ! -name MANIFEST.sha256 | sort | xargs sha256sum 2>/dev/null || find . -type f ! -name MANIFEST.sha256 | sort | xargs shasum -a 256; } > MANIFEST.sha256 )
mkdir -p "$OUT"; T="$OUT/deploy-login-audit-v$V.tgz"
[ -e "$T" ] && { echo "refusing to overwrite $T (bump VERSION)"; exit 1; }
tar czf "$T" -C "$W" deploy-login-audit
rm -rf "$W"; echo "$T"
