from __future__ import annotations

import argparse
import json
import sys

from . import params
from .io import generate
from .stats import render, stats_dir


def _kv(items):
    out = {}
    for it in items or []:
        if "=" not in it:
            raise SystemExit(f"--prev expects KEY=VALUE, got {it!r}")
        k, v = it.split("=", 1)
        out[k] = float(v)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m microsynth", description="Synthetic microbiology data (non-clinical).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="generate a dataset")
    g.add_argument("--seed", type=int, default=42)
    g.add_argument("--profile", choices=sorted(params.PROFILES), default="small")
    g.add_argument("--out", required=True)
    g.add_argument("--prev", action="append", metavar="KEY=VALUE",
                   help="override a prevalence (e.g. mrsa=0.4); keys: " + ",".join(sorted(params.PREVALENCE)))
    g.add_argument("--inject-dirty", action="store_true", help="give yeast isolates antibacterial AST (dirty data, flagged in truth)")
    s = sub.add_parser("stats", help="print summary statistics")
    s.add_argument("--data", required=True)
    s.add_argument("--json", action="store_true", help="print JSON only")
    a = ap.parse_args(argv)
    if a.cmd == "generate":
        m = generate(a.seed, a.profile, a.out, _kv(a.prev), a.inject_dirty)
        print(json.dumps({"out": a.out, "seed": a.seed, "profile": a.profile,
                          "records": {k: v["records"] for k, v in m["files"].items() if v["records"] is not None}},
                         ensure_ascii=False))
        return 0
    st = stats_dir(a.data)
    if not a.json:
        print(render(st))
        print()
    print(json.dumps(st, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
