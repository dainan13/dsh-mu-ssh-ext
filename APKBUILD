# APKBUILD for dsh-mu-ssh-ext (ext-ui v1 / new platform contract).
#
# This packages the prebuilt extension tree.  Put (or symlink) the staged
# artifacts next to this file first:
#
#   rootfs.tar.gz   from build-rootfs.sh / the host's extension data
#   plugin/         from `node scripts/pack-plugin.mjs`
#
# Then, on an Alpine build host:
#
#   abuild -r
#
# The quick path remains `sh pack-apk.sh`; it produces the same installable
# unsigned v3 apk with triggers.  This file is for the long-term APKBUILD flow.
#
# The broker is platform-managed (service.kind=jail): no init.d unit is shipped.

pkgname=dsh-mu-ssh-ext
pkgver=2.1.4
pkgrel=0
pkgdesc="dsh-mu SSH extension: jailed SSH broker (service P) and managed DSH plugin"
url="https://github.com/dsh-mu/dsh-mu-ssh-ext"
arch="noarch"
license="MIT"
depends="python3 tar gzip"
makedepends=""
install="dsh-mu-ssh-ext.post-install dsh-mu-ssh-ext.pre-deinstall dsh-mu-ssh-ext.post-deinstall"
subpackages=""
source=""
builddir="$srcdir/$pkgname-$pkgver"

build() {
	# Refuse to build from a checkout whose APKBUILD drifted from manifest.json.
	manifest_ver=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$startdir/manifest.json" | head -1)
	if [ "$pkgver" != "$manifest_ver" ]; then
		echo "APKBUILD pkgver=$pkgver, manifest.version=$manifest_ver; 改 manifest 后忘了改 APKBUILD？" >&2
		return 1
	fi
}

package() {
	local ext="$pkgdir/usr/share/dsh-mu/extensions/ssh"
	install -Dm644 "$startdir/manifest.json" "$ext/manifest.json"
	install -Dm755 "$startdir/p/broker.py" "$ext/p/broker.py"
	install -Dm644 "$startdir/p/common.py" "$ext/p/common.py"
	install -Dm644 "$startdir/p/store.py" "$ext/p/store.py"
	install -Dm644 "$startdir/p/transport.py" "$ext/p/transport.py"
	install -Dm644 "$startdir/admin/index.html" "$ext/admin/index.html"
	install -Dm755 "$startdir/cli" "$ext/cli"

	if [ -d "$startdir/plugin" ]; then
		mkdir -p "$ext/plugin"
		cp -a "$startdir/plugin/." "$ext/plugin/"
	fi
	if [ -f "$startdir/rootfs.tar.gz" ]; then
		install -Dm644 "$startdir/rootfs.tar.gz" "$ext/rootfs.tar.gz"
	fi

	# Keep the legacy bundle during the 0.9x -> new-contract transition; the
	# new platform reads plugin/ via manifest.plugin.dir.
	if [ -d "$startdir/bundles" ]; then
		mkdir -p "$ext/bundles"
		cp -a "$startdir/bundles/." "$ext/bundles/"
	fi

	install -Dm644 "$startdir/README.md" "$pkgdir/usr/share/doc/dsh-mu-ssh-ext/README.md"
	install -Dm644 "$startdir/CHANGELOG.md" "$pkgdir/usr/share/doc/dsh-mu-ssh-ext/CHANGELOG.md"
	for doc in "$startdir"/docs/*.md; do
		[ -f "$doc" ] || continue
		install -Dm644 "$doc" "$pkgdir/usr/share/doc/dsh-mu-ssh-ext/docs/$(basename "$doc")"
	done
	for doc in "$startdir"/docs/releases/*.md; do
		[ -f "$doc" ] || continue
		install -Dm644 "$doc" "$pkgdir/usr/share/doc/dsh-mu-ssh-ext/docs/releases/$(basename "$doc")"
	done
	for doc in "$startdir"/issues/*.md; do
		[ -f "$doc" ] || continue
		install -Dm644 "$doc" "$pkgdir/usr/share/doc/dsh-mu-ssh-ext/issues/$(basename "$doc")"
	done
}
