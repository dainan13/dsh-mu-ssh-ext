# @dsh-mu/dsh-ssh

DSH 侧的 SSH 插件：会话头（标题右侧、tabs 上方）的资源 chip +「远端（SSH）」抽屉 + 五个 `ssh_*` 工具。
它是 **`dsh-mu-ssh-ext` 扩展携带的受管插件**：地址、私钥和审计都在扩展自己的
jail（服务 P）里，本插件只拿资源名、能力和会话级挂载。

## 装法

由平台导入，不要手工装：

- 扩展的 `bundles/@dsh-mu-dsh-ssh-<ver>.tgz` 会被导入为 `source=apk` 资产，
  后台显示 **随扩展**，不能删除/更新（升级 = 换扩展 apk）。
- 三个开关（受保护 / 预装 / 推送）照常可用。

离线安装也支持：`dsh` 的插件管理走 `file:` tarball，本包**运行时零依赖**。

## 工具

| 工具 | 能力 | 参数 |
|---|---|---|
| `ssh_list` | — | 无 |
| `ssh_exec` | `ssh:exec` | `resource?`, `command`, `timeoutMs?`, `cwd?` |
| `ssh_terminal` | `ssh:terminal` | `resource?`, `action`, `terminal?`, `text?`, `waitMs?` |
| `ssh_upload` | `ssh:transfer` | `resource?`, `localPath`, `remotePath`, `overwrite?` |
| `ssh_download` | `ssh:transfer` | `resource?`, `remotePath`, `localPath`, `overwrite?` |

每个工具第一步都会解析**本会话的挂载**（含父会话继承）。没有挂载时统一报：

> 当前会话没有挂载任何 SSH 资源，请让用户在「远端」面板挂载后再试。

## 配置（`cordis.patch.yml`）

```yaml
- insert:
    - id: mu-ssh
      name: '@dsh-mu/dsh-ssh'
      config:
        apiPrefix: /dsh-mu-ssh/v1
```

可选：`instance`（默认取 `DSHMU_NAME`）、`socketPath`（默认
`/run/dsh-mu-ext/ssh/api.sock`，平台只读绑进实例）。生产环境**没有 TCP 地址**；
`brokerUrl`（或 `DSHMU_BROKER_URL` / `DSH_HOME/.dsh-mu/broker.url`）只是开发/测试用的
TCP 假 P 覆盖，仍只接受 loopback。

## 开发

```sh
npm install        # 仅构建期：esbuild + react/react-dom + jsdom（测试用）
npm run build      # src/client.jsx → lib/client.js
npm test           # 36 个用例；需要宿主 @deepseek-ai/dsh-tools（test/host.mjs 自动找）
```

脱离平台联调：

```sh
node ../scripts/broker-fake.mjs --port 8790     # 假 P（也支持 --pending / --socket）
DSHMU_BROKER_TOKEN=fake-token npm test
```

`test/host.mjs` 会在 `node_modules/@deepseek-ai/dsh-tools` 建一个符号链接指向本机
DSH 安装；找不到时相关用例自动 skip。这个目录不会进 npm 包。
