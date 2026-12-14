"""v2 build script end-to-end (temp dist, synthetic key) + v2 static checks.

- tarball names / modes / sha files; the key is never printed; every packaged file is in MANIFEST.sha256 with its hash; VERSION says v2
- the trial package carries the v2 scripts + lib and none of the replaced v1-named scripts; the gateway package keeps mg_gateway_v1.py / probe-caps_v1.py
- with DE_SRC_DIR = the REAL services/digital-employee the payload carries the audit-view sanitizer
- zsh-hostile constructs: none in the v2 scripts (== / =word outside quotes and heredocs) and none in the bash blocks of the v2 docs
  (plus # words, unquoted globs, !) - operators paste the documented commands into the macOS login shell (zsh)
(bash -n / bash 3.2 + BSD patterns / no key echo for every script incl. the v2 ones: test_build_and_static_v1.py walks the whole package dir.)"""
import hashlib
import os
import re
import stat
import subprocess
import tarfile

import pytest

from fixtures_v2 import BUILD_V2, built_v2, fake_de_src_v2  # noqa: F401  (fixture)
from conftest import PKG

REPO = os.path.abspath(os.path.join(PKG, "..", ".."))
REAL_DE = os.path.join(REPO, "services", "digital-employee")
GW = "deploy-medgemma-gw_v2"
TR = "deploy-medgemma-trial_v2"
V2_DIRS = [os.path.join(PKG, "trial-16gb_v2"), os.path.join(PKG, "gw-32gb_v2")]
V2_SCRIPTS = sorted(set(
    [os.path.join(d, f) for top in V2_DIRS for d, _, fs in os.walk(top) for f in fs if f.endswith(".sh") and "payload" not in d]
    + [BUILD_V2]))
V2_DOCS = [os.path.join(PKG, "README_v2.md")] + [os.path.join(top, n) for top in V2_DIRS for n in ("README.md", "RUNBOOK.md")]


def build(env_extra, tmp_path, name="b"):
    base = tmp_path / name
    env = dict(os.environ, W=str(base), OUT=str(base / "dist"), KEY_FILE=str(base / "secrets" / "gw.key"), TMPDIR=str(tmp_path))
    env.update(env_extra)
    return subprocess.run(["bash", BUILD_V2], env=env, capture_output=True, text=True, timeout=300), base


# ------------------------------------------------------------------------------------------------ build
def test_build_v2_end_to_end(built_v2):  # noqa: F811
    dist, key = built_v2["dist"], built_v2["key"]
    assert sorted(os.listdir(dist)) == [GW + ".tgz", GW + ".tgz.sha256", TR + ".tgz", TR + ".tgz.sha256"]
    assert key not in built_v2["out"]
    fp = hashlib.sha256(key.encode()).hexdigest()[:8]
    assert "key fingerprint %s" % fp in built_v2["out"]
    assert stat.S_IMODE(os.stat(built_v2["key_file"]).st_mode) == 0o600
    for t in (GW, TR):
        tgz = os.path.join(dist, t + ".tgz")
        assert stat.S_IMODE(os.stat(tgz).st_mode) == 0o600
        sha = hashlib.sha256(open(tgz, "rb").read()).hexdigest()
        assert open(tgz + ".sha256").read().split() == [sha, t + ".tgz"] and sha in built_v2["out"]


