"""Offline unit tests for M3/M4 pieces that run outside the DE: gateway identity (sidecar signs, de-bridge verifies), audit_tool chain verification, JSONL mapping.
    ACL_GATEWAY_HMAC_KEY=k python3 -m unittest -v test_m3m4_unit"""
import hashlib, importlib, importlib.util, json, os, sys, tempfile, types, unittest, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["ACL_GATEWAY_HMAC_KEY"] = "unit-test-gateway-key"
os.environ.setdefault("ACL_AUDIT_FILE", tempfile.mkdtemp() + "/a.jsonl")
sys.path.insert(0, os.path.join(HERE, "..", "sidecar"))
for m in ("httpx", "psycopg"):
    try: importlib.import_module(m)
    except ImportError:
        stub = types.ModuleType(m); stub.Client = lambda *a, **k: None; stub.OperationalError = Exception; sys.modules[m] = stub
import app, audit


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod


bridge = load("de_bridge_t", os.path.join(HERE, "..", "..", "trial-full", "de_bridge.py"))
tool = load("audit_tool_t", os.path.join(HERE, "..", "sidecar", "tools", "audit_tool.py"))
SESS = {"userId": "42", "loginName": "acl_mt_a"}


class H(dict):
    def get(self, k, d=None):
        for kk, v in self.items():
            if kk.lower() == k.lower(): return v
        return d


def hdrs(ident=None):
    return H(app.gw_headers(ident or {"sys_id": 42, "login": "acl_mt_a"}))


class GatewayIdentity(unittest.TestCase):
    def test_roundtrip_ok(self):
        self.assertEqual(bridge.gateway_identity_ok(hdrs(), SESS), (True, ""))

    def test_replay(self):
        h = hdrs(); self.assertTrue(bridge.gateway_identity_ok(h, SESS)[0])
        self.assertEqual(bridge.gateway_identity_ok(h, SESS), (False, "GATEWAY_IDENTITY_REPLAY"))

    def test_missing_headers(self):
        self.assertEqual(bridge.gateway_identity_ok(H(), SESS), (False, "GATEWAY_IDENTITY_MISSING"))
        h = hdrs(); h.pop("X-ACL-Sig"); self.assertEqual(bridge.gateway_identity_ok(h, SESS)[1], "GATEWAY_IDENTITY_MISSING")

    def test_forged_signature_and_swapped_identity(self):
        h = hdrs(); h["X-ACL-Sig"] = "0" * 64
        self.assertEqual(bridge.gateway_identity_ok(h, SESS)[1], "GATEWAY_IDENTITY_INVALID")
        h = hdrs(); h["X-ACL-Uid"] = "43"                                  # signature no longer covers the claimed uid
        self.assertEqual(bridge.gateway_identity_ok(h, SESS)[1], "GATEWAY_IDENTITY_INVALID")
        h = hdrs(); h["X-ACL-User"] = "acl_mt_b"
        self.assertEqual(bridge.gateway_identity_ok(h, SESS)[1], "GATEWAY_IDENTITY_INVALID")

    def test_valid_signature_for_other_user_than_session(self):
        """A leaked/replayed gateway header set of B cannot be used with A's OE session."""
        h = hdrs({"sys_id": 43, "login": "acl_mt_b"})
        self.assertEqual(bridge.gateway_identity_ok(h, SESS)[1], "GATEWAY_IDENTITY_MISMATCH")

    def test_expired_and_future(self):
        import time
        self.assertEqual(bridge.gateway_identity_ok(hdrs(), SESS, now=time.time() + 3600)[1], "GATEWAY_IDENTITY_EXPIRED")
        self.assertEqual(bridge.gateway_identity_ok(hdrs(), SESS, now=time.time() - 3600)[1], "GATEWAY_IDENTITY_EXPIRED")

    def test_rt_wb09_fixed_format_fields(self):
        """RT-WB-09: uid / ts / nonce must be digits / digits / hex, so '.'-joined signature input cannot be re-split."""
        for k, v in (("X-ACL-Uid", "42."), ("X-ACL-Uid", "4a"), ("X-ACL-Nonce", "ab.cd" * 3), ("X-ACL-Ts", "1e9"), ("X-ACL-Uid", "\u0664\u0662")):
            h = hdrs(); h[k] = v
            self.assertEqual(bridge.gateway_identity_ok(h, SESS)[1], "GATEWAY_IDENTITY_INVALID", (k, v))

    def test_case_insensitive_names(self):
        h = H({k.lower(): v for k, v in hdrs().items()}); self.assertTrue(bridge.gateway_identity_ok(h, SESS)[0])

    def test_no_uid_means_no_signature(self):
        names = [k for k, _ in app.gw_headers({"login": "x"})]
        self.assertEqual(names, ["X-ACL-User"])


