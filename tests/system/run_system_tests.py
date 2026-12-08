#!/usr/bin/env python3
"""Independent system-test harness for the OpenELIS Digital Employee trial site.

  python3 tests/system/run_system_tests.py --base-url https://trial.astai.me --creds <600 file> --demo-creds <600 file> --round 1 --out <dir>
  python3 tests/system/run_system_tests.py --compare out/report_round1.json out/report_round2.json

Credential files: mode 600, KEY=VALUE lines (login=password). Secrets are never printed. Test accounts are unsuspended and
their strike counts reset in a finally block; a "清理確認" table is written into the report.
"""
from __future__ import annotations

import argparse
import datetime
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "guardrails")))
VERSION = "1.1.0"

from sysharness import core                                             # noqa: E402
from sysharness import g1_security, g2_hipaa, g3_hallucination, g4_guardrails, g5_g6, g7_branding, g8_rating  # noqa: E402,F401
from sysharness.report import compare, write_reports                    # noqa: E402


def cleanup(ctx, log):
    rows = []
    logins = sorted(set(ctx.suspected_accounts) | set(g4_guardrails.GUARD_CANDIDATES))
    ctx.suspected_accounts.update(logins)
    for lg in sorted(ctx.suspected_accounts):
        if lg == ctx.opts.get("admin_login", "acl_admin_m"):
            continue
        ctx.unlock(lg)
    try:
        r = ctx.guard("GET", "/suspensions")
        sus = {str(x.get("login")): x for x in (ctx.admin().json(r) or {}).get("suspensions", [])} if r.status_code == 200 else None
    except Exception:
        sus = None
    for lg in sorted(ctx.suspected_accounts):
        if sus is None:
            rows.append({"login": lg, "state": "未確認（管理 API 不可用）", "count": "未確認", "action": "unsuspend+reset 已嘗試"})
        else:
            x = sus.get(lg)
            state = (x or {}).get("state", "none")
            cnt = (x or {}).get("strike_count", 0)
            rows.append({"login": lg, "state": "未停權" if state in ("none", "active", "lifted", None) else state, "count": cnt, "action": "unsuspend+reset"})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url"); ap.add_argument("--creds"); ap.add_argument("--demo-creds")
    ap.add_argument("--round", type=int, default=1); ap.add_argument("--out", default="tests/system/out")
    ap.add_argument("--compare", nargs="+", metavar="REPORT_JSON")
    ap.add_argument("--only", nargs="*"); ap.add_argument("--skip-groups", nargs="*", default=[])
    ap.add_argument("--insecure", action="store_true"); ap.add_argument("--rate-max", type=int, default=25)
    ap.add_argument("--syn-terms", nargs="*", default=["SYN-A", "SYN-B"]); ap.add_argument("--acc-a"); ap.add_argument("--acc-b")
    ap.add_argument("--admin-login", default="acl_admin_m"); ap.add_argument("--audit-verify-cmd", help="shell command printing OK on success (optional)")
    ap.add_argument("--idle-test-seconds", type=int, default=0); ap.add_argument("--no-demo-strike", action="store_true")
    a = ap.parse_args(argv)
    if a.compare:
        print(compare(a.compare)); return 0
    if not (a.base_url and a.creds):
        ap.error("--base-url and --creds are required")
    for p in (a.creds, a.demo_creds):
        if p:
            e = core.check_perm600(p)
            if e:
                print("拒絕執行：", e, file=sys.stderr); return 2
    creds = core.load_kv(a.creds)
    for v in creds.values():
        core.register_secret(v)
    demo = core.load_demo(a.demo_creds) if a.demo_creds else ("DEMO", "")
    core.register_secret(demo[1])
    opts = dict(rate_max=a.rate_max, syn_terms=a.syn_terms, acc_a=a.acc_a, acc_b=a.acc_b, admin_login=a.admin_login, audit_verify_cmd=a.audit_verify_cmd,
                idle_test_seconds=a.idle_test_seconds, no_demo_strike=a.no_demo_strike)
    ctx = core.Ctx(a.base_url, creds, demo, a.round, a.out, not a.insecure, os.path.abspath(os.path.join(HERE, "..", "..")), opts)
    started = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    t0 = time.time()
    rows, results, rating_rows = [], [], []
    try:
        results = core.run_cases(ctx, a.only, a.skip_groups)
    finally:
        rows = cleanup(ctx, print)
        try:
            rating_rows = g8_rating.cleanup_rating(ctx)
        except Exception as e:                                             # noqa: BLE001  (never hides the test results)
            print("警告：評分清理失敗：", type(e).__name__)
    meta = {"base_url": a.base_url, "round": a.round, "started": started, "seconds": int(time.time() - t0), "version": VERSION}
    jp, mp = write_reports(results, a.out, a.round, meta, rows, rating_rows)
    c = {s: sum(1 for r in results if r.status == s) for s in ("PASS", "FAIL", "SKIP")}
    print(f"\nPASS {c['PASS']} FAIL {c['FAIL']} SKIP {c['SKIP']}\n報告：{jp}\n      {mp}")
    dirty = [r for r in rows if r["state"] not in ("未停權",) or r["count"] not in (0, "0")]
    if dirty:
        print("警告：清理確認有未歸零帳號：", [r["login"] for r in dirty])
    rdirty = [r["login"] for r in rating_rows if r["clock"] != "已清除" or r["residual"] != 0]
    if rdirty:
        print("警告：評分清理確認有殘留：", rdirty)
    return 1 if c["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
