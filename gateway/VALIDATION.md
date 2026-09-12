# 网关实施验证记录

日期：2026-09-12。所有实现文件均位于 `platform/gateway/`；测试使用 Docker 内的 Python 3.13.3，未使用宿主机 Python。

## 当前版本：Admin SPA 与安全 facade

工作目录：`/Users/ykai/void/coding-fleet`。仅修改 `gateway/**`；未读取或修改现有部署的 `.env`、卷、服务或容器，未执行 Compose 部署。

- `docker build -f gateway/Dockerfile --target test -t coding-gateway-test-suite . && docker run --rm --name coding-gateway-test-suite --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=128m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite && docker build -f gateway/Dockerfile --target production -t coding-fleet-gateway:admin-spa-test .`：exit 0；**20 tests / 27.018s / OK**；真实 frontend lock/build 成功并复制至 `/app/admin-dist`。
- bridge Node VM 命令（见 README，使用现有 runtime 镜像）：exit 0；`PASS: fixed accessible bridge toolbar, account bootstrap, CSRF logout and private-state cleanup`。
- `git diff --check -- gateway`：exit 0，无输出。
- 测试镜像：`sha256:c9881aa73fe3281d67016317859b9fec5676edf408c37ed36a468ff2377c0bf6`；集成候选镜像：`sha256:31b51ab32f9953e8c7a37cac5a6e972c1147382e9986a74877a9d83bda127426`。
- 测试容器残留检查为空。未运行 Compose/Playwright，也未将集成候选标签部署到现有服务。

覆盖新增 admin-only draft/release retrieval/skills import/credentials facade、CSRF 与角色拒绝、凭据不回显、32 MiB bulk 边界、字段错误脱敏、编译 SPA shell/路由/asset MIME/CSP/404/符号链接逃逸，以及 OpenChamber 固定工具条和真实退出流程。测试 target 明确使用 `gateway/tests/admin-dist` 最小编译夹具；production target 使用真实 `frontend/dist`。

原子草稿发布追加验证：`docker build -f gateway/Dockerfile --target test -t coding-gateway-test-suite . && docker run --rm --name coding-gateway-test-suite --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=128m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite`：exit 0，**20 tests / 28.021s / OK**，测试镜像 `sha256:7dd323c2830c3ab869a546ca9a7dad387126ebe7fce9173b8c2c0474f3461312`。覆盖 admin/CSRF、严格请求结构、8 KiB 边界、默认 `activate:false`、响应额外字段过滤及 stale revision 的明确 409；按要求未重建 production。

最终文案与错误字段白名单调整后重新构建测试镜像 `sha256:cd85e9c84aed321710e53eb8bc569e3d44c904c4f0292aad0c4f44d55e57263f`，并用 `python -m unittest discover -s tests -p test_gateway.py -k test_admin_draft_release_import_and_credentials_facade -v` 定向复跑：exit 0，**1 test / 3.255s / OK**。

## 前次版本：单 origin 账号路由

工作目录：`/Users/ykai/void/platform/gateway`。仅修改并构建 gateway；未操作当前部署、controller、实例或持久卷，未运行完整 E2E。

最终验证结果：

- 受限 Python 容器：**19 tests / 23.533s / OK**。
- 受限 Node 容器：`PASS: same-origin identity transition, private storage cleanup, bridge account reload, env and status display`。
- 覆盖单一 Host、当前会话账号后端选择、`/fleet/health` 与应用 `/health` 分离、应用 cookie 账号命名空间、登录/退出 `Clear-Site-Data`、浏览器 Cache Storage/IndexedDB/service worker 清理、账号切换刷新、旧会话保留及废弃 handoff/ticket 表删除。
- 原 HTTP framing、上传、HTML/CSP 注入、SSE/WS 撤销、WS Origin 与 query 日志过滤、管理权限、生命周期、env、release、stats 回归均通过。
- 测试镜像：`sha256:188db0310408ff3553e31486560183aabb4d309d842a7fdd0040f1e92658cd23`。
- 产品镜像 `coding-fleet-gateway:1.0`：`sha256:e5462c77702e7427372e1769177b90736bfbbd514e3995c0cff5ea4a24a209b6`。
- `docker ps -a --filter name=coding-gateway-test-` 输出为空，无测试容器残留。

主负责人仍需在保留现有 SQLite 与实例的前提下 recreate gateway，并执行真实 Chromium/Compose 验收。

## 前次版本：bridge DOM 加载顺序修复

