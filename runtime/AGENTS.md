# Runtime：用户开发机与启动合成

本目录构建每个用户的完整开发机镜像。OpenChamber/OpenCode 来自固定上游版本，平台自有逻辑负责启动前合成配置、公共技能和企业模型认证。

## 镜像与启动边界

```text
Controller 创建普通用户容器，挂载持久 home 与只读公共目录
  → entrypoint.sh
  → fleet-config start（flock 串行化）
      └── adapter.start：配置/规则/技能 generation
  → platform-auth.mjs：通过临时 loopback OpenCode API 同步平台凭据，关闭临时服务
  → exec OpenChamber serve --foreground :3000
  → OpenChamber 托管自己的 OpenCode 子进程
```

- `/opt/openchamber`、`/opt/opencode`、`/opt/coding-fleet` 是镜像中的程序；`/home/openchamber` 是个人持久数据。
- `/platform/releases`、`/platform/credentials` 是**容器内部挂载路径**，与浏览器后台前缀 `/fleet` 无关。
- `entrypoint.sh` 要求实例后台密码，使用标准 HOME/配置路径，取消默认 `OPENCODE_CONFIG_DIR`，避免全局配置重读覆盖项目配置。
- 容器入口执行一次公共更新。OpenChamber 重启 OpenCode 子进程时不重新选择公共版本。
- 系统依赖在镜像构建期安装；用户在 home 安装用户态工具。Runtime 不提供 sudo 或 Docker daemon。
- `TMPDIR=/run/opencode-tmp` 使用 UID/GID 1000、mode0700、64 MiB 的可执行 tmpfs，供 Bun 原生模块加载。通用 `/tmp` 仍为 noexec；禁止取消专用目录的 exec，否则文件监听器无法加载。

## 文件地图

| 文件 | 作用 |
|---|---|
| `Dockerfile`、`debian.sources`、`vite.config.ts` | 固定上游/工具链、构建完整 Web 与运行环境 |
| `entrypoint.sh`、`fleet-config`、`cli.mjs` | 启动、锁、用户选择/status与维护命令 |
| `seed-lllw.sh`、`register-lllw-project.py`、`secrets/` | 首次启动用只读 deploy key 克隆默认 `~/src/lllw`，随后 origin 切到 HTTPS 并注册为 OpenChamber 项目；`secrets/` 是本机构建输入，不提交 |
| `fleet-gitea-token.sh` | 会话内 Gitea PAT 写入用户 home 的 600 credential store，配置仓库 HTTPS push/fetch；不需要 SSH key |
| `adapter.mjs` | 三方配置合成、个人覆盖、generation事务、迁移、恢复和回滚 |
| `lib.mjs`、`config.schema.json` | schema、文件树、文件编码/模式、原子写入等运行时约定 |
| `index.js`、`platform-plugin.js` | V2 插件入口、个人同名技能优先、平台认证命名空间 |
| `platform-auth.mjs` | 原生 V2 credential API 同步、轮换及撤销平台凭据 |
| `enterprise-policy.json`、`model-policy.json` | 企业模式及无挂载时拒绝全部供应商的系统策略 |
| `patch-openchamber.mjs` | 哈希校验固定上游，并修复 chunked 空 JSON 对象回放 |

升级 OpenChamber 不能忽略哈希校验失败，应核对上游行为再调整验证和回归。完整升级流程、候选镜像验收和回退步骤见 `UPGRADE.md`。

## 配置状态模型

```text
~/.config/opencode/opencode.json → ../coding-fleet/current/opencode.json
~/.config/coding-fleet/
  current → generations/<uuid>
  state.json → current/state.json
  choices.json                显式个人选择请求
  generations/<uuid>/         config、release、rules、skills及基线状态
  imports/                    原配置逐字节导入备份
  recovery/、recovery.json     损坏输入与恢复说明
```

新 generation 使用“上次生成基线、当前用户文件、新公共版本”合成。普通文件编辑形成个人覆盖/删除；`choices.json` 表达不能从值差异推断的意图，例如显式固定当前值、禁用、替换、恢复跟随。

先写完并校验 generation，fsync 后原子切换 current。迁移 journal 保护原文件。遇到损坏输入时保存原内容并恢复有效配置，让用户仍能通过 Web 修复；不要把“文件还在”当作“服务能够恢复”。

`rules` 会生成文件并进入 OpenCode `instructions`；Agent 基础提示词走 `config.agent.<id>.prompt`，Command 走 `template`。不清空原生个人 `skills/`、`AGENTS.md` 或项目文件。

## 技能选择与文件格式

公共技能存放在 generation 内、原生自动扫描目录之外。V2 插件等待原生配置技能插件注册后安装 skill transform，只添加与原生 ID 和名称都不冲突的公共技能。原生目录名决定技能 ID，frontmatter.name 决定展示名称，两者都需要判重。

公共名称以 `SKILL.md` frontmatter 为准。公共发布严格校验，个人本地与远程技能的发现和缓存由 OpenCode V2 管理。

文件值支持旧文本字符串和 `{base64, mode}`。支持文件应保留二进制字节及0644/0755模式；注意入口 umask，写文件需要明确落实目标权限。项目新增/改名技能后需要重新初始化发现流程，但仍使用已采用的公共快照。

## 企业模型认证

Controller 把每实例模型策略和凭据快照只读挂载到 `/etc/opencode`。`opencode.json` 包含供应商定义、系统级 `provider.use` 白名单和平台插件，`credentials.json` 单独包含密钥；不能把平台密钥写入 OpenCode config，因为原生配置 API 会返回其内容。

`platform-auth.mjs` 在应用启动前通过临时 OpenCode API 同步 `coding-fleet.<provider>` 命名空间的原生凭据。先创建并激活新值，再清理旧值，中断后可重试。平台插件在初始化时固定供应商的 integrationID，隔离既有个人 API/OAuth。个人凭据保留，企业模式关闭供应商新增入口；平台不再写旧 `auth.json`。

## 验证入口

本目录是镜像 build context：`docker build -t coding-fleet-runtime:1.0 runtime`（仓库根执行）。依赖与版本以 Dockerfile、`.node-version`、lockfile和 `DEPENDENCIES.md` 为准。

`npm test` 覆盖适配器、真实 V2 技能发现和 framing；`test-image.sh` 验证服务启动/重建及企业模式 API 拒绝。`tests/enterprise.mjs` 在一次性 root 容器内验证只读系统策略、凭据轮换和真实假模型请求，支持 `FLEET_TEST_LEGACY=1`。涉及配置最终生效时，优先验证固定二进制的实际结果。
