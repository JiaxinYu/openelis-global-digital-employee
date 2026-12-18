#!/usr/bin/env python3
"""access-gateway sidecar (M1/M2).  Two roles on one port (never published outside the compose network):

  /_acl/auth     nginx auth_request target.  200 = let nginx proxy the request to OE; 401/403 = denied (reason in X-ACL-Reason).
  everything else = "guard proxy": nginx sends selected requests (patient search, report print, requests whose JSON body carries
                 accession/analysis/patient ids) here; the sidecar takes the same decision, may inspect the body and filter the
                 JSON response, and forwards to OE itself.
Identity: the browser's session cookie is exchanged for the user via OE's own /session (cached <=10 s); account state and lab-unit
assignments come from a read-only DB role (oe_acl_ro).  Everything fails closed (DB/OE error -> 503, not allow).
"""
import fnmatch, hashlib, http.cookiejar, hmac, json, os, re, sys, threading, time, urllib.parse, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import psycopg

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit
import audit_db
import guard_client
# [login-audit:begin import]
import login_audit
login_audit.bind(sys.modules[__name__])
# [login-audit:end import]
# [mfa:begin import]
import mfa
mfa.bind(sys.modules[__name__])
# [mfa:end import]

E = os.environ.get
OE = E("OE_BASE_URL", "https://oe.openelis.org:8443").rstrip("/")
API = "/api/OpenELIS-Global"
DB_URL = E("ACL_DB_URL", "")
DEMO_LOGINS = {x.strip() for x in E("ACL_DEMO_LOGINS", "astai2026").split(",") if x.strip()}
ALLOW_DEMO = E("ACL_ALLOW_DEMO", "false").lower() == "true"
DEMO_UNIT = E("ACL_DEMO_UNIT", "").strip()      # OWC1-01: the shared DEMO account is bound to ONE lab unit (OE test_section id or name); unset -> the DEMO account has no unit scope (never whole-hospital)
BASIC_EXCEPTIONS = [x.strip() for x in E("ACL_BASIC_EXCEPTIONS", "").split(",") if x.strip()]   # path prefixes allowed to carry Authorization (default none)
IDLE_SECONDS = int(E("ACL_IDLE_MINUTES", "15")) * 60                                           # 0 = off
SEARCH_LIMIT = int(E("ACL_SEARCH_LIMIT", "20"))
MODE = E("ACL_MODE", "enforce")            # enforce | report (log would-be denials but allow: rollout / learning mode)
AUDIT_FILE = E("ACL_AUDIT_FILE", "/audit/acl_audit_v1.jsonl")
POLICY_DIR = E("ACL_POLICY_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "policy"))
SESSION_TTL = min(10, int(E("ACL_SESSION_CACHE_SECONDS", "10")))
MAX_BODY = 8 * 1024 * 1024
BACKGROUND = ["/rest/notifications", "/rest/digital-employee/notifications", "/rest/digital-employee/health", "/rest/digital-employee/context",
              "/rest/home-dashboard", "/rest/server-time", "/session", "/rest/module-registry", "/rest/results-entry/presence"]
ADMIN_ROLE = "Global Administrator"
GW_KEY = (E("ACL_GATEWAY_HMAC_KEY", "") or (open(E("ACL_GATEWAY_HMAC_KEY_FILE")).read().strip() if E("ACL_GATEWAY_HMAC_KEY_FILE") and os.path.exists(E("ACL_GATEWAY_HMAC_KEY_FILE")) else "")).encode()



class NoCookies(http.cookiejar.CookiePolicy):
    """Cookie policy that never stores and never returns a cookie.  The `oe` client is SHARED by every user: with a cookie jar, the JSESSIONID that OE returns for
    one user's /ValidateLogin was replayed on the next user's login forward, and OE's session-fixation protection then invalidated the first user's session
    (everybody already logged in was logged out whenever someone else logged in).  Cookies are only ever sent explicitly (Cookie header of the original request)."""
    netscape = True
    rfc2965 = False
    hide_cookie2 = False

    def set_ok(self, cookie, request): return False
    def return_ok(self, cookie, request): return False
    def domain_return_ok(self, domain, request): return False
    def path_return_ok(self, path, request): return False


def no_cookie_client(**kw):
    c = httpx.Client(**kw)
    c.cookies.jar.set_policy(NoCookies())
    return c


oe = no_cookie_client(verify=False, timeout=20.0, follow_redirects=False)
_lock = threading.Lock()
_sess_cache, _last_active = {}, {}
_hmac_key = None


def hkey():
    global _hmac_key
    if _hmac_key is None:
        _hmac_key = audit.load_key(os.path.join(os.path.dirname(AUDIT_FILE), ".audit_hmac_key"))
    return _hmac_key

# ───────────── policy files ─────────────
class Rule:
    def __init__(self, methods, pattern, tier):
        self.methods = {m.upper() for m in methods.split(",")} if methods != "*" else None
        self.pat = pattern; self.tier = tier
        rx = re.escape(pattern).replace(r"\*\*", "\0").replace(r"\*", "[^/]+").replace("\0", ".*")
        self.rx = re.compile("^" + rx + "$")
        self.roles = set(tier[5:].split(",")) if tier.startswith("role:") else set()

    def match(self, method, rel):
        return (self.methods is None or method in self.methods) and bool(self.rx.match(rel))


def load_policy():
    rest, nonrest, sec = [], [], None
    for ln in open(os.path.join(POLICY_DIR, "rest_allowlist.conf"), encoding="utf8"):
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        if ln.startswith("["):
            sec = ln.strip("[]"); continue
        m, p, t = ln.split()
        (rest if sec == "rest" else nonrest).append(Rule(m, p, t))
    reports = {ln.split("#")[0].strip() for ln in open(os.path.join(POLICY_DIR, "report_allowlist.conf")) if ln.split("#")[0].strip()}
    return rest, nonrest, reports


REST_RULES, NONREST_RULES, REPORTS = load_policy()

# ───────────── db ─────────────
_tl = threading.local()


def db():
    c = getattr(_tl, "c", None)
    if c is None or c.closed:
        c = psycopg.connect(DB_URL, autocommit=True, connect_timeout=3, options="-c default_transaction_read_only=on -c statement_timeout=5000")
        _tl.c = c
    return c


def q(sql, params=()):
    for attempt in (0, 1):
        try:
            with db().cursor() as cur:
                cur.execute(sql, params); return cur.fetchall()
        except psycopg.OperationalError:
            _tl.c = None
            if attempt:
                raise


def identity(login):
    """Account state is read from the DB on EVERY request (immediate effect of disable_user.sh); unit assignments likewise (tiny queries)."""
    r = q("""SELECT lu.is_admin, lu.account_disabled, lu.account_locked, COALESCE(su.is_active,'N'), su.id
             FROM clinlims.login_user lu LEFT JOIN clinlims.system_user su ON su.login_name=lu.login_name WHERE lu.login_name=%s""", (login,))
    if not r:
        return None
    is_admin, dis, locked, active, sid = r[0]
    units, has_all = set(), False
    if sid is not None:
        for (u,) in q("""SELECT m.lab_unit FROM clinlims.lab_unit_roles lr JOIN clinlims.lab_unit_role_map m
                         ON m.lab_unit_role_map_id=lr.lab_unit_role_map_id WHERE lr.system_user_id=%s""", (sid,)):
            if u == "AllLabUnits":
                has_all = True
            else:
                units.add(str(u))
        if units:   # child sections (OE: expandWithChildSections)
            for (cid,) in q("SELECT id::text FROM clinlims.test_section WHERE parent_test_section::text = ANY(%s)", (list(units),)):
                units.add(cid)
    return dict(login=login, sys_id=int(sid) if sid is not None else None, is_admin=is_admin == "Y", disabled=dis == "Y" or locked == "Y" or active != "Y",
                units=units, has_all=has_all)

def is_privileged(ident, roles=()):
    """The ONE definition of 'administrator or all-scope account' (decide() uses the same flags): login_user.is_admin / OE role Global Administrator / AllLabUnits assignment."""
    return bool(ident and (ident.get("is_admin") or ident.get("has_all") or ADMIN_ROLE in (roles or ())))


def privileged_login(name):
    """Pre-login classification of a typed login name (OWC3-04: admin accounts get a progressive delay instead of a lock).  DB only, case-insensitive (the lockout key is case-folded),
    the DEMO account is never privileged (bind_demo strips admin / all-scope).  Unknown name -> False.  DB errors propagate (the caller decides)."""
    name = str(name or "").strip()
    if not name:
        return False
    cands = {name}
    try:
        cands |= {str(r[0]) for r in q("SELECT login_name FROM clinlims.login_user WHERE lower(login_name)=lower(%s)", (name,))}
    except Exception:       # noqa: BLE001
        pass
    for c in sorted(cands):
        if c in DEMO_LOGINS:
            continue
        ident = identity(c)
        if not ident:
            continue
        if is_privileged(ident):
            return True
        if ident.get("sys_id") is not None:
            try:
                if q("""SELECT 1 FROM clinlims.system_user_role sur JOIN clinlims.system_role sr ON sr.id=sur.role_id WHERE sur.system_user_id=%s AND sr.name=%s LIMIT 1""",
                     (ident["sys_id"], ADMIN_ROLE)):
                    return True
            except Exception:   # noqa: BLE001  (schema variant: the is_admin / AllLabUnits flags above already decided)
                pass
    return False


_demo_cache = {"t": 0.0, "units": frozenset()}


def demo_units():
    """test_section ids (+ child sections) of ACL_DEMO_UNIT.  Unset / unknown / DB error -> empty set = no scope (fail closed)."""
    if not DEMO_UNIT:
        return frozenset()
    now = time.time()
    if now - _demo_cache["t"] < 30 and _demo_cache["units"]:
        return _demo_cache["units"]
    try:
        if DEMO_UNIT.isdigit():
            base = {DEMO_UNIT}
        else:
            base = {str(r[0]) for r in q("SELECT id::text FROM clinlims.test_section WHERE lower(name)=lower(%s)", (DEMO_UNIT,))}
        units = set(base)
        if base:
            for (cid,) in q("SELECT id::text FROM clinlims.test_section WHERE parent_test_section::text = ANY(%s)", (sorted(base),)):
                units.add(cid)
    except Exception:       # noqa: BLE001
        return frozenset()
    _demo_cache.update(t=now, units=frozenset(units))
    return _demo_cache["units"]


def bind_demo(ident):
    """OWC1-01: whatever OE stores for the shared DEMO login (AllLabUnits / is_admin), the gateway sees exactly the one configured unit and no admin / all-units flag."""
    ident = dict(ident)
    ident["units"] = set(demo_units())
    ident["has_all"] = False
    ident["is_admin"] = False
    return ident


# ───────────── scope (lab-unit) checks ─────────────
KEYS_ACC = {"accessionnumber", "accessiondirect", "highaccessiondirect", "labnumber", "labno", "accession", "upperrangeaccessionnumber",
            "labnumberfrom", "labnumberto", "lab_number", "accession_number"}
KEYS_PAT = {"patientid", "patientpk", "patient_id", "patientidentifier"}
KEYS_SMP = {"sampleid", "sample_id", "sampleitemid", "orderid"}
KEYS_ANA = {"analysisid", "analysis_id"}
PATH_IDS = [  # (regex on path relative to API, kind, group)  -- only formats confirmed in the controllers (see README_zh.md §5)
    (r"^/rest/GenericSampleOrder/([^/]+)$", "acc"), (r"^/rest/results-entry/analysis/(\d+)/", "ana"),
    (r"^/rest/AccessionValidation/analysis/(\d+)/", "ana"), (r"^/rest/sample-acceptance-checklist/(?:order|sample)/(\d+)", "smp"),
    (r"^/rest/sample-acceptance-checklist/sample-item/(\d+)", "item"), (r"^/rest/order/([^/]+)/attachments", "acc"),
    (r"^/rest/qa-checklist/by-lab-number/([^/]+)$", "acc"), (r"^/rest/qa-checklist/(\d+)$", "smp"), (r"^/rest/storage/sample-items/(\d+)", "item"),
    (r"^/rest/reportQueue/orders/(\d+)$", "smp"), (r"^/rest/order-override/([^/]+)$", "acc"), (r"^/rest/box-sample/by-sample/(\d+)$", "smp"),
    (r"^/rest/sample/unassigned-by-accession/([^/]+)$", "acc"), (r"^/rest/patient-id-documents/(\d+)", "pat"), (r"^/rest/patient-photos/(\d+)/", "pat"), (r"^/rest/patient/merge/details/(\d+)$", "pat"),
    (r"^/rest/sample-type-requests/sample/(\d+)/", "smp"), (r"^/rest/order/(\d+)/items$", "smp"),
]
PATH_IDS = [(re.compile(a), b) for a, b in PATH_IDS]
DEMOGRAPHIC_ONLY = ("/rest/patient-details", "/rest/patient-photos")   # Reception may read any patient's demographics + photo (D2, the patient-search card shows both)
# RT-AB-B (supersedes AUTHZ-06 for ID documents): scanned identity documents are NOT demographics.  A Reception user may read them only for a patient that is visible in
# one of the user's units (same VIS_SQL rule as every other patient id check).  A patient with no sample at all belongs to no unit yet (just registered) -> not "another unit's" patient.
# Writes (PUT/DELETE /{documentId}) carry a document id, not a patient id, so they keep the previous Reception exception (see AB_DONE caveats).
ID_DOC_PREFIX = "/rest/patient-id-documents"


def _is_id_doc(rel):
    return rel == ID_DOC_PREFIX or rel.startswith(ID_DOC_PREFIX + "/")


MAX_WALK_DEPTH, MAX_WALK_LIST = 12, 5000


def collect_ids(rel, query, body):
    # "bad" collects reasons why the request cannot be judged by id (RT-WB-01/03): non-ASCII digits, walk limits. Non-empty => fail closed.
    ids = {"acc": set(), "pat": set(), "smp": set(), "ana": set(), "item": set(), "bad": set()}
    for rx, kind in PATH_IDS:
        m = rx.match(rel)
        if m:
            ids[kind].add(m.group(1))
    for k, vals in urllib.parse.parse_qs(query, keep_blank_values=False).items():
        kl = k.lower()
        for v in vals:
            v = v.strip()                       # RT-WB-10: same normalisation as body values
            if not v: continue
            if kl in KEYS_ACC: ids["acc"].add(v)
            elif kl in KEYS_PAT: ids["pat"].add(v)
            elif kl == "sampleid": ids["smp"].add(v)
            elif kl == "sampleitemid": ids["item"].add(v)
            elif kl in KEYS_ANA: ids["ana"].add(v)
    if body is not None:
        def walk(o, depth=0):
            if depth > MAX_WALK_DEPTH:
                ids["bad"].add("depth"); return     # RT-WB-03: never silently ignore what is below the limit
            if isinstance(o, dict):
                for k, v in o.items():
                    kl = str(k).lower()
                    if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip():
                        s = str(v).strip()
                        if kl in KEYS_ACC: ids["acc"].add(s)
                        elif kl in KEYS_PAT: ids["pat"].add(s)
                        elif kl in ("sampleid", "sample_id", "orderid"): ids["smp"].add(s)
                        elif kl == "sampleitemid": ids["item"].add(s)
                        elif kl in KEYS_ANA: ids["ana"].add(s)
                    else:
                        walk(v, depth + 1)
            elif isinstance(o, list):
                if len(o) > MAX_WALK_LIST: ids["bad"].add("list")
                for x in o[:MAX_WALK_LIST]: walk(x, depth + 1)
        walk(body)
    for kind in ("pat", "smp", "ana", "item"):
        if any(not v.isascii() and any(c.isdigit() for c in v) for v in ids[kind]):
            ids["bad"].add("nonascii_digit")    # RT-WB-01: \d matches Unicode Nd; upstream may normalise them to a real id
    return ids


VIS_SQL = """(EXISTS (SELECT 1 FROM clinlims.sample_item si JOIN clinlims.analysis a ON a.sampitem_id=si.id WHERE si.samp_id=s.id AND a.test_sect_id::text = ANY(%(u)s))
   OR (NOT EXISTS (SELECT 1 FROM clinlims.sample_item si JOIN clinlims.analysis a ON a.sampitem_id=si.id WHERE si.samp_id=s.id)
       AND (s.sys_user_id = %(me)s OR %(rec)s)))"""   # D5: sample without analysis -> creator + Reception only (direct-ID access only)


def _num(vs):
    return [v for v in vs if re.fullmatch(r"[0-9]{1,18}", v)]


def out_of_scope(ids, ident, is_reception, rel, method="GET"):
    """Return (kind,value) of the first id that resolves to existing data outside the user's lab units, else None."""
    p = dict(u=sorted(ident["units"]), me=ident["sys_id"] or -1, rec=bool(is_reception))
    if ids.get("bad"):
        return ("unresolvable", ",".join(sorted(ids["bad"])))   # fail closed
    samples = set()
    if ids["acc"]:
        accs = set(ids["acc"])
        for a in list(accs):
            m = re.match(r"^(.*)-\d+$", a)
            if m: accs.add(m.group(1))
        samples |= {str(r[0]) for r in q("SELECT id FROM clinlims.sample WHERE accession_number = ANY(%s)", (sorted(accs),))}
    if ids["smp"]:
        samples |= {str(r[0]) for r in q("SELECT id FROM clinlims.sample WHERE id::text = ANY(%s)", (_num(ids["smp"]),))}
    if ids["item"]:
        samples |= {str(r[0]) for r in q("SELECT samp_id FROM clinlims.sample_item WHERE id::text = ANY(%s)", (_num(ids["item"]),))}
    if ids["ana"]:
        samples |= {str(r[0]) for r in q("SELECT si.samp_id FROM clinlims.analysis a JOIN clinlims.sample_item si ON si.id=a.sampitem_id WHERE a.id::text = ANY(%s)", (_num(ids["ana"]),))}
    if samples:
        vis = {str(r[0]) for r in q(f"SELECT s.id FROM clinlims.sample s WHERE s.id::text = ANY(%(ids)s) AND {VIS_SQL}", dict(p, ids=sorted(samples)))}
        bad = samples - vis
        if bad:
            return ("sample", sorted(bad)[0])
    if ids["pat"]:
        pats = _num(ids["pat"])
        if is_reception and (rel.startswith(DEMOGRAPHIC_ONLY) or (_is_id_doc(rel) and method != "GET")):
            return None
        if is_reception and _is_id_doc(rel):      # RT-AB-B: ID-document read -> same-unit only
            ok = {str(r[0]) for r in q(f"SELECT DISTINCT sh.patient_id FROM clinlims.sample_human sh JOIN clinlims.sample s ON s.id=sh.samp_id WHERE sh.patient_id::text = ANY(%(pp)s) AND {VIS_SQL}", dict(p, pp=pats))}
            owned = {str(r[0]) for r in q("SELECT DISTINCT patient_id FROM clinlims.sample_human WHERE patient_id::text = ANY(%s)", (pats,))}
            existing = {str(r[0]) for r in q("SELECT id FROM clinlims.patient WHERE id::text = ANY(%s)", (pats,))}
            bad = (existing & owned) - ok
            return ("patient", sorted(bad)[0]) if bad else None
        ok = {str(r[0]) for r in q(f"SELECT DISTINCT sh.patient_id FROM clinlims.sample_human sh JOIN clinlims.sample s ON s.id=sh.samp_id WHERE sh.patient_id::text = ANY(%(pp)s) AND {VIS_SQL}", dict(p, pp=pats))}
        existing = {str(r[0]) for r in q("SELECT id FROM clinlims.patient WHERE id::text = ANY(%s)", (pats,))}
        bad = existing - ok
        if bad:
            return ("patient", sorted(bad)[0])
    return None


def visible_patients(pids, ident, is_reception):
    p = dict(u=sorted(ident["units"]), me=ident["sys_id"] or -1, rec=bool(is_reception), pp=[str(x) for x in pids])
    return {str(r[0]) for r in q(f"SELECT DISTINCT sh.patient_id FROM clinlims.sample_human sh JOIN clinlims.sample s ON s.id=sh.samp_id WHERE sh.patient_id::text = ANY(%(pp)s) AND {VIS_SQL}", p)}

# ───────────── session / decision ─────────────
class Decision:
    def __init__(self, allow=True, status=200, reason="", ident=None, roles=(), filt=None, ctx=None, audit_it=None):
        self.allow, self.status, self.reason, self.ident, self.roles, self.filt, self.ctx = allow, status, reason, ident, roles, filt, ctx or {}
        self.audit_it = (not allow) if audit_it is None else audit_it


def normalize(p):
    if re.search(r"%(2f|5c|00)", p, re.I) or ";" in p or "\\" in p or "\x00" in p:
        return None
    d = urllib.parse.unquote(p)
    if "%" in d:
        return None
    d = re.sub(r"/+", "/", d)
    if any(s in ("..", ".") for s in d.split("/")):
        return None
    return d


class Headers(dict):
    """Case-insensitive header map (RFC 9110 §5.1): keys are stored and looked up lower-cased.
    The public URL path (Cloudflare -> Node front proxy / HTTP/2) delivers all names in lower case, so no lookup may depend on case."""
    def __init__(self, items=()):
        super().__init__()
        self.update(items)

    @staticmethod
    def _k(k): return k.lower() if isinstance(k, str) else k
    def __setitem__(self, k, v): super().__setitem__(self._k(k), v)
    def __getitem__(self, k): return super().__getitem__(self._k(k))
    def __delitem__(self, k): super().__delitem__(self._k(k))
    def __contains__(self, k): return super().__contains__(self._k(k))
    def get(self, k, default=None): return super().get(self._k(k), default)
    def pop(self, k, *a): return super().pop(self._k(k), *a)
    def setdefault(self, k, default=None): return super().setdefault(self._k(k), default)
    def update(self, items=(), **kw):
        for k, v in (items.items() if hasattr(items, "items") else items): self[k] = v
        for k, v in kw.items(): self[k] = v
    def copy(self): return Headers(self)


def hdrs_from(msg):
    """Build Headers from an email.message.Message / list of pairs; repeated Cookie fields are joined (HTTP/2 splits cookies)."""
    h = Headers()
    for k, v in msg.items():
        if k.lower() == "cookie" and "cookie" in h: h["cookie"] = h["cookie"] + "; " + v
        else: h[k] = v
    return h


def get_session(cookie):
    if not cookie:
        return None
    key = hashlib.sha256(cookie.encode()).hexdigest(); now = time.time()
    with _lock:
        hit = _sess_cache.get(key)
        if hit and now - hit[0] < SESSION_TTL:
            return hit[1]
    try:
        # [login-audit:begin cookie-ascii-session]
        cookie = login_audit.ascii_cookie(cookie)
        # [login-audit:end cookie-ascii-session]
        r = oe.get(OE + API + "/session", headers={"Cookie": cookie, "Accept": "application/json"})
        s = r.json() if r.status_code == 200 else None
    except Exception:
        raise RuntimeError("oe_session_unreachable")
    if s is not None and not s.get("authenticated"):
        s = None
    with _lock:
        _sess_cache[key] = (now, s)
        if len(_sess_cache) > 1000: _sess_cache.clear()
    return s


def kill_session(cookie, sess):
    """Best effort: end the OE session with the user's own cookie (OE has no admin-side session registry)."""
    try:
        # [login-audit:begin cookie-ascii-logout]
        cookie = login_audit.ascii_cookie(cookie)
        # [login-audit:end cookie-ascii-logout]
        oe.post(OE + API + "/Logout", headers={"Cookie": cookie, "X-CSRF-Token": (sess or {}).get("csrf", ""), "Content-Type": "application/json"})
    except Exception:
        pass
    with _lock:
        _sess_cache.clear()


def sid_of(cookie):
    m = re.search(r"(?:^|;)\s*JSESSIONID=([^;\s]+)", cookie or "")
    return hashlib.sha256((m.group(1) if m else cookie or "").encode()).hexdigest()


LOGIN_PATH = "/ValidateLogin"


def login_name_from_body(content_type, body_bytes):
    """loginName of a POST /ValidateLogin request (form-urlencoded or JSON; the OE login form field is 'loginName'); '' when absent.  Never logs the body (it carries the password)."""
    try:
        ct = (content_type or "").lower()
        if "json" in ct:
            j = json.loads(body_bytes or b"{}")
            v = j.get("loginName") or j.get("username") or j.get("login") if isinstance(j, dict) else ""
        else:
            qs = urllib.parse.parse_qs((body_bytes or b"").decode("utf-8", "replace"), keep_blank_values=True)
            v = (qs.get("loginName") or qs.get("username") or qs.get("login") or [""])[0]
        return str(v or "").strip()[:128]
    except Exception:
        return ""


def decide_login(method, raw_uri, login):
    """Pre-authentication check for the OE login endpoint: a login name that is suspended (matched ignoring case) is refused with 403 + recovery time BEFORE OE
    validates the password.  Returns a Decision to deny, or None to let OE handle the request.  Lookup failure -> fail-open unless GUARD_FAIL_MODE=closed (guard_client)."""
    if method != "POST" or not login:
        return None
    path = normalize(raw_uri.partition("?")[0])
    if path is None or not path.startswith(API) or path[len(API):] != LOGIN_PATH:
        return None
    locked, left = login_audit.lock_state(login)             # OWC1-03: account lockout (any IP; known and unknown names alike); refused before OE sees the password
    if locked:
        return Decision(False, 403, "login_locked", ident=dict(login=login), roles=set(), ctx=dict(retry_after=left))
    gst = guard_client.check(login.lower())
    if gst and gst.get("suspended"):
        return Decision(False, 403, "guard_suspended", ident=dict(login=login), roles=set(),
                        ctx=dict(until=gst.get("suspended_until"), strike_count=gst.get("strike_count"), remaining=gst.get("remaining_seconds")))
    return None


def decide(method, raw_uri, headers, body=None):
    if not isinstance(headers, Headers): headers = Headers(headers or {})
    path, _, query = raw_uri.partition("?")
    npath = normalize(path)
    if npath is None:
        return Decision(False, 403, "bad_path")
    low = npath.lower()
    if re.search(r"(^|/)fhir($|/|[^a-z0-9])", low) or "/fhir" in low:
        return Decision(False, 403, "fhir_blocked")
    if not npath.startswith(API + "/") and npath != API:
        return Decision(False, 403, "outside_api")
    rel = npath[len(API):] or "/"
    cookie = headers.get("Cookie", "")
    if headers.get("Authorization") and not any(rel.startswith(x) or npath.startswith(x) for x in BASIC_EXCEPTIONS):
        return Decision(False, 403, "http_basic_disabled")
    # [login-audit:begin superseded]
    _sup = login_audit.check_superseded(rel, cookie)
    if _sup is not None:
        return Decision(False, 401, "session_superseded", ident=dict(login=_sup.get("login", "")), roles=set())
    # [login-audit:end superseded]
    sess = get_session(cookie)
    if not sess:
        return Decision(True, 200, "anonymous")              # not logged in: OE's own behaviour
    login = sess.get("loginName") or ""
    ident = identity(login)
    roles = {str(r) for r in (sess.get("roles") or [])}
    if ident is None or ident["disabled"]:
        kill_session(cookie, sess)
        return Decision(False, 403, "account_disabled", ident=ident or dict(login=login), roles=roles)
    if login in DEMO_LOGINS:
        ident = bind_demo(ident)
        roles = {r for r in roles if r != ADMIN_ROLE}
    ident["roles"] = roles
    # AI guardrails: an account suspended for prompt abuse is blocked on EVERY /api request (except Logout); expiry / early lift are handled by the DE api (<=10 s cache)
    gst = guard_client.check(login)
    if gst and gst.get("suspended") and rel != "/Logout":
        if guard_client.KILL_SESSION:
            kill_session(cookie, sess)
        return Decision(False, 403, "guard_suspended", ident=ident, roles=roles,
                        ctx=dict(until=gst.get("suspended_until"), strike_count=gst.get("strike_count"), remaining=gst.get("remaining_seconds")))
    interactive = not any(rel.startswith(b) for b in BACKGROUND)
    sid = sid_of(cookie); now = time.time()
    with _lock:
        last = _last_active.get(sid)
        expired = bool(IDLE_SECONDS and last and now - last > IDLE_SECONDS)
        if not expired and (interactive or last is None):
            _last_active[sid] = now
        if len(_last_active) > 5000:
            for k in [k for k, v in _last_active.items() if now - v > 86400]: _last_active.pop(k, None)
    if expired:
        with _lock: _last_active.pop(sid, None)
        kill_session(cookie, sess)
        return Decision(False, 401, "session_idle_timeout", ident=ident, roles=roles)
    # [mfa:begin gate]
    _mfa = mfa.gate(cookie, login, ident, roles, rel)       # second factor pending / MFA unusable -> refused on EVERY request (only /Logout passes)
    if _mfa is not None:
        return _mfa
    # [mfa:end gate]
    # [login-audit:begin touch]
    login_audit.touch(cookie, login, rel, interactive)
    # [login-audit:end touch]
    is_logout = rel in ("/Logout", "/session")
    is_demo = login in DEMO_LOGINS
    if is_demo and not ALLOW_DEMO and rel != "/Logout":
        return Decision(False, 403, "demo_disabled", ident=ident, roles=roles)
    is_admin = ident["is_admin"] or ADMIN_ROLE in roles
    is_rec = "Reception" in roles and not is_demo      # OWC1-01: the whole-hospital Reception demographics search is not available to the unit-bound DEMO account
    d = Decision(True, 200, "ok", ident=ident, roles=roles)
    rules = REST_RULES if rel.startswith("/rest/") else NONREST_RULES
    sub = rel[len("/rest/"):] if rel.startswith("/rest/") else rel
    hit = next((r for r in rules if r.match(method, sub)), None)
    if is_admin:
        pass
    elif ident["units"]:
        if hit is None:
            return Decision(False, 403, "not_in_allowlist", ident=ident, roles=roles)
        if hit.tier == "admin":
            return Decision(False, 403, "admin_only", ident=ident, roles=roles)
        if hit.roles and not (hit.roles & roles):
            return Decision(False, 403, "role_required", ident=ident, roles=roles)
    elif not (hit and hit.tier == "public"):
        # (a) no lab-unit assignment other than AllLabUnits -> only what login / logout / session need
        return Decision(False, 403, "no_lab_unit", ident=ident, roles=roles)
    # ReportPrint: only report types that filter by lab unit
    if rel in ("/ReportPrint", "/rest/ReportPrint") and not is_admin:
        rep = urllib.parse.parse_qs(query).get("report", [None])[0]
        if rep is None and isinstance(body, dict): rep = body.get("report")
        if rep not in REPORTS:
            return Decision(False, 403, "report_not_scoped", ident=ident, roles=roles, ctx=dict(report=str(rep)[:60]))
    # (f) id-based scope checks (reads and writes)
    is_search = rel in ("/rest/patient-search-results", "/rest/patient-search") and method == "GET"
    if is_search and not is_admin:
        qv = [v for k, vs in urllib.parse.parse_qs(query).items() if k.lower() in ("lastname", "firstname", "stnumber", "subjectnumber", "nationalid", "guid", "labnumber", "dateofbirth", "externalid", "patientid") for v in vs]
        if not any(re.sub(r"[%_*\s]", "", v) for v in qv):       # blank / wildcard-only searches are refused (plan §1.3, option C)
            return Decision(False, 403, "search_too_broad", ident=ident, roles=roles)
    ids = collect_ids(rel, query, body)
    d.ctx["ids"] = ids; d.ctx["rel"] = rel
    if not is_admin and not (is_search and is_rec):
        if any(ids.values()):
            bad = out_of_scope(ids, ident, is_rec, rel, method)
            if bad:
                return Decision(False, 403, "out_of_lab_unit_scope", ident=ident, roles=roles, ctx=dict(resource=bad[0], resource_id_hash=audit.qhash(hkey(), bad[1])))
    # (d) patient search: Reception = whole hospital but capped; others = only patients with a visible sample; always audited
    if is_search:
        d.filt = "search"
        d.ctx.update(scoped=not (is_admin or is_rec), cap=(SEARCH_LIMIT if (is_rec and not is_admin) else None), rel=rel)
        d.audit_it = True
    d.ctx["is_rec"] = is_rec; d.ctx["is_admin"] = is_admin; d.ctx["is_demo"] = is_demo
    return d

# ───────────── audit ─────────────
def mask(v):
    return (v[:1] + "*" * min(len(v) - 1, 5)) if v else ""


def audit_event(d, method, raw_uri, headers, result, reason, rows=None, extra=None, to_jsonl=False):
    # [login-audit:begin audit-skip]
    if reason == "session_superseded" and not login_audit.superseded_audit_due(headers):
        return None
    # [login-audit:end audit-skip]
    if reason == "mfa_required" and not login_audit.superseded_audit_due(headers):     # a pending-MFA tab polls: one DENY row per session per 5 minutes
        return None
    if not isinstance(headers, Headers): headers = Headers(headers or {})
    path, _, query = raw_uri.partition("?")
    ident = d.ident or {}
    qs = urllib.parse.parse_qs(query)
    ev = {"source": "API", "result": result, "reason_code": reason, "method": method, "path": normalize(path) or path[:200],
          "who": {"login_name": ident.get("login"), "user_id": ident.get("sys_id"), "roles": sorted(d.roles or []), "lab_units": sorted(ident.get("units", []))},
          "purpose": ("REGISTRATION" if d.ctx.get("is_rec") else "UNSPECIFIED"),
          "client_ip": (headers.get("X-Forwarded-For") or headers.get("X-Real-IP") or "").split(",")[0].strip(), "peer_ip": headers.get("X-Real-IP", ""),
          "request_id": headers.get("X-Request-Id") or uuid.uuid4().hex[:16]}
    # [login-audit:begin client-ip]
    ev["client_ip"] = login_audit.audit_client_ip(headers) or ev["client_ip"]
    # [login-audit:end client-ip]
    if query:
        ev["query_keys"] = sorted(qs.keys()); ev["query_masked"] = {k: [mask(x) for x in v][:3] for k, v in qs.items()}
        ev["query_hmac"] = audit.qhash(hkey(), "&".join(f"{k}={','.join(v)}" for k, v in sorted(qs.items())))
    if rows is not None:
        ev["rows_returned"] = rows
    ev.update(extra or {}); ev.update({k: v for k, v in d.ctx.items() if k in ("resource", "resource_id_hash", "report")})
    stored = audit.append(AUDIT_FILE, ev)
    if not to_jsonl:                      # DENY / WOULD_DENY / search / error events: mirror to oe_audit (PHI_* events are submitted by phi_access_audit)
        audit_db.submit(db_event(stored, d))
    return stored

# ───────────── M3: signed gateway identity for de-bridge ─────────────
def gw_headers(ident):
    """X-ACL-* response headers of a successful auth_request.  nginx copies them to de-bridge (overwriting anything the client sent);
    de-bridge verifies the HMAC and requires the identity to equal the one OE's own /session returns for the cookie."""
    if not ident or not GW_KEY or ident.get("sys_id") is None:
        return [("X-ACL-User", (ident or {}).get("login", ""))]
    ts, nonce = str(int(time.time())), uuid.uuid4().hex
    uid, login = str(ident["sys_id"]), ident.get("login", "")
    sig = hmac.new(GW_KEY, f"{ts}.{nonce}.{uid}.{login}".encode(), hashlib.sha256).hexdigest()
    return [("X-ACL-User", login), ("X-ACL-Uid", uid), ("X-ACL-Ts", ts), ("X-ACL-Nonce", nonce), ("X-ACL-Sig", sig)]


# ───────────── M4: PHI-read audit (ALLOW events: UI/API record reads, reports) ─────────────
PHI_SKIP = ("/rest/patient-search-results", "/rest/patient-search")        # audited separately (rows, query hash)
PHI_MAX_PATIENTS = 50


def resolve_patients(ids):
    """patient ids behind the ids found in a request (patient ids as given, plus the owners of samples / accessions / items / analyses)."""
    pats = set(_num(ids["pat"]))
    samples = set()
    if ids["acc"]:
        accs = set(ids["acc"])
        for a in list(accs):
            m = re.match(r"^(.*)-\d+$", a)
            if m: accs.add(m.group(1))
        samples |= {str(r[0]) for r in q("SELECT id FROM clinlims.sample WHERE accession_number = ANY(%s)", (sorted(accs),))}
    if ids["smp"]:
        samples |= {str(r[0]) for r in q("SELECT id FROM clinlims.sample WHERE id::text = ANY(%s)", (_num(ids["smp"]),))}
    if ids["item"]:
        samples |= {str(r[0]) for r in q("SELECT samp_id FROM clinlims.sample_item WHERE id::text = ANY(%s)", (_num(ids["item"]),))}
    if ids["ana"]:
        samples |= {str(r[0]) for r in q("SELECT si.samp_id FROM clinlims.analysis a JOIN clinlims.sample_item si ON si.id=a.sampitem_id WHERE a.id::text = ANY(%s)", (_num(ids["ana"]),))}
    if samples:
        pats |= {str(r[0]) for r in q("SELECT DISTINCT patient_id FROM clinlims.sample_human WHERE samp_id::text = ANY(%s)", (sorted(samples),))}
    return sorted(pats, key=lambda x: int(x))


def db_event(ev, d=None, patient_id=None, action=None):
    """Map a gateway event dict to the oe_audit event schema (plan section 3.3)."""
    who = ev.get("who") or {}
    skip = {"who", "source", "result", "reason_code", "purpose", "client_ip", "request_id", "rows_returned", "event_id", "ts", "seq", "prev_hash", "hash"}
    return {"source": ev.get("source", "API"), "action": action or ev.get("action") or ("PATIENT_SEARCH" if ev.get("reason_code") == "patient_search" else
            ("GATEWAY_DENY" if ev.get("result") in ("DENY", "WOULD_DENY") else "GATEWAY")),
            "resource": ev.get("path", "")[:200], "result": ev.get("result"), "reason_code": ev.get("reason_code", ""),
            "user_id": str(who.get("user_id") or ""), "login_name": who.get("login_name") or "", "roles": who.get("roles") or [],
            "lab_unit": ",".join(who.get("lab_units") or []) if not (d and d.ctx.get("is_admin")) else "ALL",
            "patient_id": patient_id, "purpose": ev.get("purpose", "UNSPECIFIED"), "client_ip": ev.get("client_ip", ""),
            "request_id": ev.get("request_id", ""), "rows_returned": ev.get("rows_returned"),
            "sample_ref_hash": ev.get("resource_id_hash") or ev.get("sample_ref_hash"),
            "detail": {k: v for k, v in ev.items() if k not in skip}, "legacy_hash": ev.get("hash")}


def phi_access_audit(d, method, raw_uri, hdrs, ids, rel):
    """Called for every ALLOWED request that touches a patient / accession.  Best effort: audit problems never change the answer."""
    try:
        if rel.startswith(PHI_SKIP) or any(rel.startswith(b) for b in BACKGROUND):
            return
        is_report = rel in ("/ReportPrint", "/rest/ReportPrint")
        if not (any(ids.values()) or is_report):
            return
        pats = resolve_patients(ids) if any(ids.values()) else []
        ident = d.ident or {}
        accs = sorted(ids["acc"])[:10]
        ref = audit.qhash(hkey(), ",".join(accs)) if accs else None
        purpose = "REPORTING" if is_report else ("REGISTRATION" if d.ctx.get("is_rec") else
                  ("VALIDATION" if "alidation" in rel else ("RESULT_ENTRY" if ("esult" in rel or "Logbook" in rel) else "UNSPECIFIED")))
        referer = bool(hdrs.get("Referer") or hdrs.get("Origin"))
        extra = {"source": "REPORT" if is_report else ("UI" if referer else "API"), "action": "REPORT_PRINT" if is_report else "PHI_READ" if method in ("GET", "HEAD") else "PHI_WRITE",
                 "purpose": purpose, "patients_n": len(pats)}
        if is_report:
            qs = urllib.parse.parse_qs(raw_uri.partition("?")[2]); extra["report"] = (qs.get("report") or [None])[0]
        # JSONL (fallback chain): pseudonymous only (hashes, counts)
        ev = audit_event(d, method, raw_uri, hdrs, "ALLOW", "phi_access", rows=len(pats), extra=dict(extra, sample_ref_hash=ref, patient_hash=[audit.qhash(hkey(), p) for p in pats[:PHI_MAX_PATIENTS]]), to_jsonl=True)
        if ev is None:
            return
        base = dict(ev); base.pop("patient_hash", None)
        if pats:
            for pid in pats[:PHI_MAX_PATIENTS]:
                audit_db.submit(db_event(base, d, patient_id=int(pid)))
        else:
            audit_db.submit(db_event(base, d))
    except Exception as e:      # noqa: BLE001
        print("phi audit failed:", type(e).__name__, file=sys.stderr)


# ───────────── search post-processing ─────────────
def post_filter_search(d, qs, resp_json, ident):
    rel = d.ctx["rel"]
    items = resp_json["patientSearchResults"] if rel.endswith("-results") else resp_json
    before = len(items)
    def pid(it):
        for k, v in it.items():
            if k.lower() in ("patientid", "patientpk", "id"): return str(int(v)) if isinstance(v, (int, float)) else str(v)
        return None
    if d.ctx.get("scoped"):
        vis = visible_patients([x for x in (pid(i) for i in items) if x and x.isdigit()], ident, False)
        items = [i for i in items if pid(i) in vis]
    cap = d.ctx.get("cap")
    truncated = False
    if cap is not None and len(items) > cap:
        items = items[:cap]; truncated = True
    if rel.endswith("-results"):
        resp_json["patientSearchResults"] = items
        resp_json["paging"] = {"totalPages": "1", "currentPage": "1", "searchTermToPage": []}   # no further pages: the cap must not be bypassable via ?page=
        return resp_json, len(items), before, truncated
    return items, len(items), before, truncated

# ───────────── HTTP ─────────────
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-authorization", "proxy-authenticate", "host", "content-length"}


def parse_content_length(headers):
    """T33-SAST-02: Content-Length of a guard-proxy request as int; None when it is not a plain non-negative decimal (negative -> rfile.read(-n) blocked until the
    60 s socket timeout, non-numeric -> uncaught ValueError, connection dropped without an answer).  Transfer-Encoding is refused too: this server does not de-chunk,
    so the chunk bytes would be parsed as the NEXT request on a keep-alive connection (request smuggling behind a proxy that forwards chunked bodies)."""
    if headers.get("Transfer-Encoding"):
        return None
    get_all = getattr(headers, "get_all", None)
    values = [str(v).strip() for v in (get_all("Content-Length") or [])] if get_all else []
    if len(set(values)) > 1:                 # T33-BR5-1-07: several Content-Length headers with different values (RFC 9112 6.3) must not be resolved by "first one wins"
        return None
    raw = (values[0] if values else (headers.get("Content-Length") or "0")).strip()
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 12:
        return None
    return int(raw)


class Quiet(ThreadingHTTPServer):
    def handle_error(self, request, client_address):   # client resets (nginx closing) are normal
        pass


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, fmt, *a): pass

    # [login-audit:begin too-many-headers]
    def send_error(self, code, message=None, explain=None):
        if code == 431 and login_audit.too_many_headers(self):
            return
        return super().send_error(code, message, explain)
    # [login-audit:end too-many-headers]
    def _send(self, status, body=b"", headers=(), ctype="application/json"):
        self.send_response(status)
        sent_ct = False
        for k, v in headers:
            if k.lower() in HOP or k.lower() == "content-encoding": continue
            self.send_header(k, v); sent_ct = sent_ct or k.lower() == "content-type"
        if not sent_ct: self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        if self.command != "HEAD": self.wfile.write(body)

    def _deny(self, d, method, uri, hdrs, proxy):
        mode_report = MODE == "report"
        try:
            audit_event(d, method, uri, hdrs, "WOULD_DENY" if mode_report else "DENY", d.reason)
        except Exception as e:
            print("audit failure", e, file=sys.stderr)
        if mode_report:
            return None
        extra = {}
        hdrs_out = [("X-ACL-Reason", d.reason)]
        if d.reason == "guard_suspended":     # the user is told WHY and WHEN access returns (nginx copies X-ACL-Until / X-ACL-Detail into its own JSON body)
            until = str(d.ctx.get("until") or ""); n = d.ctx.get("strike_count")
            extra = {"suspended_until": until, "strike_count": n, "message": f"Account suspended for prompt abuse (strike {n}); access returns at {until}."}
            hdrs_out += [("X-ACL-Until", until), ("X-ACL-Detail", extra["message"])]
        # [login-audit:begin deny-body]
        extra.update(login_audit.superseded_fields(d))
        # [login-audit:end deny-body]
        extra.update(mfa.deny_fields(d))
        if d.reason == "login_locked":
            extra.update(login_audit.lock_fields(d))
            hdrs_out.append(("Retry-After", str(d.ctx.get("retry_after") or 60)))
        body = json.dumps({"error": "forbidden" if d.status == 403 else "unauthorized", "reason": d.reason, "message": "Access denied by the access gateway.", **extra}).encode()
        return self._send(d.status, body, hdrs_out)

    def _handle(self):
        method = self.command
        if self.path.startswith("/_acl/health"):
            try: q("SELECT 1"); return self._send(200, b'{"ok":true}')
            except Exception: return self._send(503, b'{"ok":false}')
        if self.path.startswith("/_acl/lockout/"):                     # OWC1-03: machine endpoint (token) for the DE admin API / scripts/unlock_login.sh; never reachable through nginx
            n = parse_content_length(self.headers)
            raw = self.rfile.read(n) if n and n <= 4096 else b""
            try: jb = json.loads(raw) if raw else None
            except ValueError: jb = None
            st, doc = login_audit.admin_api(method, self.path.split("?")[0], self.headers.get("X-Guard-Token", ""), jb)
            return self._send(st, json.dumps(doc).encode())
        if self.path.startswith("/_acl/mfa/"):                         # machine endpoint (token): admin reset of a user's second factor; never reachable through nginx
            n = parse_content_length(self.headers)
            raw = self.rfile.read(n) if n and n <= 4096 else b""
            try: jb = json.loads(raw) if raw else None
            except ValueError: jb = None
            st, doc = mfa.admin_api(method, self.path.split("?")[0], self.headers.get("X-Guard-Token", ""), jb)
            return self._send(st, json.dumps(doc).encode())
        if self.path.split("?")[0].rstrip("/") == mfa.BASE or self.path.startswith(mfa.BASE + "/"):     # MFA pages (nginx location ^~ /api/OpenELIS-Global/gw-mfa)
            n = parse_content_length(self.headers)
            if n is None or n > 8192:
                self.close_connection = True
                return self._send(400, b'{"error":"bad_request"}')
            raw = self.rfile.read(n) if n else b""
            st, hd, out = mfa.handle(method, self.path, hdrs_from(self.headers), raw, self.client_address)
            return self._send(st, out, hd)
        # [superseded-ui:begin route]
        _sp = self.path.split("?")[0].rstrip("/")
        if _sp == login_audit.SESSION_BASE or _sp.startswith(login_audit.SESSION_BASE + "/"):     # nginx location ^~ /api/OpenELIS-Global/gw-session
            n = parse_content_length(self.headers)
            if n is None or n > 1024:
                self.close_connection = True
                return self._send(400, b'{"error":"bad_request"}')
            if n: self.rfile.read(n)
            st, hd, out = login_audit.session_info(method, self.path, hdrs_from(self.headers))
            return self._send(st, out, hd)
        # [superseded-ui:end route]
        auth_mode = self.path.startswith("/_acl/auth")
        raw_uri = self.headers.get("X-Original-URI") if auth_mode else self.path
        method = (self.headers.get("X-Original-Method") or method) if auth_mode else method
        hdrs = hdrs_from(self.headers)
        body_bytes, body_json = b"", None
        if not auth_mode:
            n = parse_content_length(self.headers)
            if n is None:
                self.close_connection = True
                return self._send(400, b'{"error":"bad_request"}')
            if n > MAX_BODY:
                self.close_connection = True       # the unread body must not be parsed as the next request on this keep-alive connection
                return self._send(413, b'{"error":"too_large"}')
            body_bytes = self.rfile.read(n) if n else b""
            if body_bytes and "json" in (self.headers.get("Content-Type") or "").lower():
                try: body_json = json.loads(body_bytes)
                except ValueError: body_json = None
        try:
            d = decide_login(method, raw_uri or "", login_name_from_body(self.headers.get("Content-Type"), body_bytes)) if not auth_mode and method == "POST" else None
            if d is None:
                d = decide(method, raw_uri or "", hdrs, body_json)
        except Exception as e:   # fail closed
            print("decide error:", type(e).__name__, str(e)[:200], file=sys.stderr)
            return self._send(503, b'{"error":"gateway_unavailable"}', [("X-ACL-Reason", "gateway_error")])
        # [login-audit:begin handle]
        self._la = login_audit.begin(method, raw_uri or "", hdrs, login_name_from_body(self.headers.get("Content-Type"), body_bytes), self.client_address) if (not auth_mode and method == "POST") else None
        if self._la is not None and not d.allow:
            login_audit.record_denied(self._la, d)
            self._la = None
        # [login-audit:end handle]
        if not d.allow:
            r = self._deny(d, method, raw_uri, hdrs, not auth_mode)
            if r is not None or MODE != "report":
                return
        if d.allow and d.ident and d.filt is None and d.reason == "ok":
            phi_access_audit(d, method, raw_uri, hdrs, d.ctx.get("ids") or {"acc": set(), "pat": set(), "smp": set(), "ana": set(), "item": set()}, d.ctx.get("rel", ""))
        if auth_mode:
            return self._send(200, b"", gw_headers(d.ident))
        return self._proxy(d, method, raw_uri, hdrs, body_bytes)

    def _proxy(self, d, method, uri, hdrs, body):
        # [login-audit:begin fwd-headers]
        hdrs = login_audit.forward_safe(hdrs)
        # [login-audit:end fwd-headers]
        fwd = Headers((k, v) for k, v in hdrs.items() if k not in HOP and k != "accept-encoding")
        fwd["Accept-Encoding"] = "identity"
        try:
            r = oe.request(method, OE + uri, headers=fwd, content=body)
        except Exception:
            return self._send(502, b'{"error":"upstream_unreachable"}')
        content, rh = r.content, r.headers.multi_items()
        # [login-audit:begin proxy]
        if getattr(self, "_la", None) is not None:
            login_audit.after_login(self._la, r.status_code, rh)
        # [login-audit:end proxy]
        if d.filt == "search" and r.status_code == 200:
            qs = urllib.parse.parse_qs(uri.partition("?")[2])
            try:
                if d.ctx["rel"].endswith("-results") and qs.get("page", ["1"])[0] not in ("", "1"):
                    j, rows, before, trunc = ({"paging": {"totalPages": "1", "currentPage": "1", "searchTermToPage": []}, "patientSearchResults": []}, 0, 0, False)
                else:
                    j, rows, before, trunc = post_filter_search(d, qs, r.json(), d.ident)
                content = json.dumps(j, ensure_ascii=False).encode(); rh = [(k, v) for k, v in rh if k.lower() != "content-type"] + [("Content-Type", "application/json")]
                audit_event(d, method, uri, hdrs, "ALLOW", "patient_search", rows=rows, extra={"rows_before_filter": before, "truncated": trunc, "limit": d.ctx.get("cap"), "scoped": bool(d.ctx.get("scoped"))})
            except Exception as e:
                print("search filter error", type(e).__name__, file=sys.stderr)
                audit_event(d, method, uri, hdrs, "ERROR", "search_filter_failed")
                return self._send(502, b'{"error":"filter_failed"}')    # fail closed: never return unfiltered data
        elif d.filt == "search":
            audit_event(d, method, uri, hdrs, "ALLOW", f"patient_search_upstream_{r.status_code}", rows=0)
        self._send(r.status_code, content, rh)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _handle


def main():
    if not DB_URL: sys.exit("ACL_DB_URL missing")
    os.makedirs(os.path.dirname(AUDIT_FILE), exist_ok=True)
    audit_db.start()
    # [login-audit:begin start]
    login_audit.start()
    # [login-audit:end start]
    mfa.start()
    srv = Quiet(("0.0.0.0", int(E("ACL_PORT", "8080"))), H); srv.daemon_threads = True
    print(f"access-gateway up audit_db={audit_db.enabled()} gw_identity={'on' if GW_KEY else 'off'} mode={MODE} demo_allowed={ALLOW_DEMO} demo_logins={sorted(DEMO_LOGINS)} demo_unit={DEMO_UNIT or "(none)"} idle={IDLE_SECONDS}s limit={SEARCH_LIMIT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
