# 协议 v1 —— 插件 ↔ 服务 P

两边必须同时改：`p/common.py`（限额/常量）、`p/broker.py`（路由）、
`dsh/src/protocol.js`（客户端常量）。`p/tests/test_broker.py::ContractTest` 会检查
静态路由和数值限额是否漂移。

## 1. 传输与鉴权

dsh-mu ≥ 0.39 提供两个 unix socket（没有 TCP 端口）：

| socket | 谁能连 | 用途 |
|---|---|---|
| `/run/dsh-mu-ext/ssh/api.sock`（宿主 `/run/dsh-mu/ext/ssh/api/api.sock`） | **实例**（平台只读绑定） | `/broker/v1/*`、公开 `/health` |
| `/run/dsh-mu-ext/ssh/admin/admin.sock`（宿主 `/run/dsh-mu/ext/ssh/admin/admin.sock`） | **平台网关**（0700，不进实例） | 配置页 + `/admin/api/*`、公开 `/health` |

- 业务请求头：
  - `Authorization: Bearer <token>`（实例令牌，或挂载令牌）
  - `X-DSHMU-Plugin: dsh-mu-ssh/<version>`（只用于审计）
  - `X-DSHMU-Instance: <instance>`
  - 配置 API 额外要求 `X-DSH-MU-Ext-Token: <token>`，值等于平台写的
    `<data>/admin.token`（网关代理自动加；宿主 CLI 自己读）。
- 开发/测试可用 TCP 假 P（`brokerUrl` / `DSHMU_BROKER_URL`），生产不使用。
- 错误统一：

```json
{ "error": { "code": "no_such_mount", "message": "该挂载不存在或已过期", "hint": "请在「远端」面板重新挂载该资源" } }
```

- `hint` 必须可执行；所有文案中文、短句、无感叹号。
- 不得把 `token` / 端口 / 地址写进日志或返回给模型。

## 2. 公开端点（无令牌）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 平台探活（两个 socket 都提供）：`{ok, service, version, uptime_s, resources, mounts, problems}` |
| POST | `/broker/v1/pair` | `{instance, label?}` → 默认 `{state:"approved", token, expires_in:0, trusted:true}`（自动接入，令牌不过期）；`DSHMU_EXT_AUTO_PAIR=0` 时返回 `{state:"pending", pair, user_code, …}`，令牌 12h |
| POST | `/broker/v1/pair/{pair}` | 轮询：`{state:"pending"}` / `{state:"approved", token, expires_in}` / `{state:"denied"}` |

`api.sock` 上 `/`、`/admin`、`/admin/api/*` 一律 404（`no_route`）：配置页只在
admin socket 上。

接入：默认自动接入，`pair` 直接签发不过期令牌（`expires_in=0`），没有配对码/批准步骤；
`DSHMU_EXT_AUTO_PAIR=0` 时回到旧的 6 位配对码 + 人工批准流程（令牌 12h）。

## 3. 实例令牌端点

| 方法 | 路径 | 请求 → 响应 |
|---|---|---|
| GET | `/broker/v1/whoami` | → `{instance, user, kind:"session", plugin}` |
| GET | `/broker/v1/resources` | → `{resources:[{id, kind, caps, label}]}`（**无地址**） |
| GET | `/broker/v1/mounts?session=S&ancestors=A,B` | → `{mounts:[{mount, resource, label, caps, approval, expires_in, inherited_from}]}` |
| POST | `/broker/v1/mounts` | `{session, resource, caps?, approval?}` → `{mount, token, resource, label, caps, approval, expires_in:0, expires_at:0}`；`ttl` 被忽略，挂载不按时间过期 |
| DELETE | `/broker/v1/mounts/{mount}` | → `{ok, mount, resource}` |
| GET | `/broker/v1/mounts/{mount}` | → 挂载详情 |

- `caps` ⊆ 资源的 `caps`；申请不到任何能力 → `403 capability_denied`。
- `ttl` 夹在 `60 .. 43200` 秒；每实例最多 16 个挂载。
- 响应里的 `token` 是挂载级能力令牌（可选作 `Authorization`，只能用于该挂载）；
  插件不落盘、不外传。

## 4. 挂载级端点

都需要 `Authorization`（实例令牌，或**该挂载**的挂载令牌）+ 对应能力；
`approval=true` 的挂载还要求请求体 `approved: true`，否则 `403 approval_required`。

