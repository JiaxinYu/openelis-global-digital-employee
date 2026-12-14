"""mg_gateway_kb_v1.py against localhost stubs (oMLX + KB service), bound to 127.0.0.1.  Synthetic data only."""
import ast
import json
import subprocess
import sys
import threading
import time

import pytest

from helpers_v1 import (CHAT_MODEL, EMBED_MODEL, GW_KB_PY, KEY, RERANK_MODEL, SECRET_MARKER, call, ecode, free_port,
                        start_gateway_kb)

ALL_ON = ("--enable-embeddings", "--enable-rerank", "--enable-kb")
NEW_ROUTES = [("POST", "/v1/embeddings", {"input": "synthetic"}), ("POST", "/v1/rerank", {"query": "q", "documents": ["a"]}),
              ("POST", "/v1/kb/search", {"query": "synthetic"}), ("GET", "/v1/kb/meta", None)]


def test_new_routes_off_by_default_like_unknown_path(kb_gateway, stub_omlx, stub_kb):
    url = kb_gateway()
    unknown = call(url, "POST", "/v1/unknown-route", body={"x": 1})
    for m, p, body in NEW_ROUTES:
        s, b, _ = call(url, m, p, body=body)
        assert (s, b) == (unknown[0], unknown[1]) == (404, b'{"error":{"code":"not_found"}}'), p
        assert call(url, m, p, key=None, body=body)[0] == 401
    assert stub_kb.paths == [] and not any(p.startswith("/v1/embeddings") or p.startswith("/v1/rerank") for _, p in stub_omlx.paths)
    s, b, _ = call(url, "GET", "/health-lite")
    assert json.loads(b) == {"ok": True, "upstream": True}


def test_each_flag_enables_only_its_routes(kb_gateway):
    for flag, on in (("--enable-embeddings", {"/v1/embeddings"}), ("--enable-rerank", {"/v1/rerank"}),
                     ("--enable-kb", {"/v1/kb/search", "/v1/kb/meta"})):
        url = kb_gateway(flag)
        for m, p, body in NEW_ROUTES:
            s = call(url, m, p, body=body)[0]
            assert (s == 200) if p in on else (s == 404), (flag, p, s)


def test_auth_required_on_new_routes(kb_gateway, stub_omlx, stub_kb):
    url = kb_gateway(*ALL_ON)
    for m, p, body in NEW_ROUTES:
        for key in (None, "f" * 64, KEY[:-1]):
            s, b, h = call(url, m, p, key=key, body=body)
            assert s == 401 and ecode(b) == "unauthorized" and KEY.encode() not in b
        s, b, h = call(url, m, p, key=None, body=body, headers={"Authorization": "Basic " + KEY})
        assert s == 401
    assert stub_kb.paths == [] and stub_omlx.bodies == []


def test_wrong_method_405(kb_gateway):
    url = kb_gateway(*ALL_ON)
    assert call(url, "GET", "/v1/embeddings")[0] == 405
    assert call(url, "GET", "/v1/rerank")[0] == 405
    assert call(url, "GET", "/v1/kb/search")[0] == 405
    s, b, h = call(url, "POST", "/v1/kb/meta", body={})
    assert s == 405 and h.get("allow") == "GET"
    assert call(url, "DELETE", "/v1/kb/search")[0] == 405


def test_embeddings_model_forced_and_fields_stripped(kb_gateway, stub_omlx):
    url = kb_gateway("--enable-embeddings")
    s, b, _ = call(url, "POST", "/v1/embeddings", body={"model": "other-model", "input": ["synthetic a", "synthetic b"],
                                                         "encoding_format": "float", "dimensions": 16, "user": "u", "extra": 1})
    assert s == 200 and len(json.loads(b)["data"]) == 2
    assert stub_omlx.bodies[-1] == {"model": EMBED_MODEL, "input": ["synthetic a", "synthetic b"], "encoding_format": "float", "dimensions": 16}
    assert stub_omlx.paths[-1] == ("POST", "/v1/embeddings")


def test_embed_model_flag(kb_gateway, stub_omlx):
    url = kb_gateway("--enable-embeddings", "--embed-model", "synthetic-embed-x")
    call(url, "POST", "/v1/embeddings", body={"input": "synthetic"})
    assert stub_omlx.bodies[-1]["model"] == "synthetic-embed-x"


