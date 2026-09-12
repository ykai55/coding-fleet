# Runtime：用户开发机与启动合成

本目录构建每个用户的完整开发机镜像。OpenChamber/OpenCode 来自固定上游版本，平台自有逻辑负责启动前合成配置、选择公共技能和合并默认认证。

## 镜像与启动边界

```text
Controller 创建普通用户容器，挂载持久 home 与只读公共目录
  → entrypoint.sh
  → fleet-config start（flock 串行化）
      ├── adapter.start：配置/规则/技能 generation
      └── mergeAuthDefaults：原生 auth.json
  → exec OpenChamber serve --foreground :3000
  → OpenChamber 托管自己的 OpenCode 子进程
```

- `/opt/openchamber`、`/opt/opencode`、`/opt/coding-fleet` 是镜像中的程序；`/home/openchamber` 是个人持久数据。
- `/platform/releases`、`/platform/credentials` 是**容器内部挂载路径**，与浏览器后台前缀 `/fleet` 无关。
- `entrypoint.sh` 要求实例后台密码，使用标准 HOME/配置路径，取消默认 `OPENCODE_CONFIG_DIR`，避免全局配置重读覆盖项目配置。
- 容器入口执行一次公共更新。OpenChamber 重启 OpenCode 子进程时不重新选择公共版本。
- 系统依赖在镜像构建期安装；用户在 home 安装用户态工具。Runtime 不提供 sudo 或 Docker daemon。

## 文件地图

| 文件 | 作用 |
|---|---|
| `Dockerfile`、`debian.sources`、`vite.config.ts` | 固定上游/工具链、构建完整 Web 与运行环境 |
| `entrypoint.sh`、`fleet-config`、`cli.mjs` | 启动、锁、用户选择/status与维护命令 |
| `adapter.mjs` | 三方配置合成、个人覆盖、generation事务、迁移、恢复和回滚 |
| `lib.mjs`、`config.schema.json` | schema、文件树、文件编码/模式、原子写入等运行时约定 |
| `skills-plugin.mjs` | 每项目初始化时排除与个人技能同名的公共候选 |
| `remote-skills.mjs` | 远程技能 index发现、缓存及有界获取 |
| `auth-defaults.mjs` | 平台 API 默认值与用户 OpenCode 原生认证的合并 |
| `patch-openchamber.mjs` | 对固定上游源码应用带哈希校验的请求体 framing 补丁 |

上游补丁细节见 `FRAMING-PATCH.md`；升级 OpenChamber 不能忽略哈希校验失败，应核对上游行为再调整补丁和回归。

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

公共技能存放在 generation 内、原生自动扫描目录之外。插件在每项目 config hook 中收集本地及远程个人技能名，再只加入无冲突公共路径，保证个人同名优先；个人来源彼此的冲突仍属于 OpenCode 自身行为。

名称以 `SKILL.md` frontmatter 为准，不按目录名猜测。个人损坏文件逐项容错，公共发布严格校验。远程获取有超时和完整缓存回退，不能因为配置了远程URL就关闭所有公共技能。

文件值支持旧文本字符串和 `{base64, mode}`。支持文件应保留二进制字节及0644/0755模式；注意入口 umask，写文件需要明确落实目标权限。项目新增/改名技能后需要重新初始化发现流程，但仍使用已采用的公共快照。

## 原生模型认证

`auth-defaults.mjs` 把平台 `defaults.json` 合并进 `~/.local/share/opencode/auth.json`。所有权状态 `~/.config/coding-fleet/platform-auth.json` 只保存状态/摘要，不保存 Key。

既有个人 API/OAuth 项优先；用户修改或删除了平台项后应保留个人选择。轮换/撤销只作用于仍由平台管理的值。auth与所有权状态用 journal 保证中断恢复，不能让一次写入失败破坏原生认证。

## 验证入口

本目录是镜像 build context：`docker build -t coding-fleet-runtime:1.0 runtime`（仓库根执行）。依赖与版本以 Dockerfile、`.node-version`、lockfile和 `DEPENDENCIES.md` 为准。

`npm test` 覆盖适配器、原生auth、技能发现和补丁；`test-image.sh` 验证真实服务启动/重建，`test-framing.sh` 验证上游请求体回放。涉及配置最终生效时，优先验证固定 OpenCode 二进制的实际结果；纯 JSON 夹具相等不足以证明模型运行行为。
