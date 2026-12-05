#!/bin/sh
# Pack the SSH extension as an unsigned Alpine package (apk-tools 3).
#
#   sh pack-apk.sh                          # dist/dsh-mu-ssh-ext-1.0.0-r0.apk
#   sh pack-apk.sh --out /tmp
#   sh pack-apk.sh --skip-rootfs            # development: package without the rootfs
#   --version is accepted only when it equals manifest.version (no override).
#
# The package lays out (requirement §9):
#
#   /usr/share/dsh-mu/extensions/ssh/
#       manifest.json
#       rootfs.tar.gz                     -> extracted to
#                                            /var/lib/dsh-mu/extensions/ssh/rootfs
#                                            by post-install (the platform's EXT_DATA)
#       admin/index.html
#       plugin/                           (new contract: plugin.dir)
#       bundles/dsh-client-ssh-<plugin-ver>.tgz (legacy 0.9x compatibility)
#       p/*.py
#       cli
#
# post-install runs `dsh-muctl ext reload` (register + plugin + start); the
# platform manages the jail (service.kind=jail), so no init.d unit is shipped.
# pre-deinstall asks the platform to stop; post-deinstall reloads/retires.
set -eu

SRC=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
VERSION=""
OUT="$SRC/dist"
SKIP_ROOTFS=0
ROOTFS=""
PKGREL=r0

say() { printf 'pack-apk: %s\n' "$*"; }
die() { printf 'pack-apk: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
	case "$1" in
		-o|--out) OUT="$2"; shift 2 ;;
		--version) VERSION="$2"; shift 2 ;;
		--rootfs) ROOTFS="$2"; shift 2 ;;
		--skip-rootfs) SKIP_ROOTFS=1; shift ;;
		-h|--help) sed -n '2,26p' "$0"; exit 0 ;;
		*) die "unknown argument: $1" ;;
	esac
done

# One version source: manifest.json.  --version is only a compatibility
# spelling for that same value, never an override.
MANIFEST_VERSION=$(python3 -c "import json;print(json.load(open('$SRC/manifest.json'))['version'])")
if [ -n "$VERSION" ] && [ "$VERSION" != "$MANIFEST_VERSION" ]; then
	die "--version=$VERSION 与 manifest.version=$MANIFEST_VERSION 不一致；版本源是 manifest.json"
fi
VERSION="$MANIFEST_VERSION"
[ -n "$VERSION" ] || die "cannot determine the version"

# Hard gate: manifest.version == APKBUILD.pkgver, plugin package/version and
# bundle name/inner package all agree.  This catches the "bumped manifest but
# forgot APKBUILD" mistake before any package is written.
sh "$SRC/scripts/check-versions.sh" --require-bundle

command -v apk >/dev/null 2>&1 || die "apk (apk-tools >= 3) is required"
apk --help 2>&1 | grep -q mkpkg || die "this apk has no mkpkg (apk-tools < 3?)"
command -v python3 >/dev/null 2>&1 || die "python3 is required"

