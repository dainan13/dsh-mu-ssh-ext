#!/usr/bin/env python3
"""Service P for the dsh-mu SSH extension — a jailed, host-side broker.

Trust split (docs/18-跨端插件与资源代理.md):

* the **instance** (and the model) only ever learns a resource *name*, its
  capabilities and a short-lived instance token;
* real addresses and SSH private keys stay in this appliance's data directory;
* every action is authorised against a **session-scoped mount** stored here, so
  "only what the panel mounted works" is enforced on the trusted side;
* the audit trail is append-only on the host, outside the instance's reach.

Endpoints and their payloads are documented in ``docs/protocol.md``.  The
plugin half lives in ``dsh/`` and is the only intended client.

Transports (dsh-mu >= 0.39): the appliance listens on **two unix sockets**, not
on any TCP port:

  /run/dsh-mu-ext/api/api.sock      instances only (the platform binds the api
                                    directory read-only into every instance)
  /run/dsh-mu-ext/admin/admin.sock  the gateway's /ext/<name>/ proxy only; the
                                    directory is never mounted into instances

The gateway answers with ``X-DSH-MU-Ext-Token``; it must equal the token the
platform wrote to ``<data>/admin.token``.  No instance can reach the admin
socket, so the config API needs no user-supplied token anymore.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import contextlib
import fcntl
import signal
import socketserver
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import common
from common import (
    ADMIN_SOCKET, API_SOCKET, LEGACY_ADMIN_SOCKET, LEGACY_API_SOCKET, CAP_EXEC, CAP_TERMINAL, CAP_TRANSFER, EXT_TOKEN_HEADER,
    EXEC_DEFAULT_TIMEOUT_MS, EXEC_MAX_TIMEOUT_MS, FILE_MAX_BYTES, MAX_BODY_BYTES,
    MAX_COMMAND_BYTES, MAX_TERMINALS_PER_MOUNT, PLUGIN_HEADER, SERVICE, SOCKET_MODE, shell_quote,
    TERMINAL_WAIT_MAX_MS, VERSION, BrokerError, clamp, dumps, ensure_private_dir, log,
    parse_hostport,
)
from store import Paths, Store
from transport import SshTarget, Transport, TerminalSession, TunnelHandle

MOUNT_PATH = re.compile(r"^/broker/v1/mounts/([\w.-]{4,64})(/ssh/(?:exec|terminal|upload|download)|/tunnel|/approval)?$")
PAIR_PATH = re.compile(r"^/broker/v1/pair/([\w.-]{4,64})$")


# --------------------------------------------------------------------- helpers
class App:
    """Owns persistent state, live SSH resources and their lifecycles."""

    def __init__(self, paths: Paths, ext_dir: str, api_socket: str, admin_socket: str):
        self.paths = paths
        self.ext_dir = ext_dir
        self.api_socket = api_socket
        self.admin_socket = admin_socket
        self.store = Store(paths)
        self.transport = Transport(paths.known_hosts)
        self.live: dict[str, dict] = {}
        self.lock = threading.RLock()
        self.started = time.time()
        self.stop = threading.Event()
        self.janitor = threading.Thread(target=self._janitor, name="broker-janitor", daemon=True)
        self.janitor.start()
        self._ensure_known_hosts()

    # ------------------------------------------------------------- lifecycle
    def _ensure_known_hosts(self) -> None:
        path = self.paths.known_hosts
        if not os.path.exists(path):
            common.write_private(path, b"")

    def _janitor(self) -> None:
        while not self.stop.wait(20):
            try:
                for entry in self.store.prune():
                    self.close_live(entry.get("mount") or "")
            except Exception as exc:  # noqa: BLE001 - a janitor must never die
                log(f"janitor error: {exc}")

    def shutdown(self) -> None:
        """Stop the janitor, kill every SSH child, then close live sessions.

        The platform sends SIGTERM and expects the whole cgroup to go away; a
        child ssh left behind is what turns into an orphan after a restart.
        """
        self.stop.set()
        try:
            self.transport.kill_all()
        except Exception as exc:  # noqa: BLE001 - shutdown must continue
            log(f"transport shutdown error: {exc}")
        with self.lock:
            for mount_id in list(self.live):
                self.close_live(mount_id)
            self.live.clear()
        try:
            self.janitor.join(timeout=2)
        except RuntimeError:
            pass
        try:
            self.transport.kill_all()
        except Exception as exc:  # noqa: BLE001
            log(f"transport shutdown error: {exc}")

    # ----------------------------------------------------------- live mounts
    def live_for(self, mount_id: str) -> dict:
        with self.lock:
            slot = self.live.get(mount_id)
            if slot is None:
                slot = {"terminals": {}, "tunnels": {}, "lock": threading.RLock()}
                self.live[mount_id] = slot
            return slot

    def close_live(self, mount_id: str) -> None:
        with self.lock:
            slot = self.live.pop(mount_id, None)
        if slot is None:
            return
        with slot["lock"]:
            for term in list(slot["terminals"].values()):
                term.close()
            slot["terminals"].clear()
            for tunnel in list(slot["tunnels"].values()):
                tunnel.close()
            slot["tunnels"].clear()

    def revoke_mounts(self, mount_ids: list[str]) -> None:
        for mount_id in mount_ids:
            self.close_live(mount_id)

    # -------------------------------------------------------------- targets
    def target_for(self, row: dict) -> SshTarget:
        host, port = parse_hostport(str(row.get("address") or ""))
        key_file = self.store.key_path(row)
        if row.get("key_file") and key_file is None:
            raise BrokerError(500, "missing_key", "该资源的私钥不见了",
                              "让管理员在扩展配置页重新粘贴私钥")
        return SshTarget(host=host, port=port, user=str(row.get("user") or "root"),
                         key_file=key_file)

    def tunnel_targets(self, row: dict) -> list[dict]:
        host, port = parse_hostport(str(row.get("address") or ""))
        targets = [{"host": host, "port": port, "kind": "ssh"}]
        for item in row.get("tunnels") or []:
            targets.append({"host": item["host"], "port": int(item["port"]), "kind": "catalog"})
        return targets

    # ---------------------------------------------------------------- health
    def health(self) -> dict:
        return {
            "ok": True,
            "service": SERVICE,
            "version": VERSION,
            "uptime_s": int(time.time() - self.started),
            "resources": len(self.store.catalog()),
            "mounts": self.store.mount_count(),
            "problems": self.store.validate(),
        }

    def socket_info(self) -> dict:
        return {"api": self.api_socket, "admin": self.admin_socket}


def require_approval(entry: dict, body: dict) -> None:
    """`approval` is a per-mount promise that a human confirmed this action."""
    if entry.get("approval") and body.get("approved") is not True:
        raise BrokerError(403, "approval_required", "这个挂载要求每一步都由人确认",
                          "在「远端」面板确认后再调用")


# ------------------------------------------------------------------ HTTP layer
class Handler(BaseHTTPRequestHandler):
    server_version = f"dsh-mu-ssh-p/{VERSION}"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep the platform log free of request noise
        return

    # -- plumbing ----------------------------------------------------------
    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    @property
    def role(self) -> str:
        return self.server.role  # type: ignore[attr-defined]

    def _json(self, status: int, payload) -> None:
        body = dumps(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str, status: int = 302) -> None:
        self.send_response(status)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _html(self, status: int, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise BrokerError(413, "body_too_large",
                              f"请求体上限 {MAX_BODY_BYTES // (1024 * 1024)} MiB",
                              "文件请分片，或改用更小的文件")
        raw = self.rfile.read(length)
        try:
            doc = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise BrokerError(400, "bad_json", "请求体不是合法 JSON", "") from None
        if not isinstance(doc, dict):
            raise BrokerError(400, "bad_json", "请求体必须是对象", "")
        return doc

    def _identity(self) -> dict:
        header = self.headers.get("Authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        identity = self.app.store.resolve_token(token)
        if identity is None:
            raise BrokerError(401, "unauthorized", "缺少或无效的令牌",
                              "插件会自动重新配对；也可在扩展配置页查看实例状态")
        return identity

    # -- dispatch ----------------------------------------------------------
    def do_GET(self):  # noqa: N802
        self._handle("GET")

    def do_POST(self):  # noqa: N802
        self._handle("POST")

    def do_DELETE(self):  # noqa: N802
        self._handle("DELETE")

    def _handle(self, method: str) -> None:
        parsed = urlparse(self.path)
        # Keep trailing slashes: "/admin/" must redirect (a relative "/admin/"
        # base would break the page's relative admin/api calls).
        path = parsed.path or "/"
        try:
            if self.role == "admin":
                self._admin_route(method, path, parsed)
            else:
                self._broker_route(method, path, parsed)
        except BrokerError as exc:
            self._json(exc.status, exc.payload())
        except BrokenPipeError:
            return
        except Exception as exc:  # noqa: BLE001 - never leak a traceback to a client
            log(f"internal error on {method} {path}: {exc}")
            traceback.print_exc()
            self._json(500, {"error": {"code": "internal", "message": "内部错误",
                                       "hint": "看 dsh-muctl ext logs ssh"}})

    # -- admin (loopback, not published to instances) -----------------------
    def _admin_route(self, method: str, path: str, parsed) -> None:
        query = parse_qs(parsed.query)
        if method == "GET" and path == "/health":
            self._json(200, {**self.app.health(), "admin": True})
            return
        if method == "GET" and path == "/u/health":
            self._json(200, {**self.app.health(), "user": True})
            return
        if method == "GET" and path == "/u/resources":
            principal = str(self.headers.get("X-DSH-MU-Principal") or "").strip()
            self._json(200, {"resources": self.app.store.user_resources(principal)})
            return
        if method == "GET" and path == "/admin/":
            self._redirect("../admin")
            return
        if method == "GET" and path in ("/admin", "/", "/index.html"):
            self._admin_page()
            return
        if path.startswith("/admin/api/"):
            presented = str(self.headers.get(EXT_TOKEN_HEADER) or "")
            if not self.app.store.check_ext_token(presented):
                raise BrokerError(401, "ext_token_required", "配置 API 需要网关令牌",
                                  "只经平台网关 /ext/<name>/ 打开；直接访问请带 "
                                  "X-DSH-MU-Ext-Token（值见 /var/lib/ext/admin.token）")
            self._admin_api(method, path, query)
            return
        raise BrokerError(404, "no_route", f"没有这个接口：{path}", "管理页在 /admin")

    def _admin_page(self) -> None:
        page = os.path.join(self.app.ext_dir, "admin", "index.html")
        try:
            with open(page, encoding="utf-8") as handle:
                self._html(200, handle.read())
        except OSError:
            self._html(500, "<!doctype html><meta charset='utf-8'>"
                            "<h1>配置页缺失</h1><p>扩展包里的 admin/index.html 找不到。</p>")

    def _admin_api(self, method: str, path: str, query) -> None:
        store = self.app.store
        if method == "GET" and path == "/admin/api/state":
            self._json(200, {
                **store.admin_state(),
                "health": self.app.health(),
                "sockets": self.app.socket_info(),
                "ssh": {"binary": self.app.transport.ssh_binary,
                        "known_hosts": bool(os.path.exists(self.app.paths.known_hosts))},
                "data_dir": self.app.paths.data,
            })
            return
        if method == "GET" and path == "/admin/api/audit":
            limit = int((query.get("limit") or ["100"])[0] or 100)
            self._json(200, {"events": store.tail_audit(limit)})
            return
        if method != "POST":
            raise BrokerError(404, "no_route", f"没有这个接口：{path}", "")

        body = self._body()
        action = str(body.get("action") or "")

        if path == "/admin/api/resource":
            if action == "save":
                row = store.save_resource(body.get("resource") or {})
                store.audit({"kind": "admin.resource.save", "resource": row["id"], "ok": True})
                self._json(200, {"ok": True, "resource": row})
                return
            if action == "delete":
                rid = str((body.get("resource") or {}).get("id") or body.get("id") or "")
                revoked = store.delete_resource(rid)
                self.app.revoke_mounts(revoked)
                store.audit({"kind": "admin.resource.delete", "resource": rid, "ok": True})
                self._json(200, {"ok": True, "revoked": len(revoked)})
                return
            if action == "register_key":
                rid = str((body.get("resource") or {}).get("id") or body.get("id") or "")
                row = store.resource(rid)
                force = bool(body.get("force"))
                if row.get("key_file") and not force:
                    raise BrokerError(409, "key_exists", "该资源已有私钥",
                                      "用「密钥」对话框里的重新生成，或勾选「删除现有私钥」保存")
                password = str(body.get("password") or "")
                if not password:
                    raise BrokerError(400, "password_required", "需要服务器密码",
                                      "密码只用于本次验证与写入 authorized_keys，不会被保存")
                old_public = str(row.get("key_public") or "") if force else ""
                comment = f"dsh-mu:{rid}:{int(time.time())}"
                result = self.app.transport.register_key(
                    self.app.target_for(row), password, comment, old_public=old_public)
                store.save_resource({
                    **{key: row.get(key) for key in
                       ("id", "address", "user", "caps", "owner", "allow", "note", "tunnels")},
                    "key_pem": result["private_key"],
                })
                store.set_key_meta(rid, result.get("fingerprint") or "",
                                   result.get("key_type") or "ed25519",
                                   comment, result.get("public_key") or "")
                store.audit({"kind": "admin.resource.register_key", "resource": rid,
                             "ok": True, "action": "rotate" if force else "create",
                             "fingerprint": result.get("fingerprint") or ""})
                self._json(200, {
                    "ok": True,
                    "resource": store.admin_resource(store.resource(rid)),
                    "fingerprint": result.get("fingerprint") or "",
                    "key_type": result.get("key_type") or "ed25519",
                    "key_comment": comment,
                    "old_removed": bool(result.get("old_removed")),
                    "replaced": bool(force),
                })
                return
            if action == "verify":
                rid = str((body.get("resource") or {}).get("id") or body.get("id") or "")
                row = store.resource(rid)
                result = self.app.transport.verify(self.app.target_for(row))
                store.audit({"kind": "admin.resource.verify", "resource": rid,
                             "ok": result.exit == 0})
                self._json(200, {"ok": result.exit == 0, "exit": result.exit,
                                 "stdout": result.stdout, "stderr": result.stderr})
                return
            raise BrokerError(400, "bad_action", "action 只能是 save|delete|verify|register_key", "")

        if path == "/admin/api/pair":
            pair_id = str(body.get("pair") or "")
            if action == "approve":
                user = str(body.get("user") or "*")
                result = store.approve_pair(pair_id, user, bool(body.get("trust")))
                self._json(200, result)
                return
            if action == "deny":
                self._json(200, store.deny_pair(pair_id))
                return
            raise BrokerError(400, "bad_action", "action 只能是 approve|deny", "")

        if path == "/admin/api/instance":
            instance = str(body.get("instance") or "")
            if action in ("trust", "untrust"):
                self._json(200, store.set_trust(instance, action == "trust"))
                return
            if action == "revoke":
                mounts = store.revoke_instance(instance)
                self.app.revoke_mounts(mounts)
                store.audit({"kind": "admin.instance.revoke", "instance": instance, "ok": True})
                self._json(200, {"ok": True, "revoked": len(mounts)})
                return
            raise BrokerError(400, "bad_action", "action 只能是 trust|untrust|revoke", "")

        if path == "/admin/api/mount":
            if action == "revoke":
                entry = store.remove_mount(str(body.get("mount") or ""))
                self.app.close_live(entry["mount"])
                self._json(200, {"ok": True})
                return
            raise BrokerError(400, "bad_action", "action 只能是 revoke", "")

        raise BrokerError(404, "no_route", f"没有这个接口：{path}", "")

    # -- api socket (the only surface instances can reach) ------------------
    def _broker_route(self, method: str, path: str, parsed) -> None:
        query = parse_qs(parsed.query)
        if method == "GET" and path == "/health":
            self._json(200, self.app.health())
            return
        if path in ("/", "/index.html") or path == "/admin" or path.startswith("/admin/"):
            # The config page/API lives on the admin socket (never mounted into
            # instances).  Keep the error actionable instead of a bare 401.
            raise BrokerError(404, "no_route", "配置页不在 api socket 上",
                              "请经平台网关 /ext/ssh/ 打开；实例只应调用 /broker/v1/…")

        if path == "/broker/v1/pair":
            if method != "POST":
                raise BrokerError(405, "method_not_allowed", "只支持 POST", "")
            body = self._body()
            instance = str(body.get("instance") or "")
            pair = self.app.store.create_pair(instance, str(body.get("label") or ""))
            if pair.get("state") == "pending":
                self.app.store.audit({"kind": "pair.request", "instance": instance,
                                      "pair": pair.get("pair"), "ok": True})
            self._json(200, pair)
            return

        matched = PAIR_PATH.match(path)
        if matched and method == "POST":
            result = self.app.store.pair_status(matched.group(1))
            self._json(200, result)
            return

        identity = self._identity()
        plugin = self.headers.get(PLUGIN_HEADER) or ""
        instance = identity["instance"]
        session_hint = str((query.get("session") or [""])[0])

        if method == "GET" and path == "/broker/v1/whoami":
            self._json(200, {"instance": instance, "user": identity["user"],
                             "kind": identity["kind"], "plugin": plugin})
            return

        if method == "GET" and path == "/broker/v1/resources":
            if identity["kind"] != "session":
                raise BrokerError(403, "session_token_required", "这个接口需要实例令牌", "")
            self._json(200, {"resources": self.app.store.visible_resources(identity["user"])})
            return

        if path == "/broker/v1/mounts" and method == "GET":
            if identity["kind"] != "session":
                raise BrokerError(403, "session_token_required", "这个接口需要实例令牌", "")
            session = str((query.get("session") or [""])[0])
            ancestors = [item for item in str((query.get("ancestors") or [""])[0]).split(",") if item]
            if not session:
                raise BrokerError(400, "missing_session", "缺少 session 参数", "由插件自动带上")
            rows = self.app.store.list_mounts(instance, session, ancestors[:8])
            self._json(200, {"mounts": rows})
            return

        if path == "/broker/v1/mounts" and method == "POST":
            if identity["kind"] != "session":
                raise BrokerError(403, "session_token_required", "这个接口需要实例令牌", "")
            body = self._body()
            body.setdefault("session", session_hint)
            result = self.app.store.add_mount(identity, body)
            self._json(200, result)
            return

        matched = MOUNT_PATH.match(path)
        if matched:
            mount_id, sub = matched.group(1), matched.group(2) or ""
            if method == "GET" and sub == "":
                entry = self.app.store.mount_for(identity, mount_id)
                self._json(200, {key: value for key, value in entry.items() if key != "token"})
                return
            if method == "DELETE" and sub == "":
                entry = self.app.store.mount_for(identity, mount_id)
                self.app.store.remove_mount(mount_id)
                self.app.close_live(mount_id)
                self._json(200, {"ok": True, "mount": mount_id, "resource": entry.get("resource")})
                return
            if method == "POST" and sub == "/ssh/exec":
                self._exec(identity, mount_id, plugin)
                return
            if method == "POST" and sub == "/ssh/terminal":
                self._terminal(identity, mount_id, plugin)
                return
            if method == "POST" and sub == "/ssh/upload":
                self._upload(identity, mount_id, plugin)
                return
            if method == "POST" and sub == "/ssh/download":
                self._download(identity, mount_id, plugin)
                return
            if method == "POST" and sub == "/tunnel":
                self._tunnel(identity, mount_id, plugin)
                return
            if method == "POST" and sub == "/approval":
                self.app.store.mount_for(identity, mount_id)
                body = self._body()
                updated = self.app.store.set_mount_approval(mount_id, body.get("approval") is True)
                self._json(200, {
                    "ok": True, "mount": mount_id,
                    "approval": bool(updated.get("approval")),
                })
                return
        raise BrokerError(404, "no_route", f"没有这个接口：{path}",
                          "参见 docs/protocol.md")

    # -- actions -----------------------------------------------------------
    def _session_of(self, body: dict, entry: dict) -> str:
        return str(body.get("session") or entry.get("session") or "")

    def _exec(self, identity: dict, mount_id: str, plugin: str) -> None:
        entry = self.app.store.mount_for(identity, mount_id, CAP_EXEC)
        body = self._body()
        require_approval(entry, body)
        command = str(body.get("command") or "")
        if not command.strip():
            raise BrokerError(400, "missing_command", "缺少 command", "传要执行的命令")
        if len(command.encode("utf-8")) > MAX_COMMAND_BYTES:
            raise BrokerError(413, "command_too_long", "命令过长", "拆成多条")
        timeout = clamp(int(body.get("timeout_ms") or EXEC_DEFAULT_TIMEOUT_MS),
                        1000, EXEC_MAX_TIMEOUT_MS)
        cwd = str(body.get("cwd") or "")
        if len(cwd) > 4096:
            raise BrokerError(400, "bad_cwd", "cwd 过长", "")
        row = self.app.store.grant(identity["user"], entry["resource"])
        inner = f"cd {shell_quote(cwd)} && {command}" if cwd else command
        wrapped = self.app.store.login_command(row, entry["instance"], inner)
        if wrapped is None:
            result = self.app.transport.exec(self.app.target_for(row), command, timeout, cwd)
        else:
            result = self.app.transport.exec(self.app.target_for(row), wrapped, timeout, "")
        self.app.store.audit({
            "kind": "ssh.exec", "instance": entry["instance"], "user": entry["user"],
            "session": self._session_of(body, entry), "mount": mount_id,
            "resource": entry["resource"], "plugin": plugin,
            "exit": result.exit, "seconds": result.seconds,
            "command_bytes": len(command.encode("utf-8")), "ok": result.exit == 0,
        })
        self._json(200, result.payload())

    def _terminal(self, identity: dict, mount_id: str, plugin: str) -> None:
        entry = self.app.store.mount_for(identity, mount_id, CAP_TERMINAL)
        body = self._body()
        require_approval(entry, body)
        op = str(body.get("op") or "open")
        slot = self.app.live_for(mount_id)
        with slot["lock"]:
            terminals = slot["terminals"]
            if op == "open":
                if len(terminals) >= MAX_TERMINALS_PER_MOUNT:
                    raise BrokerError(429, "too_many_terminals",
                                      f"每个挂载最多 {MAX_TERMINALS_PER_MOUNT} 个终端",
                                      "先关闭不用的终端")
                row = self.app.store.grant(identity["user"], entry["resource"])
                login_command = self.app.store.login_command(row, entry["instance"])
                terminal = self.app.transport.open_terminal(self.app.target_for(row), login_command)
                terminal_id = "t-" + secrets.token_hex(4)
                terminals[terminal_id] = terminal
                self.app.store.audit({
                    "kind": "ssh.terminal", "instance": entry["instance"], "user": entry["user"],
                    "session": self._session_of(body, entry), "mount": mount_id,
                    "resource": entry["resource"], "plugin": plugin, "op": "open", "ok": True,
                })
                self._json(200, {"id": terminal_id, "alive": True})
                return
            terminal_id = str(body.get("id") or "")
            terminal = terminals.get(terminal_id)
            if terminal is None:
                raise BrokerError(404, "unknown_terminal", "终端不存在或已关闭",
                                  "重新 ssh_terminal open")
            if op == "write":
                data = str(body.get("data") or "")
                if len(data) > 32_768:
                    raise BrokerError(413, "input_too_large", "一次写入太多", "拆成几次")
                accepted = terminal.write(data)
                self._json(200, {"id": terminal_id, "alive": terminal.alive, "accepted": accepted})
                return
            if op == "read":
                wait_ms = clamp(int(body.get("wait_ms") or 1000), 0, TERMINAL_WAIT_MAX_MS)
                chunk = terminal.read(wait_ms)
                if not chunk["alive"]:
                    terminals.pop(terminal_id, None)
                self._json(200, {"id": terminal_id, **chunk})
                return
            if op == "close":
                terminal.close()
                terminals.pop(terminal_id, None)
                self.app.store.audit({
                    "kind": "ssh.terminal", "instance": entry["instance"], "user": entry["user"],
                    "session": self._session_of(body, entry), "mount": mount_id,
                    "resource": entry["resource"], "plugin": plugin, "op": "close", "ok": True,
                })
                self._json(200, {"id": terminal_id, "alive": False})
                return
        raise BrokerError(400, "bad_op", "op 只能是 open|write|read|close", "")

    def _tunnel(self, identity: dict, mount_id: str, plugin: str) -> None:
        entry = self.app.store.mount_for(identity, mount_id)
        body = self._body()
        require_approval(entry, body)
        row = self.app.store.grant(identity["user"], entry["resource"])
        targets = self.app.tunnel_targets(row)
        try:
            index = int(body.get("target_index") or 0)
        except (TypeError, ValueError):
            index = 0
        if not 0 <= index < len(targets):
            raise BrokerError(400, "bad_target", "隧道目标不在 catalog 里",
                              "管理员在扩展配置页维护 tunnel 目标")
        destination = targets[index]
        slot = self.app.live_for(mount_id)
        with slot["lock"]:
            handle: TunnelHandle | None = slot["tunnels"].get(index)
            if handle is not None and not handle.alive():
                handle.close()
                handle = None
            if handle is None:
                handle = self.app.transport.open_tunnel(
                    self.app.target_for(row), destination["host"], destination["port"])
                slot["tunnels"][index] = handle
            self.app.store.audit({
                "kind": "ssh.tunnel", "instance": entry["instance"], "user": entry["user"],
                "session": self._session_of(body, entry), "mount": mount_id,
                "resource": entry["resource"], "plugin": plugin, "op": "open", "ok": True,
            })
            self._json(200, {"port": handle.port, "expires_at": entry.get("expires")})

    def _upload(self, identity: dict, mount_id: str, plugin: str) -> None:
        entry = self.app.store.mount_for(identity, mount_id, CAP_TRANSFER)
        body = self._body()
        require_approval(entry, body)
        path = str(body.get("path") or "")
        if not path.strip():
            raise BrokerError(400, "missing_path", "缺少远端路径", "")
        try:
            data = base64.b64decode(str(body.get("content_b64") or ""), validate=True)
        except (binascii.Error, ValueError):
            raise BrokerError(400, "bad_content", "content_b64 不是合法 base64", "") from None
        row = self.app.store.grant(identity["user"], entry["resource"])
        written = self.app.transport.upload(self.app.target_for(row), path, data,
                                            overwrite=body.get("overwrite") is True)
        self.app.store.audit({
            "kind": "ssh.upload", "instance": entry["instance"], "user": entry["user"],
            "session": self._session_of(body, entry), "mount": mount_id,
            "resource": entry["resource"], "plugin": plugin, "bytes": written, "ok": True,
        })
        self._json(200, {"bytes": written})

    def _download(self, identity: dict, mount_id: str, plugin: str) -> None:
        entry = self.app.store.mount_for(identity, mount_id, CAP_TRANSFER)
        body = self._body()
        require_approval(entry, body)
        path = str(body.get("path") or "")
        if not path.strip():
            raise BrokerError(400, "missing_path", "缺少远端路径", "")
        want = clamp(int(body.get("max_bytes") or FILE_MAX_BYTES), 1, FILE_MAX_BYTES)
        row = self.app.store.grant(identity["user"], entry["resource"])
        data = self.app.transport.download(self.app.target_for(row), path)
        if len(data) > want:
            raise BrokerError(413, "file_too_large", f"文件超过 {want} 字节",
                              "用 max_bytes 提高上限（单次最多 8 MiB），或让用户分片")
        self.app.store.audit({
            "kind": "ssh.download", "instance": entry["instance"], "user": entry["user"],
            "session": self._session_of(body, entry), "mount": mount_id,
            "resource": entry["resource"], "plugin": plugin, "bytes": len(data), "ok": True,
        })
        self._json(200, {"bytes": len(data), "content_b64": base64.b64encode(data).decode("ascii")})


def socket_paths() -> tuple[str, str]:
    """Return the socket paths the platform provided for this jail.

    The platform may pass the two real paths in the environment; when it does,
    use them verbatim.  The 1.9.x platform instead bind-mounts its
    ``/run/dsh-mu/ext/<name>/{api,admin}`` directories at
    ``/run/dsh-mu-ext/{api,admin}`` (see EXTRA_MOUNTS) and does not set env;
    those mounted paths are the platform-provided paths too.  The manifest's
    absolute socket values are declarations only — never compose the jail path
    from them.  Local development can opt into the declared defaults.
    """
    api_socket = str(os.environ.get("DSHMU_EXT_API_SOCK") or "").strip()
    admin_socket = str(os.environ.get("DSHMU_EXT_ADMIN_SOCK") or "").strip()
    if api_socket and admin_socket:
        if api_socket == admin_socket:
            raise SystemExit("dsh-mu-ssh-p: api and admin sockets must differ")
        return api_socket, admin_socket
    if os.path.isdir("/run/dsh-mu-ext/api") and os.path.isdir("/run/dsh-mu-ext/admin"):
        return LEGACY_API_SOCKET, LEGACY_ADMIN_SOCKET
    if os.path.isdir("/run/dsh-mu/ssh"):
        return API_SOCKET, ADMIN_SOCKET
    if os.environ.get("DSHMU_EXT_ALLOW_DEFAULT_SOCKETS") == "1":
        return API_SOCKET, ADMIN_SOCKET
    raise SystemExit(
        "dsh-mu-ssh-p: no platform socket path: set DSHMU_EXT_API_SOCK and "
        "DSHMU_EXT_ADMIN_SOCK, or mount /run/dsh-mu-ext/{api,admin} "
        "(manifest socket values are declarations)"
    )

def _env_seconds(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def wait_for_socket_dirs(paths: list[str], timeout_s: float | None = None,
                         retry_s: float | None = None) -> bool:
    """Wait for the platform's socket mounts before binding.

    The appliance is started by the platform; /run is a private tmpfs and the
    api/admin directories are bind-mounted in.  If the platform (or its
    gateway) has not created them yet, binding would either fail or create
    private, invisible sockets.  Wait up to 30s, then exit non-zero so
    openrc/supervise-daemon retries instead of silently staying "stopped".
    """
    timeout = max(0.0, _env_seconds("DSHMU_EXT_SOCKET_WAIT_S", 30.0)
                  if timeout_s is None else timeout_s)
    retry = max(0.05, _env_seconds("DSHMU_EXT_SOCKET_RETRY_S", 2.0)
                if retry_s is None else retry_s)
    deadline = time.monotonic() + timeout
    attempt = 0
    while True:
        missing = []
        for path in paths:
            directory = os.path.dirname(path)
            if not os.path.isdir(directory):
                missing.append(f"{directory} (missing)")
            elif not os.access(directory, os.W_OK):
                missing.append(f"{directory} (not writable)")
        if not missing:
            return True
        attempt += 1
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            log(f"socket directories are not ready after {timeout:.0f}s: {'; '.join(missing)}")
            log("exiting with status 1 so openrc/supervise-daemon retries the service")
            return False
        wait = min(retry, remaining)
        log(f"socket directories not ready (attempt {attempt}): {'; '.join(missing)}; "
            f"retrying in {wait:.1f}s")
        time.sleep(wait)


class UnixServer(socketserver.ThreadingUnixStreamServer):
    """Threaded HTTP server on one unix socket, with the app/role attached."""

    daemon_threads = True

    def __init__(self, path: str, app: App, role: str):
        self.app = app
        self.role = role
        self.server_name = "dsh-mu-ext"
        self.server_port = 0
        directory = os.path.dirname(path)
        if not os.path.isdir(directory):
            raise RuntimeError(f"socket directory disappeared: {directory}")
        try:
            os.unlink(path)
        except OSError:
            pass
        super().__init__(path, Handler)
        os.chmod(path, SOCKET_MODE)

    def cleanup(self) -> None:
        try:
            os.unlink(self.server_address)
        except OSError:
            pass

    def get_request(self):  # noqa: ANN201 - socketserver contract
        conn, _address = super().get_request()
        return conn, ("unix", 0)

    def handle_error(self, request, client_address) -> None:  # noqa: ANN001
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


def build_app(api_socket: str | None = None,
              admin_socket: str | None = None) -> App:
    data = os.environ.get("DSHMU_EXT_DATA") or "/var/lib/ext"
    ext_dir = os.environ.get("DSHMU_EXT_ROOT") or "/opt/ext"
    default_api, default_admin = socket_paths()
    api_socket = api_socket or default_api
    admin_socket = admin_socket or default_admin
    paths = Paths(data=data)
    ensure_private_dir(data)
    return App(paths, ext_dir, api_socket, admin_socket)


def acquire_instance(data: str):
    """pidfile + flock: a second broker exits instead of shadowing the first.

    The lock lives in ``broker.lock`` (not the pid file): pre-deinstall may
    remove ``broker.pid`` after a stop, and unlinking the locked inode would let
    a second broker create a new file and acquire a *different* lock.
    """
    ensure_private_dir(data)
    lock_path = os.path.join(data, "broker.lock")
    pid_path = os.path.join(data, "broker.pid")
    handle = open(lock_path, "a+", encoding="ascii")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        existing = ""
        try:
            with open(pid_path, encoding="ascii") as pid_file:
                existing = pid_file.read().strip()
        except OSError:
            pass
        handle.close()
        log(f"another broker is already running (pid {existing or 'unknown'}); exiting")
        return None
    common.write_private(pid_path, f"{os.getpid()}\n".encode("ascii"))
    return handle


def release_instance(handle, data: str) -> None:
    if handle is None:
        return
    pid_path = os.path.join(data, "broker.pid")
    try:
        os.unlink(pid_path)
    except OSError:
        pass
    try:
        handle.close()
    except OSError:
        pass


def main() -> int:
    data = os.environ.get("DSHMU_EXT_DATA") or "/var/lib/ext"
    lock = acquire_instance(data)
    if lock is None:
        return 0
    app = None
    admin = None
    api = None
    done = threading.Event()
    stopping = threading.Event()

    def watchdog() -> None:
        if not done.wait(5.0):
            log("shutdown exceeded 5s; os._exit(1) to avoid an orphan broker")
            os._exit(1)

    try:
        api_socket, admin_socket = socket_paths()
        if not wait_for_socket_dirs([api_socket, admin_socket]):
            return 1
        app = build_app(api_socket, admin_socket)
        admin = UnixServer(app.admin_socket, app, "admin")
        api = UnixServer(app.api_socket, app, "api")

        def stop(signum, _frame):  # noqa: ANN001
            if stopping.is_set():
                return
            stopping.set()
            log(f"signal {signum}: shutting down")
            threading.Thread(target=watchdog, name="broker-watchdog", daemon=True).start()
            for server in (admin, api):
                threading.Thread(target=server.shutdown, daemon=True).start()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        threading.Thread(target=admin.serve_forever, name="admin-socket", daemon=True).start()
        log(f"listening on unix {app.api_socket} (admin {app.admin_socket}, "
            f"data {app.paths.data}, pid {os.getpid()})")
        try:
            api.serve_forever()
        finally:
            for server in (admin, api):
                if server is not None:
                    try:
                        server.shutdown()
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        server.server_close()
                    except Exception:  # noqa: BLE001
                        pass
                    with contextlib.suppress(Exception):
                        server.cleanup()
            if app is not None:
                app.shutdown()
    finally:
        done.set()
        release_instance(lock, data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
