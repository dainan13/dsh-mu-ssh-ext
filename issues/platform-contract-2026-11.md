# ssh 扩展需要对齐的新平台契约（含 broker 多进程泄漏修复）

平台侧最近几轮改了扩展的生命周期与接口契约，ssh 扩展目前有几处不合规，
其中「broker 进程越攒越多」是硬性缺陷，请优先修。

## 一、必须先修的：进程泄漏

现象（在已迁移到平台直管的机器上）：
- 平台自检报「扩展进程数异常：ssh=10」；
- `ps` 里能看到 9 个 ppid=1 的 `python3 /opt/ext/p/broker.py`，每个占几十 MB，
  分属不同的存活时间（数小时到十几小时），说明是历次重启/重连留下的孤儿；
- 平台侧 `ext restart` / cgroup kill 之后，这些进程仍在。

根因方向（请自己确认）：
1. broker 收到 SIGTERM 后没有真正退出（listener 未 close、janitor 线程未 join、
   或主循环不响应信号），导致平台已经换新进程、老的还在；
2. 或者启动时 daemonize/setsid 脱离了父进程，成为 ppid=1 的游离进程；
3. 或者 `transport.py` 里 Popen 起的子进程没有在退出时显式 kill，父进程走了它们还在。

硬性要求（全部满足）：
- **单实例**：同一时刻只允许一个 broker 主进程；重复启动检测（pidfile + flock）后，
  后启动的直接退出并打印原因，不要形成两个 broker 同时服务。
- **可被信号终止**：SIGTERM/SIGINT 下 ≤5 秒内完成
  close 所有监听 socket → 停止 janitor → kill 自己 Popen 出来的全部子进程 → exit 0；
  超时未退出就 `os._exit(1)`，绝不允许"退出后还留着进程"。
- **子进程不脱离**：不要 setsid/daemonize；Popen 出来进程记录 pid，
  退出时逐个 kill（先 TERM 再 KILL），并 `waitpid` 回收，避免僵尸。
- **不要靠 openrc 的 respawn 保活**：平台直管模式下没有 init.d 单元，
  进程崩了由平台 watchdog 拉起；broker 自己只负责"干净地活、干净地死"。
- **资源上限**：每会话的 ssh/sshpass 子进程数、空闲会话超时（建议 30 分钟）、
  并发会话上限都要有配置项并写进 manifest/README，防止长跑堆积。

自测（必须贴结果）：

```sh
# 1) 反复重启 10 次后，进程数不增长
for i in $(seq 10); do dsh-muctl ext restart ssh >/dev/null; sleep 1; done
ps -eo pid,ppid,etime,args | grep -c "[b]roker.py"        # 期望：1
ps -eo pid,ppid,args | awk '/[b]roker.py/ && $2==1'       # 期望：空

# 2) 停掉后 cgroup 为空
dsh-muctl ext stop ssh; sleep 2
cat /sys/fs/cgroup/dsh-mu-ext/ssh/cgroup.procs            # 期望：空

# 3) 平台自检不再报扩展进程数
dsh-muctl doctor --verbose | grep -A1 "扩展进程数"
```

## 二、manifest 需要对齐的字段

当前 `manifest.json`（1.5.1）用的是旧写法（`socket: "api.sock"`、
`admin.url: "http://unix/api"`、没有 `service.kind` / `user_api` / `risk`）。
请按下面补齐：

```json
{
  "name": "ssh",
  "version": "1.6.0",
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
    "nav": { "label": "SSH 资源", "icon": "terminal", "order": 10 }
  },
  "user_api": true,
  "risk": "high",
  "plugin": { "dir": "plugin" }
}
```

要点：
- `service.kind`：jail 型写 `"jail"`（默认）；只有需要平台之外常驻的系统服务才写 `"system"`。
  `"system"` 的语义是「平台只观察、不托管」，不要为了省事写成 system。
- socket 用**绝对路径**，统一放 `/run/dsh-mu/ssh/` 下；
  不要再相对 cwd 或 `/opt/ext`，平台按这个路径渲染 nginx 反代。
- `admin.url` 写 `/ext/ssh/`（后台入口），页面必须能在这个前缀下工作（相对路径、或识别 base）。
- `user_api: true` 表示需要给普通用户用的接口：平台会额外映射
  `/ext/ssh/u/<path>` → `<socket>/u/<path>`，权限是「登录用户」而不是 admin。
  普通用户相关接口一律放 `/u/…`，管理接口留在根路径。
- 身份头由平台注入：`X-DSH-MU-Ext-Token`、`X-DSH-MU-Principal`、`X-DSH-MU-Role`，
  扩展不要自己再解析 cookie。
- `plugin.dir`：如果扩展带 DSH 客户端插件（设置页/文件面板按钮），
  插件目录固定在 `plugin/`，平台会把它装到实例 profile 与 `/opt/dsh-mu-plugins`。

## 三、生命周期与状态

- **不要自带 init.d 单元**：jail 型扩展由平台直管
  （写 `/etc/dsh-mu/extensions/<name>.conf`，cgroup 为 `dsh-mu-ext/ssh`，
  用 `dsh-mu-jail ext-ssh` 启动）。平台 `ext-supervisor ssh platform|openrc` 可切换，
  你的实现必须在两种模式下都能工作，但不要依赖 openrc 的 respawn 语义。
- **状态自己管**：运行态写 `/var/lib/dsh-mu/extensions/ssh/`（或自己的目录），
  不要写平台的 `/etc/dsh-mu/state.json`（那是平台配置，键受白名单限制会被丢弃）。
- **日志写 stdout/stderr**：平台重定向到 `/var/log/dsh-mu/ext-ssh.log`；
  不要自己做轮转，也不要写 `/root/` 下的临时日志。
- `after` 只用于「需要网关/后台先起来」的场景，不要让启动依赖人手动操作。

## 四、自检与平台检查项

平台 `dsh-muctl doctor` 对扩展会检查这些（请让它全绿）：
- 扩展进程数（cgroup 内进程数异常会报 WARN）
- 无重复 supervise/孤儿进程
- 扩展服务在跑、socket 可连、页面可开
- 扩展 manifest 与 `/etc/dsh-mu/extensions/<name>.json` 一致

## 五、交付要求

- 版本号递增（manifest + CHANGELOG 同步），CHANGELOG 只写产品行为：
  **不要写机器名、IP、客户信息、现场验证数字、日志路径**（平台侧已按此规则执行）。
- 真实的 APKBUILD 打包（现在是脚本 pack，长期要能 `apk add` 装）；
  安装后 `dsh-muctl ext list` 能看到、`ext reload ssh` 幂等。
- `docs/design.md` 补一节「进程模型与信号处理」：单实例、信号清理、子进程回收、
  会话上限与空闲超时。
- 附上第一节三条自测的实际输出（脱敏，不要带机器名/IP）。

优先级：**一（进程泄漏）> 二（manifest）> 三/四/五**。
进程泄漏不修，平台侧会一直把它当异常报出来，也会影响出网规则与内存统计。
