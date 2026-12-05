#!/usr/bin/env python3
"""Durable, host-side state for the SSH extension.

Everything an instance must never see lives here: the resource catalog (real
addresses), SSH private keys, instance tokens (hashed), pairing requests,
session-scoped mounts and the append-only audit trail.

The data directory is the extension's own ``/var/lib/ext`` bind mount, which
the platform gives only to this appliance's jail.  The instance jail, the
plugin and the model never get a path into it.
"""
from __future__ import annotations

import hmac
import os
import re
import threading
from dataclasses import dataclass

import common
from common import (
    ALL_CAPS, AUDIT_KEEP, AUDIT_MAX_BYTES, AUTO_PAIR, CAP_EXEC, IDLE_TTL_DEFAULT, INSTANCE_RE,
    MAX_MOUNTS_PER_INSTANCE, MAX_SESSIONS_PER_INSTANCE,
    PAIR_MAX_PENDING, PAIR_TTL, RESOURCE_ID_RE, TOKEN_TTL,
    USER_RE, BrokerError, clamp, dumps, ensure_private_dir, load_json, new_mount_id,
    new_pair_code, new_token, now, parse_hostport, shell_quote, token_digest, write_private,
)

LOGIN_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")
LOGIN_TARGET_RE = re.compile(r"^[A-Za-z0-9_.:@/+=-]{1,120}$")
LOGIN_TERMINAL_KEYS = {"target", "instance", "remote_user"}
LOGIN_EXEC_KEYS = LOGIN_TERMINAL_KEYS | {"command"}


@dataclass(frozen=True)
class Paths:
    """Filesystem layout of the appliance data directory."""

    data: str

    @property
    def catalog(self) -> str:
        return os.path.join(self.data, "catalog.json")

    @property
    def state(self) -> str:
        return os.path.join(self.data, "state.json")

    @property
    def audit(self) -> str:
        return os.path.join(self.data, "audit.jsonl")

    @property
    def keys(self) -> str:
        return os.path.join(self.data, "keys")

    @property
    def known_hosts(self) -> str:
        return os.path.join(self.data, "known_hosts")

    @property
    def tmp(self) -> str:
        return os.path.join(self.data, "tmp")

    @property
    def admin_token(self) -> str:
        return os.path.join(self.data, "admin.token")


_SAFE_AUDIT_KEYS = (
    "ts", "kind", "ok", "instance", "user", "session", "mount", "resource",
    "caps", "plugin", "exit", "seconds", "bytes", "ops", "pair", "trusted",
    "count", "detail", "status", "op", "command_bytes", "dropped",
)


def _audit_row(event: dict) -> dict:
    """Whitelist audit fields: no address, key, command text, token or port."""
    row = {"ts": now()}
    for key in _SAFE_AUDIT_KEYS:
        if key in event and event[key] is not None:
            row[key] = event[key]
    return row


