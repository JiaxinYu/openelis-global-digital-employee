#!/usr/bin/env python3
"""Test-only stand-in for `docker` / `docker compose` (medgemma-switch-1214).  Simulates the trial stack in a JSON state file.

SHIM_STATE = state JSON, SHIM_LOG = one JSON line per call (argv only, never stdin).
Nothing here talks to a real docker daemon.  The connectivity probe (`docker run ... python - URL KEYPATH MODEL` with the script on stdin)
is executed locally with python3 against the URL (a localhost gateway started by the test), the /run/secrets/local_llm_key mount being
mapped to its host source path."""
import json
import os
import subprocess
import sys
import uuid

STATE = os.environ["SHIM_STATE"]
LOG = os.environ.get("SHIM_LOG")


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
    for f in extra:
        e = overlay_env(f)
        if e is None:
            sys.stderr.write("overlay %s unreadable / secret file missing\n" % f)
            return 1
        add.update(e)
    for svc in svcs:
        for name, c in s["containers"].items():
            if c["labels"].get("com.docker.compose.service") != svc:
                continue
            env = dict(s["base_env"].get(svc, {}))
            if svc == s.get("api_service"):
                env.update(add)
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
    if "/health" in joined and "assistant_ready" in joined:
        ok = not s.get("fail", {}).get("ready") and c["health"] == "healthy"
        print("200 True" if ok else "200 False")
        return 0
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
