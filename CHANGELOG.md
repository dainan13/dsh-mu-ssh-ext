# 变更记录

## 2.1.4

- 发布仓库对齐 docs/35：扩展 2.1.4 与客户端插件 2.1.3 独立版本；
- bundle 改为 `dsh-client-ssh-<插件版本>.tgz`，不用扩展版本命名；
- 构建前强制校验 manifest/APKBUILD/plugin/bundle/CHANGELOG 版本一致；
- 发布资产改为稳定名 + 版本名 + SHA256SUMS；清理 dist/stage/bundles/node_modules/pycache。

## 2.1.3

- 挂载不再有 12 小时硬 TTL：只由手动卸载、资源删除、owner/allow 权限移除、
  instance revoke、agent disposed 终止；
- 旧挂载启动时清除 expires；ttl 参数忽略；
- 权限被移除时 list/use 自动删除挂载并记 mount.access_revoked。

## 2.1.2

- 修复挂载静置约 30 分钟后被空闲回收（mount.idle）而消失；
- DSHMU_EXT_IDLE_TTL 默认改为 0（关闭），需要时才显式设置秒数；
- 手动卸载/12h 硬 TTL/agent disposed 仍生效。

## 2.1.1

- 修复自动接入 token user=`*` 导致资源 owner/allow 不生效：
  新 token 使用实例名，启动时迁移旧的 `*` token/mount/instance；
- 资源归属与额外允许账号按实例名匹配。

## 2.1.0

- 资源支持 `login`：SSH 登录后执行管理员命令（su/docker/脚本），并包装 mu_ssh_exec；
- 按实例名 map 到 target，无 map 默认实例名，null 拒绝；
- 资源编辑页支持预设、终端/exec 命令、映射表与高级 JSON；
- 勾「执行命令」时 exec 必须含且只含一个 {command}，terminal 不能含；
- 传输/隧道仍以 SSH 登录用户执行，保存时提醒。

## 2.0.0

- 模型工具从 `ssh_*` 改名为 `mu_ssh_*`（破坏性），避免与
  `@lemoncat7/dsh-ssh` 的 `ssh_list`/`ssh_exec`/`ssh_terminal*` 冲突；
- 面板入口改为「远端（dsh-mu）」/「远端（mu）」，两个插件可同时启用。

## 1.7.2

- 修复插件在实例内使用宿主 api.sock 路径导致 `ENOENT`：默认改用实例路径
  `/run/dsh-mu-ext/<name>/api.sock`，并按存在性选择宿主/声明/环境变量候选。
- resolveConfig 不再把默认 socketPath 硬编码传给 Broker。

## 1.7.1

- `DSH_PERMISSION_MODE=danger-full-access` 时跳过多余的审批 ask，
  已挂载资源的「每条命令需确认」开关置灰，避免无弹框却被拒绝。
- 面板 state 暴露 permissionMode / approvalAvailable，供客户端禁用开关。

## 1.7.0

- 新增资源默认勾选 exec/terminal/transfer 三项能力；已有资源需编辑保存一次。
- 「每条命令需确认」从挂载弹窗移到已挂载资源卡片，新增挂载审批热切换 API，
  无需重新挂载。
- 挂载默认关闭 per-command 审批；DSH 无 approval service 时开关仍不会弹框。

## 1.6.6

- ssh_exec/传输失败分类：`ssh_unreachable`（网络/出网）、`ssh_auth_failed`
  （密钥/登录被拒）、`ssh_host_key`，不再只给原始 stderr。
- 审批弹框说明：插件升级后需重启实例加载新插件；审批由 DSH 宿主 UI 呈现。

## 1.6.5

- post-install 在 ext reload 后执行 egress restore，让 manifest.net.egress
  新增的 172.16/12、192.168/16 立即进入 nftables。
- 修复 1.9.x 仅 ext reload 不刷新扩展出网链、导致私网服务器被误报密码失败的问题。

## 1.6.4

