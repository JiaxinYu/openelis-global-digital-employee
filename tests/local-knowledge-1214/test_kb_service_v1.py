"""kb_service_v1.py (the KB service on the 32GB Mac) against a KB built from the SYNTHETIC guideline fixture, 127.0.0.1 only; plus the whole localhost chain
DE tool (LOCAL_KB_MODE=remote) -> mg_gateway_kb_v1.py --enable-kb -> kb_service_v1.py -> SQLite.  No CLSI text, no network host."""
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
import time

import pytest

from helpers_v1 import KEY, REPO, call, free_port, start_gateway_kb, write

KB_PY = os.path.join(REPO, "deploy", "local-knowledge-1214", "kb-32gb_v1", "kb_service_v1.py")
CORE = os.path.join(REPO, "services", "digital-employee", "app", "llm", "kb_core.py")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, rel))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


GEN = _load("_kbs_make_synthetic_m100_v1", "tests/fixtures/local_kb/make_synthetic_m100_v1.py")
ING = _load("_kbs_ingest_pdf_v1", "tools/guideline_kb/ingest_pdf_v1.py")


@pytest.fixture(scope="module")
def kb_db(tmp_path_factory):
    out = str(tmp_path_factory.mktemp("kbs") / "guideline_kb_v1.sqlite")
    for i, (key, status) in enumerate((("27", "superseded"), ("30", "current"))):
        e = GEN.EDITIONS[key]
        args = ["--pdf", e["file"], "--doc-id", "SYN-M100", "--title", "Synthetic guideline", "--edition", e["edition"], "--year", str(e["year"]),
                "--status", status, "--out", out] + (["--append"] if i else [])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert ING.main(args, pages=["\n".join(p) for p in GEN.pages_for(key)]) == 0
    return out


def _wait(port, proc):
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return
        except OSError:
            if proc.poll() is not None:
                break
            time.sleep(0.05)
    proc.kill()
    raise RuntimeError("kb service did not start: %s" % proc.stderr.read())


