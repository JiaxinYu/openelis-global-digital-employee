"""Tiny OE client for tests (requests; session cookie jar; never prints credentials)."""
import os, requests, urllib3
urllib3.disable_warnings()
BASE = os.environ.get("OE_BASE", "https://127.0.0.1:18443").rstrip("/")
CREDS = os.environ.get("ACL_CREDS", "/workspace/trial-site-macmini/isolation/m1m2/test_accounts.creds")
API = "/api/OpenELIS-Global"


def creds():
    d = {}
    for ln in open(CREDS):
        if "=" in ln:
            k, v = ln.rstrip("\n").split("=", 1); d[k] = v
    return d


class Client:
    def __init__(self, login=None, base=BASE):
        self.base = base; self.s = requests.Session(); self.s.verify = False; self.login_name = login
        self.csrf = None; self.session = None
        if login:
            self.login(login)

    def login(self, login, password=None):
        password = password or creds()[login]
        r = self.s.post(self.base + API + "/ValidateLogin?apiCall=true", data={"loginName": login, "password": password},
                        headers={"Content-Type": "application/x-www-form-urlencoded"}, allow_redirects=False)
        self.login_status = r.status_code
        if r.status_code == 200:
            self.refresh_session()
        return r.status_code

    def refresh_session(self):
        r = self.s.get(self.base + API + "/session", headers={"Accept": "application/json"})
        try:
            self.session = r.json()
        except Exception:
            self.session = None
        if self.session:
            self.csrf = self.session.get("csrf")
        return r.status_code, self.session

    def req(self, method, path, **kw):
        h = kw.pop("headers", {}) or {}
        if method.upper() not in ("GET", "HEAD") and self.csrf:
            h.setdefault("X-CSRF-Token", self.csrf)
        h.setdefault("Accept", "application/json")
        url = path if path.startswith("http") else self.base + path
        return self.s.request(method, url, headers=h, allow_redirects=False, **kw)

    def get(self, path, **kw): return self.req("GET", path, **kw)
    def post(self, path, **kw): return self.req("POST", path, **kw)
    def put(self, path, **kw): return self.req("PUT", path, **kw)
