# dsh-mu SSH 扩展（`dsh-mu-ssh-ext`）

> 用户在 DSH 面板里看到**平台分配的主机** → 挂载到当前会话 → 模型就能在这个会话里
> 执行命令 / 开终端 / 传文件；而**真实地址、私钥、审计始终留在扩展自己的受管 jail 里**。
>
> - **扩展** = 一个 apk：`dsh-mu-ssh-ext-2.1.4-r0.apk`（自带 rootfs、服务 P、配置页、`cli`，并携带 dsh 插件）
> - **插件** = dsh 侧 npm 包：`@dsh-mu/dsh-ssh`（面板 + `mu_ssh_*` 工具），由扩展的 `bundles/` 交给平台导入
>
> 需求：[REQUIREMENT.md](REQUIREMENT.md) · 规范：`../dsh-mu/docs/18-跨端插件与资源代理.md`

---

## 1. 它做了什么

```
实例（不可信）                             扩展的受管 jail（可信，服务 P）              目标
┌─────────────────────┐  api.sock      ┌──────────────────────────────┐   ssh    ┌──────────┐
│ @dsh-mu/dsh-ssh      │ /run/dsh-mu-   │ p/broker.py                   │────────▶ │ dockerA  │
│ · 面板（挂载/卸载）    │ ext/ssh/       │ · catalog：地址 / 私钥 / 能力   │          │ db-prod  │
│ · mu_ssh_list/exec/…    │ api.sock       │ · mounts：会话级授权 + 显式生命周期     │          └──────────┘
│ · 只拿资源名与能力     │                │ · exec / 终端 / 传输 / 隧道    │
│ · 不保存任何凭据       │                │ · 审计 append-only（宿主侧）   │
└─────────────────────┘                └──────────────────────────────┘
        ▲                                            ▲
        │ 网关 /ext/ssh/（管理员会话）                 │ admin.sock（0700 目录，不进实例）
```

- 实例只知道**资源名**、能力和会话级挂载；地址/私钥在 `/var/lib/dsh-mu/extensions/ssh/`
  （扩展 jail 的 `/var/lib/ext`，实例没有任何路径可达）。
- P 的运行时全部在扩展 rootfs 里：`python3` + `openssh-client` + `util-linux`
  （平台 jail 用 util-linux 的 `setpriv --bounding-set`，BusyBox 的 applet 不支持），
  **宿主不需要装任何东西**。
- 模型工具只有五个：`mu_ssh_list` / `mu_ssh_exec` / `mu_ssh_terminal` / `mu_ssh_upload` / `mu_ssh_download`。
- 挂载只能由**人在面板**做（模型不能给自己授权）。

## 2. 目录

```
manifest.json                # 平台契约：service.kind=jail / 绝对 api+admin socket / plugin.dir / limits
p/
  broker.py                  # 服务 P：HTTP 路由、鉴权、挂载、审批、审计、keeper 线程
  store.py                   # catalog / tokens / pairs / mounts / audit（全部宿主侧）
  transport.py               # OpenSSH 子进程：exec、-tt 终端、cat/head 传输、-N -L 隧道
  common.py                  # 常量、限额、错误、地址校验（与插件 protocol.js 对齐）
  tests/                     # 40 个后端用例（34 默认 + 6 真实 sshd opt-in）+ fake ssh
admin/index.html             # ext-ui v1 内容页（资源 / 接入 / 审计 / 自检）
cli                          # dsh-muctl ext cli ssh … 的落点（doctor / resource / pair / audit …）
packaging/                   # apk 的 post-install / pre-deinstall / post-deinstall
plugin/                      # 新契约：解包后的 dsh 插件（manifest plugin.dir）
bundles/
  dsh-client-ssh-2.1.3.tgz  # 旧 0.9x 兼容的受管插件资产
APKBUILD                     # 长期 abuild 入口
dsh/                         # 插件源码 + 单测 + 构建脚本
  src/index.js               # cordis 插件入口（tools + agents + webServer）
  src/broker.js              # P 的客户端：api socket 传输、令牌发现、配对、错误映射
  src/sessions.js            # 会话链、继承、requireMount 闸门
  src/tools.js               # 五个工具 + tools/pre-execute 审批闸门
  src/api.js                 # 面板同源 API（/dsh-mu-ssh/v1/*）
  src/client.jsx             # 面板 UI（会话头资源 chip + 抽屉 + 挂载弹窗）
  lib/client.js              # 构建产物（随包离线安装，运行时零依赖）
build-rootfs.sh              # 构建自带 rootfs（python3 + openssh-client）
pack-apk.sh                  # 打 unsigned v3 apk（apk mkpkg）
scripts/
  broker-fake.mjs            # 假 P：插件可脱离平台开发 / 单测
  pack-plugin.mjs            # 构建客户端 + npm pack → bundles/
  verify-sshd.sh             # 可选：起一个临时 sshd 跑真实集成测试
docs/                        # design / protocol / releases
```

