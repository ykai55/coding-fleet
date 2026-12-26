# CodexBroker

单进程、单副本的共享 Codex 认证与 Responses 代理。只监听 Compose control 网络，所有 `/v1/*` 请求使用内部 Bearer token；不持有 Docker socket。

- `broker/service.py`：SQLite 账号、授权尝试、会话账号绑定；OAuth 和模型协议。
- `broker/app.py`：内部请求边界、管理员接口、SSE 转发与中止。
- `PROTOCOL.md`：固定上游来源和采用的协议。
- `tests/`：假 OAuth/模型上游；不能用真实账号或付费推理做自动测试。

OAuth 凭据只保存在专用 `/data/codex.sqlite`，不进入用户 home、实例配置、日志或浏览器返回值。刷新按账号串行化；删除、停用、重新授权使用同一个账号锁。授权尝试在完成异步调用后重新检查状态，避免取消后复活。

模型请求按平台用户和会话绑定账号；切换当前账号影响新会话，已有绑定继续使用原账号。已移除或停用的绑定明确失败，不静默换账号。Responses 请求只发送一次，已经开始的流不重放。

工具链固定在 Dockerfile（Python 3.13.7）。验证：`docker build --target test -t coding-fleet-codex:test codex-broker`，然后 `docker run --rm coding-fleet-codex:test`。