工作目录：`/Users/ykai/void/platform/gateway`。仅修改/构建 gateway，未重建或操作当前部署。完整顺序命令与每个子命令均 exit 0：测试镜像构建、受限 Python 测试容器、受限 Node 脚本容器、production 镜像构建、镜像 inspect、测试容器残留检查。

- Python：**20 tests / 27.305s / OK**。
- JavaScript：PASS；新增 `document.body === null` 加载回归，证明认证 fetch 和五秒调度仍启动，管理链接仅注册一次 `DOMContentLoaded`，body 建立后正常添加。
- HTML 代理回归确认注入标签包含 `defer`。
- 测试镜像：`sha256:85f6a6268836722fc141ca9ac18d13c48b78150e4435aec2b16a51fdc4479b94`。
- 产品镜像 `coding-fleet-gateway:1.0`：`sha256:5138f58974e10caa0c7d0617f675b81fc0da91b6e69bb10c63072801211ce9db`。
- 测试容器检查为空。

未运行完整 E2E；由主负责人使用新镜像复跑真实 Chromium/Compose 验收。

## 前次版本：统一中央登录与 host-only handoff

工作目录：`/Users/ykai/void/platform/gateway`。未读取生产凭据，未操作或重建正在运行的 gateway/controller/实例；仅构建本目录测试镜像和替换本地产品镜像 tag，实际部署由主负责人执行。

以下命令通过 `&&` 顺序执行，整体及各子命令均 exit 0：

```sh
docker build --target test -t coding-gateway-test-suite .
docker run --rm --name coding-gateway-test-suite --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite
docker run --rm --name coding-gateway-test-browser-logic --network none --read-only --cap-drop ALL --security-opt no-new-privileges --cpus 1 --memory 256m --memory-swap 256m --pids-limit 64 --user 1000:1000 --mount type=bind,src=/Users/ykai/void/platform/gateway,dst=/app,readonly --workdir /app --entrypoint node coding-fleet-runtime:1.0 tests/browser_logic.cjs
docker build --target production -t coding-fleet-gateway:1.0 .
docker ps -a --filter name=coding-gateway-test- --format '{{.Names}} {{.Status}}'
```

结果：

- Python 最终复跑：**20 tests / 27.002s / OK**。
- JavaScript：`PASS: unified bridge, 401-only routing, handoff fragment POST, env omission/replacement/clear, release and stats display`。
- 测试容器过滤检查为空，无残留。
- 最终测试镜像：`sha256:de9e27b0dd31e3f67c8c27e6da5e63d33c0fd6ca55045275b80de6183a086dd2`。
- 最终产品镜像 `coding-fleet-gateway:1.0`：`sha256:72db32da65690f5437d1bb9f498f0720deccda1ca2853842587731ca95445e61`。

新增协议覆盖：中央唯一密码表单、运行实例自动路由、停止/缺失实例中央提示、显式 dashboard 不自动跳转、已登录中央 SSO、实例登录重定向、state 缺失/消费重放/过期、错误 nonce、跨目标 host、外账号、父会话撤销、同账号独立 family、ticket/nonce 仅存摘要、ticket 只在 fragment 后同源 POST、no-store/no-referrer、旧 sessions schema 原位迁移且账号/会话不丢失。原 HTTP framing、SSE/WS、stream cancellation、WS query 日志、env 与 stats 回归全部复跑。

测试边界仍为真实 TCP HTTP/SSE/WS + controller/OpenChamber 协议替身，以及实际交付 JS 的 Node VM DOM/fetch 边界。主负责人需在保留现有 SQLite 与实例的 gateway recreate 后执行真实 Chromium/Compose 验收。

## 前次版本：真实 E2E 阻塞项修复

工作目录：`/Users/ykai/void/platform/gateway`。输入缺陷为 `platform/INTEGRATION.md` 的 P1 请求 framing 与 P2 WS query 日志；修改仅位于 gateway。

先运行新增回归，确认旧实现的失败信号：

```sh
docker build --target test -t coding-gateway-test-suite .
docker run --rm --name coding-gateway-test-regression --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite python -m unittest discover -s tests -p test_gateway.py -k 'test_mixed_keepalive_request_framing' -v
docker run --rm --name coding-gateway-test-logging --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite python -m unittest discover -s tests -p test_gateway.py -k 'test_websocket_handshake_logs_do_not_leak_query' -v
```

构建 exit 0；两个回归分别 exit 1：空 GET 上游意外收到 `Transfer-Encoding: chunked`；真实 Uvicorn WS 握手 logger 输出包含测试 canary query。这些是修复前的预期红灯。