@pytest.fixture
def kb_service(kb_db, tmp_path):
    procs = []

    def _start(*extra):
        port = free_port()
        log = str(tmp_path / "kb.log")
        p = subprocess.Popen([sys.executable, KB_PY, "--db", kb_db, "--port", str(port), "--log-file", log, *extra],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        procs.append(p)
        _wait(port, p)
        return "http://127.0.0.1:%d" % port, log

    yield _start
    for p in procs:
        p.terminate()
        p.wait(10)


def test_self_test_passes():
    r = subprocess.run([sys.executable, KB_PY, "--self-test"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "SELF-TEST OK" in r.stdout


def test_search_newest_wins_edition_filter_and_superseded_flag(kb_service):
    url, _log = kb_service()
    s, b, _h = call(url, "POST", "/v1/kb/search", key=None, body={"query": "Fakecillin Pseudomonas-like organism", "top_k": 2})
    j = json.loads(b)
    assert s == 200 and j["status"] == "ok" and not j["superseded"] and j["results"][0]["zone"]["S"] == ">=22"
    assert j["results"][0]["citation"] == "SYN M100 Synthetic 30th ed. (2020), Table 2B-1, p. 4" and len(j["results"]) == 2
    s, b, _h = call(url, "POST", "/v1/kb/search", key=None, body={"query": "Fakecillin Pseudomonas-like organism", "edition": "27th ed."})
    j = json.loads(b)
    assert j["superseded"] and j["results"][0]["zone"]["S"] == ">=21" and j["results"][0]["status"] == "superseded"
    s, b, _h = call(url, "POST", "/v1/kb/search", key=None, body={"query": "nonexistentdrug zone"})
    assert s == 200 and json.loads(b)["status"] == "empty"


def test_superseded_flag_from_the_command_line(kb_service):
    url, _log = kb_service("--superseded", "SYN-M100:30th ed.")
    j = json.loads(call(url, "POST", "/v1/kb/search", key=None, body={"query": "Fakecillin"})[1])
    assert j["superseded"] and j["editions_used"][0]["edition"] == "Synthetic 30th ed."


@pytest.mark.parametrize("body,code", [({"query": "x" * 301}, "query_too_long"), ({"query": ""}, "query_required"), ({"query": "a", "top_k": 9}, "bad_top_k"),
                                       ({"query": "a", "top_k": True}, "bad_top_k"), ({"query": "a", "edition": "e" * 65}, "bad_edition"),
                                       ({"query": "a", "doc_id": 5}, "bad_doc_id"), (["query"], "bad_request")])
def test_input_limits(kb_service, body, code):
    url, _log = kb_service()
    s, b, _h = call(url, "POST", "/v1/kb/search", key=None, body=body)
    assert s == 400 and json.loads(b)["error"]["code"] == code


def test_body_limit_methods_and_unknown_routes(kb_service):
    url, _log = kb_service()
    assert call(url, "POST", "/v1/kb/search", key=None, raw=b"{" + b" " * (16 * 1024) + b"}")[0] in (413, 0)
    assert call(url, "POST", "/v1/kb/search", key=None, raw=b"not json")[0] == 400
    assert call(url, "GET", "/v1/kb/search", key=None)[0] == 405
    assert call(url, "POST", "/v1/kb/meta", key=None, body={})[0] == 405
    for path in ("/", "/v1/models", "/v1/kb/search/../meta", "/v1/kb/admin"):
        assert call(url, "GET", path, key=None)[0] in (404, 405)


def test_meta_has_editions_and_counts_but_no_text(kb_service):
    url, _log = kb_service()
    s, b, _h = call(url, "GET", "/v1/kb/meta", key=None)
    j = json.loads(b)
    assert s == 200 and [(d["edition"], d["status"]) for d in j["docs"]] == [("Synthetic 27th ed.", "superseded"), ("Synthetic 30th ed.", "current")]
    assert b"Fakecillin" not in b and b"Synthetic comment" not in b and j["docs"][0]["chunks"]["table_row"] == 10


def test_log_has_no_query_text(kb_service):
    url, log = kb_service()
    call(url, "POST", "/v1/kb/search", key=None, body={"query": "Fakecillin Pseudomonas-like organism"})
    call(url, "GET", "/v1/kb/meta", key=None)
    time.sleep(0.2)
    text = open(log, encoding="utf-8").read()
    assert text.count("\n") == 2 and "Fakecillin" not in text and "/v1/kb/search" in text


@pytest.mark.parametrize("extra", [["--bind", "0.0.0.0"], ["--bind", "100.80.13.64"], ["--embed-url", "http://192.168.1.5:11711", "--embed-model", "m"]])
def test_refuses_non_loopback(kb_db, extra):
    r = subprocess.run([sys.executable, KB_PY, "--db", kb_db, "--port", str(free_port()), *extra], capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "STOP" in r.stderr


def test_missing_db_refuses_to_start(tmp_path):
    r = subprocess.run([sys.executable, KB_PY, "--db", str(tmp_path / "none_v1.sqlite"), "--port", str(free_port())], capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "not available" in r.stderr


def test_db_file_is_not_modified_by_the_service(kb_db, kb_service):
    before = open(kb_db, "rb").read()
    url, _log = kb_service()
    for _ in range(3):
        call(url, "POST", "/v1/kb/search", key=None, body={"query": "Testomycin"})
    assert open(kb_db, "rb").read() == before


# ---------------------------------------------------------------------------------------------------------------- the whole chain on localhost
def test_chain_de_tool_to_gateway_to_kb_service(kb_service, tmp_path, stub_omlx):
    pytest.importorskip("pydantic")
    pytest.importorskip("httpx")
    sys.path.insert(0, os.path.join(REPO, "services", "digital-employee"))
    from types import SimpleNamespace

    from app.llm import local_kb as lk
    kb_url, _log = kb_service()
    kf = str(tmp_path / "gw.key")
    write(kf, KEY + "\n", 0o600)
    gw, gw_url = start_gateway_kb(kf, stub_omlx.url, kb_upstream=kb_url, extra=["--enable-kb"], log_file=str(tmp_path / "gw.log"))
    try:
        de_key = str(tmp_path / "local_llm_key")
        write(de_key, KEY + "\n", 0o600)
        s = SimpleNamespace(local_kb_enabled=True, local_kb_mode="remote", local_kb_url=gw_url, local_kb_key_file="", local_llm_api_key_file=de_key,
                            local_kb_db_path="", local_kb_top_k=3, local_kb_timeout_seconds=20.0, local_kb_superseded="", local_kb_embed_url="",
                            local_kb_embed_model="", local_kb_rerank_model="")
        lk.set_transport_for_tests(None)
        out = asyncio.run(lk.run(s, {"query": "Fakecillin Pseudomonas-like organism", "edition": "27th ed."}))
        assert out.status == "ok" and out.superseded and out.items[0]["zone"]["S"] == ">=21"
        lead, card = lk.render(out, False)
        assert card.startswith("⚠") and "SYN M100 Synthetic 27th ed. (2017), Table 2B-1, p. 4" in card
        bad = asyncio.run(lk.run(SimpleNamespace(**{**s.__dict__, "local_llm_api_key_file": str(tmp_path / "missing")}), {"query": "Fakecillin"}))
        assert bad.status == "unavailable" and bad.reason == "auth"                           # no key -> the gateway answers 401
        gwlog = open(str(tmp_path / "gw.log"), encoding="utf-8").read()
        assert "Fakecillin" not in gwlog and KEY not in gwlog
    finally:
        gw.terminate()
        gw.wait(10)
