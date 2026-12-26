# Coding Fleet 架构导航

## 项目定位

Coding Fleet 是内部可信团队使用的单机 Docker 开发平台。每个账号拥有一个长期保留的 OpenChamber + OpenCode 实例，所有用户通过同一个公开地址访问，网关根据登录账号选择后端。

平台管理账号、登录、实例生命周期、资源配额和公共配置。代码项目、Agent 对话、工具调用及模型推理由实例内的 OpenChamber/OpenCode 管理。注意区分 **平台登录会话** 和 **OpenCode 对话 session**。

## 系统结构

```text
浏览器：一个 PLATFORM_ORIGIN
  ├── /fleet/* → Gateway → React/MUI 后台静态资源及管理 API
  │                        ├── SQLite：账号与登录会话
  │                        └── Controller /v1/*：Bearer 内部 API
  │                              ├── Docker：容器、网络、资源
  │                              ├── 公共草稿、版本、平台凭据
  │                              └── XFS project quota
  └── 其他路径 → Gateway 按当前账号反向代理
                              └── 用户容器
                                    ├── OpenChamber Web :3000
                                    ├── 托管 OpenCode（容器内 loopback）
                                    └── 持久化 /home/openchamber
```

| 模块 | 职责 | 优先阅读 |
|---|---|---|
| `frontend/` | React + TypeScript + MUI 管理界面，表单和草稿交互 | [frontend/AGENTS.md](frontend/AGENTS.md) |
| `gateway/` | 浏览器认证、管理 API facade、SPA 服务、HTTP/SSE/WS 代理 | [gateway/AGENTS.md](gateway/AGENTS.md) |
| `controller/` | Docker 生命周期、配额、发布存储、共享凭据管理 | [controller/AGENTS.md](controller/AGENTS.md) |
| `runtime/` | 用户镜像、启动配置合成、技能选择、原生认证合并 | [runtime/AGENTS.md](runtime/AGENTS.md) |
| `codex-broker/` | 共享 Codex OAuth、集中刷新、模型目录、会话账号绑定与 Responses 代理 | [codex-broker/AGENTS.md](codex-broker/AGENTS.md) |
| `tests/` | 跨模块的真实 Compose/Chromium 验收 | [tests/AGENTS.md](tests/AGENTS.md) |

Gateway 和 Controller 按单进程/单副本设计。Frontend 是构建后嵌入 Gateway 的静态 SPA，不是独立部署服务。只有 Controller 持有 Docker socket；用户容器没有 sudo 或嵌套 Docker。

## 核心数据与所有权

- Gateway SQLite 默认位于 `/data/platform.sqlite`，保存账号、密码摘要、登录会话和登录挑战。
- 用户 ID 是稳定的 32 位小写十六进制字符串，同时作为其实例 ID。前端不能指定任意后端地址。
- Controller 在 `${DATA_ROOT}/controller/state.json` 保存资源归属、实例期望配置及稳定配额 ID；Docker 资源以 owner/instance/project labels 识别。
- 公共草稿位于 `${DATA_ROOT}/controller/draft.json`，使用 revision 做并发比较更新；发布版本位于 `releases/<id>/release.json`，发布后不可覆盖。
- 平台模型凭据单独位于 `credentials/`；公开配置与浏览器凭据元数据不返回 API Key。
- 用户 home 保存代码、OpenCode 数据、个人工具和配置。开发模式使用命名卷，生产 XFS 模式使用受配额的用户目录。

账号数据库、Controller 归属状态和个人 home 必须对应恢复；只恢复其中一部分不能视为完整恢复。

## 关键行为契约

1. **同址访问**：后台前缀是 `/fleet`。应用 `/health` 属于用户实例，平台健康检查是 `/fleet/health`。
2. **配置采用时机**：发布并激活公共版本不修改运行中的实例；下次用户容器启动才采用。OpenCode 子进程的 Apply & Restart 不等于容器重启。
3. **个人优先**：公共更新保留个人字段修改、删除和规则选择；个人同名 SKILL 优先于公共技能。
4. **模型认证**：OpenChamber 企业模式关闭个人供应商接入；Controller 在平台启动/重启/重建实例时生成只读 `/etc/opencode/opencode.json` 供应商与白名单配置，以及独立凭据快照。Runtime 经原生 V2 API 同步专用认证命名空间。密钥不能进入配置 API；个人或项目策略不能解除系统限制。
5. **生命周期区别**：restart 是同容器 stop/start；rebuild 使用当前镜像和期望环境变量创建新容器，保留 home。省略 `env` 表示保留，显式 `{}` 才清空。
6. **配额语义**：CPU/MEM/PID 由 Docker 控制；磁盘硬配额依赖 XFS。`development` 明确不强制磁盘额度，不得显示为已执行硬配额。
7. **归属边界**：管理功能由 Gateway 判定用户权限，Controller 只接受内部认证调用并核对 Docker 资源 labels。平台登录密码与实例后端密码是两套凭据。
8. **共享 Codex**：OAuth 只存于 CodexBroker 专用卷。实例通过独立模型凭证访问 Gateway 的 Responses 入口；Gateway 核对账号有效性，Broker 按用户和会话固定共享账号。账号切换只影响新会话；已删除或停用的旧绑定不得静默换账号。

## 跨模块改动从哪里入手

| 改动 | 通常涉及 |
|---|---|
| 后台页面、表单、草稿状态 | `frontend/`；新增 URL 时同步 Gateway 的 SPA 白名单 |
| 登录、后台前缀、反代、注入工具条 | `gateway/`；同步前端路由、Compose 健康检查和集成测试 |
| 用户实例开通、网络、配额、环境变量 | Gateway facade → Controller → Compose 配置 |
| 新公共配置类型、技能文件格式 | Frontend → Gateway 校验 → Controller 存储 → Runtime 消费 |
| 平台模型认证 | Frontend 凭据页 → Gateway → Controller 凭据快照 → Runtime 原生 auth |
| OpenChamber/OpenCode 升级 | `runtime/Dockerfile`、上游补丁及协议/技能/配置集成测试 |

实现细节以当前代码为准。`README.md` 是部署和使用入口；`ADMIN-UX.md`、`IMPLEMENTATION.md` 描述接口约定；`INTEGRATION.md`、`FINAL-CHECKS.md` 是特定运行的证据，不能把历史通过结果当成新改动已验证。

## 构建与验证入口

完成功能或代码修改后，自动构建并重新部署受影响的服务，沿用当前部署的 Compose 覆盖文件，并检查健康状态和改动是否生效。Frontend 改动需要构建并重建 Gateway；Runtime 改动需要构建用户镜像，并通过 Controller 重建受影响的现有开发机，保留个人 home。部署失败时报告阻塞原因及当前运行状态。

在仓库根目录执行：

```bash
docker build -t coding-fleet-runtime:1.0 runtime
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait
```

生产使用 `compose.yaml + compose.xfs.yaml`；基础 Compose 需要与相应存储覆盖文件组合。Gateway Dockerfile 使用**仓库根目录**作为上下文，Controller 和 Runtime 各自使用模块目录。

应用程序通过 Docker `COPY` 进入镜像。修改源码后单纯 restart 容器不会更新程序；构建并重建相应服务，浏览器再刷新。Compose 不直接管理 Controller 动态创建的用户容器，`compose down` 不会自动停止这些实例。

按改动范围运行模块测试；跨模块行为使用 `bash tests/run.sh`。测试应使用隔离资源和假凭据，避免操作现有用户数据。纯文档改动核对路径和架构即可，无需重启服务。`.env`、数据库、日志和 `test-results/` 不纳入 Git。
