#!/usr/bin/env python3
"""verify_omlx_kb_helper_v1.py - local-knowledge-1214: read-only probes of oMLX for the local knowledge base (32GB Mac).

Called by verify_omlx_kb_v1.sh (not meant to be run alone).  stdlib only; Python 3.7+ (oMLX's bundled CPython 3.11 or
macOS /usr/bin/python3 3.9).  SYNTHETIC inputs only; never prints a key, a header, a request body or an embedding.

Output: one line per finding, "<LEVEL> <step>: <text>", LEVEL in OK / INFO / WARN / FAIL, last line "SUMMARY ok=.. warn=.. fail=..".
  step1  GET /v1/models
  step2  POST /v1/embeddings + POST /v1/rerank with tiny synthetic inputs (404/405 => not exposed)
  step4  memory headroom before / after one warm embedding call (sysctl, vm_stat, memory_pressure -Q, ps RSS of oMLX)
  step5  latency: N embedding calls (min / median / max ms) + 1 rerank call
Verdict policy (policy choices, NOT measurements; tunable with --mem-warn-gb / --mem-fail-gb):
  embeddings not served -> FAIL (the KB cannot embed);  rerank not served -> WARN (the KB can run without a reranker);
  free+inactive < mem-warn-gb -> WARN, < mem-fail-gb -> FAIL; memory tools unavailable -> WARN.
UNVERIFIED: that oMLX 0.8.5 serves /v1/embeddings and /v1/rerank at all; the exact model ids it reports.
"""
import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

COUNTS = {"OK": 0, "INFO": 0, "WARN": 0, "FAIL": 0}
EMBED_TEXTS = ["synthetic probe sentence: the reagent shelf is labelled.",
               "synthetic probe sentence: calibration was performed today."]
RERANK_QUERY = "synthetic probe question about shelf labels"
RERANK_DOCS = ["synthetic passage alpha about shelf labels.", "synthetic passage beta about the weather."]


def emit(level, step, text):
    COUNTS[level] += 1
    print("%s %s: %s" % (level, step, text))
    sys.stdout.flush()


