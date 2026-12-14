"""retention v2 1214: DB backup retention is decided by the site administrator (owner decision 2026-12-14), not hard-coded.

The service does NOT make or delete backups.  It only stores the administrator's choice; the host script deploy/trial-full/rotate_db_backups_v1.sh
reads it (optionally through ``docker exec <api container> python -m app.maintenance.backup_retention --get``) and rotates the clinlims pg_dump files
made by deploy/m3m4-package/deploy_all.sh.  The oe_audit dumps are never rotated by this setting (6-year audit floor).
Operator doc: docs/digital-employee/db_backup_retention_1214_v1.md.

  effective value = agent_meta.retention_override row 'db_backup_retention_days' (when present and a whole number 1-365)
                    else DB_BACKUP_RETENTION_DAYS (settings, default 7).
  Only 'db_backup_retention_days' is writable.  The guideline / SNOMED CT content retention periods are shown read-only: they follow the licences
  (LOCAL_KB_CONTENT_RETENTION_DAYS / SNOMED_CONTENT_RETENTION_DAYS, set by the deployment).
  Every change = upsert of the override row + ONE appended audit row ADMIN_RETENTION_UPDATE (input_summary: key / old / new only) in the same commit.
  Lowering the value deletes nothing here: the next rotation run on the host applies it.

CLI (operators; prints numbers only, never other settings):
  python -m app.maintenance.backup_retention --get [--json]          the effective number of days (just the integer, for the host script)
  python -m app.maintenance.backup_retention --set N --by NAME [--json]
  exit 0 ok / 2 bad arguments / 1 error (configuration, database)
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import RetentionOverride

logger = logging.getLogger(__name__)

KEY = "db_backup_retention_days"
ENV_NAME = "DB_BACKUP_RETENTION_DAYS"
WRITABLE_KEYS = (KEY,)
MIN_DAYS, MAX_DAYS = 1, 365
DEFAULT_DAYS = 7
ACTION_TYPE = "ADMIN_RETENTION_UPDATE"
VIEW_ACTION_TYPE = "ADMIN_RETENTION_VIEW"
TOOL_NAME = "retention_admin"
MAX_ACTOR_CHARS = 128
_ACTOR_OK = re.compile(r"^[A-Za-z0-9_.@\-]{1,128}$")

NOTES = (
    "DB backup rotation runs on the host (deploy/trial-full/rotate_db_backups_v1.sh after each successful deploy_all.sh, or from cron / launchd); "
    "this service only stores the number of days.",
    "Lowering the value deletes nothing now: the next rotation run applies it.",
    "Only clinlims dumps are rotated.  oe_audit dumps are never rotated by this setting (audit records: 6-year retention floor).",
    "After a clinlims dump has expired, 'rollback-m3m4.sh --restore-db' for that deployment is no longer possible (the configuration rollback still works).",
    "Guideline and SNOMED CT text retention follow the licences and are set by the deployment (read-only here).",
)


class RetentionStoreError(Exception):
    """The override table cannot be read / written (message: a fixed word, never SQL or values)."""


def valid_days(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and MIN_DAYS <= v <= MAX_DAYS


def parse_days(v: Any) -> int:
    """Strict whole number 1-365: an int (not bool) or a string of ASCII digits.  Anything else -> ValueError (never silently another period)."""
    if isinstance(v, bool) or isinstance(v, float):
        raise ValueError("must be a whole number")
    if isinstance(v, str):
        s = v.strip()
        if not s or not s.isascii() or not s.isdigit():
            raise ValueError("must be a whole number")
        v = int(s)
    if not valid_days(v):
        raise ValueError(f"must be between {MIN_DAYS} and {MAX_DAYS}")
    return v


def env_days(settings: Any) -> int:
    d = getattr(settings, "db_backup_retention_days", DEFAULT_DAYS)
    return d if valid_days(d) else DEFAULT_DAYS


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def read_override(db: Session, key: str = KEY) -> Optional[RetentionOverride]:
    """The override row or None.  Raises RetentionStoreError when the table cannot be read (e.g. migration 008 not applied)."""
    try:
        return db.get(RetentionOverride, key)
    except SQLAlchemyError as exc:
        db.rollback()
        raise RetentionStoreError(type(exc).__name__) from None


def effective(db: Session, settings: Any, key: str = KEY, strict: bool = False) -> Dict[str, Any]:
    """{"key", "days", "source": "override"|"env", "env_days", "override_value", "override_valid", "last_changed_by", "last_changed_at",
    "store_available"}.  An override row that is not a whole number 1-365 is ignored (source "env", override_valid False).  strict=True: a store
    that cannot be read raises RetentionStoreError (the CLI); otherwise the env value is used and store_available is False (the admin view)."""
    if key not in WRITABLE_KEYS:
        raise ValueError("unknown retention key")
    base = env_days(settings)
    out: Dict[str, Any] = {"key": key, "days": base, "source": "env", "env_days": base, "override_value": None, "override_valid": None,
                           "last_changed_by": None, "last_changed_at": None, "store_available": True}
    try:
        row = read_override(db, key)
    except RetentionStoreError:
        if strict:
            raise
        out["store_available"] = False
        return out
    if row is not None:
        ok = valid_days(row.value)
        out["override_value"] = row.value if isinstance(row.value, int) and not isinstance(row.value, bool) else None
        out["override_valid"] = ok
        out["last_changed_by"] = row.updated_by or None
        ts = _aware(row.updated_at)
        out["last_changed_at"] = ts.isoformat() if ts else None
        if ok:
            out["days"], out["source"] = row.value, "override"
    return out


def set_override(db: Session, settings: Any, days: Any, *, actor_user_id: str, actor_login: str, actor_roles: Sequence[str] = (),
                 client_ip: Optional[str] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Validate, upsert the override row and append ONE audit row (same commit).  Returns {"key", "old", "new", "changed"}.
    ValueError for a bad value; RetentionStoreError when the store cannot be written."""
    new = parse_days(days)
    now = _aware(now) or datetime.now(timezone.utc)
    old = effective(db, settings, KEY, strict=True)["days"]
    from app.audit.service import record_audit_log
    for attempt in (1, 2):                                       # insert race with another administrator: the second attempt updates the new row
        try:
            row = db.get(RetentionOverride, KEY)
            if row is None:
                db.add(RetentionOverride(key=KEY, value=new, updated_by=actor_login[:MAX_ACTOR_CHARS], updated_at=now))
            else:
                row.value, row.updated_by, row.updated_at = new, actor_login[:MAX_ACTOR_CHARS], now
            db.flush()
            record_audit_log(db, user_id=actor_user_id, login_name=actor_login, user_roles=list(actor_roles), action_type=ACTION_TYPE, tier=0,
                             tool_name=TOOL_NAME, input_summary={"key": KEY, "old": old, "new": new}, outcome="SUCCESS", client_ip=client_ip,
                             commit=False)
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if attempt == 2:
                raise RetentionStoreError("IntegrityError") from None
        except SQLAlchemyError as exc:
            db.rollback()
            raise RetentionStoreError(type(exc).__name__) from None
    logger.info("DB backup retention changed: old=%d new=%d", old, new)
    return {"key": KEY, "old": old, "new": new, "changed": old != new}


