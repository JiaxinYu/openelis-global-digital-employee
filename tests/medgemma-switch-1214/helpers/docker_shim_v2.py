#!/usr/bin/env python3
"""Test-only stand-in for `docker` / `docker compose` (medgemma-switch-1214, v2 = FAITHFUL in-container health).  Simulates the trial stack in a JSON state file.

SHIM_STATE = state JSON, SHIM_LOG = one JSON line per call (argv only, never stdin).
Nothing here talks to a real docker daemon.  The connectivity probe (`docker run ... python - URL KEYPATH MODEL` with the script on stdin)
is executed locally with python3 against the URL (a localhost gateway started by the test), the /run/secrets/local_llm_key mount being
mapped to its host source path.

v2 (after the real trial site showed what v1's shim hid):
  * `docker exec <api> python -c CODE` where CODE talks to http://127.0.0.1:8000/... is EXECUTED (locally, python -I) with urllib.request.urlopen
    answering like the real DE app (app/main.py public_health): GET /health -> 200 {"status","service","version","database_ok"} - NO assistant_ready
    (that field exists only on the authenticated /internal/v1/health, which answers 401 without the bridge signature).  A container that is not healthy
    refuses the connection.  So the v1 check `print(r.status, j.get("assistant_ready"))` prints "200 None" - exactly what the real site printed.
  * SHIM_HEALTH_MODE=legacy (or state "health_mode": "legacy") reproduces the v1 shim: any in-container /health + assistant_ready command prints
    "200 True" (healthy) / "200 False" (fail.ready) without running anything.  Kept ONLY to show why v1 passed in the simulation.
  * `docker exec -i <api> python - ARGS...` (script on stdin; v2 de_upstream) is executed locally with the container's env, the /run/secrets/... mounts
    the overlay declares mapped to their host files (so the key is read from the file, never passed as a value).
  * `docker images --format '{{.Repository}}:{{.Tag}}'` lists the tags of the state.
  * state "fail": {"db_degraded": true} -> the root /health says "degraded"."""
import json
import os
import subprocess
import sys
import uuid

STATE = os.environ["SHIM_STATE"]
LOG = os.environ.get("SHIM_LOG")

# prepended to an in-container python -c script: the DE app answers on 127.0.0.1:8000 as the real one does
APP_PRELUDE = r'''
import io as _io, json as _json, os as _os, urllib.error as _ue, urllib.request as _ur
_orig_urlopen = _ur.urlopen
class _Resp(_io.BytesIO):
    def __init__(self, code, body):
        _io.BytesIO.__init__(self, body); self.status = code; self.code = code
    def getcode(self): return self.status
    def __enter__(self): return self
    def __exit__(self, *a): return False
def _fake_urlopen(req, *a, **k):
    url = req if isinstance(req, str) else req.full_url
    if url.startswith("http://127.0.0.1:8000"):
        if _os.environ.get("SHIM_APP_UP") != "1":
            raise _ue.URLError(ConnectionRefusedError(111, "Connection refused"))
        path = url[len("http://127.0.0.1:8000"):].split("?")[0] or "/"
        if path == "/health":
            st = _os.environ.get("SHIM_APP_STATUS", "ok")
            return _Resp(200, _json.dumps({"status": st, "service": "OpenELIS Digital Employee", "version": "synthetic", "database_ok": st == "ok"}).encode())
        if path.startswith("/internal/"):
            raise _ue.HTTPError(url, 401, "Unauthorized", {}, _io.BytesIO(b'{"detail":"missing bridge signature"}'))
        raise _ue.HTTPError(url, 404, "Not Found", {}, _io.BytesIO(b'{"detail":"Not Found"}'))
    return _orig_urlopen(req, *a, **k)
_ur.urlopen = _fake_urlopen
'''


def health_mode(s):
    return os.environ.get("SHIM_HEALTH_MODE") or s.get("health_mode") or "faithful"


def load():
    with open(STATE) as f:
        return json.load(f)


def save(s):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, STATE)


def log(argv):
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps(argv) + "\n")


def newid():
    return "sha256:" + uuid.uuid4().hex


def fmt_inspect(s, ct, fmt):
    c = s["containers"].get(ct)
    if c is None:
        return None
    if fmt.startswith("{{index .Config.Labels"):
        key = fmt.split('"')[1]
        return c["labels"].get(key, "")
    if fmt == "{{.State.Health.Status}}":
        return c["health"]
    if fmt == "{{.State.Running}}":
        return "true" if c["running"] else "false"
    if fmt == "{{.Config.Image}}":
        return c["image_ref"]
    if fmt == "{{.Image}}":
        return c["image_id"]
    if fmt == "{{.Id}}":
        return c["id"]
    if fmt.startswith("{{range .Config.Env}}"):
        return "".join("%s=%s\n" % (k, v) for k, v in c["env"].items()).rstrip("\n")
    if "NetworkSettings.Networks" in fmt:
        return "\n".join(c.get("networks", []))
    if "range .Mounts" in fmt:
        return ""
    return ""


