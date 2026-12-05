#!/bin/sh
# pre-deinstall: the platform's service manager is authoritative; there is no
# init.d unit to stop.  Ask the platform to stop the jail, then clear a stale
# pid file left by a killed broker.  The data directory is preserved.
set -eu
DSHMUCTL=/usr/local/sbin/dsh-muctl
if [ -x "$DSHMUCTL" ]; then
	"$DSHMUCTL" ext stop ssh >/dev/null 2>&1 || true
elif command -v dsh-muctl >/dev/null 2>&1; then
	dsh-muctl ext stop ssh >/dev/null 2>&1 || true
fi
# The single-instance flock in p/broker.py makes a second broker exit; this pid
# file is only a fallback for a broker killed before it could release the lock.
PIDF=/var/lib/dsh-mu/extensions/ssh/broker.pid
if [ -f "$PIDF" ]; then
	pid=$(cat "$PIDF" 2>/dev/null || true)
	case "$pid" in
		''|*[!0-9]*) ;;
		*) if [ -r "/proc/$pid/cmdline" ] && grep -q "broker.py" "/proc/$pid/cmdline" 2>/dev/null; then
			kill "$pid" 2>/dev/null || true
			sleep 1
		fi ;;
	esac
	rm -f "$PIDF"
fi
echo "dsh-mu-ssh-ext: stopped (data in /var/lib/dsh-mu/extensions/ssh is preserved)"
exit 0
