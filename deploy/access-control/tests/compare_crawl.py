#!/usr/bin/env python3
"""Compare two pw_crawl.mjs outputs (baseline vs after).  Prints/returns differences in page main status, widget result and per-call API status."""
import json, sys
def load(p):
    d = json.load(open(p)); calls = {}
    for page, lst in d["api"].items():
        for x in lst:
            m, path, st = x.split(" "); calls.setdefault((m, path), set()).add(st)
    return d, calls
def compare(a_path, b_path):
    a, ac = load(a_path); b, bc = load(b_path); diffs = []
    for p, v in a["pages"].items():
        w = b["pages"].get(p, {})
        if v.get("main") != w.get("main") or v.get("url") != w.get("url") or v.get("forbidden") != w.get("forbidden"):
            diffs.append(f"page {p}: {v.get('main')}/{v.get('url')} -> {w.get('main')}/{w.get('url')} forbidden={w.get('forbidden')}")
    if (a.get("widget") or {}).get("answered") != (b.get("widget") or {}).get("answered"):
        diffs.append(f"widget answered: {(a.get('widget') or {}).get('answered')} -> {(b.get('widget') or {}).get('answered')}")
    for k in sorted(set(ac) | set(bc)):
        if ac.get(k) != bc.get(k):
            diffs.append(f"api {k[0]} {k[1]}: {sorted(ac.get(k, []))} -> {sorted(bc.get(k, []))}")
    return diffs
if __name__ == "__main__":
    d = compare(sys.argv[1], sys.argv[2]); print("\n".join(d) if d else "NO DIFFERENCES"); sys.exit(1 if d else 0)
