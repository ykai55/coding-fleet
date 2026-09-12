# 真实端到端验收

## 结论：PASSED

**2026-09-12，单一公开 Origin 版本的 development Compose 真实端到端验收通过。** 浏览器、HTTP、SSE 和 WebSocket 均只使用 `http://fleet.test:8080`，由平台会话选择当前账号对应的后端实例。

| 项目 | 结果 |
|---|---|
| 运行 ID | `coding-e2e-1789175222-4022` |
| 工作目录 / 命令 | `/Users/ykai/void/platform` / `bash tests/run.sh` |
| 隔离入口 | `FLEET_PREFIX=coding-e2e-1789175222-4022`，宿主 `127.0.0.1:48329` |
| 自动断言 | **25 PASS、0 FAIL**：21 条初始功能、1 条阶段标记、1 条恢复、2 条清理 |
| 失败汇总 | `FAILED_ACCEPTANCE_CHECKS []` |
| 总退出 | `ACCEPTANCE_EXIT=0`、`CLEANUP_EXIT=0`、`COMPOSE_DOWN_EXIT=0` |
| 网关日志检查 | `GATEWAY_QUERY_LOG_CHECK=PASS` |

最终证据目录：[`tests/test-results/coding-e2e-1789175222-4022/`](tests/test-results/coding-e2e-1789175222-4022/)。

## 单源路由与认证

1. 未登录的 `GET /_platform/health` 返回平台健康状态；同一用户未登录访问应用 `/health` 返回 401。
2. 管理员和普通用户只在 `http://fleet.test:8080/_platform/login` 输入账号密码。
3. Alice 的实例缺失时进入 `/_platform/?notice=missing`，已配置但停止时进入 `/_platform/?notice=stopped`。
4. Alice 的实例运行后，登录及直接访问根路径均在相同 Origin 打开 OpenChamber，无实例子域名、ticket、fragment 或 handoff 请求。
5. 显式访问 `/_platform/` 始终进入管理页；应用页注入同源 `/_platform/bridge.js` 和管理入口。
6. 浏览器仅持有 `fleet.test` 的 host-only `platform_session`，不持有 `oc_ui_session`。
7. 已登录且实例运行时，应用 `/health` 由真实后端响应；`/_platform/health` 保持平台健康检查语义。
8. family logout 后应用会话立即返回 401，真实页面 bridge 自动清理并返回同源登录页。
9. 强制重建 gateway 后，保存的平台 cookie、应用 session、个人模型和实例网络连接均恢复。

## 双账号隔离

- Alice 与 Bob 使用两个独立 BrowserContext 和 cookie jar，但访问完全相同的 `http://fleet.test:8080` 路径。
- Bob 无权读取 Alice 的实例记录、停止 Alice 实例或读取管理员账号列表，均在平台控制面返回 403。
- 为控制内存占用，测试先停止 Alice，再以 1 CPU、1024 MiB 启动真实 Bob 实例；任一时刻仅运行一个用户实例。
- Bob 的 OpenChamber 页面正常渲染，应用配置来自 Bob 后端，session 列表不含 Alice 的 session ID。
- Bob 终端确认自己的 home 中不存在 Alice 的 `e2e-marker`，输出 `BOB_ISOLATED`。
- 停止 Bob 并重新启动 Alice 后，Alice 原 session、home 文件、环境变量和个人模型仍存在。

Alice ID 为 `c10f6f2c3d0545faab4ea1fab67e20d4`，Bob ID 为 `6ec921b4cdf84497a967c585360d5567`。Alice 应用 session ID 为 `ses_f6cd8153affeP2Ah3UF9Y8nSAL`。

## 平台与应用功能

- 真实 Chromium 管理表单创建 Alice/Bob；Alice 配置 1 CPU、1024 MiB、2 GiB及假环境变量。保存后 secret 不回显，公共实例记录不含 env、后台地址或密码。
- 发布并激活包含 provider/model、rules 和 skill 的 v1/v2。激活 v2 不改变运行中实例；restart 后采用 v2。
- 真实 OpenChamber React 页面正常渲染，`page_errors=[]`，无需后台二次密码。
- 经网关真实 Session API 创建应用 session。
- 真实终端 WebSocket v3 二进制帧执行 shell，验证环境变量和持久 home。
- 真实 `/api/skill` 验证项目同名 skill 优先于公共 skill。
- 真实 SSE `/api/event` 收到 `server.connected`。
- 真实 `PATCH /api/global/config` 设置并读回个人模型 `e2e/personal`。
- restart 保持容器 ID；rebuild 更换容器 ID。两者均保留同一应用 session、个人模型、home 文件和环境变量。
- quota-only 编辑将 Alice 磁盘期望配额改为 3 GiB且省略 env；rebuild 后环境变量仍保留，development stats 明确 `disk_enforced=false`。

