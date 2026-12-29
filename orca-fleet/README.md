# Orca Fleet

面向内部团队的 Orca 多用户平台。**Orca 本体保持不变**，直接使用官方 Linux 包作为每个用户的独立 runtime；平台在前面加一层账号、实例、资源配额、Web 入口和配对管理。

和仓库根目录的 Coding Fleet 并存：Coding Fleet 面向 OpenChamber/OpenCode，Orca Fleet 面向 Orca。现有 Coding Fleet 的代码和配置不受影响。

## 功能

- 平台账号登录、管理员/普通用户角色、密码重置、禁用账号、会话撤销；
- 每个用户一个独立 Docker 容器运行官方 Orca（支持 x64 / arm64），个人 `/home/orca` 持久化；
- CPU、内存、PID 限制（Docker 控制）；`disk_gb` 目前只作为展示/预留字段，开发模式下不强制执行磁盘硬配额；
- 每个用户一个专属服务器地址：`<username>.<PLATFORM_DOMAIN>`；
- 浏览器 Web 工作台：登录平台后自动进入自己的 Orca Web 客户端；
- 桌面客户端：用户自行下载官方 Orca 客户端，在 Settings → Remote Orca Servers → Add server 粘贴配对码，连接到自己的服务器；
- 手机端配对：管理台可按用户生成 Orca Mobile 配对二维码和 `orca://pair?...` 链接（走 Orca 官方 `pair --mobile`，二维码由后端生成 SVG，不依赖外部二维码服务）；
- 默认使用 Chat UI：新用户 profile 默认 `agents.openAs = "chat"`（settings 存于 profile-state.db，runtime 镜像内置默认模板；用户仍可在 Settings 里切回 Terminal）；
- 管理后台（React + MUI）：账号管理、实例开通、启停/重启/重建、CPU/内存/磁盘配额、环境变量、配对码、资源状态；
- Runtime 默认预装 OpenCode、Antigravity CLI（`agy`）、Node.js、Git、Python、常见命令行工具；没有 sudo，没有嵌套 Docker；
- Orca、OpenCode、Antigravity 版本在 `orca-fleet/runtime/Dockerfile` 中固定，可通过 build args 升级。

## 架构

```text
浏览器 / 官方 Orca 桌面客户端
        │  HTTPS / WSS
        ▼
Gateway (8080)  ── /fleet/* 管理后台、登录、API
        │           └─ <username>.<domain>/* 按子域名代理到该用户的 Orca
        │
        ├── SQLite：用户、密码摘要、会话、CSRF
        └── Controller (8090，仅内部 Bearer API)
                └── Docker：每用户一个 Orca 容器、独立网络、持久 home volume
                        ├── Orca runtime :6778（官方或官方 orcad 服务）
                        ├── 内部 pair service :6791（X-Orca-Pair-Token 保护）
                        └── 用户 /home/orca（持久卷）
```

关键约定：

- **Orca 不修改**：runtime 只是把官方 `orca-ide` Linux 包放进容器，并通过内部的 `orca-pair-service` 复用和之前相同的配对流程（网关带 `X-Orca-Pair-Token` 请求 `/pair`，拿到 `302` 配对跳转）。
- **同用户子域名隔离**：每个用户的浏览器存储（localStorage / IndexedDB / Cookie）天然按 `<username>.<domain>` 隔离，不会出现 A 用户浏览器凭证串到 B 用户的问题；桌面客户端也直接连接自己的服务器域名。
- **Gateway 不挂 Docker socket**；只有 Controller 管理 Docker，并核对 `io.orca-fleet.*` labels 归属。
- **平台登录 vs Orca 配对**：平台账号密码用于管理后台、获取配对码和 Web 入口；桌面客户端 WebSocket 连接由 Orca 自己的设备 token 鉴权（与原生 Orca 远程服务器一致）。未登录的 WebSocket 只放行到对应用户 runtime，由 Orca runtime 校验配对设备 token；HTTP 页面仍要求平台会话。
- **持久化**：`gateway-data` 保存账号/会话；`controller-data` 保存实例状态；每个用户一个命名卷 `orca-home-<id>` 保存代码、Orca 数据、agent 登录和个人配置。备份要同时覆盖三者。

## 快速启动（本地开发）

要求 Docker Engine/OrbStack/Compose v2，至少约 8 GiB 可用磁盘和 4 GiB 内存。

```bash
# 在仓库根目录执行
docker build -t orca-fleet-runtime:1.4.322 orca-fleet/runtime

cp orca-fleet/.env.example orca-fleet/.env
# 编辑 orca-fleet/.env：修改 ADMIN_PASSWORD、CONTROLLER_TOKEN（openssl rand -hex 32）

docker compose -f orca-fleet/compose.yaml --env-file orca-fleet/.env up -d --build --wait
```

- 管理后台：<http://localhost:8080/fleet/>，使用 `.env` 里的管理员账号登录。
- 新建账号后，在“账号与实例”里选择账号，确认配额并保存实例配置，然后启动实例。
- 用户服务器地址：`http://<username>.localhost:8080`（macOS/现代系统一般会把 `*.localhost` 解析到 127.0.0.1）。
- 本地开发时每个用户直接打开 `http://<username>.localhost:8080/fleet/login` 登录；管理员在 `http://localhost:8080/fleet/` 登录。
- 用户登录后首页有“打开 Web 工作台”和“获取配对码”。配对码可粘贴到官方 Orca 客户端，或直接打开 Web 客户端链接。

## 生产部署

