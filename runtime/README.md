# Coding Fleet Runtime

实现范围：本目录。对外镜像 `coding-fleet-runtime:1.0`，Web 端口 3000；配置协议遵循 `../IMPLEMENTATION.md`。

## 构建与运行

以下命令的工作目录均为仓库内的 `runtime/`。

```sh
# 生产：从固定官方镜像、固定提交和 lockfile 构建，构建上下文仅本目录
docker build -t coding-fleet-runtime:1.0 .

# 本地集成：复用已经验证的同版本应用层，跳过整个 Web 编译
docker build --build-arg BASE_IMAGE=void-image-openchamber:smoke-v3 \
  -t coding-fleet-runtime:1.0 .
```

默认 `BASE_IMAGE=production-base` 是 Dockerfile 内部阶段。生产路径获取 OpenChamber 2.8.0 固定提交，使用其 `bun.lock`、Bun 原生依赖补丁、SDK 和正式 Web 构建。服务端先编译到 `packages/web/build`，再进入运行镜像。构建工具链为 Node 24.14.0 和 Bun 1.4.4；Vite 关闭 `reportCompressedSize`。

固定输入见 `DEPENDENCIES.md`。Debian 软件仓库使用 2026-10-20 snapshot。可重建的输入不等于承诺跨架构/工具链的逐字节镜像 ID 相等。

升级固定版本、兼容性检查和验收门槛见 [UPGRADE.md](UPGRADE.md)；2026-10 的 V2 升级结果记录在 [UPGRADE-V2.md](UPGRADE-V2.md)。

OpenChamber Web 默认使用简体中文。`vite.config.ts` 在页面入口注入原生 `__OPENCHAMBER_HOST_LANGUAGE__ = "zh-CN"`，浏览器中已保存的个人语言选择优先。调整此默认值需要重新构建 Web；复用 `BASE_IMAGE` 时，该镜像应包含对应的 Web 构建。

OpenChamber 上游已包含双 HTTP framing 修复；本地补丁保留 chunked 空 JSON 对象。构建在编译前严格校验 `proxy.ts` 的源码 hash，回归覆盖 UTF-8、空对象、keep-alive 与 SSE，详见 `FRAMING-PATCH.md`。

Controller 应提供：

- 整个 `/home/openchamber` 持久挂载，已有 bind home 由宿主准备为 UID/GID `1000:1000`。
- releases 只读挂载 `/platform/releases`。
- 每实例模型策略快照只读挂载 `/etc/opencode`，包含平台供应商配置、凭据和供应商白名单。
- 必填随机 `OPENCHAMBER_UI_PASSWORD`；缺少密码时入口退出。
- Docker `--init`、只读根文件系统、可写 `/tmp` 和 `/run`、CPU/内存/PID 限额。可参考 `test-image.sh` 的实际参数。
- `/run/opencode-tmp` 使用独立 64 MiB tmpfs：`rw,exec,nosuid,nodev,mode=700,uid=1000,gid=1000`。入口将 `TMPDIR` 固定到该目录，供 Bun 加载内嵌原生模块；通用 `/tmp` 保持 noexec。
- 标准 HOME/XDG 路径。入口取消 `OPENCODE_CONFIG_DIR`；拒绝自定义 `OPENCODE_CONFIG`、入口 `OPENCODE_CONFIG_CONTENT`、`XDG_CONFIG_HOME`。OpenChamber 之后给托管进程注入自己的插件内容正常工作。

程序/工具在 root 所有的 `/opt` 和系统目录，普通用户无法更新应用本体。入口执行一次适配器，然后 `exec ... serve --foreground`。托管 OpenCode 子进程恢复不会调用适配器。HEALTHCHECK 同时检查 `isOpenCodeReady` 和 `openCodeRunning`。正常 foreground SIGTERM 退出实测为 143。

## 默认 lllw 仓库