## 3. 安装

前置：**新平台契约**（`service.kind`、绝对 socket `/run/dsh-mu/ssh/`、
`user_api`、`plugin.dir`、平台直管扩展与 cgroup；`requires.dsh-mu >=0.96`）。
配置页采用 **ext-ui v1**（宿主外壳 + `/mu-static/ext-kit/1.css`）；平台需要实现
`docs/21` 的 A 形态（左轨入口、tab、深链、主题转发）。。构建机上需要 `apk`（apk-tools 3）、
`python3`、`node`（只用于构建插件，**不会**成为扩展运行时依赖）。

```sh
cd dsh-mu-ssh-ext

# 1) 自带 rootfs（python3 + openssh-client；约 50 MB，落在平台 EXT_DATA）
sh build-rootfs.sh

# 2) dsh 插件包（先 npm install 装构建期 devDependencies：esbuild/react）
( cd dsh && npm install )
node scripts/pack-plugin.mjs
# → bundles/dsh-client-ssh-2.1.3.tgz

# 3) 打扩展 apk
sh pack-apk.sh
# → dist/dsh-mu-ssh-ext-2.1.4-r0.apk

# 4) 安装
apk add --allow-untrusted dist/dsh-mu-ssh-ext-2.1.4-r0.apk   # 约 22 MB（含自带 rootfs）

# 5) 平台自检
dsh-muctl ext list
dsh-muctl ext status ssh
dsh-muctl ext doctor ssh      # 调扩展自带 cli doctor
dsh-muctl doctor              # 其中一行 `ext ssh` 应为 PASS
```

post-install 会把 `rootfs.tar.gz` 解到 `/var/lib/dsh-mu/extensions/ssh/rootfs`（平台
`EXT_DATA` 布局），然后执行 `dsh-muctl ext reload`：注册清单、把
`bundles/dsh-client-ssh-2.1.3.tgz` 导入为 `source=apk` 的受管资产、拉起服务。

## 3b. 发布（GitHub Actions）

仓库包含 `.github/workflows/release.yml`：

- GitHub 网站：Actions → release → Run workflow；
- `version` 留空时使用 `manifest.json.version`（没有 `VERSION` 文件）；
- 填了 `version` 只是校验，必须等于 manifest，不会自动改 source；
- tag 触发时要求 `v<manifest.version>` 与 manifest 一致；
- 客户端插件版本独立，workflow 不会改 `plugin/package.json`；
- 产物三件套：`dsh-mu-ssh-ext.apk`、`dsh-mu-ssh-ext-<ver>-r0.apk`、`SHA256SUMS`；
- 在 Alpine 3.24 容器里构建 rootfs/apk；插件在 Node 24 上构建。


**装/升级扩展后必须重启每个实例**（`dsh-muctl instance restart <name>`）：api socket
目录是在实例启动时只读绑进 jail 的，已在运行的实例不会自动带上。
新实例会自动带上。

## 4. 首次配置

**A. 添加资源（地址/私钥只在这里出现）**

```sh
dsh-muctl ext cli ssh resource add \
  --id docker-a --address 10.0.0.5:22 --user root \
  --caps ssh:exec,ssh:terminal,ssh:transfer \
  --owner '*' --note 'dockerA 构建机' --key-stdin < ~/.ssh/id_ed25519

dsh-muctl ext cli ssh resource list
dsh-muctl ext cli ssh resource verify --id docker-a
```

也也可以打开配置页（资源增删改 / 谁能挂载 / 审计 / 自检）：

