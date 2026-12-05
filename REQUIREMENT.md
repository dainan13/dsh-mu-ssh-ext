# 需求：dsh-mu SSH 扩展（跨端）

> **术语**（别混用，规范 §1.5）✓
> - **扩展** = 一个 apk 包 ✓：`dsh-mu-ssh-ext-<ver>.apk` ✓（自带 rootfs ✓、受管 jail ✓、服务 P ✓、
>   以及它携带的 dsh 插件 ✓）
> - **插件** = dsh 侧的 npm 包 ✓：`@dsh-mu/dsh-ssh` ✓，装进实例 ✓
>
> **先读规范**：`../dsh-mu/docs/18-跨端插件与资源代理.md` ✓
> 本文只写"这个扩展要做什么"✓；技术标准（清单字段 ✓、令牌交付 ✓、API ✓、UX ✓、安全约束 ✓）
> 一律以规范为准 ✓，不要在本目录另立一套 ✗。

## 1. 一句话

做一个 **SSH 扩展** ✓：用户在自己的 DSH 面板里看到**平台分配的主机** ✓ → 挂载到当前会话 ✓ →
模型就能在这个会话里执行命令 / 开终端 / 传文件 ✓；
而**真实地址与私钥始终留在扩展的 jail 里**（服务 P ✓），实例既看不到也直连不了 ✗。

## 2. 为什么不是"再写一个 dsh-ssh"

`@lemoncat7/dsh-ssh` 把所有东西放在实例里 ✓（主机表 ✓、凭据 ✓、`injections[]` ✓、闸门 ✓）——
对"用户自己的机器"合适 ✓，但我们的场景要求：**地址不给实例 ✓、凭据不进 jail ✓、审计在平台 ✓**。
所以体验要**像它** ✓（面板 + 会话挂载 ✓），实现必须**跨端** ✓（闸门在 P 里 ✓）。

## 3. 角色与边界

```
实例（不可信）                     扩展的受管 jail（可信，服务 P）            目标
┌───────────────────────┐        ┌──────────────────────────────┐
│ 插件：面板 + 工具      │  HTTP  │ 服务 P                        │  ssh  │ dockerA:22
│ · 只拿 resource 名字   │───────▶│ · catalog：地址/凭据/配额      │──────▶│ db-prod:3306
│ · 只拿一次性 token     │ 8790   │ · mounts：会话级授权           │       │
│ · 不存长期凭据         │        │ · 连接池 / exec / sftp / 隧道  │       │
└───────────────────────┘        │ · 审计（append-only jsonl）    │       │
                                 └──────────────────────────────┘
```

- 平台只负责**跑这个 jail** ✓ + 放行 loopback 端口 ✓ + 注入 admin 页 ✓ + 分发插件 ✓（规范 §3）
- P 的运行时（python3 + `py3-asyncssh` ✓）**装在扩展自己的 rootfs 里** ✓ —— 宿主不加依赖 ✓

## 4. 用户看到的样子

**① 后台「扩展」页**（平台提供 ✓）
```
扩展   版本    说明            服务     端口  出网         操作
ssh    1.0.0   SSH 资源代理    running  8790  10.0.0.0/8   配置 停止 重启
```
点「配置」→ iframe 打开**扩展自带的配置页** ✓（资源增删改 ✓、谁能挂载 ✓、审计查看 ✓）

**② 实例里的插件面板**
```
远端（SSH）
  当前会话已挂载 ─────────────────────────────
    dockerA        ssh:exec · ssh:terminal      每条命令需确认 ☑     [卸载]
  可挂载 ────────────────────────────────────
    dockerB        ssh:exec · ssh:terminal                          [挂载]
    db-prod        ssh:exec                                         [挂载]

  说明：主机由平台分配；本面板不显示地址与凭据 ✓
```
- 「挂载」→ 弹窗确认（每条命令需确认 ✓ / 允许终端 ✓）→ 出现在"已挂载" ✓
- 「卸载」→ 立即失效 ✓
- **不显示** IP/端口/用户名/私钥/令牌 ✗

## 5. 模型可用的工具（`ssh_` 前缀）

| 工具 | 需要 | 行为 |
|---|---|---|
| `mu_ssh_list` | — | 列出**本会话已挂载**的资源（名字 + 能力 ✓） |
| `mu_ssh_exec` | `ssh:exec` | 执行一次命令 ✓ 返回 stdout/stderr/exit ✓ |
| `mu_ssh_terminal` | `ssh:terminal` | 交互终端 ✓（经 P 的一次性本地端口 ✓） |
| `mu_ssh_upload` / `mu_ssh_download` | `ssh:transfer` | 文件传输 ✓ |

**闸门**（每个工具第一步）✓：

```ts
const mount = requireMount(sessionId)   // 未挂载 ⇒ 抛错
throw new Error('当前会话没有挂载任何 SSH 资源，请让用户在「远端」面板挂载后再试。')
```

## 6. 与 P 的接口（规范 §4.5）

