#!/usr/bin/env python3
"""Verify the hash chain of the ACL audit JSONL.  usage: verify_audit.py [file]   exit 0 = intact, 1 = BROKEN (prints where)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sidecar")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit
f = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logs", "acl", "acl_audit_v1.jsonl")
ok, n, msg = audit.verify(f); print(msg); sys.exit(0 if ok else 1)