- **平台后台**：「扩展 → 配置」走网关代理 `/ext/ssh/`，网关把请求转发到扩展的
  `admin.sock`（`/run/dsh-mu/ssh/admin.sock`，**永不进实例**）。
  页面统一用相对 URL（`admin/api/…`），在 `/ext/ssh/` 下解析为
  `/ext/ssh/admin/api/…` 后由代理剥离前缀，不会 404。
- **网关身份**：平台为每个扩展生成一把令牌，写入
  `/var/lib/dsh-mu/extensions/ssh/admin.token`（appliance 里是
  `/var/lib/ext/admin.token`，0600），代理请求带 `X-DSH-MU-Ext-Token`；P 比对相等才
  提供配置 API。**不需要人工粘贴令牌**，页面也不再保存任何令牌。
- **直接排障**：在宿主用
  `curl --unix-socket /run/dsh-mu/ext/ssh/admin/admin.sock -H "X-DSH-MU-Ext-Token: $(cat /var/lib/dsh-mu/extensions/ssh/admin.token)" http://localhost/admin/api/state`，
  或直接用 `dsh-muctl ext cli ssh …`（CLI 自己读令牌）。

`manifest.admin.url` 只是**服务器侧**说明字段（本版本写 `http://unix/api`），浏览器
永远不直连它，也不需要知道 socket 路径。

**A（续）. 「密钥」按钮：查看 / 测试 / 生成**

资源列表里的「测试」按钮已换成「**密钥**」。点开是一个统一的密钥对话框：

- **已有密钥**：自动用当前密钥跑一次测试并显示结果（成功/失败 + 输出）；同时显示
  指纹、类型、创建时间、来源（“由 dsh-mu 创建”或“来源未知的旧密钥”）和标记。
- **没有密钥**：显示“还没有密钥”，不跑测试；直接给出生成入口。
- 底部只有一个生成按钮，按状态显示 **「生成密钥」** 或 **「重新生成密钥」**；
  点击后对话框进入密码步骤（不另开窗口）。
- 密码步骤输入**服务器密码**，只用于本次验证和写入；P 用 `SSH_ASKPASS` 验证密码，
  生成 **ed25519**，把公钥写入服务器 `~/.ssh/authorized_keys`，再用新私钥验证一次。
  密码不保存、不写审计、不进实例；辅助脚本 0700 且用后删除。
- **公钥标记**：注释写成 `dsh-mu:<资源名>:<unix 时间>`，服务器上能直接看出
  是 dsh-mu 建的、什么时间建的、给哪个资源用的；P 的 catalog 里另存
  `key_fingerprint / key_type / key_origin / key_created_at / key_comment`。
- **不删别人的密钥**：重新生成时只移除**本扩展记录的那一条**旧公钥（按精确整行匹配，
  且仅在旧公私钥指纹/记录存在时）；手工添加的、其他工具的、其他资源的行一律不动。
  旧版本导入的密钥没有记录，无法安全移除 → 只追加新密钥并明确提示“旧密钥仍然有效”。
- 已有密钥时不再需要先“删除现有私钥”；想彻底停用旧密钥，用「重新生成」并确认移除。

命令行等价：

```sh
printf '%s\n' '服务器密码' | dsh-muctl ext cli ssh resource register-key --id docker-a --password-stdin
# 已有密钥时加 --force 重新生成（只替换 dsh-mu 自己记录的那把）
```

**B. 实例自动接入（无需批准）**

插件首次连 P 时没有令牌，会调用 `POST /broker/v1/pair`；P **默认自动接入**，
直接返回长期令牌（仅内存，不设 12 小时过期），不显示配对码、不需要管理员点批准。配置页「接入」
只列出已接入实例。

资源归属/能力仍然生效：自动接入使用**实例名**作为账号，能看到 `owner=*`、
`owner=实例名` 或 `allow` 里包含该实例名的资源。需要回到旧的人工配对流程时，设置 `DSHMU_EXT_AUTO_PAIR=0` 重启 P
（旧 CLI `pair list/approve` 仍保留，仅用于这种兼容模式；手动模式的令牌仍是 12 小时）。

```sh
dsh-muctl ext cli ssh instance list
```