| 方法 | 路径 | 请求 → 响应 |
|---|---|---|
| POST | `.../{mount}/ssh/exec` | `{command, timeout_ms?, cwd?, approved?, session?}` → `{stdout, stderr, exit, seconds, truncated:{stdout,stderr}}` |
| POST | `.../{mount}/ssh/terminal` | `{op:"open", approved?}` → `{id, alive}`；`{op:"write", id, data}`；`{op:"read", id, wait_ms}` → `{id, output, dropped, alive, exit}`；`{op:"close", id}` |
| POST | `.../{mount}/ssh/upload` | `{path, content_b64, overwrite?, approved?}` → `{bytes}` |
| POST | `.../{mount}/ssh/download` | `{path, max_bytes?, approved?}` → `{bytes, content_b64}` |
| POST | `.../{mount}/tunnel` | `{target_index?, approved?}` → `{port, expires_at}` |
| POST | `.../{mount}/approval` | `{approval: boolean}` → 热切换该挂载的每条命令确认，无需重挂 |

限额（`p/common.py` ↔ `dsh/src/protocol.js`）：

| 名称 | 值 |
|---|---|
| `EXEC_DEFAULT_TIMEOUT_MS` | 30000 |
| `EXEC_MAX_TIMEOUT_MS` | 600000 |
| `EXEC_STDOUT_MAX` / `EXEC_STDERR_MAX` | 65536 / 16384（保留尾部） |
| `MAX_COMMAND_BYTES` | 65536 |
| `FILE_MAX_BYTES` | 8388608 |
| `TERMINAL_WAIT_MAX_MS` | 30000 |
| `TERMINAL_BUFFER_MAX` | 262144 |
| `MAX_MOUNTS_PER_INSTANCE` | 16 |
| `MAX_TERMINALS_PER_MOUNT` | 4 |

隧道：`target_index=0` 是资源自身地址；其它目标必须由管理员写进 catalog 的
`tunnels`，实例不能指定任意 host:port。

## 5. 管理员 API（只在管理端口 / 带令牌）

admin socket 上的配置页（`/`、`/admin`、`/index.html`，`/admin/` 302 到
`../admin`）是公开 HTML；所有 `/admin/api/*` 都要求
`X-DSH-MU-Ext-Token` 等于 `<data>/admin.token`，否则
`401 ext_token_required`。网关 `/ext/<name>/` 自动带这个头；宿主 CLI 自己读文件。
页面使用相对 `admin/api/…`（在 `/ext/ssh/` 下解析为 `/ext/ssh/admin/api/…`）。

`manifest.admin.url` 只是服务器侧说明（`http://unix/api`），浏览器不直连 socket。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/admin/api/state` | 资源 / 实例 / 挂载 / 审计尾巴 / health（自动接入时 pairs 为空） |
| GET | `/admin/api/audit?limit=100` | 审计事件 |
| POST | `/admin/api/resource` | `{action:"save"\|"delete"\|"verify", resource:{…}}`；`verify` 用当前密钥测试连接，返回 `{ok,exit,stdout,stderr}` |
| POST | `/admin/api/resource` | `{action:"register_key", resource:{id}, password, force?}` → 密码验证一次、生成 ed25519 并写入 `authorized_keys`；`force:true` 重新生成（只删除本扩展记录的那条旧公钥）；密码不保存。响应含 `fingerprint / key_comment / old_removed / replaced` |
| POST | `/admin/api/pair` | 兼容模式（`AUTO_PAIR=0`）：`{action:"approve"\|"deny", pair, user, trust?}` |
| POST | `/admin/api/instance` | `{action:"trust"\|"untrust"\|"revoke", instance}` |
| POST | `/admin/api/mount` | `{action:"revoke", mount}` |

资源对象（写）：`{id, address, user, caps, owner, allow, note, key_pem?, delete_key?, tunnels, login?}`；
`login = {terminal, exec?, map?}`，map 按实例名解析 `{target}`；不写 map 时 target=实例名。
读回时私钥永远只有 `has_key: true/false`。

## 6. 审计事件

`/var/lib/dsh-mu/extensions/ssh/audit.jsonl`，JSON Lines，字段白名单：

`ts, kind, ok, instance, user, session, mount, resource, caps, plugin, exit, seconds,
bytes, op, command_bytes, dropped, pair, trusted, count, detail, status`

`kind` 取值：`pair.request/approve/deny/approved/auto`、`mount`、`unmount`、
`mount.access_revoked`、`ssh.exec`、`ssh.terminal`、`ssh.tunnel`、`ssh.upload`、`ssh.download`、
`admin.resource.save/delete/verify/register_key`、`admin.instance.revoke`、
`instance.trust`。

**不含**：地址、端口、令牌、命令内容、文件内容。