@pytest.mark.parametrize("body,code", [
    ({"input": "x" * 8001}, "input_too_long"),
    ({"input": ["ok", "x" * 8001]}, "input_too_long"),
    ({"input": ["x"] * 65}, "too_many_inputs"),
    ({"input": []}, "bad_input"),
    ({"input": ""}, "bad_input"),
    ({"input": [1, 2, 3]}, "bad_input"),
    ({"input": {"a": 1}}, "bad_input"),
    ({"other": "x"}, "bad_input"),
    ({"input": "x", "encoding_format": "base64"}, "bad_encoding_format"),
    ({"input": "x", "dimensions": 0}, "bad_dimensions"),
    ({"input": "x", "dimensions": "16"}, "bad_dimensions"),
    ({"input": "x", "dimensions": True}, "bad_dimensions"),
])
def test_embeddings_limits(kb_gateway, stub_omlx, body, code):
    url = kb_gateway("--enable-embeddings")
    s, b, _ = call(url, "POST", "/v1/embeddings", body=body)
    assert s == 400 and ecode(b) == code
    assert stub_omlx.bodies == []


def test_embeddings_boundaries_accepted(kb_gateway, stub_omlx):
    url = kb_gateway("--enable-embeddings")
    assert call(url, "POST", "/v1/embeddings", body={"input": ["x" * 8000] * 64})[0] == 200
    assert len(stub_omlx.bodies[-1]["input"]) == 64


def test_embeddings_body_cap_and_bad_json(kb_gateway, stub_omlx):
    url = kb_gateway("--enable-embeddings")
    s, b, _ = call(url, "POST", "/v1/embeddings", raw=json.dumps({"input": "x", "pad": "y" * (512 * 1024)}).encode())
    assert s in (413, 0)      # 0: the gateway closed before the client finished sending
    assert call(url, "POST", "/v1/embeddings", raw=b"{not json")[0] == 400
    assert call(url, "POST", "/v1/embeddings", body=["x"])[0] == 400
    assert call(url, "POST", "/v1/embeddings", raw=b"")[0] == 400
    assert stub_omlx.bodies == []


def test_rerank_model_forced_docs_normalised(kb_gateway, stub_omlx):
    url = kb_gateway("--enable-rerank")
    s, b, _ = call(url, "POST", "/v1/rerank", body={"model": "x", "query": "synthetic q", "documents": ["a", {"text": "b", "id": 7}],
                                                     "top_n": 2, "return_documents": True})
    assert s == 200 and len(json.loads(b)["results"]) == 2
    assert stub_omlx.bodies[-1] == {"model": RERANK_MODEL, "query": "synthetic q", "documents": ["a", "b"], "top_n": 2}
    url2 = kb_gateway("--enable-rerank", "--rerank-model", "synthetic-rerank-y")
    call(url2, "POST", "/v1/rerank", body={"query": "q", "documents": ["a"]})
    assert stub_omlx.bodies[-1]["model"] == "synthetic-rerank-y" and "top_n" not in stub_omlx.bodies[-1]


@pytest.mark.parametrize("body,code", [
    ({"query": "q" * 2001, "documents": ["a"]}, "query_too_long"),
    ({"query": "", "documents": ["a"]}, "bad_query"),
    ({"documents": ["a"]}, "bad_query"),
    ({"query": "q", "documents": ["a"] * 51}, "too_many_documents"),
    ({"query": "q", "documents": []}, "bad_documents"),
    ({"query": "q", "documents": "a"}, "bad_documents"),
    ({"query": "q", "documents": [{"no": "text"}]}, "bad_documents"),
    ({"query": "q", "documents": [3]}, "bad_documents"),
    ({"query": "q", "documents": ["a" * 4001]}, "document_too_long"),
    ({"query": "q", "documents": [{"text": "a" * 4001}]}, "document_too_long"),
    ({"query": "q", "documents": ["a"], "top_n": 0}, "bad_top_n"),
    ({"query": "q", "documents": ["a"], "top_n": 51}, "bad_top_n"),
    ({"query": "q", "documents": ["a"], "top_n": 2.5}, "bad_top_n"),
])
def test_rerank_limits(kb_gateway, stub_omlx, body, code):
    url = kb_gateway("--enable-rerank")
    s, b, _ = call(url, "POST", "/v1/rerank", body=body)
    assert s == 400 and ecode(b) == code
    assert stub_omlx.bodies == []


def test_rerank_boundaries_accepted(kb_gateway, stub_omlx):
    url = kb_gateway("--enable-rerank")
    assert call(url, "POST", "/v1/rerank", body={"query": "q" * 2000, "documents": ["d" * 4000] * 50, "top_n": 50})[0] == 200