最终 `state.json` 为 `model=e2e/personal`、`failures=[]`。Alice 清理前为 `running` / `healthy`、`OOMKilled=false`；实际限制为 `Memory=MemorySwap=1073741824`、`CpuQuota=CpuPeriod=100000`，即 1024 MiB、无额外 swap、1 CPU。

## 浏览器与日志证据

- [`openchamber.png`](tests/test-results/coding-e2e-1789175222-4022/openchamber.png)：Alice 在唯一公开 Origin 上的真实 OpenChamber 页面。
- [`bob-openchamber.png`](tests/test-results/coding-e2e-1789175222-4022/bob-openchamber.png)：独立 Bob BrowserContext 路由到 Bob 实例的页面。
- [`recovered.png`](tests/test-results/coding-e2e-1789175222-4022/recovered.png)：gateway 重建后的 Alice 页面。
- [`terminal-output.log`](tests/test-results/coding-e2e-1789175222-4022/terminal-output.log)：`FLEET_SHELL_OK`、`ENV_PRESENT`、`SKILL_WRITTEN`、`BOB_ISOLATED` 和两次 `PERSIST_OK`。
- [`assertions.jsonl`](tests/test-results/coding-e2e-1789175222-4022/assertions.jsonl)：全部 25 条 PASS。
- [`commands.log`](tests/test-results/coding-e2e-1789175222-4022/commands.log)：完整命令、输出和退出码。
- `gateway-before-recreation.log` 与 `gateway.log` 不含 `oc_url_token` 或终端 WebSocket 请求路径。

## 隔离与清理

- Compose 使用 `--env-file /dev/null`、唯一 `FLEET_PREFIX`、假账号/密码/token及独立 gateway/controller/release/home 卷。
- 仅将 `fleet.test` 映射到本次隔离 gateway IP；没有通配符或实例子域名解析。
- 产品 gateway/controller/runtime 均使用已有镜像和 `--no-build`；只构建固定 Playwright 测试 runner。
- 假 provider 指向不可用 loopback 地址，未发起模型调用。
- 两个动态实例的容器、网络和 home 卷均按本次 Controller 随机 owner 及完整 Docker ID 删除；随后仅对本次 Compose project 执行 `down -v`。
- 最终按 owner label 和 Compose project label 复查均为零残留；未使用 prune，未操作其他项目或现有部署。

## 最终镜像

| 镜像 | SHA-256 |
|---|---|
| `coding-fleet-gateway:1.0` | `e5462c77702e7427372e1769177b90736bfbbd514e3995c0cff5ea4a24a209b6` |
| `coding-fleet-controller:1.0` | `4478fba4069bba64f527e877bd1fa009c044fd3965782c247eb2320269d0a1b0` |
| `coding-fleet-runtime:1.0` | `08d88adb0f14c753901f7fc0b9e615f782eff8f73a59d7c872011d4842f0fc39` |
| `coding-fleet-e2e:playwright-1.55.0` | `b192fc49c82ee4d8c30886d54c4abd214b9d61f6bbc9b1df11400aac4e314ff3` |

Playwright 基础镜像固定为 `mcr.microsoft.com/playwright/python:v1.55.0-noble@sha256:640d578aae63cfb632461d1b0aecb01414e4e020864ac3dd45a868dc0eff3078`。

## 复跑

```sh
cd /Users/ykai/void/platform
bash tests/run.sh
```

## 验收边界

- XFS project quota、EDQUOT及生产设备/能力配置需在目标 Linux 主机验证；本轮 development 模式只验证不伪造 enforcement。
- TLS、HTTPS `__Host-` cookie及生产反向代理链未覆盖。
- 假 provider/model只验证配置与持久化，不验证供应商鉴权、外网或推理结果。
- 自然会话到期、禁用时活跃流撤销和两个实例同时运行时的网络隔离未作为本轮通过项。
