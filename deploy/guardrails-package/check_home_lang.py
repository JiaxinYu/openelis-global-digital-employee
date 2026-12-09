#!/usr/bin/env python3
"""check_home_lang.py - live check that a NON-admin account can GET /Home?lang=... through the public edge (guardrails v1.6.1).  stdlib only, python 3.8+ (macOS python3.9 ok).

Background: a guardrails package once overwrote the access-gateway allowlist and removed `GET /Home all`, so non-admin users got 403 not_in_allowlist on the zh-TW locale switch.
This tool logs in with the synthetic test account (default acl_guard_t1, password read from the credentials file `login=password` lines, NEVER printed), then GETs
<base>/api/OpenELIS-Global/Home?lang=zh-TW and ?lang=en WITHOUT following redirects.  PASS = the response is not 403 / not reason `not_in_allowlist` (200 expected; 3xx also passes).
Exit codes: 0 PASS | 1 FAIL (Home blocked)  | 2 SKIP (cannot judge: credentials/account missing, login failed, network/5xx - the caller falls back to an offline check) | 3 usage error.
Login mirrors verify_public_m3m4.py: POST /ValidateLogin?apiCall=true (form), GET /session for the csrf token, browser User-Agent, header names compared case-insensitively.
usage: check_home_lang.py --base URL --creds FILE [--login acl_guard_t1] [--insecure]"""
import argparse
import http.cookiejar
import json
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "/api/OpenELIS-Global"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Client:
    def __init__(self, base, insecure):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.jar), NoRedirect()]
        if insecure:                                     # the box edge is a self-signed 127.0.0.1 listener (curl -k in apply.sh)
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self.op = urllib.request.build_opener(*handlers)
        self.csrf = None

    def req(self, method, path, data=None):
        h = {"User-Agent": UA, "Accept": "application/json, text/html;q=0.8"}
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        if method != "GET" and self.csrf:
            h["X-CSRF-Token"] = self.csrf
        try:
            r = self.op.open(urllib.request.Request(self.base + path, data=body, headers=h, method=method), timeout=30)
            code, hd, raw = r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            code, hd, raw = e.code, e.headers, e.read()
        except Exception as e:                           # noqa: BLE001
            return 0, {}, str(e).encode()
        return code, {k.lower(): v for k, v in hd.items()}, raw       # header names lower-cased (the public path may re-case them)

    def login(self, user, pw):
        c, _, _ = self.req("POST", API + "/ValidateLogin?apiCall=true", data={"loginName": user, "password": pw})
        if c != 200:
            return False, c
        c, _, b = self.req("GET", API + "/session")
        try:
            j = json.loads(b.decode())
        except Exception:                                # noqa: BLE001
            return False, c
        if j.get("authenticated"):
            self.csrf = j.get("csrf")
            return True, 200
        return False, c


def read_password(path, login):
    try:
        for ln in open(path, encoding="utf-8"):
            k, _, v = ln.rstrip("\n").partition("=")
            if k.strip() == login and v:
                return v
    except OSError:
        pass
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--creds", required=True)
    ap.add_argument("--login", default="acl_guard_t1")
    ap.add_argument("--insecure", action="store_true", help="do not verify the TLS certificate (self-signed box edge)")
    a = ap.parse_args(argv)
    pw = read_password(a.creds, a.login)
    if not pw:
        print("SKIP no credential line for %s in the credentials file" % a.login)
        return 2
    cl = Client(a.base, a.insecure)
    ok, info = cl.login(a.login, pw)
    if not ok:
        print("SKIP login of %s failed (http=%s) - cannot judge" % (a.login, info))
        return 2
    bad = 0
    for lang in ("zh-TW", "en"):
        c, h, b = cl.req("GET", API + "/Home?lang=" + lang)
        reason = h.get("x-acl-reason", "")
        if c == 0 or c >= 500:                           # network error / upstream trouble is not an allowlist verdict
            print("SKIP /Home?lang=%s http=%s - cannot judge" % (lang, c))
            return 2
        blocked = c == 403 or reason == "not_in_allowlist" or b"not_in_allowlist" in b[:2000]
        print("%s /Home?lang=%s http=%s reason=%s" % ("FAIL" if blocked else "PASS", lang, c, reason or "-"))
        bad += int(blocked)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