def test_kb_search_forwarded_and_stripped(kb_gateway, stub_kb, stub_omlx):
    url = kb_gateway("--enable-kb")
    s, b, _ = call(url, "POST", "/v1/kb/search", body={"query": "synthetic question", "doc_id": "doc-1", "edition": "2024",
                                                        "top_k": 8, "model": "x", "filters": {"a": 1}, "raw": True})
    assert s == 200 and json.loads(b)["status"] == "ok"
    assert stub_kb.bodies[-1] == {"query": "synthetic question", "doc_id": "doc-1", "edition": "2024", "top_k": 8}
    assert "authorization" not in stub_kb.headers[-1]      # the gateway key / oMLX key never reach the KB service
    s, b, _ = call(url, "GET", "/v1/kb/meta")
    assert s == 200 and json.loads(b)["counts"] == {"chunks": 3}
    assert stub_kb.paths[-1] == ("GET", "/v1/kb/meta")
    assert not any(p.startswith("/v1/kb") for _, p in stub_omlx.paths)
    s, b, _ = call(url, "GET", "/health-lite")
    assert json.loads(b) == {"ok": True, "upstream": True, "kb": True}


@pytest.mark.parametrize("body,code", [
    ({"query": "q" * 301}, "query_too_long"),
    ({"query": ""}, "bad_query"),
    ({"query": "   "}, "bad_query"),
    ({"query": 5}, "bad_query"),
    ({"q": "x"}, "bad_query"),
    ({"query": "q", "top_k": 0}, "bad_top_k"),
    ({"query": "q", "top_k": 9}, "bad_top_k"),
    ({"query": "q", "top_k": "3"}, "bad_top_k"),
    ({"query": "q", "top_k": False}, "bad_top_k"),
    ({"query": "q", "doc_id": "d" * 65}, "bad_doc_id"),
    ({"query": "q", "doc_id": ""}, "bad_doc_id"),
    ({"query": "q", "doc_id": ["a"]}, "bad_doc_id"),
    ({"query": "q", "edition": "e" * 65}, "bad_edition"),
    ({"query": "q", "edition": 2024}, "bad_edition"),
])
def test_kb_search_limits(kb_gateway, stub_kb, body, code):
    url = kb_gateway("--enable-kb")
    s, b, _ = call(url, "POST", "/v1/kb/search", body=body)
    assert s == 400 and ecode(b) == code
    assert stub_kb.bodies == []


def test_kb_search_boundaries_and_body_cap(kb_gateway, stub_kb):
    url = kb_gateway("--enable-kb")
    assert call(url, "POST", "/v1/kb/search", body={"query": "q" * 300, "doc_id": "d" * 64, "edition": "e" * 64, "top_k": 1})[0] == 200
    s, b, _ = call(url, "POST", "/v1/kb/search", raw=json.dumps({"query": "q", "pad": "x" * (16 * 1024)}).encode())
    assert s in (413, 0)
    assert call(url, "POST", "/v1/kb/search", raw=b"[1]")[0] == 400
    assert len(stub_kb.bodies) == 1


def test_length_required(kb_gateway):
    url = kb_gateway("--enable-kb")
    s, b, _ = call(url, "POST", "/v1/kb/search", raw=iter([b'{"query":"q"}']), headers={"Transfer-Encoding": "chunked"})
    assert s == 411 and ecode(b) == "length_required"


def _parallel(url, path, body, n, stagger=0.1):
    res = [None] * n

    def one(i):
        res[i] = call(url, "POST", path, body=body, timeout=30)

    th = []
    for i in range(n):
        t = threading.Thread(target=one, args=(i,))
        t.start()
        th.append(t)
        time.sleep(stagger)
    for t in th:
        t.join()
    return res


def test_aux_gate_busy_429(kb_gateway, stub_kb):
    stub_kb.delay = 1.5
    url = kb_gateway("--enable-kb", "--aux-slots", "1", "--aux-max-queue", "0")
    res = _parallel(url, "/v1/kb/search", {"query": "synthetic"}, 2, stagger=0.3)
    assert sorted(r[0] for r in res) == [200, 429]
    busy = [r for r in res if r[0] == 429][0]
    assert json.loads(busy[1]) == {"error": {"code": "busy"}} and busy[2].get("retry-after")


def test_aux_gate_default_two_inflight(kb_gateway, stub_kb):
    stub_kb.delay = 1.0
    url = kb_gateway("--enable-kb")
    res = _parallel(url, "/v1/kb/search", {"query": "synthetic"}, 6, stagger=0.05)
    assert all(r[0] == 200 for r in res)
    assert stub_kb.max_inflight == 2


