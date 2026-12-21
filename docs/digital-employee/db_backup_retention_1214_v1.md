# Digital MT — DB backup retention (retention-v2-1214, v1)

**Owner decision (家鑫, 2026-12-14):** how long database backups are kept is
**not hard-coded**; the site operator / administrator decides.
`DB_BACKUP_RETENTION_DAYS` (default **7**, whole days 1–365) is the starting
value; an administrator can override it at run time. We have no backup system
and do not add one: this change only **rotates** (deletes old) dumps that our
own deploy script already makes.

Code: `deploy/trial-full/rotate_db_backups_v1.sh` (host),
`services/digital-employee/app/maintenance/backup_retention.py` (store + CLI),
`app/api/retention_routes.py` (admin API), migration
`migrations/008_retention_override.sql`, hook in
`deploy/m3m4-package/deploy_all.sh` (shipped by `build_package.sh`).
Tests (synthetic files / data only): `tests/local-knowledge-1214/test_rotate_db_backups_v1.py`,
`tests/digital-employee/unit/test_backup_retention_1214.py`,
`tests/guardrails/test_retention_v2_flow_1214.py`.

## What backups exist, and who makes them

Checked by `grep -rn "pg_dump\|pg_dumpall\|pg_basebackup"` over `deploy/`,
`scripts/`, `services/` and the compose files (2026-12-14):

| Maker | File(s) | Contains | This setting |
|---|---|---|---|
| `deploy/m3m4-package/deploy_all.sh` step 2 (every M3/M4 deploy) | `$ASTAI_DIR/backups/pre-m3m4-<ts>/clinlims.dump` (pg_dump -Fc, 600) | the whole clinlims DB **incl. `agent_meta.messages`** = conversations, i.e. possibly licensed guideline / SNOMED CT text from before the content purge | **rotated** (deleted after N days) |
| same step | `…/pre-m3m4-<ts>/oe_audit.dump` | the oe_audit audit database | **never touched** |
| same step | `…/pre-m3m4-<ts>/compose*.yml, .env, nginx-full.conf, start.sh, de_bridge.py, de-service.tgz, acl.tgz, acl_audit_v1.jsonl, state.json` | configuration / code for the rollback | **never touched** |
| `deploy/access-control/scripts/audit_admin.sh backup` | `$ASTAI_DIR/backups/oe_audit-<ts>.dump[.enc]` | oe_audit | **never touched** |
| `deploy/trial-macmini/*`, `deploy/medgemma-switch-1214/*`, `deploy/guardrails-package/*`, branding / ACL packages | config-file copies only (no pg_dump) | — | not touched |
| `deploy/trial-macmini/start.sh` | *imports* a synthetic seed `db/clinlims.dump` (input, not a backup; not under `backups/`) | synthetic data | not touched |

No `.sql.gz` / `pg_dumpall` / `pg_basebackup` dumps are made by our code.

### Why the audit dumps are excluded

Audit records have a **6-year retention floor** (HIPAA §164.316(b)(2);
`AUDIT_RETENTION_MIN_YEARS = 6`, `audit_admin.sh retention` never deletes
< 6 years). A 7-day rotation of an audit dump would let a backup policy
undercut that floor, so the rotation matches `clinlims*` names only, also
inside `pre-m3m4-*` where the `oe_audit.dump` sits next to `clinlims.dump`.
Audit dumps are kept or removed by the audit procedure, not by this setting.

## What the setting changes

`rotate_db_backups_v1.sh` deletes **only** regular files named
`clinlims*.dump` / `clinlims*.dump.enc` directly in the backups dir or directly
in a `pre-*` sub-directory, whose modification time is more than N days ago.
Symlinks are never followed or deleted (a `pre-*` symlink or a `clinlims*`
symlink is refused and counted). It prints file names and counts only.

```
bash rotate_db_backups_v1.sh [--dir DIR] [--days N] [--dry-run] [--json]
```

| Exit | Meaning |
|---|---|
| 0 | ok (also: the backups dir does not exist → nothing to rotate) |
| 1 | at least one file could not be deleted |
| 2 | bad arguments, a days value that is not a whole number 1–365, unsafe dir (`/`, not a directory) |

Days (first that applies):

1. `--days N`;
2. the service's **effective** value through the optional hook
   `DE_RETENTION_CMD`, e.g.
   `DE_RETENTION_CMD='docker exec oe-full-digital-employee-api-1 python -m app.maintenance.backup_retention --get'`
   (any failure or a non-number → next source; a stderr line says so).
   `deploy_all.sh` sets this hook automatically with its `$DOCKER` / `$API_CT`;
3. `DB_BACKUP_RETENTION_DAYS` in the environment;
4. `DB_BACKUP_RETENTION_DAYS` in `$ASTAI_DIR/.env` — only that key is read
   (`grep`), the file is never sourced and nothing else of it is printed;
5. `7`.

Run automatically: at the end of every **successful** `deploy_all.sh` run
(step `rotate_backups` in the result JSON). A rotation failure is recorded as
`info` and never fails or rolls back the deployment; the backup just taken is
new and is never deleted by that run.

