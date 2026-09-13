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

默认 `BASE_IMAGE=production-base` 是 Dockerfile 内部阶段，不是外部私有镜像。生产路径在 Docker build 中获取 OpenChamber 固定提交，使用其 `bun.lock`、frozen install、patch-package 和正式 Web 构建；Vite 关闭 `reportCompressedSize`，使用 Node 22 的 2048 MiB 堆上限。Web 编译与运行层 apt 安装串行，适合 3.9 GiB 构建环境。生产默认路径已完整构建并运行测试；集成 tag 来自该路径。

固定输入见 `DEPENDENCIES.md`。Debian 软件仓库使用 2026-09-01 snapshot。可重建的输入不等于承诺跨架构/工具链的逐字节镜像 ID 相等。

OpenChamber Web 默认使用简体中文。`vite.config.ts` 在页面入口注入原生 `__OPENCHAMBER_HOST_LANGUAGE__ = "zh-CN"`，浏览器中已保存的个人语言选择优先。调整此默认值需要重新构建 Web；复用 `BASE_IMAGE` 时，该镜像应包含对应的 Web 构建。

运行层安装时对固定 OpenChamber 的 `replayParsedBody()` 应用单行 HTTP framing 补丁：回放序列化 body 前移除 Transfer-Encoding，再设置 Content-Length。默认生产和缓存 BASE_IMAGE 路径都进行严格源码 hash 校验；漂移会使构建失败。精确 diff、来源与认证 chunked/keep-alive/SSE 回归见 [FRAMING-PATCH.md](FRAMING-PATCH.md)。

Controller 应提供：

- 整个 `/home/openchamber` 持久挂载，已有 bind home 由宿主准备为 UID/GID `1000:1000`。
- releases 只读挂载 `/platform/releases`。
- credentials defaults 只读挂载 `/platform/credentials`；旧容器缺少该挂载时入口保持个人 auth 不变并正常启动。
- 必填随机 `OPENCHAMBER_UI_PASSWORD`；缺少密码时入口退出。
- Docker `--init`、只读根文件系统、可写 `/tmp` 和 `/run`、CPU/内存/PID 限额。可参考 `test-image.sh` 的实际参数。
- 标准 HOME/XDG 路径。入口取消 `OPENCODE_CONFIG_DIR`；拒绝自定义 `OPENCODE_CONFIG`、入口 `OPENCODE_CONFIG_CONTENT`、`XDG_CONFIG_HOME`。OpenChamber 之后给托管进程注入自己的插件内容正常工作。

程序/工具在 root 所有的 `/opt` 和系统目录，普通用户无法更新应用本体。入口执行一次适配器，然后 `exec ... serve --foreground`。托管 OpenCode 子进程恢复不会调用适配器。HEALTHCHECK 同时检查 `isOpenCodeReady` 和 `openCodeRunning`。正常 foreground SIGTERM 退出实测为 143。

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

## 平台 API 凭据与个人登录

入口在每次容器启动读取 `/platform/credentials/defaults.json`，将平台共享 API key 合并到 OpenCode 原生 `~/.local/share/opencode/auth.json`。首次已有的个人 API/OAuth 项始终优先；平台只轮换或删除哈希仍匹配的 platform-owned 项。用户编辑或删除平台项会形成 secret-free personal/opt-out 记录，后续轮换不会覆盖。auth 与所有权状态通过 journal、逐字节临时备份和原子 rename 更新，中断时先回滚；备份仅在事务期间存在。

共享层只支持普通 provider API key，不分发 OAuth refresh/access token。每位用户应在自己的实例中使用 `opencode auth login` 完成个人 OAuth 或 API 登录；这些凭据只保存在该用户 home。`fleet-config credentials-status` 仅显示 revision、provider 所有权状态和 SHA-256 ownership hash，不显示 key。无挂载、无 defaults 或无效 defaults 时保持个人 auth 不变；无效个人 auth 也原样保留并给出不含内容的警告。

兼容历史 release：运行时只检查 `config.provider.<id>.options.apiKey`。literal 值在配置物化前移除，避免进入 generation 的 `release.json`、`opencode.json` 或 `state.json`；Controller 已将它迁移为平台 default。`{env:NAME}` 和 `{file:path}` 仍由 OpenCode 原生解析并保留。其他位置名为 `apiKey` 的普通配置字段不受此迁移影响。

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

固定 OpenCode `v1.18.30` 的 `InstanceBootstrap.run` 先等待 `config.get()` 和 `plugin.init()`；插件 config hook 可原地修改本项目 cfg，然后 `Skill` 才执行 discovery。`skills-plugin.mjs` 使用该时序，扫描个人 HOME、项目祖先 `.opencode` / `.agents` / `.claude` 以及 `skills.paths`，按 frontmatter.name 排除公共同名项，再只添加剩余公共 skill 的独立目录。

真实 `debug skill` 已验证不同目录名的同名 frontmatter、三种项目目录、显式 paths、全局个人目录。真实 OpenChamber 托管服务的两个项目也通过 HTTP `/api/skill?directory=...` 验证，包含 OpenChamber 自己的插件注入。无需修改 OpenCode 二进制。

边界：

- `skills.urls` 使用固定版本官方 discovery 协议预取：GET `<base>/index.json`，格式为 `{"skills":[{"name":"review","files":["SKILL.md","scripts/check.py"],"version":"1"}]}`；文件来自 `<base>/<name>/<file>`。插件先物化远程个人内容，按真实 frontmatter.name 过滤公共候选，再将 cfg.skills.urls 清空并将缓存目录加入 paths，避免原生 discovery 再次下载。不同名公共项正常保留。
- 缓存位于 `~/.cache/coding-fleet/remote-skills/<source-sha256>/<name>/<version-sha256>`，按来源隔离。相同版本/无版本的已有文件复用；新版本全部文件下载成功才更新 current。新版本失败时使用上一份完整缓存；index 获取失败则跳过该来源，与上游 graceful discovery 一致。单请求 5 秒、单项目远程预取总计 20 秒；最多 16 来源、每索引 128 skills、每 skill 128 文件，索引 1 MiB、单文件 2 MiB。仅 HTTP(S)，不注入任何私有凭据。
- 个人 malformed SKILL、悬空 symlink 或不可读条目逐项跳过，文件保留；每项目最多打印 10 条不含原文/URL 的诊断。公共管理员 release 的路径与 frontmatter 仍严格校验。
- 原生个人来源之间的同名冲突仍由 OpenCode 处理；本机制保证公共候选不会与已扫描的个人同名项竞争。
- 项目实例初始化后新增/改名 skill，需执行 OpenChamber Apply & Restart 使原生实例重新发现。公共版本仍来自 current generation，不会读取管理员的新 release。
- 公共 skills 位于原生自动扫描目录之外，Web 原生全局 skill 文件列表不保证列出它们；用户可通过以上 CLI 或生成文件路径替换/禁用。个人原生 skills 仍可使用 Web 编辑。

## 验证

```sh
docker build --check .
docker run --rm --network bridge --cap-drop ALL --security-opt no-new-privileges \
  --entrypoint npm --workdir /opt/coding-fleet coding-fleet-runtime:1.0 test
bash test-image.sh
bash test-framing.sh
```

纯适配器测试可用 `--network none --entrypoint node ... --test tests/adapter.test.mjs`。真实 OpenCode 首次初始化会检查/安装自身插件依赖，CLI 与服务 smoke 允许网络；model 为假值，MCP 为 disabled 的 loopback fixture，测试不调用模型。`test-image.sh` 创建唯一命名的两个卷和容器，无宿主端口发布，EXIT trap 仅清理自身资源。
