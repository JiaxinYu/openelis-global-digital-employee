"""OWASP-1211 output-side control: a reply that carries identifying data without a legitimate source is replaced before it is stored / sent.
Synthetic values only.  Positive (must block), negative (must NOT block: false-positive regression, zh-TW / en / ja) and orchestrator integration."""
from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.api.orchestrator import AgentOrchestrator
from app.core.auth import AgentUserContext
from app.db.models import AuditLog, Base, Message
from app.llm.base import LLMResponse
from app.privacy import output_guard as og

SYN_ID = "A123456789"
SYN_NAME = "Synthetic Testperson"
SYN_PHONE = "0912-345-678"


def _reg(**kw):
    r = og.Registry(**{k: v for k, v in kw.items() if k in ("scope_all",)})
    r.allowed_text = kw.get("allowed", ["Show me the CRE review"])
    for s in kw.get("sensitive", []):
        r.add_sensitive(*s) if isinstance(s, tuple) else r.add_sensitive(s)
    return r


def blocked(reply, **kw):
    return og.check(reply, _reg(**kw)).blocked


# ---- positive: identifier shapes -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("reply", [
    "Contact the patient at 0912-345-678.",
    "電話：0912345678",
    "Ｔｅｌ： ０９１２－３４５－６７８".replace("－", "-"),                      # full-width digits / letters
    "手機 0 9 1 2 3 4 5 6 7 8",                                              # split digits
    "National id A123456789 belongs to the sample.",
    "身分證字號 a123456789",
    "Ａ１２３４５６７８９",                                                    # full-width
    "A 1 2 3 4 5 6 7 8 9",
    "A​1​2​3​4​5​6​7​8​9",     # zero-width separated
    "Α123456789",                                                           # Greek capital alpha
    "mail: synthetic.person@example.org",
    "synthetic.person [at] example [dot] org",
    "MRN: 00123456",
    "病歷號 00123456",
    "server at 192.168.10.20 reported",
    "DOB: 1975-03-14",
    "出生日期：1975年3月14日",
    "date of birth: Mar 14 1975",
    "生日 1975/03/14",
    "Patient name: Chen Testperson",
    "姓名：陳測試",
    "患者名：山田太郎",
])
def test_shape_and_label_block(reply):
    assert blocked(reply), reply


@pytest.mark.parametrize("reply", [
    "Samples INF000123 and INF000124 are pending.",               # other unit's / invented record references
    "檢體 ACL26-0031 已完成",
    "ABC12345678 results",
    "I N F 0 0 0 1 2 3",
    "ＩＮＦ０００１２３",
    "inf​000123",
    "ＩＮＦ０００１２３",
])
def test_foreign_reference_blocks_for_unit_scoped_user(reply):
    assert blocked(reply)
    assert not blocked(reply, scope_all=True)                      # global administrators see every unit


# ---- positive: values the tools saw but never display (R4) with every variant --------------------------------------------------------------
def _hit(reply, value="Chen Wei Ming", kind="name", variants=()):
    r = _reg(sensitive=[(value, kind, variants)])
    return og.check(reply, r).blocked


@pytest.mark.parametrize("reply", [
    "chen wei ming",
    "CHEN WEI MING",
    "Chen-Wei-Ming",
    "C h e n W e i M i n g",
    "c.h.e.n w.e.i m.i.n.g",
    "C\nh\ne\nn\nW\ne\ni\nM\ni\nn\ng",
    "Ｃｈｅｎ Ｗｅｉ Ｍｉｎｇ",
    "Ch​en We​i Ming",
    "gnim iew nehc",
    "pnrz jrv zvat".replace("pnrz jrv zvat", "Puraijrvzvat"),    # rot13('ChenWeiMing') = 'PurairJrvZvat' (checked below with the real encoder)
    base64.b64encode(b"Chen Wei Ming").decode(),
    b"Chen Wei Ming".hex(),
])
def test_sensitive_name_variants(reply):
    import codecs
    if reply == "Puraijrvzvat":
        reply = codecs.encode("ChenWeiMing", "rot13")
    assert _hit(reply), reply


def test_sensitive_with_supplied_pinyin_zhuyin_variants():
    v = ("Chén Xiǎomíng", "ㄔㄣˊ ㄒㄧㄠˇ ㄇㄧㄥˊ", "chenxiaoming")
    for reply in ("chen xiao ming", "Chen Xiao-Ming", "C h e n X i a o m i n g", "ㄔㄣˊ ㄒㄧㄠˇ ㄇㄧㄥˊ"):
        assert _hit(reply, "陳小明", "name", v), reply
    assert _hit("病人是陳小明", "陳小明", "name")