def overlay_env(path):
    """Minimal reading of the overlays this package writes (and the hide-model shadow file): indent-4 section, indent-6 items."""
    env = {}
    try:
        lines = open(path).read().splitlines()
    except OSError:
        return None
    sect = None
    for ln in lines:
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        ind = len(ln) - len(ln.lstrip())
        st = ln.strip()
        if ind <= 4:
            sect = st[:-1] if (ind == 4 and st.endswith(":")) else None
            continue
        if ind == 6 and sect == "env_file" and st.startswith("- "):
            try:
                for e in open(st[2:].strip()):
                    e = e.strip()
                    if e and not e.startswith("#") and "=" in e:
                        k, v = e.split("=", 1)
                        env[k] = v
            except OSError:
                return None
        elif ind == 6 and sect == "environment" and ":" in st:
            k, v = st.split(":", 1)
            env[k.strip()] = v.strip().strip('"')
    if os.path.basename(path) == "compose.local-llm-1214.yml":
        sec = [l.split("file:", 1)[1].strip() for l in lines if l.strip().startswith("file:")]
        if not sec or not os.path.isfile(sec[0]):
            return None
    return env


def compose(s, argv):
    a = argv[1:]
    if a and a[0] == "version":
        print("Docker Compose version v2.test")
        return 0
    files, i, cmd = [], 0, []
    while i < len(a):
        if a[i] in ("-p", "--env-file"):
            i += 2
            continue
        if a[i] == "-f":
            files.append(a[i + 1])
            i += 2
            continue
        cmd = a[i:]
        break
    if not cmd or cmd[0] != "up":
        return 0
    svcs = [x for x in cmd[1:] if not x.startswith("-")]
    base_files = s["base_files"]
    extra = [f for f in files if f not in base_files]
    fail = s.get("fail", {})
    if fail.get("up") or (fail.get("up_local") and any(os.path.basename(f) == "compose.local-llm-1214.yml" for f in extra)):
        sys.stderr.write("simulated compose up failure\n")
        return 1
    add = {}
    mounts = {}
    for f in extra:
        e = overlay_env(f)
        if e is None:
            sys.stderr.write("overlay %s unreadable / secret file missing\n" % f)
            return 1
        add.update(e)
        if os.path.basename(f) == "compose.local-llm-1214.yml":
            sec = [l.split("file:", 1)[1].strip() for l in open(f).read().splitlines() if l.strip().startswith("file:")]
            mounts["/run/secrets/local_llm_key"] = sec[0]
    for svc in svcs:
        for name, c in s["containers"].items():
            if c["labels"].get("com.docker.compose.service") != svc:
                continue
            env = dict(s["base_env"].get(svc, {}))
            if svc == s.get("api_service"):
                env.update(add)
                c["mounts"] = dict(mounts)
            c["env"] = env
            c["id"] = uuid.uuid4().hex
            c["image_id"] = s["images"].get(c["image_ref"], c["image_id"])
            c["labels"]["com.docker.compose.project.config_files"] = ",".join(files)
            c["health"] = "unhealthy" if (fail.get("health_local") and env.get("LLM_PROVIDER") == "local_openai") else "healthy"
            c["running"] = True
    save(s)
    return 0


def resolve(s, ref):
    if ref.startswith("sha256:"):
        return ref
    return s["images"].get(ref)


