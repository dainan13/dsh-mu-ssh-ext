# 设计说明

## 1. 目标与信任模型

```
不可信：实例 jail、插件、模型、实例里的文件
可信：  扩展 jail（rootfs + 本扩展代码）、/var/lib/dsh-mu/extensions/ssh 下的数据
```

**不变式**

1. 实例只能说出**资源名**。地址、端口、登录用户、私钥、长期令牌都不出现在
   插件源码、面板、工具返回值、日志里。
2. 所有动作先过**会话级挂载**：P 自己校验，不依赖插件「记得」。
3. 审计在宿主侧 append-only，实例无法删除或伪造。
4. 撤销是**动作**，不是状态检查：卸载会杀掉该挂载的终端与隧道子进程。

## 2. 为什么不是「再写一个 dsh-ssh」

`@lemoncat7/dsh-ssh` 把主机表、凭据、注入关系和审批都放在实例里——适合「用户自己的
机器」，但不适合「平台分配的主机」：地址和凭据会落进不可信域。本扩展把同一套体验
（会话头资源 chip + 抽屉 + 会话挂载 + 工具）拆成两端：

| 关注点 | 在哪 |
|---|---|
| 目录、地址、私钥 | 扩展 data（P） |
| 挂载、能力、审批、TTL、撤销 | P |
| 审计 | P |
| 面板、挂载请求、工具形状、会话继承 | 插件 |

## 3. 数据布局（宿主侧）

```
/var/lib/dsh-mu/extensions/ssh/          # 扩展 jail 里是 /var/lib/ext
├── catalog.json        # 资源：地址 / 登录用户 / 能力 / 归属 / 额外隧道（0600）
├── keys/<resource>     # SSH 私钥（0600，只写不读）
├── state.json          # 令牌(sha256) / 配对 / 实例 / 挂载 / 挂载令牌
├── known_hosts         # TOFU 主机指纹
├── audit.jsonl         # append-only，8 MB 轮转 ×3
├── admin.token         # 平台下发的每扩展网关令牌（0600；ext reload 生成/保留）
├── tmp/
└── rootfs/             # 平台 EXT_DATA 期望的位置（post-install 解压）
```

`/opt/ext` 是只读的扩展包目录；`/var/lib/ext` 只绑给本扩展的 jail。实例没有任何路径
进去，也没有能力（`--bounding-set=-all`）。

## 4. 挂载与继承

- mount = `(instance, user, session, resource, caps, approval, ttl)`，存在 P。
- 插件解析当前会话：`session.header.parentSession` 向上走（最多 8 层、防环），
  查询时带 `ancestors`，P 返回本会话 + 祖先的挂载，并标注 `inherited_from`。
- 父会话撤销（DELETE / 结束）→ 子会话下一次解析就拿不到，继承自然失效。
- 会话结束：插件监听 `agent/disposed`，只 DELETE **该会话自己**的挂载；子会话
  继承来的不重复删除。
- TTL 兜底：P 的 janitor 每 20 秒清理过期挂载/配对/令牌，并关闭对应终端/隧道。

## 5. 审批

两个层面都做：

1. **插件**：`tools/pre-execute` 钩子在挂载 `approval=true` 时返回 `{kind:'ask'}`，
   DSH 的审批服务把确认弹到用户面前。只有审批通过，工具主体才会执行。
2. **P**：挂载级请求必须带 `approved: true`，否则 `403 approval_required`。
   即使有人绕过插件直接调 P（同实例内），也拿不到动作。

工具主体的 `approved` 只看挂载的 `approval`，不看请求参数——模型无法自己「批准」。

## 6. 传输：为什么是 OpenSSH 子进程

