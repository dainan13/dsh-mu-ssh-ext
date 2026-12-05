#!/usr/bin/env python3
"""End-to-end tests for the SSH extension service P.

The suite runs the real broker as a subprocess and drives it over HTTP exactly
like the dsh plugin does.  SSH itself is the broker's only external dependency,
so it is replaced by ``fake_ssh.py``: exec, interactive shells, transfers and
``-N -L`` tunnels all behave locally and deterministically.

Run from the extension root:

    python3 -m unittest discover -s p/tests -v
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import re
import shutil
import signal
import socket
import stat
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings

warnings.filterwarnings("ignore", category=ResourceWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
P_DIR = os.path.dirname(HERE)
EXT_DIR = os.path.dirname(P_DIR)
FAKE_SSH = os.path.join(HERE, "fake_ssh.py")
FAKE_KEYGEN = os.path.join(HERE, "fake_keygen.py")
ADDRESS = "10.9.9.9:22"
TOKEN_HEADERS = {"X-DSHMU-Plugin": "dsh-mu-ssh/1.1.0"}
EXT_TOKEN = "test-ext-token"
EXT_TOKEN_HEADER = "X-DSH-MU-Ext-Token"


class UnixHTTPConnection(http.client.HTTPConnection):
    """http.client over a unix socket (the extension no longer binds TCP)."""

    def __init__(self, path: str, timeout: float = 15.0):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.unix_path)


def request_ex(socket_path: str, method: str, path: str, body=None, token: str | None = None,
               ext_token: str | None = None, timeout: float = 15.0,
               extra_headers: dict | None = None) -> tuple[int, dict, dict]:
    payload = None if body is None else json.dumps(body).encode()
    headers = dict(TOKEN_HEADERS)
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if ext_token:
        headers[EXT_TOKEN_HEADER] = ext_token
    headers.update(extra_headers or {})
    conn = UnixHTTPConnection(socket_path, timeout)
    try:
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        try:
            doc = json.loads(raw or b"{}")
        except ValueError:
            doc = {"raw": raw.decode("utf-8", "replace")}
        return response.status, dict(response.getheaders()), doc
    finally:
        conn.close()


def request(socket_path: str, method: str, path: str, body=None, token: str | None = None,
            ext_token: str | None = None, timeout: float = 15.0) -> tuple[int, dict]:
    payload = None if body is None else json.dumps(body).encode()
    headers = dict(TOKEN_HEADERS)
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if ext_token:
        headers[EXT_TOKEN_HEADER] = ext_token
    conn = UnixHTTPConnection(socket_path, timeout)
    try:
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        try:
            doc = json.loads(raw or b"{}")
        except ValueError:
            doc = {"raw": raw.decode("utf-8", "replace")}
        return response.status, doc
    except (FileNotFoundError, ConnectionRefusedError, OSError) as exc:
        raise ConnectionError(f"{socket_path}: {exc}") from None
    finally:
        conn.close()


class EchoServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class EchoHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        while True:
            chunk = self.request.recv(4096)
            if not chunk:
                return
            self.request.sendall(chunk)


class BrokerFixture:
    """Start/stop one broker process against a temporary data directory."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh-mu-ssh-test-")
        self.data = os.path.join(self.tmp.name, "data")
        self.remote = os.path.join(self.tmp.name, "remote")
        self.log = os.path.join(self.tmp.name, "ssh.log")
        os.makedirs(self.data, exist_ok=True)
        os.makedirs(self.remote, exist_ok=True)
        # Simulate the platform: it writes the per-extension gateway token at
        # ext reload; the proxy sends it as X-DSH-MU-Ext-Token.
        with open(os.path.join(self.data, "admin.token"), "w", encoding="utf-8") as handle:
            handle.write(EXT_TOKEN + "\n")
        self.socket_root = os.path.join(self.tmp.name, "sockets")
        self.api_socket = os.path.join(self.socket_root, "api", "api.sock")
        self.admin_socket = os.path.join(self.socket_root, "admin", "admin.sock")
        # The broker expects the platform to have mounted these directories;
        # the test plays the platform and creates them before start.
        os.makedirs(os.path.dirname(self.api_socket), mode=0o711, exist_ok=True)
        os.makedirs(os.path.dirname(self.admin_socket), mode=0o700, exist_ok=True)
        self.echo = EchoServer(("127.0.0.1", 0), EchoHandler)
        self.echo_port = self.echo.server_address[1]
        threading.Thread(target=self.echo.serve_forever, daemon=True).start()
        self.env = {
            **os.environ,
            "DSHMU_EXT_DATA": self.data,
            "DSHMU_EXT_ROOT": EXT_DIR,
            "DSHMU_EXT_API_SOCK": self.api_socket,
            "DSHMU_EXT_ADMIN_SOCK": self.admin_socket,
            "DSHMU_SSH_BIN": FAKE_SSH,
            "DSHMU_SSH_KEYGEN": FAKE_KEYGEN,
            "FAKE_REMOTE_ROOT": self.remote,
            "FAKE_SSH_LOG": self.log,
            "FAKE_TUNNEL_TARGET_PORT": str(self.echo_port),
            # Existing tests exercise the manual approval API; production
            # defaults to AUTO_PAIR=1 (all instances admitted directly).
            "DSHMU_EXT_AUTO_PAIR": "0",
        }
        self.proc: subprocess.Popen | None = None

    def start(self) -> "BrokerFixture":
        self.proc = subprocess.Popen([sys.executable, "broker.py"], cwd=P_DIR, env=self.env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.output = []
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.proc.poll() is not None:
                output = self.proc.stdout.read().decode("utf-8", "replace") if self.proc.stdout else ""
                raise RuntimeError(f"broker exited during startup:\n{output}")
            try:
                status, _ = request(self.api_socket, "GET", "/health", timeout=1)
                if status == 200:
                    return self
            except (OSError, ConnectionError):
                pass
            time.sleep(0.05)
        raise RuntimeError("broker did not become healthy")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.proc is not None and self.proc.stdout is not None:
            self.proc.stdout.close()
        self.echo.shutdown()
        self.echo.server_close()
        self.tmp.cleanup()

    # -- convenience -------------------------------------------------------
    def broker(self, method, path, body=None, token=None, timeout=15.0):
        return request(self.api_socket, method, path, body, token, None, timeout)

    def admin(self, method, path, body=None, ext_token=EXT_TOKEN):
        return request(self.admin_socket, method, path, body, None, ext_token)

    def ssh_argv(self) -> list[list[str]]:
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def audit_text(self) -> str:
        path = os.path.join(self.data, "audit.jsonl")
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def pair(self, instance="instance-a", user="alice") -> str:
        status, doc = self.broker("POST", "/broker/v1/pair", {"instance": instance})
        assert status == 200, (status, doc)
        assert doc["state"] == "pending", doc
        status, _ = self.admin("POST", "/admin/api/pair",
                               {"action": "approve", "pair": doc["pair"], "user": user})
        assert status == 200, status
        status, token_doc = self.broker("POST", f"/broker/v1/pair/{doc['pair']}")
        assert status == 200 and token_doc["state"] == "approved", token_doc
        return token_doc["token"]

    def add_resource(self, rid="docker-a", address=ADDRESS, user="root", caps=None,
                     owner="*", allow=None, key=True, note="", login=None):
        resource = {
            "id": rid, "address": address, "user": user,
            "caps": caps or ["ssh:exec", "ssh:terminal", "ssh:transfer"],
            "owner": owner, "allow": allow or [], "note": note or rid,
        }
        if login is not None:
            resource["login"] = login
        if key:
            resource["key_pem"] = ("-----BEGIN OPENSSH PRIVATE KEY-----\n"
                                   "ZmFrZQ==\n-----END OPENSSH PRIVATE KEY-----\n")
        status, doc = self.admin("POST", "/admin/api/resource",
                                 {"action": "save", "resource": resource})
        assert status == 200, (status, doc)
        return doc["resource"]

    def mount(self, token, session="session-a", resource="docker-a", caps=None,
              approval=False):
        body = {"session": session, "resource": resource, "approval": approval}
        if caps is not None:
            body["caps"] = caps
        status, doc = self.broker("POST", "/broker/v1/mounts", body, token)
        assert status == 200, (status, doc)
        return doc


class BrokerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = BrokerFixture().start()
        cls.fx.add_resource("docker-a")

    @classmethod
    def tearDownClass(cls):
        cls.fx.stop()

    # -- basics ------------------------------------------------------------
    def test_01_health_is_public_and_carries_no_address(self):
        pid_path = os.path.join(self.fx.data, "broker.pid")
        self.assertTrue(os.path.exists(pid_path), "broker.pid is required for clean upgrades")
        with open(pid_path, encoding="ascii") as handle:
            self.assertEqual(int(handle.read().strip()), self.fx.proc.pid)
        status, doc = self.fx.broker("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["service"], "dsh-mu-ssh-p")
        self.assertNotIn("10.9.9.9", json.dumps(doc))

    def test_02_business_routes_require_a_token(self):
        for path in ("/broker/v1/whoami", "/broker/v1/resources", "/broker/v1/mounts?session=s"):
            status, doc = self.fx.broker("GET", path)
            self.assertEqual(status, 401, path)
            self.assertEqual(doc["error"]["code"], "unauthorized")
            self.assertTrue(doc["error"]["hint"])

    def test_03_pairing_issues_a_token_only_after_approval(self):
        status, doc = self.fx.broker("POST", "/broker/v1/pair", {"instance": "instance-b"})
        self.assertEqual(status, 200)
        self.assertEqual(doc["state"], "pending")
        code = doc["user_code"]
        self.assertRegex(code, r"^[A-Z2-9]{6}$")
        status, pending = self.fx.admin("GET", "/admin/api/state")
        self.assertEqual(status, 200)
        self.assertIn(code, [row["code"] for row in pending["pairs"]])
        status, still = self.fx.broker("POST", f"/broker/v1/pair/{doc['pair']}")
        self.assertEqual(still["state"], "pending")
        self.fx.admin("POST", "/admin/api/pair",
                      {"action": "approve", "pair": doc["pair"], "user": "bob", "trust": True})
        status, approved = self.fx.broker("POST", f"/broker/v1/pair/{doc['pair']}")
        self.assertEqual(approved["state"], "approved")
        token = approved["token"]
        status, who = self.fx.broker("GET", "/broker/v1/whoami", token=token)
        self.assertEqual(who["instance"], "instance-b")
        self.assertEqual(who["user"], "bob")
        # trusted instance re-pairs without a human
        status, again = self.fx.broker("POST", "/broker/v1/pair", {"instance": "instance-b"})
        self.assertEqual(again["state"], "approved")
        self.assertNotIn(token, json.dumps(again))  # a fresh token, not an echo

    def test_04_resources_hide_address_and_respect_ownership(self):
        token = self.fx.pair("instance-a", "alice")
        self.fx.add_resource("shared", note="共享构建机", caps=["ssh:exec"])
        self.fx.add_resource("alice-only", owner="alice", caps=["ssh:exec"])
        self.fx.add_resource("bob-only", owner="bob", caps=["ssh:exec"])
        status, doc = self.fx.broker("GET", "/broker/v1/resources", token=token)
        self.assertEqual(status, 200)
        ids = {row["id"]: row for row in doc["resources"]}
        self.assertIn("shared", ids)
        self.assertIn("alice-only", ids)
        self.assertNotIn("bob-only", ids)
        text = json.dumps(doc)
        self.assertNotIn("10.9.9.9", text)
        self.assertNotIn("root@", text)
        self.assertEqual(ids["shared"]["label"], "共享构建机")
        self.assertEqual(ids["shared"]["caps"], ["ssh:exec"])
        self.assertNotIn("address", ids["shared"])

    # -- gating ------------------------------------------------------------
    def test_05_exec_returns_stdout_stderr_exit_and_uses_key(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-exec")
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
            {"command": "printf 'dsh-mu-ssh ok\\n'; uname -s", "session": "session-exec"}, token)
        self.assertEqual(status, 200, doc)
        self.assertEqual(doc["exit"], 0)
        self.assertIn("FakeOS", doc["stdout"])
        argv = self.fx.ssh_argv()[-1]
        self.assertIn("-p", argv)
        self.assertIn("22", argv)
        self.assertIn("-i", argv)
        self.assertTrue(any(item.startswith("UserKnownHostsFile=") for item in argv))
        self.assertIn("BatchMode=yes", argv)
        self.assertEqual(argv[argv.index("--") + 1], "root@10.9.9.9")
        self.assertNotIn("10.9.9.9", json.dumps(doc))

    def test_06_missing_command_and_timeout_are_typed_errors(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-errors")
        status, doc = self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
                                     {"command": "  "}, token)
        self.assertEqual(status, 400)
        self.assertEqual(doc["error"]["code"], "missing_command")
        status, doc = self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
                                     {"command": "__sleep 3", "timeout_ms": 1000}, token)
        self.assertEqual(status, 504, doc)
        self.assertEqual(doc["error"]["code"], "timeout")
        self.assertTrue(doc["error"]["hint"])

    def test_07_approval_mount_requires_explicit_confirmation(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-approval", approval=True)
        path = f"/broker/v1/mounts/{mount['mount']}/ssh/exec"
        status, doc = self.fx.broker("POST", path, {"command": "echo hi"}, token)
        self.assertEqual(status, 403)
        self.assertEqual(doc["error"]["code"], "approval_required")
        status, doc = self.fx.broker("POST", path, {"command": "echo hi", "approved": True}, token)
        self.assertEqual(status, 200, doc)

    def test_08_capability_is_enforced_per_mount(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-caps", caps=["ssh:exec"])
        self.assertEqual(mount["caps"], ["ssh:exec"])
        status, doc = self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/ssh/terminal",
                                     {"op": "open"}, token)
        self.assertEqual(status, 403)
        self.assertEqual(doc["error"]["code"], "capability_denied")
        status, doc = self.fx.broker("POST", "/broker/v1/mounts", {
            "session": "session-caps", "resource": "docker-a", "caps": ["ssh:terminal"]}, token)
        self.assertEqual(status, 200)
        self.assertEqual(doc["caps"], ["ssh:terminal"])

    # -- sessions ----------------------------------------------------------
    def test_09_mounts_are_session_scoped_and_inherited_by_children(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-parent")
        status, doc = self.fx.broker("GET", "/broker/v1/mounts?session=session-other", token=token)
        self.assertEqual(doc["mounts"], [])
        status, doc = self.fx.broker(
            "GET", "/broker/v1/mounts?session=session-child&ancestors=session-parent", token=token)
        self.assertEqual(len(doc["mounts"]), 1)
        self.assertEqual(doc["mounts"][0]["mount"], mount["mount"])
        self.assertEqual(doc["mounts"][0]["inherited_from"], "session-parent")
        # revoking the parent makes the child's inherited mount disappear too
        status, _ = self.fx.broker("DELETE", f"/broker/v1/mounts/{mount['mount']}", token=token)
        self.assertEqual(status, 200)
        status, doc = self.fx.broker(
            "GET", "/broker/v1/mounts?session=session-child&ancestors=session-parent", token=token)
        self.assertEqual(doc["mounts"], [])

    def test_10_ttl_is_ignored_and_mounts_do_not_expire(self):
        token = self.fx.pair("instance-a", "alice")
        status, doc = self.fx.broker("POST", "/broker/v1/mounts", {
            "session": "session-ttl", "resource": "docker-a", "ttl": 999999}, token)
        self.assertEqual(doc["expires_in"], 0)
        self.assertEqual(doc["expires_at"], 0)
        status, doc = self.fx.broker("POST", "/broker/v1/mounts", {
            "session": "session-ttl", "resource": "docker-a", "ttl": 1}, token)
        self.assertEqual(doc["expires_in"], 0)
        status, listed = self.fx.broker(
            "GET", "/broker/v1/mounts?session=session-ttl", token=token)
        self.assertEqual(listed["mounts"][0]["expires_in"], 0)

    def test_10b_mount_is_reclaimed_when_access_is_removed(self):
        token = self.fx.pair("instance-a", "alice")
        self.fx.add_resource("access-res", caps=["ssh:exec"], owner="alice")
        mount = self.fx.mount(token, session="session-access", resource="access-res")
        self.fx.add_resource("access-res", caps=["ssh:exec"], owner="someone-else", key=False)
        status, listed = self.fx.broker(
            "GET", "/broker/v1/mounts?session=session-access", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(listed["mounts"], [])
        self.assertIn("mount.access_revoked", self.fx.audit_text())
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
            {"command": "true"}, token)
        self.assertEqual(status, 404)
        self.assertEqual(doc["error"]["code"], "no_such_mount")

    def test_11_unknown_mount_and_expired_token(self):
        token = self.fx.pair("instance-a", "alice")
        status, doc = self.fx.broker("POST", "/broker/v1/mounts/m-0000000000000000/ssh/exec",
                                     {"command": "true"}, token)
        self.assertEqual(status, 404)
        self.assertEqual(doc["error"]["code"], "no_such_mount")
        status, doc = self.fx.broker("GET", "/broker/v1/whoami", token="not-a-token")
        self.assertEqual(status, 401)

    # -- terminal / tunnel / files -----------------------------------------
    def test_12_interactive_terminal_roundtrip_and_revoke(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-terminal")
        base = f"/broker/v1/mounts/{mount['mount']}/ssh/terminal"
        status, opened = self.fx.broker("POST", base, {"op": "open"}, token)
        self.assertEqual(status, 200, opened)
        terminal = opened["id"]
        status, _ = self.fx.broker("POST", base, {"op": "write", "id": terminal,
                                                 "data": "hello\n"}, token)
        self.assertEqual(status, 200)
        deadline = time.time() + 10
        output = ""
        while time.time() < deadline and "line: hello" not in output:
            status, doc = self.fx.broker("POST", base, {"op": "read", "id": terminal,
                                                       "wait_ms": 500}, token)
            self.assertEqual(status, 200, doc)
            output += doc["output"]
            if not doc["alive"]:
                break
        self.assertIn("line: hello", output)
        status, _ = self.fx.broker("POST", base, {"op": "close", "id": terminal}, token)
        self.assertEqual(status, 200)
        status, doc = self.fx.broker("POST", base, {"op": "read", "id": terminal}, token)
        self.assertEqual(status, 404)
        status, doc = self.fx.broker("DELETE", f"/broker/v1/mounts/{mount['mount']}", token=token)
        self.assertEqual(status, 200)

    def test_13_tunnel_roundtrip_and_revoke_closes_it(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-tunnel")
        status, doc = self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/tunnel",
                                     {"session": "session-tunnel"}, token)
        self.assertEqual(status, 200, doc)
        port = doc["port"]
        self.assertNotIn("10.9.9.9", json.dumps(doc))
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(b"ping-through-tunnel")
            self.assertEqual(sock.recv(64), b"ping-through-tunnel")
        status, _ = self.fx.broker("DELETE", f"/broker/v1/mounts/{mount['mount']}", token=token)
        self.assertEqual(status, 200)
        deadline = time.time() + 5
        closed = False
        while time.time() < deadline and not closed:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    time.sleep(0.05)
            except OSError:
                closed = True
        self.assertTrue(closed, "tunnel listener survived unmount")

    def test_14_upload_and_download_roundtrip(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-files")
        payload = b"binary\x00payload\nwith lines\n"
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/upload",
            {"path": "/tmp/report.bin", "content_b64": base64.b64encode(payload).decode()}, token)
        self.assertEqual(status, 200, doc)
        self.assertEqual(doc["bytes"], len(payload))
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/upload",
            {"path": "/tmp/report.bin", "content_b64": base64.b64encode(b"x").decode()}, token)
        self.assertEqual(status, 409)
        self.assertEqual(doc["error"]["code"], "file_exists")
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/upload",
            {"path": "/tmp/report.bin", "content_b64": base64.b64encode(payload).decode(),
             "overwrite": True}, token)
        self.assertEqual(status, 200, doc)
        with open(os.path.join(self.fx.remote, "tmp/report.bin"), "rb") as handle:
            self.assertEqual(handle.read(), payload)
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/download",
            {"path": "/tmp/report.bin"}, token)
        self.assertEqual(status, 200, doc)
        self.assertEqual(base64.b64decode(doc["content_b64"]), payload)
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/download",
            {"path": "/tmp/report.bin", "max_bytes": 4}, token)
        self.assertEqual(status, 413)
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/download",
            {"path": "/tmp/missing"}, token)
        self.assertEqual(status, 502)

    # -- admin -------------------------------------------------------------
    def test_15_admin_verify_and_key_is_write_only(self):
        self.fx.add_resource("verify-me", key=True)
        status, doc = self.fx.admin("POST", "/admin/api/resource",
                                    {"action": "verify", "resource": {"id": "verify-me"}})
        self.assertEqual(status, 200, doc)
        self.assertTrue(doc["ok"])
        self.assertIn("dsh-mu-ssh ok", doc["stdout"])
        status, state = self.fx.admin("GET", "/admin/api/state")
        row = [item for item in state["resources"] if item["id"] == "verify-me"][0]
        self.assertTrue(row["has_key"])
        self.assertNotIn("PRIVATE KEY", json.dumps(state))
        key_path = os.path.join(self.fx.data, "keys", "verify-me")
        self.assertTrue(os.path.exists(key_path))
        self.assertEqual(os.stat(key_path).st_mode & 0o777, 0o600)

    def test_16_deleting_a_resource_revokes_its_mounts(self):
        token = self.fx.pair("instance-c", "carol")
        self.fx.add_resource("short-lived", owner="carol")
        mount = self.fx.mount(token, session="session-delete", resource="short-lived")
        status, doc = self.fx.admin("POST", "/admin/api/resource",
                                    {"action": "delete", "resource": {"id": "short-lived"}})
        self.assertEqual(status, 200, doc)
        self.assertGreaterEqual(doc["revoked"], 1)
        status, doc = self.fx.broker("GET", "/broker/v1/mounts?session=session-delete", token=token)
        self.assertEqual(doc["mounts"], [])

    def test_17_revoking_an_instance_kills_its_token(self):
        token = self.fx.pair("instance-d", "dave")
        self.fx.mount(token, session="session-revoke")
        status, _ = self.fx.admin("POST", "/admin/api/instance",
                                  {"action": "revoke", "instance": "instance-d"})
        self.assertEqual(status, 200)
        status, doc = self.fx.broker("GET", "/broker/v1/whoami", token=token)
        self.assertEqual(status, 401)
        status, doc = self.fx.broker("GET", "/broker/v1/mounts?session=session-revoke", token=token)
        self.assertEqual(status, 401)

    def test_18_audit_is_append_only_and_free_of_secrets(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-audit")
        self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
                       {"command": "TOP-SECRET-COMMAND", "session": "session-audit"}, token)
        self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/ssh/upload",
                       {"path": "/tmp/a.txt", "content_b64": base64.b64encode(b"x" * 7).decode()},
                       token)
        status, doc = self.fx.admin("GET", "/admin/api/audit?limit=200")
        self.assertEqual(status, 200)
        text = self.fx.audit_text()
        for kind in ("ssh.exec", "ssh.upload", "mount", "pair.approved"):
            self.assertIn(kind, text)
        self.assertNotIn("TOP-SECRET-COMMAND", text)
        self.assertNotIn("10.9.9.9", text)
        self.assertNotIn(token, text)
        self.assertNotIn("ssh:", json.dumps([row.get("address") for row in doc["events"]]))
        exec_rows = [row for row in doc["events"] if row.get("kind") == "ssh.exec"]
        self.assertTrue(exec_rows)
        self.assertIn("seconds", exec_rows[0])
        self.assertIn("command_bytes", exec_rows[0])
        self.assertGreater(exec_rows[0]["command_bytes"], 0)

    def test_19_unknown_route_has_actionable_json_error(self):
        token = self.fx.pair("instance-a", "alice")
        status, doc = self.fx.broker("GET", "/broker/v1/nope", token=token)
        self.assertEqual(status, 404)
        self.assertEqual(doc["error"]["code"], "no_route")
        self.assertIn("protocol", doc["error"]["hint"])

    def test_20_two_sockets_page_and_gateway_token(self):
        # Both sockets exist, are sockets, and are 0660.
        for path in (self.fx.api_socket, self.fx.admin_socket):
            info = os.stat(path)
            self.assertTrue(stat.S_ISSOCK(info.st_mode), path)
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o660, path)

        # The gateway proxies /ext/<name>/ to the admin socket root: the page
        # lives at "/" and every API call is relative.
        for path in ("/", "/index.html", "/admin"):
            status, doc = self.fx.admin("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn("SSH 资源", doc["raw"], path)
            self.assertIn("const API = 'admin/api'", doc["raw"])
            self.assertNotIn("fetch('/", doc["raw"])
            self.assertNotIn("X-DSHMU-Admin", doc["raw"])

        # "/admin/" must redirect relatively so the page's base stays correct.
        status, headers, _doc = request_ex(self.fx.admin_socket, "GET", "/admin/")
        self.assertEqual(status, 302)
        self.assertEqual(headers.get("Location"), "../admin")

        # The admin API is gated by the per-extension gateway token.
        status, doc = self.fx.admin("GET", "/admin/api/state", ext_token="")
        self.assertEqual(status, 401)
        self.assertEqual(doc["error"]["code"], "ext_token_required")
        status, doc = self.fx.admin("GET", "/admin/api/state", ext_token="wrong")
        self.assertEqual(status, 401)
        status, doc = self.fx.admin("GET", "/admin/api/state")
        self.assertEqual(status, 200)
        self.assertIn("resources", doc)
        self.assertEqual(doc["sockets"]["api"], self.fx.api_socket)
        self.assertEqual(doc["sockets"]["admin"], self.fx.admin_socket)

        # The instance-facing socket has no admin surface at all.
        for path in ("/", "/admin", "/admin/api/state"):
            status, doc = self.fx.broker("GET", path)
            self.assertEqual(status, 404, path)
            self.assertEqual(doc["error"]["code"], "no_route", path)

    def test_22_cli_reaches_the_admin_socket(self):
        cli = os.path.join(EXT_DIR, "cli")
        result = subprocess.run([sys.executable, cli, "health"], capture_output=True,
                                text=True, env=self.fx.env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("dsh-mu-ssh-p", result.stdout)
        result = subprocess.run([sys.executable, cli, "resource", "list"], capture_output=True,
                                text=True, env=self.fx.env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ID", result.stdout)
        self.fx.add_resource("cli-key", key=False)
        result = subprocess.run([sys.executable, cli, "resource", "register-key",
                                 "--id", "cli-key", "--password-stdin"],
                                input="s3cret-cli\n", capture_output=True, text=True,
                                env=self.fx.env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已注册密钥", result.stdout)

    def test_23_register_key_bootstraps_without_storing_password(self):
        self.fx.add_resource("nokey", key=False)
        # A saved resource without a key is allowed; bootstrap needs a password.
        status, doc = self.fx.admin("POST", "/admin/api/resource",
                                    {"action": "register_key", "resource": {"id": "nokey"}})
        self.assertEqual(status, 400)
        self.assertEqual(doc["error"]["code"], "password_required")
        # The fake ssh/keygen make the full bootstrap succeed.
        status, doc = self.fx.admin("POST", "/admin/api/resource",
                                    {"action": "register_key", "resource": {"id": "nokey"},
                                     "password": "s3cret-bootstrap"})
        self.assertEqual(status, 200, doc)
        self.assertTrue(doc["resource"]["has_key"])
        self.assertTrue(doc["fingerprint"].startswith("SHA256:fake"))
        key_path = os.path.join(self.fx.data, "keys", "nokey")
        self.assertEqual(stat.S_IMODE(os.stat(key_path).st_mode), 0o600)
        with open(key_path, encoding="utf-8") as handle:
            self.assertIn("BEGIN OPENSSH PRIVATE KEY", handle.read())
        # The password never lands anywhere in the extension data.
        for root, _dirs, files in os.walk(self.fx.data):
            for name in files:
                path = os.path.join(root, name)
                with open(path, "rb") as handle:
                    self.assertNotIn(b"s3cret-bootstrap", handle.read(), path)
        # Re-registering without force is refused before any password use.
        status, doc = self.fx.admin("POST", "/admin/api/resource",
                                    {"action": "register_key", "resource": {"id": "nokey"},
                                     "password": "x"})
        self.assertEqual(status, 409)
        self.assertEqual(doc["error"]["code"], "key_exists")
        # The key dialog's "重新生成" sends force=true; the old managed line is
        # replaced (the fake ssh accepts the removal command).
        first_comment = doc.get("key_comment") or ""
        first = self.fx.admin("GET", "/admin/api/state")[1]
        first_row = next(row for row in first["resources"] if row["id"] == "nokey")
        self.assertEqual(first_row["key_origin"], "dsh-mu")
        self.assertTrue(first_row["key_comment"].startswith("dsh-mu:nokey:"))
        self.assertGreater(first_row["key_created_at"], 0)
        import time as _time
        _time.sleep(1.05)
        status, rotated = self.fx.admin("POST", "/admin/api/resource",
                                        {"action": "register_key", "resource": {"id": "nokey"},
                                         "password": "s3cret-bootstrap", "force": True})
        self.assertEqual(status, 200, rotated)
        self.assertTrue(rotated["replaced"])
        self.assertTrue(rotated["old_removed"])
        self.assertNotEqual(rotated["resource"]["key_comment"], first_row["key_comment"])

    def test_24_admin_page_follows_ext_ui_v1(self):
        with open(os.path.join(EXT_DIR, "admin", "index.html"), encoding="utf-8") as handle:
            source = handle.read()
        # A form: host chrome, kit stylesheet, protocol, page switching.
        self.assertIn('/mu-static/ext-kit/1.css', source)
        self.assertIn('dshmu:ready', source)
        self.assertIn('dshmu:init', source)
        self.assertIn('dshmu:navigate', source)
        self.assertIn('dshmu:toast', source)
        self.assertNotIn(':root {', source)
        self.assertNotIn('--bg:', source)
        # Key dialog feature remains.
        self.assertIn('data-act="key"', source)
        self.assertIn("重新生成密钥", source)
        self.assertIn('id="key-password"', source)
        self.assertIn("测试成功", source)
        self.assertIn("register_key", source)
        # Login-after-connect input (UI + advanced JSON).
        self.assertIn("登录后进入", source)
        self.assertIn('id="f-login-terminal"', source)
        self.assertIn('id="f-login-map"', source)
        self.assertIn('id="f-login-json"', source)
        self.assertIn("su - {target}", source)
        self.assertIn("docker exec -it {target}", source)
        # The old row-level test/one-click buttons are gone.
        self.assertNotIn('data-act="verify"', source)
        self.assertNotIn("一键注册密钥", source)
        self.assertNotIn('height:100vh', source)

    def test_20b_user_api_is_read_only(self):
        status, _headers, doc = request_ex(self.fx.admin_socket, "GET", "/u/health")
        self.assertEqual(status, 200, doc)
        self.assertTrue(doc.get("user"))
        status, _headers, doc = request_ex(
            self.fx.admin_socket, "GET", "/u/resources",
            extra_headers={"X-DSH-MU-Principal": "alice"})
        self.assertEqual(status, 200, doc)
        ids = [row["id"] for row in doc["resources"]]
        self.assertIn("docker-a", ids)
        for row in doc["resources"]:
            self.assertNotIn("address", row)
            self.assertNotIn("key_fingerprint", row)

    def test_20c_mount_approval_toggles_without_remounting(self):
        token = self.fx.pair("instance-a", "alice")
        mount = self.fx.mount(token, session="session-approval", approval=False)
        route = f"/broker/v1/mounts/{mount['mount']}/approval"
        status, doc = self.fx.broker("POST", route, {"approval": True}, token)
        self.assertEqual(status, 200, doc)
        self.assertTrue(doc["approval"])
        status, denied = self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
                                        {"command": "true"}, token)
        self.assertEqual(status, 403, denied)
        self.assertEqual(denied["error"]["code"], "approval_required")
        status, doc = self.fx.broker("POST", route, {"approval": False}, token)
        self.assertEqual(status, 200, doc)
        self.assertFalse(doc["approval"])
        status, allowed = self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
                                         {"command": "true", "approved": True}, token)
        self.assertEqual(status, 200, allowed)

    def test_20d_login_wraps_terminal_and_exec(self):
        token = self.fx.pair("instance-a", "alice")
        login = {
            "terminal": "su - {target}",
            "exec": "su - {target} -c {command}",
            "map": {"instance-a": "naniad", "": "root"},
        }
        self.fx.add_resource("login-box", caps=["ssh:exec", "ssh:terminal"], login=login)
        mount = self.fx.mount(token, session="session-login", resource="login-box",
                              caps=["ssh:exec", "ssh:terminal"])
        before = len(self.fx.ssh_argv())
        status, opened = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/terminal", {"op": "open"}, token)
        self.assertEqual(status, 200, opened)
        for _ in range(100):
            if len(self.fx.ssh_argv()) > before:
                break
            time.sleep(0.02)
        self.assertEqual(self.fx.ssh_argv()[-1][-1], "su - naniad")
        self.fx.broker("POST", f"/broker/v1/mounts/{mount['mount']}/ssh/terminal",
                       {"op": "close", "id": opened["id"]}, token)
        status, result = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mount['mount']}/ssh/exec",
            {"command": "id -u"}, token)
        self.assertEqual(status, 200, result)
        argv = self.fx.ssh_argv()[-1]
        self.assertEqual(argv[argv.index("--") + 1], "root@10.9.9.9")
        self.assertIn("su - naniad -c", argv[-1])
        self.assertIn("id -u", argv[-1])

    def test_20e_login_map_default_null_and_no_map(self):
        token = self.fx.pair("instance-a", "alice")
        # explicit null denies even though a default exists
        self.fx.add_resource("login-deny", caps=["ssh:terminal"], login={
            "terminal": "su - {target}", "map": {"instance-a": None, "": "root"},
        })
        denied = self.fx.mount(token, session="session-deny", resource="login-deny",
                               caps=["ssh:terminal"])
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{denied['mount']}/ssh/terminal", {"op": "open"}, token)
        self.assertEqual(status, 403, doc)
        self.assertEqual(doc["error"]["code"], "login_denied")
        # no map => target is the instance name
        self.fx.add_resource("login-none", caps=["ssh:terminal"], login={"terminal": "su - {target}"})
        mounted = self.fx.mount(token, session="session-none", resource="login-none",
                                caps=["ssh:terminal"])
        before = len(self.fx.ssh_argv())
        status, opened = self.fx.broker(
            "POST", f"/broker/v1/mounts/{mounted['mount']}/ssh/terminal", {"op": "open"}, token)
        self.assertEqual(status, 200, opened)
        for _ in range(100):
            if len(self.fx.ssh_argv()) > before:
                break
            time.sleep(0.02)
        self.assertEqual(self.fx.ssh_argv()[-1][-1], "su - instance-a")
        self.fx.broker("POST", f"/broker/v1/mounts/{mounted['mount']}/ssh/terminal",
                       {"op": "close", "id": opened["id"]}, token)

    def test_20f_login_is_validated_on_save(self):
        base = {"terminal": "su - {target}", "exec": "su - {target} -c {command}"}
        status, doc = self.fx.admin("POST", "/admin/api/resource", {
            "action": "save",
            "resource": {"id": "bad-no-exec", "address": "10.9.9.9:22", "user": "root",
                         "caps": ["ssh:exec"], "login": {"terminal": base["terminal"]}},
        })
        self.assertEqual(status, 400, doc)
        self.assertEqual(doc["error"]["code"], "bad_login_exec")
        status, doc = self.fx.admin("POST", "/admin/api/resource", {
            "action": "save",
            "resource": {"id": "bad-placeholder", "address": "10.9.9.9:22", "user": "root",
                         "caps": ["ssh:exec"], "login": {**base, "terminal": "su - {who}"}},
        })
        self.assertEqual(status, 400, doc)
        self.assertEqual(doc["error"]["code"], "bad_login_placeholder")
        # admin view carries the validated login back
        saved = self.fx.add_resource("login-saved", caps=["ssh:terminal"],
                                     login={"terminal": "su - {target}"})
        self.assertEqual(saved["login"]["terminal"], "su - {target}")

    def test_21_mount_token_is_a_scoped_capability(self):
        token = self.fx.pair("instance-a", "alice")
        first = self.fx.mount(token, session="session-token-a")
        second = self.fx.mount(token, session="session-token-b")
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{first['mount']}/ssh/exec",
            {"command": "printf 'dsh-mu-ssh ok\\n'"}, first["token"])
        self.assertEqual(status, 200, doc)
        status, doc = self.fx.broker(
            "POST", f"/broker/v1/mounts/{second['mount']}/ssh/exec",
            {"command": "printf 'dsh-mu-ssh ok\\n'"}, first["token"])
        self.assertEqual(status, 403)
        self.assertEqual(doc["error"]["code"], "not_your_mount")