@pytest.mark.parametrize("t", [GW, TR])
def test_every_file_is_in_the_manifest_and_version_says_v2(built_v2, t):  # noqa: F811
    key = built_v2["key"]
    with tarfile.open(os.path.join(built_v2["dist"], t + ".tgz")) as tf:
        files = {m.name[len(t) + 1:]: hashlib.sha256(tf.extractfile(m).read()).hexdigest() for m in tf.getmembers() if m.isfile()}
        man = tf.extractfile("%s/MANIFEST.sha256" % t).read().decode()
        ver = tf.extractfile("%s/VERSION" % t).read().decode()
    listed = {}
    for ln in man.splitlines():
        h, f = ln.split("  ", 1)
        listed[f[2:] if f.startswith("./") else f] = h
    files.pop("MANIFEST.sha256")
    assert listed == files, set(listed) ^ set(files)
    assert key not in man and key not in ver
    assert ver.startswith(t + " v2 ") and hashlib.sha256(key.encode()).hexdigest()[:8] in ver
    assert not any("__pycache__" in f or f.endswith(".pyc") for f in files)
    for f, mode in ((m.name, m.mode) for m in tarfile.open(os.path.join(built_v2["dist"], t + ".tgz")).getmembers() if m.name.endswith(".sh") and m.name.count("/") == 1):      # top-level scripts (lib/*.sh are sourced)
        assert mode & 0o100, f


def test_trial_v2_contents(built_v2):  # noqa: F811
    with tarfile.open(os.path.join(built_v2["dist"], TR + ".tgz")) as tf:
        names = {n[len(TR) + 1:] for n in tf.getnames()}
        svc = tf.extractfile("%s/payload/de-app/audit/service.py" % TR).read().decode()
    for need in ("apply.sh", "start.sh", "wait.sh", "switch-llm_v2.sh", "rollback-medgemma-1214_v2.sh", "lib/de_health_v2.sh", "lib/mg_verify_v2.py",
                 "lib/result_v2.py", "lib/mg_conn_v1.py", "lib/synth_v1.sh", "RUNBOOK.md", "README.md", "secret/local_llm_key",
                 "payload/de-app/core/config.py", "payload/de-app/audit/service.py", "payload/de-build/Dockerfile"):
        assert need in names, need
    for gone in ("switch-llm_v1.sh", "rollback-medgemma-1214_v1.sh", "lib/mg_verify_v1.py", "lib/result_v1.py"):
        assert gone not in names, gone
    assert "sanitize_audit_entry" in svc


def test_gw_v2_contents(built_v2):  # noqa: F811
    with tarfile.open(os.path.join(built_v2["dist"], GW + ".tgz")) as tf:
        names = {n[len(GW) + 1:] for n in tf.getnames()}
        gw_pkg = tf.extractfile("%s/mg_gateway_v1.py" % GW).read()
    for need in ("mg_gateway_v1.py", "probe-caps_v1.py", "apply-gw_v2.sh", "py3-select_v2.sh", "stop-gw_v1.sh", "rollback-gw_v1.sh",
                 "RUNBOOK.md", "README.md", "secret/gw.key"):
        assert need in names, need
    assert "apply-gw_v1.sh" not in names
    assert gw_pkg == open(os.path.join(PKG, "gw-32gb_v1", "mg_gateway_v1.py"), "rb").read()      # the gateway program itself is unchanged