- rootfs 自带 `openssh-client`；宿主与实例都不需要装 ssh 库。
- 撤销 = `terminate()` 进程，立即生效；不需要信任库对象状态。
- 一条实现覆盖 exec、`-tt` 交互 shell、`cat >`/`head -c` 传输、`-N -L` 隧道。
- 不引入 `py3-asyncssh`：少一个运行时、少一套代码路径（需求书把它列为示例依赖，
  不是功能要求）。
- rootfs 额外带 `util-linux`：平台的 jail 以 `setpriv --bounding-set=-all` 降权，
  Alpine 的 BusyBox `setpriv` applet 没有这些选项。

命令构造：`ssh [选项] -- user@host <command>`；`cwd` 作为 `cd '<cwd>' && …` 前缀；
传输路径用 `shlex.quote`。**不**在 P 里拼任意 shell，除上述两类字符串外没有解释器。

## 7. 传输、令牌与配对

- **传输**（新契约）：实例插件连 `/run/dsh-mu/ssh/api.sock`；平台网关连
  `/run/dsh-mu/ssh/admin.sock`（admin 永不进实例）。P 在 jail 里写
  `/run/dsh-mu/ssh/api.sock` 与 `/run/dsh-mu/ssh/admin.sock`；旧 0.4x/0.95.x 的
  `/run/dsh-mu-ext/{api,admin}` 作为只读迁移兜底自动识别。
  （rw 挂载），不 bind 任何 TCP 端口。开发/测试可用 `brokerUrl` 指向 TCP 假 P。
- 规范 §4.2 的 `DSHMU_BROKER_URL` / `broker.url` 仍支持，仅作为**开发覆盖**；
  `broker.fifo` 令牌交付平台尚未实现，当前 `POST /broker/v1/pair` **自动接入**：
  直接签发不过期令牌（账号 = 实例名），不显示配对码、不需要人工批准。
- 兼容开关 `DSHMU_EXT_AUTO_PAIR=0` 回到旧的人工配对（令牌 12h）。
- 令牌只在实例内存里；P 重启后旧令牌失效 → 插件自动重新接入。
- 令牌在 P 里只存 sha256；日志和审计从不打印它。

## 7a. 启动顺序与 socket 目录

**socket 路径由平台提供，broker 不自己拼**：

1. 平台若传 `DSHMU_EXT_API_SOCK` / `DSHMU_EXT_ADMIN_SOCK`，broker **原样绑定**；
2. 1.9.x 平台不传 env，而是在 jail 的 EXTRA_MOUNTS 里把
   `/run/dsh-mu/ext/<name>/{api,admin}` 挂到 `/run/dsh-mu-ext/{api,admin}`；
   broker 使用这两个**平台已挂载**的路径；
3. manifest 的绝对 socket（`/run/dsh-mu/ssh/...`）只是**声明**，绝不据此拼 jail 路径。

两者都没有时退出 1；仅本地开发可用 `DSHMU_EXT_ALLOW_DEFAULT_SOCKETS=1` 临时用声明值。

broker 启动时：

- 检查平台提供的两个 socket 的父目录是否存在且可写；
- 缺失则每 2s 重试，最多 30s，并打印尝试次数/缺失路径；
- 超时后打印原因并 `return 1`（supervise-daemon 会重试），绝不自己创建目录；
- 平台 0.95.0+ 的服务脚本还带 `after dsh-mu-gateway` / `after dsh-mud`；
  manifest 的 `service.after` 作为同一意图的声明，旧平台可读取/忽略。

## 7b. 凭据引导：「密钥」对话框

资源可以先保存为“无密钥”，管理员在配置页点「密钥」，在对话框里点生成并输入**服务器密码**：

1. P 用 OpenSSH 的 `SSH_ASKPASS`（`SSH_ASKPASS_REQUIRE=force`）做一次密码认证，
   只为验证密码；密码放在 `ssh` 子进程的环境变量里，**不进 argv、不写日志**；
   辅助脚本在 `data/tmp` 下 0700，调用后删除。