> 说明：规范 §4.2 的 `broker.fifo` 一次性令牌交付是平台的长期机制，本版本平台
> （0.41.0）还没有实现。插件**优先**读 `DSH_HOME/.dsh-mu/broker.fifo`（存在即用，
> 读走即删），其次 `broker.token`，都没有才走配对。平台补上 FIFO 后无需改插件。

## 4C. 配置页已按 ext-ui v1 改造（2.1.4）

配置页从「扩展自己画一整套」改成「宿主画外壳、扩展只画内容」：

- manifest 增加：
  ```json
  "requires": { "dsh-mu": ">=0.96", "jail-api": 1, "ext-ui": 1 },
  "service": {
    "kind": "jail",
    "socket": "/run/dsh-mu/ssh/api.sock",
    "entry": "/opt/ext/p/broker.py",
    "after": ["dsh-mu-gateway", "dsh-mud"]
  },
  "admin": {
    "socket": "/run/dsh-mu/ssh/admin.sock",
    "url": "/ext/ssh/",
    "ui": { "kit": 1, "chrome": "host" },
    "nav": { "label": "SSH 资源", "icon": "terminal", "order": 10 },
    "pages": [
      { "id": "resources", "label": "资源", "default": true },
      { "id": "access", "label": "接入" },
      { "id": "audit", "label": "审计" },
      { "id": "doctor", "label": "自检" }
    ]
  },
  "user_api": true,
  "risk": "high",
  "plugin": { "dir": "plugin" },
  "limits": { "max_sessions": 16, "idle_timeout_s": 0, "max_ssh_children": 32 }
  ```
- 页面只引 `/mu-static/ext-kit/1.css`，**不再有**自己的 `:root` 颜色/字体/圆角、
  `<header>`、一级 `<nav>`、按钮/表格/弹窗样式；组件全部用 kit 类
  （`.panel`、`table.data`、`.btn`、`.badge`、`.notice`、`.empty`、`.scrim/.modal`…）。
- 只渲染 `?page=` 对应的页；`/admin/ext/ssh/<page>` 可深链、刷新、后退；宿主切页通过
  `dshmu:navigate`，主题通过 `?theme=` + `dshmu:theme` 实时切换（不重载 iframe）。
- 与宿主协议：`dshmu:ready` / `title` / `badge` / `toast` / `error` / `dirty`；
  `dshmu:init` / `theme` / `navigate`。
- 直接打开或旧平台（收不到 `init`）时，页面自带一层兜底 header/tab（`is-embedded`
  在收到 `init` 后隐藏），方便迁移期排障。
- 弹窗用 kit 的 `.scrim`（fixed/inset，只切 display），不锁 `<body>` 的 overflow；
  没有 `<form>`/`type=submit`，所有 `<button>` 都是 `type="button"`。
- 平台侧需要：托管 kit 静态文件、`/admin/ext/<name>/<page>` 门户路由、A 形态外壳
  （`docs/21` §12）。没有这些时页面仍能作为 B 形态原始页打开，但不会得到宿主 tab/主题。

## 4D. 登录后进入指定环境（2.1.0）

资源可以配置 `login`（管理员输入，实例不可改）：

```json
{
  "terminal": "su - {target}",
  "exec": "su - {target} -c {command}",
  "map": {
    "dainan": "naniad",
    "usernomap": null,
    "": "root"
  }
}
```

- `terminal`：SSH 登录后执行，替代默认 shell；
- `exec`：`mu_ssh_exec` 的每条命令包进去；
- `map`：按实例名解析 `target`；不写 map 时 target=实例名；
- 精确 key/null 或默认 `""`/null 的规则见 `docs/releases/2.1.0.md`；
- `{instance}`、`{remote_user}` 可用；`{command}` 仅 exec；
- 勾「执行命令」时 exec 必须含且只含一个 `{command}`；
- 传输/隧道仍以 SSH 登录用户执行，保存时会提醒。

命令由扩展服务 P 执行；实例不能通过工具参数覆盖 login 模板。

## 5. 用户看到的样子

会话头（标题右侧、`对话/轨迹` tabs 上方）→ 已挂载资源 chip + `(+)` → 抽屉。
chip 是**左侧动作组的最右一个**（`order: 1000`，排在「模式」-10 与「后台任务」20 之后）：

