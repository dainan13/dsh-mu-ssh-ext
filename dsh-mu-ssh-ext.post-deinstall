#!/bin/sh
# post-deinstall: the manifest is gone now, so a reload retires the extension:
# service stopped, jail conf removed, its plugin bundle marked `orphaned`.
# Instance data (catalog, keys, audit) is intentionally left in place.
set -eu
if [ -x /usr/local/sbin/dsh-muctl ]; then
	dsh-muctl ext reload || true
fi
exit 0