# ---------------------------------------------------------------- staging
STAGE=$(mktemp -d "${TMPDIR:-/tmp}/dsh-mu-ssh-apk.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT INT TERM
PKG="$STAGE/pkg"
EXT="$PKG/usr/share/dsh-mu/extensions/ssh"

install_file() { # install_file <mode> <src> <dest-inside-package>
	_dst="$PKG$3"
	mkdir -p "$(dirname "$_dst")"
	install -m "$1" "$2" "$_dst"
}

install_file 0644 "$SRC/manifest.json" /usr/share/dsh-mu/extensions/ssh/manifest.json
install_file 0755 "$SRC/p/broker.py" /usr/share/dsh-mu/extensions/ssh/p/broker.py
for module in common store transport; do
	install_file 0644 "$SRC/p/$module.py" "/usr/share/dsh-mu/extensions/ssh/p/$module.py"
done
install_file 0644 "$SRC/admin/index.html" /usr/share/dsh-mu/extensions/ssh/admin/index.html
install_file 0755 "$SRC/cli" /usr/share/dsh-mu/extensions/ssh/cli

if [ -d "$SRC/plugin" ]; then
	mkdir -p "$EXT/plugin"
	cp -a "$SRC/plugin/." "$EXT/plugin/"
fi

for bundle in "$SRC"/bundles/*.tgz; do
	[ -e "$bundle" ] || continue
	install_file 0644 "$bundle" "/usr/share/dsh-mu/extensions/ssh/bundles/$(basename "$bundle")"
done
if ! ls "$EXT/bundles"/*.tgz >/dev/null 2>&1; then
	die "no plugin bundle: run 'node scripts/pack-plugin.mjs' first"
fi

for doc in README.md CHANGELOG.md REQUIREMENT.md; do
	[ -f "$SRC/$doc" ] && install_file 0644 "$SRC/$doc" "/usr/share/doc/dsh-mu-ssh-ext/$doc"
done
for doc in "$SRC"/docs/*.md; do
	[ -f "$doc" ] && install_file 0644 "$doc" "/usr/share/doc/dsh-mu-ssh-ext/docs/$(basename "$doc")"
done
for doc in "$SRC"/docs/releases/*.md; do
	[ -f "$doc" ] && install_file 0644 "$doc" "/usr/share/doc/dsh-mu-ssh-ext/docs/releases/$(basename "$doc")"
done
for doc in "$SRC"/issues/*.md; do
	[ -f "$doc" ] && install_file 0644 "$doc" "/usr/share/doc/dsh-mu-ssh-ext/issues/$(basename "$doc")"
done

# ------------------------------------------------------------------ rootfs
if [ "$SKIP_ROOTFS" = "0" ]; then
	if [ -z "$ROOTFS" ]; then
		ROOTFS="${DSHMU_EXT_DATA_ROOT:-/var/lib/dsh-mu/extensions}/ssh/rootfs"
	fi
	[ -x "$ROOTFS/usr/bin/python3" ] || die "no built rootfs at $ROOTFS (run build-rootfs.sh, or --skip-rootfs)"
	[ -x "$ROOTFS/usr/bin/ssh" ] || die "the rootfs at $ROOTFS lacks ssh"
	say "packing rootfs from $ROOTFS"
	tar czf "$STAGE/rootfs.tar.gz" -C "$ROOTFS" .
	mkdir -p "$EXT"
	mv "$STAGE/rootfs.tar.gz" "$EXT/rootfs.tar.gz"
else
	say "WARNING: packaging without a rootfs (the platform will skip registration)"
fi

# ----------------------------------------------------------------- package
mkdir -p "$OUT"
TARGET="$OUT/dsh-mu-ssh-ext-${VERSION}-${PKGREL}.apk"
say "packing $TARGET (unsigned v3)"

# apk mkpkg keeps only the LAST -I depends:; space separated, not comma separated.
DEPENDS="python3 tar gzip"
set -- \
	-I "name:dsh-mu-ssh-ext" \
	-I "version:${VERSION}-${PKGREL}" \
	-I "description:dsh-mu SSH extension: jailed SSH broker (service P) with a managed DSH plugin" \
	-I "url:https://github.com/dsh-mu/dsh-mu-ssh-ext" \
	-I "license:MIT" \
	-I "arch:noarch" \
	-I "origin:dsh-mu-ssh-ext" \
	-I "maintainer:dsh-mu maintainers <maintainers@dsh-mu.invalid>" \
	-I "depends:$DEPENDS"
for action in pre-install post-install pre-upgrade post-upgrade pre-deinstall post-deinstall; do
	[ -f "$SRC/packaging/$action.sh" ] && set -- "$@" -s "$action:$SRC/packaging/$action.sh"
done

apk mkpkg -F "$PKG" -o "$TARGET" "$@" || die "apk mkpkg failed"
say "done: $TARGET ($(du -h "$TARGET" | awk '{print $1}'))"
say "install: apk add --allow-untrusted $TARGET"
say "verify:  dsh-muctl ext list && dsh-muctl ext status ssh && dsh-muctl doctor"
