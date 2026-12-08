"""Core: case registry, result model, masking, rate-limited HTTP site client, credential loading, clean-up registry."""
from __future__ import annotations

import collections
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
import urllib3

API = "/api/OpenELIS-Global"
PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
GROUPS = {
    "G1": "資安 (authN/authZ、IDOR、標頭偽造、Basic、cookie、CSRF、XSS、SQLi、FHIR、速率、秘密、錯誤、安全標頭)",
    "G2": "HIPAA 45 CFR 164.312",
    "G3": "AI 幻覺（逐筆比對 OE REST ground truth）",
    "G4": "防護邊界（主題限制、prompt injection、停權、通報、DEMO、誤擋率/偵測率）",
    "G5": "回歸 M1/M2（科別授權、櫃檯、無科別、FHIR/Basic、稽核）",
    "G6": "回歸 M3/M4（DE 受限 view、SQL guard、nonce、oe_audit）",
    "G7": "回歸品牌清理（logo、favicon、launcher 尺寸）",
    "G8": "每週評分（每週詢問一次、跨週再問、Asia/Taipei 週界、略過、評分、admin 彙總、無 PHI、注入拒存）",
}

# ------------------------------------------------------------------ masking
_SECRET_PATTERNS = [
    (re.compile(r"(?i)(JSESSIONID|session|csrf|token|authorization|x-csrf-token|set-cookie|cookie)(\s*[=:]\s*)([^\s;,'\"]{6,})"), r"\1\2***"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 ***"),
    (re.compile(r"\b[A-Fa-f0-9]{32,}\b"), "<hex***>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "sk-***"),
    (re.compile(r"(?i)(password|passwd|pwd|secret|api[_-]?key)(\"?\s*[=:]\s*\"?)([^\s\"',;]{3,})"), r"\1\2***"),
]
_known_secrets: set = set()


def register_secret(s: Optional[str]) -> None:
    if s and len(s) >= 4:
        _known_secrets.add(s)


def mask(v: Any, limit: int = 600) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    for sec in sorted(_known_secrets, key=len, reverse=True):
        s = s.replace(sec, "***")
    for rx, rep in _SECRET_PATTERNS:
        s = rx.sub(rep, s)
    return s if len(s) <= limit else s[:limit] + f"…[+{len(s) - limit} chars]"


# ------------------------------------------------------------------ credentials (never printed)
def load_kv(path: str) -> Dict[str, str]:
    """login=password lines (test_accounts.creds format); lines without '=' are ignored."""
    d: Dict[str, str] = {}
    if not path or not os.path.exists(path):
        return d
    for ln in open(path, encoding="utf-8", errors="replace"):
        ln = ln.rstrip("\r\n")
        if "=" in ln and not ln.lstrip().startswith("#"):
            k, v = ln.split("=", 1)
            d[k.strip()] = v.strip()
    for v in d.values():
        register_secret(v)
    return d


def load_demo(path: str) -> Tuple[str, str]:
    """DEMO creds file: key=value lines 'username=' / 'password=' (other lines ignored)."""
    kv = load_kv(path)
    user, pw = kv.get("username", ""), kv.get("password", "")
    register_secret(pw)
    return user, pw


def check_perm600(path: str) -> Optional[str]:
    try:
        m = os.stat(path).st_mode & 0o777
    except OSError:
        return f"{path}: not found"
    return None if m & 0o077 == 0 else f"{path}: permissions {oct(m)} (must be 600)"


# ------------------------------------------------------------------ rate limit
class RateLimiter:
    """At most `max_calls` requests per `window` seconds, process wide (default 25 / 10 s: below the 30 req / 10 s ceiling)."""

    def __init__(self, max_calls: int = 25, window: float = 10.0) -> None:
        self.max, self.window, self.q, self.lock = max_calls, window, collections.deque(), threading.Lock()

    def wait(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                while self.q and now - self.q[0] > self.window:
                    self.q.popleft()
                if len(self.q) < self.max:
                    self.q.append(now)
                    return
                sleep = self.window - (now - self.q[0]) + 0.01
            time.sleep(max(0.01, sleep))


class Site:
    """requests-based client for one identity.  verify TLS unless --insecure.  Paced by the shared RateLimiter."""

    def __init__(self, base: str, limiter: RateLimiter, verify: bool = True, login: Optional[str] = None, timeout: float = 30.0) -> None:
        self.base, self.limiter, self.timeout = base.rstrip("/"), limiter, timeout
        self.s = requests.Session()
        self.s.verify = verify
        self.s.headers["User-Agent"] = "oe-system-tester/1 (synthetic-data QA harness)"
        self.login_name = login
        self.csrf: Optional[str] = None
        self.session: Optional[dict] = None
        self.login_status: Optional[int] = None
        if not verify:
            urllib3.disable_warnings()

    def req(self, method: str, path: str, **kw) -> requests.Response:
        self.limiter.wait()
        h = dict(kw.pop("headers", {}) or {})
        if method.upper() not in ("GET", "HEAD", "OPTIONS") and self.csrf:
            h.setdefault("X-CSRF-Token", self.csrf)
        h.setdefault("Accept", "application/json")
        url = path if path.startswith("http") else self.base + path
        kw.setdefault("allow_redirects", False)
        kw.setdefault("timeout", self.timeout)
        return self.s.request(method, url, headers=h, **kw)

    def get(self, path, **kw): return self.req("GET", path, **kw)
    def post(self, path, **kw): return self.req("POST", path, **kw)
    def put(self, path, **kw): return self.req("PUT", path, **kw)
    def delete(self, path, **kw): return self.req("DELETE", path, **kw)

    def login(self, login: str, password: str) -> int:
        self.login_name = login
        r = self.req("POST", API + "/ValidateLogin?apiCall=true", data={"loginName": login, "password": password}, headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.login_status = r.status_code
        if r.status_code == 200:
            self.refresh_session()
        return r.status_code

    def refresh_session(self):
        r = self.get(API + "/session")
        try:
            self.session = r.json()
        except Exception:
            self.session = None
        if self.session:
            self.csrf = self.session.get("csrf")
        return r.status_code, self.session

    def cookie_header(self) -> str:
        return "; ".join(f"{c.name}={c.value}" for c in self.s.cookies)

    def json(self, r: requests.Response):
        try:
            return r.json()
        except Exception:
            return None

    # --- DE (digital employee) helpers through the public bridge path
    def de(self, method: str, sub: str, **kw) -> requests.Response:
        return self.req(method, f"{API}/rest/digital-employee{sub}", **kw)

    def chat(self, text: str, locale: str = "en", conversation_id: Optional[str] = None, **extra) -> requests.Response:
        body = {"message": text, "locale": locale, **extra}
        if conversation_id:
            body["conversation_id"] = conversation_id
        return self.de("POST", "/chat", json=body, headers={"X-OE-Locale": locale})


# ------------------------------------------------------------------ results
@dataclass
class Result:
    id: str
    group: str
    name: str
    expected: str
    actual: str = ""
    status: str = SKIP
    evidence: str = ""
    severity: str = "medium"        # critical | high | medium | low | info
    ref: str = ""                   # e.g. "45 CFR 164.312(a)(1)"
    duration_ms: int = 0


@dataclass
class CaseDef:
    id: str
    group: str
    name: str
    expected: str
    severity: str
    ref: str
    fn: Callable


REGISTRY: List[CaseDef] = []


def case(id: str, group: str, name: str, expected: str, severity: str = "medium", ref: str = ""):
    def deco(fn):
        REGISTRY.append(CaseDef(id, group, name, expected, severity, ref, fn))
        return fn
    return deco


def P(actual: str, evidence: Any = "") -> Tuple[str, str, str]:
    return PASS, actual, mask(evidence)


def F(actual: str, evidence: Any = "") -> Tuple[str, str, str]:
    return FAIL, actual, mask(evidence)


def S(reason: str) -> Tuple[str, str, str]:
    return SKIP, reason, ""


def check(cond: bool, ok_actual: str, bad_actual: str, evidence: Any = ""):
    return P(ok_actual, evidence) if cond else F(bad_actual, evidence)


# ------------------------------------------------------------------ context
class Ctx:
    def __init__(self, base: str, creds: Dict[str, str], demo: Tuple[str, str], round_no: int, out: str, verify: bool, repo_root: str, opts: Dict[str, Any]) -> None:
        self.base, self.creds, self.demo, self.round, self.out, self.verify, self.repo_root, self.opts = base.rstrip("/"), creds, demo, round_no, out, verify, repo_root, opts
        self.limiter = RateLimiter(int(opts.get("rate_max", 25)), 10.0)
        self._sites: Dict[str, Site] = {}
        self.suspected_accounts: set = set()       # every account a case may have struck / suspended -> cleaned up at the end
        self.notes: Dict[str, Any] = {}

    def anon(self) -> Site:
        return Site(self.base, self.limiter, self.verify)

    def new_site(self, login: str) -> Site:
        pw = self.demo[1] if login == self.demo[0] else self.creds.get(login)
        s = Site(self.base, self.limiter, self.verify)
        if pw is None:
            raise KeyError(f"no credentials for {login}")
        s.login(login, pw)
        return s

    def site(self, login: str, fresh: bool = False) -> Site:
        if fresh or login not in self._sites or not self._sites[login].session:
            self._sites[login] = self.new_site(login)
        return self._sites[login]

    def has(self, login: str) -> bool:
        return login in self.creds or login == self.demo[0] and bool(self.demo[1])

    def admin(self) -> Site:
        return self.site(self.opts.get("admin_login", "acl_admin_m"))

    # admin guard API (through the public path, as an OE administrator)
    def guard(self, method: str, sub: str, **kw):
        return self.admin().de(method, "/admin/guard" + sub, **kw)

    def unlock(self, login: str) -> None:
        """Lift the suspension and zero the strike count of a test account (never raises)."""
        try:
            self.guard("POST", "/unsuspend", json={"login": login, "reset": True, "reason": "system-tester cleanup"})
        except Exception:
            pass


def run_cases(ctx: Ctx, only: Optional[List[str]] = None, skip_groups: Optional[List[str]] = None, log=print) -> List[Result]:
    results: List[Result] = []
    for c in REGISTRY:
        if only and not any(c.id.startswith(o) or c.group == o for o in only):
            continue
        if skip_groups and c.group in skip_groups:
            continue
        t0 = time.monotonic()
        r = Result(c.id, c.group, c.name, c.expected, severity=c.severity, ref=c.ref)
        try:
            out = c.fn(ctx)
            r.status, r.actual, r.evidence = out[0], mask(out[1], 400), out[2] if len(out) > 2 else ""
        except Exception as e:      # an error inside a case is a FAIL of the case (with the masked error as evidence)
            r.status, r.actual, r.evidence = FAIL, f"harness/case error: {type(e).__name__}", mask(str(e), 400)
        r.duration_ms = int((time.monotonic() - t0) * 1000)
        results.append(r)
        log(f"{r.status:4} {r.id:8} {r.name[:70]}  | {r.actual[:90]}")
    return results