def mk_rows(n, tamper=None):
    """rows in audit_tool.verify_rows format: seq ... prev_hash, hash at COLS positions, canon at len(COLS)."""
    cols = tool.COLS; rows = []; prev = tool.GENESIS
    for i in range(1, n + 1):
        canon = json.dumps({"seq": i, "x": uuid.uuid4().hex}, sort_keys=True)
        h = hashlib.sha256((prev + canon).encode()).hexdigest()
        r = [None] * len(cols); r[0] = i; r[cols.index("prev_hash")] = prev; r[cols.index("hash")] = h; rows.append(r + [canon]); prev = h
    return rows, prev


class VerifyRows(unittest.TestCase):
    def test_intact(self):
        rows, head = mk_rows(20); ok, n, at, msg = tool.verify_rows(rows, 0, tool.GENESIS, 20, head); self.assertTrue(ok, msg)

    def test_modified(self):
        rows, head = mk_rows(20); rows[7][len(tool.COLS)] = rows[7][len(tool.COLS)].replace("x", "y")
        ok, _, at, msg = tool.verify_rows(rows, 0, tool.GENESIS, 20, head); self.assertFalse(ok); self.assertEqual(at, 8)

    def test_deleted(self):
        rows, head = mk_rows(20); del rows[9]
        ok, _, at, msg = tool.verify_rows(rows, 0, tool.GENESIS, 20, head); self.assertFalse(ok); self.assertEqual(at, 11)

    def test_reordered(self):
        rows, head = mk_rows(20); rows[3], rows[4] = rows[4], rows[3]
        self.assertFalse(tool.verify_rows(rows, 0, tool.GENESIS, 20, head)[0])

    def test_tail_truncated(self):
        rows, head = mk_rows(20); ok, _, at, msg = tool.verify_rows(rows[:15], 0, tool.GENESIS, 20, head); self.assertFalse(ok); self.assertIn("truncated", msg)

    def test_after_purge_anchor(self):
        rows, head = mk_rows(20); ok, *_ = tool.verify_rows(rows[10:], 10, rows[9][tool.COLS.index("hash")], 20, head); self.assertTrue(ok)


class LegacyMapping(unittest.TestCase):
    def test_map(self):
        ev = {"event_id": str(uuid.uuid4()), "ts": "2026-12-01T01:00:00Z", "source": "UI", "who": {"user_id": 7, "login_name": "u", "roles": ["Results"], "lab_units": ["A", "B"]},
              "path": "/x", "result": "DENY", "reason_code": "out_of_lab_unit_scope", "seq": 5, "prev_hash": "p", "hash": "h5", "patient_hash": "abc"}
        m = tool.map_legacy(ev)
        self.assertEqual((m["legacy_hash"], m["login_name"], m["lab_unit"], m["action"], m["result"]), ("h5", "u", "A,B", "GATEWAY_DENY", "DENY"))
        self.assertEqual(m["detail"]["orig_seq"], 5); self.assertIn("patient_hash", m["detail"])

    def test_unknown_values_are_normalised(self):
        m = tool.map_legacy({"source": "weird", "result": "???", "purpose": "evil"})
        self.assertEqual((m["source"], m["result"], m["purpose"]), ("API", "ERROR", "UNSPECIFIED"))


class JsonlStaysPseudonymous(unittest.TestCase):
    def test_jsonl_has_no_cleartext_patient_id(self):
        p = tempfile.mkdtemp() + "/j.jsonl"; audit.append(p, {"event_id": "e", "who": {"login_name": "u"}, "patient_hash": "deadbeef"})
        self.assertNotIn("patient_id", open(p).read())


if __name__ == "__main__":
    unittest.main()
