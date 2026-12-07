"""Idempotent PostgreSQL migration runner for OpenELIS Digital Employee.

Usage (ADMIN_DATABASE_URL must be a superuser / CREATEROLE account such as the
database superuser `admin`; the regular `clinlims` app account cannot CREATE ROLE):
    ADMIN_DATABASE_URL=postgresql://admin:<ADMIN_PASSWORD>@db.openelis.org:5432/clinlims \
    OE_AGENT_RO_PASSWORD=strong_ro_pass \
    OE_AGENT_APP_PASSWORD=strong_app_pass \
    python -m app.db.migrate
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def run_migrations(
    admin_db_url: str,
    ro_password: str | None = None,
    app_password: str | None = None,
) -> None:
    if not admin_db_url:
        raise ValueError("ADMIN_DATABASE_URL (or DATABASE_URL) is required to run migrations.")

    # Strip SQLAlchemy driver suffix if present
    conninfo = admin_db_url.replace("postgresql+psycopg://", "postgresql://")

    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not sql_files:
        raise FileNotFoundError(f"No .sql migration files found in {MIGRATIONS_DIR}")

    with psycopg.connect(conninfo, autocommit=True) as conn:
        with conn.cursor() as cur:
            for sql_file in sql_files:
                logger.info("Applying migration %s", sql_file.name)
                sql_text = sql_file.read_text(encoding="utf-8")
                cur.execute(sql_text)

            if ro_password:
                cur.execute(
                    sql.SQL("ALTER ROLE oe_agent_ro WITH PASSWORD {}").format(
                        sql.Literal(ro_password)
                    )
                )
            if app_password:
                cur.execute(
                    sql.SQL("ALTER ROLE oe_agent_app WITH PASSWORD {}").format(
                        sql.Literal(app_password)
                    )
                )

    logger.info("Applied %d migration(s) successfully.", len(sql_files))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    admin_url = os.environ.get("ADMIN_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not admin_url:
        print("ERROR: Set ADMIN_DATABASE_URL or DATABASE_URL before running migrations.", file=sys.stderr)
        return 1

    ro_pw = os.environ.get("OE_AGENT_RO_PASSWORD")
    app_pw = os.environ.get("OE_AGENT_APP_PASSWORD")
    run_migrations(admin_url, ro_password=ro_pw, app_password=app_pw)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
