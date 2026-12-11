"""patch_app.py: insert-only anchor patches.  The patched files in the repo == patcher(v1.6.1 base); remove restores the base bit-exactly; idempotent; a missing anchor changes nothing."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / "deploy" / "login-audit-package" / "patch_app.py"
BASE = Path(__file__).resolve().parent / "fixtures" / "base_v161"
CASES = [("sidecar-app", "app.py", "deploy/access-control/sidecar/app.py"), ("audit-tool", "audit_tool.py", "deploy/access-control/sidecar/tools/audit_tool.py"),
         ("de-main", "main.py", "services/digital-employee/app/main.py"), ("nginx-server", "server.inc", "deploy/access-control/nginx/server.inc")]


def run(*a):
    return subprocess.run([sys.executable, str(PATCH), *a], capture_output=True, text=True)


@pytest.mark.parametrize("kind,name,repo", CASES)
def test_repo_file_is_patcher_output_of_the_v161_base(tmp_path, kind, name, repo):
    f = tmp_path / name; shutil.copy(BASE / name, f)
    assert run("apply", kind, str(f)).returncode == 0
    assert f.read_bytes() == (ROOT / repo).read_bytes()
    assert run("check", kind, str(f)).returncode == 0
    before = f.read_bytes(); r = run("apply", kind, str(f)); assert "no change" in r.stdout and f.read_bytes() == before         # idempotent
    assert run("remove", kind, str(f)).returncode == 0 and f.read_bytes() == (BASE / name).read_bytes()                              # bit-exact removal
    assert run("check", kind, str(f)).returncode == 1


@pytest.mark.parametrize("kind,name,repo", CASES)
def test_changed_anchor_fails_without_touching_the_file(tmp_path, kind, name, repo):
    f = tmp_path / name; txt = (BASE / name).read_text(encoding="utf-8")
    anchor = {"sidecar-app": "import guard_client\n", "audit-tool": "def map_legacy(ev):", "de-main": "app.include_router(guard_machine_router)", "nginx-server": "location @acl_401 {"}[kind]
    # break exactly one anchor of the kind (the first patch whose anchor text contains the marker word)
    broken = txt.replace({"sidecar-app": "import guard_client\n", "audit-tool": '    skip = {"who", "source"', "de-main": "from app.api.guard_routes import", "nginx-server": "    return 401 '{\"error\":\"unauthorized\",\"reason\":\"$acl_reason\""}[kind], "# changed upstream\n", 1)
    f.write_text(broken, encoding="utf-8")
    r = run("apply", kind, str(f))
    assert r.returncode != 0 and "anchor" in (r.stderr + r.stdout) and f.read_text(encoding="utf-8") == broken


def test_patch_survives_a_guardrails_style_change_elsewhere_in_the_file(tmp_path):
    """a later guardrails package changes other parts of app.py: the hooks still apply (that is why this is not a whole-file copy)"""
    f = tmp_path / "app.py"; txt = (BASE / "app.py").read_text(encoding="utf-8") + "\n# appended by a later package\n"
    f.write_text(txt, encoding="utf-8")
    assert run("apply", "sidecar-app", str(f)).returncode == 0 and "# appended by a later package" in f.read_text(encoding="utf-8")
    assert run("remove", "sidecar-app", str(f)).returncode == 0 and f.read_text(encoding="utf-8") == txt


# ───────────── de-store-purpose (v1.0.3): replacement hook for guardrails/store.py ─────────────
GR_TGZ = [Path("/workspace/llm-judge/out/deploy-guardrails-v1.6.1.tgz"), Path("/workspace/llm-judge/out/deploy-guardrails-v1.6.2.tgz")]


def _store_variants(tmp_path):
    yield "fixture", (BASE / "store.py").read_bytes()
    import tarfile
    for t in GR_TGZ:
        if t.exists():
            with tarfile.open(t) as tf:
                m = next(x for x in tf.getmembers() if x.name.endswith("digital-employee-app/app/guardrails/store.py"))
                yield t.name, tf.extractfile(m).read()


def test_store_purpose_hook_roundtrip_idempotent_bit_exact_on_base_and_real_guardrails_tgz(tmp_path):
    seen = 0
    for name, data in _store_variants(tmp_path):
        f = tmp_path / ("store_%s.py" % name); f.write_bytes(data); seen += 1
        assert b'purpose="SECURITY"' in data
        assert run("check", "de-store-purpose", str(f)).stdout.strip() == "store-purpose=absent"
        assert run("apply", "de-store-purpose", str(f)).returncode == 0
        txt = f.read_text(); assert 'purpose="QA"' in txt and 'purpose="SECURITY"' not in txt and txt.count("[login-audit:store-purpose]") == 1
        assert len(txt.splitlines()) == len(data.decode().splitlines())               # one line rewritten, none added
        compile(txt, name, "exec")                                                    # still valid python
        assert run("check", "de-store-purpose", str(f)).returncode == 0
        before = f.read_bytes(); assert "no change" in run("apply", "de-store-purpose", str(f)).stdout and f.read_bytes() == before     # idempotent
        assert run("remove", "de-store-purpose", str(f)).returncode == 0 and f.read_bytes() == data                                       # bit-exact removal
        assert run("remove", "de-store-purpose", str(f)).returncode == 0 and f.read_bytes() == data                                       # remove twice = no-op
    assert seen >= 1


def test_store_purpose_upstream_fixed_is_skipped_with_info_and_counts_as_in_place(tmp_path):
    f = tmp_path / "store.py"; f.write_text((BASE / "store.py").read_text().replace('purpose="SECURITY"', 'purpose="QA"'))
    before = f.read_bytes()
    assert run("check", "de-store-purpose", str(f)).stdout.strip() == "store-purpose=upstream-fixed" and run("check", "de-store-purpose", str(f)).returncode == 0
    r = run("apply", "de-store-purpose", str(f)); assert r.returncode == 0 and "upstream already fixed" in r.stdout and f.read_bytes() == before
    assert run("remove", "de-store-purpose", str(f)).returncode == 0 and f.read_bytes() == before                      # never "un-fixes" an upstream fix


def test_store_purpose_changed_shape_fails_without_touching_the_file(tmp_path):
    f = tmp_path / "store.py"; f.write_text((BASE / "store.py").read_text().replace("reason_code=kind, purpose=", "reason_code=kind,  purpose="))
    before = f.read_bytes()
    assert run("check", "de-store-purpose", str(f)).returncode == 1 and run("apply", "de-store-purpose", str(f)).returncode != 0 and f.read_bytes() == before


# fix_spool_purpose.py (runs in the api container; here: against a temp spool)
SPOOL = ROOT / "deploy" / "login-audit-package" / "fix_spool_purpose.py"


def _spool(path, *a, env=None):
    import os
    return subprocess.run([sys.executable, str(SPOOL), *a, str(path)] if "--nopath" not in a else [sys.executable, str(SPOOL)], capture_output=True, text=True, env=env or os.environ.copy())


def test_spool_poison_rows_get_purpose_qa_everything_else_kept(tmp_path):
    import json, os
    sp = tmp_path / "spool.jsonl"
    rows = [{"seq": 1, "action": "GUARD_STRIKE", "purpose": "SECURITY", "detail": {"k": "v"}}, {"seq": 2, "action": "DE_TEMPLATE", "purpose": "REPORTING"}, {"seq": 3, "action": "DE_AUTH"},
            {"seq": 4, "action": "GUARD_STRIKE", "purpose": "SECURITY"}, {"seq": 5, "purpose": "", "x": "中文"}]
    sp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows[:3]) + "\nthis is not json\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in rows[3:]) + "\n")
    os.chmod(sp, 0o600); ino = sp.stat().st_ino
    r = _spool(sp, "--check"); assert "poisoned=2" in r.stdout and "fixed=0" in r.stdout and json.loads(sp.read_text().splitlines()[0])["purpose"] == "SECURITY"       # --check writes nothing
    r = _spool(sp); assert r.returncode == 0 and "poisoned=2" in r.stdout and "fixed=2" in r.stdout and "SECURITY" in r.stdout
    lines = sp.read_text().splitlines()
    assert lines[3] == "this is not json" and len(lines) == 6
    got = [json.loads(x) for x in lines[:3] + lines[4:]]
    exp = [dict(rows[0], purpose="QA"), rows[1], rows[2], dict(rows[3], purpose="QA"), rows[4]]
    assert got == exp and [list(a) for a in got] == [list(a) for a in exp]                                         # order of rows AND of keys, untouched fields
    assert oct(sp.stat().st_mode & 0o777) == "0o600" and sp.stat().st_ino == ino and sp.read_text().endswith("\n")
    again = _spool(sp); assert "poisoned=0" in again.stdout


def test_spool_missing_or_empty_is_fine_and_env_path_is_used(tmp_path):
    import os
    assert "spool: none" in _spool(tmp_path / "nope.jsonl").stdout
    (tmp_path / "e.jsonl").write_text(""); assert "spool: none" in _spool(tmp_path / "e.jsonl").stdout
    (tmp_path / "s.jsonl").write_text('{"purpose":"SECURITY"}\n')
    env = dict(os.environ, OE_AUDIT_SPOOL_FILE=str(tmp_path / "s.jsonl"))
    assert "fixed=1" in _spool(None, "--nopath", env=env).stdout and '"QA"' in (tmp_path / "s.jsonl").read_text()


def test_spool_fix_unblocks_the_real_de_flush_logic(tmp_path):
    """the DE re-sends the WHOLE spool each time: one row violating the CHECK fails the batch.  Model audit.events' CHECK and run the real _flush_spool against it."""
    import json, os
    sys.path.insert(0, str(ROOT / "services" / "digital-employee"))
    from app.audit.oe_audit import OeAuditWriter   # noqa: WPS433
    ok = {"REGISTRATION", "RESULT_ENTRY", "VALIDATION", "REPORTING", "QA", "UNSPECIFIED", "BREAK_GLASS"}
    sent = []

    class W(OeAuditWriter):
        def __init__(self, spool):
            self.spool = spool
        def _send(self, events):
            if any(e.get("purpose", "UNSPECIFIED") not in ok for e in events): raise RuntimeError("check violation")
            sent.extend(events)
    sp = tmp_path / "s.jsonl"; sp.write_text('{"a":1,"purpose":"SECURITY"}\n{"a":2,"purpose":"REPORTING"}\n')
    w = W(str(sp))
    with pytest.raises(RuntimeError): w._flush_spool()
    assert _spool(sp).returncode == 0
    w._flush_spool(); assert [e["a"] for e in sent] == [1, 2] and sp.stat().st_size == 0