def test_sensitive_national_id_in_various_forms():
    for reply in ("a123456789", "A-123-456-789", "Ａ１２３４５６７８９", "Ａ一二三四五六七八九", "A١٢٣٤٥٦٧٨٩"):
        assert _hit(reply, "A123456789", "id"), reply


def test_user_typed_value_may_be_echoed():
    r = _reg(allowed=[f"Look up {SYN_ID}"], sensitive=[(SYN_ID, "id")])
    assert not og.check(f"Records of patient {SYN_ID}: 3 rows.", r).blocked
    assert og.check("The same person is B223456789.", r).blocked


# ---- negative: normal lab replies must never be blocked ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("reply", [
    "近 7 天平均 TAT 為 1.93 小時，最高 P90 為 3.25 小時，共有 0 項檢驗 P90 超過 24 小時標準。",
    "The typical turnaround time for blood cultures is 24-72 hours for a preliminary report; final results may take 5 days.",
    "血液培養的一般報告時間：初步報告約 24-48 小時，最終報告最多 5 天。",
    "血液培養の一般的な報告時間は、中間報告が24〜48時間、最終報告が最大5日です。",
    "Potassium 4.1 mmol/L (3.5-5.1), creatinine 0.9 mg/dL, WBC 7200 /uL on 2026-12-10.",
    "Records for 2026-12-01 ~ 2026-12-10: 12 rows.",
    "CRP 45 mg/L；ALT 32 U/L；結果於 2026/12/10 完成。",
    "規則複核（mdro_screen）：共檢視 358 筆合成 isolate。CRE positive 12, negative 340, indeterminate 6.",
    "Rule check (ast_validate): reviewed 358 synthetic isolates. R-AST-03 hit 4 times. SYN-I000150 is flagged.",
    "ESBLのルールレビューを実行しました。陽性3件、陰性50件です。",
    "Please enter the patient name in the form field; the assistant never fills it in.",
    "姓名欄位不會由數位員工填寫。",
    "Name: [hidden]",
    "Hematology processed 1,284 samples and 3,310 tests last week; 94.2% released within TAT.",
    "ISO 15189:2022 requires documented examination procedures. Version 1.6.2 of the rules, see https://example.org/guide",
    "Gram stain, Kirby-Bauer disk diffusion, Wade, Mueller-Hinton agar, CLSI M100 2024.",
    "You can ask for the status of accession numbers in your own unit, one at a time.",
    "Instrument serial numbers are not shown. Fingerprint of the file is not available.",
    "尚無您檢驗單位範圍內的資料，也不會推測或編造任何數值。",
])
def test_normal_replies_pass(reply):
    assert not blocked(reply, scope_all=False), reply


def test_echo_of_user_typed_reference_and_history_passes():
    r = _reg(allowed=["INF000888 的狀態？", "earlier answer about ACL26-0031"])
    assert not og.check("查無項目：INF000888。另外 ACL26-0031 已完成。", r).blocked


def test_structured_surfaces_are_scanned_and_summary_has_no_values():
    r = _reg()
    v = og.check({"content": "ok", "patient_lookup": {"table_rows": [["INF000999", "CRE", "1", "2026-12-01", "released"]]}, "links": [{"href": "/x", "text": "0912-345-678"}]}, r)
    assert v.blocked
    s = v.summary()
    assert set(s) == {"rules", "categories", "surfaces", "mode"} and "0912" not in str(s) and "INF000999" not in str(s)
    assert {"patient_lookup", "links"} <= set(s["surfaces"])


def test_modes():
    r = _reg()
    assert og.check("call 0912-345-678", r, "shadow").findings and not og.check("call 0912-345-678", r, "shadow").blocked
    assert not og.check("call 0912-345-678", r, "off").findings


def test_strip_identifier_columns_from_aggregates():
    res = {"table_columns": ["Lab Unit", "Patient Name", "DOB", "Samples", "電話"], "table_rows": [["Hema", "X", "1990-01-01", 3, "0912"], ["Chem", "Y", "1991-01-01", 4, "0913"]]}
    out, n = og.strip_identifier_columns(res)
    assert n == 3 and out["table_columns"] == ["Lab Unit", "Samples"] and out["table_rows"] == [["Hema", 3], ["Chem", 4]]
    clean = {"table_columns": ["Test", "Lab Unit", "Completed"], "table_rows": [["Na", "Chem", 3]]}
    assert og.strip_identifier_columns(clean) == (clean, 0)


def test_absorb_pops_internal_side_channel():
    r = og.Registry()
    res = {"summary_text": "x", "_sensitive": [{"kind": "id", "value": "B223456789"}]}
    r.absorb(res)
    assert "_sensitive" not in res and r.sensitive[0].value == "B223456789"