def retention_view(db: Session, settings: Any) -> Dict[str, Any]:
    """The administrator view (GET /internal/v1/admin/retention): numbers, sources, ranges, who / when - no other settings, no content."""
    eff = effective(db, settings, KEY, strict=False)
    from app.maintenance import kb_retention as kr

    def ro(attr: str, env: str, default: int) -> Dict[str, Any]:
        v = getattr(settings, attr, default)
        return {"days": v, "source": "env", "env": env, "min": kr.MIN_DAYS, "max": kr.MAX_DAYS, "writable": False}
    return {
        "guideline_text": ro("local_kb_content_retention_days", "LOCAL_KB_CONTENT_RETENTION_DAYS", kr.DEFAULT_DAYS),
        "snomed_text": ro("snomed_content_retention_days", "SNOMED_CONTENT_RETENTION_DAYS", kr.SNOMED_DEFAULT_DAYS),
        "db_backup": {"days": eff["days"], "source": eff["source"], "env": ENV_NAME, "env_days": eff["env_days"], "min": MIN_DAYS, "max": MAX_DAYS,
                      "writable": True, "override_valid": eff["override_valid"], "last_changed_by": eff["last_changed_by"],
                      "last_changed_at": eff["last_changed_at"], "store_available": eff["store_available"]},
        "purge_enabled": getattr(settings, "local_kb_purge_enabled", True) is not False,
        "purge_interval_minutes": getattr(settings, "local_kb_purge_interval_minutes", 60),
        "notes": list(NOTES),
    }


