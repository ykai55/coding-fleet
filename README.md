# Coding Fleet

面向内部团队的单机 Docker Coding Agent 平台。每个用户拥有独立、长期保留的 **OpenChamber + OpenCode 开发机**，通过浏览器登录使用。

## 功能

- React + MUI 中文管理后台：响应式导航、账号搜索、实例详情、配额/环境变量弹窗、明确的加载和错误状态。
- 每用户一个实例：创建、启动、停止、重启、重建；个人 home 保留。
- CPU、内存、PID 硬限制；生产 XFS project quota 磁盘硬配额；资源状态展示。
- 结构化配置模型、MCP、公共指令与 Agent/Command 提示词，统一草稿、差异预览和版本发布。
- SKILL 支持目录/ZIP 导入、文件树、文本编辑、二进制保留和可执行权限设置。
- OpenChamber 2.5.0 / OpenCode 2.0.32，启用企业模式；模型供应商和 API Key 由平台统一管理，系统级白名单限制可用供应商，平台密钥进入独立命名空间的原生 V2 凭据存储。
- 公共配置在**下次容器启动**时采用；用户覆盖、删除、禁用和替换选择跨更新保留。
- 用户同名 SKILL 优先，包括项目目录和远程技能来源；用户可添加自己的模型与 MCP。
- 统一地址登录并使用开发机；网关按当前账号选择后端反向代理，浏览器始终使用同一个公开域名。
- HTTP/SSE/WebSocket 代理，终端可用；退出/禁用/密码重置撤销平台会话。
- 配置损坏时备份原内容、恢复可用配置，保留浏览器内修复路径。

当前运行时固定 **OpenChamber 1.23.0**（提交 `111c4bf9…`）及 **OpenCode 1.18.30**。用户容器以普通用户运行，无 sudo、无 Docker daemon。

## 架构

```text
浏览器 ── HTTPS 入口 ── Gateway（8080）
                           ├── SQLite：账号、密码摘要、可撤销会话
                           ├── Controller（8090，仅内部 API）
                           │     └── Docker：实例、网络、资源与配额
                           └── 用户实例：OpenChamber → OpenCode
                                   ├── /opt：基础程序与工具
                                   └── /home/openchamber：持久个人数据
```

Gateway 不挂载 Docker socket。Controller 单独管理宿主机 Docker。每个实例有独立网络和随机后端密码；平台代理使用该密码，浏览器不接触它。平台只暴露一个 origin，登录使用 host-only cookie，应用请求依据当前会话的账号选择实例。

## 快速启动：本地开发模式

需要 Docker Engine / Docker Desktop 和 Compose v2。所有命令在本目录执行，宿主机不需要安装 Python、Node 或 Bun。

### 1. 设置账号与内部密钥

```bash
cp .env.example .env
openssl rand -hex 32
```

编辑 `.env`：

- `ADMIN_PASSWORD`：首次管理员密码，至少 8 字符。
- `CONTROLLER_TOKEN`：使用生成的随机值。
- 保留默认 `PLATFORM_ORIGIN=http://localhost:8080`。

`.env` 不应提交。管理员账号只在首次创建数据库时引导；之后改变 `.env` 中的管理员密码不会重置已存在账号，应使用管理页重置功能。

### 2. 构建并启动

```bash
docker build -t coding-fleet-runtime:1.0 runtime
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait
```

第一次构建需要下载固定源码及依赖，Web 构建建议至少提供 4 GiB 可用内存。运行时镜像约 2.22 GB，镜像大小随架构和后续环境扩展变化。

打开 **http://localhost:8080**。管理员在 `/fleet/` 创建账号，选中账号保存配额，点击启动。所有用户均访问同一个地址，登录后根路径 `/` 展示当前账号自己的 OpenChamber；HTTP、SSE、WebSocket 都由网关按该账号转发。

**开发模式明确不执行磁盘硬配额**，界面显示该状态；CPU、内存和 PID 限制仍生效。此模式用于本地体验和验收。默认只绑定宿主机 `127.0.0.1`。

统一账号密码表单位于 `http://localhost:8080/fleet/login`。登录后在 `http://localhost:8080/` 使用自己的运行中实例；未配置或已停止时显示管理提示。管理入口为 `http://localhost:8080/fleet/`。

同一个浏览器会话使用一个账号；需要同时使用不同账号时，使用不同浏览器配置或独立隐私窗口。登录、退出和检测到账号变化时清理应用浏览器缓存与存储，应用 cookie 按账号隔离。退出撤销本次登录及其活跃连接，不影响同账号其他设备的独立登录。

