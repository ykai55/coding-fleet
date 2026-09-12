# 开发平台网关

Python 3.13、FastAPI/Starlette、httpx、websockets、Argon2id、SQLite。网关不挂载 Docker socket；实例管理全部通过已约定的 controller API。

## 构建与运行

构建上下文为仓库根目录，Dockerfile 为 `gateway/Dockerfile`。生产 target 使用 Node 22 对 `frontend/` 执行锁文件安装和 Vite 构建，并只把 `dist/` 复制为最终镜像内的 `/app/admin-dist`：

```sh
docker build -f gateway/Dockerfile --target production -t coding-fleet-gateway:1.0 .
```

镜像默认 UID/GID `1000:1000`，监听 `8080`，SQLite 持久目录为 `/data`。挂载目录需允许该 UID 写入。生产入口使用 HTTPS，保持原始 `Host`，关闭 SSE 缓冲，并支持 WebSocket Upgrade。网关主动丢弃外部 forwarded 头，依据配置的公开 origin 重建；容器命令关闭 Uvicorn proxy-header 信任与访问日志。应用工厂启动时为 `uvicorn.error` 安装过滤器，抑制含请求目标的 WebSocket INFO 握手记录（包括接受与拒绝），保留 WARNING/ERROR 诊断，防止 query 中的应用 token 出现在握手日志。

**单 worker、单网关副本。** 默认命令已固定为一个 worker。实例操作互斥、后端认证刷新与流连接上限在此进程内管理。SQLite/WAL 会话持久化，网关重启后浏览器登录继续有效，后端 cookie 按需重新换取。启动时原位迁移旧 `sessions` 表并保留已有账号与会话，同时删除不再使用的 `handoffs`、`tickets` 表。

| 环境变量 | 默认值 / 说明 |
|---|---|
| `PLATFORM_ORIGIN` | `http://localhost:8080`，精确公开 origin，无末尾 `/` |
| `CONTROLLER_URL` | `http://controller:8090` |
| `CONTROLLER_TOKEN` | 必填，内部 Bearer 凭据 |
| `DATABASE_PATH` | `/data/platform.sqlite` |
| `ADMIN_USERNAME` | `admin`，仅首次建库创建 |
| `ADMIN_PASSWORD` | 首次建库必填，至少 8 字符；已有账号时不覆盖密码 |
| `SESSION_SECONDS` | `43200`，绝对有效期，不滑动续期 |
| `UPLOAD_BYTES` | `67108864`，每次代理请求最大 64 MiB |
| `JSON_BYTES` | `2097152`，管理 JSON 最大 2 MiB |
| `MAX_PROXY_CONNECTIONS` | `128`，HTTP/SSE/WS 共用并发上限 |
| `BACKEND_PORT` | `3000`，必须与 controller 返回端口一致 |

HTTPS 使用 `__Host-platform_session`，开发 HTTP 使用 `platform_session`。cookie 为 host-only、HttpOnly、SameSite=Lax、Path=/。会话随机 256 bit，SQLite 仅存 SHA-256 摘要。登录挑战单次使用、十分钟过期；登录有 IP 与账号双层限速；密码校验最多两个并发 Argon2 工作线程。

React 管理 SPA 位于 `PLATFORM_ORIGIN/fleet/`，登录路由为 `/fleet/login`。`PLATFORM_ORIGIN` 是唯一公开 origin：已知管理页面使用 SPA fallback，API、静态资源和未知保留路径不会被 fallback 吞掉；其余 HTTP、SSE 和 WebSocket 路径代理至当前登录账号 ID 对应的实例。访问根路径时，未登录进入登录页；登录后若自己的实例正在运行则打开 OpenChamber `/`，实例已停止或尚未配置时进入 `/fleet/?notice=stopped|missing`。显式访问 `/fleet/` 始终打开管理 SPA。