class StartupTest(unittest.TestCase):
    """The broker must wait for the platform's socket mounts before binding."""

    def test_waits_until_the_platform_mounts_the_directories(self):
        sys.path.insert(0, P_DIR)
        from broker import wait_for_socket_dirs  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            paths = [os.path.join(tmp, "api", "api.sock"),
                     os.path.join(tmp, "admin", "admin.sock")]
            def create():
                time.sleep(0.2)
                os.makedirs(os.path.dirname(paths[0]), exist_ok=True)
                os.makedirs(os.path.dirname(paths[1]), exist_ok=True)
            thread = threading.Thread(target=create)
            thread.start()
            try:
                self.assertTrue(wait_for_socket_dirs(paths, timeout_s=2, retry_s=0.05))
            finally:
                thread.join()

    @unittest.skipIf(os.path.isdir("/run/dsh-mu-ext/api"),
                     "platform socket mounts are present on this host")
    def test_reports_missing_platform_socket_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("DSHMU_EXT_")}
            env.update({
                "DSHMU_EXT_DATA": os.path.join(tmp, "data"),
                "DSHMU_EXT_ROOT": EXT_DIR,
                "DSHMU_EXT_SOCKET_WAIT_S": "0.2",
                "DSHMU_EXT_SOCKET_RETRY_S": "0.05",
            })
            env.pop("DSHMU_EXT_ALLOW_DEFAULT_SOCKETS", None)
            done = subprocess.run([sys.executable, "broker.py"], cwd=P_DIR, env=env,
                                  capture_output=True, text=True, timeout=10)
            output = (done.stdout or "") + (done.stderr or "")
            self.assertNotEqual(done.returncode, 0, output)
            self.assertIn("no platform socket path", output)
            self.assertIn("manifest socket values are declarations", output)

    def test_exits_nonzero_when_directories_never_appear(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                **os.environ,
                "DSHMU_EXT_DATA": os.path.join(tmp, "data"),
                "DSHMU_EXT_ROOT": EXT_DIR,
                "DSHMU_EXT_API_SOCK": os.path.join(tmp, "missing", "api", "api.sock"),
                "DSHMU_EXT_ADMIN_SOCK": os.path.join(tmp, "missing", "admin", "admin.sock"),
                "DSHMU_EXT_SOCKET_WAIT_S": "0.2",
                "DSHMU_EXT_SOCKET_RETRY_S": "0.05",
            }
            done = subprocess.run([sys.executable, "broker.py"], cwd=P_DIR, env=env,
                                  capture_output=True, text=True, timeout=10)
            output = (done.stdout or "") + (done.stderr or "")
            self.assertNotEqual(done.returncode, 0, output)
            self.assertIn("socket directories", output)
            self.assertIn("exiting with status 1", output)