## Linux 生产部署：XFS 硬配额

### 1. 主机条件

- 已有 Docker/Compose，运行时支持目标 CPU 架构；本轮实测为 Linux ARM64。
- 为 `${DATA_ROOT}` 准备 XFS，启用 project quota 的 **accounting 和 enforcement**。
- 为平台独占保留 project ID 范围，默认 `10000–999999`。
- 找到实际 XFS 块设备和挂载路径；平台不会格式化、挂载或自动更改主机配额开关。

以下只读命令帮助确认环境，路径替换为实际数据目录：

```bash
docker info
findmnt -T /srv/coding-fleet -o TARGET,SOURCE,FSTYPE,OPTIONS
sudo xfs_quota -x -c 'state -p' /srv/coding-fleet
```

### 2. 设置生产配置

在 `.env` 中设置实际值，例如域名布局：

```dotenv
PLATFORM_ORIGIN=https://coding.example.com
DATA_ROOT=/srv/coding-fleet
# XFS_DEVICE 填上一步确认的真实设备路径
```

将 `coding.example.com` 指向入口，所有用户使用这个域名。已有 Nginx/Caddy 等 HTTPS 入口需保留原始 Host，支持 WebSocket、关闭 SSE 缓冲，并设置合理长连接超时。平台根据 `PLATFORM_ORIGIN` 生成 Secure cookie；不要把外部 HTTPS 配置成 HTTP origin。

示例 Nginx server 内部代理配置，TLS 证书及域名按环境配置：

```nginx
# map 位于 http 块
map $http_upgrade $connection_upgrade {
    default upgrade;
    '' close;
}

# 放在处理平台域名的 HTTPS server 块中
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
    proxy_buffering off;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
    client_max_body_size 64m;
}
```

如果入口也是容器，请使用明确的私有网络上游地址，不在入口容器里把 `127.0.0.1` 当作宿主机。

### 3. 启动

```bash
docker build -t coding-fleet-runtime:1.0 runtime
docker compose -f compose.yaml -f compose.xfs.yaml up -d --build --wait
```

