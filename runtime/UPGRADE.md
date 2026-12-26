# OpenChamber / OpenCode 升级流程

适用于替换 OpenChamber 固定提交、OpenCode CLI 及配套 Node/Bun 版本。平台账号、公共发布和用户 home 不属于升级输入；升级只替换镜像和运行版本。

原则：固定输入、先候选后生产、逐台重建、保留 home、保留旧镜像回退。不要在运行中的容器里直接升级程序。

## 维护的 OpenChamber 差异

| 类型 | 数量 | 内容 |
|---|---|---|
| 源码补丁 | 1 个文件、1 处条件 | `packages/web/server/lib/opencode/proxy.ts` 的 chunked 空 JSON 对象回放，编译前应用，见 `patch-openchamber.mjs` |
| 构建配置覆盖 | 1 个 | `vite.config.ts` 复用上游配置，注入默认简体中文并关闭 `reportCompressedSize`；不是源码补丁 |
| 平台集成 | 若干文件 | `index.js`、`platform-plugin.js`、`platform-auth.mjs`、`enterprise-policy.json`、`model-policy.json`；通过配置/插件加载，不修改 OpenChamber 源码 |

没有其他 `sed`、补丁文件或源码替换。Dockerfile 只固定版本、选择构建产物和安装运行依赖。

## 0. 准备与回退点

记录当前状态，并把现有镜像打成回退标签：

```bash
cd /home/kai/src/coding-fleet
date +%Y%m%d
docker image inspect coding-fleet-runtime:1.0 coding-fleet-gateway:1.0 \
  coding-fleet-controller:1.0 coding-fleet-codex:1.0 \
  --format '{{.RepoTags}} {{.Id}}'

docker tag coding-fleet-runtime:1.0 coding-fleet-runtime:pre-<version>-<date>
docker tag coding-fleet-gateway:1.0 coding-fleet-gateway:pre-<version>-<date>
docker tag coding-fleet-controller:1.0 coding-fleet-controller:pre-<version>-<date>
docker tag coding-fleet-codex:1.0 coding-fleet-codex:pre-<version>-<date>
```

同时记录当前发布 ID、实例 ID、健康状态和会话数量。升级证据写入 `test-results/openchamber-<version>-<date>/`，该目录不提交 Git。

如果目标版本可能改变配置 schema 或持久状态格式，先做一致性备份：Gateway `/data`、Controller 的 `controller/`、`releases/`、`credentials/`，以及每个用户 home。备份和恢复必须成组进行。

## 1. 确定目标版本

先确认以下输入，不要只升级其中一个：

- OpenChamber 的 release/tag 和完整 commit。
- 与该版本配套的 OpenCode CLI 版本，以及 `@opencode/schema`、`effect` 版本。
- 上游要求的 Node、Bun 版本。
- 上游变更中与认证 cookie、配置 schema、插件 API、企业模式、HTTP framing 相关的部分。

OpenChamber 与 OpenCode 通过 HTTP API 协作，版本不匹配可能表现为页面正常但会话、模型或终端失败。以整套组合验证，不要只验证页面能打开。

## 2. 更新固定输入

| 文件 | 需要同步的内容 |
|---|---|
| `runtime/Dockerfile` | OpenChamber commit、`@opencode/cli` 版本、Node/Bun 镜像、cloudflared 和 Dockerfile frontend digest |
| `runtime/.node-version` | Node 版本 |
| `runtime/package.json` | `engines.node` |
| `runtime/DEPENDENCIES.md` | OpenChamber、OpenCode、Node/Bun、Debian snapshot、schema 来源 |
| `runtime/debian.sources` | 仅当系统包 snapshot 需要变化 |
| `runtime/config.schema.json` | 由目标 OpenCode 重新生成，见下一步 |
| `runtime/patch-openchamber.mjs` | 仅在复核 framing 补丁后更新哈希或补丁 |
| `runtime/vite.config.ts` | 仅当 Web 构建入口或语言注入方式变化 |

生产构建必须使用固定 commit 和固定版本；`BASE_IMAGE` 只用于本地快速迭代，不能替代对固定输入的验收。

## 3. 兼容性检查（阻断项）

### Framing 补丁

构建时 `patch-openchamber.mjs` 在 `build:web` 前校验 `packages/web/server/lib/opencode/proxy.ts` 的完整 SHA-256，并直接修改源码；服务端编译产物位于 `packages/web/build`。哈希不一致时构建必须失败，不能绕过。

先查看上游是否已修复 chunked 空 JSON 对象：

