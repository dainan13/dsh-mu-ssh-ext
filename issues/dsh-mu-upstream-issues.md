# dsh-mu 上游问题与建议

> 提交对象：dsh-mu 维护者
> 来源：`dsh-mu-ssh-ext` 1.0.0 / 1.1.0 的安装与实测（Alpine 3.24，dsh-mu 0.34.0 / 0.36.0 /
> 0.39.0）。
>
> **状态**：全部已修复 —— 0.39.0 修 1/2/3；0.40.0 修 4（插件按版本升级）；
> 0.41.0 修 5（网关 jail 看不到 admin.sock → 502）。下面保留复现与验证记录。

---

## 1. [已修复 0.39] `dsh-muctl ext doctor <name>` / `ext cli <name> …` 曾 `KeyError: '_dir'`

- 0.34–0.36 复现：注册清单被剥离 `_` 字段，`cmd_ext` 优先使用注册版并读
  `manifest["_dir"]` → 崩溃。任何扩展都会踩到。
- 0.39.0 已加 `ext_manifests()` fallback；`ext doctor ssh` / `ext cli ssh health` 实测通过。
- 验证：`dsh-muctl ext doctor ssh`、`dsh-muctl ext cli ssh health`。

## 2. [已修复 0.39] jail `unshare --fork` 停服务留下 broker 占端口

- 0.34–0.36：`jail/dsh-mu-jail` 用 `exec unshare … --fork /bin/sh`，停服务只杀
  包装进程，broker 子进程继续监听 8790/8791 → 新服务 `Address in use`。
- 0.39.0 已去掉 `--fork`（并配合 socket，不再有端口）；扩展保留 `broker.pid`
  清理作为兜底。
- 验证：装扩展 → `rc-service dsh-mu-ext-ssh stop` → `pgrep -af 'broke[r].py'` 应为空 →
  `start` 无 `Address in use`。

## 3. [已由 0.39 方案解决] 网关代理下扩展配置页的管理员身份不可验证（1.0.0 时代）

- 1.0.0 时代：实例可直连 `service.port` 并伪造 `X-DSH-MU-Admin`，扩展无法验证
  “来自网关”；只能自建管理员令牌让用户粘贴一次。
- 0.39：`admin.sock` 目录 0700 且**不进实例**；网关代理带平台为每个扩展生成的
  `X-DSH-MU-Ext-Token`（值在 `<data>/admin.token`，0600）。扩展比对即可，无需人工令牌。
- 1.1.0 已按此实现并验证：无 token 的 `/admin/api/state` 401，带 token 200。

## 4. [已修复 0.40.0] 扩展换 bundle 后，实例里的插件不会升级

### 现象

扩展从 1.0.0 换到 1.1.0（`bundles/@dsh-mu-dsh-ssh-1.1.0.tgz`），平台：
- 新资产导入了（`plugin list` 显示 policy 1.1.0）；
- 但 `plugin push` 输出 “existing instances were updated”，实例 profile 仍是
  `file:/home/dsh/.cache/dsh-mu-plugins/dsh-mu-dsh-ssh-1.0.0.tgz`；
- 实例里插件继续连旧的 127.0.0.1:8790（1.1.0 起该端口已不存在）→
  `broker_unreachable`，面板不可用。

### 根因

1. `install_phase()`（`cli/dshmuctl.py`，0.39.0 约 4326 行）先算
   `have = installed_package_dirs(name) | {r["pkg"] for r in instance_plugins(name)}`，
   `if not wanted or pkg in have: continue` —— **只要实例已装过同名包就跳过**，
   不管 policy 指向的资产文件/版本已经变了。
2. `ext_import_bundles()` 导入新 bundle 时只新增资产，不把同扩展的旧版本资产标
   `orphaned`，也不自动把 `plugin_policy[pkg].spec` 指到新资产；旧资产还留在
   `plugin_assets` 里，`asset_by_name()` 取第一个 → 仍可能指回旧版本。
   我们的安装脚本额外把 policy 指到 1.1.0 并删掉旧资产后才正确。
3. 即使把 `install_phase` 改成“版本不同就重装”，它用的
   `plugin_exec(name, "add", "file:/…1.1.0.tgz")` 会调 `pnpm add`；**离线/受限网络下
   这个 pnpm 进程会长时间不返回**（本机实测卡住 >5 分钟，最后只能 kill），
   且 `dsh-muctl instance plugin add` 不接受 `file:` 参数（只接受 npm 名）。

### 建议

- `ext_import_bundles()`：对同一 `name` 的旧 `source=apk` 资产标 `orphaned`，并把
  `plugin_policy[name].spec` 指到新导入的 spec（或在 `asset_by_name()` 里优先
  “非 orphaned / 版本最高”）。
- `install_phase()`：已安装时比较 policy 资产的**文件名/版本**与
  `instance_plugins()` 的当前 source，不同则重装（不要只看包名）；重装走
  `file:` 且加 `--offline`/直接解包替换，避免联网卡住。
- 提供一个“升级插件”命令（平台内部）：把新 tarball 放进实例 cache、替换
  `node_modules/<pkg>` 与 `package.json` 的 `file:` 依赖，再重启实例；不要依赖 pnpm
  联网解析。