def test_aux_gate_separate_from_chat_gate(kb_gateway, stub_omlx, stub_kb):
    """A long chat holds the chat gate; a KB query is still answered at once."""
    stub_omlx.delay = 2.0
    url = kb_gateway("--enable-kb")
    th = threading.Thread(target=call, args=(url, "POST", "/v1/chat/completions"),
                          kwargs={"body": {"messages": [{"role": "user", "content": "ping"}]}})
    th.start()
    time.sleep(0.3)
    t0 = time.time()
    assert call(url, "POST", "/v1/kb/search", body={"query": "synthetic"})[0] == 200
    assert time.time() - t0 < 1.0
    th.join()


def test_aux_timeout_504(kb_gateway, stub_kb):
    stub_kb.delay = 3.0
    url = kb_gateway("--enable-kb", "--aux-timeout", "1")
    t0 = time.time()
    s, b, _ = call(url, "POST", "/v1/kb/search", body={"query": "synthetic"})
    assert s == 504 and ecode(b) == "upstream_timeout"
    assert time.time() - t0 < 2.5


@pytest.mark.parametrize("status,want", [(500, 502), (503, 502), (400, 400), (404, 404), (422, 422), (401, 502)])
def test_upstream_errors_mapped_and_body_never_relayed(kb_gateway, stub_kb, stub_omlx, status, want):
    url = kb_gateway(*ALL_ON)
    stub_kb.status = status
    stub_omlx.status = status
    for path, body in (("/v1/kb/search", {"query": "synthetic"}), ("/v1/embeddings", {"input": "synthetic"}),
                       ("/v1/rerank", {"query": "q", "documents": ["a"]})):
        s, b, _ = call(url, "POST", path, body=body)
        assert s == want and ecode(b) == "upstream_error", (path, s, b)
        assert SECRET_MARKER.encode() not in b and b"detail" not in b


def test_upstream_non_json_and_unreachable(kb_keyfile, stub_omlx, tmp_path):
    stub_omlx.raw_reply = b"<html>not json</html>"
    p, url = start_gateway_kb(kb_keyfile, stub_omlx.url, "http://127.0.0.1:%d" % free_port(), extra=ALL_ON)
    try:
        s, b, _ = call(url, "POST", "/v1/embeddings", body={"input": "synthetic"})
        assert s == 502 and ecode(b) == "upstream_bad_reply" and b"html" not in b
        s, b, _ = call(url, "POST", "/v1/kb/search", body={"query": "synthetic"})
        assert s == 502 and ecode(b) == "upstream_unavailable"
        s, b, _ = call(url, "GET", "/health-lite")
        assert json.loads(b)["kb"] is False
    finally:
        p.terminate()
        p.wait(10)


def test_success_reply_is_reserialised_json(kb_gateway, stub_kb):
    stub_kb.raw_reply = b'{ "status" : "empty",\n  "results": [] }'
    url = kb_gateway("--enable-kb")
    s, b, h = call(url, "POST", "/v1/kb/search", body={"query": "synthetic"})
    assert s == 200 and b == b'{"status":"empty","results":[]}' and h["content-type"] == "application/json"


def test_logs_no_key_no_body(kb_gateway, stub_kb, tmp_path):
    url = kb_gateway(*ALL_ON)
    marker = "SYNTHETIC-KB-QUERY-MARKER-5521"
    call(url, "POST", "/v1/kb/search", key=None, body={"query": marker})
    call(url, "POST", "/v1/kb/search", body={"query": marker, "doc_id": "doc-marker-xyz"})
    call(url, "GET", "/v1/kb/meta")
    call(url, "POST", "/v1/embeddings", body={"input": marker})
    call(url, "POST", "/v1/rerank", body={"query": marker, "documents": [marker]})
    call(url, "POST", "/v1/kb/search", body={"query": "q" * 301})
    call(url, "GET", "/v1/kb/search-x?token=%s" % KEY)
    time.sleep(0.2)
    log = open(str(tmp_path / "gw.log")).read()
    lines = [l for l in log.splitlines() if l]
    assert len(lines) == 7
    for bad in (KEY, "Bearer", "Authorization", marker, "doc-marker-xyz", "synthetic passage", "token=", "search-x", "qqqq"):
        assert bad not in log
    assert [l.split()[3] for l in lines] == ["/v1/kb/search", "/v1/kb/search", "/v1/kb/meta", "/v1/embeddings", "/v1/rerank",
                                             "/v1/kb/search", "other"]
    assert "status=401" in lines[0] and "status=400" in lines[5]