```
[标题]                         [🖥 local-host] [🖥 db-prod] … [+]
[对话] [轨迹]
──────────────────────────────────────────────
远端（SSH）
实例 instance-1 · 当前会话
当前会话已挂载  1
  dockerA  docker-a
  [执行命令] [交互终端] [文件传输] [每条命令需确认]      [卸载]
可挂载  2
  db-prod  db-prod
  [执行命令]                                          [挂载]
主机由平台分配；本面板不显示地址与凭据。
```

- 「挂载」→ 弹窗（能力勾选 + 每条命令需确认，默认全选、需确认）→ 确认后出现在「已挂载」。
- 「卸载」→ 二次确认 → 立即失效（P 关闭该挂载的终端与隧道）。
- 子会话默认继承父会话的挂载（显示「继承自父会话」，不能在这里卸载）；父会话撤销后子会话同时失效。
- 打开「每条命令需确认」后，模型每次执行/传输都会先弹 DSH 的审批框；交互终端在
`open` 与每次 `write`（发命令）时确认，`read`/`close` 不重复打扰。

### 截图位

| 位置 | 建议文件 |
|---|---|
| 会话头资源 chip + 抽屉（已挂载/可挂载） | `docs/images/panel.png` |
| 会话头 chip 溢出（`…`）与 `(+)` | `docs/images/header.png` |
| 挂载确认弹窗（能力 + 需确认） | `docs/images/mount.png` |
| 配置页 · 资源 | `docs/images/admin-resources.png` |
| 配置页 · 接入（已接入实例） | `docs/images/admin-access.png` |
| 配置页 · 审计 | `docs/images/admin-audit.png` |

（图片未随包提交；`docs/images/` 留给发布时的实际截图。）

## 6. 模型可用的工具

| 工具 | 能力 | 说明 |
|---|---|---|
| `mu_ssh_list` | — | 列出**本会话已挂载**的资源（名字 + 能力 + 是否需确认） |
| `mu_ssh_exec` | `ssh:exec` | `{resource?, command, timeoutMs?, cwd?}` → `{exit, stdout, stderr, seconds}` |
| `mu_ssh_terminal` | `ssh:terminal` | `{resource?, action: open\|write\|read\|close, terminal?, text?, waitMs?}` |
| `mu_ssh_upload` | `ssh:transfer` | `{resource?, localPath, remotePath, overwrite?}` |
| `mu_ssh_download` | `ssh:transfer` | `{resource?, remotePath, localPath, overwrite?}` |

未挂载时 `mu_ssh_exec` 报错文案固定为：

> 当前会话没有挂载任何 SSH 资源，请让用户在「远端」面板挂载后再试。

## 7. 运维

```sh
dsh-muctl ext status ssh
dsh-muctl ext logs ssh -n 100
dsh-muctl ext cli ssh doctor
dsh-muctl ext cli ssh audit -n 50
dsh-muctl ext cli ssh instance revoke instance-1   # 立刻作废令牌 + 全部挂载
```

- 审计：`/var/lib/dsh-mu/extensions/ssh/audit.jsonl`，append-only，8 MB 轮转保留 3 份；
  只记 `session / mount / exec / bytes / exit` 等元数据，**不记**地址、令牌、命令内容。
- 卸载：`apk del dsh-mu-ssh-ext` → pre-deinstall 停服务，post-deinstall `ext reload`
  退役扩展并把插件资产标 `orphaned`；`/var/lib/dsh-mu/extensions/ssh` 的数据保留。
- 升级：换 apk → `ext reload` 重新导入插件 → **重启每个实例**（api.sock 在实例启动时
  才绑定）。扩展在 `/var/lib/dsh-mu/extensions/ssh/broker.pid` 写自己的 pid；
  post-install / pre-deinstall 会据此清掉上一个 broker（0.39 的 jail 已不再 fork，
  这层清理仍然保留作兜底）。
- 插件升级（平台 0.40.0 起）：换 bundle → `ext reload` 会按**版本**自动升级已装实例
  （不再需要手工解包）；0.40 之前会跳过已安装的包。升级后 `instance restart` 让运行中的
  进程重新加载即可。