class LifecycleTest(unittest.TestCase):
    """The broker must be single-instance and must kill its SSH children."""

    def _env(self, root: str) -> dict:
        return {
            **os.environ,
            "DSHMU_EXT_DATA": os.path.join(root, "data"),
            "DSHMU_EXT_ROOT": EXT_DIR,
            "DSHMU_EXT_API_SOCK": os.path.join(root, "sock", "api.sock"),
            "DSHMU_EXT_ADMIN_SOCK": os.path.join(root, "sock", "admin.sock"),
            "DSHMU_SSH_BIN": FAKE_SSH,
            "DSHMU_SSH_KEYGEN": FAKE_KEYGEN,
            "DSHMU_EXT_SOCKET_WAIT_S": "5",
            "DSHMU_EXT_SOCKET_RETRY_S": "0.1",
        }

    def test_second_broker_exits_and_sigterm_reaps(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "sock"))
            env = self._env(root)
            api = env["DSHMU_EXT_API_SOCK"]
            first = subprocess.Popen([sys.executable, os.path.join(P_DIR, "broker.py")],
                                     env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True)
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and not os.path.exists(api):
                    time.sleep(0.05)
                self.assertTrue(os.path.exists(api), "first broker did not bind")
                second = subprocess.run([sys.executable, os.path.join(P_DIR, "broker.py")],
                                        env=env, capture_output=True, text=True, timeout=10)
                output = (second.stdout or "") + (second.stderr or "")
                self.assertEqual(second.returncode, 0, output)
                self.assertIn("another broker is already running", output)
                self.assertTrue(os.path.exists(api), "second broker must not steal the socket")
            finally:
                first.send_signal(signal.SIGTERM)
                try:
                    first.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    first.kill()
                    first.wait(timeout=3)
            if first.stdout is not None:
                first.stdout.close()
            self.assertEqual(first.returncode, 0, "SIGTERM should exit 0")
            self.assertFalse(os.path.exists(os.path.join(root, "data", "broker.pid")),
                             "pid file must be removed on shutdown")

    def test_kill_all_reaps_a_tracked_child(self):
        sys.path.insert(0, P_DIR)
        from transport import Transport  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as root:
            transport = Transport(os.path.join(root, "known_hosts"))
            result = {}

            def run_child():
                try:
                    result["done"] = transport._run(["sh", "-c", "sleep 30"], timeout=20)
                except Exception as exc:  # noqa: BLE001
                    result["error"] = exc

            thread = threading.Thread(target=run_child)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    with transport._children_lock:
                        if transport._children:
                            break
                    time.sleep(0.02)
                with transport._children_lock:
                    self.assertEqual(len(transport._children), 1, "child was not tracked")
                transport.kill_all()
                thread.join(timeout=5)
                self.assertFalse(thread.is_alive(), "killed child did not return")
                with transport._children_lock:
                    self.assertEqual(transport._children, {})
                self.assertNotIn("error", result)
            finally:
                transport.kill_all()


