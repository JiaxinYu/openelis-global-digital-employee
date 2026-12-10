"""Chat tool ``run_clinical_rule_check`` (modes: ast_validate | mdro_screen).

Read-only: evaluates the deterministic rules over a configured SYNTHETIC fixture
(``CDSS_FIXTURE_DIR``, micro-synth small profile). Nothing is written back to OE; no query
template is added; ``TEMPLATE_REQUIRED_ROLES`` is untouched. Output is a review prompt with
banner, disclaimer and "pending technologist confirmation". Every call writes a PHI-access
audit entry (H-3) through ``record_audit_log``. Case fields never enter an LLM prompt.
"""
from __future__ import annotations

import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.audit.phi_access import DEFAULT_PSEUDONYMS, build_phi_access_entry
from app.audit.service import record_audit_log
from app.clinical import ast_rules as R
from app.clinical.microsynth_adapter import MicroSynthDataset
from app.clinical.oe_micro import load_oe_dataset
from app.core.auth import ROLE_RESULTS, ROLE_VALIDATION, AgentUserContext
from app.core.errors import AgentError
from app.llm.provider import DataClass

# Independent permission constant (does NOT touch TEMPLATE_REQUIRED_ROLES); Global Administrator passes via has_any_role.
CLINICAL_RULE_CHECK_ROLES = (ROLE_RESULTS, ROLE_VALIDATION)
MODES = ("ast_validate", "mdro_screen")
PURPOSE_BY_MODE = {"ast_validate": "LAB_REVIEW", "mdro_screen": "MDRO_SCREEN"}
_ISOLATE_RE = re.compile(r"^SYN-I\d{6}$")
TOOL_NAME = "run_clinical_rule_check"

BANNER_ZH = "【合成資料示範｜非臨床】data_source=synthetic_fixture：以下為規則複核提示，不是臨床判讀。"
BANNER_EN = "[SYNTHETIC DEMO | NON-CLINICAL] data_source=synthetic_fixture: the following is a rule review prompt, not a clinical interpretation."
# T33-IMP-01: the review can also read the OpenELIS micro / AST data inside the user's lab-unit scope (CDSS_DATA_SOURCE = fixture | oe | both | auto)
SOURCES = ("fixture", "oe", "both", "auto")
SRC_FIXTURE, SRC_OE, SRC_BOTH = "synthetic_fixture", "oe_scoped", "oe_scoped+synthetic_fixture"
BANNER_OE_ZH = "【非臨床】data_source=oe_scoped：以下為依您的檢驗單位範圍讀取 OpenELIS 微生物／藥敏資料的規則複核提示（彙總，不含個人識別），藥敏判讀標準為合成示範表，不是臨床判讀。"
BANNER_OE_EN = ("[NON-CLINICAL] data_source=oe_scoped: rule review prompts over the OpenELIS microbiology / AST data inside your lab-unit scope (aggregate, no person-level identifiers); "
                "the breakpoint table is a synthetic demo table. Not a clinical interpretation.")
HINT_ZH = "可建立建議：由醫檢師在任務流程建立（聊天不會自動建立任務）。"
HINT_EN = "A suggestion can be created by a technologist in the task workflow (chat never creates tasks automatically)."


@lru_cache(maxsize=2)
def _load(path: str) -> MicroSynthDataset:
    return MicroSynthDataset(path)


def _audit(db: Session, ctx: AgentUserContext, mode: str, outcome: str, count: int, pseudo: Optional[str],
           duration_ms: int, error_code: Optional[str] = None, source: str = SRC_FIXTURE) -> Dict[str, Any]:
    entry = build_phi_access_entry(
        ctx.user_id, ctx.roles, TOOL_NAME, PURPOSE_BY_MODE.get(mode), pseudo, DataClass.L1, count,
        "chat_response", outcome)
    record_audit_log(
        db, user_id=ctx.user_id, login_name=ctx.login_name, user_roles=ctx.roles, action_type="PHI_ACCESS",
        tier=0, tool_name=TOOL_NAME, input_summary={"phi_access": entry, "mode": mode if mode in MODES else "invalid", "data_source": source},
        outcome=outcome, error_code=error_code, duration_ms=duration_ms, client_ip=ctx.client_ip, commit=False)
    return entry