def test_build_v2_with_the_real_de_source_carries_the_sanitizer(tmp_path):
    p, base = build({"DE_SRC_DIR": REAL_DE}, tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    key = open(str(base / "secrets" / "gw.key")).read().strip()
    assert key not in p.stdout + p.stderr
    with tarfile.open(str(base / "dist" / (TR + ".tgz"))) as tf:
        svc = tf.extractfile("%s/payload/de-app/audit/service.py" % TR).read().decode()
        guard = tf.extractfile("%s/payload/de-app/privacy/disclosure_guard.py" % TR).read().decode()
        cfg = tf.extractfile("%s/payload/de-app/core/config.py" % TR).read().decode()
    assert "def sanitize_audit_entry" in svc and "def scrub_audit_value" in guard and "def scrub_audit_text" in guard
    assert "local_openai" in cfg


def test_build_v2_refuses_overwrite_and_reuses_key(built_v2, tmp_path):  # noqa: F811
    env = dict(os.environ, W=built_v2["base"], OUT=built_v2["dist"], KEY_FILE=built_v2["key_file"], DE_SRC_DIR=built_v2["src"], TMPDIR=str(tmp_path))
    before = open(os.path.join(built_v2["dist"], GW + ".tgz"), "rb").read()
    p = subprocess.run(["bash", BUILD_V2], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode != 0 and "not overwriting" in p.stderr
    assert open(os.path.join(built_v2["dist"], GW + ".tgz"), "rb").read() == before
    out2 = str(tmp_path / "dist2")
    p = subprocess.run(["bash", BUILD_V2], env=dict(env, OUT=out2), capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "reusing the shared key" in p.stdout and built_v2["key"] not in p.stdout + p.stderr
    with tarfile.open(os.path.join(out2, TR + ".tgz")) as tf:
        assert tf.extractfile("%s/secret/local_llm_key" % TR).read().strip().decode() == built_v2["key"]
    assert not [d for d in os.listdir(str(tmp_path)) if d.startswith("mg1214-build.")]


def test_build_v2_refuses_a_payload_without_the_sanitizer(tmp_path):
    src = fake_de_src_v2(str(tmp_path / "src"), with_sanitizer=False)
    p, base = build({"DE_SRC_DIR": src}, tmp_path)
    assert p.returncode != 0 and "no audit-view sanitizer" in p.stderr
    assert not os.path.exists(str(base / "dist"))
    p, base = build({"DE_SRC_DIR": src, "ALLOW_NO_LOCAL": "1"}, tmp_path, name="b2")
    assert p.returncode == 0 and "WARNING: payload without the audit-view sanitizer" in p.stdout


def test_build_v2_refuses_a_payload_without_the_local_provider(tmp_path):
    src = fake_de_src_v2(str(tmp_path / "src"), with_local=False)
    p, base = build({"DE_SRC_DIR": src}, tmp_path)
    assert p.returncode != 0 and "no local_openai provider" in p.stderr


# ------------------------------------------------------------------------------------------------ zsh-hostile constructs
def unquoted_segments(text, skip_heredocs=True):
    """(line_no, unquoted text) pieces of a shell text: quotes, $(...)-free escapes, # comments and heredoc bodies removed."""
    out, i, n, line, cur = [], 0, len(text), 1, []
    pending_heredocs = []
    q = None
    while i < n:
        c = text[i]
        if q == "'":
            if c == "'":
                q = None
            elif c == "\n":
                line += 1
            i += 1
            continue
        if q == '"':
            if c == "\\":
                i += 2
                continue
            if c == '"':
                q = None
            elif c == "\n":
                line += 1
            i += 1
            continue
        if c in "'\"":
            q = c
            cur.append(" ")
            i += 1
            continue
        if c == "\\":
            cur.append(" ")
            i += 2
            continue
        if c == "#" and (not cur or cur[-1] in " \t;&|(") and (i == 0 or text[i - 1] in " \t\n;&|("):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "\n":
            seg = "".join(cur)
            out.append((line, seg))
            if skip_heredocs:
                pending_heredocs += re.findall(r"<<-?\s*([A-Za-z_][A-Za-z0-9_]*)", seg)
            cur = []
            line += 1
            i += 1
            while pending_heredocs:                     # skip the heredoc bodies (quoted markers were blanked: match the bare word)
                end = pending_heredocs.pop(0)
                while i < n:
                    j = text.find("\n", i)
                    body_line = text[i:] if j < 0 else text[i:j]
                    i = n if j < 0 else j + 1
                    line += 1
                    if body_line.strip() == end:
                        break
            continue
        cur.append(c)
        i += 1
    if cur:
        out.append((line, "".join(cur)))
    return out


def heredoc_markers_unquoted(text):
    # quoted heredoc markers (<<'EOF' / <<"EOF") are blanked by the quote removal: re-insert them so the body is skipped
    return re.sub(r"<<(-?)\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", r"<<\1\2", text)


def zsh_script_problems(text):
    bad = []
    for ln, seg in unquoted_segments(heredoc_markers_unquoted(text)):
        s = re.sub(r"\$\(\([^)]*\)\)", " ", seg)        # arithmetic $(( a == b )) is fine in zsh too
        if "==" in s:
            bad.append((ln, "==", seg.strip()))
        if re.search(r"(^|[\s;&|(])=[A-Za-z0-9_/~.-]", s):
            bad.append((ln, "=word", seg.strip()))
    return bad


def zsh_doc_problems(cmd):
    bad = []
    for ln, seg in unquoted_segments(cmd, skip_heredocs=False):
        if "==" in seg:
            bad.append((ln, "==", seg))
        if re.search(r"(^|\s)=\S", seg):
            bad.append((ln, "=word", seg))
        if "!" in seg:
            bad.append((ln, "!", seg))
        if re.search(r"[*?\[]", seg):
            bad.append((ln, "glob", seg))
    for ln, raw in enumerate(cmd.splitlines(), 1):         # interactivecomments is off in zsh: a '#' word would be passed as an argument
        if re.search(r"(^|\s)#", re.sub(r"'[^']*'|\"[^\"]*\"", " ", raw)):
            bad.append((ln, "# comment", raw))
    return bad


def doc_bash_blocks(path):
    text = open(path, encoding="utf-8").read()
    return [m.group(1) for m in re.finditer(r"```(?:bash|sh|zsh)\n(.*?)```", text, re.S)]


@pytest.mark.parametrize("path", V2_SCRIPTS, ids=lambda p: os.path.relpath(p, PKG))
def test_v2_script_bash_n(path):
    p = subprocess.run(["bash", "-n", path], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


@pytest.mark.parametrize("path", V2_SCRIPTS, ids=lambda p: os.path.relpath(p, PKG))
def test_v2_script_has_no_zsh_hostile_construct(path):
    assert zsh_script_problems(open(path).read()) == []


@pytest.mark.parametrize("path", V2_DOCS, ids=lambda p: os.path.relpath(p, PKG))
def test_v2_doc_commands_are_zsh_safe(path):
    blocks = doc_bash_blocks(path)
    bad = [(b, p) for b in blocks for p in zsh_doc_problems(b)]
    assert bad == []


def test_v2_runbooks_document_the_one_line_command():
    tr = open(os.path.join(PKG, "trial-16gb_v2", "RUNBOOK.md"), encoding="utf-8").read()
    assert ('cd ~ && echo "<SHA256>  deploy-medgemma-trial_v2.tgz" | shasum -a 256 -c - && tar xzf deploy-medgemma-trial_v2.tgz && '
            'DRY_RUN=1 /bin/bash deploy-medgemma-trial_v2/apply.sh && /bin/bash deploy-medgemma-trial_v2/start.sh && '
            '/bin/bash deploy-medgemma-trial_v2/wait.sh 420') in tr
    for word in ("rollback-medgemma-1214_v2.sh", "switch-llm_v2.sh azure", "checks_failed", "tools", "health", "leftovers", "timings_ms"):
        assert word in tr, word
    gw = open(os.path.join(PKG, "gw-32gb_v2", "RUNBOOK.md"), encoding="utf-8").read()
    assert "apply-gw_v2.sh" in gw and "--self-test" not in gw and "apply-gw_v1.sh" not in gw.split("## 5.")[0]


def test_the_checkers_catch_what_they_should():
    """inversion: the checkers flag the constructs they exist for"""
    assert zsh_script_problems('if [ "$a" == b ]; then :; fi\n')
    assert zsh_script_problems("x=1; echo =foo\n")
    assert not zsh_script_problems('echo "a == b"; # x == y\ncat <<EOF\n a == b\nEOF\necho $(( 1 == 1 ))\n')
    assert not zsh_script_problems("python3 - <<'PY'\nif a == b: pass\nPY\n")
    for bad in ("ls *.tgz", "echo hi  # note", "echo hi!", "[ a == b ]", "echo =x"):
        assert zsh_doc_problems(bad), bad
    assert not zsh_doc_problems('cd ~ && echo "<SHA256>  x.tgz" | shasum -a 256 -c - && PY3="$HOME/a" /bin/bash x.sh')
