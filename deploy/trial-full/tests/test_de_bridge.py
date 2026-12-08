"""de_bridge.py 的行為測試（stub OE session 與 stub digital-employee-api；不需要 docker/DB）。
執行：python deploy/trial-full/tests/test_de_bridge.py（需要 httpx，例如 tests/digital-employee/.venv）
"""
import json, os, subprocess, sys, threading, time, urllib.request, base64
from http.server import BaseHTTPRequestHandler, HTTPServer
SESS = {"authenticated": True, "userId": "9", "loginName": "t", "roles": ["Results"], "csrf": "tok-abc", "userLabRolesMap": {}}
class OE(BaseHTTPRequestHandler):
    def do_GET(self):
        ok = "sid=1" in (self.headers.get("Cookie") or "")
        b = json.dumps(SESS if ok else {"authenticated": False}).encode()
        self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    log_message = lambda *a: None
seen=[]
class API(BaseHTTPRequestHandler):
    def _h(self):
        seen.append((self.command, self.path, bool(self.headers.get("X-OE-Agent-Signature") or self.headers.get("X-OE-Agent-Context"))))
        b=b'{"ok":true}'; self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    do_GET=do_POST=_h
    log_message = lambda *a: None
for port,H in ((18701,OE),(18702,API)):
    s=HTTPServer(("127.0.0.1",port),H); threading.Thread(target=s.serve_forever,daemon=True).start()
env=dict(os.environ, BRIDGE_SHARED_SECRET="test-secret-only", OE_SESSION_URL="http://127.0.0.1:18701/s", DE_API_URL="http://127.0.0.1:18702")
p=subprocess.Popen([sys.executable,os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "de_bridge.py")],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
time.sleep(2)
def call(method,path,cookie="sid=1",csrf=None,body=None):
    h={}
    if cookie: h["Cookie"]=cookie
    if csrf: h["X-CSRF-Token"]=csrf
    if body is not None: h["Content-Type"]="application/json"
    r=urllib.request.Request("http://127.0.0.1:8099"+path,method=method,headers=h,data=body)
    try:
        with urllib.request.urlopen(r,timeout=10) as x: return x.status
    except urllib.error.HTTPError as e: return e.code
P="/api/OpenELIS-Global/rest/digital-employee"
res={
 "GET no cookie -> 401": call("GET",P+"/context",cookie=None)==401,
 "GET bad session -> 401": call("GET",P+"/context",cookie="sid=0")==401,
 "GET ok -> 200": call("GET",P+"/context")==200,
 "POST no csrf -> 403": call("POST",P+"/chat",body=b"{}")==403,
 "POST wrong csrf -> 403": call("POST",P+"/chat",csrf="nope",body=b"{}")==403,
 "POST right csrf -> 200": call("POST",P+"/chat",csrf="tok-abc",body=b"{}")==200,
 "POST masked csrf -> 200": None,
 "path traversal -> 404": call("GET",P+"/../admin")==404,
 "pct-encoded -> 404": call("GET",P+"/%2e%2e/admin")==404,
 "unknown prefix -> 404": call("GET","/api/other")==404,
}
tok=b"tok-abc"; mask=bytes(range(1,len(tok)+1)); masked=base64.urlsafe_b64encode(mask+bytes(a^b for a,b in zip(tok,mask))).decode().rstrip("=")
res["POST masked csrf -> 200"]=call("POST",P+"/chat",csrf=masked,body=b"{}")==200
SESS.pop("csrf"); res["POST when session has no csrf -> 403 (fail-closed)"]=call("POST",P+"/chat",csrf="anything",body=b"{}")==403
p.terminate()
for k,v in res.items(): print("PASS" if v else "FAIL",k)
print("api saw:",[(m,pa) for m,pa,_ in seen])
sys.exit(0 if all(res.values()) else 1)
