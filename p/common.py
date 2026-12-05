#!/usr/bin/env python3
"""Shared constants, limits, errors and helpers for the SSH extension broker (P).

One contract, two implementations: this module and
``dsh/src/protocol.js`` describe the same wire protocol.  ``docs/protocol.md``
is the readable source of truth; ``p/tests/test_contract.py`` fails when the
two drift apart.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shlex
import socket
import time

VERSION = "2.1.4"
SERVICE = "dsh-mu-ssh-p"
PLUGIN_HEADER = "X-DSHMU-Plugin"
INSTANCE_HEADER = "X-DSHMU-Instance"

# --------------------------------------------------------------- capabilities
# One capability family per action the model may take.  A mount carries the
# subset the user picked in the panel, and P checks it on every request.
CAP_EXEC = "ssh:exec"
CAP_TERMINAL = "ssh:terminal"
CAP_TRANSFER = "ssh:transfer"
ALL_CAPS = (CAP_EXEC, CAP_TERMINAL, CAP_TRANSFER)

# --------------------------------------------------------------------- limits
MAX_MOUNTS_PER_INSTANCE = 16
MAX_TERMINALS_PER_MOUNT = 4
# Long-running resource limits.  They are overridable for tests and can be
# mirrored in manifest.limits; the broker's hard caps stay in force regardless.
MAX_SESSIONS_PER_INSTANCE = max(1, min(256, int(os.environ.get("DSHMU_EXT_MAX_SESSIONS") or 16)))
# 0 = do not prune idle mounts (default): a mounted resource must stay until
# the user unmounts it or the 12h hard TTL expires.  Set DSHMU_EXT_IDLE_TTL to
# enable opt-in idle reaping.
IDLE_TTL_DEFAULT = max(0, min(24 * 3600, int(os.environ.get("DSHMU_EXT_IDLE_TTL") or 0)))
# All instances are directly admitted by default (no human pairing approval).
# Set DSHMU_EXT_AUTO_PAIR=0 only for a deployment that wants the old manual flow.
AUTO_PAIR = str(os.environ.get("DSHMU_EXT_AUTO_PAIR") or "1").strip().lower() not in (
    "0", "false", "no", "off",
)
TOKEN_TTL = 12 * 3600
PAIR_TTL = 600
PAIR_MAX_PENDING = 3
PAIR_COOLDOWN = 3.0

EXEC_DEFAULT_TIMEOUT_MS = 30_000
EXEC_MAX_TIMEOUT_MS = 600_000
EXEC_STDOUT_MAX = 64 * 1024
EXEC_STDERR_MAX = 16 * 1024
MAX_COMMAND_BYTES = 64 * 1024
MAX_BODY_BYTES = 12 * 1024 * 1024
FILE_MAX_BYTES = 8 * 1024 * 1024
TERMINAL_BUFFER_MAX = 256 * 1024
TERMINAL_WAIT_MAX_MS = 30_000
AUDIT_MAX_BYTES = 8 * 1024 * 1024
AUDIT_KEEP = 3

# ----------------------------------------------------------------- validation
RESOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")
INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
USER_RE = re.compile(r"^(?:\*|[A-Za-z0-9][A-Za-z0-9_.@-]{0,63})$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,252}$")
PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

# dsh-mu >= 0.39 mounts two unix-socket directories into the appliance:
#
#   /run/dsh-mu-ext/api    -> only API (instances get the same dir, read-only)
#   /run/dsh-mu-ext/admin  -> admin page/API, never mounted into an instance
#
# The sockets are named by the manifest ("service.socket"/"admin.socket"); this
# extension uses api.sock / admin.sock as the platform documentation shows.
EXTENSION_NAME = "ssh"
# New platform contract: absolute sockets under /run/dsh-mu/ssh/.  The legacy
# 0.4x platform used the two mounted directories below; socket_paths() keeps a
# read-only fallback so an older jail still starts while the platform migrates.
API_SOCKET = "/run/dsh-mu/ssh/api.sock"
ADMIN_SOCKET = "/run/dsh-mu/ssh/admin.sock"
LEGACY_API_SOCKET = "/run/dsh-mu-ext/api/api.sock"
LEGACY_ADMIN_SOCKET = "/run/dsh-mu-ext/admin/admin.sock"
SOCKET_MODE = 0o660
EXT_TOKEN_HEADER = "X-DSH-MU-Ext-Token"


class BrokerError(Exception):
    """One request-level failure with the protocol's ``{error:{code,message,hint}}``."""

    def __init__(self, status: int, code: str, message: str, hint: str = "", **extra):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.hint = hint
        self.extra = extra

    def payload(self) -> dict:
        error = {"code": self.code, "message": self.message, "hint": self.hint}
        error.update(self.extra)
        return {"error": error}


def now() -> int:
    return int(time.time())


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    """Tokens are stored hashed; the plain value only ever exists in transit."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_mount_id() -> str:
    return "m-" + secrets.token_hex(8)


def new_pair_code() -> str:
    return "".join(secrets.choice(PAIR_ALPHABET) for _ in range(6))


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(int(value), high))


def free_loopback_port() -> int:
    """Reserve an ephemeral loopback port by binding and releasing it.

    Used for the one-shot tunnel listener OpenSSH creates.  The race between
    release and ssh's own bind is acceptable: ssh uses ``ExitOnForwardFailure``
    and P waits for the port, so a collision is reported instead of silently
    doing nothing.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, int(port))) == 0


def shell_quote(value: str) -> str:
    return shlex.quote(str(value))


def load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def log(message: str) -> None:
    print(f"[broker] {message}", flush=True)


def mask_instance(name: str) -> str:
    """Instance names are not secret, but keep diagnostics short and boring."""
    return name if INSTANCE_RE.match(name or "") else "?"


def parse_hostport(address: str, default_port: int = 22) -> tuple[str, int]:
    """Parse ``host``, ``host:port`` or ``[v6]:port``; raise BrokerError on junk."""
    text = str(address or "").strip()
    if not text or len(text) > 263:
        raise BrokerError(400, "bad_address", "资源地址不能为空", "在扩展配置页填写 host:port")
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            raise BrokerError(400, "bad_address", "IPv6 地址缺少右括号", "形如 [2001:db8::1]:22")
        host = text[1:end]
        rest = text[end + 1:]
        port = rest[1:] if rest.startswith(":") else ""
        if rest and not rest.startswith(":"):
            raise BrokerError(400, "bad_address", "地址格式不对", "形如 [2001:db8::1]:22")
    else:
        host, sep, port = text.partition(":")
        if not sep:
            port = ""
        elif ":" in port:
            raise BrokerError(400, "bad_address", "IPv6 地址请加方括号",
                              "形如 [2001:db8::1]:22")
    host = host.strip()
    if not host or not HOST_RE.match(host):
        raise BrokerError(400, "bad_address", "地址不合法", "只填主机名或 IP，可带端口，不要带 ssh://")
    if port:
        if not port.isdigit():
            raise BrokerError(400, "bad_address", "端口必须是数字", "形如 host:22")
        number = int(port)
        if not 1 <= number <= 65535:
            raise BrokerError(400, "bad_address", "端口超出 1-65535", "改成正确的端口")
    else:
        number = default_port
    return host, number


def host_for_ssh(host: str) -> str:
    return f"[{host}]" if ":" in host else host


def dumps(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")


def ensure_private_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def write_private(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as handle:
        handle.write(data)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
