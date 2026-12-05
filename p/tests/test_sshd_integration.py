#!/usr/bin/env python3
"""Integration test against a *real* sshd (opt-in).

The broker normally talks to the OpenSSH client, and the fast suite replaces
that client with ``fake_ssh.py``.  This file closes the last gap: run the real
binary against a real server, so exec, an interactive shell, file transfer and
``-N -L`` port forwarding are validated end to end.

It is skipped unless these are set (see ``scripts/verify-sshd.sh``):

    SSHD_TEST=1
    DSHMU_SSHD_PORT=<port>       # sshd listening on 127.0.0.1
    DSHMU_SSHD_KEY=<path>        # client private key accepted by that sshd
"""
from __future__ import annotations

import base64
import os
import shutil
import socket
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
P_DIR = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, P_DIR)

import test_broker as T  # noqa: E402


@unittest.skipUnless(os.environ.get("SSHD_TEST") == "1", "SSHD_TEST=1 not set")
class RealSshTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ssh = shutil.which("ssh")
        if not ssh:
            raise unittest.SkipTest("no ssh client")
        cls.port = int(os.environ["DSHMU_SSHD_PORT"])
        cls.key = os.environ["DSHMU_SSHD_KEY"]
        cls.fx = T.BrokerFixture()
        cls.fx.env["DSHMU_SSH_BIN"] = ssh
        cls.fx.start()
        cls.address = f"127.0.0.1:{cls.port}"
        cls.fx.add_resource("real-host", address=cls.address, key=True)
        # Replace the fake PEM with the real client key (the fixture's upload API
        # takes the key through the admin catalog call).
        with open(cls.key, encoding="utf-8") as handle:
            key_pem = handle.read()
        status, doc = cls.fx.admin("POST", "/admin/api/resource", {
            "action": "save",
            "resource": {
                "id": "real-host", "address": cls.address, "user": os.environ.get("USER") or "root",
                "caps": ["ssh:exec", "ssh:terminal", "ssh:transfer"],
                "key_pem": key_pem,
            },
        })
        assert status == 200, doc
        cls.token = cls.fx.pair("instance-real", "alice")

    @classmethod
    def tearDownClass(cls):
        cls.fx.stop()

    def mount(self, session, approval=False):
        return self.fx.mount(self.token, session=session, resource="real-host",
                             approval=approval)

    def test_exec_really_runs(self):
        mount = self.mount("real-exec")
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
            {"command": "printf 'real-ssh-ok\\n'; id -u"}, self.token)
        self.assertEqual(status, 200, doc)
        self.assertEqual(doc["exit"], 0, doc["stderr"])
        self.assertIn("real-ssh-ok", doc["stdout"])

    def test_exec_reports_nonzero_exit_and_stderr(self):
        mount = self.mount("real-exit")
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
            {"command": "echo boom >&2; exit 7"}, self.token)
        self.assertEqual(status, 200, doc)
        self.assertEqual(doc["exit"], 7)
        self.assertIn("boom", doc["stderr"])

    def test_exec_honours_cwd(self):
        mount = self.mount("real-cwd")
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
            {"command": "pwd", "cwd": "/tmp"}, self.token)
        self.assertEqual(status, 200, doc)
        self.assertEqual(doc["stdout"].strip(), "/tmp")

    def test_interactive_terminal(self):
        mount = self.mount("real-terminal")
        base = f"/broker/v1/mounts/{mount['mount']}/ssh/terminal"
        status, opened = self.fx.broker("POST", base, {"op": "open"}, self.token, timeout=30)
        self.assertEqual(status, 200, opened)
        terminal = opened["id"]
        status, _ = self.fx.broker("POST", base, {"op": "write", "id": terminal,
                                                 "data": "echo terminal-ok\n"}, self.token)
        self.assertEqual(status, 200)
        output = ""
        deadline = time.time() + 20
        while time.time() < deadline and "terminal-ok" not in output.replace("echo terminal-ok", ""):
            status, doc = self.fx.broker("POST", base, {"op": "read", "id": terminal,
                                                       "wait_ms": 500}, self.token)
            self.assertEqual(status, 200, doc)
            output += doc["output"]
            if not doc["alive"]:
                break
        self.assertIn("terminal-ok", output)
        self.fx.broker("POST", base, {"op": "close", "id": terminal}, self.token)

    def test_upload_and_download(self):
        mount = self.mount("real-files")
        payload = b"real sshd payload\x00with bytes\n"
        remote = "/tmp/dsh-mu-ssh-e2e.bin"
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/upload",
            {"path": remote, "content_b64": base64.b64encode(payload).decode(),
             "overwrite": True}, self.token, timeout=30)
        self.assertEqual(status, 200, doc)
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/download",
            {"path": remote}, self.token, timeout=30)
        self.assertEqual(status, 200, doc)
        self.assertEqual(base64.b64decode(doc["content_b64"]), payload)
        self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
            {"command": f"rm -f {remote}"}, self.token)

    def test_tunnel_forwards_tcp(self):
        mount = self.mount("real-tunnel")
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/tunnel",
            {"target_index": 0}, self.token, timeout=30)
        self.assertEqual(status, 200, doc)
        # default target is the sshd's own port; the tunnel must accept and then
        # the server greets with an SSH banner.
        with socket.create_connection(("127.0.0.1", doc["port"]), timeout=10) as sock:
            banner = sock.recv(64)
        self.assertTrue(banner.startswith(b"SSH-"), banner)
        status, _ = self.fx.broker("DELETE", f"/broker/v1/mounts/{mount['mount']}", token=self.token)
        self.assertEqual(status, 200)
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", doc["port"]), timeout=0.3).close()
                time.sleep(0.05)
            except OSError:
                return
        self.fail("tunnel listener survived unmount")


if __name__ == "__main__":
    unittest.main(verbosity=2)
