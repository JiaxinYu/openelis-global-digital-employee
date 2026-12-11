#!/usr/bin/env python3
"""Idempotently add / remove the ACL includes in an nginx.conf template, WRITING IN PLACE (same inode - it is a single-file bind mount).
usage: patch_nginx.py apply|remove <nginx.conf> [--acl-dir /etc/nginx/acl]   (a *.bak-acl-<time> copy is made by the caller)
Everything else in the file (e.g. Mac's  location /auth/google/ ) is left untouched."""
import re, sys
mode, path = sys.argv[1], sys.argv[2]
acl = sys.argv[sys.argv.index("--acl-dir") + 1] if "--acl-dir" in sys.argv else "/etc/nginx/acl"
src = open(path).read()
src = re.sub(r"[ \t]*# ACL-BEGIN.*?# ACL-END\n", "", src, flags=re.S)          # strip previous
if mode == "apply":
    def ins_after(pat, text, s):
        m = re.search(pat, s, re.M)
        if not m: sys.exit(f"pattern not found: {pat}")
        return s[:m.end()] + "\n" + text + s[m.end():]
    blk = lambda inc: f"        # ACL-BEGIN\n        include {acl}/{inc};\n        # ACL-END"
    de_blk = f"        # ACL-BEGIN\n        include {acl}/auth_request.inc;\n        include {acl}/de_identity.inc;\n        # ACL-END"
    src = ins_after(r"^\s*location /api/OpenELIS-Global/rest/digital-employee/ \{", de_blk, src)
    src = ins_after(r"^\s*location /api/ \{", blk("auth_request.inc"), src)
    if re.search(r"^\s*location = /api/OpenELIS-Global/session \{", src, re.M):      # OWC2-07: exact-match /session copy (no-store) must carry the same gate
        src = ins_after(r"^\s*location = /api/OpenELIS-Global/session \{", blk("auth_request.inc"), src)
    m = re.search(r"^(\s*)location / \{", src, re.M)
    if not m: sys.exit("location / not found")
    src = src[:m.start()] + f"        # ACL-BEGIN\n        include {acl}/server.inc;\n        # ACL-END\n\n" + src[m.start():]
with open(path, "r+") as f:      # in place (do NOT mv: bind-mounted single file)
    f.seek(0); f.write(src); f.truncate()
print(f"{mode}: ok ({path})")