class SshFailureTest(unittest.TestCase):
    def test_classifies_network_auth_and_host_key(self):
        sys.path.insert(0, P_DIR)
        from transport import classify_ssh_failure  # noqa: PLC0415
        net = classify_ssh_failure("ssh: connect to host 192.168.13.70 port 22: Host is unreachable")
        self.assertEqual(net.code, "ssh_unreachable")
        auth = classify_ssh_failure("root@192.168.13.70: Permission denied (publickey,password).")
        self.assertEqual(auth.code, "ssh_auth_failed")
        key = classify_ssh_failure("Host key verification failed.")
        self.assertEqual(key.code, "ssh_host_key")
        self.assertIsNone(classify_ssh_failure("df: /: No space left on device"))


class MountIdleTest(unittest.TestCase):
    def test_idle_reaping_is_off_by_default_and_opt_in(self):
        sys.path.insert(0, P_DIR)
        import common  # noqa: PLC0415
        import store as store_module  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as root:
            common.ensure_private_dir(root)
            old_auto = store_module.AUTO_PAIR
            old_idle = store_module.IDLE_TTL_DEFAULT
            store_module.AUTO_PAIR = True
            try:
                store = store_module.Store(store_module.Paths(data=root))
                store.save_resource({
                    "id": "idle-res", "address": "10.9.9.9:22", "user": "root",
                    "caps": ["ssh:exec"], "owner": "*", "allow": [],
                })
                pair = store.create_pair("dainan", "")
                mount = store.add_mount({"kind": "session", "instance": "dainan",
                                         "user": "dainan", "label": ""},
                                        {"session": "s-idle", "resource": "idle-res"})
                with store._lock:
                    store._state["mounts"][mount["mount"]]["last_used"] = common.now() - 3600
                    store._save_state()
                store_module.IDLE_TTL_DEFAULT = 0
                self.assertEqual(store.prune(), [])
                self.assertIn(mount["mount"], store._state["mounts"])
                store_module.IDLE_TTL_DEFAULT = 60
                removed = store.prune()
                self.assertEqual([row["mount"] for row in removed], [mount["mount"]])
                self.assertNotIn(mount["mount"], store._state["mounts"])
                self.assertTrue(pair["token"])
            finally:
                store_module.AUTO_PAIR = old_auto
                store_module.IDLE_TTL_DEFAULT = old_idle