- 已修复：移除本地补丁，更新 `FRAMING-PATCH.md` 和回归测试。
- 行为变化：复核替换逻辑，更新哈希，并补真实 HTTP 回归。
- 无关变化：仍要确认目标文件内容，再更新哈希。

### 配置 schema

从目标版本安装 schema 依赖后重新生成：

```bash
tmp=$(mktemp -d)
npm install --prefix "$tmp" @opencode/schema@<version> effect@<version>
node runtime/generate-schema.mjs "$tmp/node_modules"
rm -rf "$tmp"
```

检查 diff 是否仍保留旧公共发布和 V2 原生格式。schema 通过不代表真实 OpenCode 接受该配置，仍需下面的集成测试。

### 平台集成

逐项核对上游是否改变：

- OpenChamber 包布局：`packages/web/server`、`packages/web/dist`、`packages/sdk`、`packages/web/bin`。
- 健康检查字段：`isOpenCodeReady`、`openCodeRunning`。
- Gateway 使用的 `/auth/session`、会话 cookie 命名、`/api/model`、`/api/provider`、SSE 和终端 WebSocket。
- `platform-plugin.js` 使用的 V2 `setup` / `ctx.skill.transform`。
- `platform-auth.mjs` 使用的原生 credential API。
- `enterprise-policy.json`、`model-policy.json` 与上游企业模式 schema。

任何一项变化都要同步修改对应模块和测试，不能只调 Runtime。

## 4. 构建候选镜像

```bash
docker build -t coding-fleet-runtime:candidate-<version> runtime
```

构建机必须存在 `runtime/secrets/lllw_deploy_key` 和 `runtime/secrets/lllw_known_hosts`；它们是本机构建输入，被 Git 忽略。缺失时 Docker build 会失败。构建日志必须通过 OpenChamber commit 校验、OpenCode 版本校验和 framing 哈希校验。

## 5. 测试门槛

Runtime 单元和镜像测试：

```bash
docker run --rm --network bridge --cap-drop ALL --security-opt no-new-privileges \
  --entrypoint npm --workdir /opt/coding-fleet \
  coding-fleet-runtime:candidate-<version> test

cd runtime
IMAGE=coding-fleet-runtime:candidate-<version> bash test-image.sh
IMAGE=coding-fleet-runtime:candidate-<version> bash test-framing.sh
```

企业模式与凭据测试：

```bash
docker run --rm --user 0:0 --entrypoint node \
  coding-fleet-runtime:candidate-<version> /opt/coding-fleet/tests/enterprise.mjs
docker run --rm --user 0:0 -e FLEET_TEST_LEGACY=1 --entrypoint node \
  coding-fleet-runtime:candidate-<version> /opt/coding-fleet/tests/enterprise.mjs
```

Gateway 和 Controller 即使没有改代码，也要验证协议兼容：

```bash
docker build -f gateway/Dockerfile --target test -t coding-gateway-test-suite .
docker run --rm --name coding-gateway-test-suite --network none --read-only \
  --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges \
  --cpus 2 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite

cd controller
docker build --target test -t coding-fleet-controller-test:local .
docker run --rm --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  --cap-drop ALL --cap-add CHOWN --security-opt no-new-privileges \
  --memory 512m --memory-swap 512m --pids-limit 128 \
  coding-fleet-controller-test:local python -m pytest -q -p no:cacheprovider
bash run-smoke.sh
```

完整端到端验收使用假凭据，不调用付费模型：

```bash
cd /home/kai/src/coding-fleet
# tests/run.sh 固定使用 coding-fleet-runtime:1.0；先保留回退标签，再让候选占用该标签。
docker tag coding-fleet-runtime:candidate-<version> coding-fleet-runtime:1.0
docker build -f gateway/Dockerfile --target production -t coding-fleet-gateway:1.0 .
docker build --target production -t coding-fleet-controller:1.0 controller
docker build -t coding-fleet-codex:1.0 codex-broker
bash tests/run.sh
```

验收结果必须为 0 个 FAIL，并确认清理证据。记录实际运行的镜像 ID；仅看标签不能证明测试使用了候选镜像。

## 6. 部署