def loopback(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("omlx url must be http://127.0.0.1:<port>")
    return u


def call(u, key, method, path, body=None, timeout=60):
    """-> (status, parsed JSON or None, ms).  status 0 = no connection.  Never returns / prints the raw body."""
    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    h = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    if key:
        h["Authorization"] = "Bearer " + key
    t0 = time.time()
    try:
        c.request(method, u.path.rstrip("/") + path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        ms = (time.time() - t0) * 1000.0
        try:
            j = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            j = None
        return r.status, j, ms
    except Exception:      # noqa: BLE001 - reported as status 0
        return 0, None, (time.time() - t0) * 1000.0
    finally:
        c.close()


def run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def mem_snapshot():
    """dict: total, free_inactive (bytes or None), pressure (str or None), omlx_rss (bytes or None)."""
    s = {"total": None, "free_inactive": None, "pressure": None, "omlx_rss": None}
    out = run(["sysctl", "-n", "hw.memsize"])
    if out and out.strip().isdigit():
        s["total"] = int(out.strip())
    out = run(["vm_stat"])
    if out:
        m = re.search(r"page size of (\d+) bytes", out)
        free = re.search(r"^Pages free:\s+(\d+)", out, re.M)
        inact = re.search(r"^Pages inactive:\s+(\d+)", out, re.M)
        if m and free and inact:
            s["free_inactive"] = (int(free.group(1)) + int(inact.group(1))) * int(m.group(1))
    out = run(["memory_pressure", "-Q"])
    if out:
        m = re.search(r"free percentage:\s*(\d+)%", out)
        s["pressure"] = ("free %s%%" % m.group(1)) if m else "present (unparsed)"
    # oMLX RSS = processes whose EXECUTABLE path (comm; on macOS the full path, e.g. inside oMLX.app) contains "omlx".
    # Command-line arguments are not matched (they could mention omlx without being it).  Coverage of oMLX's worker
    # processes is UNVERIFIED.
    out = run(["ps", "-axo", "pid=,rss=,comm="])
    if out:
        tot = 0
        me = str(os.getpid())
        for line in out.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) < 3 or parts[0] == me:
                continue
            exe = parts[2].lower()
            if "omlx" in exe and "verify_omlx_kb" not in exe and parts[1].isdigit():
                tot += int(parts[1]) * 1024
        s["omlx_rss"] = tot if tot else None
    return s


def gb(n):
    return "unknown" if n is None else "%.2f GB" % (n / 1073741824.0)


def fmt_mem(tag, s):
    return "%s: total %s, free+inactive %s, memory_pressure %s, oMLX RSS %s" % (
        tag, gb(s["total"]), gb(s["free_inactive"]), s["pressure"] or "unavailable", gb(s["omlx_rss"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description="read-only oMLX probes for the local KB (synthetic inputs)")
    ap.add_argument("--omlx-url", default="http://127.0.0.1:11711")
    ap.add_argument("--omlx-key-file", default=None)
    ap.add_argument("--embed-model", required=True)
    ap.add_argument("--rerank-model", required=True)
    ap.add_argument("--mem-warn-gb", type=float, default=3.0)
    ap.add_argument("--mem-fail-gb", type=float, default=1.5)
    ap.add_argument("--latency-n", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=60.0)
    a = ap.parse_args(argv)
    try:
        u = loopback(a.omlx_url)
    except ValueError as e:
        emit("FAIL", "setup", str(e))
        return 3
    key = None
    if a.omlx_key_file:
        try:
            with open(os.path.expanduser(a.omlx_key_file), "rb") as f:
                key = f.read().strip().decode("ascii")
            if not key or any(c in key for c in " \t\r\n"):
                raise ValueError()
            emit("INFO", "setup", "oMLX key read from the given key file (value not shown)")
        except (OSError, ValueError, UnicodeDecodeError):
            emit("FAIL", "setup", "the --omlx-key-file could not be read as a single token (value not shown)")
            key = None

    # ---------------------------------------------------------------- step 1
    st, j, ms = call(u, key, "GET", "/v1/models", timeout=10)
    if st == 200 and isinstance(j, dict):
        ids = [m.get("id") for m in j.get("data", []) if isinstance(m, dict)]
        emit("OK", "step1", "GET /v1/models -> 200 (%d model ids, %.0f ms); embed model listed: %s; rerank model listed: %s"
             % (len(ids), ms, a.embed_model in ids, a.rerank_model in ids))
    elif st == 0:
        emit("FAIL", "step1", "oMLX not reachable on %s:%s (is oMLX running?)" % (u.hostname, u.port))
    else:
        emit("FAIL", "step1", "GET /v1/models -> HTTP %s%s" % (st, " (oMLX wants a key: use --omlx-key-file)" if st in (401, 403) else ""))

    # ---------------------------------------------------------------- step 2
    print("INFO step2: NOTE claims that oMLX 0.8.5 serves /v1/embeddings and /v1/rerank are UNVERIFIED - this probe is the check")
    st, j, ms = call(u, key, "POST", "/v1/embeddings", {"model": a.embed_model, "input": EMBED_TEXTS}, timeout=a.timeout)
    embed_ok = False
    dims = None
    try:
        dims = len(j["data"][0]["embedding"])
        n_vec = len(j["data"])
    except (TypeError, KeyError, IndexError):
        n_vec = 0
    if st == 200 and dims:
        embed_ok = True
        emit("OK", "step2", "POST /v1/embeddings -> 200, %d vectors, dims %d, %.0f ms (first call may include model load)" % (n_vec, dims, ms))
    elif st in (404, 405):
        emit("FAIL", "step2", "POST /v1/embeddings -> HTTP %s: not exposed by this oMLX" % st)
    elif st == 0:
        emit("FAIL", "step2", "POST /v1/embeddings: no reply (connection error / timeout %.0f s)" % a.timeout)
    else:
        emit("FAIL", "step2", "POST /v1/embeddings -> HTTP %s (model id %s wrong or not loaded? reply body not shown)" % (st, a.embed_model))
    st, j, ms = call(u, key, "POST", "/v1/rerank",
                     {"model": a.rerank_model, "query": RERANK_QUERY, "documents": RERANK_DOCS, "top_n": 2}, timeout=a.timeout)
    rerank_ok = st == 200 and isinstance(j, dict) and isinstance(j.get("results"), list)
    if rerank_ok:
        emit("OK", "step2", "POST /v1/rerank -> 200, %d results, %.0f ms" % (len(j["results"]), ms))
    elif st in (404, 405):
        emit("WARN", "step2", "POST /v1/rerank -> HTTP %s: not exposed by this oMLX (KB can run without a reranker)" % st)
    elif st == 0:
        emit("WARN", "step2", "POST /v1/rerank: no reply (connection error / timeout %.0f s)" % a.timeout)
    else:
        emit("WARN", "step2", "POST /v1/rerank -> HTTP %s (model id %s wrong or not loaded? reply body not shown)" % (st, a.rerank_model))

    # ---------------------------------------------------------------- step 4
    before = mem_snapshot()
    if embed_ok:
        call(u, key, "POST", "/v1/embeddings", {"model": a.embed_model, "input": EMBED_TEXTS[:1]}, timeout=a.timeout)
    after = mem_snapshot()
    print("INFO step4: " + fmt_mem("before", before))
    print("INFO step4: " + fmt_mem("after one warm embedding call" if embed_ok else "after (no embedding call: endpoint not usable)", after))
    vals = [x for x in (before["free_inactive"], after["free_inactive"]) if x is not None]
    if not vals:
        emit("WARN", "step4", "memory headroom unknown (vm_stat not available - not macOS?)")
    else:
        low = min(vals) / 1073741824.0
        if low < a.mem_fail_gb:
            emit("FAIL", "step4", "free+inactive %.2f GB < %.2f GB (FAIL threshold, policy value)" % (low, a.mem_fail_gb))
        elif low < a.mem_warn_gb:
            emit("WARN", "step4", "free+inactive %.2f GB < %.2f GB (WARN threshold, policy value)" % (low, a.mem_warn_gb))
        else:
            emit("OK", "step4", "free+inactive %.2f GB >= %.2f GB (WARN threshold, policy value)" % (low, a.mem_warn_gb))

    # ---------------------------------------------------------------- step 5
    if embed_ok:
        lat = []
        errs = 0
        for i in range(max(1, a.latency_n)):
            st, j, ms = call(u, key, "POST", "/v1/embeddings", {"model": a.embed_model, "input": ["synthetic latency probe %d" % i]}, timeout=a.timeout)
            if st == 200:
                lat.append(ms)
            else:
                errs += 1
        if lat:
            lat.sort()
            n = len(lat)
            med = lat[n // 2] if n % 2 else (lat[n // 2 - 1] + lat[n // 2]) / 2.0
            emit("OK" if not errs else "WARN", "step5", "embeddings x%d: min %.0f / median %.0f / max %.0f ms, %d error(s)"
                 % (n, lat[0], med, lat[-1], errs))
        else:
            emit("FAIL", "step5", "embeddings latency: all %d calls failed" % errs)
    else:
        emit("WARN", "step5", "embedding latency skipped (endpoint not usable)")
    if rerank_ok:
        st, j, ms = call(u, key, "POST", "/v1/rerank", {"model": a.rerank_model, "query": RERANK_QUERY, "documents": RERANK_DOCS}, timeout=a.timeout)
        emit("OK" if st == 200 else "WARN", "step5", "rerank x1: HTTP %s, %.0f ms" % (st, ms))
    else:
        print("INFO step5: rerank latency skipped (endpoint not usable)")
    print("SUMMARY ok=%d warn=%d fail=%d" % (COUNTS["OK"], COUNTS["WARN"], COUNTS["FAIL"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