def test_logs_disabled_routes_are_other(kb_gateway, tmp_path):
    url = kb_gateway()
    call(url, "POST", "/v1/kb/search", body={"query": "synthetic"})
    call(url, "POST", "/v1/embeddings", body={"input": "synthetic"})
    time.sleep(0.2)
    log = open(str(tmp_path / "gw.log")).read()
    assert "/v1/kb" not in log and "/v1/embeddings" not in log and log.count(" other ") == 2


def test_v1_behaviour_still_works(kb_gateway, stub_omlx):
    url = kb_gateway(*ALL_ON)
    s, b, h = call(url, "GET", "/v1/models")
    assert s == 200 and [m["id"] for m in json.loads(b)["data"]] == [CHAT_MODEL] and "memory_gb" not in b.decode()
    assert "python" not in h.get("server", "").lower()
    s, b, _ = call(url, "POST", "/v1/chat/completions", body={"model": "other", "messages": [{"role": "user", "content": "ping"}], "max_tokens": 9999})
    assert s == 200 and stub_omlx.bodies[-1]["model"] == CHAT_MODEL and stub_omlx.bodies[-1]["max_tokens"] == 1024
    assert call(url, "GET", "/v1/chat/completions")[0] == 405
    assert call(url, "GET", "/admin")[0] == 404
    assert call(url, "GET", "/v1/models", key=None)[0] == 401


def test_v1_chat_queue_unchanged(kb_gateway, stub_omlx):
    stub_omlx.delay = 1.0
    url = kb_gateway(*ALL_ON)
    res = _parallel(url, "/v1/chat/completions", {"messages": [{"role": "user", "content": "ping"}]}, 5, stagger=0.15)
    assert sorted(r[0] for r in res) == [200, 200, 200, 200, 429]
    assert stub_omlx.max_inflight == 1


@pytest.mark.parametrize("bad", ["http://10.0.0.5:11713", "https://127.0.0.1:11713", "http://kb.example.invalid:11713"])
def test_refuses_non_loopback_kb_upstream(kb_keyfile, bad):
    p = subprocess.run([sys.executable, GW_KB_PY, "--bind", "127.0.0.1", "--port", str(free_port()), "--key-file", kb_keyfile,
                        "--enable-kb", "--kb-upstream", bad], capture_output=True, text=True, timeout=20)
    assert p.returncode == 2 and "kb-upstream" in p.stderr


@pytest.mark.parametrize("ip", ["0.0.0.0", "::", "192.168.1.20", "8.8.8.8"])
def test_refuses_non_tailnet_bind(kb_keyfile, ip):
    p = subprocess.run([sys.executable, GW_KB_PY, "--bind", ip, "--port", str(free_port()), "--key-file", kb_keyfile, "--enable-kb"],
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 2 and "refusing to bind" in p.stderr


def test_banner_fingerprint_and_routes_not_key(kb_keyfile, stub_omlx):
    import hashlib
    p, url = start_gateway_kb(kb_keyfile, stub_omlx.url, extra=("--enable-kb",))
    p.terminate()
    out, err = p.communicate(timeout=10)
    assert hashlib.sha256(KEY.encode()).hexdigest()[:8] in err and KEY not in err + out
    assert "kb_v1" in err and "opt-in routes: kb" in err


def test_version_and_help():
    p = subprocess.run([sys.executable, GW_KB_PY, "--version"], capture_output=True, text=True, timeout=20)
    assert p.stdout.strip() == "mg-gateway kb_v1 (local-knowledge-1214)"
    p = subprocess.run([sys.executable, GW_KB_PY, "--help"], capture_output=True, text=True, timeout=20)
    for f in ("--enable-embeddings", "--enable-rerank", "--enable-kb", "--kb-upstream", "--aux-timeout", "UNVERIFIED"):
        assert f in p.stdout


def test_self_test_mode():
    p = subprocess.run([sys.executable, GW_KB_PY, "--self-test"], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "SELF-TEST OK" in p.stdout, p.stdout + p.stderr


def test_smoke_mode_against_running_gateway(kb_gateway, kb_keyfile):
    url = kb_gateway(*ALL_ON)
    p = subprocess.run([sys.executable, GW_KB_PY, "--smoke", "--url", url, "--key-file", kb_keyfile, "--kb", "--embed", "--rerank", "--chat"],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and "FAIL" not in p.stdout, p.stdout
    assert KEY not in p.stdout + p.stderr


def test_python37_syntax_compatible():
    """macOS /usr/bin/python3 is 3.9; oMLX bundles 3.11; keep 3.7 syntax."""
    from helpers_v1 import VERIFY_HELPER
    for f in (GW_KB_PY, VERIFY_HELPER):
        ast.parse(open(f).read(), feature_version=(3, 7))
