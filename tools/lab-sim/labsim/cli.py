"""CLI：generate / load / oracle。用法見 README.md。"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path


def main(argv=None):
    ap = argparse.ArgumentParser(prog="labsim")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--seed", type=int, required=True)
    g.add_argument("--profile", default="small")
    g.add_argument("--out", required=True)
    ld = sub.add_parser("load")
    ld.add_argument("--dsn", required=True)
    ld.add_argument("--data", required=True, help="generate 的輸出目錄（含 manifest.json）")
    ld.add_argument("--rebase-now", action="store_true")
    ld.add_argument("--now", help="ISO 時間；預設現在")
    ld.add_argument("--tz", default="+08:00")
    ld.add_argument("--clean-only", action="store_true")
    o = sub.add_parser("oracle")
    o.add_argument("--data", required=True)
    o.add_argument("--now", required=True)
    o.add_argument("--rebased", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "generate":
        from .generate import generate
        out = Path(a.out) / str(a.seed)
        m = generate(a.seed, a.profile, out)
        print(json.dumps(m["counts"], ensure_ascii=False))
        print(f"out: {out}")
    elif a.cmd == "load":
        from .ingest.loader import load_dataset
        from .ingest.safety import SafetyError
        now = datetime.fromisoformat(a.now) if a.now else None
        try:
            res = load_dataset(a.dsn, Path(a.data), rebase_now=a.rebase_now, now=now, tz=a.tz, clean_only=a.clean_only)
        except SafetyError as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        from .oracle import Oracle
        orc = Oracle.from_dir(Path(a.data), now=datetime.fromisoformat(a.now), rebased=a.rebased)
        print(json.dumps({"abnormal": len(orc.abnormal(14)), "pending": orc.pending_validation()}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
