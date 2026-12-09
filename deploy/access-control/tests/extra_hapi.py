#!/usr/bin/env python3
"""(4) standalone HAPI (fhir.openelis.org) reachability/authz from the DE network: probe ports, then read + create/delete ONE synthetic Patient.  -> artifacts/extra_hapi_<ver>.json"""
import json, subprocess, sys, os
VER = sys.argv[1] if len(sys.argv) > 1 else "v1"; OUT = f"/workspace/trial-site-macmini/isolation/m1m2/artifacts/extra_hapi_{VER}.json"
code = r'''
import json, socket, httpx
out = {"tcp": {}}
for port in (8080, 8443, 80, 443):
    s = socket.socket(); s.settimeout(3)
    try: s.connect(("fhir.openelis.org", port)); out["tcp"][port] = "open"
    except Exception as e: out["tcp"][port] = type(e).__name__
    finally: s.close()
for base in ("http://fhir.openelis.org:8080/fhir", "https://fhir.openelis.org:8443/fhir"):
    if not any(v == "open" for k, v in out["tcp"].items() if str(k) in base): continue
    try:
        c = httpx.Client(verify=False, timeout=20); h = {"Accept": "application/fhir+json"}
        r = c.get(base + "/metadata", headers=h); out[base + " GET /metadata (no credentials)"] = r.status_code
        r = c.get(base + "/Patient?_count=1", headers=h); out[base + " GET /Patient?_count=1 (no credentials)"] = {"status": r.status_code, "entries": len(r.json().get("entry", [])) if r.status_code == 200 else None}
        r = c.post(base + "/Patient", json={"resourceType": "Patient", "name": [{"family": "ACL-SYNTHETIC-DELETE-ME"}]}, headers={"Content-Type": "application/fhir+json"}); out[base + " POST synthetic Patient (no credentials)"] = r.status_code
        if r.status_code in (200, 201): out[base + " DELETE it (no credentials)"] = c.delete(base + "/Patient/" + str(r.json().get("id"))).status_code
    except Exception as e: out[base] = type(e).__name__ + ": " + str(e)[:100]
print(json.dumps(out))
'''
r = subprocess.run(["sudo", "docker", "exec", "-i", "oe-full-de-bridge-1", "python", "-c", code], capture_output=True, text=True, timeout=120)
res = {"probe": json.loads(r.stdout.strip().split("\n")[-1]) if r.returncode == 0 else r.stderr[-300:],
       "hapi_container_listening": subprocess.run(["sudo", "docker", "logs", "--tail", "400", "oe-full-fhir.openelis.org-1"], capture_output=True, text=True).stdout.count("Server startup in")}
lg = subprocess.run(["sudo", "docker", "logs", "--tail", "400", "oe-full-fhir.openelis.org-1"], capture_output=True, text=True); res["fhir_container_log_hints"] = [l[:200] for l in (lg.stdout + lg.stderr).splitlines() if any(k in l for k in ("Starting ProtocolHandler", "startup in", "Connector", "port"))][-4:]
if os.path.exists(OUT): sys.exit("exists")
json.dump(res, open(OUT, "w"), indent=1, ensure_ascii=False); print(json.dumps(res, indent=1, ensure_ascii=False)[:2500])