def run_clinical_rule_check(db: Session, settings: Any, ctx: AgentUserContext, args: Dict[str, Any],
                            locale: str = "zh-TW", *, allow_task_creation: bool = False, clinlims_engine: Any = None) -> Dict[str, Any]:
    t0 = time.monotonic()
    mode = str(args.get("mode") or "")
    ms = lambda: int((time.monotonic() - t0) * 1000)  # noqa: E731
    if not ctx.has_any_role(CLINICAL_RULE_CHECK_ROLES):
        _audit(db, ctx, mode, "DENIED", 0, None, ms(), "RBAC_FORBIDDEN")
        raise AgentError(code="RBAC_FORBIDDEN", status_code=403,
                         message="Results, Validation or Global Administrator role is required for clinical rule checks.",
                         localized_message="需要 Results、Validation 或系統管理員角色才能使用臨床規則複核。")
    if mode not in MODES:
        _audit(db, ctx, mode, "DENIED", 0, None, ms(), "VALIDATION_ERROR")
        raise AgentError(code="VALIDATION_ERROR", status_code=422, message="mode must be ast_validate or mdro_screen.",
                         localized_message="mode 必須是 ast_validate 或 mdro_screen。")
    fixture = str(getattr(settings, "cdss_fixture_dir", "") or "")
    if not fixture or not Path(fixture, "manifest.json").exists():
        _audit(db, ctx, mode, "FAILED", 0, None, ms(), "FIXTURE_UNAVAILABLE")
        zh = "尚未設定合成資料集（CDSS_FIXTURE_DIR），無法執行規則複核。本功能僅使用合成資料。"
        en = "No synthetic fixture is configured (CDSS_FIXTURE_DIR); rule check cannot run. This feature uses synthetic data only."
        return _envelope(mode, locale, text_zh=zh, text_en=en, body={"available": False, "error_code": "FIXTURE_UNAVAILABLE"})
    try:
        ds = _load(fixture)
    except Exception:  # noqa: BLE001  P-02: incompatible / broken fixture -> structured FIXTURE_UNAVAILABLE, never a 500 (message carries no path / PHI)
        _audit(db, ctx, mode, "FAILED", 0, None, ms(), "FIXTURE_UNAVAILABLE")
        return _envelope(mode, locale, text_zh="合成資料集不相容或無法讀取（需 micro-synth small profile、seed 42/43/44（請用 `python -m microsynth generate --seed 42 --profile small` 產生）），無法執行規則複核。本功能僅使用合成資料。",
                         text_en="The synthetic fixture is incompatible or unreadable (micro-synth small profile with seed 42/43/44 required; generate it with `python -m microsynth generate --seed 42 --profile small`); rule check cannot run. This feature uses synthetic data only.",
                         body={"available": False, "error_code": "FIXTURE_UNAVAILABLE"})
    ref = str(args.get("isolate_ref") or "")
    pseudo: Optional[str] = None
    if ref:
        if not _ISOLATE_RE.match(ref) or ref not in ds.truth:
            _audit(db, ctx, mode, "DENIED", 0, None, ms(), "VALIDATION_ERROR")
            raise AgentError(code="VALIDATION_ERROR", status_code=422, message="Unknown synthetic isolate reference.",
                             localized_message="找不到指定的合成 isolate。")
        pseudo = DEFAULT_PSEUDONYMS.for_subject(ref)
        review = R.review_isolate(ds.provider, ds.build_input(ref))
        body = {"available": True, "scope": "single", "result": _public_review(review, mode)}
        count = 1
    else:
        source = SRC_FIXTURE
        pref = str(getattr(settings, "cdss_data_source", "auto") or "auto").lower()
        pref = pref if pref in SOURCES else "auto"
        oe_ds = load_oe_dataset(clinlims_engine, ctx, settings) if pref in ("oe", "both", "auto") else None
        if oe_ds is not None and len(oe_ds) == 0:
            oe_ds = None                                                       # nothing of the user's unit in OpenELIS -> fixture (auto / both) or "no data" (oe)
        fallback = None
        if oe_ds is None and pref == "oe":
            _audit(db, ctx, mode, "FAILED", 0, None, ms(), "OE_DATA_UNAVAILABLE", source=SRC_OE)
            return _envelope(mode, locale, text_zh="您的檢驗單位範圍內沒有可複核的 OpenELIS 微生物／藥敏資料（或資料來源暫時無法讀取），因此無法執行規則複核。",
                             text_en="There is no OpenELIS microbiology / AST data inside your lab-unit scope to review (or the source is temporarily unreadable); the rule check cannot run.",
                             body={"available": False, "error_code": "OE_DATA_UNAVAILABLE"}, source=SRC_OE)
        if oe_ds is None and pref in ("auto", "both"):
            fallback = "oe_data_not_available_for_scope"
        if oe_ds is not None:
            items = [(i.isolate_id, i) for i in oe_ds.iter_inputs()]
            source = SRC_OE
            if pref == "both":
                items += [(iid, ds.build_input(iid)) for iid in ds.isolate_ids()]
                source = SRC_BOTH
            body, count = _aggregate(ds.provider, items, mode, expose_ids=False, total=len(items)), len(items)
        else:
            body, count = _aggregate(ds.provider, [(iid, ds.build_input(iid)) for iid in ds.isolate_ids()], mode, expose_ids=True, total=len(ds.truth)), len(ds.truth)
            if fallback:
                body["source_fallback"] = fallback
        body["data_source"] = source
    if args.get("create_suggestion") and ref:
        # Chat never creates tasks (HINT_*): the orchestrator does not pass allow_task_creation, so an LLM-supplied `create_suggestion`
        # argument is ignored.  Only an explicit server-side caller (task workflow) may opt in.
        if allow_task_creation:
            body["task"] = _maybe_create_task(db, ctx, review, mode)
        else:
            body["task_creation"] = "not_created_in_chat"
    source = body.get("data_source") or SRC_FIXTURE
    entry = _audit(db, ctx, mode, "SUCCESS", count, pseudo, ms(), source=source)
    body["phi_access_entry_purpose"] = entry["purpose_of_use"]
    s = body.get("summary") or {}
    kind_zh, kind_en = ("合成", "synthetic") if source == SRC_FIXTURE else ("", "") if source == SRC_OE else ("OpenELIS＋合成", "OpenELIS + synthetic")
    zh = f"規則複核（{mode}）：共檢視 {count} 筆{kind_zh} isolate。" + (
        f" 其中 {s.get('with_findings')} 筆有複核提示。" if mode == "ast_validate" and "with_findings" in s else "")
    en = f"Rule check ({mode}): reviewed {count} {kind_en + ' ' if kind_en else ''}isolates." + (
        f" {s.get('with_findings')} have review prompts." if mode == "ast_validate" and "with_findings" in s else "")
    return _envelope(mode, locale, text_zh=zh, text_en=en, body=body, breakpoint_version=ds.provider.version, source=source)


