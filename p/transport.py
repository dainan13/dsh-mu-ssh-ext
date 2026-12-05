#!/usr/bin/env python3
"""SSH transport for the broker (P).

The appliance deliberately drives the **OpenSSH client** from its own rootfs:

* the host needs nothing installed (the rootfs carries ``python3`` + ``ssh``);
* revocation is a process kill, so an unmounted resource's tunnel/terminal is
  gone immediately — no library object graph to trust;
* one code path for exec, interactive shells, file copies and port tunnels.

Nothing here builds a shell command out of caller input except the two
deliberate remote-command strings (exec with an optional ``cwd`` prefix, and
``cat``/``head`` for transfers), and every caller-supplied path is quoted with
``shlex.quote`` before it reaches the remote shell.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass

from common import (
    EXEC_STDERR_MAX, EXEC_STDOUT_MAX, FILE_MAX_BYTES, TERMINAL_BUFFER_MAX,
    BrokerError, free_loopback_port, host_for_ssh, port_open, shell_quote,
)

SSH_BINARY = os.environ.get("DSHMU_SSH_BIN") or "ssh"
SSH_KEYGEN = os.environ.get("DSHMU_SSH_KEYGEN") or "ssh-keygen"
CONNECT_TIMEOUT = 10
TUNNEL_READY_TIMEOUT = 6.0
MAX_CHILDREN = max(4, min(256, int(os.environ.get("DSHMU_EXT_MAX_CHILDREN") or 32)))


@dataclass(frozen=True)
class SshTarget:
    """One resolved catalog entry. Never serialized toward an instance."""

    host: str
    port: int
    user: str
    key_file: str | None = None

    def destination(self) -> str:
        return f"{self.user}@{host_for_ssh(self.host)}"


@dataclass
class ExecResult:
    stdout: str
    stderr: str
    exit: int
    seconds: float
    truncated_out: bool
    truncated_err: bool

    def payload(self) -> dict:
        return {
            "stdout": self.stdout,
            "stderr": self.stderr,
            "exit": self.exit,
            "seconds": self.seconds,
            "truncated": {"stdout": self.truncated_out, "stderr": self.truncated_err},
        }


def _clip(data: bytes, limit: int) -> tuple[bytes, bool]:
    if len(data) <= limit:
        return data, False
    return data[-limit:], True


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def classify_ssh_failure(stderr: str) -> BrokerError | None:
    """Turn an ssh client failure into an actionable, distinct error.

    The model should never have to guess whether "Permission denied" means a
    wrong key or a network path that never reached the server.
    """
    detail = " ".join(str(stderr or "").strip().splitlines()[-3:])[:500]
    low = detail.lower()
    if not low:
        return None
    if "host key verification failed" in low:
        return BrokerError(502, "ssh_host_key", "SSH 主机密钥校验失败", detail)
    if any(word in low for word in (
            "host is unreachable", "no route to host", "network is unreachable",
            "connection timed out", "operation timed out", "connection refused",
            "could not resolve hostname", "name or service not known")):
        return BrokerError(
            502, "ssh_unreachable", "SSH 连接失败：目标不可达或网络不通",
            (detail + " · " if detail else "")
            + "检查资源地址/端口、目标机是否在线，以及 manifest.net.egress")
    if any(word in low for word in (
            "permission denied", "authentication failed",
            "no supported authentication methods")):
        return BrokerError(
            502, "ssh_auth_failed", "SSH 认证失败（密钥或登录被拒绝）",
            (detail + " · " if detail else "")
            + "检查资源登录用户与私钥；密码只用于生成密钥，不用于日常 exec")
    return None


class Transport:
    """Stateless argv builder plus the three long-lived process kinds."""

    def __init__(self, known_hosts: str, ssh_binary: str = SSH_BINARY,
                 ssh_keygen: str = SSH_KEYGEN):
        self.known_hosts = known_hosts
        self.ssh_binary = ssh_binary
        self.ssh_keygen = ssh_keygen
        self._children: dict[int, subprocess.Popen] = {}
        self._children_lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(MAX_CHILDREN)

    # --------------------------------------------------------------- children
    # Every ssh/ssh-keygen child is registered here.  On SIGTERM we kill them
    # before closing sessions: otherwise exec/terminal/tunnel children outlive
    # the broker and the platform sees leaked processes (and sockets).
    def _track(self, proc: subprocess.Popen) -> None:
        with self._children_lock:
            self._children[int(proc.pid)] = proc

    def _untrack(self, proc: subprocess.Popen) -> None:
        with self._children_lock:
            self._children.pop(int(proc.pid), None)

    def _acquire_slot(self) -> None:
        if not self._slots.acquire(timeout=0.5):
            raise BrokerError(503, "too_many_children",
                              f"SSH 子进程数达到上限（{MAX_CHILDREN}）",
                              "关闭不用的终端/隧道，或调大 DSHMU_EXT_MAX_CHILDREN")

    def _run(self, argv: list[str], *, timeout: float, input: bytes | None = None,
             env: dict | None = None, stdin=subprocess.DEVNULL) -> subprocess.CompletedProcess:
        self._acquire_slot()
        proc = None
        try:
            proc = subprocess.Popen(argv, stdin=(subprocess.PIPE if input is not None else stdin),
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            self._track(proc)
            try:
                out, err = proc.communicate(input=input, timeout=timeout)
            except subprocess.TimeoutExpired:
                self._kill_one(proc)
                raise
            return subprocess.CompletedProcess(argv, proc.returncode, out, err)
        finally:
            if proc is not None:
                self._untrack(proc)
            self._slots.release()

    @staticmethod
    def _kill_one(proc: subprocess.Popen, grace: float = 1.0) -> None:
        if proc.poll() is not None:
            return
        with contextlib.suppress(OSError):
            proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=grace)
            return
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=2)

    def kill_all(self) -> None:
        """Terminate then kill every tracked child; waitpid reaps zombies."""
        with self._children_lock:
            procs = list(self._children.values())
        for proc in procs:
            with contextlib.suppress(OSError):
                if proc.poll() is None:
                    proc.terminate()
        deadline = time.monotonic() + 1.5
        for proc in procs:
            remaining = max(0.05, deadline - time.monotonic())
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=remaining)
        for proc in procs:
            with contextlib.suppress(OSError):
                if proc.poll() is None:
                    proc.kill()
        for proc in procs:
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=2)
        with self._children_lock:
            self._children = {pid: proc for pid, proc in self._children.items()
                              if proc.poll() is None}

    # ------------------------------------------------------------------ argv
    def _work_dir(self) -> str:
        path = os.path.join(os.path.dirname(self.known_hosts), "tmp")
        os.makedirs(path, mode=0o700, exist_ok=True)
        return path

    def base_argv(self, target: SshTarget, password: bool = False) -> list[str]:
        argv = [self.ssh_binary, "-F", "/dev/null"]
        if password:
            # One password attempt per connection; no key, no agent.  The
            # password itself travels through SSH_ASKPASS, never argv.
            argv += [
                "-o", "BatchMode=no",
                "-o", "PreferredAuthentications=password,keyboard-interactive",
                "-o", "PubkeyAuthentication=no",
                "-o", "KbdInteractiveAuthentication=yes",
                "-o", "NumberOfPasswordPrompts=1",
            ]
        else:
            argv += ["-o", "BatchMode=yes"]
        argv += [
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={self.known_hosts}",
            "-o", f"ConnectTimeout={CONNECT_TIMEOUT}",
            "-o", "LogLevel=ERROR",
            "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3",
            "-p", str(target.port),
        ]
        if target.key_file and not password:
            argv += ["-o", "IdentitiesOnly=yes", "-i", target.key_file]
        return argv

    def password_run(self, target: SshTarget, command: str, password: str,
                     timeout_ms: int = 45_000, stdin_bytes: bytes | None = None):
        """Run one remote command with password auth (bootstrap only)."""
        if not password:
            raise BrokerError(400, "password_required", "需要服务器密码",
                              "输入服务器登录密码；密码只用于本次操作")
        fd, askpass = tempfile.mkstemp(prefix="askpass-", dir=self._work_dir())
        try:
            os.fchmod(fd, 0o700)
            os.write(fd, b'#!/bin/sh\nprintf \'%s\\n\' "$DSHMU_SSH_BOOTSTRAP_PASSWORD"\n')
            os.close(fd)
            env = os.environ.copy()
            env.update({
                "DSHMU_SSH_BOOTSTRAP_PASSWORD": password,
                "SSH_ASKPASS": askpass,
                "SSH_ASKPASS_REQUIRE": "force",
                "DISPLAY": env.get("DISPLAY") or ":0",
            })
            argv = self.base_argv(target, password=True) + ["--", target.destination(), command]
            try:
                return self._run(argv, timeout=max(5.0, timeout_ms / 1000.0),
                                  input=stdin_bytes, env=env)
            except subprocess.TimeoutExpired:
                raise BrokerError(504, "password_auth_timeout", "密码验证超时",
                                  "检查服务器地址/端口，以及 sshd 是否允许密码认证") from None
            except OSError as exc:
                raise BrokerError(500, "ssh_unavailable", "无法启动 ssh 客户端",
                                  f"检查扩展 rootfs 是否带 openssh-client（{exc.strerror}）") from None
        finally:
            try:
                os.unlink(askpass)
            except OSError:
                pass

    def _fingerprint(self, public_key_file: str) -> str:
        try:
            done = self._run([self.ssh_keygen, "-lf", public_key_file], timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        for token in _text(done.stdout or b"").split():
            if token.startswith("SHA256:"):
                return token
        return _text(done.stdout or b"").strip()

    def register_key(self, target: SshTarget, password: str, comment: str,
                     old_public: str = "") -> dict:
        """Bootstrap a key: validate password, generate ed25519, install pubkey, verify.

        The password is used only for this call; it is never returned, stored or
        written to the audit log.  ``comment`` comes from a resource id and is
        restricted by the catalog's id regex.
        """
        if not password:
            raise BrokerError(400, "password_required", "需要服务器密码",
                              "输入服务器登录密码；密码只用于本次操作")
        with tempfile.TemporaryDirectory(prefix="keygen-", dir=self._work_dir()) as keydir:
            keyfile = os.path.join(keydir, "id_ed25519")
            try:
                generated = self._run(
                    [self.ssh_keygen, "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", keyfile],
                    timeout=15)
            except FileNotFoundError:
                raise BrokerError(500, "ssh_keygen_missing", "rootfs 缺少 ssh-keygen",
                                  "扩展 rootfs 需要 openssh-client/keygen") from None
            if generated.returncode != 0:
                raise BrokerError(500, "keygen_failed", "生成密钥失败",
                                  _text(generated.stderr)[-200:] or "ssh-keygen 返回非零")
            try:
                with open(keyfile, encoding="utf-8") as handle:
                    private_key = handle.read()
                with open(f"{keyfile}.pub", encoding="utf-8") as handle:
                    public_key = handle.read().strip()
            except OSError:
                raise BrokerError(500, "keygen_failed", "读取生成的密钥失败", "") from None

            # 1) Password works.
            check = self.password_run(target, "true", password, timeout_ms=20_000)
            if check.returncode != 0:
                lines = _text(check.stderr or b"").strip().splitlines()
                detail = lines[-1][:300] if lines else ""
                low = detail.lower()
                if any(word in low for word in (
                        "timed out", "timeout", "no route", "network is unreachable",
                        "connection refused", "could not resolve")):
                    raise BrokerError(
                        502, "ssh_unreachable", "无法从扩展 jail 连接到服务器",
                        (detail + " · " if detail else "")
                        + "检查地址/端口与 manifest.net.egress（扩展 jail 出网白名单）")
                if "host key verification failed" in low:
                    raise BrokerError(502, "ssh_host_key", "服务器主机密钥校验失败", detail)
                raise BrokerError(
                    400, "bad_password", "服务器密码验证失败",
                    (detail + " · " if detail else "")
                    + "确认该用户允许密码登录（PasswordAuthentication yes；root 还需 "
                      "PermitRootLogin yes），或改用密钥")

            # 2) Install the public key on one line, idempotently.
            script = (
                'umask 077; mkdir -p "$HOME/.ssh"; touch "$HOME/.ssh/authorized_keys"; '
                'chmod 600 "$HOME/.ssh/authorized_keys"; key=$(cat); '
                'grep -qxF -- "$key" "$HOME/.ssh/authorized_keys" || '
                'printf \'%s\\n\' "$key" >> "$HOME/.ssh/authorized_keys"'
            )
            install = self.password_run(
                target, f"/bin/sh -c {shell_quote(script)}", password,
                timeout_ms=30_000, stdin_bytes=(public_key + "\n").encode("utf-8"))
            if install.returncode != 0:
                detail = _text(install.stderr).strip().splitlines()
                raise BrokerError(502, "authorized_keys_failed",
                                  "写入服务器 authorized_keys 失败",
                                  detail[-1][:200] if detail else "检查 ~/.ssh 是否可写")

            # 3) The new key must work.
            key_target = SshTarget(host=target.host, port=target.port, user=target.user,
                                   key_file=keyfile)
            verified = self.exec(key_target, "true", 20_000)
            if verified.exit != 0:
                raise BrokerError(502, "key_verify_failed", "公钥已写入，但密钥登录验证失败",
                                  "检查 sshd 的 PubkeyAuthentication / AuthorizedKeysFile")

            # 4) Replace *our own* previous line only when we recorded its exact
            # public key.  Never touch lines added by someone else.
            old_removed = False
            if old_public.strip():
                removal = (
                    'old=$(cat); f="$HOME/.ssh/authorized_keys"; [ -f "$f" ] || exit 0; '
                    'grep -qxF -- "$old" "$f" || exit 3; '
                    'tmp=$(mktemp) || exit 1; '
                    'grep -vxF -- "$old" "$f" > "$tmp" || exit 1; '
                    'cat "$tmp" > "$f"; rm -f "$tmp"'
                )
                removed = self.password_run(
                    target, f"/bin/sh -c {shell_quote(removal)}", password,
                    timeout_ms=20_000, stdin_bytes=(old_public.strip() + "\n").encode("utf-8"))
                old_removed = removed.returncode == 0
            return {"private_key": private_key, "public_key": public_key,
                    "comment": comment,
                    "fingerprint": self._fingerprint(f"{keyfile}.pub"),
                    "key_type": "ed25519", "old_removed": old_removed}

    # ------------------------------------------------------------------ exec
    def exec(self, target: SshTarget, command: str, timeout_ms: int, cwd: str = "") -> ExecResult:
        remote = command
        if cwd:
            remote = f"cd {shell_quote(cwd)} && {command}"
        argv = self.base_argv(target) + ["--", target.destination(), remote]
        started = time.monotonic()
        budget = max(1.0, timeout_ms / 1000.0)
        try:
            done = self._run(argv, timeout=budget)
        except subprocess.TimeoutExpired:
            raise BrokerError(504, "timeout", f"命令超过 {int(budget)} 秒没有返回",
                              "缩短命令，或提高 timeout_ms（上限 600000）") from None
        except OSError as exc:
            raise BrokerError(500, "ssh_unavailable", "无法启动 ssh 客户端",
                              f"检查扩展 rootfs 是否带 openssh-client（{exc.strerror}）") from None
        failure = classify_ssh_failure(_text(done.stderr or b""))
        if done.returncode == 255 and failure is not None:
            raise failure
        out, cut_out = _clip(done.stdout, EXEC_STDOUT_MAX)
        err, cut_err = _clip(done.stderr, EXEC_STDERR_MAX)
        return ExecResult(_text(out), _text(err), int(done.returncode),
                          round(time.monotonic() - started, 3), cut_out, cut_err)

    def verify(self, target: SshTarget) -> ExecResult:
        return self.exec(target, "printf 'dsh-mu-ssh ok\\n'; uname -s", 15_000)

    # -------------------------------------------------------------- transfers
    def upload(self, target: SshTarget, remote_path: str, data: bytes,
               timeout_ms: int = 60_000, overwrite: bool = False) -> int:
        if not overwrite:
            probe = self.exec(target, f"test -e {shell_quote(remote_path)} && echo yes || echo no", 15_000)
            if probe.exit == 0 and probe.stdout.strip() == "yes":
                raise BrokerError(409, "file_exists", "远端已存在同名文件",
                                  "把 overwrite 设为 true，或换一个远端路径")
        if len(data) > FILE_MAX_BYTES:
            raise BrokerError(413, "file_too_large",
                              f"单个文件上限 {FILE_MAX_BYTES // (1024 * 1024)} MiB",
                              "拆分文件，或让用户在目标机上直接放置")
        argv = self.base_argv(target) + ["--", target.destination(),
                                         f"cat > {shell_quote(remote_path)}"]
        try:
            done = self._run(argv, input=data, timeout=max(5.0, timeout_ms / 1000.0))
        except subprocess.TimeoutExpired:
            raise BrokerError(504, "timeout", "上传超时", "文件过大或链路很慢，重试或拆分") from None
        except OSError as exc:
            raise BrokerError(500, "ssh_unavailable", "无法启动 ssh 客户端",
                              f"检查扩展 rootfs（{exc.strerror}）") from None
        if done.returncode != 0:
            failure = classify_ssh_failure(_text(done.stderr or b""))
            if failure is not None:
                raise failure
            raise BrokerError(502, "upload_failed", "远端没有接受这个文件",
                              _text(done.stderr)[-500:] or "检查远端路径与写权限")
        return len(data)

    def download(self, target: SshTarget, remote_path: str, timeout_ms: int = 60_000) -> bytes:
        limit = FILE_MAX_BYTES
        argv = self.base_argv(target) + ["--", target.destination(),
                                         f"head -c {limit + 1} {shell_quote(remote_path)}"]
        try:
            done = self._run(argv, timeout=max(5.0, timeout_ms / 1000.0))
        except subprocess.TimeoutExpired:
            raise BrokerError(504, "timeout", "下载超时", "文件过大或链路很慢，重试或拆分") from None
        except OSError as exc:
            raise BrokerError(500, "ssh_unavailable", "无法启动 ssh 客户端",
                              f"检查扩展 rootfs（{exc.strerror}）") from None
        if done.returncode != 0:
            failure = classify_ssh_failure(_text(done.stderr or b""))
            if failure is not None:
                raise failure
            raise BrokerError(502, "download_failed", "远端没有返回这个文件",
                              _text(done.stderr)[-500:] or "检查远端路径与读权限")
        if len(done.stdout) > limit:
            raise BrokerError(413, "file_too_large",
                              f"单个文件上限 {limit // (1024 * 1024)} MiB",
                              "改用更小的文件，或在目标机上分片")
        return done.stdout

    # -------------------------------------------------------------- terminal
    def open_terminal(self, target: SshTarget, remote_command: str | None = None) -> "TerminalSession":
        argv = self.base_argv(target) + ["-tt", target.destination()]
        if remote_command:
            argv.append(remote_command)
        self._acquire_slot()
        try:
            term = TerminalSession(argv)
        except OSError as exc:
            self._slots.release()
            raise BrokerError(500, "ssh_unavailable", "无法启动 ssh 客户端",
                              f"检查扩展 rootfs（{exc.strerror}）") from None
        self._track(term.proc)

        def released() -> None:
            self._untrack(term.proc)
            self._slots.release()

        term.on_close = released
        return term

    # ---------------------------------------------------------------- tunnel
    def open_tunnel(self, target: SshTarget, dest_host: str, dest_port: int) -> "TunnelHandle":
        self._acquire_slot()
        port = free_loopback_port()
        forward = f"127.0.0.1:{port}:{host_for_ssh(dest_host)}:{dest_port}"
        argv = self.base_argv(target) + [
            "-N", "-o", "ExitOnForwardFailure=yes", "-L", forward, target.destination(),
        ]
        errors = tempfile.TemporaryFile()
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=errors)
        except OSError as exc:
            errors.close()
            self._slots.release()
            raise BrokerError(500, "ssh_unavailable", "无法启动 ssh 客户端",
                              f"检查扩展 rootfs（{exc.strerror}）") from None
        deadline = time.monotonic() + TUNNEL_READY_TIMEOUT
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            if port_open("127.0.0.1", port, 0.2):
                errors.close()
                self._track(proc)

                def released() -> None:
                    self._untrack(proc)
                    self._slots.release()

                return TunnelHandle(proc, port, dest_host, dest_port, on_close=released)
            time.sleep(0.05)
        self._kill_one(proc, grace=2)
        self._slots.release()
        errors.seek(0)
        detail = errors.read().decode("utf-8", errors="replace").strip()[-400:]
        errors.close()
        raise BrokerError(502, "tunnel_failed", "隧道没有建起来",
                          detail or "确认该账号允许 TCP 转发（AllowTcpForwarding）")


class TerminalSession:
    """One interactive remote shell (``ssh -tt``) with a bounded output buffer."""

    def __init__(self, argv: list[str]):
        self.on_close = None
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            bufsize=0,
        )
        self._buffer = bytearray()
        self._condition = threading.Condition()
        self._eof = False
        self._exit: int | None = None
        self._dropped = False
        self._closed = False
        self._reader = threading.Thread(target=self._pump, name="ssh-terminal", daemon=True)
        self._reader.start()

    def _pump(self) -> None:
        assert self.proc.stdout is not None
        fd = self.proc.stdout.fileno()
        while True:
            try:
                chunk = os.read(fd, 8192)
            except OSError:
                break
            if not chunk:
                break
            with self._condition:
                self._buffer.extend(chunk)
                if len(self._buffer) > TERMINAL_BUFFER_MAX:
                    del self._buffer[: len(self._buffer) - TERMINAL_BUFFER_MAX]
                    self._dropped = True
                self._condition.notify_all()
        code = self.proc.wait()
        with self._condition:
            self._eof = True
            self._exit = code
            self._condition.notify_all()

    def read(self, wait_ms: int) -> dict:
        deadline = time.monotonic() + max(0, wait_ms) / 1000.0
        with self._condition:
            while not self._buffer and not self._eof:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._condition.wait(remaining)
            data = bytes(self._buffer)
            self._buffer.clear()
            dropped = self._dropped
            self._dropped = False
            return {
                "output": data.decode("utf-8", errors="replace"),
                "dropped": dropped,
                "alive": not self._eof,
                "exit": self._exit,
            }

    def write(self, data: str) -> bool:
        if self._closed or self.proc.stdin is None or self._eof:
            return False
        try:
            self.proc.stdin.write(data.encode("utf-8"))
            self.proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None:
                    self.proc.stdin.write(b"exit\n")
                    self.proc.stdin.flush()
                    self.proc.stdin.close()
            except (BrokenPipeError, OSError, ValueError):
                pass
            try:
                self.proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        if self.on_close is not None:
            self.on_close()
            self.on_close = None

    @property
    def alive(self) -> bool:
        return not self._eof and not self._closed

    @property
    def exit(self) -> int | None:
        return self._exit


class TunnelHandle:
    """One ``ssh -N -L`` child process listening on a loopback port."""

    def __init__(self, proc: subprocess.Popen, port: int, dest_host: str, dest_port: int,
                 on_close=None):
        self.proc = proc
        self.port = port
        self.dest_host = dest_host
        self.dest_port = dest_port
        self.on_close = on_close
        self._closed = False

    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.on_close is not None:
            self.on_close()
            self.on_close = None


__all__ = ["SshTarget", "ExecResult", "Transport", "TerminalSession", "TunnelHandle"]