先更新控制面：

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait
```

生产环境把 `compose.dev.yaml` 换成 `compose.xfs.yaml`。

Runtime 不是 Compose service。如果镜像标签变化，先更新 `.env` 的 `INSTANCE_IMAGE`，再重建 Controller 使其加载新设置。继续使用 `coding-fleet-runtime:1.0` 时无需改 `.env`。

已有用户实例使用“重建”，不是“重启”：

- 重启：同一容器 stop/start，不更换镜像。
- 重建：使用当前镜像和期望环境变量创建新容器，保留 home。

逐台重建，等待 healthy 后再处理下一台。`docker compose down` 不会停止 Controller 动态创建的用户容器，不要用它代替实例生命周期操作。

## 7. 验收

至少验证：

- `/fleet/health` 返回 200，登录和管理页面可用。
- OpenChamber 页面、模型列表、一次真实模型流（或假上游流）、终端 WebSocket。
- Runtime 的 `applied_release` 是预期版本。
- 企业模式仍拒绝个人供应商接入，配置 API 不返回平台密钥。
- 每个实例的会话数量和升级前一致，抽查会话可读取。
- `/tmp` 仍为 noexec，`/run/opencode-tmp` 可按预期执行。
- 记录镜像 digest、测试退出码、实例 ID 和健康状态。

公网入口存在时，额外验证 `/fleet/health`、登录页和长连接。

## 8. 回退

按失败阶段选择：

- 尚未重建实例：把 `.env` 的 `INSTANCE_IMAGE` 改回旧标签，重建 Controller。用户数据未变。
- 已重建实例：用旧镜像标签重建实例。home 会保留，但新版本写入的配置或会话格式未必能被旧版本读取。
- 配置 schema 或持久数据不兼容：按准备阶段的一致性备份成组恢复，不要只恢复账号数据库或只恢复 home。

旧镜像标签至少保留到新版本完成一轮实际使用验证。回退后重新执行健康、会话和模型检查。

## 9. 每周自动升级

每周一 05:00（Asia/Shanghai）由 OpenChamber 定时任务执行。目标是跟随最新 stable tag；没有新版本时直接结束，不重建任何服务。

版本检测示例：

```bash
current_commit=$(sed -n 's/.*git fetch --depth 1 origin \([0-9a-f]\{40\}\).*/\1/p' runtime/Dockerfile)
latest_tag=$(git ls-remote --tags --refs https://github.com/openchamber/openchamber.git \
  | sed 's#.*refs/tags/##' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -1)
latest_ref=$(git ls-remote https://github.com/openchamber/openchamber.git \
  "refs/tags/${latest_tag}")
latest_commit=$(git ls-remote https://github.com/openchamber/openchamber.git \
  "refs/tags/${latest_tag}^{}" | cut -f1)
# 轻量 tag 没有 peeled ref，直接使用 tag 指向的 commit。
[ -n "$latest_commit" ] || latest_commit=$(printf '%s\n' "$latest_ref" | cut -f1)
```

`current_commit` 与 `latest_commit` 相同即无需升级。

自动执行约束：

- 定时任务运行在本机 OpenChamber，使用本地默认模型；LLLW 等 Fleet 平台供应商只在开发机实例内可用。
- 只接受 `vX.Y.Z` 形式的 stable tag，不跟随 canary 或 prerelease。
- 先完成准备与回退点，再开始候选构建。
- 自动任务在临时副本中修改版本固定点、patch 哈希和 schema，候选构建与测试都在副本完成；只有部署成功后，才把同样的固定点写回仓库。失败时仓库保持原状。
- 版本固定点、patch 哈希和 schema 可以自动更新，但必须通过本文件的兼容性检查。
- 以下情况必须停止并保留当前版本，不做部署：`proxy.ts` 目标行不存在或出现多次、schema diff 非预期、测试失败、Gateway/认证契约不兼容、需要修改平台安全策略才能通过。
- 不得为通过测试而跳过测试、放宽企业策略或修改断言。
- 部署前必须通过 Runtime 测试和完整 E2E；部署先选一台实例，验证健康、会话和模型后再处理其余实例。
- 任一步失败都回滚到升级前的镜像标签，并重新验证健康与会话。
- 证据写入 `test-results/openchamber-auto-<date>/`，包含版本、镜像 ID、测试退出码、实例和会话检查结果。
- 不提交或推送 Git，除非任务明确要求。

任务结果至少报告：旧版本、新版本、测试结论、已升级实例、回滚状态、未解决风险和证据路径。

## 10. 已知缺口

- 版本号仍分散在 Dockerfile、`.node-version`、`package.json` 和 `DEPENDENCIES.md`，没有自动一致性检查。
- `tests/run.sh` 固定使用 `coding-fleet-runtime:1.0`，候选镜像需要先占用该标签；回退标签必须提前保存。
- 上游 changelog 和兼容性判断仍需人工完成，不能只看构建成功。
- 完整验收不覆盖生产 XFS 配额、目标架构、真实 TLS 和真实供应商凭据。

本文件是可复用流程；`UPGRADE-V2.md` 保留 2026-10 那次升级的实际结果和镜像摘要。