镜像内带有 `lllw/lllw` 的只读 deploy key 和固定 known_hosts。`entrypoint.sh` 在每次启动时调用 `seed-lllw.sh`：如果 `~/src/lllw` 不存在，就从 `ssh://git@git.lllw.cc:222/lllw/lllw.git` 克隆一份到用户 home；已有目录不会覆盖。克隆成功后，`register-lllw-project.py` 会把该目录加入 `~/.config/openchamber/settings.json` 的项目列表；已有项目保留，首次没有项目时才设为当前项目。初始克隆使用独立的读权限 deploy key。克隆完成后 `origin` 切换为 HTTPS。默认认证流程是会话内 token：用户在 Gitea 创建 personal access token，通过 `openchamber_secret` 私密输入，AI 运行 `fleet-gitea-token` 把凭据写入用户 home 的 600 文件并配置仓库的 credential store。不需要 SSH key，也不要求用户先进入 OpenChamber 设置。OpenChamber 的 Gitea/Source Control 绑定仍可作为可选方案。

`secrets/lllw_deploy_key` 和 `secrets/lllw_known_hosts` 是构建输入，被 Git 忽略，不能提交。轮换时在 Gitea 仓库设置中新增只读 deploy key，替换本地 private key 后重建镜像；旧 key 可以删除。构建机缺少这两个文件时 Docker build 会失败。

用户第一次 push 遇到认证失败时，默认提示其登录 `https://git.lllw.cc`，在 Applications 创建访问令牌，然后在会话中通过私密输入交给 AI；AI 用 `fleet-gitea-token` 配置本地凭据。只有用户明确要求时，才改走 OpenChamber 的 Gitea/Source Control 连接与仓库绑定。种子克隆只保证初始代码，不授予写权限；不需要生成 SSH key。

## 公共发布与唯一全局配置

启动读取 `/platform/releases/current` 的文本 ID，再读取 `/platform/releases/<id>/release.json`：

```json
{
  "id": "v1",
  "config": { "model": "example/model" },
  "rules": { "team-review": "Review changes carefully." },
  "skills": {
    "review": {
      "SKILL.md": "---\nname: review\ndescription: Review changes\n---\nRead scripts/check.py.",
      "scripts/check.py": {"base64": "IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwo=", "mode": 493}
    }
  }
}
```

缺少 current 表示没有公共默认值，仍可启动。启动时无效的个人 JSON、choices 或公共 release 会先逐字节备份，再恢复已校验的基线；没有历史基线时使用有效的最小配置，让 Web 终端保持可用。多个全局配置文件的迁移歧义、非法 managed 目录指针、磁盘写入故障仍需管理员处理。

```text
~/.config/opencode/opencode.json -> ../coding-fleet/current/opencode.json
~/.config/opencode/skills/        个人原生 skills，适配器不搬移或清空
~/.config/opencode/AGENTS.md      个人规则，适配器不改写
~/.config/coding-fleet/
  current -> generations/<uuid>
  state.json -> current/state.json
  choices.json                   用户操作请求，可编辑 JSONC
  recovery.json                  无密钥的恢复警告摘要，status 一并展示
  recovery/<uuid>/               损坏配置/choices/release 的原始字节备份
  adapter.lock                   flock 串行化 CLI / 容器入口
  migration.json                 仅在迁移事务期间存在
  imports/                       原始全局配置逐字节备份
  generations/<uuid>/
    opencode.json                唯一全局 JSON 的实际内容，Web 可正常编辑
    state.json                   release / applied_release / 基线 / 个人覆盖账本
    release.json                 本容器启动选定的公共快照
    rules/<stable-id>.md
    skills/<name>/SKILL.md        在原生自动发现范围之外
    skills/<name>/scripts/...
```

配置更新采用上一份物化基线与当前文件的 diff：字段、对象、数组替换、删除均形成个人操作账本；新 release 应用账本后生成新配置。provider、MCP、agent prompt、command template 使用同一机制；比较的是未展开的原始 JSON，而非带环境变量/密钥展开的 debug 输出。

Rules 按稳定 ID 处理：删除 instructions 引用或文件表示禁用，编辑正文表示替换；未修改规则跟随公共版本。规则的个人替换在公共条目移除后继续作为个人内容保留。公共 follow 条目被移除时停止暴露，重新加入时继续跟随；禁用与个人替换跨移除/重新加入保留。

Skills 的原生个人目录始终保留。直接修改 generation 内公共 SKILL 或 supporting files，会将该完整树保存为个人替换；删除 SKILL 表示禁用。历史 UTF-8 字符串精确按 mode0644 写入；扩展对象精确写为 mode0644/0755，open 后显式 `fchmod`，因此入口 `umask 077` 不会降为0600/0700，setuid/setgid/sticky 和其他权限位不会保留。扫描个人修改时同样保留二进制和执行位。恢复 follow 后，旧 generation 中的个人内容仍保留供恢复。