OpenChamber 首页注入独立同源 CSS 和固定右下角工具条，提供“管理后台”链接及“退出登录”按钮。退出按钮先通过 `GET /fleet/api/me` 获取当前 session CSRF，再调用 `POST /fleet/logout`。登录、退出和页面检测到账号切换时清理 local/session storage、Cache Storage、IndexedDB 与 service worker；服务端同时返回 `Clear-Site-Data: "cache", "storage"`。应用 cookie 在浏览器侧按账号命名空间隔离，避免同一 origin 上切换账号时泄漏状态。

## 浏览器管理 API

所有控制路径保留在 `/fleet`，未知保留路径返回 404。

1. `GET /fleet/login`：返回中文登录 HTML，包含 `csrf-token` meta 与 HttpOnly 登录挑战 cookie；已有会话时按本人实例状态跳转。
2. `GET /fleet/api/login-challenge`：公开获取新的单次登录 challenge，并设置 HttpOnly challenge cookie。
3. `POST /fleet/login`：JSON `{username,password,csrf}`，必须有当前精确 `Origin`；成功返回本人 `account_id` 及 `/` 或管理提示 URL。
4. `GET /fleet/api/me`：账号安全字段、会话 CSRF token、`instance_url`。
5. 以下所有写操作携带当前精确 `Origin` 与 `X-CSRF-Token`，JSON 请求体。

应用桥接脚本使用 `GET /fleet/api/me` 检查账号隔离状态；退出时再次读取当前 session CSRF 并提交 `POST /fleet/logout`。会话探测接口 `GET /fleet/api/session` 只返回 `{authenticated:true,account_id}`。当前会话属于独立 session family；退出撤销该 family 及其活跃 HTTP/SSE/WS，但不影响同账号另一浏览器或设备，密码重置和禁用仍撤销账号全部 family。

平台自身健康检查为 `GET /fleet/health`。`GET /health` 属于应用空间，会代理至当前登录账号的实例。

| 方法 / 路径 | 权限与输入 |
|---|---|
| `POST /fleet/logout` | 撤销当前登录 family，取消相关流并进入登录页 |
| `GET /fleet/api/system` | 已登录；只返回 ready/quota_mode/quota_enforced |
| `GET /fleet/api/users` | 平台管理员；账号列表 |
| `POST /fleet/api/users` | 平台管理员；`{username,password,admin:false}`，密码 8 至 256 字符，201 |
| `POST /fleet/api/users/{id}/disable` | 平台管理员；先禁用、撤销所有会话，再调用 controller stop；不能禁用自己 |
| `POST /fleet/api/users/{id}/password` | 平台管理员；`{password}`，密码 8 至 256 字符；撤销该账号所有 origin 的登录 |
| `GET /fleet/api/instances/{id}` | 本人或平台管理员；脱敏状态；未配置返回 `status:missing` |
| `PUT /fleet/api/instances/{id}` | 平台管理员；`{cpu,memory_mb,disk_gb}`，可选 `env`；省略保留已有值，显式 `{}` 清空 |
| `GET /fleet/api/instances/{id}/stats` | 本人或平台管理员；白名单资源指标、enforcement 与状态，未知值为 null；十秒缓存 |
| `POST /fleet/api/instances/{id}/{action}` | 本人启停/重启；平台管理员可重建；action 为 start/stop/restart/rebuild |
| `GET /fleet/api/releases` | 平台管理员；版本列表及当前标记 |
| `POST /fleet/api/releases` | 平台管理员；契约 release JSON，201；controller 执行路径、frontmatter、不可变发布校验 |
| `GET /fleet/api/releases/{id}` | 平台管理员；完整不可变版本 |
| `POST /fleet/api/releases/{id}/activate` | 平台管理员；仅修改当前版本标记 |
| `GET /fleet/api/draft` | 平台管理员；共享草稿及 revision |
| `PUT /fleet/api/draft` | 平台管理员；revision CAS 更新共享草稿 |
| `POST /fleet/api/draft/publish` | 平台管理员；`{revision,id,activate:false}` 原子发布持久化草稿，过期 revision 返回 409 |
| `POST /fleet/api/skills/import` | 平台管理员；ZIP 或目录导入并返回规范化单技能，不发布 |
| `GET /fleet/api/credentials` | 平台管理员；只返回 provider/configured/updated_at 元数据 |
| `PUT /fleet/api/credentials/{provider}` | 平台管理员；写入非空 API key，只返回元数据 |
| `DELETE /fleet/api/credentials/{provider}` | 平台管理员；删除共享 API key，只返回未配置状态 |

