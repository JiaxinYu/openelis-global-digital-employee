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
        audit.append = lambda f, ev: (written.append(ev), ev)[1]      # audit_event() mirrors the STORED event to oe_audit, so the stub must return it
        try:
            for name in ("X-Forwarded-For", "x-forwarded-for", "X-FORWARDED-FOR"):
                app.audit_event(app.Decision(False, 403, "x"), "GET", "/api/OpenELIS-Global/rest/menu", {name: "203.0.113.5, 10.0.0.1", "x-real-ip": "10.0.0.2"}, "DENY", "x")
        finally: audit.append = orig
        self.assertEqual({e["client_ip"] for e in written}, {"203.0.113.5"}); self.assertEqual({e["peer_ip"] for e in written}, {"10.0.0.2"})

    def test_parse_content_length_t33sast02(self):
        P = app.parse_content_length
        self.assertEqual(P({}), 0); self.assertEqual(P({"Content-Length": "0"}), 0); self.assertEqual(P({"Content-Length": " 42 "}), 42)
        self.assertEqual(P({"Content-Length": ""}), 0)             # blank = absent
        for bad in ("-1", "-5", "abc", "1e3", "+5", "1_0", "  ", "١٢", "9" * 13, "0x10", "1,2"):
            self.assertIsNone(P({"Content-Length": bad}), bad)
        self.assertIsNone(P({"Transfer-Encoding": "chunked"}))

    def test_duplicate_content_length_t33br5_1_07(self):
        from email.message import Message
        def hdrs(*vals):
            m = Message()
            for v in vals: m["Content-Length"] = v
            return m
        self.assertIsNone(app.parse_content_length(hdrs("5", "6")))
        self.assertIsNone(app.parse_content_length(hdrs("0", "5")))
        self.assertEqual(app.parse_content_length(hdrs("5", "5")), 5)        # identical duplicates are harmless (RFC 9112 6.3)
        self.assertEqual(app.parse_content_length(hdrs("7")), 7)
        self.assertEqual(app.parse_content_length(hdrs()), 0)

    def test_bad_content_length_answers_400_t33sast02(self):
        import socket, threading
        srv = app.Quiet(("127.0.0.1", 0), app.H); srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def raw(head):
                s = socket.create_connection(srv.server_address, timeout=5); s.sendall(head.encode()); data = b""
                try:
                    while True:
                        c = s.recv(4096)
                        if not c: break
                        data += c
                except socket.timeout: pass
                s.close(); return data
            for hdr in ("Content-Length: -5", "Content-Length: abc", "Transfer-Encoding: chunked", "Content-Length: 5\r\nContent-Length: 6"):  # last = T33-BR5-1-07
                r = raw("POST /api/OpenELIS-Global/rest/patient-search-results HTTP/1.1\r\nHost: x\r\n%s\r\n\r\n" % hdr)
                self.assertTrue(r.startswith(b"HTTP/1.1 400"), (hdr, r[:60])); self.assertIn(b"bad_request", r)
            r = raw("POST /x HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % (app.MAX_BODY + 1))
            self.assertTrue(r.startswith(b"HTTP/1.1 413"), r[:60])
        finally:
            srv.shutdown(); srv.server_close()

    def test_audit_file_mode_t33sast04(self):
        d = tempfile.mkdtemp(); old = os.environ.get("ACL_AUDIT_FILE_MODE")
        try:
            os.environ.pop("ACL_AUDIT_FILE_MODE", None)
            audit.append(d + "/a.jsonl", {"x": 1}); self.assertEqual(os.stat(d + "/a.jsonl").st_mode & 0o777, 0o666)          # default unchanged
            os.environ["ACL_AUDIT_FILE_MODE"] = "640"
            audit.append(d + "/b.jsonl", {"x": 1}); self.assertEqual(os.stat(d + "/b.jsonl").st_mode & 0o777, 0o640)
            audit.append(d + "/a.jsonl", {"x": 2}); self.assertEqual(os.stat(d + "/a.jsonl").st_mode & 0o777, 0o640)           # an existing file is tightened too
            for bad in ("999", "abc", "-1", "66666", "0o640"):
                os.environ["ACL_AUDIT_FILE_MODE"] = bad; self.assertEqual(audit.file_mode(), 0o666, bad)
            self.assertTrue(audit.verify(d + "/a.jsonl")[0])
        finally:
            if old is None: os.environ.pop("ACL_AUDIT_FILE_MODE", None)
            else: os.environ["ACL_AUDIT_FILE_MODE"] = old


    # ── red-team 1211 regressions (RT-WB-01/02/03/10) ──
    def test_rt_wb01_unicode_digits_fail_closed(self):
        for v in ("\u0661\u0662\u0663", "\uff11\uff12\uff13"):
            ids = app.collect_ids("/rest/results-entry/analysis/%s/x" % v, "", None)
            self.assertIn("nonascii_digit", ids["bad"], v)
            self.assertEqual(app.out_of_scope(ids, dict(units=set(), sys_id=1), False, "/x")[0], "unresolvable")
            self.assertIn("nonascii_digit", app.collect_ids("/rest/x", "sampleId=" + v, None)["bad"])
            self.assertIn("nonascii_digit", app.collect_ids("/rest/x", "", {"patientId": v})["bad"])
        self.assertEqual(app._num(["\u0661\u0662", "\uff11", "123", "12a"]), ["123"])
        self.assertFalse(app.collect_ids("/rest/results-entry/analysis/42/x", "sampleId=9", {"patientId": "7"})["bad"])

    def test_rt_wb02_sid_of_anchored(self):
        import hashlib
        h = lambda x: hashlib.sha256(x.encode()).hexdigest()
        self.assertEqual(app.sid_of("legitimateJSESSIONID=fake; JSESSIONID=real"), h("real"))
        self.assertEqual(app.sid_of("XJSESSIONID=q; JSESSIONID=abc"), h("abc"))
        self.assertEqual(app.sid_of("a=1;JSESSIONID=abc"), h("abc"))
        self.assertEqual(app.sid_of("JSESSIONID=abc"), h("abc"))

    def test_rt_wb03_walk_limits_fail_closed(self):
        deep = {"accessionNumber": "ACC-OTHER"}
        for _ in range(14): deep = {"n": deep}
        self.assertIn("depth", app.collect_ids("/rest/x", "", deep)["bad"])
        big = {"items": [{"x": 1}] * 5000 + [{"accessionNumber": "ACC-OTHER"}]}
        self.assertIn("list", app.collect_ids("/rest/x", "", big)["bad"])
        self.assertEqual(app.out_of_scope(app.collect_ids("/rest/x", "", big), dict(units=set(), sys_id=1), False, "/x")[0], "unresolvable")
        self.assertFalse(app.collect_ids("/rest/x", "", {"items": [{"accessionNumber": "A"}] * 10})["bad"])

    def test_rt_wb10_query_values_stripped(self):
        self.assertEqual(app.collect_ids("/rest/x", "accessionnumber=%20ACC1%20", None)["acc"], {"ACC1"})
        self.assertEqual(app.collect_ids("/rest/x", "accessionnumber=%20", None)["acc"], set())

    # ── RT-AB-B: ID-document reads are same-unit only for Reception (synthetic data, fake DB layer) ──
    def _fake_q(self):
        # patients: 1 -> sample in unit A, 2 -> sample in unit B, 3 -> registered, no sample yet, 4 -> unit-less sample created by someone else (rec sees it, D5)
        vis = {"A": {"1"}, "B": {"2"}}
        def fq(sql, params=()):
            pp = set(params["pp"]) if isinstance(params, dict) and "pp" in params else set(params[0]) if params and isinstance(params[0], list) else set()
            if "FROM clinlims.patient" in sql: return [(x,) for x in pp & {"1", "2", "3", "4"}]
            if "VIS_" in sql or "s.id=sh.samp_id" in sql:
                mine = set().union(*[vis[u] for u in params["u"] if u in vis]) | ({"4"} if params["rec"] else set())
                return [(x,) for x in pp & mine]
            if "FROM clinlims.sample_human" in sql: return [(x,) for x in pp & {"1", "2", "4"}]
            return []
        return fq

    def _oos(self, rel, method="GET", units=("A",), rec=True, query=""):
        old = app.q; app.q = self._fake_q()
        try:
            return app.out_of_scope(app.collect_ids(rel, query, None), dict(units=set(units), sys_id=9), rec, rel, method)
        finally: app.q = old

    def test_rt_ab_b_idoc_cross_unit_denied_same_unit_allowed(self):
        for rel in ("/rest/patient-id-documents/2", "/rest/patient-id-documents/2/77/full"):
            self.assertEqual(self._oos(rel)[0], "patient", rel)              # unit-B patient, unit-A reception -> denied
        for rel in ("/rest/patient-id-documents/1", "/rest/patient-id-documents/1/55/full"):
            self.assertIsNone(self._oos(rel), rel)                           # same unit -> allowed
        self.assertEqual(self._oos("/rest/patient-id-documents/1", units=("B",))[0], "patient")
        self.assertIsNone(self._oos("/rest/patient-id-documents/2", units=("B",)))
        self.assertIsNone(self._oos("/rest/patient-id-documents/3"))         # just registered, no unit yet
        self.assertEqual(self._oos("/rest/patient-id-documents/2", units=())[0], "patient")

    def test_rt_ab_b_demographics_and_photos_keep_documented_exception(self):
        self.assertIsNone(self._oos("/rest/patient-details", query="patientID=2"))
        self.assertIsNone(self._oos("/rest/patient-photos/2/false"))
        self.assertIn("/rest/patient-details", app.DEMOGRAPHIC_ONLY)
        self.assertNotIn("/rest/patient-id-documents", app.DEMOGRAPHIC_ONLY)

    def test_rt_ab_b_idoc_prefix_is_not_loose_and_other_roles_unchanged(self):
        self.assertFalse(app._is_id_doc("/rest/patient-id-documentsX/2"))
        self.assertTrue(app._is_id_doc("/rest/patient-id-documents/2"))
        self.assertEqual(self._oos("/rest/patient-id-documents/2", rec=False)[0], "patient")     # non-reception: unchanged generic check
        self.assertIsNone(self._oos("/rest/patient-id-documents/1", rec=False))
        self.assertIsNone(self._oos("/rest/patient-id-documents/2", method="DELETE"))            # write keeps previous exception (document id, not patient id) - documented caveat


if __name__ == "__main__":
    unittest.main()
