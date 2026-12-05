#!/bin/sh
# Build the three release assets and (when git is available) create the tag.
#
#   sh scripts/release.sh --rootfs /path/to/rootfs
#   sh scripts/release.sh --rootfs ... --release-dir /tmp/release --push
#
# Assets (same bytes):
#   <name>.apk
#   <name>-<version>-r0.apk
#   SHA256SUMS
#
# The release notes are extracted from CHANGELOG.md's same-version section and
# must contain product behaviour only (no machine names, IPs, or test counts).
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
ROOTFS=""
RELEASE_DIR=""
PUSH=0

say() { printf 'release: %s\n' "$*"; }
die() { printf 'release: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
	case "$1" in
		--rootfs) ROOTFS="$2"; shift 2 ;;
		--release-dir) RELEASE_DIR="$2"; shift 2 ;;
		--push) PUSH=1; shift ;;
		-h|--help) sed -n '2,20p' "$0"; exit 0 ;;
		*) die "unknown argument: $1" ;;
	esac
done

command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v node >/dev/null 2>&1 || die "node is required to build the plugin bundle"

ver=$(python3 -c "import json;print(json.load(open('$ROOT/manifest.json'))['version'])")
[ -n "$ver" ] || die "manifest.json has no version"

# Let the release script be the one place that follows manifest.json; the
# checker then verifies the result instead of silently accepting drift.
pkgver=$(sed -n 's/^pkgver=//p' "$ROOT/APKBUILD" | head -1)
if [ "$pkgver" != "$ver" ]; then
	say "syncing APKBUILD pkgver $pkgver -> $ver"
	sed -i "s/^pkgver=.*/pkgver=$ver/" "$ROOT/APKBUILD"
fi

sh "$ROOT/scripts/check-versions.sh"
say "building plugin bundle"
(cd "$ROOT" && node scripts/pack-plugin.mjs)
sh "$ROOT/scripts/check-versions.sh" --require-bundle

build_out=${BUILD_OUT:-"$ROOT/dist"}
if [ -n "$ROOTFS" ]; then
	sh "$ROOT/pack-apk.sh" --rootfs "$ROOTFS" --out "$build_out"
else
	sh "$ROOT/pack-apk.sh" --out "$build_out"
fi

versioned="$build_out/dsh-mu-ssh-ext-$ver-r0.apk"
[ -f "$versioned" ] || die "missing $versioned"
release_dir=${RELEASE_DIR:-"$build_out/release/$ver"}
mkdir -p "$release_dir"
cp -f "$versioned" "$release_dir/dsh-mu-ssh-ext-$ver-r0.apk"
cp -f "$versioned" "$release_dir/dsh-mu-ssh-ext.apk"

# Release notes: same-version CHANGELOG section only.  Do not copy the full
# changelog (older entries may contain internal details).
{
	printf '# dsh-mu-ssh-ext %s\n\n' "$ver"
	awk -v v="$ver" '
		$0 == "## " v { inside=1; next }
		inside && /^## / { exit }
		inside { print }
	' "$ROOT/CHANGELOG.md"
} > "$release_dir/RELEASE_NOTES.md"
[ "$(wc -l < "$release_dir/RELEASE_NOTES.md")" -gt 2 ] || die "CHANGELOG has no usable $ver section"

(
	cd "$release_dir"
	sha256sum dsh-mu-ssh-ext.apk "dsh-mu-ssh-ext-$ver-r0.apk" > SHA256SUMS
)
say "assets in $release_dir:"
ls -l "$release_dir"
say "sha256:"
cat "$release_dir/SHA256SUMS"

tag="v$ver"
if command -v git >/dev/null 2>&1; then
	if git rev-parse --git-dir >/dev/null 2>&1; then
		if git rev-parse -q --verify "refs/tags/$tag" >/dev/null; then
			die "tag $tag already exists"
		fi
		git tag -a "$tag" -m "dsh-mu-ssh-ext $ver"
		say "created tag $tag"
		if [ "$PUSH" = "1" ]; then
			git push origin "$tag"
			say "pushed tag $tag"
		else
			say "push with: git push origin $tag"
		fi
	else
		say "no git work tree; tag not created"
	fi
else
	say "git is not installed; tag $tag must be created in the repository environment"
fi
