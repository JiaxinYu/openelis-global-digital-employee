#!/usr/bin/env bash
# rotate_db_backups_v1.sh — retention v2 1214: delete clinlims pg_dump files older than N days.  ROTATION ONLY (it makes no backup).
#
#   bash rotate_db_backups_v1.sh [--dir DIR] [--days N] [--dry-run] [--json]
#
# What it deletes: ONLY regular files named clinlims*.dump or clinlims*.dump.enc directly inside DIR or directly inside DIR/pre-*/ (the
#   deploy_all.sh backups: DIR/pre-m3m4-<ts>/clinlims.dump), whose modification time is more than N days ago.
# Never touched: oe_audit* dumps (audit records: 6-year retention floor; also the oe_audit.dump inside pre-m3m4-*), configuration backups
#   (compose*.yml, .env, nginx-full.conf, de-service.tgz, acl.tgz, state.json ...), rollback scripts, images, anything outside DIR.
#   Symlinks are never followed or deleted: a pre-* entry that is a symlink is refused (counted), a clinlims* symlink is refused (counted).
# Days (first that applies): --days N  >  the service's effective value (administrator override) via the optional hook DE_RETENTION_CMD
#   (e.g. DE_RETENTION_CMD='docker exec oe-full-digital-employee-api-1 python -m app.maintenance.backup_retention --get'; any failure or a non-number
#   -> next source)  >  DB_BACKUP_RETENTION_DAYS in the environment  >  DB_BACKUP_RETENTION_DAYS in $ASTAI_DIR/.env (only that key is read, the file is
#   never sourced and nothing else of it is printed)  >  7.   The value must be a whole number 1-365 (else exit 2).
# DIR default: $ASTAI_DIR/backups (ASTAI_DIR default $HOME/astai-trial).
# Output: file names relative to DIR + counts only (never file contents).  Idempotent: a second run deletes nothing more.
# Exit: 0 ok (also: DIR does not exist -> nothing to rotate) / 1 a file could not be deleted / 2 bad arguments, invalid days, unsafe DIR.
# Restore implication: rollback-m3m4.sh --restore-db needs the clinlims dump of that deployment; once it has expired only the configuration rollback
#   is possible.  Docs: docs/digital-employee/db_backup_retention_1214_v1.md
# Bash 3.2 / BSD userland compatible (macOS); also fine when started as `bash rotate_db_backups_v1.sh` from a zsh login shell.
set -u

ASTAI_DIR="${ASTAI_DIR:-$HOME/astai-trial}"
DIR=""; DAYS_ARG=""; DAYS_GIVEN=0; DRY_RUN=0; JSON=0

usage(){ sed -n 2,22p "$0" >&2; }
die2(){ echo "rotate-db-backups: $*" >&2; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) [ $# -ge 2 ] || die2 "--dir needs a value"; DIR="$2"; shift 2;;
    --dir=*) DIR="${1#--dir=}"; shift;;
    --days) [ $# -ge 2 ] || die2 "--days needs a value"; DAYS_ARG="$2"; DAYS_GIVEN=1; shift 2;;
    --days=*) DAYS_ARG="${1#--days=}"; DAYS_GIVEN=1; shift;;
    --dry-run) DRY_RUN=1; shift;;
    --json) JSON=1; shift;;
    -h|--help) usage; exit 0;;
    *) die2 "unknown option: $1 (see --help)";;
  esac
done
[ -n "$DIR" ] || DIR="$ASTAI_DIR/backups"

