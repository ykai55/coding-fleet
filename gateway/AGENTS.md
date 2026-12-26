# Gateway：浏览器入口与应用代理

Gateway 同时服务管理后台和用户 OpenChamber。它拥有平台账号与登录会话，但不管理 Docker，也不保存 OpenCode 对话数据。

## 请求分流

```text
ASGI Boundary：Host / Origin / cookie / 登录与流撤销
  ├── /fleet/health              平台进程健康
  ├── /fleet/login、logout       平台认证
  ├── /fleet/assets/*            后台构建资源及认证脚本
  ├── /fleet/bridge.js、css       注入到 OpenChamber 的快捷操作
  ├── /fleet/api/*               权限检查 → Controller facade
  ├── /fleet/ 和已知后台页面     React SPA shell
  └── 其他 HTTP/SSE/WS           当前账号 → 固定实例后端
```

应用 `/health` 是实例的健康检查，不能改成 Gateway 自身的健康。未知后台 API/资产路径不能被 SPA fallback 吞掉。

## 文件地图

| 文件 | 主要职责 |
|---|---|
| `gateway/app.py` | FastAPI 工厂、依赖生命周期、认证/管理路由、SPA shell与资源 |
| `gateway/security.py` | ASGI 边界、Origin/Host、会话检查、代理并发及撤销监视 |
| `gateway/store.py` | 单进程 SQLite/WAL 权威状态、Argon2 密码、会话摘要/挑战/限速 |
| `gateway/config.py` | 环境配置、唯一公开 origin 及 cookie 约定 |
| `gateway/controller.py` | 内部 Bearer client、响应大小和安全错误处理、实例字段脱敏 |
| `gateway/facade.py` | 草稿/发布/技能/凭据输入与返回结构校验 |
| `gateway/codex.py` | Codex 管理接口的脱敏投影、实例模型凭证校验、集中模型 SSE 代理 |
| `gateway/proxy.py` | 固定后端选择、后台密码握手、HTTP/SSE/WS 转发及 cookie隔离 |
| `gateway/html_bridge.py` | 有界 HTML 处理、CSP 调整、bridge JS/CSS 注入 |
| `gateway/bridge.js`、`bridge.css` | 页面认证状态同步及可展开的管理/退出工具条 |
| `gateway/auth-transition.js` | 浏览器认证状态清理辅助资源 |
| `gateway/logging_config.py` | 避免 WebSocket 握手日志泄露应用 URL token |

## 两套认证的边界

平台登录签发 host-only cookie，SQLite 仅保存会话摘要。请求从会话得到账号 ID，再向 Controller 查询该账号实例；不接受客户端提供的任意上游地址。

OpenChamber 自身使用实例独立的 `backend_password`。Gateway 服务端调用 `/auth/session`，登录与应用请求使用相同的公开 `X-Forwarded-Host/Proto`。V2 按公开 Host 的显式端口选择 `oc_ui_session_<port>`，无显式端口时使用 `oc_ui_session`；升级/回退期间也支持 V1 的无后缀名称。完整 cookie 只在网关与实例间转发，不回传浏览器，也不能由浏览器 namespaced cookie 注入。浏览器 `/auth/*` 的允许范围由 `proxy.py` 明确限制。

其他应用 cookie 在浏览器侧按账号命名空间隔离。平台 cookie、客户端 Authorization 及不可信代理头不能直接传入实例。

单个登录退出撤销其 session family，禁用或密码重置撤销账号全部会话。已经建立的 SSE/WS 也需要终止，不能只在握手时鉴权。平台会话与 OpenCode 对话是不同概念，退出不等于停止 Agent 任务。

`/fleet/models/codex/v1/responses` 是机器调用入口，使用独立实例 Bearer 凭证，不使用浏览器登录 cookie 或 CSRF。只接受已配置公开 Host 或模型内网 Host，拒绝浏览器 Origin。Gateway 从 Controller 核对实例凭证、从自己的 SQLite 核对账号状态；停用账号会中止已有模型流。只向 Broker 转发固定的身份/会话头，客户端不能选择内部目标或替换 OAuth 账号。

## 管理 API 协作

Frontend 调用 `/fleet/api/*`，Gateway 负责权限和浏览器输入边界，再调用 Controller `/v1/*`。Controller 的原始实例记录含后台密码和环境变量，必须经过脱敏才能返回浏览器。

草稿发布使用 `POST /fleet/api/draft/publish` 的 revision 校验。凭据 API 只回传元数据；配置错误可返回安全字段位置，不返回原始敏感输入。修改校验规则时与 Controller 和 Runtime 同步，尤其是文件编码、模式和模型凭据引用。

## 代理中必须保留的机制

- HTTP 请求体的 Content-Length 与实际字节数一致；已知空请求不强制 chunked，不能同时发送 CL 和 TE。
- 上传和响应有边界，SSE 持续流式转发，WebSocket 双向保持背压。
- 不无条件重试写操作；自动认证刷新不能造成重复写入。
- HTML 注入仅作用于受支持的应用入口，资源/下载/流式响应继续走正常代理。
- CSP 需要同时允许注入脚本、样式和确切认证请求。bridge 更改要核对 `html_bridge.py`、CSS和真实浏览器效果。
- 当前工具条含折叠手柄、指针/键盘交互；更新测试时以当前产品行为为准，不假设按钮始终展开。

## 构建与验证

Dockerfile 使用**仓库根目录**作为上下文，包含 `frontend-build`、Gateway `test` 和 `production` 阶段：

```bash
docker build -f gateway/Dockerfile --target test -t coding-gateway-test-suite .
docker build -f gateway/Dockerfile --target production -t coding-fleet-gateway:1.0 .
```

模块 `test` 使用 `tests/admin-dist` 的最小 SPA 夹具，生产阶段使用真实 React 构建；前者通过不代表前端已经集成成功。协议测试在 `tests/test_gateway.py`，bridge 行为在 `tests/browser_logic.cjs`，完整页面使用根目录 E2E。

修改 bridge 文件后需要重建 Gateway 镜像和容器，再整页刷新浏览器；用户 Runtime 不需要为此重启。应用源码不是宿主机热挂载。