1. 准备一个 Linux 主机/WSL/Linux 虚拟机（推荐 x64 或 arm64 Linux），准备 Docker 和持久磁盘；把 `.env` 的 `PLATFORM_ORIGIN` 改成公网域名，例如 `https://orca.example.com`。
2. 在域名 DNS 配置 `*.example.com` 通配解析到网关入口；入口反向代理（Nginx/Caddy/Traefik）终止 TLS，把 `example.com` 和任意 `*.example.com` 转发到 Gateway 的 `8080`，并支持 WebSocket Upgrade、长连接和不缓冲请求体。
3. 设置 `SESSION_COOKIE_DOMAIN=.example.com`，这样在平台主域登录一次即可跨子域打开自己的工作台；`PLATFORM_ORIGIN` 本身不要带末尾 `/`。
4. 生产环境需要 `BIND_ADDRESS` 根据入口配置（默认 `127.0.0.1`，由本机反代接管；如果容器部署在另一台机器，按实际入口调整）。
5. 当前版本 `QUOTA_MODE=development`：CPU/内存/PID 限制由 Docker 严格执行，磁盘额度**未强制**。需要多租户硬盘硬配额时，可在 Controller 中接入 XFS project quota（参考根目录 Coding Fleet 的 `controller/quota.py`），并把 `QUOTA_MODE` 切换为生产模式。

一个最小的 Nginx 入口片段（TLS 由你的证书配置负责）：

```nginx
server {
    listen 443 ssl;
    server_name example.com *.example.com;
    client_max_body_size 64m;
    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Host $http_host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_read_timeout 3600s;
        proxy_buffering off;
    }
}
```

## 配置项

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PLATFORM_ORIGIN` | `http://localhost:8080` | 平台后台的公开 origin；用户服务器域名为 `<username>.<该 hostname>` |
| `SESSION_COOKIE_DOMAIN` | 空 | 生产设为 `.example.com` 以跨子域共享登录 Cookie；本地留空即可 |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | `admin` / 必填 | 仅首次初始化数据库时创建管理员；密码至少 8 字符 |
| `CONTROLLER_TOKEN` | 必填 | Gateway → Controller 内部 Bearer 凭据 |
| `BIND_ADDRESS` / `HTTP_PORT` | `127.0.0.1` / `8080` | Gateway 宿主机监听 |
| `INSTANCE_IMAGE` | `orca-fleet-runtime:1.4.322` | Controller 创建用户容器时使用的镜像 |
| `DATA_ROOT` | `/srv/orca-fleet` | Controller 状态目录（挂载到 `controller-data` 卷） |
| `SESSION_SECONDS` | `43200` | 平台会话绝对有效期 |

Runtime 构建参数（`docker build --build-arg`）：

- `ORCA_VERSION` 默认 `1.4.322`
- `OPENCODE_VERSION` 默认 `v2.6.7`
- `NODE_VERSION` 默认 `22.20.0`
- `APT_MIRROR` 默认 `mirrors.aliyun.com`（可设为空使用 Ubuntu 官方源）

## 安全与隔离说明

- 用户容器以 UID/GID `1000:1000` 运行，`read_only` 根文件系统、`cap_drop: ALL`、`no-new-privileges`、独立 bridge 网络、独立 home 卷；**没有 sudo**。
- 因为 Orca 浏览器 sidecar（Electron/Chromium）需要创建 namespace，容器允许 `seccomp=unconfined`；如果不需要浏览器面板，可以移除该项以进一步收紧。
- 平台登录 Cookie 为 HttpOnly + SameSite=Lax；写操作要求会话 CSRF；登录挑战一次性、十分钟过期、带 IP/账号限速。
- 配对链接等同于密码，不要公开；管理员禁用账号会撤销全部平台会话并停止实例，用户数据保留。
- 桌面客户端连接不依赖平台 Cookie，而是 Orca 自己的配对设备 token；请只在可信网络/HTTPS 入口后使用。
- 生产环境建议再加 TLS、入口限流、备份、日志采集和只允许受信主机访问 Controller 端口（Compose 已不发布 Controller 端口）。

## 目录

```text
orca-fleet/
  compose.yaml          # Gateway + Controller
  .env.example          # 配置模板
  gateway/              # SQLite 账号/会话、管理 API、子域名路由、Orca HTTP/WS 反代
  controller/           # Docker 生命周期、资源限制、实例状态
  runtime/              # 官方 Orca Linux 包 + OpenCode + Antigravity CLI + 内部配对服务
  frontend/             # React + MUI 管理台，构建后嵌入 Gateway
```

## 已做的本地验证

在 Apple Silicon OrbStack Docker 上验证过：

- 管理员登录、创建账号、保存实例配额、启动/停止/重建实例；
- 用户子域名登录、CSRF 写操作、权限隔离（普通用户不能访问管理员 API）；
- `/pair` 配对跳转、`/api/instances/<id>/pairing` 配对码生成；
- `/api/instances/<id>/mobile-pairing` 手机配对：调用 runtime 内部 pair service 的 `/pair/mobile`，返回 `scope=mobile` 的配对链接和可直接展示的 SVG 二维码；
- 官方 Orca 桌面客户端（CLI）通过网关 WebSocket 完成配对并连接成功，重启/重建容器后保持配对；
- Web 客户端页面和静态资源通过网关代理返回 200；容器健康检查通过；
- 禁用账号后登录被拒绝、实例停止。

## 后续可扩展

- XFS project quota 磁盘硬配额（生产模式）；
- 公共 SKILL / MCP / 指令 / 模型凭证的版本发布与个人覆盖（沿用 Coding Fleet 的 releases/credentials 设计）；
- runtime 镜像升级/回滚、实例批量迁移和备份恢复命令；
- SSO（把平台登录接到企业 OIDC/飞书 SSO）。