2. `ssh-keygen -t ed25519` 生成一对密钥（临时目录，结束后删除）。
3. 通过密码连接把公钥追加到 `~/.ssh/authorized_keys`（`grep -qxF` 先去重；
   `~/.ssh` 0700、`authorized_keys` 0600）；注释固定为
   `dsh-mu:<resource>:<unix 时间>`，服务器上能直接看出“dsh-mu 建的 / 什么时候 /
   给哪个资源”。
4. 用新私钥做一次 `ssh ... true` 验证；失败则报错且不保存。
5. **重新生成**（`force`）：只删除本扩展 catalog 里记录的**旧公钥整行**
   （`key_public`，精确匹配；先在新密钥验证成功后删），其他任何行都不动；
   旧版本导入的密钥没有 `key_public` 记录 → 只追加新密钥并提示“旧密钥仍然有效”。
6. 成功后私钥写入 `keys/<resource>`（0600），catalog 记录
   `key_fingerprint / key_type / key_origin=dsh-mu / key_created_at / key_comment /
   key_public`（后两者都不是秘密）；密码在任何阶段都不落盘、不进审计、不进实例。

配置页的「密钥」对话框就是这套流程的 UI：有密钥先测试并显示指纹/创建时间/来源；
没有密钥显示状态；统一的生成按钮按状态叫「生成密钥」或「重新生成密钥」。

错误映射：`bad_password`（密码验证失败）、`key_exists`（已有私钥，先删再注册）、
`authorized_keys_failed`（写入失败）、`key_verify_failed`（公钥写入但密钥登录失败）。
日常 exec/终端/传输仍然只用私钥；注册完成后密码不再被使用。

## 7c. 登录后进入指定环境（2.1.0）

资源级 `login` 由管理员配置，P 在 SSH 连接/命令包装时执行：

- `terminal` 替代默认 shell；`exec` 包装每条 `mu_ssh_exec`；
- `map` 以实例名为 key 解析 `{target}`；无 map 时 target=实例名；
- 精确 key 或 `""` 的值为 null → 拒绝；无精确 key 且无 `""` → 实例名；
- `{target}`/`{command}` 均 shell quote；`{command}` 只用于 exec；
- 实例不能传 login 模板；传输/隧道仍以 SSH 登录用户执行（UI 提醒）；
- 这是便捷入口（L2），不是强隔离；实例身份自报，信任用户使用。

## 8. 配置页：admin.sock + ext-ui v1

### 8.1 ext-ui v1（2.1.4）

配置页按 `dsh-mu/docs/21-扩展接入规范-UI确认稿对齐.md` 迁移为 A 形态：

- manifest：`requires.ext-ui=1`；`admin.ui={kit:1,chrome:"host"}`；
  `admin.nav`（左轨入口）；`admin.pages`（资源/接入/审计/自检，资源默认）。
- 页面只渲染 `?page=` 对应的内容；标题、tab、面包屑、主题由宿主画；
  样式全部来自 `/mu-static/ext-kit/1.css`，页面里不再有自有 `:root`/header/tab/
  颜色/字体/圆角。
- 协议：上行 `ready/title/badge/toast/error/dirty`；下行 `init/theme/navigate`；
  `dshmu:init` 后加 `html.is-embedded`，隐藏直接打开时的兜底 header/tab。
- 平台尚未实现 A 形态时，页面仍可作原始页打开（兜底 header/tab），但 kit 路由/
  主题/左轨入口不会生效。

## 8b. 配置 API 的入口

- 平台网关把 `/ext/ssh/` 代理到 `admin.sock`（`proxy_pass http://unix:…:/`），并带
  `X-DSH-MU-Ext-Token: <平台为 ssh 生成的令牌>`；P 与 `<data>/admin.token` 比对，
  相等才提供 `/admin/api/*`。**页面不保存、也不要求粘贴任何令牌**。
