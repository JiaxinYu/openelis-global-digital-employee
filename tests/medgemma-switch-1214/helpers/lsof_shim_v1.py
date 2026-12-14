#!/usr/bin/env python3
"""Test-only `lsof -nP -iTCP:<port> -sTCP:LISTEN` stand-in (Linux /proc/net/tcp[6]); prints lsof-like lines whose 9th column is addr:port."""
import socket
import struct
import sys

port = None
for a in sys.argv[1:]:
    if a.startswith("-iTCP:"):
        port = int(a.split(":", 1)[1])
rows = []
for fn, fam in (("/proc/net/tcp", 4), ("/proc/net/tcp6", 6)):
    try:
        lines = open(fn).read().splitlines()[1:]
    except OSError:
        continue
    for ln in lines:
        p = ln.split()
        if p[3] != "0A":
            continue
        addr, hport = p[1].split(":")
        if int(hport, 16) != port:
            continue
        if fam == 4:
            ip = socket.inet_ntoa(struct.pack("<I", int(addr, 16)))
        else:
            b = bytes.fromhex(addr)
            ip = socket.inet_ntop(socket.AF_INET6, b"".join(b[i:i + 4][::-1] for i in range(0, 16, 4)))
            ip = "[%s]" % ip
        if ip in ("0.0.0.0", "[::]"):
            ip = "*"
        rows.append("%s:%d" % (ip, port))
if not rows:
    sys.exit(1)
print("COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME")
for r in sorted(set(rows)):
    print("python3 1 user 3u IPv4 0x0 0t0 TCP %s (LISTEN)" % r)