修复后完整套件命令与退出状态：

```sh
docker build --target test -t coding-gateway-test-suite .
docker run --rm --name coding-gateway-test-suite --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite
docker build --target production -t coding-fleet-gateway:1.0 .
docker ps -a --filter name=coding-gateway-test- --format '{{.Names}} {{.Status}}'
```

以上各命令均 exit 0。结果：**15 tests / 20.387s / OK**；清理检查为空。工具执行将构建与依赖测试用 `&&` 串联，整体同样 exit 0。

新增覆盖：

- `test_mixed_keepalive_request_framing`：同一上游 TCP 连接连续三轮 GET、已知长度 JSON POST/PATCH、HEAD、空 POST、未知长度 PUT 与 SSE；验证方法相应的 Content-Length/Transfer-Encoding、完整 body 与事件，不允许通过换连接掩盖 framing 问题。
- `test_declared_body_length_is_enforced`：ASGI 请求体分块与声明长度一致性、零长度、缺省无 body、合法未知长度、过长/过短、超限、重复长度、CL/TE 冲突、非法长度。
- `test_websocket_handshake_logs_do_not_leak_query`：真实 WS 接受/拒绝握手触发 Uvicorn logger，stdout/stderr 两个 handler 输出均无 query canary，同时 ERROR 诊断保留。

当前构建产物：

- 测试镜像：`sha256:a64e3487d578b894db187e4cb4f56e52665846eba97787a40cb462d524b3c928`
- 生产镜像 `coding-fleet-gateway:1.0`：`sha256:f4a322c61a2f2885f2a31a51906ea237948f19b73f44145e8fd6176421ffb8b1`

真实 OpenChamber parsed-body replay 的 Transfer-Encoding 清理由 runtime 负责人并行处理。这里的协议回归不代替主负责人随后重跑的完整 Compose/Chromium E2E；未修改外部验收脚本或产物。

## 前次版本：评审修复验证

工作目录：`/Users/ykai/void/platform/gateway`。

本次修复后的 Python 测试两轮均 exit 0：首次 `12 tests / 17.039s / OK`；调整 CSP 测试夹具后最终 `12 tests / 19.818s / OK`。最终命令按以下顺序用 `&&` 执行，整体及各子命令均 exit 0：

```sh
docker build --target test -t coding-gateway-test-suite .
docker run --rm --name coding-gateway-test-suite --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite
docker build --target production -t coding-fleet-gateway:1.0 .
```

新增测试：

- `test_quota_only_preserves_env_and_explicit_clear`：先设置秘密变量，配额更新向 controller 省略 env 且保留秘密，显式空对象清空，null 拒绝，秘密不回显。
- `test_stats_authorization_redaction_cache_and_unknown_release`：本人/管理员授权、匿名/跨用户拒绝、白名单指标、未知值保留、十秒缓存、release 的 null/空字符串保真。
- `test_bridge_html_identity_gzip_csp_and_bounded_decoding`：首页 identity/gzip、CSP header/meta 与原脚本保留、编码/长度/校验头修正、压缩后超限拒绝、其他 HTML 不注入、独立会话探测 200/401 与无 CSRF 泄漏。

实际交付的 `gateway/bridge.js`、`gateway/ui.js` 在容器内 Node VM 执行，通过受控 DOM/fetch 验证：确认 401 才跳转、网络错误/403/500 重试、五秒间隔、防止重复轮询、表单默认省略 env/勾选替换/显式清空、release 与 enforcement 未知状态文案。命令 exit 0：

```sh
docker run --rm --name coding-gateway-test-browser-logic --network none --read-only --cap-drop ALL --security-opt no-new-privileges --cpus 1 --memory 256m --memory-swap 256m --pids-limit 64 --user 1000:1000 --mount type=bind,src=/Users/ykai/void/platform/gateway,dst=/app,readonly --workdir /app --entrypoint node coding-fleet-runtime:1.0 tests/browser_logic.cjs
```

执行前 `docker image inspect coding-fleet-runtime:1.0 --format '{{.Id}}'` exit 0，返回 `sha256:b236f2190504d5fb50b66d3d4513cd5df325ba55486e81f709b0e0920a107b19`。仅使用其中 Node 可执行文件，覆盖 runtime entrypoint，不启动应用或修改镜像。

此前两次尝试以下 Node 独立镜像命令均因 Docker registry auth EOF 失败，测试未启动；随后使用已有 runtime 镜像成功执行上述测试：

