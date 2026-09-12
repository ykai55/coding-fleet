# Coding Fleet

面向内部团队的单机 Docker Coding Agent 平台。每个用户拥有独立、长期保留的 **OpenChamber + OpenCode 开发机**，通过浏览器登录使用。

## 功能

- 中文账号登录与管理页：创建账号、重置密码、禁用账号。
- 每用户一个实例：创建、启动、停止、重启、重建；个人 home 保留。
- CPU、内存、PID 硬限制；生产 XFS project quota 磁盘硬配额；资源状态展示。
- 管理员设置实例环境变量、基础镜像，发布公共模型、MCP、SKILL、规则和提示词。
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

- `ADMIN_PASSWORD`：首次管理员密码，至少 12 字符。
- `CONTROLLER_TOKEN`：使用生成的随机值。
- 保留默认 `PLATFORM_ORIGIN=http://localhost:8080`。

`.env` 不应提交。管理员账号只在首次创建数据库时引导；之后改变 `.env` 中的管理员密码不会重置已存在账号，应使用管理页重置功能。

### 2. 构建并启动

```bash
docker build -t coding-fleet-runtime:1.0 runtime
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait
```

第一次构建需要下载固定源码及依赖，Web 构建建议至少提供 4 GiB 可用内存。运行时镜像约 2.22 GB，镜像大小随架构和后续环境扩展变化。

打开 **http://localhost:8080**。管理员在 `/_platform/` 创建账号，选中账号保存配额，点击启动。所有用户均访问同一个地址，登录后根路径 `/` 展示当前账号自己的 OpenChamber；HTTP、SSE、WebSocket 都由网关按该账号转发。

**开发模式明确不执行磁盘硬配额**，界面显示该状态；CPU、内存和 PID 限制仍生效。此模式用于本地体验和验收。默认只绑定宿主机 `127.0.0.1`。

统一账号密码表单位于 `http://localhost:8080/_platform/login`。登录后在 `http://localhost:8080/` 使用自己的运行中实例；未配置或已停止时显示管理提示。管理入口为 `http://localhost:8080/_platform/`。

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

1. 创建用户名/密码，可选择是否为管理员。
2. 选择账号，设置 CPU、内存 MiB、磁盘 GiB。
3. 如需设置模型密钥等，勾选“替换环境变量”，输入 JSON。
4. 保存配置并启动。修改 CPU/内存和 XFS 额度会更新对应限制；环境变量变更通过**重建**采用。

配额修改默认保留已有环境变量；勾选替换后输入 `{}` 表示明确清空。已有秘密不回显。禁用账号会撤销平台会话并停止实例，数据保留；停止失败会明确提示，可重试禁用。

### 默认模型与公共能力

[example-release.json](example-release.json) 是公共版本示例。在管理页“公共配置”中发布 JSON，然后激活该版本：

- 每个版本 ID 唯一，发布后不可覆盖。
- 激活仅更改当前版本指针，不重启运行中的用户实例。
- 实例下次启动时采用新版本，界面展示实际已采用版本。
- `config` 使用 OpenCode schema，可包含 `model`、`provider`、`mcp`、`agent`、`command`。
- `rules` 是稳定 ID 到提示词正文的映射。
- `skills` 是技能名称到相对文件路径/内容的映射，需包含合法 `SKILL.md`。

示例中的 `team/default` 是占位值，需替换为真实 Provider/model 配置。将 `TEAM_MODEL_URL` 和 `TEAM_MODEL_KEY` 配入相应实例的环境变量后重建。用户仍可在 OpenChamber 中添加个人 Provider/MCP。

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

- OpenChamber 中管理代码、会话、终端、个人模型与 MCP。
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
- 每个用户的 home；开发模式是 `coding-home-<id>` 命名卷，生产是 `${DATA_ROOT}/users/<id>/home`。
- 生产 XFS project ID/额度配置与部署环境配置。

采用停机一致性备份：先停止用户实例，再停止网关和控制器，然后备份目录/卷。恢复时保持 owner ID、用户 ID、账号数据库和个人数据对应关系；验证后再启动。不要只复制活跃 SQLite 主文件而忽略 WAL。

**`docker compose down` 只停止控制面，不会自动停止 Controller 动态创建的用户容器。** 计划停机应先通过管理页停止用户实例；不要使用 `down -v` 删除需要保留的控制面数据。平台没有自动删除个人数据的接口。

## 验证与当前边界

已完成真实 Chromium、Compose、Controller、OpenChamber 的集成验收：**22 项功能检查、1 项阶段标记、2 项清理检查全部通过**。包含同址反向代理、两个真实账号/实例的隔离、退出、真实终端 WebSocket、SSE、session/个人模型配置写入与跨重建持久化、公共版本时机、环境变量保留、网关重建恢复。

```bash
# 先构建三个产品镜像；此命令启动独立、可清理的测试部署
bash tests/run.sh
```

该套件使用固定假凭据，不调用模型。测试结束清理自身实例、网络、卷；日志和截图保存在 `tests/test-results/`。完整结果见 [INTEGRATION.md](INTEGRATION.md)。各模块另有容器化单元/协议测试，命令见对应 README。

仍需目标环境验证：Linux XFS 硬磁盘额度、生产 HTTPS/DNS、目标 CPU 架构、真实 Provider/MCP 和项目负载。当前未实现自动备份调度、账号重新启用、容器内 Docker、多人共享同一开发机。系统按单 Gateway、单 Controller 进程部署。

## 目录

```text
gateway/          账号、管理 UI、HTTP/SSE/WS 代理
controller/       Docker 生命周期、资源、XFS 配额、公共发布
runtime/          基础镜像、配置启动适配器、技能选择插件
tests/            真实浏览器端到端验收
compose.yaml      控制面公共部署
compose.dev.yaml  命名卷开发模式
compose.xfs.yaml  Linux XFS 生产模式
```
