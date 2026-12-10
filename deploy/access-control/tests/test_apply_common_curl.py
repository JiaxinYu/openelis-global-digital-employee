"""T33-SAST-03: the smoke-test login in apply_common.sh must not put the password on curl's command line."""
import http.server, os, re, shutil, stat, subprocess, tempfile, threading, unittest, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "apply_common.sh")
PW = 'p"w\\d &=%+é\'$x'          # quotes, backslash, ampersand, percent, plus, non-ASCII, dollar


class Rec(http.server.BaseHTTPRequestHandler):
    bodies = []
    def do_POST(self):
        Rec.bodies.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()); self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
    def log_message(self, *a): pass


@unittest.skipUnless(shutil.which("curl") and shutil.which("bash"), "needs curl + bash")
class T(unittest.TestCase):
    def test_password_via_stdin_not_argv(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), Rec); threading.Thread(target=srv.serve_forever, daemon=True).start()
        tmp = tempfile.mkdtemp(); real = shutil.which("curl"); log = os.path.join(tmp, "argv.log")
        shim = os.path.join(tmp, "curl")
        open(shim, "w").write('#!/bin/bash\nprintf "%%s\\n" "$@" >> %s\nexec %s "$@"\n' % (log, real)); os.chmod(shim, 0o755)
        fn = re.search(r"^_curl_cfg_field\(\)\{.*$", open(SCRIPT).read(), re.M).group(0)
        call = re.search(r"^\s*c=\$\(\{ _curl_cfg_field.*$", open(SCRIPT).read(), re.M).group(0).replace("$SMOKE_BASE", "http://127.0.0.1:%d" % srv.server_address[1])
        script = fn + '\nL=acl_user; P="$PW"; jar=$(mktemp)\n' + call + '\necho "$c"\n'
        try:
            r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=dict(os.environ, PATH=tmp + ":" + os.environ["PATH"], PW=PW), timeout=30)
            self.assertEqual(r.stdout.strip(), "200", r.stderr)
            self.assertEqual(len(Rec.bodies), 1)
            q = urllib.parse.parse_qs(Rec.bodies[0], keep_blank_values=True)
            self.assertEqual(q["password"], [PW]); self.assertEqual(q["loginName"], ["acl_user"])
            argv = open(log).read()
            self.assertNotIn("p\"w", argv); self.assertNotIn("password", argv); self.assertIn("-K", argv)
        finally:
            srv.shutdown(); shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