- 页面在 admin socket 的**根路径 `/`** 提供（`/admin`、`/index.html` 同页），所有 API
  一律**相对 URL**（`fetch('admin/api/…')`）：浏览器在 `/ext/ssh/` 下解析为
  `/ext/ssh/admin/api/…`，代理剥离前缀后到 P 的 `/admin/api/…`。写成
  `/admin/api/…` 会在代理下 404。
- `api.sock` 上**没有** `/admin`/`/admin/api`：实例即使猜到路径也拿不到配置页，
  只能调用 `/broker/v1/*` 和公开的 `/health`。
- 宿主排障用 `curl --unix-socket …/admin.sock -H "X-DSH-MU-Ext-Token: …"` 或
  `dsh-muctl ext cli ssh …`（CLI 自己读 `admin.token`）。浏览器不直连 socket。
- `manifest.admin.url` 只是服务器侧说明（`http://unix/api`），平台不拿它拼浏览器
  地址；没有端口，也没有 8791。
- 网关跑在**自己的 jail** 里，早期版本 jail 内 `/run` 是私有 tmpfs，看不到宿主
  `/run/dsh-mu/ext/<name>/admin/admin.sock` → `/ext/<name>/` 502。0.41.0 起把
  `/run/dsh-mu/ext` 同路径 rw 绑进网关 jail；`ext status` 也会显示
  `connect: ok`，`doctor` 在 admin socket 连不上时直接 FAIL。

## 9. 插件侧的关键约束

- 运行时零 npm 依赖；只 import 宿主提供的 `@deepseek-ai/dsh-tools`（peer）。
- 面板走同源插件 API（`/dsh-mu-ssh/v1/*`），浏览器**不直连 P**。
- 客户端 bundle 是经典脚本 + `window.__ModuleLoader__.load({id, factory})`，
  `react` / `react-dom` / `react/jsx-runtime` / UI primitives 用平台 seed 模块；
  随包离线安装（无 install/postinstall 网络动作）。
- 面板只显示：资源名、显示名、能力、审批状态、是否继承；没有地址/端口/令牌。

## 10. 平台缺口与后续

| 缺口 | 影响 | 本扩展的过渡 |
|---|---|---|
| 0.35.0 未实现 `broker.fifo` / `broker.url` 注入 | 实例拿不到一次性令牌 | 配对流程 + 优先读 FIFO（平台补上后自动生效） |
| 网关代理的页面无法把平台管理员身份传给扩展 | 配置 API 仍需扩展令牌 | **0.39 已解决**：admin.sock 不进实例 + 平台 `X-DSH-MU-Ext-Token`；页面无需粘贴 |
| `net.egress` 是静态清单 | 换网段要改包 | 文档写清；后续可由平台改成可配置 |
| 平台没有「会话结束」回调给扩展 | P 不知道会话何时结束 | 不做时间回收；由插件 `agent/disposed`、手动卸载、资源删除、权限移除清理 |
| 扩展页面在网关下必须用相对 URL | 绝对 `/admin/api/…` 在 `/ext/<name>/` 下 404 | 页面统一 `admin/api/…`；`scripts/test-admin-page.mjs` 在 `/ext/ssh/` 下冒烟 |
| 平台 jail 依赖 rootfs 里的 util-linux `setpriv` | 只有 BusyBox 的 rootfs 起不来（`unrecognized option: bounding-set`） | 扩展 rootfs 固定带 `util-linux` |
| `cmd_ext` 对已注册扩展 `KeyError: '_dir'`（0.34–0.36） | `dsh-muctl ext doctor/cli <name>` 崩溃 | **0.39 已修**：`ext_manifests()` fallback；1.1.0 要求 ≥0.39 |
| 平台 jail `unshare --fork`（0.34–0.36） | 停服务/换 apk 可能留下 broker 占端口 | **0.39 已修**：去掉 `--fork`；扩展的 `broker.pid` 清理保留作兜底 |
| 扩展换 bundle 后 `plugin push` 跳过已安装的包（0.39） | 实例继续跑旧插件 | **0.40 已修**：按版本升级、直解 tarball、bundle 换版只留一行且 policy 自动更新 |
| 网关 jail 的 `/run` 是私有 tmpfs，看不到扩展 admin.sock（0.39/0.40） | `/ext/<name>/` 502（扩展明明在跑） | **0.41 已修**：`/run/dsh-mu/ext` 同路径 rw 绑进网关 jail；实测网关 jail 内 curl 200 |

