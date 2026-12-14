#!/usr/bin/env python3
"""bench_store_v1.py - local-knowledge-1214: measure the plain-BLOB brute-force vector store of kb_core.py on SYNTHETIC random vectors.

  bench_store_v1.py [--n 5000,20000] [--dim 1024] [--queries 5] [--out-dir DIR] [--sqlite-vec]

For each N: builds a throw-away KB (random unit vectors + a short random token text per chunk, seeded), then reports DB file size, build seconds,
median / max query milliseconds of (a) the pure-python brute-force cosine and (b) FTS5 BM25, and the process max RSS.  --sqlite-vec additionally times
sqlite-vec's vec_distance_cosine if the package is importable (it is NOT a dependency).  Prints numbers only (no text); deletes its files at the end.
The numbers are MEASUREMENTS ON THE MACHINE THAT RAN IT - re-run on the 32GB Mac before quoting them.
"""
import argparse
import importlib.util
import os
import random
import resource
import shutil
import statistics
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "services", "digital-employee", "app", "llm", "kb_core.py"))


def load_core(path):
    spec = importlib.util.spec_from_file_location("kb_core", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rss_mb():
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1024 * 1024) if sys.platform == "darwin" else r / 1024          # bytes on macOS, KiB on Linux


def run_one(core, n, dim, queries, d, use_vec):
    rnd = random.Random(1214 + n)
    words = ["syn%03d" % i for i in range(500)]
    path = os.path.join(d, "bench_%d_v1.sqlite" % n)
    t0 = time.time()
    conn = core.open_rw(path, create=True)
    k = core.add_document(conn, "BENCH", "synthetic benchmark", "1st ed.", 2026, "current", "random", 1)
    ids, vecs = [], []
    for i in range(n):
        text = " ".join(rnd.choice(words) for _ in range(60))
        ids.append(core.add_chunk(conn, k, {"kind": "prose", "page_start": 1, "text": text}))
        vecs.append([rnd.gauss(0, 1) for _ in range(dim)])
        if len(ids) >= 1000:
            core.store_embeddings(conn, ids, vecs, "bench-random")
            ids, vecs = [], []
    core.store_embeddings(conn, ids, vecs, "bench-random")
    conn.commit()
    conn.close()
    build_s = time.time() - t0
    size_mb = os.path.getsize(path) / 1e6
    ro = core.open_ro(path)
    qv = [[rnd.gauss(0, 1) for _ in range(dim)] for _ in range(queries)]
    vt, lt = [], []
    for q in qv:
        t = time.time()
        core._vector(ro, q, [k], "bench-random")
        vt.append((time.time() - t) * 1000)
        t = time.time()
        core._lexical(ro, [rnd.choice(words), rnd.choice(words)], [k])
        lt.append((time.time() - t) * 1000)
    res = {"n": n, "dim": dim, "db_mb": round(size_mb, 1), "build_s": round(build_s, 1), "vector_ms_median": round(statistics.median(vt)),
           "vector_ms_max": round(max(vt)), "bm25_ms_median": round(statistics.median(lt), 1), "max_rss_mb": round(rss_mb())}
    if use_vec:
        os.environ["KB_USE_SQLITE_VEC"] = "1"
        try:
            import sqlite_vec  # noqa: F401
            st = []
            for q in qv:
                t = time.time()
                core._vector(ro, q, [k], "bench-random")
                st.append((time.time() - t) * 1000)
            res["sqlite_vec_ms_median"] = round(statistics.median(st))
        except ImportError:
            res["sqlite_vec_ms_median"] = "not installed"
        finally:
            os.environ.pop("KB_USE_SQLITE_VEC", None)
    ro.close()
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="benchmark the KB vector store on synthetic random vectors (numbers only)")
    ap.add_argument("--n", default="5000,20000")
    ap.add_argument("--dim", type=int, default=1024)
    ap.add_argument("--queries", type=int, default=5)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--sqlite-vec", action="store_true")
    ap.add_argument("--core", default=CORE)
    a = ap.parse_args(argv)
    core = load_core(a.core)
    d = tempfile.mkdtemp(prefix="kb-bench.", dir=a.out_dir)
    try:
        print("python %s, sqlite %s, platform %s" % (sys.version.split()[0], __import__("sqlite3").sqlite_version, sys.platform))
        for n in [int(x) for x in a.n.split(",") if x.strip()]:
            print(" ".join("%s=%s" % kv for kv in run_one(core, n, a.dim, a.queries, d, a.sqlite_vec).items()))
            sys.stdout.flush()
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