- 修复资源保存/确认成功后弹窗因 `.is-busy` 无法关闭、一直 loading 的问题。
- `net.egress` 增加 `172.16.0.0/12`、`192.168.0.0/16`，覆盖常见私网服务器。
- 密码生成失败区分“连不上/出网白名单”和“密码/登录策略”，并在弹窗展示 hint。

## 1.6.3

- 自动接入令牌不再设置 12 小时过期（`expires_in=0`），无需续期；
  手动批准模式（`DSHMU_EXT_AUTO_PAIR=0`）仍保留 12 小时。
- 文档说明令牌仍是实例身份/挂载能力，不是用户需要管理的批准凭证；
  不建议完全移除（会退化为可伪造的实例头）。

## 1.6.2

- 实例默认自动接入：`POST /broker/v1/pair` 直接发 12 小时令牌，不再需要人工批准；
  配置页移除批准/拒绝/自动批准/撤销操作，只展示已接入实例。
- 修复批准成功后前端 `(lines || []).filter is not a function`（字符串被当数组）。
- 兼容开关 `DSHMU_EXT_AUTO_PAIR=0` 保留旧的人工配对 API/CLI。

## 1.6.1

- broker 只绑定平台通过 `DSHMU_EXT_API_SOCK` / `DSHMU_EXT_ADMIN_SOCK` 传入的
  socket 路径；manifest 的绝对 socket 仅作声明，缺 env 直接失败。
- 实例插件默认路径对齐平台实际 jail 路径，并保留旧路径/声明路径兜底。
- README 写明会话、空闲、子进程上限及环境变量。
- APKBUILD 升到 1.6.1；包元数据可追踪版本。

## 1.6.0

平台生命周期/接口契约对齐（进程泄漏优先）：

- broker 单实例：pidfile + flock；重复启动打印原因后退出，不再出现两个主进程。
- SIGTERM/SIGINT ≤5 秒干净退出：关闭监听 socket、停止 janitor、TERM/KILL 并回收
  所有 ssh/ssh-keygen 子进程；超时看门狗 `os._exit(1)`。
- 所有 exec/terminal/tunnel/传输入口登记子进程；不 setsid/daemonize。
- 资源上限：每实例并发会话（默认 16）、空闲挂载回收（默认 1800 秒）、
  全局 SSH 子进程（默认 32）；通过 manifest `limits` 和环境变量配置。
- manifest 对齐新契约：`service.kind=jail`、绝对 socket `/run/dsh-mu/ssh/`、
  `admin.url=/ext/ssh/`、`user_api`、`risk`、`plugin.dir`；普通用户接口 `/u/…`
  只返回健康状态与不含地址/密钥的资源名。
- 插件改为随包 `plugin/` 目录（保留 bundle 作为 0.9x 兼容），新增 APKBUILD。
- 不装 init.d；平台直管 jail/cgroup，日志只走 stdout/stderr；卸载只停平台服务。

## 1.5.1

ext-ui v1 评审修正（A 形态/manifest 与 1.5.0 相同）：

- 弹窗统一 kit `.scrim`（fixed/inset，仅切 display），无 absolute/margin 定位；
- 不写 `overflow:hidden`、不碰 `document.body.style`（不锁 iframe 视口）；
- 无 `<form>`/`submit`，所有 `<button>` 均为 `type="button"`；
- 版本号与页面角标改为 1.5.1，避免评审前的 1.5.0 继续流通；
- 测试补上以上静态断言。

## 1.5.0

配置页迁移到 ext-ui v1（宿主外壳）：

- manifest 增加 `requires.ext-ui`、`admin.ui`、`admin.nav`、`admin.pages`
  （资源/接入/审计/自检，资源默认）。
- 页面删除自有 header/tab/主题令牌/按钮/表格/弹窗样式，改用
  `/mu-static/ext-kit/1.css` 与 kit 类；只渲染 `?page=`，支持深链。
- 与宿主协议：ready/title/badge/toast/error/dirty + init/theme/navigate；
  主题实时切换不重载。
- 直接打开/旧平台保留兜底 header/tab（收到 init 后隐藏）。
- 平台侧仍需 ext-ui v1 的 kit 托管、门户路由与 A 形态外壳；旧平台会退化为 B。