> 上述平台缺口对应的 bug 报告与建议补丁见
> [`issues/dsh-mu-upstream-issues.md`](../issues/dsh-mu-upstream-issues.md)。

## 11. 威胁与对策

| 威胁 | 对策 |
|---|---|
| 模型想直连目标 | 工具只认资源名；实例没有 ssh 库/凭据；P 只接受挂载动作 |
| 模型想给自己授权 | 挂载只在面板（人的动作），没有 `ssh_mount` 工具 |
| 模型伪造「已确认」 | `approved` 由插件在审批通过后填；P 也校验 |
| 同实例另一个会话偷用挂载 | 挂载按 session 存；插件按会话解析；P 记录请求会话 |
| 实例读审计/目录 | 数据在扩展 jail，实例无路径、无 capability |
| 管理员误删资源 | 删除前二次确认；删除同时撤销挂载并写审计 |
| 实例伪造配对名 | 自动接入只给本地实例签发令牌；资源仍按 owner/allow 限制；可调大/关闭自动接入 |
| 令牌泄漏 | 只存内存；P 存 hash；自动接入不过期；`instance revoke` 立即失效；手动模式 12h |
| 私钥泄漏 | 只写不读（P 从不返回）；0600；删除资源时一并删除 |

## 9. 进程模型与信号处理（2.1.4）

- **单实例**：`broker.py` 启动先对 `data/broker.lock` 做 `flock(LOCK_EX|LOCK_NB)`，
  成功后才写 `data/broker.pid`；第二个实例打印已有 pid 后直接退出 0，不抢 socket。
  pid 文件只是给平台/卸载脚本看，锁文件**不删**，避免 unlink 后新进程锁到不同 inode。
- **信号**：SIGTERM/SIGINT 只置停止事件并启动 5 秒看门狗；
  主线程关闭 admin/api 监听 socket → 停止 janitor（join）→ `Transport.kill_all()`
  先 TERM 再 KILL 所有 ssh/ssh-keygen 子进程并 `wait` 回收 → 清理 socket/pid → 退出 0。
  5 秒未完成则看门狗 `os._exit(1)`。
- **子进程**：`transport._run` 和 terminal/tunnel 的 `Popen` 全部登记到
  `Transport._children`；不 setsid/daemonize，子进程继承平台 cgroup。
  退出/卸载时 `kill_all` 统一回收，避免 exec 会话留下的 ssh 变成孤儿。
- **上限**：manifest `limits` 与同名环境变量
  `DSHMU_EXT_MAX_SESSIONS`（默认 16，每实例并发会话）、
  `DSHMU_EXT_IDLE_TTL`（默认 0 = 不回收；设为秒数才启用，回收记 `mount.idle`）、
  `DSHMU_EXT_MAX_CHILDREN`（默认 32，全局 SSH 子进程）；manifest/README 同值。
- **socket 来源**：只绑定平台提供的路径——优先 env
  `DSHMU_EXT_API_SOCK`/`DSHMU_EXT_ADMIN_SOCK`；平台未传时使用其 jail 挂载的
  `/run/dsh-mu-ext/{api,admin}`。manifest 的绝对 socket 只是声明，不参与拼路径。
- **平台直管**：service.kind=jail，不装 init.d；运行态只写扩展数据目录，
  日志走 stdout/stderr，由平台重定向；不依赖 openrc respawn。