- `instance plugin add file:…` 允许 file 规格（或文档说明只能用 `plugin push`）。

### 0.40.0 的修复

- `install_phase` 读 `node_modules/<pkg>/package.json` 的 version 与资产版本比较，
  不同就升级（日志 `upgrading 1.0.0 -> 1.1.0`）；
- 升级不走 pnpm：`install_package_direct()` 直接解 tarball、改 `package.json` 的
  `file:` 依赖、chown 给实例 uid（实测 0.01s）；
- bundle 换版：同名包只保留一行资产、policy 自动指向新 spec；
- `ext reload` 导入新 bundle 后立即对已装实例 push。

本扩展 1.1.0 → 1.1.1 的升级已由该机制自动完成，无需手工解包。

### 复现（0.39.0，历史）

```sh
# 装 1.0.0 扩展并把插件推到实例
# 换 1.1.0 apk 后
dsh-muctl ext reload
dsh-muctl plugin push @dsh-mu/dsh-ssh
dsh-muctl instance plugin list alice      # 仍是 1.0.0 的 file: tgz
# 实例里插件连 8790（已无监听）→ broker_unreachable
```

---

## 附：1.1.0 的平台依赖（已满足）

- `service.socket` / `admin.socket`（0.39）
- `/run/dsh-mu/ext/<name>/{api,admin}` 目录与挂载（0.39）
- `X-DSH-MU-Ext-Token` + `<data>/admin.token`（0.39）
- 网关 `proxy_pass http://unix:…:/`（0.39）
- 实例只在启动时绑定 api 目录 → 装/升级后需 `dsh-muctl instance restart`

## 5. [已修复 0.41.0] 配置页 `/ext/<name>/` 502（网关看不到 admin.sock）

### 现象

0.39/0.40：扩展在跑、`admin.sock` 存在、宿主 `curl --unix-socket` 200，但后台
「扩展 → ssh → 配置」502；`curl -w '%{http_code}' /ext/ssh/` = 502。

### 根因

网关跑在**自己的 jail** 里，jail 内 `/run` 是私有 tmpfs；扩展的 admin.sock 在宿主
`/run/dsh-mu/ext/<name>/admin/admin.sock`，网关进程里没有这个路径 →
`connect() ... No such file or directory` → 502。与 socket 权限无关。

### 0.41.0 的修复

`write_gateway_jail_conf()` 在有扩展时把 `/run/dsh-mu/ext:/run/dsh-mu/ext:rw` 绑进
网关 jail；`ext status` 增加 `connect: ok|missing|eacces|refused`；`doctor` 在 admin
socket 连不上时直接 FAIL 并提示 `/ext/<name>/ cannot work`。

### 验证（本机 0.41.0）

```sh
nsenter -t <nginx master> -m -- \
  curl -s -o /dev/null -w '%{http_code}\n' \
  --unix-socket /run/dsh-mu/ext/ssh/admin/admin.sock http://localhost/   # 200
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/ext/ssh/      # 302（登录页）
dsh-muctl ext status ssh   # adm sock ... (connect: ok)
```

## 6. [0.41.0 新发现] `install_package_direct()` 把 **宿主绝对路径** 写进 profile 的 `file:` 依赖

### 现象

0.40 的“按版本自动升级”确实把实例从 1.1.0 升到了 1.1.1，运行也正常；但升级后
profile 的 `package.json` 变成：

```json
"@dsh-mu/dsh-ssh": "file:/var/lib/dsh-mu/instances/alice/home/.cache/dsh-mu-plugins/dsh-mu-dsh-ssh-1.1.1.tgz"
```

这是**宿主路径**；实例 jail 里对应路径是 `/home/dsh/.cache/dsh-mu-plugins/...`。实例启动
不受影响（node_modules 已经解好），但之后在这个 profile 里跑 pnpm（例如再装一个插件、
`plugin remove` 后重装）会解析不到该 `file:`，可能失败。

### 根因

`cli/dshmuctl.py` 的 `install_package_direct()`（0.41.0 约 4395 行）：

```python
dest = f"{stage}/{os.path.basename(file_path)}"   # stage = 宿主 */home/.cache/dsh-mu-plugins
...
deps[pkg] = f"file:{dest}"                        # ← 写的是宿主路径
```

而 pnpm 写的既有 spec 是 `file:/home/dsh/.cache/dsh-mu-plugins/<name>.tgz`（jail 内路径）。

### 建议修复

```diff
-    deps[pkg] = f"file:{dest}"
+    deps[pkg] = f"file:/home/dsh/.cache/dsh-mu-plugins/{os.path.basename(file_path)}"
```

或统一用 `plugin_cache_spec(...)` 生成（同文件里已有返回
`file:/home/dsh/{PLUGIN_CACHE_IN_JAIL}/<file>` 的函数），再 `shutil.copyfile` 到宿主对应位置。

### 本机临时处理

自动升级后把两个实例的 `package.json` 改回
`file:/home/dsh/.cache/dsh-mu-plugins/dsh-mu-dsh-ssh-1.1.1.tgz`，重启后
`/dsh-mu-ssh/v1/health` 仍 `connected:true`。1.1.0 → 1.1.1 的版本升级本身是成功的。