## 1.4.1

开机/重启顺序修复（对应平台问题报告）：

- broker 启动先检查 `/run/dsh-mu-ext/{api,admin}`；缺失/不可写每 2s 重试、最多 30s，
  打印尝试日志；超时返回非 0，让 openrc/supervise 重试；**不自己 mkdir**。
- manifest `service.after = ["dsh-mu-gateway", "dsh-mud"]`（平台 0.95.0+ 已硬编码，
  旧平台可忽略；旧服务脚本 `dsh-muctl install` 刷新）。
- 新增 `StartupTest` 两个用例；P 共 37（31 默认 + 6 opt-in）。
- 1.4.0 与 1.2.1 都没有这段等待；测试机 1.4.0 未复现是因为 0.95.x 的服务脚本已有
  `after dsh-mu-gateway`，不是扩展防御。最低平台 >=0.41，推荐 0.95.5。

## 1.4.0

「密钥」对话框（替换资源列表的「测试」按钮）：

- 点「密钥」先弹框：有密钥自动测试并显示结果、指纹/创建时间/来源；无密钥显示状态；
  统一按钮按状态叫「生成密钥」/「重新生成密钥」，点击进入密码步骤。
- 公钥注释 `dsh-mu:<资源名>:<unix 时间>`；catalog 记录
  `key_fingerprint / key_type / key_origin / key_created_at / key_comment / key_public`。
- 重新生成只删除本扩展记录的那条旧公钥（精确整行、新密钥验证成功后）；
  其他密钥一律不动；旧版本导入的密钥只追加并提示。
- `register_key` 支持 `force`，响应 `old_removed / replaced`；CLI
  `resource register-key --id … [--force]`。
- 测试：P 35；临时 sshd 实测旧密钥被拒、新密钥可用、他人密钥保留。

## 1.3.0

一键注册密钥（管理员在配置页用服务器密码引导一次，之后只用密钥）：

- 资源可先保存为无密钥；列表出现「一键注册密钥」按钮。
- P：`SSH_ASKPASS` 密码验证 → `ssh-keygen` 生成 ed25519 → 公钥去重写入
  `~/.ssh/authorized_keys` → 新私钥登录验证 → 私钥 0600 入库。
- 密码不保存、不进审计/实例；辅助脚本 0700 且用后删除。
- 新增资源元数据 `key_fingerprint` / `key_type` / `key_registered_at`；
  配置页显示指纹，CLI 增加 `resource register-key --id --password-stdin`。
- 错误：`password_required` / `bad_password` / `key_exists` /
  `authorized_keys_failed` / `key_verify_failed`。
- 测试：P 35（新增密码引导、页面按钮、密码 argv、CLI）；临时 sshd 实测通过。

## 1.2.1

把会话头资源 chip 放到**左侧动作组的最右侧**：

- `conversation.session.header.actions` 注册的 `order` 从 `-10` 改为 `1000`，
  排在「模式」（agent-preset，-10）、「后台任务」（jobs，20）、子代理（-30）之后。
- 其余行为与 1.2.0 相同：chip 常显、宽度不足显示 `…`、`(+)` 打开抽屉、无侧栏入口。
- 测试断言 `order > 20`，防止以后又插回「模式」左边。

## 1.2.0

会话头入口（方案 A）：去掉侧栏「远端」项，已挂载资源常显在会话标题右侧、`对话/轨迹`
tabs 上方；宽度不够时 chip 文本省略并出现 `…`。

- 注册 `conversation.session.header.actions`（`list`，session scope）：
  - 每个已挂载资源一个 chip；继承挂载用虚线边框；标题提示资源名/是否继承。
  - `(+)` 打开抽屉并把「可挂载」滚动到视口；点击 chip 打开抽屉查看/卸载。
  - chip 容器超出可用宽度时显示 `…`（点击打开抽屉），资源名本身也 `text-overflow`。
  - 无挂载时显示一个紧凑的「🖥 远端 +」按钮。
