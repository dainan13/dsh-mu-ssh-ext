#!/bin/sh
# Build the extension's own rootfs.
#
# The host stays untouched: python3 + the OpenSSH client live *inside* this
# rootfs, so an appliance never depends on what the platform OS happens to
# ship (requirement §7.8).
#
#   sh build-rootfs.sh                      # from the Alpine mirror (needs network)
#   DSHMU_EXT_TEST_ROOTFS=/path sh build-rootfs.sh   # reuse an existing jail
#   DSHMU_EXT_DATA_ROOT=/tmp/ext sh build-rootfs.sh  # build somewhere else
#
# Result: $DSHMU_EXT_DATA_ROOT/ssh/rootfs  (the platform's EXT_DATA layout).
set -eu

NAME=ssh
VER=${ALPINE_VERSION:-3.22}
ALPINE_MIRROR=${ALPINE_MIRROR:-https://dl-cdn.alpinelinux.org/alpine}
DATA_ROOT=${DSHMU_EXT_DATA_ROOT:-/var/lib/dsh-mu/extensions}
TARGET="$DATA_ROOT/$NAME/rootfs"
# util-linux provides the real setpriv: the platform jail runs
# `setpriv --bounding-set=-all ...`, which BusyBox's setpriv applet lacks.
PACKAGES="python3 openssh-client tzdata ca-certificates util-linux"

say() { printf 'build-rootfs: %s\n' "$*"; }
die() { printf 'build-rootfs: %s\n' "$*" >&2; exit 1; }

if [ -n "${DSHMU_EXT_TEST_ROOTFS:-}" ]; then
	[ -x "$DSHMU_EXT_TEST_ROOTFS/usr/bin/python3" ] || \
		die "$DSHMU_EXT_TEST_ROOTFS has no /usr/bin/python3"
	say "linking $TARGET -> $DSHMU_EXT_TEST_ROOTFS (test mode)"
	mkdir -p "$(dirname "$TARGET")"
	rm -rf "$TARGET"
	ln -s "$DSHMU_EXT_TEST_ROOTFS" "$TARGET"
	exit 0
fi

command -v curl >/dev/null 2>&1 || die "curl is required"
command -v tar >/dev/null 2>&1 || die "tar is required"
ARCH=$(uname -m)
case "$ARCH" in
	x86_64|aarch64|armv7|x86) : ;;
	*) die "unsupported architecture: $ARCH" ;;
esac

mkdir -p "$DATA_ROOT/$NAME"
rm -rf "$TARGET"
mkdir -p "$TARGET"
TMP=$(mktemp -d "${TMPDIR:-/tmp}/dsh-mu-ssh-rootfs.XXXXXX")
trap 'rm -rf "$TMP"' EXIT INT TERM

URL="$ALPINE_MIRROR/v$VER/releases/$ARCH/alpine-minirootfs-$VER.0-$ARCH.tar.gz"
say "fetching $URL"
curl -fsSL "$URL" -o "$TMP/rootfs.tar.gz"
tar xzf "$TMP/rootfs.tar.gz" -C "$TARGET"

mkdir -p "$TARGET/etc"
if [ -f /etc/resolv.conf ] && [ ! -s "$TARGET/etc/resolv.conf" ]; then
	cp /etc/resolv.conf "$TARGET/etc/resolv.conf"
fi

say "installing $PACKAGES inside the rootfs"
chroot "$TARGET" /bin/sh -c "
	set -eu
	printf '%s\n' '$ALPINE_MIRROR/v$VER/main' '$ALPINE_MIRROR/v$VER/community' > /etc/apk/repositories
	apk add --no-cache $PACKAGES
	rm -rf /var/cache/apk/*
"

[ -x "$TARGET/usr/bin/python3" ] || die "python3 is missing from the rootfs"
[ -x "$TARGET/usr/bin/ssh" ] || die "ssh is missing from the rootfs"
mkdir -p "$TARGET/var/lib/ext" "$TARGET/opt/ext"

say "rootfs ready: $TARGET ($(du -sh "$TARGET" | awk '{print $1}'))"
say "next: dsh-muctl ext reload"
