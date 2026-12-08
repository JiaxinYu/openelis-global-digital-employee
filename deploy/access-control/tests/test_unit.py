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


if __name__ == "__main__":
    unittest.main()
