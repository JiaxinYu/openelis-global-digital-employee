"""Append-only JSONL audit log with a SHA-256 hash chain (M2 scope; M4 will move this into the audit DB).
Every line: {..event.., "seq", "prev_hash", "hash"}; hash = sha256(prev_hash + canonical_json(event_without_hash)).
Used by the sidecar and by the CLI helpers (disable_user.sh / enable_user.sh) -> appends are serialised with flock.
Field names follow SINGLE_HOSPITAL_ACCESS_PLAN_v1 §3.3 (event_id, ts, seq, prev_hash, row_hash->hash, who, patient, purpose,
source, client_ip, request_id, result, reason_code, rows_returned).  No passwords, cookies, tokens or result values are ever logged."""
import fcntl, hashlib, hmac, json, os, sys, time, uuid

GENESIS = "0" * 64


def canon(d):
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def row_hash(prev, event):
    return hashlib.sha256((prev + canon(event)).encode()).hexdigest()


def _last(f):
    """(seq, hash) of the last non-blank line.  f is a binary file.  The tail window is cut at an arbitrary byte, so it may start inside a
    multibyte UTF-8 char: work on bytes, drop the first (possibly cut) segment, and decode only complete lines.  If the window holds no
    complete line (one huge line), widen it until it does or covers the whole file."""
    f.seek(0, 2); size = f.tell()
    if not size:
        return 0, GENESIS
    back = min(size, 65536)
    while True:
        f.seek(size - back); lines = f.read().splitlines()
        if size > back:
            lines = lines[1:]                  # first segment may be cut (even mid-character) -> never decoded
        lines = [ln for ln in lines if ln.strip()]
        if lines or back >= size:
            break
        back = min(size, back * 2)
    if not lines:
        return 0, GENESIS
    r = json.loads(lines[-1].decode("utf-8")); return r["seq"], r["hash"]


def append(path, event):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o666)
    try:
        os.fchmod(fd, 0o666)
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
    for i, ln in enumerate(open(path, encoding="utf8"), 1):
        if not ln.strip():
            continue
        try:
            r = json.loads(ln)
        except ValueError:
            return False, n, f"BROKEN at line {i}: not JSON"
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