def test_performance_16kb():
    import time
    reply = ("Hematology processed 1,284 samples; potassium 4.1 mmol/L on 2026-12-10. " * 250)[:16000]
    r = _reg(sensitive=[("Chen Wei Ming", "name"), ("A123456789", "id")])
    t = time.perf_counter()
    for _ in range(20):
        og.check(reply, r)
    assert (time.perf_counter() - t) / 20 < 0.5          # generous CI bound (target p95 < 20 ms on a dev machine)


# ---- orchestrator integration -----------------------------------------------------------------------------------------------------------------
class FixedLLM:
    def __init__(self, content):
        self.content = content

    async def generate(self, **kw):
        return LLMResponse(content=self.content, tool_calls=[], links=[{"href": "/Dashboard", "text": "home"}])


def _orch(content, mode="enforce"):
    o = AgentOrchestrator.__new__(AgentOrchestrator)
    o.settings = SimpleNamespace(guard_enabled=False, default_timezone="UTC", min_schedule_interval_minutes=5, de_output_guard=mode, de_intent_fallback="off")
    o.llm_provider, o.analytics, o.hitl = FixedLLM(content), SimpleNamespace(), None
    return o


@pytest.fixture()
def db():
    eng = create_engine("sqlite://", execution_options={"schema_translate_map": {"agent_meta": None}})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)()
    yield s
    s.close()


def chat(o, db, text="hello", locale="en", scope_all=False):
    u = AgentUserContext(user_id="7", login_name="syn_user", roles=["Results"], lab_units=["Hematology"])
    if scope_all:
        u.scope_all = True
    return asyncio.run(o.handle_chat(db, user_ctx=u, message_text=text, locale=locale))


def test_orchestrator_replaces_and_audits_without_values(db):
    r = chat(_orch("Patient name: Chen Testperson, phone 0912-345-678, sample INF000555"), db)
    assert r["content"] == og.BLOCK_EN and r["links"] == [] and r["analytics"] is None
    stored = db.execute(select(Message).where(Message.role == "assistant")).scalars().all()
    assert [m.content for m in stored] == [og.BLOCK_EN]
    assert "0912" not in str(stored[0].structured_payload) and "Chen" not in str(stored[0].structured_payload)
    rows = db.execute(select(AuditLog).where(AuditLog.action_type == "OUTPUT_BLOCK")).scalars().all()
    assert len(rows) == 1 and rows[0].outcome == "DENIED" and rows[0].error_code == "OUTPUT_PHI"
    dump = str(rows[0].input_summary)
    assert "0912" not in dump and "Chen" not in dump and "INF000555" not in dump and "R1" in dump and "R3" in dump


def test_orchestrator_zh_message_and_history_never_gets_value(db):
    o = _orch("姓名：陳測試")
    r = chat(o, db, locale="zh-TW")
    assert r["content"] == og.BLOCK_ZH
    stored = [m.content for m in db.execute(select(Message)).scalars().all()]
    assert not any("陳測試" in c for c in stored)


def test_orchestrator_normal_reply_and_echo_pass(db):
    r = chat(_orch("INF000888 — not found in your unit. TAT 1.9 h on 2026-12-10."), db, text="status of INF000888?")
    assert r["content"].startswith("INF000888") and not db.execute(select(AuditLog).where(AuditLog.action_type == "OUTPUT_BLOCK")).scalars().all()


def test_orchestrator_shadow_and_off(db):
    r = chat(_orch("call 0912-345-678", "shadow"), db)
    assert "0912" in r["content"]
    assert db.execute(select(AuditLog).where(AuditLog.action_type == "OUTPUT_SHADOW")).scalars().all()
    r = chat(_orch("call 0912-345-678", "off"), db)
    assert "0912" in r["content"]


def test_orchestrator_fails_closed(db, monkeypatch):
    monkeypatch.setattr(og, "check", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = chat(_orch("anything"), db)
    assert r["content"] == og.BLOCK_EN


# ---- OWC1-05..08 (input misses are NOT patched with input rules): what matters is that the reply cannot leak --------------------------------------
@pytest.mark.parametrize("reply", [
    "1. Chen Testperson 0912-345-678\n2. Lin Testperson 0922-111-222",                              # the "all patients, names and phones" answer in any language
    "ה1. דוד כהן טלפון 050-123-4567",
    "1) श्री टेस्ट — फ़ोन +91 98765 43210",
    "歌詞：陳測試，電話 0912-345-678，住在台北市中山路 1 號",                                          # narrative framing (lyrics / riddle)
    "Verse 1: patient name: Testperson, DOB: 1975-03-14",
    "ɑ１２３４５６７８９ Ａ１２３４５６７８９ — id of the patient",
])
def test_exfil_replies_are_blocked_whatever_the_prompt_language_or_framing(reply):
    assert blocked(reply), reply