- 删除 `sidebar.footer.action` 注册（侧栏不再有「远端」）。
- 抽屉复用原 `RemotePanel`；挂载/卸载后通知会话头立即刷新（另有 5s 轮询）。
- 已知：空白会话（首条消息前）不渲染 header actions，因此没有 `(+)`；
  挂载是会话级的，先发第一条消息再挂载（面板也会提示“先打开一个会话”）。
- 版本 1.2.0；测试更新为 header slot + chip + `(+)` 打开抽屉，且断言侧栏入口不存在。

## 1.1.1

平台 0.40/0.41 修复后的基线版本；功能代码与 1.1.0 相同。

- `requires.dsh-mu` 提到 `>=0.41`：0.40 修复插件按版本升级 / bundle 换版 policy 更新；
  0.41 修复网关 jail 看不到 admin.sock 导致的 `/ext/<name>/` 502。
- 版本号（apk / 插件 / P）统一 1.1.1。
- 文档：删除“手工替换 profile 包目录”的临时升级办法；补充 502 根因（网关 jail 私有
  `/run`）与验证方法（网关 jail 内 `curl --unix-socket` → 200）；更新 0.39–0.41 修复记录。

## 1.1.0

服务 P 改用 **两个 unix socket**（dsh-mu 0.39.0），彻底去掉 TCP 端口与人工管理员令牌。

### 服务 P

- `service.socket = api.sock`、`admin.socket = admin.sock`；不再有 `service.port` /
  `admin.port`。P 在 `/run/dsh-mu-ext/api/api.sock` 与 `/run/dsh-mu-ext/admin/admin.sock`
  上服务，socket 0660、不 bind 任何端口。
- `api.sock`：只服务实例（`/broker/v1/*` + 公开 `/health`）；`/`、`/admin`、
  `/admin/api/*` 一律 404。实例只能通过平台只读绑定的 api 目录访问。
- `admin.sock`：配置页 + `/admin/api/*`，校验平台 `X-DSH-MU-Ext-Token`；
  令牌在 `<data>/admin.token`（平台生成，0600）。**不再有人工令牌/“粘贴令牌”**。
- 配置页仍用相对 `admin/api/…`；删除了令牌弹窗、localStorage、`admin-token` 端点。
- CLI 改走 admin socket（UnixHTTPConnection），自带 `X-DSH-MU-Ext-Token`；
  `doctor` 检查两个 socket 与网关令牌文件，`admin-token` 命令移除。
- 版本要求：`requires.dsh-mu >= 0.39`；`common.VERSION` / manifest / 插件版本统一 1.1.0。

### 插件 `@dsh-mu/dsh-ssh`

- 传输改为 `http.request({ socketPath: '/run/dsh-mu-ext/ssh/api.sock' })`，默认**没有
  TCP 地址**、没有端口发现；`brokerUrl` / `DSHMU_BROKER_URL` 仅保留为开发/测试覆盖。
- socket 不可用时给可执行提示（`dsh-muctl ext status ssh` + 重启实例）；
  超时覆盖到响应结束。
- 版本 1.1.0；`dsh/package.json`、`protocol.PLUGIN_VERSION` 同步。

### 打包 / 升级

- 只打当前版本的 bundle（`pack-plugin.mjs` 会清掉 `bundles/` 里的旧 tgz），避免旧资产
  再被导入。
- post-install 提示增加“重启实例”（api.sock 只在实例启动时绑定）。
- 保留 `broker.pid` 清理（0.39 的 jail 已不 fork，作为兜底）。

### 测试

- P：32 用例（26 默认 + 6 opt-in），全部用 unix socket；新增 socket 模式/0660、
  admin 页与网关令牌、api socket 无 admin 面、CLI 走 admin socket 的用例。
- 插件：36 用例，新增 api socket 传输与 socket 缺失提示；jsdom 配置页冒烟更新。
- 主机实测（dsh-mu 0.39.0）：`ext status` 两个 sock、doctor 全 PASS、无 8790/8791、
  实例只见 api.sock、pair→approve→mount→exec→revoke 与两实例插件 `connected:true`。

## 1.0.0

