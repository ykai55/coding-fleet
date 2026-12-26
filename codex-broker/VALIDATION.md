# 2026-10-21 共享 Codex 验证与部署

## 自动验证

- CodexBroker：11 项通过，覆盖设备授权等待/过期/取消、并发刷新、客户端中止不丢失刷新结果、删除与刷新竞争、账号绑定、重新授权身份匹配、目录故障与重启恢复。
- Controller：63 项通过，包含实例模型凭证生成、系统配置不含凭证、保留其他供应商、保留名称校验和 Broker 不可用时不覆盖策略。
- Gateway：26 项通过，包含管理员/CSRF 校验、账号元数据投影、实例凭证认证、浏览器 Origin 拒绝、流中和等待响应头时的账号撤销。
- 前端：44 项测试通过，类型检查和构建通过；Codex 交互由下述浏览器验收覆盖。

## 端到端

共享 Codex 专项：`tests/test-results/coding-e2e-1792592133-2690170/`。

浏览器完成设备码界面操作，假 OAuth 上游确认授权；实际用户实例里的 OpenCode 使用 `fleet-codex` provider，通过 Gateway/Broker 发起 HTTP Responses 请求，收到 `shared-codex-ok`。同时验证推理级别、其他供应商共存、并发请求只刷新一次、OAuth 不进入用户数据库、停用账号、Broker 重启和 Gateway 重建恢复。验收与清理退出码均为0。

原有平台回归：`tests/test-results/coding-e2e-1792591388-2657976/`，完整流程及清理通过。

测试镜像的 `tests.fake_broker` 入口不进入生产镜像。专项没有使用真实 OAuth token，也没有调用付费模型。

## 部署

沿用 `compose.yaml + compose.dev.yaml`，构建并重建 CodexBroker、Controller、Gateway。生产文件系统层与候选镜像逐项一致，控制面健康检查返回200，两个现有开发机保持 healthy。

部署前通过 SQLite backup 保存账号库，并备份 Controller 的状态、凭据与公共发布，位于 `test-results/codex-deploy-20261021/`，文件权限0600。旧控制面镜像保留为 `pre-codex-20261021`。

生产 Broker 使用独立数据库，权限0600；已检查没有测试模块。OpenAI OAuth discovery 的实际网络请求返回200。

## 待管理员完成

生产账号数为0，尚未执行真实设备授权。管理员需要在 `/fleet/credentials` 点击“连接 Codex”，在 OpenAI 页面确认设备码。模型目录同步成功后，重启需要使用 Codex 的开发机。真实账号的推理实测需在授权完成后另行确认额度消耗。
