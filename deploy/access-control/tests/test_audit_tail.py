"""NF-1: a multibyte char at the 64 KiB tail cut must not lock the audit log.  python3 -m pytest tests/test_audit_tail.py"""
import io, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sidecar"))
import audit

CUT = 65536


def fill(path, extra=2000):
    while os.path.getsize(path) <= CUT + extra if os.path.exists(path) else True:
        audit.append(path, {"who": "測試使用者", "purpose": "病人搜尋 張三李四", "result": "ok"})


def mid_char(path):
    data = open(path, "rb").read(); return (data[len(data) - CUT] & 0xC0) == 0x80   # continuation byte => cut inside a character


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.p = os.path.join(self.d, "a.jsonl")

    def test_cut_mid_char_then_append(self):
        fill(self.p)
        for k in range(1, 40):                       # grow the last line until size-65536 lands mid-character
            if mid_char(self.p): break
            audit.append(self.p, {"who": "字" * k if k % 2 else "x" + "字" * k, "result": "ok"})
        self.assertTrue(mid_char(self.p), "cut never landed mid-character")
        n0 = audit.verify(self.p)[1]
        ev = audit.append(self.p, {"who": "after", "result": "ok"})      # used to raise UnicodeDecodeError
        ok, n, msg = audit.verify(self.p)
        self.assertTrue(ok, msg); self.assertEqual(n, n0 + 1); self.assertEqual(ev["seq"], n)

    def test_many_appends_continuous(self):
        fill(self.p)
        for _ in range(30): audit.append(self.p, {"who": "病人", "result": "ok"})
        ok, n, msg = audit.verify(self.p); self.assertTrue(ok, msg)
        seqs = [json.loads(l)["seq"] for l in open(self.p, encoding="utf8")]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))

    def test_empty_and_new(self):
        open(self.p, "wb").close()
        self.assertEqual(audit.append(self.p, {"who": "a"})["seq"], 1)
        self.assertTrue(audit.verify(self.p)[0])

    def test_exact_64k_boundary(self):
        # size exactly 65536: whole file is the window (no line dropped); size 65537: first line dropped, last still found
        for delta in (0, 1):
            p = os.path.join(self.d, "b%d.jsonl" % delta)
            while os.path.getsize(p) < CUT - 700 if os.path.exists(p) else True:
                audit.append(p, {"who": "字" * 20})
            pad = CUT + delta - os.path.getsize(p)
            assert pad > 0
            while True:                              # pad the final line's ASCII field so the size is exact
                q = p + ".t"; open(q, "wb").write(open(p, "rb").read())
                audit.append(q, {"who": "a" * pad})
                over = os.path.getsize(q) - (CUT + delta)
                if over == 0: break
                pad -= over
            os.replace(q, p); self.assertEqual(os.path.getsize(p), CUT + delta)
            n0 = audit.verify(p)[1]
            self.assertEqual(audit.append(p, {"who": "next"})["seq"], n0 + 1)
            self.assertTrue(audit.verify(p)[0])

    def test_single_huge_line(self):
        audit.append(self.p, {"who": "字" * 30000})   # >64 KiB single line: window must widen
        self.assertEqual(audit.append(self.p, {"who": "n"})["seq"], 2)
        self.assertTrue(audit.verify(self.p)[0])

    def test_last_unit_bytes(self):
        line = json.dumps({"seq": 7, "hash": "h"}, ensure_ascii=False).encode()
        junk = ("字" * 40000).encode()[1:]            # starts mid-character
        self.assertEqual(audit._last(io.BytesIO(junk + b"\n" + line + b"\n")), (7, "h"))


if __name__ == "__main__":
    unittest.main()