class AutoPairTest(unittest.TestCase):
    def test_legacy_star_identity_is_migrated_to_the_instance(self):
        sys.path.insert(0, P_DIR)
        import common  # noqa: PLC0415
        import store as store_module  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as root:
            common.ensure_private_dir(root)
            common.write_private(os.path.join(root, "state.json"), common.dumps({
                "tokens": {"d1": {"instance": "dainan", "user": "*", "expires": 0}},
                "mounts": {"m-1": {"instance": "dainan", "user": "*", "resource": "r"}},
                "instances": {"dainan": {"user": "*", "trusted": True}},
                "pairs": {}, "mount_tokens": {},
            }) + b"\n")
            old = store_module.AUTO_PAIR
            store_module.AUTO_PAIR = True
            try:
                store = store_module.Store(store_module.Paths(data=root))
                self.assertEqual(store._state["tokens"]["d1"]["user"], "dainan")
                self.assertEqual(store._state["mounts"]["m-1"]["user"], "dainan")
                self.assertEqual(store._state["instances"]["dainan"]["user"], "dainan")
            finally:
                store_module.AUTO_PAIR = old

    def test_owner_and_allow_use_the_instance_identity(self):
        sys.path.insert(0, P_DIR)
        import common  # noqa: PLC0415
        import store as store_module  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as root:
            common.ensure_private_dir(root)
            old = store_module.AUTO_PAIR
            store_module.AUTO_PAIR = True
            try:
                store = store_module.Store(store_module.Paths(data=root))
                store.save_resource({
                    "id": "owned", "address": "10.9.9.9:22", "user": "root",
                    "caps": ["ssh:exec"], "owner": "dainan", "allow": [],
                })
                store.save_resource({
                    "id": "allowed", "address": "10.9.9.9:22", "user": "root",
                    "caps": ["ssh:exec"], "owner": "wenzhaoxing", "allow": ["dainan"],
                })
                store.save_resource({
                    "id": "other", "address": "10.9.9.9:22", "user": "root",
                    "caps": ["ssh:exec"], "owner": "wenzhaoxing", "allow": [],
                })
                dainan = store.create_pair("dainan", "dainan")
                wenzhaoxing = store.create_pair("wenzhaoxing", "wenzhaoxing")
                self.assertEqual(dainan["user"], "dainan")
                self.assertEqual(wenzhaoxing["user"], "wenzhaoxing")
                dainan_ids = {row["id"] for row in store.visible_resources("dainan")}
                self.assertEqual(dainan_ids, {"owned", "allowed"})
                wenzhaoxing_ids = {row["id"] for row in store.visible_resources("wenzhaoxing")}
                self.assertEqual(wenzhaoxing_ids, {"allowed", "other"})
            finally:
                store_module.AUTO_PAIR = old

    def test_store_admits_new_instance_without_a_pending_pair(self):
        sys.path.insert(0, P_DIR)
        import common  # noqa: PLC0415
        import store as store_module  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as root:
            common.ensure_private_dir(root)
            old = store_module.AUTO_PAIR
            store_module.AUTO_PAIR = True
            try:
                store = store_module.Store(store_module.Paths(data=root))
                result = store.create_pair("instance-auto", "auto")
                self.assertEqual(result["state"], "approved")
                self.assertTrue(result["trusted"])
                self.assertEqual(result["user"], "instance-auto")
                self.assertTrue(result["token"])
                self.assertEqual(result["expires_in"], 0)
                identity = store.resolve_token(result["token"])
                self.assertEqual(identity["kind"], "session")
                self.assertEqual(identity["user"], "instance-auto")
                self.assertEqual(store.pending_pairs(), [])
                rows = {row["instance"]: row for row in store.instances()}
                self.assertTrue(rows["instance-auto"]["trusted"])
                self.assertEqual(rows["instance-auto"]["user"], "instance-auto")
            finally:
                store_module.AUTO_PAIR = old


