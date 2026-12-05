#!/bin/sh
# Optional end-to-end check with a real sshd (needs root and a writable /run/sshd).
#
#   sudo sh scripts/verify-sshd.sh
#
# Starts a throwaway sshd on 127.0.0.1, points the extension's broker at the real
# OpenSSH client and runs p/tests/test_sshd_integration.py.  This is the only
# place the fake ssh is not used; CI can skip it.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PORT=${SSHD_PORT:-22222}
WORK=$(mktemp -d "${TMPDIR:-/tmp}/dsh-mu-ssh-sshd.XXXXXX")
PIDFILE="$WORK/sshd.pid"

cleanup() {
	if [ -f "$PIDFILE" ]; then
		kill "$(cat "$PIDFILE")" 2>/dev/null || true
	fi
	rm -rf "$WORK"
}
trap cleanup EXIT INT TERM

command -v /usr/sbin/sshd >/dev/null 2>&1 || { echo "verify-sshd: sshd is not installed" >&2; exit 2; }
mkdir -p /run/sshd

ssh-keygen -q -t ed25519 -N '' -f "$WORK/host_key"
ssh-keygen -q -t ed25519 -N '' -f "$WORK/client_key"
cp "$WORK/client_key.pub" "$WORK/authorized_keys"
chmod 600 "$WORK/authorized_keys"

cat > "$WORK/sshd_config" <<EOF
Port $PORT
ListenAddress 127.0.0.1
HostKey $WORK/host_key
PidFile $PIDFILE
AuthorizedKeysFile $WORK/authorized_keys
PermitRootLogin yes
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
StrictModes no
LogLevel ERROR
AllowTcpForwarding yes
Subsystem sftp internal-sftp
EOF

/usr/sbin/sshd -f "$WORK/sshd_config" -E "$WORK/sshd.log"
sleep 1
if ! kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
	echo "verify-sshd: sshd did not start:" >&2
	cat "$WORK/sshd.log" >&2
	exit 1
fi

echo "verify-sshd: sshd on 127.0.0.1:$PORT; running the integration suite"
SSHD_TEST=1 DSHMU_SSHD_PORT="$PORT" DSHMU_SSHD_KEY="$WORK/client_key" \
	USER="$(id -un)" python3 "$ROOT/p/tests/test_sshd_integration.py" "$@"