## 企业模式与平台模型管理

`/etc/openchamber/policy.json` 启用企业模式，允许容器网络访问，并固定 OpenCode 二进制。OpenChamber 关闭新增供应商、API Key 和供应商 OAuth 入口；外部隧道、公共中继和云端语音等功能遵循上游企业模式约束。

Controller 在开通及通过平台启动、重启、重建实例时，将供应商定义和白名单写入 `credentials/instances/<id>/opencode.json`，将平台 API Key 单独写入同目录的 `credentials.json`。该目录由 root 管理，只读挂载到 `/etc/opencode`。启动时通过临时 loopback OpenCode 服务的原生 API 同步 `coding-fleet.<provider>` 凭据，关闭临时服务后启动 OpenChamber；插件固定供应商的认证命名空间，隔离旧个人认证。密钥不进入会通过配置 API 返回的 `opencode.json`。

策略先拒绝所有供应商，再允许平台配置的供应商；个人和项目策略不能解除系统级限制。没有平台供应商时没有可用模型。发布和凭据轮换不修改运行实例的快照，需通过平台重启实例。轮换先激活新凭据，再移除旧的平台凭据；中断后启动可重试。

`fleet-config credentials-status` 仅返回企业模式和供应商 ID，不返回密钥。个人旧认证文件保留，但平台不再向 `auth.json` 合并默认凭据。公共配置的旧格式 `provider.<id>.options.apiKey` 和 V2 格式 `providers.<id>.settings.apiKey` 均进行凭据脱敏；字面量由 Controller 迁入凭据存储，变量引用保留。

这套限制作用于平台托管的 OpenCode。开发机仍允许运行用户程序和访问网络，企业模式不构成任意用户程序的网络隔离。`provider.use` 限制供应商，不是按单个模型 ID 的授权机制。

## 事务、迁移与回滚

候选 generation 全部写入并 fsync，校验配置、release 与技能后，以一次 current symlink rename 发布配置、状态、rules 和 skills。既有应用尚未启动，因此常规写入不会与启动事务竞争。无效候选不会提交；启动恢复会使用有效基线创建新的候选再原子提交。CLI 使用操作系统 flock，容器中断不会遗留持锁 PID。

容器入口调用 `fleet-config start`：个人配置无效时从上一代 state.config 恢复；choices 无效时备份并恢复上一份已确认请求；公共发布无效时保留上一份发布快照。旧 generation 和未知 supporting files 均保留。恢复情况写入 `~/.config/coding-fleet/recovery.json`，仅含事件类型、时间、备份位置、applied_release 和固定提示，不包含原始配置或错误值。该文件供 Controller/Gateway 后续读取，`fleet-config status` 已直接展示。警告保留至用户修复后手动移除 recovery.json；备份仍保留。

首次接管一个既有 `config.json`、`opencode.json` 或 `opencode.jsonc` 时，解析 JSONC 并将其作为个人配置；原文件移至 imports，canonical 配置转为单一 JSON。注释留在逐字节原始备份中。检测到多个全局候选或 legacy `config` TOML 时停止，要求用户先合并成一个文件，避免 UI 和 OpenCode 选择不同文件。个人 skills、agents、commands、AGENTS.md、auth、未知文件均不删除。

迁移有持久 journal，恢复时根据 current 是否已提交判断恢复原文件还是完成 canonical 链接；也支持 Web 编辑器通过原子保存替换 canonical symlink。受管理目录拒绝 symlink 重定向，release 路径拒绝绝对路径、`..`、反斜杠、嵌套 SKILL、名称不一致和危险对象键。SKILL 使用 YAML 解析并禁止别名展开。

适配器不会自动清理 generations/imports，避免删除未知用户文件。它们计入用户 home 的磁盘配额；管理员可在备份后制定保留策略。文件系统应支持 Linux 本地 rename、fsync 和 flock。

维护操作应在 OpenChamber 停止后、挂载同一个 home 的一次性容器中执行：

```sh
fleet-config rollback   # current 原子切回 state.previous
fleet-config apply      # 按当前 releases 重新合成；常规运行由入口调用
```

