"""Guardrails suspension lookup for the access gateway (new file; app.py only calls guard_client.check()).

Asks the Digital Employee api (GET <GUARD_STATUS_URL>?login=..., header X-Guard-Token) whether an account is suspended.  Results are cached for at most
GUARD_CACHE_SECONDS (<= 10 s, so an admin's early lift or a new suspension takes effect within 10 s).  Expiry is a pure time comparison done by the DE api.
Failure mode (GUARD_FAIL_MODE): "open" (default: DE down must not take OpenELIS down; the failure is logged) or "closed" (503 for everybody).
"""
import http.cookiejar, json, os, sys, threading, time

import httpx

E = os.environ.get
URL = E("GUARD_STATUS_URL", "")
TOKEN = E("GUARD_STATUS_TOKEN", "") or (open(E("GUARD_STATUS_TOKEN_FILE")).read().strip() if E("GUARD_STATUS_TOKEN_FILE") and os.path.exists(E("GUARD_STATUS_TOKEN_FILE")) else "")
TTL = max(0, min(10, int(E("GUARD_CACHE_SECONDS", "5"))))
FAIL_MODE = E("GUARD_FAIL_MODE", "open")
KILL_SESSION = E("GUARD_KILL_SESSION", "true").lower() == "true"


class _NoCookies(http.cookiejar.CookiePolicy):      # defensive: a shared client must never carry cookies between callers (see app.NoCookies)
    netscape, rfc2965, hide_cookie2 = True, False, False
    def set_ok(self, cookie, request): return False
    def return_ok(self, cookie, request): return False
    def domain_return_ok(self, domain, request): return False
    def path_return_ok(self, path, request): return False


_http = httpx.Client(timeout=httpx.Timeout(2.0, connect=1.0))
_http.cookies.jar.set_policy(_NoCookies())
_cache, _lock = {}, threading.Lock()
_last_err = [0.0]


def enabled():
    return bool(URL and TOKEN)


def _fetch(login):
    r = _http.get(URL, params={"login": login}, headers={"X-Guard-Token": TOKEN})
    if r.status_code != 200:
        raise RuntimeError(f"guard status http {r.status_code}")
    return r.json()


def check(login, now=None):
    """Return the status dict (suspended: bool, suspended_until, strike_count, ...) or None when disabled / unknown.  Raises RuntimeError only in fail-closed mode."""
    if not enabled() or not login:
        return None
    if "\x00" in login:                         # T33-B2-07: no real account name contains U+0000 (ValidateLogin answers 401); do not send it to DE (the status endpoint answers 422) or log a lookup failure
        return None
    now = time.time() if now is None else now
    with _lock:
        hit = _cache.get(login)
        if hit and now - hit[0] < TTL:
            return hit[1]
    try:
        st = _fetch(login)
    except Exception as e:                       # noqa: BLE001
        if now - _last_err[0] > 60:
            _last_err[0] = now
            print("guard status lookup failed:", type(e).__name__, "mode=" + FAIL_MODE, file=sys.stderr, flush=True)
        if FAIL_MODE == "closed":
            raise RuntimeError("guard_unavailable")
        return None
    with _lock:
        _cache[login] = (now, st)
        if len(_cache) > 2000:
            _cache.clear()
    return st


def clear_cache():
    with _lock:
        _cache.clear()