- 出网：`manifest.json` 的 `net.egress` 决定扩展能连哪里（默认 `127.0.0.1/32` + `10/8` + `172.16/12` + `192.168/16`）。
  目标用主机名时，记得把 DNS 解析器加进去；按需收窄/扩展。

## 8. 验收对照

| 需求 §7 | 实现 | 证据 |
|---|---|---|
| 1 看不到地址 | P 的资源视图无地址；工具/面板/审计都不含地址、端口、用户名 | `p/tests` 的 `test_04/05/18`；`dsh/test` 的 tools/api/client 用例 |
| 2 未挂载不可用 | `requireMount` 闸门 + 固定文案 | `tools.test.mjs`（gate copy）|
| 3 会话隔离 | mount 按 session 存；面板/工具按会话取 | `test_09`、tools 隔离用例 |
| 4 撤销即时 | 卸载/会话结束 → DELETE；P 杀终端与隧道 | `test_12/13`、`agent/disposed` 清理 |
| 5 子会话继承 | `session.header.parentSession` 链 + `ancestors` 查询 | `test_09`、tools 继承用例、api `inherited_mount` |
| 6 审批 | `tools/pre-execute` 返回 `ask`；P 再校验 `approved` | tools 审批用例、`test_07` |
| 7 无凭据落盘 | 私钥只在扩展 data（0600）；插件只持内存令牌 | `test_15`、插件无凭据字段 |
| 8 自带运行时 | rootfs 内 python3 + openssh-client + util-linux；宿主零依赖 | `build-rootfs.sh`、真实 sshd 集成测试、平台安装实测 |
| 9 插件受管 | `bundles/*.tgz` + `dsh.ext`；平台按 `managed_by` 只读 | `pack-plugin.mjs` 校验；平台行为见规范 §3.5 |
| 10 三开关 | 资产来源 `apk`，插件无自身状态 | 平台策略只认包名；见 docs/design.md |
| 11 审计可见 | 配置页「审计」+ `cli audit` | `test_18`、admin 页面 |
| 12 平台自检 | `/health` + `cli doctor` + manifest | `test_01`、`cli doctor`（本工作区无 dsh-muctl，见 §9） |

## 9. 测试

```sh
# 服务 P（51 个用例，默认跑 45 个；socket、鉴权、自动接入、挂载、能力、审批、会话隔离、
# 继承、终端、隧道、传输、审计、admin、CLI、密钥引导、开机等待、契约）
python3 -m unittest discover -s p/tests -v

# 真实 sshd 集成（可选，需要 root 与 /run/sshd）
sh scripts/verify-sshd.sh

# 配置页 ext-ui v1 冒烟（jsdom：kit 链接、深链、init/theme/navigate）
node scripts/test-admin-page.mjs

# 插件（36 个用例：协议、socket 传输、令牌发现、401 重配对、配对批准、五个工具、
# 闸门、审批、继承、传输、面板 API、客户端 bundle 的 DOM 冒烟）
cd dsh && npm install && npm test
```

另外，最终 apk 被实际拆开验证过：`apk extract` 后从包内 `rootfs.tar.gz` 解出的
rootfs 里用自带 `python3` 启动服务 P，写两个 unix socket；`api.sock` 的 `/health`
200、`admin.sock` 的 `/` 200、无 token 的 `/admin/api/state` 401，并用 rootfs 里的
`ssh` 跑了 `cli doctor`（全 PASS）。

生命周期本地验证：单实例（第二个 broker 退出）、SIGTERM 退出 0、子进程 TERM/KILL 回收；
平台级 `dsh-muctl ext restart`/cgroup 自测需在**新契约平台**上执行（本仓库工作区不是运行时）。
2.1.4 由 P 51 用例、插件 36 用例和 jsdom 页面冒烟覆盖；0.41 的安装记录保留为历史：

- `dsh-muctl ext status ssh` 打印 api sock / adm sock 两行，adm sock 带
  **`connect: ok`**；`PORT` 为空；
- `dsh-muctl ext doctor ssh` 全 PASS（含 api sock / admin sock 0660、gateway token 0600）；
- `ss -ltn` 没有 8790/8791；实例里 `ls /run/dsh-mu/ssh/` **只有 api.sock**；
- 从宿主用两个 socket 跑通 pair → approve → mount → exec → revoke（`root` /
  `unix-socket-ok`）；
