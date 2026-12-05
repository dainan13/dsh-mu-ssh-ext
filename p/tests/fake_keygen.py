#!/usr/bin/env python3
"""A tiny ``ssh-keygen`` stand-in for the extension tests (bootstrap flow)."""
from __future__ import annotations

import sys

args = sys.argv[1:]
if "-lf" in args:
    print("256 SHA256:fakefingerprint test (ED25519)")
    raise SystemExit(0)
try:
    path = args[args.index("-f") + 1]
except (ValueError, IndexError):
    print("fake-keygen: missing -f", file=sys.stderr)
    raise SystemExit(1)
with open(path, "w", encoding="utf-8") as handle:
    handle.write("-----BEGIN OPENSSH PRIVATE KEY-----\nfake\n-----END OPENSSH PRIVATE KEY-----\n")
with open(path + ".pub", "w", encoding="utf-8") as handle:
    handle.write("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeKey dsh-mu:test\n")
