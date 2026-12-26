# Codex 协议契约

固定来源：OpenAI Codex 提交 `d138398cef7d49e46fe33f1d0ddbd2ca0ed16aa4`，`codex-rs/login/src/device_code_auth.rs`、`login/src/server.rs`、`codex-api/src/endpoint/models.rs`；请求适配同时参考 `@opencode/core@2.0.32` 的 OpenAI provider。模型目录的 client_version 固定为官方发布 `rust-v0.163.0`。

- 设备授权：`POST https://auth.openai.com/api/accounts/deviceauth/usercode`，使用公开 Codex client_id。管理员打开 `/codex/device` 输入一次性代码。
- 轮询：`POST /api/accounts/deviceauth/token`，遵循上游 interval，403/404 表示仍待确认；15分钟到期。成功后使用 authorization_code/code_verifier，向 `/oauth/token` 提交 authorization_code grant，redirect_uri 为 `/deviceauth/callback`。
- 刷新：`POST /oauth/token` 的 refresh_token grant，同账号串行。网络错误不自动重发一次性 token 交换；invalid_grant 标记需重新授权。
- 模型目录：`GET https://chatgpt.com/backend-api/codex/models?client_version=0.163.0`，读取 `models[].slug`、名称、上下文窗口、输入模态和推理级别。保留最近成功目录，失败明确标记 stale。
- 推理：`POST /backend-api/codex/responses`，Bearer access token、chatgpt-account-id、originator；HTTP SSE。固定 store=false，缺省 instructions=""，移除 Codex 不接受的 max_output_tokens；保留 input、tools、reasoning、text、include 等原始字段。客户端配置 transport=http、encoding=none。
- 会话账号绑定以平台用户 ID 和 x-opencode-session/session-id 共同隔离。当前账号切换只影响新绑定；已删除或停用账号的旧绑定返回明确错误。未声明会话的请求在受理时选择当前账号，流开始后不换账号。
- 不自动重放推理请求。HTTP 上游拒绝采用本地固定错误文案；SSE 成功响应透明转发，途中断线作为错误结束。

OAuth 账号标识从 OpenAI token 响应中的 JWT claims 提取，只用于该已完成授权账号的元数据与请求路由，不将客户端提供的 JWT 当作平台认证凭证。

自动测试使用假上游，覆盖设备授权、轮换竞争、会话绑定、原生 OpenCode 请求、流式工具调用与取消。真实账号可用模型和真实授权仍需管理员授权后验证。
