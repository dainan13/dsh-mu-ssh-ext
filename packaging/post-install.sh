#!/bin/sh
# post-install: extract the rootfs the platform's EXT_DATA layout expects, then
# let the platform register the extension (manifest scan + plugin bundle import +
# service start). See docs/18-跨端插件与资源代理.md §3.3.
set -eu

EXT=/usr/share/dsh-mu/extensions/ssh
DATA=/var/lib/dsh-mu/extensions/ssh

mkdir -p "$DATA"

if [ -f "$EXT/rootfs.tar.gz" ]; then
	if [ -x "$DATA/rootfs/usr/bin/python3" ]; then
		echo "dsh-mu-ssh-ext: rootfs already present, keeping it"
	else
		echo "dsh-mu-ssh-ext: extracting rootfs to $DATA/rootfs"
		rm -rf "$DATA/rootfs"
		mkdir -p "$DATA/rootfs"
		tar xzf "$EXT/rootfs.tar.gz" -C "$DATA/rootfs"
	fi
fi

# The extension directory is mounted read-only in the jail, so the entry point
# must already be executable; keep that true even after a careless unzip.
chmod +x "$EXT/p/broker.py" "$EXT/cli" 2>/dev/null || true

# A replaced jail can leave the previous broker alive if it was killed before
# cleanup.  The pid file is a fallback: the new broker's flock in p/broker.py is
# what actually enforces one instance.
PIDF=/var/lib/dsh-mu/extensions/ssh/broker.pid
if [ -f "$PIDF" ]; then
	old=$(cat "$PIDF" 2>/dev/null || true)
	case "$old" in
		''|*[!0-9]*) ;;
		*) if [ -r "/proc/$old/cmdline" ] && grep -q "broker.py" "/proc/$old/cmdline" 2>/dev/null; then
			echo "dsh-mu-ssh-ext: stopping the previous broker (pid $old)"
			kill "$old" 2>/dev/null || true
			sleep 1
		fi ;;
	esac
	rm -f "$PIDF"
fi

DSHMUCTL=/usr/local/sbin/dsh-muctl
if [ -x "$DSHMUCTL" ]; then
	echo "dsh-mu-ssh-ext: registering with dsh-muctl ext reload"
	"$DSHMUCTL" ext reload || echo "dsh-mu-ssh-ext: ext reload reported a problem; run dsh-muctl doctor" >&2
	# A new manifest may widen net.egress (e.g. 192.168/16); reload alone does
	# not re-render the nftables chains on 1.9.x, so refresh them explicitly.
	"$DSHMUCTL" egress restore >/dev/null 2>&1 || true
else
	echo "dsh-mu-ssh-ext: dsh-muctl is not installed yet; run 'dsh-muctl ext reload' after installing dsh-mu" >&2
fi

cat <<'TXT'

  SSH 扩展已安装。下一步：

    1) dsh-muctl ext status ssh         # 服务 / api+admin sock / data / egress
    2) dsh-muctl ext cli ssh doctor     # 扩展自检
    3) dsh-muctl instance restart <实例> # api.sock 只在实例启动时绑定
    4) 后台「插件」页打开配置页（/ext/ssh/）添加资源，
       或在实例的「远端」面板批准实例配对。

TXT
exit 0