# ---------------------------------------------------------------- days
# norm_days VALUE -> prints the normalised number (no leading zeros) when it is a whole number 1-365, else returns 1
norm_days(){
  local v
  v="$(printf '%s' "$1" | tr -d ' \t\r')"
  case "$v" in ''|*[!0-9]*) return 1;; esac
  v="$(printf '%s' "$v" | sed 's/^0*//')"
  [ -n "$v" ] || return 1
  [ ${#v} -le 3 ] || return 1
  [ "$v" -ge 1 ] && [ "$v" -le 365 ] || return 1
  printf '%s' "$v"
}

DAYS=""; SRC=""
if [ "$DAYS_GIVEN" = 1 ]; then                               # an explicit empty --days "" is invalid too
  DAYS="$(norm_days "$DAYS_ARG")" || die2 "--days must be a whole number between 1 and 365"
  SRC="--days"
fi
if [ -z "$DAYS" ] && [ -n "${DE_RETENTION_CMD:-}" ]; then
  out="$(sh -c "$DE_RETENTION_CMD" 2>/dev/null)"; rc=$?
  last="$(printf '%s\n' "$out" | tail -n 1)"
  if [ $rc = 0 ] && v="$(norm_days "$last")"; then
    DAYS="$v"; SRC="service"
  else
    echo "rotate-db-backups: DE_RETENTION_CMD gave no usable value (exit $rc); using the host setting instead" >&2
  fi
fi
if [ -z "$DAYS" ] && [ -n "${DB_BACKUP_RETENTION_DAYS:-}" ]; then
  DAYS="$(norm_days "$DB_BACKUP_RETENTION_DAYS")" || die2 "DB_BACKUP_RETENTION_DAYS (environment) must be a whole number between 1 and 365"
  SRC="env"
fi
if [ -z "$DAYS" ] && [ -f "$ASTAI_DIR/.env" ]; then
  # read ONLY this key (last occurrence); strip an inline comment, spaces and quotes.  The file is never sourced.
  line="$(grep -E '^[[:space:]]*(export[[:space:]]+)?DB_BACKUP_RETENTION_DAYS=' "$ASTAI_DIR/.env" 2>/dev/null | tail -n 1)"
  if [ -n "$line" ]; then
    val="$(printf '%s' "$line" | sed -e 's/^[^=]*=//' -e 's/#.*$//' | tr -d ' \t\r"'"'")"
    if [ -n "$val" ]; then
      DAYS="$(norm_days "$val")" || die2 "DB_BACKUP_RETENTION_DAYS in $ASTAI_DIR/.env must be a whole number between 1 and 365"
      SRC="env-file"
    fi
  fi
fi
if [ -z "$DAYS" ]; then DAYS=7; SRC="default"; fi
MINUTES=$((DAYS * 1440))

# ---------------------------------------------------------------- directory
json_str(){ printf '"%s"' "$(printf '%s' "$1" | tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"; }
NOTE="oe_audit dumps and configuration backups are never touched. rollback-m3m4.sh --restore-db needs the clinlims dump of that deployment: after it has expired only the configuration rollback is possible."

if [ ! -e "$DIR" ] && [ ! -L "$DIR" ]; then
  if [ "$JSON" = 1 ]; then
    printf '{"dir":%s,"days":%s,"days_source":%s,"dry_run":%s,"status":"no_backup_dir","deleted":[],"would_delete":[],"deleted_count":0,"would_delete_count":0,"kept":0,"refused_symlinks":0,"failed":0,"note":%s}\n' \
      "$(json_str "$DIR")" "$DAYS" "$(json_str "$SRC")" "$([ "$DRY_RUN" = 1 ] && echo true || echo false)" "$(json_str "$NOTE")"
  else
    echo "rotate-db-backups: $DIR does not exist; nothing to rotate (days=$DAYS source=$SRC)"
  fi
  exit 0
fi
[ -d "$DIR" ] || die2 "$DIR is not a directory"
PDIR="$(cd "$DIR" 2>/dev/null && pwd -P)" || die2 "cannot enter $DIR"
[ -n "$PDIR" ] && [ "$PDIR" != "/" ] || die2 "refusing to rotate in $PDIR"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/rotate-db.XXXXXX")" || { echo "rotate-db-backups: cannot create a temporary directory" >&2; exit 1; }
trap 'rm -rf "$TMP"' EXIT
: > "$TMP/old"; : > "$TMP/young"; : > "$TMP/links"; : > "$TMP/refused_dirs"

# scan DIR (top level) and every real (non-symlink) DIR/pre-* directory, one level deep, never following symlinks
scan(){
  find "$1" -maxdepth 1 -type f \( -name 'clinlims*.dump' -o -name 'clinlims*.dump.enc' \) -mmin +"$MINUTES" -print >> "$TMP/old" 2>/dev/null
  find "$1" -maxdepth 1 -type f \( -name 'clinlims*.dump' -o -name 'clinlims*.dump.enc' \) ! -mmin +"$MINUTES" -print >> "$TMP/young" 2>/dev/null
  find "$1" -maxdepth 1 -type l \( -name 'clinlims*.dump' -o -name 'clinlims*.dump.enc' \) -print >> "$TMP/links" 2>/dev/null
}
scan "$PDIR"
for d in "$PDIR"/pre-*; do
  [ -e "$d" ] || [ -L "$d" ] || continue                     # no match: the glob stays literal
  if [ -L "$d" ]; then printf '%s\n' "$d" >> "$TMP/refused_dirs"; continue; fi
  [ -d "$d" ] || continue
  scan "$d"
done

rel(){ printf '%s' "${1#"$PDIR"/}"; }
count(){ grep -c . "$1" 2>/dev/null || true; }

DELETED=""; WOULD=""; FAILED=0; N_DEL=0; N_WOULD=0
while IFS= read -r f; do
  [ -n "$f" ] || continue
  case "$f" in "$PDIR"/*) ;; *) continue;; esac              # defensive: only paths under DIR
  [ -L "$f" ] && continue
  r="$(rel "$f")"
  case "$(basename "$f")" in oe_audit*) continue;; esac        # defensive: never an audit dump
  if [ "$DRY_RUN" = 1 ]; then
    WOULD="$WOULD$r
"; N_WOULD=$((N_WOULD + 1))
  else
    rm -f -- "$f" 2>/dev/null
    if [ -e "$f" ]; then FAILED=$((FAILED + 1)); echo "rotate-db-backups: could not delete $r" >&2
    else DELETED="$DELETED$r
"; N_DEL=$((N_DEL + 1)); fi
  fi
done < "$TMP/old"
KEPT="$(count "$TMP/young")"; [ -n "$KEPT" ] || KEPT=0
N_LINKS="$(count "$TMP/links")"; [ -n "$N_LINKS" ] || N_LINKS=0
N_RDIRS="$(count "$TMP/refused_dirs")"; [ -n "$N_RDIRS" ] || N_RDIRS=0
REFUSED=$((N_LINKS + N_RDIRS))

if [ "$JSON" = 1 ]; then
  jl(){ local first=1 x; printf '['; printf '%s' "$1" | while IFS= read -r x; do [ -n "$x" ] || continue; [ $first = 1 ] || printf ','; first=0; json_str "$x"; done; printf ']'; }
  printf '{"dir":%s,"days":%s,"days_source":%s,"dry_run":%s,"status":"ok","deleted":%s,"would_delete":%s,"deleted_count":%s,"would_delete_count":%s,"kept":%s,"refused_symlinks":%s,"failed":%s,"note":%s}\n' \
    "$(json_str "$PDIR")" "$DAYS" "$(json_str "$SRC")" "$([ "$DRY_RUN" = 1 ] && echo true || echo false)" "$(jl "$DELETED")" "$(jl "$WOULD")" \
    "$N_DEL" "$N_WOULD" "$KEPT" "$REFUSED" "$FAILED" "$(json_str "$NOTE")"
else
  echo "rotate-db-backups: dir=$PDIR days=$DAYS (source: $SRC) dry_run=$DRY_RUN"
  printf '%s' "$DELETED" | while IFS= read -r x; do [ -n "$x" ] && echo "  deleted: $x"; done
  printf '%s' "$WOULD" | while IFS= read -r x; do [ -n "$x" ] && echo "  would delete: $x"; done
  while IFS= read -r x; do [ -n "$x" ] && echo "  refused symlink (not followed): $(rel "$x")"; done < "$TMP/links"
  while IFS= read -r x; do [ -n "$x" ] && echo "  refused symlink (not followed): $(rel "$x")"; done < "$TMP/refused_dirs"
  echo "rotate-db-backups: deleted=$N_DEL would_delete=$N_WOULD kept=$KEPT refused_symlinks=$REFUSED failed=$FAILED"
  echo "NOTE: $NOTE"
fi
[ "$FAILED" = 0 ] || exit 1
exit 0