Periodic run (documentation only — nothing is installed by this change):

```
# Linux cron (crontab -e of the user that owns ~/astai-trial): daily 03:17
17 3 * * * ASTAI_DIR=$HOME/astai-trial DE_RETENTION_CMD='docker exec oe-full-digital-employee-api-1 python -m app.maintenance.backup_retention --get' bash $HOME/astai-trial/deploy-m3m4/rotate_db_backups_v1.sh >> $HOME/astai-trial/logs/rotate_db_backups.log 2>&1
```

macOS launchd (`~/Library/LaunchAgents/me.astai.rotate-db-backups.plist`, then
`launchctl load` it): `ProgramArguments` = `/bin/bash`,
`/Users/<user>/astai-trial/deploy-m3m4/rotate_db_backups_v1.sh`;
`EnvironmentVariables` = `ASTAI_DIR`, `PATH` incl.
`/Applications/OrbStack.app/Contents/MacOS/xbin` and `DE_RETENTION_CMD`;
`StartCalendarInterval` = `Hour 3, Minute 17`; `StandardOutPath` /
`StandardErrorPath` = `…/logs/rotate_db_backups.log`.

## How to view / change it

| Way | Command |
|---|---|
| API (administrators only, same check as `/admin/assistant/runtime`; others 403) | `GET /internal/v1/admin/retention` → effective guideline / SNOMED text days (read-only) and DB-backup days with `source` (`env` or `override`), range, `last_changed_by` / `_at`, notes |
| | `PUT /internal/v1/admin/retention/db-backup` with `{"days": 14}` — whole number 1–365; `true`, `7.5`, `"7"` → 422 |
| CLI in the container | `python -m app.maintenance.backup_retention --get [--json]` (prints just the number) |
| | `python -m app.maintenance.backup_retention --set 14 --by <operator-login>` |
| Environment | `DB_BACKUP_RETENTION_DAYS=14` in `.env` (passed to the DE api container by the compose files; read by the host script) |

Effective value = the override row (`agent_meta.retention_override`, key
`db_backup_retention_days`) when present and a whole number 1–365; otherwise
`DB_BACKUP_RETENTION_DAYS` / 7. An invalid row is ignored (and shown as
`override_valid: false`). Every change upserts the row and appends **one**
audit row `ADMIN_RETENTION_UPDATE` with `{"key", "old", "new"}` only (the
audit views apply the usual hide-model sanitisers). **Nothing is deleted by
the API / CLI:** lowering the value takes effect at the next rotation run.
Guideline and SNOMED CT text retention are licence-driven and therefore only
shown, not writable.

Migration `008_retention_override.sql` is applied by the
`digital-employee-migrate` service (all `migrations/*.sql`, sorted) during
`deploy_all.sh` (Mac profile) / `start.sh`; grants `SELECT, INSERT, UPDATE` to
`oe_agent_app` (no DELETE). Before it is applied, `GET` shows the env value with
`store_available: false`, `PUT` answers 503, `--get` exits 1 (the host script
then uses its own value).

Add to `.env.digital-employee.example` (not edited by this change — that file
could not be opened in the work session):

```
# retention v2 1214: clinlims pg_dump files made by deploy_all.sh are rotated after N days (host script; audit dumps never)
# DB_BACKUP_RETENTION_DAYS=7                 # 1-365; an administrator may override it (PUT /internal/v1/admin/retention/db-backup)
# DE_LOG_MAX_SIZE=10m                        # DE api container log rotation (json-file driver)
# DE_LOG_MAX_FILE=3
```

## Restore implications

`rollback-m3m4.sh --restore-db` restores `pre-m3m4-<ts>/clinlims.dump`. Once
that dump has been rotated away, the **database** restore of that deployment
is no longer possible (the rollback script now says so and ends "WITH
WARNINGS"); the **configuration** rollback (compose files, nginx, .env, DE
code, images) still works. Choose N at least as long as you would want to undo
a deployment including its data.

## Remaining copies outside this setting

* **WAL / replicas**: our stacks (`docker-compose.digital-employee.yml`,
  `deploy/trial-macmini/compose.mac.yml`, `deploy/trial-full/compose.full.yml`)
  run the stock OpenELIS PostgreSQL image with no `archive_mode` /
  `archive_command`, no `wal_level` change and no replica service (checked by
  grep). Nothing to configure. If an operator adds archiving, a replica or
  `pg_basebackup`, those copies are outside this setting.
* **Off-site / Time Machine / VM snapshots / copies made by hand**: outside
  this setting; Time Machine on the Mac mini backs up `~/astai-trial/backups`
  unless that path is excluded (未確認 whether it is).
* **PostgreSQL dead tuples** of purged rows until `VACUUM` (see v1).
* **Container logs**: the DE api service now has `json-file` rotation in all
  three compose files (`max-size ${DE_LOG_MAX_SIZE:-10m}`,
  `max-file ${DE_LOG_MAX_FILE:-3}`; other services unchanged). The DE logs carry
  no snippet / description text (see v2 "Logs").
* **Audit dumps**: by design kept (6-year floor).