生产覆盖文件使用同绝对路径 bind 数据目录，并仅为 Controller 增加 XFS 操作所需能力和指定块设备。设备映射/权限与主机相关，详细条件见 [Controller 部署说明](controller/README.md#生产xfs-硬配额)。配额预检失败时，开通实例会被拒绝，不会自动切成开发模式。健康检查只表示服务进程可用，不代表 XFS 预检通过。

**目标服务器的 XFS EDQUOT、设备映射和 TLS 仍需现场验收**。本地 Docker Desktop 的成功结果不替代目标主机验证。

## 管理员使用

### 账号与资源

打开 `/fleet/`，左侧导航进入“账号与实例”：

1. 点击“创建账号”，填写用户名和至少 8 字符的初始密码，可授予管理员权限。
2. 在账号列表中打开详情，查看状态及资源，设置 CPU、内存 MiB、磁盘 GiB。
3. 普通环境变量在账号详情中管理，默认保留已有值；只有明确选择替换才提交完整 JSON。
4. 保存后启动。修改 CPU/内存和 XFS 额度会更新对应限制；环境变量变更通过**重建**采用。

配额修改默认保留已有环境变量；勾选替换后输入 `{}` 表示明确清空。已有秘密不回显。禁用账号会撤销平台会话并停止实例，数据保留；停止失败会明确提示，可重试禁用。

### 默认模型与公共能力

后台按任务拆分页面：

| 页面 | 用途 |
|---|---|
| 模型配置 | Provider ID、引擎、接口地址、模型列表、默认模型；高级选项可展开编辑 |
| 模型认证 | 平台 API Key 管理；共享 Codex 设备码授权、账号选择、状态与模型目录 |
| MCP | 本地命令或远程 URL、启用状态、环境/请求头、OAuth 自动/禁用/配置三态 |
| 公共指令 | 以稳定 ID 管理追加的团队规则 |
| Agent 提示词 | Agent 基础 `prompt`、模式及模型；Command 原生 `template` |
| SKILL | 导入技能目录/ZIP、查看文件树、编辑正文和脚本、设置执行位 |
| 版本发布 | 差异预览、高级 JSON 导入导出、发布新版本、载入历史版本及激活 |

模型、MCP、指令、提示词和技能共同编辑一份草稿。页面内“保存到草稿”先更新本地编辑状态，顶部“保存草稿”才写入服务器。页面切换保留草稿；刷新/离开有未保存提示。并发保存使用 revision 校验，冲突不会覆盖其他管理员的草稿。

在“版本发布”中检查差异，填写唯一版本 ID，发布并按需激活。发布绑定服务器草稿 revision，避免把过期内容误发布。激活只修改公共版本指针，开发机下次容器启动才采用，个人覆盖继续保留。

[example-release.json](example-release.json) 可用于高级导入。示例中的 `team/default` 和接口 URL 均需替换为真实值；平台凭据在“模型认证”页以相同 Provider ID（如 `team`）保存。

### 模型认证

平台 API Key 单独保存在凭据目录，不进入公共发布包。界面只返回配置状态与更新时间，不能读取旧 Key。新增、替换和删除在通过平台重启开发机后应用；平台托管模型使用独立认证命名空间。

管理员在模型配置页维护供应商，在模型认证页写入 API Key，然后通过平台重启开发机。OpenChamber 企业模式关闭个人供应商、API Key 和 OAuth 接入入口；系统 `provider.use` 策略阻止个人或项目启用未批准的供应商。旧个人认证保留，但平台托管模型使用 `coding-fleet.<provider>` 命名空间的原生 V2 凭据。该机制管理托管 OpenCode，不限制用户自行运行的任意网络程序。详细行为见 [Runtime 企业模式](runtime/README.md#企业模式与平台模型管理)。

共享 Codex 使用模型认证页的“连接 Codex”：管理员通过 OpenAI 设备码授权，平台集中保存并刷新 OAuth 凭据，通过独立 CodexBroker 转发 Responses 请求。授权完成并同步模型目录后，重启需要使用它的开发机，选择“平台 Codex”。管理员可指定当前共享账号；新会话采用该账号，已有会话保持原绑定。开发机只持有平台代理凭证。使用、备份及账号切换规则见 [共享 Codex](codex-broker/README.md)。

旧公共版本中的字面 `provider.options.apiKey` 在载入时迁移到独立凭据管理，原始不可变文件保留，公共读回不显示密钥；已有独立凭据不被覆盖。`{env:...}` 和 `{file:...}` 引用继续支持。

### 目录型 SKILL

选择“导入目录”或“导入 ZIP”，导入结果进入草稿，不自动发布。技能名由根 `SKILL.md` 的 frontmatter.name 决定；允许一层包装目录及嵌套 scripts/references/assets。文件树支持文本编辑、二进制预览信息、重命名和删除，重命名不会覆盖已有文件。

ZIP 安全保留脚本执行位；浏览器目录上传不能读取源 Unix 权限，可在文件详情手动切换为可执行（0755）。普通文件为0644，二进制字节原样保留。

导入限制：ZIP压缩包最多16 MiB，单技能解码后最多16 MiB、512个文件，单文件最多4 MiB；公共版本JSON最多32 MiB，全部技能解码后最多24 MiB。相对Unicode路径会规范化，拒绝穿越、符号链接、特殊设备和重复冲突。

### 基础命令和文件系统

通过管理员维护的基础镜像提供系统工具、目录和默认环境。例如：

```dockerfile
FROM coding-fleet-runtime:1.0
USER root
RUN apt-get update && apt-get install -y --no-install-recommends make gcc \
    && rm -rf /var/lib/apt/lists/*
COPY team-tools/ /opt/team-tools/
ENV PATH="/opt/team-tools:${PATH}"
USER 1000:1000
```

构建为新标签后更新 `.env` 的 `INSTANCE_IMAGE`，重建 Controller 以加载设置，再由管理页逐个重建用户实例。程序、系统命令放 `/opt` 或镜像系统目录；个人文件放 home。不要把要持续升级的程序装进持久 home。

## 用户使用

- 首次启动会在 `~/src/lllw` 克隆代码仓库并加入 OpenChamber 项目列表；初始克隆使用只读 deploy key，之后 origin 为 HTTPS。push 默认在会话中私密提供 Gitea token，由 `fleet-gitea-token` 写入本地凭据，不需要生成 SSH key。
- OpenChamber 中管理代码、会话、终端、个人模型与 MCP。
- 页面右下角固定显示“管理后台”和“退出登录”，可直接返回后台或退出当前登录。
- 用户态工具可安装到 home；系统依赖由管理员镜像提供。
- 项目/个人 SKILL 与公共 SKILL 同名时，公共候选被排除，个人定义生效。
- 新增或改名项目技能后，用 OpenChamber 的 Apply & Restart 重新发现；这不会采用管理员尚未在容器启动时应用的新公共版本。

公共规则/技能的精确控制可在 Web 终端使用：

```bash
fleet-config choose rules team-workflow disabled
fleet-config choose rules team-workflow follow
fleet-config choose skills team-review disabled
fleet-config choose config '["model"]' follow
fleet-config status
```

`choose` 保存选择，下次容器启动应用。规则/技能完整替换、个人字段显式固定和恢复方式见 [Runtime 配置说明](runtime/README.md)。公共技能不保证出现在 OpenChamber 原生全局文件列表中；个人技能继续使用其原生编辑界面。

配置损坏时原字节保存在恢复备份中，服务使用有效基线启动。`fleet-config status` 显示恢复摘要；按 [Runtime 恢复说明](runtime/README.md) 修复后重启。

## 生命周期与备份

| 操作 | 结果 |
|---|---|
| 停止 / 启动 | 保留 home，启动时采用当前公共版本 |
| 重启 | 同一个容器 stop/start，不更新镜像和容器环境变量 |
| 重建 | 采用当前镜像及已保存的环境变量，保留 home |
| 网关重建 | 登录数据库保留，Controller 自动恢复网关的实例网络连接 |
| Docker 主机重启 | 实例采用 unless-stopped；手动停止的实例保持停止 |

Controller 保留实例状态和 owner ID；Gateway SQLite 保留账号及其实例映射。备份必须同时覆盖：

- Gateway `/data` 卷（SQLite 及其 WAL 状态）。
- Controller 数据目录中的 `controller/` 状态、公共 `releases/`。
- 平台 `credentials/` 目录；开发模式为 `coding-fleet-credentials` 命名卷，包含共享凭据及迁移状态。
- 每个用户的 home；开发模式是 `coding-home-<id>` 命名卷，生产是 `${DATA_ROOT}/users/<id>/home`。
- 生产 XFS project ID/额度配置与部署环境配置。

采用停机一致性备份：先停止用户实例，再停止网关和控制器，然后备份目录/卷。恢复时保持 owner ID、用户 ID、账号数据库和个人数据对应关系；验证后再启动。不要只复制活跃 SQLite 主文件而忽略 WAL。

**`docker compose down` 只停止控制面，不会自动停止 Controller 动态创建的用户容器。** 计划停机应先通过管理页停止用户实例；不要使用 `down -v` 删除需要保留的控制面数据。平台没有自动删除个人数据的接口。

## 验证与当前边界

React/MUI 后台及同址开发机已完成真实 Chromium 验收，**23 项验收/恢复/清理记录全部通过**。覆盖 8 字符密码边界、结构化表单、草稿冲突、目录/ZIP导入、二进制与执行位、原生凭据和轮换、移动端、固定管理/退出工具条、真实终端/SSE、会话与个人配置持久化、双用户隔离和网关恢复。

```bash
# 先构建三个产品镜像；此命令启动独立、可清理的测试部署
bash tests/run.sh
```

该套件使用固定假凭据，不调用模型。测试结束清理自身实例、网络、卷；日志和截图保存在 `tests/test-results/`。完整结果见 [INTEGRATION.md](INTEGRATION.md)。各模块另有容器化单元/协议测试，命令见对应 README。

仍需目标环境验证：Linux XFS 硬磁盘额度、生产 HTTPS/DNS、目标 CPU 架构、真实 Provider/MCP 和项目负载。当前未实现自动备份调度、账号重新启用、容器内 Docker、多人共享同一开发机。系统按单 Gateway、单 Controller 进程部署。

## 目录

```text
gateway/          账号、管理 UI、HTTP/SSE/WS 代理
frontend/         React + TypeScript + MUI 管理后台
controller/       Docker 生命周期、资源、XFS 配额、公共发布
runtime/          基础镜像、配置启动适配器、技能选择插件
tests/            真实浏览器端到端验收
compose.yaml      控制面公共部署
compose.dev.yaml  命名卷开发模式
compose.xfs.yaml  Linux XFS 生产模式
```

### 从旧后台升级

构建 runtime 后，用原有 Compose 文件组合执行 `up -d --build --wait` 更新控制面。Gateway Dockerfile 的构建上下文为仓库根目录，Compose 已配置好；独立构建命令是 `docker build -f gateway/Dockerfile --target production -t coding-fleet-gateway:1.0 .`。

已有开发机需要重建一次，才能采用新增的 `/platform/credentials` 只读挂载和运行时认证合并逻辑。之后公共配置/凭据更新仍按“下次启动应用”处理。账号数据库、Controller状态和个人home应保留。