```
GET    /broker/v1/resources                     → 可挂载清单（名字/能力，无地址）
POST   /broker/v1/mounts {session, resource, caps, approval}
DELETE /broker/v1/mounts/{mount}
POST   /broker/v1/mounts/{mount}/ssh/exec {command, timeout_ms}
POST   /broker/v1/mounts/{mount}/tunnel         → {port}（终端/传输用）
GET    /health                                  → 平台探活
GET    /admin                                   → 扩展自带配置页
```
- 每个业务请求带 `Authorization: Bearer <token>` + `X-DSHMU-Plugin: dsh-mu-ssh/<ver>` ✓
- `token` 一次性交付（`${DSH_HOME}/.dsh-mu/broker.fifo` ✓，读走即删 ✓，单次 ✓，5 分钟 ✓）
- **不得**把 `port` / `token` 写进日志、面板或返回给模型 ✗

## 7. 验收标准

1. **看不到地址** ✓：面板 / 日志 / 工具返回值里都搜不到资源 IP、端口、用户名 ✓
2. **未挂载不可用** ✓：`mu_ssh_exec` 在未挂载的会话里报错 ✓，文案指向"去面板挂载" ✓
3. **会话隔离** ✓：同一实例两个会话 ✓，A 挂载的资源在 B 不可用 ✓
4. **撤销即时** ✓：卸载/会话结束后 ✓，工具与 tunnel 端口立即失效 ✓
5. **子会话继承** ✓：子 agent 可用父会话 mounts ✓；父撤销 → 子同时失效 ✓
6. **审批** ✓：`approval=true` 时每条命令都要人在面板确认 ✓
7. **无凭据落盘** ✓：实例 home 里搜不到私钥/密码/长期 token ✓
8. **自带运行时** ✓：宿主**不需要**装 python3/asyncssh/ssh ✓（都在扩展 rootfs 里 ✓）
9. **插件受管** ✓：`bundles/@dsh-mu/dsh-ssh-<ver>.tgz` 导入后显示 `随扩展` ✓，
   `/admin` 不能删除或更新它 ✓（升级 = 换扩展 apk ✓）
10. **三开关可用** ✓：受保护 / 预装 / 推送 对它携带的插件都能用 ✓
11. **审计可见** ✓：扩展配置页里能看到 `session / mount / exec / bytes` ✓
12. **平台自检** ✓：`dsh-muctl ext list`、`dsh-muctl doctor` 里 `ext ssh` 为 PASS ✓

## 8. 不做的

- ✗ 让用户自己填 IP/账号/密码（那是 P 的 catalog ✓，由管理员在配置页维护 ✓）
- ✗ 在实例里直连 SSH（绕过 P 一律不允许 ✓）
- ✗ SSH 内容审计 / MITM（只记录会话级元数据 ✓）
- ✗ 容器创建（下一个扩展 ✓）

## 9. 交付物：一个扩展 apk

平台要求 ≥ **0.34** ✓（`dsh-muctl ext` ✓ + 后台「扩展」页 ✓）。起点是仓库里的
`dsh-mu/examples/extension-ssh/` ✓（`manifest.json` ✓、`p/` ✓、`build-rootfs.sh` ✓、`bundles/` ✓）。

apk 里应当铺成这样 ✓：

```
/usr/share/dsh-mu/extensions/ssh/
    manifest.json                    # 端口/入口/出网/admin/requires（规范 §3.2）
    rootfs/                          # 自带 python3 + py3-asyncssh + openssh-client
    admin/                           # 配置页（也可由 P 直接返回）
    bundles/@dsh-mu-dsh-ssh-1.0.0.tgz   # dsh 侧插件（平台导入为"受管/已批准"）
    cli                              # 可选：dsh-muctl ext cli ssh … 的落点
```
- apk **不依赖** `dsh-mu` 的运行时 ✓（只依赖它提供"跑 jail + 扫描清单"这套机制 ✓）
- post-install ✓：`dsh-muctl ext reload` ✓（注册 ✓、导入插件 ✓、起服务 ✓）
- pre-deinstall ✓：`dsh-muctl ext reload` ✓（平台发现清单消失 → 停服务 ✓、插件标 `orphaned` ✓）

开工前先确认 ✓：

- [ ] `dsh-muctl --version` ≥ 0.34 ✓
- [ ] `dsh-muctl ext list` 能跑 ✓
- [ ] `examples/extension-ssh/p/broker.py` 能跑起来（`/health` 返回 200 ✓）

## 10. 工程与测试

- 结构 ✓：`p/`（服务 P ✓）、`admin/`（配置页 ✓）、`dsh/`（dsh 插件源码 ✓）、`bundles/`（打包产物 ✓）、
  `build-rootfs.sh` ✓、`pack-apk.sh` ✓、`manifest.json` ✓
- `scripts/broker-fake.mjs` ✓：假 P ✓，插件可脱离平台开发 ✓
- 单测覆盖 ✓：闸门 ✓、错误分派 ✓、mount TTL ✓、会话隔离 ✓、子会话继承 ✓
- 交付文档 ✓：`README.md`（装/用/截图位 ✓）、`CHANGELOG.md` ✓、`docs/releases/1.0.0.md` ✓
