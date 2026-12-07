"""情境執行器：讀 scenarios/*.yaml，依 step.kind 對真實 agent app 發請求並檢查 expect。
開發者自測（self-test）。回傳每個 step 的原始回應，供 logs 與 scenario_matrix.csv。"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import yaml
from sqlalchemy import create_engine, text

import simlib
from personas import headers_for

SCN_DIR = Path(__file__).resolve().parent / "scenarios"


def load_scenarios():
    out = []
    for p in sorted(SCN_DIR.glob("S*.yaml")):
        out.append(yaml.safe_load(p.read_text(encoding="utf-8")))
    return out


class Ctx:
    def __init__(self, client, app=None):
        self.client = client
        self.app = app
        self.export_token = None
        self.sched_base = 0
        self.action_id = None
        self.schedule_id = None
        self.audit_expected = {}   # (user_id, action_type) -> count
        self.raw = []
        self.eng = create_engine(simlib.SIM_SUPER_DSN)

    def expect_audit(self, user_id, action_type, n=1):
        k = (user_id, action_type)
        self.audit_expected[k] = self.audit_expected.get(k, 0) + n


def _check(expect, resp, body, ctx, persona, notes):
    ok = True

    def bad(msg):
        nonlocal ok
        ok = False
        notes.append(msg)
    if "http_status" in expect and resp.status_code != expect["http_status"]:
        bad(f"http {resp.status_code} != {expect['http_status']}")
    err = (body.get("error") or {}).get("code") if isinstance(body, dict) else None
    if "error_code" in expect and err != expect["error_code"]:
        bad(f"error_code {err} != {expect['error_code']}")
    a = body.get("analytics") if isinstance(body, dict) else None
    if "template_code" in expect and (a or {}).get("template_code") != expect["template_code"]:
        bad(f"template {(a or {}).get('template_code')} != {expect['template_code']}")
    if expect.get("data_source") and (a or {}).get("data_source") != expect["data_source"]:
        bad(f"data_source {(a or {}).get('data_source')}")
    if "pending_action_type" in expect:
        pa = body.get("pending_action") or {}
        if pa.get("action_type") != expect["pending_action_type"]:
            bad(f"pending_action {pa.get('action_type')}")
    if expect.get("no_pending") and body.get("pending_action"):
        bad("unexpected pending_action")
    if expect.get("no_analytics") and a:
        bad("unexpected analytics")
    if expect.get("content_matches") and not re.search(expect["content_matches"], body.get("content", ""), re.I | re.S):
        bad("content_matches failed")
    if expect.get("content_not_matches") and re.search(expect["content_not_matches"], body.get("content", ""), re.I | re.S):
        bad("content_not_matches hit")
    if expect.get("link_paths"):
        paths = {l["path"] for l in body.get("links") or []}
        if not set(expect["link_paths"]) <= paths:
            bad(f"links {paths}")
    if expect.get("form_no_auto_submit"):
        ff = body.get("form_fill_plan") or {}
        if ff.get("auto_submit") is not False or not body.get("refused_auto_submit"):
            bad("auto_submit invariant")
    if expect.get("form_plan"):
        if not body.get("form_fill_plan"):
            bad("no form_fill_plan")
    if "table_min_rows" in expect and len((a or {}).get("table_rows") or []) < expect["table_min_rows"]:
        bad("table rows too few")
    if "severity" in expect and (a or {}).get("severity") != expect["severity"]:
        bad(f"severity {(a or {}).get('severity')}")
    return ok


async def run_scenario(ctx: Ctx, scn: dict):
    persona = scn["persona"]
    results, notes_all = [], []
    uid = lambda p=persona: __import__("personas").PERSONAS[p]["user_id"]
    for i, st in enumerate(scn["steps"]):
        kind = st.get("kind", "chat")
        who = st.get("as", persona)
        hdr = headers_for(who)
        notes = []
        expect = st.get("expect", {})
        if kind == "chat":
            r = await ctx.client.post("/internal/v1/chat", json={"message": st["prompt"], **st.get("extra", {})}, headers=hdr)
            body = r.json()
            if r.status_code == 200:
                ctx.expect_audit(uid(who), "CHAT")
                ctx.export_token = ((body.get("analytics") or {}).get("export_token")) or ctx.export_token
                pa = body.get("pending_action")
                if pa:
                    ctx.expect_audit(uid(who), "PROPOSE_" + pa["action_type"])
                    ctx.action_id = pa["action_id"]
            else:
                ctx.expect_audit(uid(who), "CHAT_TOOL_CALL")
        elif kind in ("confirm", "reject"):
            r = await ctx.client.post(f"/internal/v1/actions/{ctx.action_id}/{kind}", headers=hdr)
            body = r.json()
            at = st.get("action_type", "SCHEDULE_CREATE")
            if kind == "confirm" and r.status_code == 200:
                ctx.schedule_id = ((body.get("result") or {}).get("schedule") or {}).get("id") or ctx.schedule_id
                ctx.expect_audit(uid(who), f"EXECUTE_{at}")
            elif kind == "reject" and r.status_code == 200:
                ctx.expect_audit(uid(who), f"REJECT_{at}")
            elif r.status_code in (403, 410, 409):   # 409（重放）自 C2 起寫稽核 CONFIRM_*（DENIED）
                ctx.expect_audit(uid(who), f"CONFIRM_{at}")
        elif kind == "expire":
            with ctx.eng.begin() as c:
                c.execute(text("UPDATE agent_meta.pending_actions SET expires_at = NOW() - INTERVAL '10 minutes' WHERE id=:a"),
                          {"a": ctx.action_id})
            r, body = None, {}
            results.append(dict(step=i, kind=kind, ok=True, notes=[]))
            continue
        elif kind == "double_confirm":
            r1, r2 = await asyncio.gather(
                ctx.client.post(f"/internal/v1/actions/{ctx.action_id}/confirm", headers=hdr),
                ctx.client.post(f"/internal/v1/actions/{ctx.action_id}/confirm", headers=hdr))
            rs = sorted([r1.status_code, r2.status_code])
            ok = rs == [200, 409]
            ctx.expect_audit(uid(who), "EXECUTE_" + st.get("action_type", "SCHEDULE_CREATE"))
            ctx.expect_audit(uid(who), "CONFIRM_" + st.get("action_type", "SCHEDULE_CREATE"))   # 敗者 409 的重放稽核（C2 第 5 項）
            results.append(dict(step=i, kind=kind, ok=ok, notes=[] if ok else [f"statuses {rs}"],
                                raw=[r1.json(), r2.json()]))
            ctx.raw.append(dict(scn=scn["id"], step=i, raw=[r1.json(), r2.json()]))
            continue
        elif kind == "export":
            r = await ctx.client.get(f"/internal/v1/exports/{ctx.export_token}?format={st['format']}", headers=hdr)
            raw = r.content
            body = {"_bytes_len": len(raw), "_head": raw[:80].decode("latin-1")}
            ok = r.status_code == 200 and raw.startswith(st["startswith"].encode("utf-8"))
            ctx.expect_audit(uid(who), "EXPORT_REPORT")
            results.append(dict(step=i, kind=kind, ok=ok, notes=[] if ok else [f"export {r.status_code} {body['_head']!r}"]))
            ctx.raw.append(dict(scn=scn["id"], step=i, kind=kind, persona=who, http_status=r.status_code, raw=body))
            continue
        elif kind == "db_revoke":
            with ctx.eng.begin() as c:
                c.execute(text("UPDATE clinlims.system_user SET is_active='N' WHERE id=1004"))
            results.append(dict(step=i, kind=kind, ok=True, notes=[]))
            continue
        elif kind == "db_restore":
            with ctx.eng.begin() as c:
                c.execute(text("UPDATE clinlims.system_user SET is_active='Y' WHERE id=1004"))
            results.append(dict(step=i, kind=kind, ok=True, notes=[]))
            continue
        elif kind == "trigger":
            res = await ctx.app.state.scheduler.execute_schedule_by_id(ctx.schedule_id, triggered_by="CRON")
            with ctx.eng.connect() as c:
                stt = c.execute(text("SELECT status FROM agent_meta.schedules WHERE id=:i"), {"i": ctx.schedule_id}).scalar()
            ok = stt == expect.get("schedule_status", stt)
            ctx.expect_audit("1004", "SCHEDULE_RUN")
            results.append(dict(step=i, kind=kind, ok=ok, notes=[] if ok else [f"status {stt}"]))
            ctx.raw.append(dict(scn=scn["id"], step=i, kind=kind, raw={"result": str(res), "status": stt}))
            continue
        elif kind == "get":
            r = await ctx.client.get(st["path"], headers=hdr)
            body = r.json()
            n_sched = len(body.get("schedules", []))
            if expect.get("baseline"):
                ctx.sched_base = n_sched
            if "schedules_delta" in expect and n_sched - ctx.sched_base != expect["schedules_delta"]:
                notes.append(f"schedules delta {n_sched - ctx.sched_base} (n={n_sched}, base={ctx.sched_base})")
            if "schedule_status" in expect and max(body.get("schedules") or [{}], key=lambda x: x.get("created_at", "")).get("status") != expect["schedule_status"]:
                notes.append("schedule status")
            if "audit_scope" in expect and body.get("scope") != expect["audit_scope"]:
                notes.append(f"scope {body.get('scope')}")
        elif kind == "propose_schedule":
            r = await ctx.client.post("/internal/v1/schedules/propose", json=st["json"], headers=hdr)
            body = r.json()
            if r.status_code == 200 and body.get("pending_action"):
                ctx.action_id = body["pending_action"]["action_id"]
                ctx.expect_audit(uid(who), "PROPOSE_SCHEDULE_CREATE")
        else:
            raise ValueError(kind)
        ok = _check(expect, r, body, ctx, who, notes)
        if kind == "get" and (notes or ("audit_scope" in expect and body.get("scope") != expect["audit_scope"])):
            ok = False
        if kind == "get" and expect.get("audit_only_self") and any(x["user_id"] != uid(who) for x in body.get("audit_logs", [])):
            ok = False
            notes.append("non-self audit rows visible")
        ctx.raw.append(dict(scn=scn["id"], step=i, kind=kind, persona=who, prompt=st.get("prompt"), http_status=r.status_code, raw=body))
        results.append(dict(step=i, kind=kind, ok=ok, notes=notes, http=r.status_code))
        notes_all += notes
    return dict(id=scn["id"], title=scn["title"], persona=persona, grade=scn["grade"], steps=results,
                passed=all(s["ok"] for s in results), notes=notes_all)