class RealSshClientTest(unittest.TestCase):
    """The broker's argv must be accepted by the real OpenSSH client.

    ``ssh -G`` parses the whole option set and prints the effective config
    without connecting, which catches option typos the fake ssh cannot.
    """

    def test_password_argv_is_accepted_and_has_no_key(self):
        ssh = shutil.which("ssh")
        if not ssh:
            self.skipTest("no ssh client on this machine")
        sys.path.insert(0, P_DIR)
        from transport import SshTarget, Transport  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            transport = Transport(os.path.join(tmp, "known_hosts"), ssh_binary=ssh)
            target = SshTarget(host="127.0.0.1", port=2222, user="root", key_file="/tmp/should-not-appear")
            argv = transport.base_argv(target, password=True) + ["-G", target.destination()]
            result = subprocess.run(argv, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            for line in ("batchmode no", "numberofpasswordprompts 1",
                         "preferredauthentications password,keyboard-interactive",
                         "pubkeyauthentication false"):
                self.assertIn(line, result.stdout)
            self.assertNotIn("identityfile /tmp/should-not-appear", result.stdout)

    def test_option_set_is_accepted(self):
        ssh = shutil.which("ssh")
        if not ssh:
            self.skipTest("no ssh client on this machine")
        sys.path.insert(0, P_DIR)
        from transport import SshTarget, Transport  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            key = os.path.join(tmp, "id_test")
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key],
                           check=True, capture_output=True)
            transport = Transport(os.path.join(tmp, "known_hosts"), ssh_binary=ssh)
            target = SshTarget(host="127.0.0.1", port=2222, user="root", key_file=key)
            argv = transport.base_argv(target) + ["-G", target.destination()]
            result = subprocess.run(argv, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            for line in ("port 2222", "user root", "hostname 127.0.0.1", "batchmode yes",
                         "identitiesonly yes", f"identityfile {key}",
                         "stricthostkeychecking accept-new"):
                self.assertIn(line, result.stdout)


class ContractTest(unittest.TestCase):
    """The plugin half and the broker half must agree on one wire contract."""

    def test_manifest_and_protocol_agree(self):
        with open(os.path.join(EXT_DIR, "manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
        # dsh-mu >= 0.39: no TCP ports, two unix sockets instead.
        self.assertEqual(manifest["service"], {
            "kind": "jail", "socket": "/run/dsh-mu/ssh/api.sock",
            "entry": "/opt/ext/p/broker.py",
            "after": ["dsh-mu-gateway", "dsh-mud"],
        })
        self.assertEqual(manifest["admin"]["socket"], "/run/dsh-mu/ssh/admin.sock")
        self.assertEqual(manifest["admin"]["url"], "/ext/ssh/")
        self.assertTrue(manifest["user_api"])
        self.assertEqual(manifest["risk"], "high")
        self.assertEqual(manifest["plugin"], {"dir": "plugin"})
        self.assertEqual(manifest["limits"], {
            "max_sessions": 16, "idle_timeout_s": 0, "max_ssh_children": 32,
        })
        self.assertNotIn("port", json.dumps(manifest["service"]))
        self.assertNotIn("port", json.dumps(manifest["admin"]))
        self.assertEqual(manifest["requires"]["dsh-mu"], ">=0.96")
        self.assertEqual(manifest["requires"]["ext-ui"], 1)
        self.assertEqual(manifest["admin"]["ui"], {"kit": 1, "chrome": "host"})
        self.assertEqual(manifest["admin"]["nav"], {"label": "SSH 资源", "icon": "terminal", "order": 10})
        self.assertEqual([page["id"] for page in manifest["admin"]["pages"]],
                         ["resources", "access", "audit", "doctor"])
        self.assertEqual(manifest["admin"]["pages"][0]["default"], True)
        self.assertEqual(manifest["version"], "2.1.4")

    def test_admin_page_uses_relative_urls_only(self):
        page = os.path.join(EXT_DIR, "admin", "index.html")
        with open(page, encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("const API = 'admin/api'", source)
        self.assertIn("fetch(`${API}/${tail}`", source)
        self.assertNotIn("fetch('/", source)
        self.assertNotIn("fetch(\"/", source)
        self.assertNotIn("http://127.0.0.1", source)
        self.assertNotIn("X-DSHMU-Admin", source)
        self.assertNotIn("admin_token_required", source)
        for tail in re.findall(r"api\('(?:GET|POST|DELETE)', '([^']*)'", source):
            self.assertFalse(tail.startswith("/"), tail)
            self.assertFalse(tail.startswith("admin/api"), tail)

    def test_plugin_uses_the_same_routes_and_limits(self):
        protocol = os.path.join(EXT_DIR, "dsh", "src", "protocol.js")
        broker = os.path.join(P_DIR, "broker.py")
        if not os.path.exists(protocol):
            self.skipTest("dsh plugin sources not present")
        with open(protocol, encoding="utf-8") as handle:
            source = handle.read()
        with open(broker, encoding="utf-8") as handle:
            broker_source = handle.read()
        routes = set(re.findall(r"'(/broker/v1/[^']*)'", source))
        self.assertTrue(routes, "protocol.js declares no routes")
        for route in routes:
            self.assertIn(route, broker_source, f"{route} is missing from broker.py")
        sys.path.insert(0, P_DIR)
        import common  # noqa: PLC0415 - the broker's own constants module
        found = dict(re.findall(r"export const (\w+) = (\d+);", source))
        self.assertTrue(found, "protocol.js declares no numeric limits")
        for name, value in found.items():
            self.assertTrue(hasattr(common, name), f"{name} is missing from p/common.py")
            self.assertEqual(getattr(common, name), int(value),
                             f"limit {name} drifted between protocol.js and common.py")


if __name__ == "__main__":
    unittest.main(verbosity=2)
