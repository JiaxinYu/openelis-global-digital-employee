#!/usr/bin/env bash
# Build deploy-m3m4-<version>.tgz from the repo (run from anywhere).  Output: $OUT_DIR (default /workspace/trial-site-macmini/isolation/m3m4).
# Never overwrites an existing versioned file; deploy-m3m4.tgz is a symlink to the newest one.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
VER="${PKG_VERSION:?set PKG_VERSION, e.g. v1}"
OUT_DIR="${OUT_DIR:-/workspace/trial-site-macmini/isolation/m3m4}"
SHA="$(git -C "$REPO" rev-parse --short HEAD)"
NAME="deploy-m3m4"; STAGE="$(mktemp -d)"; P="$STAGE/$NAME"; PAY="$P/payload"
OUT="$OUT_DIR/$NAME-$VER.tgz"
[ -e "$OUT" ] && { echo "refusing to overwrite $OUT (bump PKG_VERSION)"; exit 1; }
mkdir -p "$PAY/de-service" "$PAY/acl/sidecar" "$PAY/acl/nginx" "$PAY/acl/scripts" "$PAY/sql"
D="$REPO/services/digital-employee"; A="$REPO/deploy/access-control"
cp -R "$D/app" "$D/migrations" "$PAY/de-service/"; cp "$D/requirements.txt" "$D/Dockerfile" "$D/entrypoint.sh" "$PAY/de-service/"
cp "$REPO/deploy/trial-full/de_bridge.py" "$PAY/de_bridge.py"
cp -R "$A/sidecar/." "$PAY/acl/sidecar/"
cp "$A/nginx/server.inc" "$A/nginx/auth_request.inc" "$A/nginx/de_identity.inc" "$PAY/acl/nginx/"
cp "$A/scripts/patch_nginx.py" "$A/scripts/audit_admin.sh" "$A/scripts/disable_user.sh" "$A/scripts/enable_user.sh" "$A/scripts/verify_audit.py" "$PAY/acl/scripts/"
cp "$A/compose/compose.m3m4.yml" "$A/compose/compose.m3m4.box.yml" "$PAY/"
cp "$A/sql/m4_00_roles_db.sql.tpl" "$A/sql/m4_10_schema.sql" "$PAY/sql/"
cp "$REPO/deploy/m3m4-package/verify_mac.py" "$PAY/verify_mac.py"
cp "$REPO/deploy/m3m4-package/deploy_all.sh" "$REPO/deploy/m3m4-package/rollback_m3m4.sh.tpl" "$REPO/deploy/m3m4-package/README_zh.md" "$P/"
cp "$REPO/deploy/trial-full/rotate_db_backups_v1.sh" "$P/"          # retention v2 1214: run (non-fatally) by deploy_all.sh after a successful deploy
find "$P" -name '__pycache__' -prune -exec rm -rf {} + ; find "$P" -name '*.pyc' -delete
chmod +x "$P/deploy_all.sh" "$P/rotate_db_backups_v1.sh" "$PAY/acl/scripts/"*.sh "$PAY/acl/scripts/"*.py "$PAY/verify_mac.py" 2>/dev/null || true
echo "$NAME-$VER (git $SHA, built $(date -u +%Y-%m-%dT%H:%M:%SZ))" > "$P/VERSION"
( cd "$P" && find deploy_all.sh rollback_m3m4.sh.tpl README_zh.md rotate_db_backups_v1.sh payload -type f | sort | xargs sha256sum > MANIFEST.sha256 )
mkdir -p "$OUT_DIR"
tar czf "$OUT" -C "$STAGE" "$NAME"; chmod 644 "$OUT"
ln -sfn "$(basename "$OUT")" "$OUT_DIR/$NAME.tgz"
rm -rf "$STAGE"
echo "$OUT"; sha256sum "$OUT"
