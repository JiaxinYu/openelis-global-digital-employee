#!/usr/bin/env python3
"""fix_spool_purpose.py - repair a POISONED DE oe_audit spool (v1.0.3).  Runs INSIDE the digital-employee-api container:

    docker exec -i <api ct> python - --spool-purpose [--check] [<spool path>] < fix_spool_purpose.py

Background: the DE spools oe_audit events it could not write (OE_AUDIT_SPOOL_FILE, JSON lines) and re-sends the WHOLE spool before every new write.  A row whose `purpose` violates
audit.events' CHECK (REGISTRATION RESULT_ENTRY VALIDATION REPORTING QA UNSPECIFIED BREAK_GLASS) fails the batch every time, so no later DE audit event gets stored.
This rewrites only such rows' `purpose` to QA: every other field, the row order, unparsable lines, blank lines and the file mode (0600) stay as they are; the file is
rewritten IN PLACE (same inode).  --check = report only, nothing written.   Output (one line):  spool: path=<p> rows=<n> poisoned=<k> fixed=<k|0> | spool: none (<why>)
Exit: 0 ok (also: no spool), 3 cannot read/write.  Never prints row contents (only counts and the distinct bad purpose values)."""
import json, os, sys

ALLOWED = ("REGISTRATION", "RESULT_ENTRY", "VALIDATION", "REPORTING", "QA", "UNSPECIFIED", "BREAK_GLASS")
args = [a for a in sys.argv[1:] if a != "--check"]
CHECK = "--check" in sys.argv[1:]
path = (args[0] if args and not args[0].startswith("--") else "") or os.environ.get("OE_AUDIT_SPOOL_FILE") or "/tmp/oe_de_audit_spool.jsonl"


def main():
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        print("spool: none (%s)" % ("no file" if not os.path.isfile(path) else "empty")); return 0
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            lines = f.read().split("\n")
    except OSError as e:
        print("spool: cannot read %s (%s)" % (path, type(e).__name__)); return 3
    out, rows, bad, vals = [], 0, 0, set()
    for ln in lines:
        if not ln.strip():
            out.append(ln); continue
        rows += 1
        try:
            ev = json.loads(ln)
        except ValueError:
            out.append(ln); continue
        p = ev.get("purpose") if isinstance(ev, dict) else None
        if isinstance(p, str) and p != "" and p not in ALLOWED:
            bad += 1; vals.add(p[:40]); ev["purpose"] = "QA"
            out.append(json.dumps(ev, ensure_ascii=False, default=str))
        else:
            out.append(ln)
    if bad == 0 or CHECK:
        print("spool: path=%s rows=%d poisoned=%d fixed=0%s" % (path, rows, bad, (" bad_purposes=" + ",".join(sorted(vals))) if bad else "")); return 0
    try:
        with open(path, "r+", encoding="utf-8", newline="") as f:      # in place: inode + mode (0600) unchanged
            f.seek(0); f.write("\n".join(out)); f.truncate()
    except OSError as e:
        print("spool: cannot write %s (%s)" % (path, type(e).__name__)); return 3
    print("spool: path=%s rows=%d poisoned=%d fixed=%d bad_purposes=%s" % (path, rows, bad, bad, ",".join(sorted(vals)))); return 0


sys.exit(main())