- **网关 jail 内**能 `curl --unix-socket /run/dsh-mu/ssh/admin.sock` → 200，
  浏览器路径 `/ext/ssh/` → 302（未登录跳登录，不再是 502）；
- 1.2.x 的会话头资源 chip（`conversation.session.header.actions`、`(+)` 打开抽屉、
  无侧栏入口）由 `dsh/test/client.test.mjs`（jsdom）覆盖；
- 1.6.0 的配置页改造由 `scripts/test-admin-page.mjs`（jsdom）覆盖：kit 链接、相对 API、
  `?page=` 深链、`dshmu:init` 切主题/页面、`dshmu:navigate`；
- 1.4.1 的「密钥」对话框、测试、重新生成由 `p/tests` 静态测试 + 临时 sshd 实测覆盖
  （见上：旧密钥被拒、他人密钥保留）。

详见 `docs/releases/2.1.0.md`。本仓库工作区本身没有 dsh-mu 运行时，平台步骤在
dsh-mu 主机上执行；扩展侧的等价覆盖：apk 实际打出了
`dist/dsh-mu-ssh-ext-2.1.4-r0.apk`（`apk adbdump` 校验清单/脚本/文件权限），
P 与插件的行为由上面两套测试覆盖。

## 10. 与需求书的差异（有意为之）

1. **不引入 `py3-asyncssh`**：传输统一走 rootfs 自带的 OpenSSH 客户端。理由：撤销就是
   杀进程（更符合「撤销即时」），一套代码路径，rootfs 少 ~20 MB。宿主依然零依赖。
2. **模型侧 `mu_ssh_terminal` 用 P 的 PTY 端点，而不是 `/tunnel` 端口**：实例里不再持有任何
   SSH 客户端；`/tunnel` 仍按 §6 实现（一次性 loopback 端口、卸载即关）并有测试，供
   平台/代理侧使用。
3. **挂载/卸载只在面板**：规范 §4.3 把 `ssh_mount` 列为工具；需求 §5 只要求五个工具。
   本实现不给模型挂载能力，否则闸门等于没有。
4. **令牌交付**：平台尚未实现 `broker.fifo`；当前用自动接入（`POST /broker/v1/pair`
   直接返回令牌，见 §4B），FIFO 存在时永远优先。
5. **`ext doctor` 的 `_dir` bug 在 0.39.0 已修**：0.34–0.36 会 `KeyError`，0.39 的
   `cmd_ext` 已加 `ext_manifests()` fallback。本版本（1.1.1）要求 ≥0.41，不需要再打补丁。
6. **两个 unix socket，而不是“公开端口 + 管理端口”**：`api.sock` 只给实例、`admin.sock`
   只给网关；配置 API 在 admin socket 上，用平台为每个扩展生成的
   `X-DSH-MU-Ext-Token` 判定“是不是网关”，不再有人工粘贴的令牌。

## 11. 上游问题（交 dsh-mu）

安装与实测中发现的问题都整理在：

> [issues/dsh-mu-upstream-issues.md](issues/dsh-mu-upstream-issues.md)
> —— 现象 / 复现命令 / 根因 / 建议补丁 / 验证清单，含 0.39 的修复状态。

**均已修复**：

- 0.39.0：`ext doctor/cli` 的 `KeyError: '_dir'`（问题 1）；jail 去掉 `--fork`，停服务
  不再留 broker（问题 2）；`admin.sock` 解决配置页身份不可验证（问题 3）。
- 0.40.0：插件按**版本**升级（`install_phase`）、bundle 换版只留一行资产且 policy 自动
  指向新 spec、`ext reload` 后自动推送（问题 4）。
- 0.41.0：网关 jail 绑定 `/run/dsh-mu/ext`，`/ext/<name>/` 不再 502（问题 5）。

详细复现与修复记录见 issues 文件。

## 11b. 开机 / 重启顺序（1.4.1）

平台在 jail 里提供 socket 路径（新平台用 `DSHMU_EXT_API_SOCK` /
`DSHMU_EXT_ADMIN_SOCK`，1.9.x 用 `/run/dsh-mu-ext/{api,admin}` 挂载）；
如果扩展先于网关启动，目录还没出现。
1.4.1 起（1.6.1 优先 env，平台未传时用其挂载路径）：