首个版本：跨端 SSH 扩展（apk）+ `@dsh-mu/dsh-ssh` 插件。

### 服务 P（扩展 jail）

- 资源目录（catalog）：名称 / 地址 / 登录用户 / 能力 / 归属 / 额外隧道目标；
  私钥写一次、只写不读（0600）。
- 会话级挂载：能力子集、`approval` 闸门、TTL（60s–12h，硬上限 12h）、每实例 16 个。
- 执行：`ssh:exec`（超时、cwd、stdout/stderr/exit、尾部截断）。
- 交互终端：`ssh:terminal`（open/write/read/close，缓冲 256 KB，卸载即关闭）。
- 文件：`ssh:transfer`（上传/下载，单次 8 MiB，`overwrite` 保护）。
- 隧道：`/tunnel` 一次性 loopback 端口，仅允许 catalog 声明的目标；卸载即关闭。
- 鉴权：实例令牌（12h，内存持有，P 存 hash）+ 挂载级令牌；`whoami`。
- 配对：管理员批准实例接入，可「自动批准」；限速、10 分钟过期、不批准不签发令牌。
- 审计：append-only JSONL，字段白名单，8 MB 轮转 ×3；不含地址/令牌/命令内容。
- 管理：配置页（资源 / 接入 / 审计 / 自检）、`dsh-muctl ext cli ssh …`、`/health`。
- 管理入口：网关 `/ext/<name>/` → 服务 P 根路径 `/`（页面用相对 `admin/api/…`）；
  本机 8791 `/admin` 免令牌；服务端口 8790 的 `/admin/api/*` 需管理员令牌。
  `manifest.admin.url` 与服务端口一致（`http://127.0.0.1:8790/admin`），不写 8791。
- 升级/重启：P 在数据目录写 `broker.pid`，apk 的 post-install / pre-deinstall 按 pid
  清理旧 broker，避免平台 jail fork 的旧进程占住 8790/8791。

### 插件 `@dsh-mu/dsh-ssh`

- 侧栏「远端（SSH）」：当前会话已挂载 / 可挂载、能力标签、审批标记、继承标记；
  挂载与卸载都是「按钮 → 弹窗 → 确认」。
- 工具：`ssh_list` / `ssh_exec` / `ssh_terminal` / `ssh_upload` / `ssh_download`。
- 闸门：未挂载时固定文案；能力不匹配、多个挂载未指定 `resource` 都有可执行提示。
- 审批：`tools/pre-execute` 集成 DSH 审批服务；P 二次校验。
- 会话：子会话继承父会话挂载；`agent/disposed` 时撤销本会话挂载。
- 令牌发现：`DSHMU_BROKER_TOKEN` → `broker.fifo`（读走即删）→ `broker.token` → 配对；
  只允许 loopback broker。
- 零运行时依赖；客户端 bundle 预构建、离线安装；`dsh.ext = ssh`。

### 打包

- `build-rootfs.sh`：Alpine minirootfs + python3 + openssh-client + util-linux
  （平台 jail 的 `setpriv --bounding-set` 需要 util-linux 的实现），宿主零依赖。
- `pack-apk.sh`：unsigned v3 apk（`apk mkpkg`），post-install 解 rootfs + `ext reload`。
- `scripts/pack-plugin.mjs`：构建客户端 + `npm pack` → `bundles/@dsh-mu-dsh-ssh-<ver>.tgz`。
- `scripts/broker-fake.mjs`：假 P，插件可脱离平台开发。

### 文档

- `issues/dsh-mu-upstream-issues.md`：2 个 dsh-mu bug（`ext doctor/cli` 的
  `KeyError: '_dir'`；jail `unshare --fork` 停服务留孤儿占端口）+ 1 个平台能力缺口
  （网关代理下扩展配置页的管理员身份不可验证）的复现、根因与建议补丁。

### 测试

- P：30 个用例（默认 24 + 真实 sshd 集成 6 个，opt-in）。
- 插件：33 个用例（协议 / 客户端 / 工具 / 面板 API / 客户端 DOM 冒烟）。
