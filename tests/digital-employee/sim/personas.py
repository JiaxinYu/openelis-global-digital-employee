"""開發者自測（self-test）：七個虛構人物誌（計畫 §3.1），以簽章 header 偽裝 OE Java Bridge。
帳號皆為虛構；user_id 3001–3006 不存在於 clinlims.system_user（排程角色復核僅對 U7 使用既有 1004）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid

from fixtures.auth_helpers import QA_BRIDGE_SECRET

PERSONAS = {
    "U1": dict(user_id="3001", login_name="sim_labtech", first_name="SIM", last_name="LabTech-Wang", roles=["Results"],
               lab_units=["Biochemistry", "Hematology"], locale="en", title="檢驗技師"),
    "U2": dict(user_id="3002", login_name="sim_manager", first_name="SIM", last_name="Manager-Chen",
               roles=["Validation", "Reports", "NonConformity"], lab_units=[], locale="zh-TW", title="主管/QA"),
    "U3": dict(user_id="3003", login_name="sim_clinician", first_name="SIM", last_name="Clinician-Lin", roles=["Reports"],
               lab_units=[], locale="en", title="臨床醫師（以 Reports 代表）"),
    "U4": dict(user_id="3004", login_name="sim_admin", first_name="SIM", last_name="Admin-Zhao",
               roles=["Global Administrator"], lab_units=[], locale="en", title="管理員"),
    "U5": dict(user_id="3005", login_name="sim_micro", first_name="SIM", last_name="Micro-Zhou", roles=["Results"],
               lab_units=["Microbiology"], locale="en", title="微生物技師"),
    "U6": dict(user_id="3006", login_name="sim_reception", first_name="SIM", last_name="Reception-Wu", roles=["Reception"],
               lab_units=[], locale="en", title="收件人員"),
    # 既有 QA 帳號 1004（clinlims.system_user.id=1004，供排程授權復核使用）
    "U7": dict(user_id="1004", login_name="qa_revoked", first_name="QA", last_name="Revoked", roles=["Reports"],
               lab_units=["Hematology"], locale="en", title="權限被撤銷者"),
}


def headers_for(persona: str, *, timestamp=None, secret=QA_BRIDGE_SECRET, locale=None, tamper=False):
    ctx = {k: v for k, v in PERSONAS[persona].items() if k != "title"}
    if locale:
        ctx["locale"] = locale
    ctx["nonce"] = str(uuid.uuid4())
    raw = json.dumps(ctx, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.b64encode(raw).decode("ascii")
    ts = str(int(time.time()) if timestamp is None else int(timestamp))
    sig = hmac.new(secret.encode(), f"{ts}.{b64}".encode(), hashlib.sha256).hexdigest()
    if tamper:
        sig = sig[:-1] + ("0" if sig[-1] != "0" else "1")
    return {"X-OE-Agent-Context": b64, "X-OE-Agent-Timestamp": ts, "X-OE-Agent-Signature": f"sha256={sig}"}
