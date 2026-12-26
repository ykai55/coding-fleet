# 跨模块端到端验收

本目录验证真正的产品组合：React/MUI → Gateway → Controller → Docker用户实例 → OpenChamber/OpenCode。各模块单元测试位于各自模块的 `tests/`，本目录不是它们的替代。

## 文件与执行流程

| 文件 | 作用 |
|---|---|
| `run.sh` | 唯一测试部署前缀、Compose启动、浏览器阶段、Gateway重建、最终清理 |
| `acceptance.py` | 真实浏览器交互、HTTP/SSE/WS验证、运行时布尔探针、资源归属清理 |
| `Dockerfile` | 固定 Playwright/Chromium 与协议客户端依赖 |
| `codex_acceptance.py`、`compose.codex-test.yaml` | 共享 Codex 假上游验收：设备码界面、原生 OpenCode 请求、刷新与重启恢复 |
| `test-results/<run-id>/` | 断言、命令退出码、截图、服务日志和清理证据；Git忽略 |

从仓库根目录运行 `bash tests/run.sh`。脚本要求 Gateway、Controller、Runtime、CodexBroker 四个产品镜像已经构建，只构建验收工具镜像；不会替你自动采用刚修改的产品源码。记录镜像实际 ID，并核对运行控制面确实使用这些镜像。

共享 Codex 使用 `FLEET_ACCEPTANCE=codex bash tests/run.sh`，需先构建 `coding-fleet-codex:test`。普通验收使用 `coding-fleet-codex:1.0`。测试覆盖文件替换 Broker 的入口为假 OAuth/Responses 上游，该入口不进入生产镜像。

流程分为 initial 和 recovery：先验收管理页面与用户实例，再真实删除/重建 Gateway，验证持久登录及动态实例网络恢复。

## 必须覆盖的边界

- 唯一 origin；后台 `/fleet/*`，根路径与其他应用路径按当前账号反向代理。
- 登录/账号权限、最低8位密码、退出和已有流撤销。
- 草稿跨页面保留、revision冲突、结构化编辑、原子发布和下一次容器启动生效。
- 真实目录/ZIP输入，嵌套脚本、二进制、文件模式及错误导入不修改已发布状态。
- 平台凭据只写、V2 原生凭据消费与轮换、企业模式拒绝个人接入，公开配置/日志不含明文Key；真实请求使用平台密钥及策略不可被项目解除由 Runtime enterprise 测试补充。
- OpenChamber真实页面、注入工具条、终端二进制WebSocket、SSE、session及模型配置。
- 两个独立浏览器上下文和两个实际实例的会话/home隔离，以及restart/rebuild持久化。

工具条等 UI 行为可能有用户独立修改。选择器应表达当前交互，例如先展开手柄再点击动作；不要为了让旧测试通过而恢复被修改的产品行为，也不能跳过必要断言。

## 隔离和清理

`run.sh` 使用 `--env-file /dev/null`、唯一 `FLEET_PREFIX` 和假凭据，不读取现有部署 `.env`。测试域 `fleet.test` 仅映射到本次网关，不依赖外部DNS。

验收容器持有 Docker socket 是为了检查/回收自身资源，不能因此操作现有 `coding-fleet` 服务。动态用户容器不是 Compose services；清理先用本次 Controller owner/project labels 精确移除用户容器、网络、home，再删除本次 Compose卷及网络。禁止用全局 prune 代替。

模型和 MCP 使用假端点或禁用配置，不触发付费推理。读取原生auth时只输出布尔验证结果；截图、日志和断言不能泄漏测试之外的凭据。清理失败必须使整体验收失败。

## 证据如何解释

- Playwright实际点击、刷新和浏览器存储行为，才能证明真实 UI 流程；DOM mock不等价。
- 直接访问后端的诊断探针可以用于定位，但不能冒充请求经过Gateway的成功证据。
- development 模式通过不证明 XFS 配额、生产TLS、目标架构或真实OAuth可用。
- 超时应保留失败记录，区分资源预算、测试夹具和产品缺陷；不要在没有证据时归因为OOM。
- `INTEGRATION.md` 汇总某次完整运行的结果。更新前先核对实际断言、镜像ID和退出码，不固定依赖历史测试数量。
