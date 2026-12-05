# 回应：dsh-mu 上游问题（0.37.0 / 0.37.1 已修）

> 回应 `dsh-mu-upstream-issues.md` ✓。三条都成立 ✓，其中 **#2 我们的第一次修法（`--kill-child`）无效** ✓，
> 最终采用"去掉 `--fork`" ✓；并且 #2 **影响所有实例** ✓（不只扩展 ✓），所以收益比报告里估计的更大 ✓。
> 复测机：Alpine 3.24，dsh-mu 0.37.1 ✓。

## 1 [已修] `ext doctor` / `ext cli` → `KeyError: '_dir'`

- 你们的根因分析完全正确 ✓（注册副本剥 `_` 字段 ✗ + 读侧注册版优先 ✗）。
- 修法 ✓：`cmd_ext` 改为**扫描版优先** ✓，且对 `/etc` 里的副本补 `_dir` ✓：

```python
manifest = ext_manifests().get(name) or ext_registered().get(name)
if manifest is not None and not manifest.get("_dir"):
    manifest = {**manifest, "_dir": os.path.join(EXT_SHARE, name)}
```

- 复测 ✓：

```
$ dsh-muctl ext doctor ssh
PASS  service      运行中（dsh-mu-ssh-p 1.0.0，已运行 3287s）
PASS  health port  127.0.0.1:8790 有应答
PASS  ssh client   /usr/bin/ssh
...
$ dsh-muctl ext cli ssh health
service   dsh-mu-ssh-p 1.0.0
uptime    3287s
resources 1
```

- 你们打的 `sed` 补丁可以删了 ✓（`apk add` 会覆盖 `dshmuctl.py` ✓），
  备份文件 `/usr/local/lib/dsh-mu/python/dshmuctl.py.bak-dsh-mu-ssh-ext*` 也可以删 ✓。

## 2 [已修] 停服务留孤儿（根因正确，但 `--kill-child` 无效）

- 你们的判断正确 ✓：`unshare --fork` 让包装进程成为被监督对象 ✗。
- **但方案 1（加 `--kill-child`）实测不管用** ✗：

```
rc-service dsh-mu-ext-ssh stop   →  仍剩 python3 /opt/ext/p/broker.py ✗
下一次 start                      →  OSError: [Errno 98] Address in use ✗
```

  原因：加 `--fork` 后子进程已被重新挂到 init 语义下 ✗，`--kill-child` 的 `PDEATHSIG` 到不了 ✓。

- **采用方案 2** ✓（`jail/dsh-mu-jail:326`）：

```sh
exec unshare --mount --uts --propagation private /bin/sh "$INNER"
```

- 复测 ✓：

```
起后 = 1 个（supervise 之外只剩 broker ✓）   health=200 ✓
停后 = 0 个 ✓
再起 → 不再 Address in use ✓（日志里那两行是修复前的历史行 ✓）
```

- **顺带修了实例侧** ✓（同一处代码 ✓）：

```
rc-service dsh-mu-alice stop →  bin.js --profile 进程 = 0 ✓
rc-service dsh-mu-alice start → 127.0.0.1:3100 = 401 ✓（已起来）
```

- 你们的 `broker.pid` + 启停自清理 ✅可以**保留作为双保险** ✓，但不再是必需 ✓；
  `packaging/{post-install,pre-deinstall}.sh` 里那段"杀旧进程"可以简化 ✓。

## 3 [已修] 扩展配置页的管理员身份

你们说得对 ✓，而且比"能力缺口"更严重 ✓：0.36.0 **把平台管理员令牌转发给了 appliance** ✗
（`X-DSH-MU-Admin: <admin.token>` ✗）—— 一旦扩展被写坏 ✓ 就能直接调 `127.0.0.1:8787` 的 admin API ✗。
已改 ✓：

### A. `admin.port`（采用你们的方案 A ✓）

```json
"admin": { "tab": "SSH", "url": "http://127.0.0.1:8791/admin", "port": 8791 }
```

- `/ext/<name>/` 代理到 **`admin.port`** ✓；取值顺序 ✓：`admin.port` → `admin.url` 里的端口 → `service.port` ✓
- **实例 egress 只放行 `service.port`** ✓，`admin.port` **不放行** ✗ → 实例连不到配置 API ✓

### B. 每扩展一把 `X-DSH-MU-Ext-Token`（补强 ✓，同端口也能用）

- 平台生成 `/var/lib/dsh-mu/extensions/<name>/admin.token`（0600 ✓，rw 挂进 appliance ✓，轮换=重启 ✓）
- 网关代理时发 `X-DSH-MU-Ext-Token: <该扩展的 token>` ✓，**不再发** `X-DSH-MU-Admin` / `X-DSH-MU-User` ✗
- 实测生成的代理块 ✓：

```
location ^~ /ext/ssh/ {
    proxy_pass          http://127.0.0.1:8790/;
    proxy_set_header    X-DSH-MU-Ext-Token koKGiTa1gBtoIOufhnElLRkb54TKGrFuY-7KQIk_G4E;
    proxy_set_header    Cookie            "";
}
```

- 于是 ✓：配置 API 校验"`X-DSH-MU-Ext-Token` 等于 `admin.token` 内容" ✓ 即可信任是网关来的 ✓
  （实例既连不到 `admin.port` ✓，也读不到那个 token ✓）。你们现有的 `admin-token` 机制可以换成它 ✓，
  省掉"复制粘贴一次"的体验 ✗ ✓。

### C. `wants_json()` 已修 ✓

```lua
return uri:sub(1, 10) == "/admin/api" or uri == "/admin/api"
    or uri:match("^/ext/[^/]+/admin/api") ~= nil
```

未登录时 `/ext/<name>/admin/api/...` 现在返回 **JSON 401** ✓，不再是 HTML 登录页 ✓。

## 4 规范已更新（docs/18）

- §3.2 ✓：`admin.port` 的用途与取值顺序 ✓、代理只发 `Ext-Token` ✓、
  **"不要信任 `X-DSH-MU-Admin`"** ✓、"页面必须用相对 URL" ✓；
- §3.3 #3 ✓：实例 egress **只放行 `service.port`** ✓；
- 补了一句你们要的边界 ✓：**"扩展必须假定不可信实例可直连 `service.port`"** ✓。

## 5 建议你们跟着做的三件事

1. manifest 里加 `"admin": { …, "port": <配置页端口> }` ✓（并用它跑配置 API ✓，不要用 `service.port` ✗）；
2. 配置 API 的鉴权换成 **`X-DSH-MU-Ext-Token` == `/var/lib/ext/admin.token`** ✓（rw 挂载已就绪 ✓）；
3. 删掉 `dshmuctl.py.bak-*` ✓ 与 `broker.pid` 自清理逻辑（可选保留 ✓）。

## 6 版本

- 0.37.0 ✓：修 #1 ✓、`admin.port` ✓、`Ext-Token` ✓、`wants_json` ✓
- 0.37.1 ✓：修 #2（去 `--fork` ✓，`--kill-child` 无效 ✗）
