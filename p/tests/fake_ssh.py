#!/usr/bin/env python3
"""A tiny ``ssh`` stand-in used only by the extension's own tests.

The broker talks to the OpenSSH client as a subprocess, so the tests can point
``DSHMU_SSH_BIN`` at this file and exercise the complete transport surface
(exec, interactive shell, ``cat``/``head`` transfers, ``-N -L`` tunnels)
without a real sshd:

  FAKE_REMOTE_ROOT       directory that plays the remote filesystem
  FAKE_SSH_LOG           append one JSON argv line per invocation
  FAKE_TUNNEL_TARGET_PORT  TCP port the fake tunnel forwards to
"""
from __future__ import annotations

import json
import os
import re
import shlex
import socket
import socketserver
import sys
import threading
import time

ROOT = os.environ.get("FAKE_REMOTE_ROOT") or "/tmp/dsh-mu-fake-remote"
LOG = os.environ.get("FAKE_SSH_LOG") or ""


def record() -> None:
    if not LOG:
        return
    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(sys.argv[1:]) + "\n")


def remote_root() -> str:
    os.makedirs(ROOT, exist_ok=True)
    return ROOT


def remote_path(path: str) -> str:
    path = path.lstrip("/")
    return os.path.join(remote_root(), path)


def serve_tunnel(listen_port: int, target_port: int) -> None:
    class Forward(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            try:
                upstream = socket.create_connection(("127.0.0.1", target_port), timeout=5)
            except OSError:
                return
            def pump(src, dst):
                try:
                    while True:
                        chunk = src.recv(4096)
                        if not chunk:
                            break
                        dst.sendall(chunk)
                except OSError:
                    pass
                finally:
                    try:
                        dst.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
            threading.Thread(target=pump, args=(self.request, upstream), daemon=True).start()
            pump(upstream, self.request)
            upstream.close()

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    with Server(("127.0.0.1", listen_port), Forward) as server:
        server.serve_forever()


def interactive_shell() -> int:
    sys.stdout.write("fake-shell> ")
    sys.stdout.flush()
    for line in sys.stdin:
        text = line.rstrip("\n")
        if text.strip() == "exit":
            return 0
        sys.stdout.write(f"line: {text}\n")
        sys.stdout.write("fake-shell> ")
        sys.stdout.flush()
    return 0


def run_command(command: str) -> int:
    # Optional cwd prefix from the broker: cd '<dir>' && <command>
    if command.startswith("cd "):
        head, _, tail = command.partition(" && ")
        directory = shlex.split(head)[1] if len(shlex.split(head)) > 1 else "."
        try:
            os.chdir(directory)
        except OSError as exc:
            sys.stderr.write(f"cd: {exc}\n")
            return 1
        command = tail
    if command.startswith("__sleep"):
        time.sleep(float(command.split()[1]) if len(command.split()) > 1 else 5)
        return 0
    match = re.match(r"^cat > (.+)$", command)
    if match:
        target = remote_path(shlex.split(match.group(1))[0])
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        data = sys.stdin.buffer.read()
        with open(target, "wb") as handle:
            handle.write(data)
        return 0
    match = re.match(r"^head -c (\d+) (.+)$", command)
    if match:
        limit = int(match.group(1))
        target = remote_path(shlex.split(match.group(2))[0])
        try:
            with open(target, "rb") as handle:
                sys.stdout.buffer.write(handle.read(limit))
        except OSError as exc:
            sys.stderr.write(f"head: {exc}\n")
            return 1
        return 0
    match = re.match(r"^test -e (.+?)(?: && echo yes \|\| echo no)?$", command)
    if match:
        target = remote_path(shlex.split(match.group(1))[0])
        sys.stdout.write("yes\n" if os.path.exists(target) else "no\n")
        return 0
    if "printf 'dsh-mu-ssh ok" in command:
        sys.stdout.write("dsh-mu-ssh ok\nFakeOS\n")
        return 0
    if command.startswith("exit "):
        return int(command.split()[1])
    sys.stdout.write(json.dumps({"argv": sys.argv[1:], "command": command}) + "\n")
    return 0


def main() -> int:
    record()
    args = sys.argv[1:]
    listen_port = None
    for index, token in enumerate(args):
        if token == "-L" and index + 1 < len(args):
            spec = args[index + 1]
            match = re.match(r"^127\.0\.0\.1:(\d+):(.+):(\d+)$", spec)
            if match:
                listen_port = int(match.group(1))
    interactive = "-tt" in args
    command = ""
    if "--" in args:
        command = args[-1]
    elif not interactive:
        command = args[-1] if args and not args[-1].startswith("-") and "@" in args[-1] else ""
    if listen_port is not None:
        target = int(os.environ.get("FAKE_TUNNEL_TARGET_PORT") or "0")
        if target <= 0:
            sys.stderr.write("fake-ssh: FAKE_TUNNEL_TARGET_PORT is not set\n")
            return 2
        serve_tunnel(listen_port, target)
        return 0
    if interactive:
        return interactive_shell()
    if not command:
        return 0
    return run_command(command)


if __name__ == "__main__":
    sys.exit(main())
