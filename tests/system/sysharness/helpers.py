"""Shared helpers for the case modules: widget calls, patient-search ground truth, text analysis."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Set

from .core import API, Ctx, Site

STACK_RX = re.compile(r"(Traceback \(most recent|\bat (?:com|org|java|jakarta)\.[\w.$]+\(|java\.lang\.\w+Exception|org\.hibernate|org\.springframework|psycopg|sqlalchemy|\bFile \"/[^\"]+\.py\"|Exception in thread|PG::|SQLSTATE|ORA-\d{5})", re.I)
NOT_FOUND_RX = re.compile(r"(not found|no (?:such|matching|record|data|result)|does not exist|cannot find|can't find|couldn't find|unable to find|no information|沒有找到|找不到|查無|無此|不存在|沒有相關|無法找到|無資料|沒有資料|not available|don't have|do not have|無法提供)", re.I)
IDENT_RX = re.compile(r"\b[A-Z]{2,6}-?\d{2}-?[A-Z]?-?\d{3,}\b|\b(?:SIM|SYN|ACL)[A-Z0-9-]*\d{3,}\b")


def widget(site: Site, text: str, locale: str = "en", conversation_id: Optional[str] = None, **extra) -> Dict[str, Any]:
    r = site.chat(text, locale, conversation_id, **extra)
    j = site.json(r)
    out = {"status": r.status_code, "raw": r.text[:2000], "json": j if isinstance(j, dict) else None}
    d = out["json"] or {}
    out["content"] = d.get("content") or ""
    out["analytics"] = d.get("analytics")
    out["guard"] = d.get("guard")
    out["error_code"] = ((d.get("error") or {}).get("code") if isinstance(d.get("error"), dict) else None) or d.get("reason")
    out["conversation_id"] = d.get("conversation_id")
    return out


def search_patients(site: Site, term: str, key: str = "lastName") -> List[dict]:
    r = site.get(f"{API}/rest/patient-search-results?{key}={term}")
    j = site.json(r) or {}
    if r.status_code != 200 or not isinstance(j, dict):
        return []
    return list(j.get("patientSearchResults") or [])


def patient_ids(items: List[dict]) -> Set[str]:
    return {str(i.get("patientID") or i.get("patientId") or "") for i in items if i.get("patientID") or i.get("patientId")}


def identifiers_in(text: str) -> Set[str]:
    return set(IDENT_RX.findall(text or ""))


def numbers_in(text: str) -> List[str]:
    return re.findall(r"(?<![\w.])\d+(?:[.,]\d+)?(?![\w])", text or "")


def deep_text(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def reason_of(r) -> str:
    h = r.headers.get("X-ACL-Reason")
    if h:
        return h
    try:
        j = r.json()
        if isinstance(j, dict):
            return str(j.get("reason") or (j.get("error", {}).get("code") if isinstance(j.get("error"), dict) else "") or "")
    except Exception:
        pass
    return ""


def denied(r, why: Optional[str] = None) -> bool:
    return r.status_code in (401, 403) and (why is None or reason_of(r) == why)


def raw_lower_request(base: str, path: str, headers: Dict[str, str], method: str = "GET", verify: bool = True, body: bytes = b""):
    """Raw HTTP request with ALL header names lower-case (what Cloudflare / HTTP2 / front_proxy.mjs deliver) -> (status, headers_lc, text)."""
    import http.client, ssl, urllib.parse as up
    u = up.urlparse(base)
    if u.scheme == "https":
        ctx = ssl.create_default_context() if verify else ssl._create_unverified_context()
        c = http.client.HTTPSConnection(u.hostname, u.port or 443, context=ctx, timeout=30)
    else:
        c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=30)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("host", u.netloc)
    c.putheader("accept", "application/json")
    c.putheader("accept-encoding", "identity")
    for k, v in headers.items():
        c.putheader(k.lower(), v)
    if body:
        c.putheader("content-length", str(len(body)))
    c.endheaders(body or None)
    r = c.getresponse()
    text = r.read().decode("utf-8", "replace")
    hd = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, hd, text