class Store:
    """Thread-safe facade over catalog.json, state.json and audit.jsonl."""

    def __init__(self, paths: Paths):
        self.paths = paths
        self._lock = threading.RLock()
        ensure_private_dir(paths.data)
        ensure_private_dir(paths.keys)
        ensure_private_dir(paths.tmp)
        self._state = self._load_state()
        self._catalog = load_json(paths.catalog, {})
        if not isinstance(self._catalog, dict):
            self._catalog = {}
        self._catalog.setdefault("resources", {})
        self._migrate_mount_lifetime()
        self._migrate_auto_identity()
        self._admin_token = ""

    def _migrate_mount_lifetime(self) -> None:
        """Mounts no longer expire by time; clear any legacy expires stamps."""
        changed = False
        for row in self._state["mounts"].values():
            if int(row.get("expires") or 0):
                row["expires"] = 0
                changed = True
        if changed:
            self._save_state()

    def _migrate_auto_identity(self) -> None:
        """Auto-admitted sessions used to carry user='*'; switch them to the
        instance name so owner/allow can work.  Manual approvals are untouched
        unless AUTO_PAIR is on and the stored user is exactly '*'."""
        if not AUTO_PAIR:
            return
        changed = False
        for row in self._state["tokens"].values():
            if row.get("user") == "*" and row.get("instance"):
                row["user"] = row["instance"]
                changed = True
        for row in self._state["mounts"].values():
            if row.get("user") == "*" and row.get("instance"):
                row["user"] = row["instance"]
                changed = True
        for instance, row in self._state["instances"].items():
            if row.get("user") == "*":
                row["user"] = instance
                changed = True
        if changed:
            self._save_state()

    # ---------------------------------------------------------- gateway auth
    def admin_token(self) -> str:
        """Per-extension token the gateway sends as ``X-DSH-MU-Ext-Token``.

        The platform (dsh-mu >= 0.39) generates it at ``ext reload`` and writes
        ``<data>/admin.token`` -- the appliance sees the same file.  Only when it
        is absent (development without the platform) do we create one, so the
        CLI and the page keep working.
        """
        with self._lock:
            if self._admin_token:
                return self._admin_token
            path = self.paths.admin_token
            try:
                with open(path, encoding="utf-8") as handle:
                    text = handle.read().strip()
                if text:
                    self._admin_token = text
                    return text
            except OSError:
                pass
            token = new_token()
            write_private(path, token.encode("utf-8") + b"\n")
            self._admin_token = token
            return token

    def check_ext_token(self, presented: str) -> bool:
        token = self.admin_token()
        return bool(presented) and hmac.compare_digest(str(presented), token)

    # ------------------------------------------------------------------ state
    def _load_state(self) -> dict:
        doc = load_json(self.paths.state, {})
        if not isinstance(doc, dict):
            doc = {}
        for key in ("tokens", "pairs", "instances", "mounts", "mount_tokens"):
            if not isinstance(doc.get(key), dict):
                doc[key] = {}
        return doc

    def _save_state(self) -> None:
        write_private(self.paths.state, dumps(self._state) + b"\n")

    def _save_catalog(self) -> None:
        write_private(self.paths.catalog, dumps(self._catalog) + b"\n")

    # ----------------------------------------------------------------- audit
    def audit(self, event: dict) -> None:
        row = _audit_row(event)
        try:
            with self._lock:
                self._rotate_audit()
                with open(self.paths.audit, "a", encoding="utf-8") as handle:
                    handle.write(dumps(row).decode("utf-8") + "\n")
        except OSError:
            pass

    def _rotate_audit(self) -> None:
        path = self.paths.audit
        try:
            if os.path.getsize(path) < AUDIT_MAX_BYTES:
                return
        except OSError:
            return
        for index in range(AUDIT_KEEP - 1, 0, -1):
            src = f"{path}.{index}"
            dst = f"{path}.{index + 1}"
            if os.path.exists(src):
                os.replace(src, dst)
        os.replace(path, f"{path}.1")

    def tail_audit(self, limit: int = 100) -> list[dict]:
        count = clamp(limit, 1, 1000)
        with self._lock:
            try:
                with open(self.paths.audit, encoding="utf-8") as handle:
                    lines = handle.readlines()[-count:]
            except OSError:
                return []
        import json
        rows = []
        for line in lines:
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            if isinstance(doc, dict):
                rows.append(doc)
        return rows

    # --------------------------------------------------------------- catalog
    def catalog(self) -> dict:
        with self._lock:
            return dict(self._catalog["resources"])

    def resource(self, name: str) -> dict:
        with self._lock:
            row = self._catalog["resources"].get(name)
            if row is None:
                raise BrokerError(404, "unknown_resource", f"资源 {name} 不存在",
                                  "请让管理员在扩展配置页添加该资源")
            return dict(row)

    @staticmethod
    def _clean_login(login_cfg, caps: list[str]) -> dict | None:
        """Validate/normalize the admin-owned login entry (terminal/exec/map)."""
        if login_cfg is None:
            return None
        if not isinstance(login_cfg, dict):
            raise BrokerError(400, "bad_login", "登录后进入配置必须是对象",
                              "填写 terminal / exec / map，或关闭登录后进入")
        terminal = str(login_cfg.get("terminal") or "").strip()
        if not terminal:
            raise BrokerError(400, "bad_login", "登录后进入缺少终端命令",
                              "例如 su - {target}")
        exec_tpl = str(login_cfg.get("exec") or "").strip()
        for text, allowed, where in (
                (terminal, LOGIN_TERMINAL_KEYS, "terminal"),
                (exec_tpl, LOGIN_EXEC_KEYS, "exec")):
            unknown = sorted(set(LOGIN_PLACEHOLDER.findall(text)) - allowed)
            if unknown:
                raise BrokerError(400, "bad_login_placeholder",
                                  f"{where} 里有未知占位符：{', '.join('{'+x+'}' for x in unknown)}",
                                  "支持 {target} {instance} {remote_user}；exec 另有 {command}")
        if "{command}" in terminal:
            raise BrokerError(400, "bad_login_placeholder", "terminal 不能使用 {command}",
                              "{command} 只用于 exec 包装")
        if CAP_EXEC in caps and not exec_tpl:
            raise BrokerError(400, "bad_login_exec",
                              "勾了「执行命令」必须填写 exec 包装",
                              "例如 su - {target} -c {command}；否则命令会退回 SSH 登录用户")
        if exec_tpl and exec_tpl.count("{command}") != 1:
            raise BrokerError(400, "bad_login_command",
                              "exec 包装必须包含且只包含一个 {command}",
                              "例如 su - {target} -c {command}")
        raw_map = login_cfg.get("map") or {}
        if not isinstance(raw_map, dict):
            raise BrokerError(400, "bad_login_map", "map 必须是对象",
                              '例如 {"dainan": "naniad", "": "root"}')
        clean_map = {}
        for key, value in raw_map.items():
            key = str(key)
            if key and not INSTANCE_RE.match(key):
                raise BrokerError(400, "bad_login_map", f"map 的实例名不合法：{key}", "")
            if value is None:
                clean_map[key] = None
                continue
            if not isinstance(value, str) or not value.strip():
                raise BrokerError(400, "bad_login_map", f"map[{key!r}] 必须是字符串或 null", "")
            target = value.strip()
            if not LOGIN_TARGET_RE.match(target):
                raise BrokerError(400, "bad_login_map",
                                  f"map[{key!r}] 的目标包含不允许的字符",
                                  "只允许字母数字和 _ . : @ / + = -")
            clean_map[key] = target
        return {"terminal": terminal, "exec": exec_tpl, "map": clean_map}

    def login_command(self, row: dict, instance: str, command: str | None = None) -> str | None:
        """Resolve the admin login wrapper for one instance; None = default shell.

        command is None for a terminal (login.terminal) and the remote command
        for exec (login.exec).  Map keys are instance names; the empty key is
        the default, and an explicit null denies that instance.
        """
        cfg = row.get("login")
        if not cfg or not isinstance(cfg, dict):
            return None
        template = str(cfg.get("terminal") or "") if command is None else str(cfg.get("exec") or "")
        if not template:
            if command is not None:
                raise BrokerError(403, "login_denied", "该资源没有登录命令包装",
                                  "管理员配置 login.exec，或取消「执行命令」能力")
            return None
        mapping = cfg.get("map") or {}
        if instance in mapping:
            target = mapping[instance]
        elif "" in mapping:
            target = mapping[""]
        else:
            target = instance
        if target is None:
            raise BrokerError(403, "login_denied", "该实例没有登录环境配置",
                              f"管理员在资源的 login.map 里配置 {instance} 或默认 \"\"")
        values = {
            "target": str(target),
            "instance": instance,
            "remote_user": str(row.get("user") or ""),
        }
        if command is not None:
            values["command"] = command
        for key, value in values.items():
            template = template.replace("{" + key + "}", shell_quote(value))
        return template

    @staticmethod
    def public_resource(row: dict) -> dict:
        """What an instance may see: names and capabilities, never an address."""
        return {
            "id": row["id"],
            "kind": row.get("kind") or "ssh",
            "caps": list(row.get("caps") or [CAP_EXEC]),
            "label": row.get("note") or row["id"],
        }

    def visible_resources(self, user: str) -> list[dict]:
        rows = []
        with self._lock:
            for name in sorted(self._catalog["resources"]):
                row = self._catalog["resources"][name]
                owner = str(row.get("owner") or "*")
                allow = [str(item) for item in (row.get("allow") or [])]
                if owner in ("*", user) or user in allow:
                    rows.append(self.public_resource(row))
        return rows

    @staticmethod
    def _can_access(user: str, row: dict) -> bool:
        owner = str(row.get("owner") or "*")
        allow = [str(item) for item in (row.get("allow") or [])]
        return owner in ("*", user) or user in allow

    def grant(self, user: str, name: str) -> dict:
        row = self.resource(name)
        if not self._can_access(user, row):
            raise BrokerError(403, "not_your_resource", f"资源 {name} 不属于你",
                              "请让管理员把该资源分配给你的账号")
        return row

    def key_path(self, row: dict) -> str | None:
        name = row.get("key_file")
        if not name:
            return None
        base = os.path.basename(str(name))
        path = os.path.join(self.paths.keys, base)
        return path if os.path.exists(path) else None

    def save_resource(self, body: dict) -> dict:
        """Create or update one catalog entry; ``key_pem`` is written once and never read back."""
        rid = str(body.get("id") or "").strip()
        if not RESOURCE_ID_RE.match(rid):
            raise BrokerError(400, "bad_resource_id",
                              "资源名只能用 1-32 位小写字母、数字、下划线、点或横线",
                              "例如 dockerA 不行，docker-a 可以")
        host, port = parse_hostport(str(body.get("address") or ""))
        remote_user = str(body.get("user") or "root").strip()
        if not remote_user or not USER_RE.match(remote_user) or remote_user == "*":
            raise BrokerError(400, "bad_login", "登录用户名不合法", "例如 root 或 deploy")
        requested = body.get("caps")
        caps = [str(item) for item in (requested if isinstance(requested, list) else [CAP_EXEC])]
        caps = [item for item in ALL_CAPS if item in caps]
        if not caps:
            raise BrokerError(400, "bad_caps", "至少要有一项能力", "勾选 ssh:exec 或其它")
        owner = str(body.get("owner") or "*").strip()
        if not USER_RE.match(owner):
            raise BrokerError(400, "bad_owner", "归属账号不合法", "* 表示所有账号可用")
        allow = body.get("allow") or []
        if not isinstance(allow, list) or any(not USER_RE.match(str(x)) or str(x) == "*" for x in allow):
            raise BrokerError(400, "bad_allow", "可挂载账号列表不合法", "每项一个账号名，或在归属里写 *")
        tunnels = body.get("tunnels") or []
        if not isinstance(tunnels, list):
            raise BrokerError(400, "bad_tunnels", "隧道目标列表不合法", "")
        clean_tunnels = []
        for item in tunnels[:8]:
            if not isinstance(item, dict):
                raise BrokerError(400, "bad_tunnels", "隧道目标必须是对象", "")
            thost, tport = parse_hostport(f"{item.get('host')}:{item.get('port')}")
            clean_tunnels.append({"host": thost, "port": tport})
        note = str(body.get("note") or "")[:120]
        login_cfg = body.get("login", ...)
        if login_cfg is not ...:
            login_cfg = self._clean_login(login_cfg, caps)

        with self._lock:
            row = dict(self._catalog["resources"].get(rid) or {})
            row.update({
                "id": rid,
                "kind": "ssh",
                "address": f"[{host}]:{port}" if ":" in host else f"{host}:{port}",
                "user": remote_user,
                "caps": caps,
                "owner": owner,
                "allow": allow,
                "note": note or rid,
                "tunnels": clean_tunnels,
            })
            if login_cfg is not ...:
                if login_cfg is None:
                    row.pop("login", None)
                else:
                    row["login"] = login_cfg
            key_pem = body.get("key_pem")
            if isinstance(key_pem, str) and key_pem.strip():
                text = key_pem.strip()
                if "-----BEGIN " not in text or len(text) > 64 * 1024:
                    raise BrokerError(400, "bad_key", "私钥内容不像 PEM", "粘贴完整的 -----BEGIN ... KEY----- 内容")
                target = os.path.join(self.paths.keys, rid)
                write_private(target, text.encode("utf-8") + b"\n")
                row["key_file"] = rid
            if body.get("delete_key"):
                self._delete_key_file(rid)
                row.pop("key_file", None)
                for name in ("key_fingerprint", "key_type", "key_comment",
                             "key_public", "key_origin", "key_created_at",
                             "key_registered_at"):
                    row.pop(name, None)
            self._catalog["resources"][rid] = row
            self._save_catalog()
            return self.admin_resource(row)

    def set_key_meta(self, rid: str, fingerprint: str, key_type: str,
                     comment: str = "", public_key: str = "") -> None:
        """Record non-secret metadata for a key generated by the bootstrap flow."""
        with self._lock:
            row = self._catalog["resources"].get(rid)
            if row is None:
                return
            row["key_fingerprint"] = str(fingerprint or "")[:160]
            row["key_type"] = str(key_type or "ed25519")[:40]
            row["key_comment"] = str(comment or "")[:200]
            row["key_public"] = str(public_key or "")[:1024]
            row["key_origin"] = "dsh-mu"
            row["key_created_at"] = now()
            row["key_registered_at"] = row["key_created_at"]
            self._save_catalog()

    def _delete_key_file(self, rid: str) -> None:
        path = os.path.join(self.paths.keys, rid)
        try:
            os.unlink(path)
        except OSError:
            pass

    def delete_resource(self, rid: str) -> list[str]:
        """Remove one resource and return the mount ids that must be revoked."""
        with self._lock:
            if rid not in self._catalog["resources"]:
                raise BrokerError(404, "unknown_resource", f"资源 {rid} 不存在", "刷新后重试")
            self._catalog["resources"].pop(rid, None)
            self._save_catalog()
            self._delete_key_file(rid)
            mounts = [mid for mid, row in self._state["mounts"].items() if row.get("resource") == rid]
            for mid in mounts:
                self._drop_mount(mid)
            self._save_state()
            return mounts

    def admin_resource(self, row: dict) -> dict:
        """Administrator view: the real address is editable but the key is write-only."""
        return {
            "id": row["id"],
            "kind": row.get("kind") or "ssh",
            "address": row.get("address"),
            "user": row.get("user"),
            "caps": list(row.get("caps") or [CAP_EXEC]),
            "owner": row.get("owner") or "*",
            "allow": list(row.get("allow") or []),
            "note": row.get("note") or "",
            "has_key": bool(row.get("key_file")),
            "key_fingerprint": row.get("key_fingerprint") or "",
            "key_type": row.get("key_type") or "",
            "key_comment": row.get("key_comment") or "",
            "key_origin": row.get("key_origin") or "",
            "key_created_at": row.get("key_created_at") or 0,
            "tunnels": list(row.get("tunnels") or []),
            "login": dict(row.get("login") or {}),
        }

    def admin_resources(self) -> list[dict]:
        with self._lock:
            return [self.admin_resource(self._catalog["resources"][name])
                    for name in sorted(self._catalog["resources"])]

    # ---------------------------------------------------------------- tokens
    def issue_token(self, instance: str, user: str, label: str = "",
                    ttl: int | None = None) -> tuple[str, int]:
        token = new_token()
        ttl = TOKEN_TTL if ttl is None else ttl
        expires = now() + ttl if ttl else 0
        with self._lock:
            self._state["tokens"][token_digest(token)] = {
                "instance": instance, "user": user, "label": label[:80],
                "created": now(), "expires": expires,
            }
            self._save_state()
        return token, expires

    def resolve_token(self, token: str) -> dict | None:
        """Return a session identity, or a ``mount`` identity for a mount token."""
        if not token:
            return None
        digest = token_digest(token)
        with self._lock:
            row = self._state["tokens"].get(digest)
            if row is not None:
                expires = int(row.get("expires") or 0)
                if expires and expires < now():
                    self._state["tokens"].pop(digest, None)
                    self._save_state()
                    return None
                return {"kind": "session", "instance": row["instance"], "user": row["user"],
                        "label": row.get("label") or ""}
            mount_id = self._state["mount_tokens"].get(digest)
            if mount_id is not None:
                entry = self._state["mounts"].get(mount_id)
                expires = int((entry or {}).get("expires") or 0)
                if entry is None or (expires and expires < now()):
                    self._state["mount_tokens"].pop(digest, None)
                    self._save_state()
                    return None
                return {"kind": "mount", "instance": entry["instance"],
                        "user": entry["user"], "mount": mount_id}
        return None

    def tokens_of(self, instance: str) -> list[str]:
        with self._lock:
            return [digest for digest, row in self._state["tokens"].items()
                    if row.get("instance") == instance]

    def revoke_instance(self, instance: str) -> list[str]:
        """Drop every token and mount of one instance; returns revoked mount ids."""
        with self._lock:
            dropped = []
            for digest in [d for d, row in self._state["tokens"].items()
                           if row.get("instance") == instance]:
                self._state["tokens"].pop(digest, None)
                dropped.append(digest)
            mounts = [mid for mid, row in self._state["mounts"].items()
                      if row.get("instance") == instance]
            for mid in mounts:
                self._drop_mount(mid)
            self._save_state()
            return mounts

    # ----------------------------------------------------------------- pairs
    def trusted_instance(self, instance: str) -> dict | None:
        with self._lock:
            row = self._state["instances"].get(instance)
            if row and row.get("trusted"):
                return dict(row)
        return None

    def create_pair(self, instance: str, label: str = "") -> dict:
        if not INSTANCE_RE.match(instance or ""):
            raise BrokerError(400, "bad_instance", "实例名不合法", "由插件自动填写，形如 instance-1")
        trusted = self.trusted_instance(instance)
        with self._lock:
            pending = [row for row in self._state["pairs"].values()
                       if row.get("instance") == instance and row.get("status") == "pending"
                       and int(row.get("expires") or 0) >= now()]
            if len(pending) >= PAIR_MAX_PENDING:
                newest = max(pending, key=lambda row: row.get("created") or 0)
                if now() - int(newest.get("created") or 0) < 5:
                    raise BrokerError(429, "pair_busy", "配对请求发得太快",
                                      "等待上一个配对结果，或在扩展配置页批准")
                self._state["pairs"].pop(newest["pair"], None)
            pair_id = "p-" + new_token()[:18].replace("-", "").replace("_", "")
            row = {
                "pair": pair_id, "instance": instance, "label": label[:80],
                "code": new_pair_code(), "status": "pending", "user": None,
                "created": now(), "expires": now() + PAIR_TTL,
            }
            self._state["pairs"][pair_id] = row
            self._save_state()
        if trusted is not None or AUTO_PAIR:
            user = str((trusted or {}).get("user") or (instance if AUTO_PAIR else "*"))
            # Auto-admission tokens do not expire: any instance can mint another
            # token anyway, so a 12h TTL only creates a re-pair hiccup.  Manual
            # approval mode keeps the 12h TTL as the actual gate.
            token, expires = self.issue_token(instance, user, label,
                                              ttl=0 if AUTO_PAIR else TOKEN_TTL)
            with self._lock:
                # Auto-admission has no pending step; clear the row and any old
                # pending requests for this instance so the UI stays empty.
                self._state["pairs"].pop(pair_id, None)
                for old_id in [pid for pid, row in self._state["pairs"].items()
                               if row.get("instance") == instance
                               and row.get("status") == "pending"]:
                    self._state["pairs"].pop(old_id, None)
                if trusted is None:
                    self._state["instances"][instance] = {
                        "user": user, "label": label[:80], "trusted": True,
                        "approved_at": now(),
                    }
                self._save_state()
            self.audit({"kind": "pair.auto", "instance": instance,
                        "user": user, "pair": pair_id, "ok": True})
            return {"state": "approved", "token": token,
                    "expires_in": max(0, expires - now()) if expires else 0,
                    "user": user, "trusted": True}
        return {
            "state": "pending", "pair": pair_id, "user_code": row["code"],
            "expires_in": row["expires"] - now(), "poll_after_ms": 2000,
        }

    def pair(self, pair_id: str) -> dict:
        with self._lock:
            row = self._state["pairs"].get(pair_id)
            if row is None:
                raise BrokerError(404, "unknown_pair", "配对请求不存在或已过期",
                                  "在「远端」面板点「重新检测」")
            if int(row.get("expires") or 0) < now() and row.get("status") == "pending":
                row["status"] = "expired"
                self._save_state()
            return dict(row)

    def pair_status(self, pair_id: str) -> dict:
        row = self.pair(pair_id)
        state = row.get("status") or "pending"
        if state == "approved":
            user = str(row.get("user") or "*")
            token, expires = self.issue_token(row["instance"], user, row.get("label") or "")
            with self._lock:
                self._state["pairs"].pop(pair_id, None)
                self._state["instances"][row["instance"]] = {
                    "user": user, "label": row.get("label") or "",
                    "trusted": bool((self._state["instances"].get(row["instance"]) or {}).get("trusted")),
                    "approved_at": now(),
                }
                self._save_state()
            self.audit({"kind": "pair.approved", "instance": row["instance"], "user": user,
                        "pair": pair_id, "ok": True})
            return {"state": "approved", "token": token, "expires_in": expires - now(), "user": user}
        if state == "denied":
            return {"state": "denied", "message": "管理员拒绝了本次配对"}
        if state == "expired":
            return {"state": "expired", "message": "配对码已过期，请重新申请"}
        return {"state": "pending", "user_code": row.get("code"),
                "expires_in": max(0, int(row.get("expires") or 0) - now()),
                "poll_after_ms": 2000}

    def approve_pair(self, pair_id: str, user: str, trust: bool = False) -> dict:
        if not USER_RE.match(user or ""):
            raise BrokerError(400, "bad_user", "账号名不合法", "填平台账号，或 * 表示所有账号")
        row = self.pair(pair_id)
        if row.get("status") != "pending":
            raise BrokerError(409, "pair_closed", "这个配对请求已经处理过了", "刷新列表")
        with self._lock:
            self._state["pairs"][pair_id]["status"] = "approved"
            self._state["pairs"][pair_id]["user"] = user
            self._state["instances"][row["instance"]] = {
                "user": user, "label": row.get("label") or "",
                "trusted": bool(trust), "approved_at": now(),
            }
            self._save_state()
        self.audit({"kind": "pair.approve", "instance": row["instance"], "user": user,
                    "pair": pair_id, "trusted": bool(trust), "ok": True})
        return {"ok": True, "instance": row["instance"], "user": user}

    def deny_pair(self, pair_id: str) -> dict:
        row = self.pair(pair_id)
        with self._lock:
            if pair_id in self._state["pairs"]:
                self._state["pairs"][pair_id]["status"] = "denied"
                self._save_state()
        self.audit({"kind": "pair.deny", "instance": row.get("instance"), "pair": pair_id, "ok": True})
        return {"ok": True}

    def pending_pairs(self) -> list[dict]:
        with self._lock:
            rows = [dict(row) for row in self._state["pairs"].values()
                    if row.get("status") == "pending" and int(row.get("expires") or 0) >= now()]
        return sorted(rows, key=lambda row: row.get("created") or 0, reverse=True)

    def instances(self) -> list[dict]:
        with self._lock:
            rows = []
            for name in sorted(self._state["instances"]):
                row = self._state["instances"][name]
                live = [1 for token in self._state["tokens"].values()
                        if token.get("instance") == name]
                rows.append({
                    "instance": name, "user": row.get("user") or "*",
                    "label": row.get("label") or "", "trusted": bool(row.get("trusted")),
                    "approved_at": row.get("approved_at"),
                    "tokens": len(live),
                })
            return rows

    def set_trust(self, instance: str, trusted: bool) -> dict:
        with self._lock:
            row = self._state["instances"].get(instance)
            if row is None:
                raise BrokerError(404, "unknown_instance", "这个实例还没配对过", "先让它发起配对并批准")
            row["trusted"] = bool(trusted)
            self._save_state()
        self.audit({"kind": "instance.trust", "instance": instance,
                    "user": row.get("user"), "trusted": bool(trusted), "ok": True})
        return {"ok": True, "instance": instance, "trusted": bool(trusted)}

    # ---------------------------------------------------------------- mounts
    def _drop_mount(self, mount_id: str) -> None:
        self._state["mounts"].pop(mount_id, None)
        for digest in [d for d, mid in self._state["mount_tokens"].items() if mid == mount_id]:
            self._state["mount_tokens"].pop(digest, None)

    def add_mount(self, identity: dict, body: dict) -> dict:
        user = identity["user"]
        instance = identity["instance"]
        session = str(body.get("session") or "").strip()
        if not session or len(session) > 200:
            raise BrokerError(400, "missing_session", "缺少 session",
                              "由插件自动带上当前会话 id")
        name = str(body.get("resource") or "").strip()
        row = self.grant(user, name)
        allowed = list(row.get("caps") or [CAP_EXEC])
        requested = body.get("caps")
        wanted = allowed if requested is None else [str(item) for item in requested]
        wanted = [item for item in ALL_CAPS if item in wanted and item in allowed]
        if not wanted:
            raise BrokerError(403, "capability_denied", "申请的能力不在该资源允许范围内",
                              "只申请 " + ", ".join(allowed))
        mount_id = new_mount_id()
        token = new_token()
        with self._lock:
            mine = [entry for entry in self._state["mounts"].values()
                    if entry.get("instance") == instance]
            if len(mine) >= MAX_MOUNTS_PER_INSTANCE:
                raise BrokerError(429, "too_many_mounts",
                                  f"这个实例最多同时挂载 {MAX_MOUNTS_PER_INSTANCE} 个资源",
                                  "先在面板卸载不用的资源")
            sessions = {entry.get("session") for entry in mine} - {""}
            if session not in sessions and len(sessions) >= MAX_SESSIONS_PER_INSTANCE:
                raise BrokerError(429, "too_many_sessions",
                                  f"这个实例最多同时有 {MAX_SESSIONS_PER_INSTANCE} 个会话",
                                  "结束不用的会话，或调大 DSHMU_EXT_MAX_SESSIONS")
            stamp = now()
            entry = {
                "mount": mount_id, "instance": instance, "user": user,
                "session": session, "resource": name, "caps": wanted,
                "approval": bool(body.get("approval")), "label": row.get("note") or name,
                "created": stamp, "expires": 0, "last_used": stamp,
            }
            self._state["mounts"][mount_id] = entry
            self._state["mount_tokens"][token_digest(token)] = mount_id
            self._save_state()
        self.audit({"kind": "mount", "instance": instance, "user": user, "session": session,
                    "mount": mount_id, "resource": name, "caps": wanted, "ok": True})
        return {"mount": mount_id, "token": token, "resource": name, "label": entry["label"],
                "caps": wanted, "approval": entry["approval"], "expires_in": 0,
                "expires_at": 0}

    def mount(self, mount_id: str) -> dict:
        with self._lock:
            entry = self._state["mounts"].get(mount_id)
            if entry is None:
                raise BrokerError(404, "no_such_mount", "该挂载不存在",
                                  "请在「远端」面板重新挂载该资源")
            return dict(entry)

    def _touch(self, mount_id: str) -> None:
        """Record activity for idle pruning; write at most every 30 seconds."""
        with self._lock:
            entry = self._state["mounts"].get(mount_id)
            if entry is None:
                return
            stamp = now()
            if stamp - int(entry.get("last_used") or entry.get("created") or 0) >= 30:
                entry["last_used"] = stamp
                self._save_state()

    def mount_for(self, identity: dict, mount_id: str, cap: str = "") -> dict:
        entry = self.mount(mount_id)
        resource = self._catalog["resources"].get(entry.get("resource"))
        if resource is None or not self._can_access(str(entry.get("user") or ""), resource):
            with self._lock:
                self._drop_mount(mount_id)
                self._save_state()
            raise BrokerError(403, "not_your_resource", "该资源已不再对当前账号开放",
                              "请让管理员重新分配，或重新选择资源")
        if identity.get("kind") == "mount":
            if identity.get("mount") != mount_id:
                raise BrokerError(403, "not_your_mount", "令牌只能用于自己的挂载", "")
        elif entry.get("instance") != identity.get("instance"):
            raise BrokerError(403, "not_your_mount", "该挂载属于别的实例",
                              "不要共用挂载 id")
        if cap and cap not in (entry.get("caps") or []):
            raise BrokerError(403, "capability_denied", f"该挂载没有 {cap} 权限",
                              "请在面板上勾选对应能力后重新挂载")
        self._touch(mount_id)
        return entry

    def set_mount_approval(self, mount_id: str, approval: bool) -> dict:
        """Toggle per-command approval for a live mount without remounting."""
        entry = self.mount(mount_id)
        with self._lock:
            row = self._state["mounts"].get(mount_id)
            if row is None:
                raise BrokerError(404, "no_such_mount", "该挂载不存在或已过期", "")
            row["approval"] = bool(approval)
            self._save_state()
            updated = dict(row)
        self.audit({"kind": "mount.approval", "instance": entry.get("instance"),
                    "user": entry.get("user"), "session": entry.get("session"),
                    "mount": mount_id, "resource": entry.get("resource"),
                    "approved": bool(approval), "ok": True})
        return updated

    def list_mounts(self, instance: str, session: str, ancestors: list[str]) -> list[dict]:
        family = {session, *ancestors} - {""}
        rows = []
        revoked = []
        with self._lock:
            for mount_id in sorted(self._state["mounts"]):
                entry = self._state["mounts"][mount_id]
                if entry.get("instance") != instance:
                    continue
                resource = self._catalog["resources"].get(entry.get("resource"))
                if resource is None or not self._can_access(str(entry.get("user") or ""), resource):
                    revoked.append(dict(entry))
                    self._drop_mount(mount_id)
                    continue
                if entry.get("session") not in family:
                    continue
                row = dict(entry)
                row.pop("session", None)
                row["inherited_from"] = None if entry.get("session") == session else entry.get("session")
                row["expires_in"] = 0
                rows.append(row)
            if revoked:
                self._save_state()
        for entry in revoked:
            self.audit({"kind": "mount.access_revoked", "instance": entry.get("instance"),
                        "user": entry.get("user"), "session": entry.get("session"),
                        "mount": entry.get("mount"), "resource": entry.get("resource"), "ok": True})
        return rows

    def mount_count(self) -> int:
        with self._lock:
            return len(self._state["mounts"])

    def remove_mount(self, mount_id: str) -> dict:
        entry = self.mount(mount_id)
        with self._lock:
            self._drop_mount(mount_id)
            self._save_state()
        self.audit({"kind": "unmount", "instance": entry.get("instance"), "user": entry.get("user"),
                    "session": entry.get("session"), "mount": mount_id,
                    "resource": entry.get("resource"), "ok": True})
        return entry

    def prune(self) -> list[dict]:
        """Drop expired/idle mounts, expired pairs/tokens; return closed mounts."""
        removed = []
        idle = []
        expired_pairs = 0
        with self._lock:
            stamp = now()
            for mount_id, row in list(self._state["mounts"].items()):
                last = int(row.get("last_used") or row.get("created") or 0)
                if IDLE_TTL_DEFAULT > 0 and last and stamp - last > IDLE_TTL_DEFAULT:
                    idle.append(dict(row))
                    self._drop_mount(mount_id)
            for pair_id in [pid for pid, row in self._state["pairs"].items()
                            if int(row.get("expires") or 0) < stamp]:
                self._state["pairs"].pop(pair_id, None)
                expired_pairs += 1
            for digest in [d for d, row in self._state["tokens"].items()
                           if int(row.get("expires") or 0)
                           and int(row.get("expires") or 0) < stamp]:
                self._state["tokens"].pop(digest, None)
            if removed or idle or expired_pairs:
                self._save_state()
        for entry in removed:
            self.audit({"kind": "mount.expired", "instance": entry.get("instance"),
                        "user": entry.get("user"), "session": entry.get("session"),
                        "mount": entry.get("mount"), "resource": entry.get("resource"), "ok": True})
        for entry in idle:
            self.audit({"kind": "mount.idle", "instance": entry.get("instance"),
                        "user": entry.get("user"), "session": entry.get("session"),
                        "mount": entry.get("mount"), "resource": entry.get("resource"), "ok": True})
        return removed + idle

    def user_resources(self, user: str) -> list[dict]:
        """Names/caps a logged-in user may see; never addresses or key metadata."""
        rows = []
        for row in self.admin_resources():
            owner = str(row.get("owner") or "*")
            allow = [str(item) for item in (row.get("allow") or [])]
            if not user or not (owner in ("*", user) or user in allow):
                continue
            rows.append({"id": row.get("id"), "label": row.get("label") or row.get("id"),
                         "caps": row.get("caps") or [], "note": row.get("note") or ""})
        return rows

    # ------------------------------------------------------------ admin view
    def admin_state(self) -> dict:
        with self._lock:
            mounts = []
            for mount_id in sorted(self._state["mounts"]):
                entry = self._state["mounts"][mount_id]
                mounts.append({key: value for key, value in entry.items() if key != "token_digest"})
        return {
            "version": common.VERSION,
            "resources": self.admin_resources(),
            "pairs": self.pending_pairs(),
            "instances": self.instances(),
            "mounts": mounts,
            "audit": self.tail_audit(80),
        }

    # ------------------------------------------------------------- integrity
    def validate(self) -> list[str]:
        """Cheap self-check used by /health and `dsh-muctl ext doctor ssh`."""
        problems = []
        for row in self.admin_resources():
            try:
                parse_hostport(row.get("address") or "")
            except BrokerError:
                problems.append(f"{row['id']}: address")
            if not row.get("caps"):
                problems.append(f"{row['id']}: caps")
            if row.get("user") and not USER_RE.match(str(row["user"])):
                problems.append(f"{row['id']}: user")
        return problems


__all__ = ["Paths", "Store"]
