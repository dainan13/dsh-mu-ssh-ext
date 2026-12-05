#!/bin/sh
# Hard version consistency checks for one extension repository.
#
#   sh scripts/check-versions.sh                 # source checks; bundles optional
#   sh scripts/check-versions.sh --require-bundle # build/release checks
#
# The extension version lives in manifest.json.  The plugin has its own
# version in plugin/package.json; the legacy bundle in bundles/ is named and
# packed from that plugin version, never from the extension version.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
REQUIRE_BUNDLE=0
case "${1:-}" in
	"") ;;
	--require-bundle) REQUIRE_BUNDLE=1 ;;
	*) echo "usage: $0 [--require-bundle]" >&2; exit 2 ;;
esac

command -v python3 >/dev/null 2>&1 || { echo "check-versions: python3 required" >&2; exit 1; }
command -v tar >/dev/null 2>&1 || { echo "check-versions: tar required" >&2; exit 1; }

json_get() { # json_get <file> <python expression using d>
	python3 - "$1" "$2" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as handle:
    d = json.load(handle)
print(eval(sys.argv[2], {"__builtins__": {}}, {"d": d}))
PY
}

die() { echo "check-versions: $*" >&2; exit 1; }

[ -f "$ROOT/manifest.json" ] || die "missing manifest.json"
[ -f "$ROOT/APKBUILD" ] || die "missing APKBUILD"
[ -f "$ROOT/CHANGELOG.md" ] || die "missing CHANGELOG.md"

ver=$(json_get "$ROOT/manifest.json" 'd.get("version", "")')
[ -n "$ver" ] || die "manifest.json has no version"
pkgver=$(sed -n 's/^pkgver=//p' "$ROOT/APKBUILD" | head -1)
[ -n "$pkgver" ] || die "APKBUILD has no pkgver"
if [ "$ver" != "$pkgver" ]; then
	die "manifest.version=$ver, APKBUILD.pkgver=$pkgver 不一致；改 manifest 后忘了改 APKBUILD？"
fi

plugin_dir=$(json_get "$ROOT/manifest.json" '(d.get("plugin") or {}).get("dir", "")')
[ -n "$plugin_dir" ] || die "manifest.plugin.dir is missing"
plugin_pkg="$ROOT/$plugin_dir/package.json"
[ -f "$plugin_pkg" ] || die "manifest.plugin.dir=$plugin_dir has no package.json; run node scripts/pack-plugin.mjs"

plugin_name=$(json_get "$plugin_pkg" 'd.get("name", "")')
plugin_ver=$(json_get "$plugin_pkg" 'd.get("version", "")')
[ -n "$plugin_name" ] || die "$plugin_dir/package.json has no name"
[ -n "$plugin_ver" ] || die "$plugin_dir/package.json has no version"

# The generated plugin/ must match the plugin source in dsh/ when that source
# exists; this catches "bumped dsh/package.json but forgot to repack plugin/".
source_pkg="$ROOT/dsh/package.json"
if [ -f "$source_pkg" ]; then
	source_name=$(json_get "$source_pkg" 'd.get("name", "")')
	source_ver=$(json_get "$source_pkg" 'd.get("version", "")')
	[ "$source_name" = "$plugin_name" ] || die "dsh/package.json name=$source_name, plugin/package.json name=$plugin_name"
	[ "$source_ver" = "$plugin_ver" ] || die "dsh/package.json version=$source_ver, plugin/package.json version=$plugin_ver; run node scripts/pack-plugin.mjs"
fi

ext_name=$(json_get "$ROOT/manifest.json" 'd.get("name", "")')
[ -n "$ext_name" ] || die "manifest.json has no name"
bundle_name=dsh-client-$ext_name-$plugin_ver.tgz
bundle_dir="$ROOT/bundles"
if [ "$REQUIRE_BUNDLE" = "1" ] && [ ! -f "$bundle_dir/$bundle_name" ]; then
	die "missing bundles/$bundle_name; run node scripts/pack-plugin.mjs (bundle name must use the plugin version, not the extension version)"
fi
if [ -d "$bundle_dir" ]; then
	for bundle in "$bundle_dir"/*.tgz; do
		[ -e "$bundle" ] || continue
		base=$(basename "$bundle")
		[ "$base" = "$bundle_name" ] || die "stale bundle bundles/$base; expected bundles/$bundle_name (plugin version $plugin_ver, extension version $ver)"
		packed=$(tar xzf "$bundle" -O package/package.json 2>/dev/null) || die "cannot read $base"
		packed_name=$(printf '%s' "$packed" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("name",""))')
		packed_ver=$(printf '%s' "$packed" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("version",""))')
		[ "$packed_name" = "$plugin_name" ] || die "bundles/$base contains $packed_name, expected $plugin_name"
		[ "$packed_ver" = "$plugin_ver" ] || die "bundles/$base contains version $packed_ver, expected $plugin_ver"
	done
fi

grep -q "^## $ver\( \|$\)" "$ROOT/CHANGELOG.md" || die "CHANGELOG.md has no '## $ver' section"

echo "check-versions: extension=$ver APKBUILD=$pkgver plugin=$plugin_name@$plugin_ver"
if [ "$REQUIRE_BUNDLE" = "0" ] && [ ! -f "$bundle_dir/$bundle_name" ]; then
	echo "check-versions: bundle not built yet (optional for source check; pack-apk requires it)"
fi