回滚恢复的是上一份 generation 的实际文件，包括该代运行期间的用户编辑；下一次普通容器启动仍会采用 releases/current。需要固定公共回退版本时，同时由管理员调整发布指针。不要在正常服务中通过 apply 绕过“仅容器启动采用公共发布”的时机。

## 用户恢复跟随接口（Gateway 可直接链接此节）

在 OpenChamber 终端运行：

```sh
fleet-config choose config '["model"]' follow
fleet-config choose config '["model"]' set '"personal/model"'
fleet-config choose config '["command","example"]' remove
fleet-config choose rules team-review disabled
fleet-config choose rules team-review replace /home/openchamber/my-rule.md
fleet-config choose rules team-review follow
fleet-config choose skills review disabled
fleet-config choose skills review replace /home/openchamber/review-files.json
fleet-config choose skills review follow
fleet-config status
```

choose 在写入前校验完整候选配置，例如 `fleet-config choose config '["model"]' set '42'` 会退出 1 且不改写 choices。有效请求**下次容器启动生效**。`status` 是当前用户的完整本地状态，可能包含个人配置；Gateway 应读取单独的 recovery.json 安全摘要，不应将完整 status 作为跨用户公开接口。本实现没有单独 runtime HTTP API。

`~/.config/coding-fleet/choices.json` 的完整形状如下（初始空数组/对象也有效）：

```json
{
  "version": 1,
  "config": [
    { "path": ["model"], "mode": "follow", "request": "request-1" },
    { "path": ["agent", "custom", "prompt"], "mode": "set", "value": "My prompt", "request": "request-2" },
    { "path": ["command", "removed"], "mode": "remove", "request": "request-3" }
  ],
  "rules": {
    "team-review": { "mode": "disabled", "request": "request-4" },
    "style": { "mode": "replace", "body": "My style rules", "request": "request-5" }
  },
  "skills": {
    "review": { "mode": "follow", "request": "request-6" }
  }
}
```

- config.path 为非空字符串数组，指向对象字段；数组整体 set，不按索引 patch。相同 path 不可重复。
- config.mode 为 `follow` / `set` / `remove`；set 必须有 value。
- rules.mode 为 `follow` / `disabled` / `replace`；replace 必须有字符串 body。
- skills.mode 同 rules；replace 必须有 files 对象，形状为 release 的技能文件映射，包含合法 SKILL.md。二进制或可执行 supporting 文件使用 `{"base64":"...","mode":420|493}`；旧本地状态中的无 mode base64 对象按0644迁移。
- request 为可选请求标识，CLI 每次生成新 UUID。手动编辑时，修改条目内容或更换 request 表示新操作。已提交的请求在 state 中确认，避免旧 follow 请求覆盖之后的普通 Web 编辑。删除 choices 条目不会自动撤销账本；恢复公共值用 follow。
- 与当前公共值相等的显式 set 也会固定该值；follow 仅恢复指定字段，不清除个人同级字段。规则/skill 的 follow 同样允许用户之后重新编辑产生个人覆盖。

## 项目 skill 同名选择

`platform-plugin.js` 使用 V2 的 `setup(ctx)` 和 `ctx.skill.transform`。个人本地与远程技能由 OpenCode 原生发现；插件等待原生技能配置加载后注册 transform，同时按 ID 和名称判重，保留个人同名优先。公共技能路径指向当前 generation 内的真实 `SKILL.md`，支持相对引用 supporting files。

公共快照在容器启动时采用，修改公共选择后通过平台重启实例。个人来源的发现、缓存、刷新和错误处理遵循 OpenCode V2。原生个人来源之间的同名冲突仍由 OpenCode 处理。

## 验证

```sh
docker build --check .
docker run --rm --network bridge --cap-drop ALL --security-opt no-new-privileges \
  --entrypoint npm --workdir /opt/coding-fleet coding-fleet-runtime:1.0 test
bash test-image.sh
bash test-framing.sh
```

纯适配器测试可用 `--network none --entrypoint node ... --test tests/adapter.test.mjs`。真实 OpenCode 首次初始化会检查/安装自身插件依赖，CLI 与服务 smoke 允许网络；model 为假值，MCP 为 disabled 的 loopback fixture，测试不调用模型。`test-image.sh` 创建唯一命名的两个卷和容器，无宿主端口发布，EXIT trap 仅清理自身资源。
