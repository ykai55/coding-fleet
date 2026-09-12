# 真实端到端验收

## 结论：PASSED

**2026-09-12，最新 React/MUI 管理端与同源 OpenChamber 完整隔离验收通过。** 初始阶段、Gateway 强制重建恢复、失败汇总和最终资源清理均成功；未修改实时部署、`.env` 或默认凭据。

| 项目 | 结果 |
|---|---|
| 最终运行 ID | `coding-e2e-1789218654-34017` |
| 工作目录 / 命令 | `/Users/ykai/void/coding-fleet` / `bash tests/run.sh` |
| 隔离入口 | `FLEET_PREFIX=coding-e2e-1789218654-34017`，宿主 `127.0.0.1:36335` |
| 浏览器容器预算 | `--memory 1024m --memory-swap 1024m` |
| 已记录断言 | **23 PASS**：21 条验收/恢复检查、2 条清理检查 |
| 运行结果 | `ACCEPTANCE_EXIT=0`、`CLEANUP_EXIT=0`、`COMPOSE_DOWN_EXIT=0` |
| 失败记录 | 无 `failures.log`；`FAILED_ACCEPTANCE_CHECKS []` |
| 截图 | **15 个** |

证据目录：[`tests/test-results/coding-e2e-1789218654-34017/`](tests/test-results/coding-e2e-1789218654-34017/)。

## 主流程验证

- React 登录、管理员概览、健康边界、安全 422 诊断和未知 API/资产 404。
- 恰好 8 字符的假管理员密码完成首次引导和登录；真实 UI 使用恰好 8 字符密码创建用户、重置现有用户密码并重新登录。创建与重置接口及 UI 均拒绝 7 字符密码。
- 通过真实 UI 创建 Alice、Bob，配置 CPU、内存、磁盘和显式环境变量替换；敏感值不回显。
- 结构化创建 Provider、远程/本地 MCP、公共指令、Agent 和 Command。
- MCP 三态 OAuth `configured`、Command 原生 `template`、Provider `options` 扩展字段及运行时 schema 接受均通过。
- 已有 Provider 重开时保留 ID 和默认模型，并成功修改、原子保存和发布 v2。
- 共享草稿跨页面保存/reload、第二写入者 revision CAS 409、旧页面本地修改保留且不覆盖权威草稿。
- ZIP 与真实浏览器 `webkitdirectory` skill 导入同时通过；frontmatter 名称、根目录剥离、嵌套路径、二进制字节和 `0644` 到 `0755` UI 切换均正确。
- 写入式凭据、只读元数据、浏览器/草稿无密钥和运行时原生凭据通过。
- 全部管理页 deep-link refresh、桌面截图、移动 drawer 和页面 JavaScript error 检查通过。
- v1/v2 原子发布、运行中版本边界、restart 应用 v2 和轮换凭据通过。
- OpenChamber 工具条、Session API、终端二进制 WebSocket、SSE、个人模型和项目 skill 优先级通过。
- Alice/Bob 授权、浏览器 context、后端 session、home 和实例生命周期隔离通过。
- Rebuild 保留 session、个人模型、home、环境变量、凭据和 quota 语义。
- Gateway 强制重建后恢复网络、cookie、session、个人模型和工具条。
- Gateway 查询日志不含 `oc_url_token` 或终端 WebSocket 查询路径；Gateway/Controller 可读日志不含测试密钥。
- 动态实例容器、网络、两个 home 卷及 Compose gateway/controller/release/credential 卷全部清理。

## 镜像校验

测试动态记录当前产品 tag ID，并断言本次隔离 Compose 的 Gateway、Controller control containers 实际使用对应 ID；初始阶段和 Gateway 重建恢复阶段均通过 `expected_product_images_in_use`。

| 镜像 | SHA-256 |
|---|---|
| `coding-fleet-gateway:1.0` | `4c1ffe8a0bc0187df78e343ee9d7248704c0a08ac2e36018aba2b6deeecbb822` |
| `coding-fleet-controller:1.0` | `5824d6ed125f4372e12f53a28c408d8d48a95e513a2d05bf35e76386843597f6` |
| `coding-fleet-runtime:1.0` | `1477093041818cbb0072c8665d184f3de90289f360659b85640ccaf198c7a0c0` |
| `coding-fleet-e2e:playwright-1.55.0` | `b192fc49c82ee4d8c30886d54c4abd214b9d61f6bbc9b1df11400aac4e314ff3` |

## 运行时证据

[`runtime-probes.json`](tests/test-results/coding-e2e-1789218654-34017/runtime-probes.json) 中 `native`、`stateClean`、`configClean`、`scriptExecutable` 和 `binaryExact` 均为 `true`。

[`assertions.jsonl`](tests/test-results/coding-e2e-1789218654-34017/assertions.jsonl) 记录全部 23 条 PASS；[`commands.log`](tests/test-results/coding-e2e-1789218654-34017/commands.log) 记录镜像、1 GiB runner、Gateway 重建、空失败汇总和三个最终退出码。

## 截图

最终目录包含 15 个截图：

`admin-login.png`、`admin-overview.png`、`admin-accounts.png`、`admin-provider-form-filled.png`、`admin-providers.png`、`admin-mcp.png`、`admin-rules.png`、`admin-prompts.png`、`admin-skills.png`、`admin-credentials.png`、`admin-releases.png`、`admin-mobile-drawer.png`、`openchamber-toolbar.png`、`bob-openchamber.png`、`recovered.png`。

## 前次运行

前次完整成功运行 `coding-e2e-1789214871-22959` 记录 22 条 PASS。更早的 `coding-e2e-1789214643-22788` 在 11 条功能检查通过后，`openchamber-toolbar.png` 截图等待 120 秒超时；该日志只证明 Playwright `Page.screenshot` 超时，不足以认定 OOM，也未显示产品断言错误。

## 隔离边界

- 使用 `docker compose --env-file /dev/null`、唯一 `FLEET_PREFIX`、恰好 8 字符的假管理员/用户密码、假 Controller token 和独立 credential/release volume。
- 产品 Compose 使用 `--no-build`；测试只把容器内 `fleet.test` 映射到本次隔离 Gateway。
- 假 Provider 指向 `http://127.0.0.1:9`，未发起模型调用。
- 清理按精确 owner/project label 执行，覆盖 Alice/Bob 动态资源和全部本次 Compose 卷。