- broker 启动时先检查平台 env 给的 socket 父目录；缺失/不可写就**每 2 秒重试，最多 30 秒**，
  每次打印 `socket directories not ready (attempt N): …; retrying in 2.0s`；
- 超时仍缺失则打印 `… exiting with status 1` 并**返回非 0**，让
  openrc/supervise-daemon 按 `respawn-delay=5` 继续拉起；
- **不会**自己 `mkdir` 这两个目录——否则会绑定到 jail 私有的空目录，宿主看不到。

manifest 的 `service` 段还加了提示字段：

```json
"after": ["dsh-mu-gateway", "dsh-mud"]
```

平台 0.95.0+ 生成的服务脚本本身已带 `after dsh-mu-gateway` / `after dsh-mud`
（0.41 等旧平台没有；旧脚本可 `dsh-muctl install` 刷新）。broker 的重试是双保险：
即使脚本顺序旧，也能等目录出现后再绑定。

## 11c. 进程模型与构建

- broker 单实例（`broker.lock` + `flock`）、SIGTERM/SIGINT 5 秒看门狗、
  ssh/ssh-keygen 子进程登记并 TERM/KILL 回收；不 setsid/daemonize。
- 资源上限（manifest `limits` + env，`docs/design.md` §9）：

  | 项 | 默认 | env | manifest |
  |---|---|---|---|
  | 每实例并发会话 | 16 | `DSHMU_EXT_MAX_SESSIONS` | `limits.max_sessions` |
  | 挂载空闲回收 | 0（关闭） | `DSHMU_EXT_IDLE_TTL` | `limits.idle_timeout_s` |
  | 挂载时间 TTL | 无 | - | 只能手动卸载/资源删除/权限移除/agent disposed |
  | 全局 SSH 子进程 | 32 | `DSHMU_EXT_MAX_CHILDREN` | `limits.max_ssh_children` |
  | 每挂载终端 | 4 | — | — |
- 服务由平台直管（`service.kind=jail`），不装 init.d；日志走 stdout/stderr。
- 打包仍可用 `sh pack-apk.sh`；另外提供 `APKBUILD`（把 `rootfs.tar.gz`、`plugin/`
  放到 APKBUILD 同目录后 `abuild -r`），长期走 abuild。
- 安装后版本可追踪：`apk info -a dsh-mu-ssh-ext`（Name/Version/Description）或
  `apk info -v | grep dsh-mu-ssh-ext`；包元数据由 manifest 的 1.6.1 生成。

## 12. 已知限制

- `manifest.net.egress` 是静态白名单，换目标网段要改 manifest 或由平台扩展。
- 单次文件传输上限 8 MiB（P 端硬限制）；更大的文件请分片或在目标机上放置。
- 审计不记录命令内容（需求 §8 明确不做内容审计 / MITM）。
- 挂载令牌只存在内存；P 重启后插件会自动重新接入（无需人工步骤）。
- 「每条命令需确认」在已挂载资源卡片上热切换（`POST /broker/v1/mounts/<id>/approval`），不需要重新挂载。
- **装/升级扩展后要重启实例**：api socket 目录只在实例启动时绑定（平台机制，不是本扩展
  能绕过的）。新实例自动带上。
- **插件版本升级**：0.40.0 起由平台按版本自动完成，升级后 `instance restart` 让运行中的
  进程重新加载（0.39 及以前需要手工替换 profile，已不再需要）。
- **配置页 502**：0.41.0 起修复（网关 jail 绑定 `/run/dsh-mu/ext`）；0.39/0.40 上
  socket 存在但网关看不到，页面会 502。1.6.0 要求新契约平台（manifest `requires.dsh-mu >=0.96`）。
- 0.40/0.41 的自动升级会把宿主绝对路径写进 profile 的 `file:` 依赖（运行无碍，之后
  pnpm 可能解析不到）；见 issues 第 6 条，本机已手工改回 `/home/dsh/.cache/...`。
- 配置页只经网关 `/ext/ssh/`（admin.sock）访问；宿主排障用
  `curl --unix-socket … -H "X-DSH-MU-Ext-Token: …"` 或 CLI，浏览器不直连 socket。