配额与环境变量校验匹配 controller 当前 schema。请求省略 `env` 时保留已有环境变量；提供 `env` 对象时完整替换，显式 `{}` 清空，`null` 无效。管理 UI 的“替换环境变量”默认不勾选，仅修改配额时不提交 `env`；环境变量独立分组，已有秘密值不回显。保存成功或切换账号后恢复保留模式。环境变量密码、实例后台地址/密码、密码 hash 均不出现在公共实例 JSON。controller 原始诊断不直接返回浏览器，避免秘密泄漏。禁用时 controller 不可用返回 503，账号禁用和会话撤销仍已完成；管理员重试禁用即可再次尝试停止。账号创建与实例配置为独立、可重试步骤。

管理 UI 每十秒查询自身及选中账号的状态、CPU/内存/磁盘使用与硬配额 enforcement，后台标签页暂停。stats 接口在授权之后按实例缓存十秒，合并并发请求；代理应用请求不采集 stats。公共版本 `applied_release: null` 或字段缺失显示“未知”，空字符串显示“未采用”，有版本 ID 时显示该 ID。

## 代理与安全边界

- 仅接受 `PLATFORM_ORIGIN` 的精确 Host。每个应用请求及 WS 握手都根据当前平台会话选择账号自己的实例。
- 上游只能由 controller record 指定，且须严格等于该实例的 `http://coding-user-<id>:3000`。不跟随上游 redirect；同后端绝对地址改写为公开地址，跨来源 redirect 拒绝。
- 首次请求用内部 `backend_password` POST OpenChamber `/auth/session`；`oc_ui_session` 仅在网关缓存。缓存按实例 ID、后端地址及密码 generation 分隔并串行刷新；同密码下的 JWT 失效也可恢复。GET `/auth/session` 由已注入后端 cookie 的真实后端响应。
- 客户端平台 cookie、Authorization、forwarded 头、平台 CSRF header 不送入实例。后端认证 cookie 不送给浏览器；其他应用 cookie 在浏览器侧改写为 `cf_<账号ID>_<原名>`，只向对应账号实例恢复原名，响应删除 Domain 并过滤平台保留名称。
- 由平台接管应用 `/auth/*`：允许 `/auth/session` GET/HEAD 与 `/auth/url-token`，其余后端账号/密钥管理入口拒绝。应用 URL token 本身不能越过平台所有权检查。
- 后端 401 最多刷新一次。无请求体的 GET/HEAD 最多重发一次；写操作或带请求体请求刷新后返回 503，要求客户端显式重试，避免重复写入或丢失请求体。
- HTTP/SSE 使用 httpx 原始字节流与 Starlette 异步响应，上传逐块计数，超过上限返回 413；不会把整个上传读入内存或临时磁盘。无 Content-Length 的超限请求可能已向实例传输部分内容，但不会发出完整超限 body。
- 已知 Content-Length 在校验后保留，并校验实际流长度：多发、少发、长度冲突返回 400；声明超限返回 413。已知空 body 和 HTTP/1 无 body 请求使用空内容发送，不产生 chunked framing。未知长度请求维持有界 chunked 流。代理不同时发送 Content-Length 与 Transfer-Encoding；连续 keep-alive 混合请求共用库管理的连接池。
- 上传总时限 60 秒，连接 5 秒，upstream 读空闲 300 秒，写空闲 60 秒。并发满时最多等待 1 秒后拒绝。
- WS 使用 websockets 的握手、帧、ping/pong、分片与关闭实现；1 MiB 消息上限、8 帧接收队列、32 KiB 写高水位，双向 await 保持背压。
- HTTP 写操作要求精确同源 Origin；平台写操作另校验随机 session CSRF token。应用请求不要求平台 token，使用不可由跨站脚本伪造的 Origin 防护。WS 要求精确 Origin，缺失/null/兄弟来源均拒绝；无跨域 CORS 放行。
- 活跃代理任务每 0.5 秒复查 SQLite 权威会话；退出、账号禁用、密码重置、自然过期取消 HTTP/SSE/WS，包括空闲连接。WS 上游关闭 deadline 2 秒。网关重启也会断开旧流。
- 应用 `/`、`/index.html` 的成功 HTML 页面注入同源 `/fleet/bridge.css` 与 defer bridge 脚本。固定工具条包含“管理后台”和“退出登录”；脚本每五秒查询 `me`，确认 401 时清理私有浏览器状态并进入登录页，检测到账号 ID 改变时清理状态并刷新。网络错误和 5xx 保留页面并继续检查。退出按钮只在点击后读取 CSRF 并提交同源退出请求，脚本资产不含个人 token。
- 首页请求要求 identity 编码并去除条件/范围请求头。HTML wire 与解压后内容均限 2 MiB、读取总时限十五秒；支持 identity/gzip/deflate，超限或无效编码返回错误。注入后重新计算 Content-Length，移除 Content-Encoding 与旧实体校验头。其他 HTML、应用 API、SSE 和下载维持流式转发。
- 注入适配 HTTP CSP 和 HTML meta CSP，保留已有策略；带 nonce/hash/strict-dynamic 的脚本策略仅添加新桥接 nonce，其余受限策略允许精确桥接脚本 URL，避免破坏已有 unsafe-inline 行为。connect-src 仅补充同源会话探测 URL。上游应用脚本正文保留。