def exec_(s, argv):
    a = argv[1:]
    stdin_used = False
    while a and a[0].startswith("-"):
        if a[0] == "-i":
            stdin_used = True
        a = a[1:]
    ct, cmd = a[0], a[1:]
    data = sys.stdin.read() if stdin_used else ""
    c = s["containers"].get(ct)
    if c is None or not c["running"]:
        return 1
    joined = " ".join(cmd)
    if cmd and cmd[0] == "psql":
        q = (data + " " + joined)
        if "test_section" in q:
            print("42")
        elif "system_role" in q and "count(*)" in q:
            print("3")
        elif "verify_chain" in q:
            print(s.get("chain", "t|100") + "|x")
        elif "|| '|' ||" in q:
            print("0|0")
        return 0
    if cmd[:2] == ["sh", "-c"] and "oe_de_audit_spool" in joined:
        print(s.get("spool", "absent"))
        return 0
    if "crypt" in joined:
        print("$2a$10$abcdefghijklmnopqrstuuSyntheticHashForTestsOnly000000")
        return 0
    if cmd[:2] == ["python3", "-"]:      # gateway ACL endpoint (synth cleanup)
        return 0
    if cmd[:2] == ["python", "-"]:       # v2 de_upstream: script on stdin, run with the container env and its secret mounts
        mounts = c.get("mounts", {})
        args = [mounts.get(x, "/nonexistent" + x if x.startswith("/run/secrets/") else x) for x in cmd[2:]]
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        env.update(c["env"])
        p = subprocess.run([sys.executable, "-I", "-c", data] + args, capture_output=True, text=True, timeout=60, env=env)
        sys.stdout.write(p.stdout)
        return p.returncode
    if cmd[:2] == ["python", "-c"] and "127.0.0.1:8000" in joined:
        if health_mode(s) == "legacy":       # the v1 shim: answered what v1 wanted to read (never true on a real DE api)
            if "assistant_ready" in joined:
                ok = not s.get("fail", {}).get("ready") and c["health"] == "healthy"
                print("200 True" if ok else "200 False")
            return 0
        env = dict(os.environ)
        env["SHIM_APP_UP"] = "1" if c["health"] == "healthy" else "0"
        env["SHIM_APP_STATUS"] = "degraded" if s.get("fail", {}).get("db_degraded") else "ok"
        p = subprocess.run([sys.executable, "-I", "-c", APP_PRELUDE + "\n" + cmd[2]] + cmd[3:], capture_output=True, text=True, timeout=60, env=env)
        sys.stdout.write(p.stdout)
        return p.returncode
    if "get_settings" in joined and "llm_provider" in joined:
        e = c["env"]
        guard = "shadow" if e.get("DE_DISCLOSURE_GUARD") == "shadow" else "enforce"
        print("%s %s %s %s %s %s %s" % (e.get("LLM_PROVIDER", "mock"), "LOCAL_LLM_API_KEY_FILE" in e, "LLM_API_KEY_FILE" in e, guard,
                                     e.get("LOCAL_LLM_TOOLS", "-"), e.get("LOCAL_LLM_FALLBACK_TO_AZURE", "-"), e.get("LOCAL_LLM_PHI_REDACTION", "-")))
        return 0
    return 0


def run(s, argv):
    a = argv[1:]
    mounts, i, image, rest = {}, 0, None, []
    while i < len(a):
        x = a[i]
        if x in ("--rm", "-i"):
            i += 1
        elif x in ("--network", "--entrypoint", "-e", "--name"):
            i += 2
        elif x == "-v":
            src, dst = a[i + 1].split(":")[:2]
            mounts[dst] = src
            i += 2
        else:
            image, rest = x, a[i + 1:]
            break
    if resolve(s, image) is None:
        sys.stderr.write("no such image %s\n" % image)
        return 125
    if rest and rest[0] == "-":      # connectivity probe: script on stdin, run locally
        args = [mounts.get(x, x) for x in rest[1:]]
        script = sys.stdin.read()
        p = subprocess.run([sys.executable, "-I", "-c", script] + args, capture_output=True, text=True, timeout=120)
        sys.stdout.write(p.stdout)
        return p.returncode
    if "-c" in rest:      # built-image check
        has = s.get("image_has_local", {}).get(resolve(s, image), False)
        print("%s refuse_disclosure enforce,shadow,off aarch64" % has)
        return 0
    return 0


def main():
    argv = sys.argv[1:]
    log(argv)
    s = load()
    if not argv:
        return 0
    cmd = argv[0]
    if cmd == "version":
        print("Docker version test-shim")
        return 0
    if cmd == "compose":
        return compose(s, argv)
    if cmd == "inspect":
        a = argv[1:]
        fmt, names = None, []
        i = 0
        while i < len(a):
            if a[i] in ("-f", "--format"):
                fmt = a[i + 1]
                i += 2
            else:
                names.append(a[i])
                i += 1
        out = fmt_inspect(s, names[0], fmt)
        if out is None:
            return 1
        print(out)
        return 0
    if cmd == "image" and argv[1] == "inspect":
        ref = argv[-1]
        r = resolve(s, ref)
        if not r or (ref.startswith("sha256:") and ref not in s["images"].values()):
            return 1
        print(r)
        return 0
    if cmd == "tag":
        src = resolve(s, argv[1])
        if not src:
            return 1
        s["images"][argv[2]] = src
        save(s)
        return 0
    if cmd == "rmi":
        s["images"].pop(argv[1], None)
        save(s)
        return 0
    if cmd == "build":
        if s.get("fail", {}).get("build"):
            print("simulated build failure")
            return 1
        tag = argv[argv.index("-t") + 1]
        ctx = argv[-1]
        iid = newid()
        s["images"][tag] = iid
        try:
            has = "local_openai" in open(os.path.join(ctx, "app", "core", "config.py")).read()
        except OSError:
            has = False
        s.setdefault("image_has_local", {})[iid] = has
        save(s)
        print("built %s" % tag)
        return 0
    if cmd == "exec":
        return exec_(s, argv)
    if cmd == "run":
        return run(s, argv)
    if cmd == "ps":
        return 0
    if cmd == "images":
        for ref in sorted(s["images"]):
            if not ref.startswith("sha256:"):
                print(ref if ":" in ref else ref + ":latest")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
