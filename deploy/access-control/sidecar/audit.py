"""Append-only JSONL audit log with a SHA-256 hash chain (M2 scope; M4 will move this into the audit DB).
Every line: {..event.., "seq", "prev_hash", "hash"}; hash = sha256(prev_hash + canonical_json(event_without_hash)).
Used by the sidecar and by the CLI helpers (disable_user.sh / enable_user.sh) -> appends are serialised with flock.
Field names follow SINGLE_HOSPITAL_ACCESS_PLAN_v1 §3.3 (event_id, ts, seq, prev_hash, row_hash->hash, who, patient, purpose,
source, client_ip, request_id, result, reason_code, rows_returned).  No passwords, cookies, tokens or result values are ever logged."""
import fcntl, hashlib, hmac, json, os, re, sys, time, uuid

GENESIS = "0" * 64


def canon(d):
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def row_hash(prev, event):
    return hashlib.sha256((prev + canon(event)).encode()).hexdigest()


_warned = [False]


def _valid_record(ln):
    """(seq, hash) of one complete line, or None when it is not a decodable chain record (invalid UTF-8, not JSON, no seq / hash)."""
    try:
        r = json.loads(ln.decode("utf-8"))
        if isinstance(r, dict) and isinstance(r.get("seq"), int) and isinstance(r.get("hash"), str):
            return r["seq"], r["hash"]
    except ValueError:                         # UnicodeDecodeError and JSONDecodeError are both ValueError
        pass
    return None


def _last(f):
    """(seq, hash) of the last VALID chain record.  f is a binary file.  The tail window is cut at an arbitrary byte, so it may start inside a
    multibyte UTF-8 char: work on bytes, drop the first (possibly cut) segment, and decode only complete lines.  If the window holds no
    complete valid line (one huge line), widen it until it does or covers the whole file.
    T33-B1-10: a corrupt / undecodable trailing line (invalid UTF-8, truncated JSON) used to raise on EVERY later append, so one damaged byte stopped all audit writing and made the
    gateway fail requests.  The chain now continues from the last valid record and the damaged line STAYS in the file, so verify() keeps reporting BROKEN (tamper evidence is not lost)."""
    f.seek(0, 2); size = f.tell()
    if not size:
        return 0, GENESIS
    back = min(size, 65536)
    while True:
        f.seek(size - back); lines = f.read().splitlines()
        if size > back:
            lines = lines[1:]                  # first segment may be cut (even mid-character) -> never decoded
        lines = [ln for ln in lines if ln.strip()]
        for i in range(len(lines) - 1, -1, -1):
            rec = _valid_record(lines[i])
            if rec is not None:
                if i != len(lines) - 1 and not _warned[0]:
                    _warned[0] = True
                    print("audit: WARNING corrupt trailing line(s) skipped; chain continues from the last valid record, verify will report BROKEN", file=sys.stderr)
                return rec
        if back >= size:
            break
        back = min(size, back * 2)
    return 0, GENESIS


def file_mode():
    """T33-SAST-04: mode of the audit JSONL.  Default 0o666 (unchanged): the sidecar (uid 10001) and the host CLI scripts (another uid) both append.
    A deployment where every writer shares one uid / group sets ACL_AUDIT_FILE_MODE=640 (or 660) so other local users cannot append / forge lines.
    An invalid value falls back to the default."""
    raw = os.environ.get("ACL_AUDIT_FILE_MODE", "").strip()
    if raw and re.fullmatch(r"[0-7]{3,4}", raw):
        return int(raw, 8)
    return 0o666


def append(path, event):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = file_mode()
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, mode)
    try:
        os.fchmod(fd, mode)
    except OSError:
        pass
    with os.fdopen(fd, "r+b", buffering=0) as raw:
        fcntl.flock(raw, fcntl.LOCK_EX)
        try:
            seq, prev = _last(raw)
            ev = dict(event); ev.setdefault("event_id", str(uuid.uuid4()))
            ev.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z")
            ev["seq"] = seq + 1; ev["prev_hash"] = prev
            ev["hash"] = row_hash(prev, {k: v for k, v in ev.items() if k != "hash"})
            raw.write((canon(ev) + "\n").encode())
        finally:
            fcntl.flock(raw, fcntl.LOCK_UN)
    return ev


def qhash(key, text):
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()[:32]


def load_key(path):
    """HMAC key for query hashes (random, created once, chmod 600) - so a hash cannot be brute-forced from the small name space."""
    if not os.path.exists(path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(os.urandom(32))
    return open(path, "rb").read()


def verify(path):
    """Return (ok, lines, message)."""
    prev, n = GENESIS, 0
    if not os.path.exists(path):
        return True, 0, "no file"
    with open(path, "rb") as fh:
        for i, raw in enumerate(fh, 1):
            if not raw.strip():
                continue
            try:
                ln = raw.decode("utf-8")
            except UnicodeDecodeError:
                return False, n, f"BROKEN at line {i}: invalid UTF-8"
            try:
                r = json.loads(ln)
            except ValueError:
                return False, n, f"BROKEN at line {i}: not JSON"
            if not isinstance(r, dict):
                return False, n, f"BROKEN at line {i}: not a record"
            n += 1
            if r.get("prev_hash") != prev:
                return False, n, f"BROKEN at seq={r.get('seq')} (line {i}): prev_hash mismatch (deleted/reordered line?)"
            if r.get("seq") != n:
                return False, n, f"BROKEN at line {i}: seq {r.get('seq')} != {n}"
            h = r.get("hash"); body = {k: v for k, v in r.items() if k != "hash"}
            if row_hash(prev, body) != h:
                return False, n, f"BROKEN at seq={r.get('seq')} (line {i}): hash mismatch (line modified)"
            prev = h
    return True, n, f"OK chain intact ({n} lines, head={prev[:16]})"


if __name__ == "__main__":   # CLI: audit.py append <file> <json-event> | verify <file>
    if sys.argv[1] == "append":
        print(append(sys.argv[2], json.loads(sys.argv[3]))["seq"])
    else:
        ok, n, msg = verify(sys.argv[2]); print(msg); sys.exit(0 if ok else 1)