def _envelope(mode: str, locale: str, *, text_zh: str, text_en: str, body: Dict[str, Any],
              breakpoint_version: Optional[str] = None, source: str = SRC_FIXTURE) -> Dict[str, Any]:
    zh = locale.lower().startswith("zh")
    banner_zh, banner_en = (BANNER_ZH, BANNER_EN) if source == SRC_FIXTURE else (BANNER_OE_ZH, BANNER_OE_EN)
    out = {
        "data_source": source,
        "mode": mode,
        "banner": banner_zh if zh else banner_en,
        "disclaimer": R.DISCLAIMER_ZH if zh else R.DISCLAIMER_EN,
        "status": R.PENDING_ZH if zh else "Pending technologist confirmation",
        "rule_version": R.RULE_VERSION,
        "breakpoint_version": breakpoint_version,
        "hint": HINT_ZH if zh else HINT_EN,
        "summary_text": "\n".join([banner_zh if zh else banner_en, text_zh if zh else text_en,
                                   R.DISCLAIMER_ZH if zh else R.DISCLAIMER_EN,
                                   (R.PENDING_ZH if zh else "Pending technologist confirmation"),
                                   HINT_ZH if zh else HINT_EN]),
    }
    out.update(body)
    return out


def _public_review(review: Dict[str, Any], mode: str) -> Dict[str, Any]:
    if mode == "ast_validate":
        return {"findings": [{k: f[k] for k in ("rule_id", "antibiotic", "mdro_class", "message_zh", "message_en")}
                             for f in review["findings"]]}
    return {"mdro_screen": {c: {"screen": v["screen"], "suspected": v["suspected"], "evidence": v["evidence"],
                                **({"wording_zh": v["wording_zh"], "wording_en": v["wording_en"]} if "wording_zh" in v else {})}
                            for c, v in review["mdro_screen"].items() if v["screen"] != "not_applicable"}}


def _aggregate(provider: Any, items: List[Tuple[str, Any]], mode: str, *, expose_ids: bool, total: int) -> Dict[str, Any]:
    """Aggregate review over (isolate id, IsolateInput).  expose_ids=False (OpenELIS data): no isolate reference leaves the aggregate."""
    by_rule: Dict[str, int] = {}
    flagged = []
    counts: Dict[str, Dict[str, int]] = {c: {"positive": 0, "negative": 0, "indeterminate": 0} for c in R.MDRO_CLASSES}
    with_findings = 0
    for iid, inp in items:
        rv = R.review_isolate(provider, inp)
        if mode == "ast_validate":
            if rv["findings"]:
                with_findings += 1
                for f in rv["findings"]:
                    by_rule[f["rule_id"]] = by_rule.get(f["rule_id"], 0) + 1
                if expose_ids and len(flagged) < 5:
                    flagged.append({"isolate_ref": iid, "rule_ids": sorted({f["rule_id"] for f in rv["findings"]})})
        else:
            for c, v in rv["mdro_screen"].items():
                if v["screen"] in counts[c]:
                    counts[c][v["screen"]] += 1
    if mode == "ast_validate":
        out = {"available": True, "scope": "aggregate",
               "summary": {"isolates": total, "with_findings": with_findings, "by_rule": dict(sorted(by_rule.items()))}}
        if expose_ids:
            out["flagged_examples"] = flagged
        return out
    return {"available": True, "scope": "aggregate",
            "summary": {"isolates": total, "screen_counts": counts,
                        "esbl_wording_zh": R.ESBL_WORDING_ZH, "esbl_wording_en": R.ESBL_WORDING_EN}}


def _maybe_create_task(db: Session, ctx: AgentUserContext, review: Dict[str, Any], mode: str) -> Dict[str, Any]:
    from app.collab import task_service as ts

    out = ts.create_task_from_review(db, review, task_type="AST_REVIEW" if mode == "ast_validate" else "MDRO_SCREEN",
                                     created_by=ts.Actor.from_ctx(ctx))
    return {"task_id": out["task_id"], "status": out["status"]}
