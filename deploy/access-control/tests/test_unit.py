"""Offline unit tests (no DB / OE needed):  python3 -m unittest -v test_unit"""
import importlib, json, os, sys, tempfile, types, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sidecar"))
for m in ("httpx", "psycopg"):          # allow running on a host without the sidecar's dependencies
    try: importlib.import_module(m)
    except ImportError:
        stub = types.ModuleType(m); stub.Client = lambda *a, **k: None; stub.OperationalError = Exception; sys.modules[m] = stub
os.environ.setdefault("ACL_AUDIT_FILE", tempfile.mkdtemp() + "/a.jsonl")
import app, audit


class T(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(app.normalize("/api//OpenELIS-Global/rest/menu"), "/api/OpenELIS-Global/rest/menu")
        for bad in ("/api/x/../fhir", "/api/x/%2e%2e/y" , "/api/a%2fb", "/api/a;jsessionid=1", "/api/a%252e", "/api/a\\b", "/api/./x"):
            self.assertIsNone(app.normalize(bad), bad)

    def test_rules(self):
        def hit(m, p): return next((r for r in app.REST_RULES if r.match(m, p)), None)
        self.assertEqual(hit("GET", "menu").tier, "all")
        self.assertEqual(hit("GET", "accession-results").roles, {"Results", "Validation", "Reports"})
        self.assertIsNone(hit("GET", "dashboards/management/summary"))      # not allow-listed => denied for non-admin
        self.assertIsNone(hit("GET", "coldstorage/devices"))
        self.assertIsNone(hit("DELETE", "menu"))                            # method matters
        self.assertIsNone(hit("GET", "menuX"))                              # no prefix leakage
        self.assertIsNotNone(hit("GET", "displayList/ANALYZER_LIST"))
        self.assertIsNone(hit("GET", "MENU"))                               # case-sensitive

    def test_logbook_results_role_t33mu04(self):
        # Reports-only role must be refused by the gateway (403 role_required), not passed on to OE's native 401
        r = next(r for r in app.REST_RULES if r.match("GET", "LogbookResults"))
        self.assertEqual(r.roles, {"Results"})
        self.assertTrue(r.match("POST", "LogbookResults"))
        self.assertEqual(next(r for r in app.REST_RULES if r.match("GET", "accession-results")).roles, {"Results", "Validation", "Reports"})   # unchanged

    def test_reports(self):
        self.assertIn("patientCILNSP_vreduit", app.REPORTS); self.assertNotIn("statisticsReport", app.REPORTS)

    def test_collect_ids(self):
        ids = app.collect_ids("/rest/results-entry/analysis/42/result", "labNumber=X-1&patientID=7&sampleId=9", {"testResult": [{"analysisId": 5, "accessionNumber": "A-2"}]})
        self.assertEqual(ids["ana"], {"42", "5"}); self.assertEqual(ids["acc"], {"X-1", "A-2"}); self.assertEqual(ids["pat"], {"7"}); self.assertEqual(ids["smp"], {"9"})
        self.assertEqual(app.collect_ids("/rest/GenericSampleOrder/ACL-1", "", None)["acc"], {"ACL-1"})

    def test_mask(self):
        self.assertEqual(app.mask("Smith"), "S****"); self.assertEqual(app.mask(""), "")

    def test_audit_chain(self):
        f = tempfile.mkdtemp() + "/c.jsonl"
        for i in range(5): audit.append(f, {"i": i, "result": "DENY"})
        self.assertTrue(audit.verify(f)[0])
        lines = open(f).read().split("\n"); lines[2] = lines[2].replace('"i":2', '"i":9'); open(f, "w").write("\n".join(lines))
        ok, n, msg = audit.verify(f); self.assertFalse(ok); self.assertIn("seq=3", msg)

    def test_decide_basic_and_fhir_need_no_db(self):
        d = app.decide("GET", "/api/OpenELIS-Global/rest/menu", {"Authorization": "Basic eDp4"})
        self.assertFalse(d.allow); self.assertEqual(d.reason, "http_basic_disabled")
        for p in ("/api/OpenELIS-Global/fhir/Patient", "/api/OpenELIS-Global/rest/fhir/Questionnaire/x", "/api/OpenELIS-Global/FHIR/Patient", "/api/OpenELIS-Global/fhirx"):
            d = app.decide("GET", p, {}); self.assertEqual((d.allow, d.reason), (False, "fhir_blocked"), p)

    def test_headers_case_insensitive(self):
        H = app.Headers({"Cookie": "a=1", "X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(H.get("cookie"), "a=1"); self.assertEqual(H["COOKIE"], "a=1"); self.assertIn("x-forwarded-for", H)
        H.update({"Authorization": "x"}); self.assertEqual(H.pop("AUTHORIZATION"), "x"); self.assertNotIn("authorization", H)
        self.assertEqual(sorted(H.keys()), ["cookie", "x-forwarded-for"]); self.assertEqual(H.copy().get("COOKIE"), "a=1")
        import email.message
        m = email.message.Message(); m["Cookie"] = "a=1"; m["cookie"] = "b=2"; m["X-Original-URI"] = "/x"
        h = app.hdrs_from(m); self.assertEqual(h["Cookie"], "a=1; b=2"); self.assertEqual(h.get("x-original-uri"), "/x")

    def test_decide_header_case_variants(self):
        uri = "/api/OpenELIS-Global/rest/menu"
        for name in ("Authorization", "authorization", "AUTHORIZATION", "aUtHoRiZaTiOn"):
            d = app.decide("GET", uri, {name: "Basic eDp4"})
            self.assertEqual((d.allow, d.status, d.reason), (False, 403, "http_basic_disabled"), name)
        # cookie lookup is case-insensitive: the session lookup must receive the cookie whatever the header spelling
        seen = []
        orig = app.get_session
        app.get_session = lambda c: (seen.append(c), None)[1]
        try:
            for name in ("Cookie", "cookie", "COOKIE"):
                d = app.decide("GET", uri, {name: "JSESSIONID=abc"}); self.assertEqual(d.reason, "anonymous")
        finally: app.get_session = orig
        self.assertEqual(seen, ["JSESSIONID=abc"] * 3)

    def test_audit_client_ip_header_case(self):
        written = []; orig = audit.append
        audit.append = lambda f, ev: written.append(ev)
        try:
            for name in ("X-Forwarded-For", "x-forwarded-for", "X-FORWARDED-FOR"):
                app.audit_event(app.Decision(False, 403, "x"), "GET", "/api/OpenELIS-Global/rest/menu", {name: "203.0.113.5, 10.0.0.1", "x-real-ip": "10.0.0.2"}, "DENY", "x")
        finally: audit.append = orig
        self.assertEqual({e["client_ip"] for e in written}, {"203.0.113.5"}); self.assertEqual({e["peer_ip"] for e in written}, {"10.0.0.2"})


if __name__ == "__main__":
    unittest.main()