# ====================================================================================================================== CLI
def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.maintenance.backup_retention",
                                description="Show or set the DB backup retention (days) used by the host backup rotation.  Prints numbers only.")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--get", action="store_true", help="print the effective number of days")
    g.add_argument("--set", dest="set_days", metavar="N", default=None, help=f"set the administrator override ({MIN_DAYS}-{MAX_DAYS})")
    p.add_argument("--by", default=None, help="operator name recorded with --set (letters, digits, . _ - @; required with --set)")
    p.add_argument("--json", action="store_true", help="print JSON")
    return p


def main(argv: Optional[Sequence[str]] = None, settings: Any = None) -> int:
    try:
        args = _parser().parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    new_days: Optional[int] = None
    if args.set_days is not None:
        try:
            new_days = parse_days(args.set_days)
        except ValueError:
            print(f"backup-retention: --set must be a whole number between {MIN_DAYS} and {MAX_DAYS}", file=sys.stderr)
            return 2
        by = (args.by or "").strip()
        if not _ACTOR_OK.match(by):
            print("backup-retention: --by NAME is required with --set (letters, digits, . _ - @; at most 128)", file=sys.stderr)
            return 2
    elif args.by is not None:
        print("backup-retention: --by is only used with --set", file=sys.stderr)
        return 2
    if settings is None:
        try:
            from app.core.config import Settings
            settings = Settings()
        except Exception as exc:  # noqa: BLE001 - field names only, never values
            errs = getattr(exc, "errors", None)
            where = ", ".join(".".join(str(x) for x in e.get("loc", ())) for e in errs()) if callable(errs) else type(exc).__name__
            print(f"backup-retention: configuration error ({where})", file=sys.stderr)
            return 1
    db_manager = None
    db = None
    try:
        from app.db.session import DatabaseManager
        db_manager = DatabaseManager(settings)
        db = db_manager.create_session()
        if new_days is None:
            eff = effective(db, settings, KEY, strict=True)
            if args.json:
                print(json.dumps({"key": KEY, "days": eff["days"], "source": eff["source"]}, sort_keys=True))
            else:
                print(eff["days"])
            return 0
        by = args.by.strip()
        res = set_override(db, settings, new_days, actor_user_id=("operator:" + by)[:64], actor_login=by, actor_roles=["host-operator"])
    except (RetentionStoreError, SQLAlchemyError) as exc:
        print(f"backup-retention: error ({exc if isinstance(exc, RetentionStoreError) else type(exc).__name__})", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"backup-retention: error ({type(exc).__name__})", file=sys.stderr)
        return 1
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:  # noqa: BLE001
                pass
        if db_manager is not None:
            try:
                db_manager.dispose()
            except Exception:  # noqa: BLE001
                pass
    if args.json:
        print(json.dumps(res, sort_keys=True))
    else:
        print(f"backup-retention: {res['key']} {res['old']} -> {res['new']} (applies at the next rotation run on the host; nothing was deleted now)")
    return 0


if __name__ == "__main__":                                     # pragma: no cover
    logging.basicConfig(level=logging.WARNING)
    sys.exit(main())