## 验证

无需宿主机 Python 或 Node。以下工作目录为仓库根目录：

```sh
docker build -f gateway/Dockerfile --target test -t coding-gateway-test-suite .
docker run --rm --name coding-gateway-test-suite --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite
```

测试容器内通过真实 TCP/HTTP/SSE/WS 连接网关与协议后端夹具；controller 采用契约替身，并单独验证其 Bearer client。测试不会创建实例容器、挂载 Docker socket、访问外网或调用模型。

覆盖：单源登录与自动路由、停止/缺失实例管理提示、账号选择、应用 cookie 命名空间、family 定向退出、旧 SQLite 会话保留及废弃表删除；另覆盖内部后端认证、Host/Origin/CSRF、管理员控制面、生命周期、发布、secret 脱敏、上传、SSE/WS 撤销、env 保留、stats、HTML/CSP 注入、同一上游连接混合 framing 和 WS query 日志防泄漏。

另用已构建 runtime 镜像中的 Node 执行实际交付 JavaScript 的 DOM/fetch 边界测试，验证 401 导航、账号切换、浏览器私有状态清理、错误重试、环境变量表单和未知状态展示：

```sh
docker run --rm --name coding-gateway-test-browser-logic --network none --read-only --cap-drop ALL --security-opt no-new-privileges --cpus 1 --memory 256m --memory-swap 256m --pids-limit 64 --user 1000:1000 --mount "type=bind,src=$PWD/gateway,dst=/app,readonly" --workdir /app --entrypoint node coding-fleet-runtime:1.0 tests/browser_logic.cjs
```

### 集成边界与待验收项

- controller 的实例 DNS 必须为 `coding-user-<id>`，端口 3000，`backend_password` 至少 16 字符；网关容器由 controller 接入实例网络。`PLATFORM_ORIGIN` 必须与浏览器最终 Origin 完全一致。
- 此目录的测试使用协议后端替身；JavaScript 行为测试使用受控 DOM/fetch。真实 OpenChamber 页面、终端、TLS、浏览器 cookie/CSP 执行由主集成验收。
- 单入口进程适合当前单机内部团队 MVP；未实施多副本协调、审计日志检索、找回密码邮件、账号重新启用或自动重试停止队列。
- 磁盘强制配额与实例网络隔离以 controller/宿主机实际检查为准，UI 只展示其明确返回的 enforcement 状态。