```sh
docker run --rm --name coding-gateway-test-browser-logic --network none --read-only --cap-drop ALL --security-opt no-new-privileges --cpus 1 --memory 128m --memory-swap 128m --pids-limit 64 --user 1000:1000 --mount type=bind,src=/Users/ykai/void/platform/gateway,dst=/app,readonly --workdir /app node:22.15.0-alpine node tests/browser_logic.cjs
```

当前构建产物：

- 测试镜像：`sha256:abe58d099c1a2b0cdd0e3ab4e59e108c49e149ad3ab84b9f8f6b990ae2534de5`
- 生产镜像 `coding-fleet-gateway:1.0`：`sha256:89888d9436cee2b2a2462fad9735c203141562ad98faea5f258649d82b50ee15`

测试边界：HTTP/SSE/WS 为真实 TCP 协议；业务后端为契约替身。JavaScript 为实际脚本的受控 DOM/fetch 执行，未将其表述为真实浏览器的 CSP/cookie/页面渲染验收。主集成继续验证实际 OpenChamber 页面及 TLS。

## 初次交付：执行命令与退出状态

工作目录 `/Users/ykai/void/platform`：

| 精确命令 | exit | 结果 |
|---|---:|---|
| `docker version` | 0 | Docker client/server 29.4.0，OrbStack |

以下工作目录均为 `/Users/ykai/void/platform/gateway`：

| 精确命令 | exit | 结果 |
|---|---:|---|
| `docker build --target base -t coding-gateway-test-base .` | 0 | 首次完整安装固定版本依赖；构建内 `pip check` 通过 |
| `docker build --target test -t coding-gateway-test-suite .` | 0 | 首轮测试镜像构建 |
| 下方完整测试命令 | 0 | 首轮 8 项通过，11.342 秒 |
| `docker build --target test -t coding-gateway-test-suite .` | 0 | 最终测试镜像构建 |
| 下方完整测试命令 | 0 | 最终 9 项通过，13.565 秒 |
| `docker build --target production -t coding-fleet-gateway:1.0 .` | 0 | 生产镜像构建 |
| `docker ps -a --filter name=coding-gateway-test- --format '{{.Names}} {{.Status}}'` | 0 | 空输出，测试容器均已清理 |

完整测试命令（两次相同）：

```sh
docker run --rm --name coding-gateway-test-suite --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite
```

工具执行时，将依赖步骤用 `&&` 连在同一命令中：首轮为测试构建及测试；最终为测试构建、测试、生产构建。两个命令整体均 exit 0，因此上述每个子命令均成功。测试没有失败重试记录；第二轮增加登录挑战重放、JSON 边界和 SQLite 重开验证，并复测后续实现修订。

## 初次交付测试

`tests/test_gateway.py`：

1. `test_internal_bearer_and_error_redaction`
2. `test_admin_lifecycle_release_and_secrets`
3. `test_failed_login_challenge_replay_and_json_bounds`
4. `test_host_origin_csrf_and_admin_boundaries`
5. `test_idle_sse_and_websocket_cancel_on_logout_reset_disable`
6. `test_session_hash_persistence_and_expiry`
7. `test_single_login_private_cookie_sanitization_and_restart`
8. `test_upload_limits_backpressure_and_no_write_replay`
9. `test_websocket_origin_and_ssrf_rejection`

结果：`Ran 9 tests in 13.565s — OK`。Uvicorn 当前固定版本的入站 WS 实现发出 websockets legacy 弃用提示；测试无失败。出站代理采用 `websockets.asyncio.client`。

测试网络完全限于单个测试容器的 loopback，DNS 重定向仅存在于测试 fixture。HTTP/SSE/WS 均是真实协议连接；OpenChamber 及 controller 业务服务是契约替身。controller Bearer client 另有 MockTransport 测试。未把这些结果表述为真实 OpenChamber、浏览器、TLS 或目标 Linux 配额验收。

## 初次交付构建产物

- Python 基础镜像固定 digest：`sha256:56a11364ffe0fee3bd60af6d6d5209eba8a99c2c16dc4c7c5861dc06261503cc`
- 最终测试镜像 ID：`sha256:99e3e6365a3c5426a0ed09736fce3993b6b84d97d7c9a39788d7b02877cd67db`
- 生产镜像 `coding-fleet-gateway:1.0` ID：`sha256:fe81d01cceb8fae1d5bd4cc30f3a342a217be746693aaaf4af02cc47148644fc`

测试容器使用 `--rm` 清理。未创建 Docker 网络或卷；未执行 prune、删除其他资源或创建 Git commit。集成输入与已知剩余项见 `README.md` 的“集成边界与待验收项”。
