#!/bin/sh
set -eu

if [ "${AUTO_RUN_MIGRATIONS:-false}" = "true" ] && [ -n "${ADMIN_DATABASE_URL:-}" ]; then
  echo "[digital-employee] Running idempotent agent_meta migration..."
  python -m app.db.migrate
fi

exec "$@"
