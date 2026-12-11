"""OWC1-01: the shared DEMO account is bound to ONE lab unit at the gateway (no DB / OE needed):  python3 -m unittest -v test_demo_single_unit"""
import importlib, os, sys, tempfile, types, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sidecar"))
for m in ("httpx", "psycopg"):
    try: importlib.import_module(m)
    except ImportError:
        stub = types.ModuleType(m); stub.Client = lambda *a, **k: None; stub.OperationalError = Exception; sys.modules[m] = stub
os.environ["ACL_GATEWAY_HMAC_KEY"] = "unit-test-gateway-key"      # same key as test_m3m4_unit (the module is imported once per process)
os.environ.setdefault("ACL_AUDIT_FILE", tempfile.mkdtemp() + "/a.jsonl")
import app


class Fake:
    """Stands in for OE session + DB: the DEMO account is stored as AllLabUnits + is_admin like on the trial site."""
    def __init__(self, own_sample_visible):
        self.own = own_sample_visible
        self.sql = []

    def q(self, sql, params=()):
        self.sql.append(sql)
        if "FROM clinlims.test_section WHERE lower(name)" in sql:
            return [("56",)] if str(params[0]).lower() == "biochemistry" else []
        if "parent_test_section" in sql:
            return []
        if "FROM clinlims.sample WHERE accession_number" in sql:
            return [(5,)]
        if "FROM clinlims.sample s WHERE s.id::text" in sql:
            return [(5,)] if self.own else []              # visible in the (bound) unit only when the sample belongs to it
        return []


class DemoSingleUnit(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(app, k) for k in ("get_session", "identity", "q", "DEMO_UNIT", "ALLOW_DEMO", "DEMO_LOGINS")}
        app.get_session = lambda cookie: {"loginName": "astai2026", "roles": ["Reception", "Results", "Validation", "Reports"]}
        app.identity = lambda login: dict(login=login, sys_id=7, is_admin=True, disabled=False, units={"AllLabUnits"}, has_all=True)
        app.ALLOW_DEMO = True; app.DEMO_LOGINS = {"astai2026"}
        app._demo_cache.update(t=0.0, units=frozenset())
        self.saved_ext = (app.guard_client.check, app.login_audit.touch, app.login_audit.check_superseded)
        app.guard_client.check = lambda login: None
        app.login_audit.touch = lambda *a, **k: None
        app.login_audit.check_superseded = lambda *a, **k: None

    def tearDown(self):
        for k, v in self.saved.items(): setattr(app, k, v)
        app.guard_client.check, app.login_audit.touch, app.login_audit.check_superseded = self.saved_ext
        app._demo_cache.update(t=0.0, units=frozenset())

    def dec(self, uri="/api/OpenELIS-Global/rest/menu"):
        return app.decide("GET", uri, {"Cookie": "JSESSIONID=x"})

    def test_unset_demo_unit_means_no_scope_not_global(self):
        app.DEMO_UNIT = ""; app.q = Fake(True).q
        d = self.dec()
        self.assertEqual((d.allow, d.reason), (False, "no_lab_unit"))
        self.assertFalse(d.ident["is_admin"] or d.ident["has_all"])

    def test_default_product_setting_still_refuses_demo(self):
        app.DEMO_UNIT = "Biochemistry"; app.ALLOW_DEMO = False; app.q = Fake(True).q
        self.assertEqual(self.dec().reason, "demo_disabled")

    def test_bound_unit_resolved_by_name_or_id(self):
        app.q = Fake(True).q
        for unit in ("Biochemistry", "56"):
            app.DEMO_UNIT = unit; app._demo_cache.update(t=0.0, units=frozenset())
            self.assertEqual(app.demo_units(), frozenset({"56"}))
        app.DEMO_UNIT = "NoSuchUnit"; app._demo_cache.update(t=0.0, units=frozenset())
        self.assertEqual(app.demo_units(), frozenset())

    def test_own_unit_allowed_foreign_unit_blocked(self):
        app.DEMO_UNIT = "Biochemistry"
        uri = "/api/OpenELIS-Global/rest/qa-checklist/by-lab-number/ACC-1"
        app.q = Fake(True).q
        d = self.dec(uri); self.assertTrue(d.allow, d.reason)
        self.assertEqual(d.ident["units"], {"56"})
        app.q = Fake(False).q                                   # the same accession belongs to ANOTHER unit
        d = self.dec(uri); self.assertEqual((d.allow, d.reason), (False, "out_of_lab_unit_scope"))

    def test_demo_is_not_reception_or_admin_scoped(self):
        app.DEMO_UNIT = "Biochemistry"; app.q = Fake(False).q
        d = self.dec("/api/OpenELIS-Global/rest/menu")
        self.assertFalse(d.ctx["is_admin"]); self.assertFalse(d.ctx["is_rec"])
        s = self.dec("/api/OpenELIS-Global/rest/patient-search-results?lastName=Synth")
        self.assertTrue(s.ctx.get("scoped"))                    # search results are filtered to patients visible in the bound unit


if __name__ == "__main__":
    unittest.main()
