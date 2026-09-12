# OpenChamber parsed-body HTTP framing 补丁

## 修改范围

固定源码：OpenChamber `111c4bf9d18618944fb17ac4a90c30ea4bdb31f7` 的
[`packages/web/server/lib/opencode/proxy.js:360–365`](https://github.com/openchamber/openchamber/blob/111c4bf9d18618944fb17ac4a90c30ea4bdb31f7/packages/web/server/lib/opencode/proxy.js#L360-L365)。

实际应用的完整 diff 只有一行：

```diff
   const replayParsedBody = (proxyReq, req) => {
     const body = serializeParsedBody(req, proxyReq);
     if (!body) return;
+    proxyReq.removeHeader('transfer-encoding');
     proxyReq.setHeader('content-length', String(body.length));
     proxyReq.write(body);
   };
```

body 已经被序列化成 Buffer，可以准确计算字节数；回放时先移除原请求的 Transfer-Encoding，再设置唯一的 Content-Length。序列化算法、未解析的流式 body 和 GET/HEAD 分支沿用固定上游源码。

安装脚本为 `patch-openchamber.mjs`。Dockerfile 在公共 runtime 阶段、应用文件已经复制完成后执行它，因此默认 production-base 和自定义 BASE_IMAGE 都应用相同补丁。修改位于镜像内 `/opt/openchamber`；不编辑 scratch checkout，不修改其他 owner 文件，也不需要重新编译 Web。

构建严格检查整个 proxy.js 的 SHA-256 和唯一精确片段：

| 状态 | SHA-256 |
|---|---|
| 固定上游原文 | `392f690f1f9c4ccfd41399f36467ed41098cf934775b60e09a5bd190fbe22dd2` |
| 单行补丁后 | `51537a9ea7ee78ba52b70d3a62815fe6d162a818fd2fb5d693207d1d98a173f5` |

源码缺失、片段缺失、额外内容或其他漂移都会抛错，使 Docker RUN 失败。缓存镜像如果已经含有这个精确补丁，可以幂等验证；对补丁前/后文件的任何其他漂移均拒绝。

## 验证与命令

以下命令 **workdir 均为 `/Users/ykai/void/platform/runtime`**。

### 生产路径

```sh
docker build -t coding-fleet-runtime:1.0 .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
  --entrypoint node --workdir /opt/coding-fleet coding-fleet-runtime:1.0 \
  --test tests/proxy-patch.test.mjs
bash test-framing.sh
```

全部退出 **0**。生产默认路径复用此前完整构建成功的固定源码/Web 层，仅构建安装补丁与测试的新层。

最终 tag：`coding-fleet-runtime:1.0`，image ID：

```text
sha256:08d88adb0f14c753901f7fc0b9e615f782eff8f73a59d7c872011d4842f0fc39
```

### 缓存 BASE_IMAGE 路径

```sh
docker build --build-arg BASE_IMAGE=void-image-openchamber:smoke-v3 \
  -t coding-fleet-runtime:framing-cache-test .
docker run --rm --network none \
  --mount type=bind,source=/Users/ykai/void/platform/runtime/tests/proxy-patch.test.mjs,target=/opt/coding-fleet/tests/proxy-patch.test.mjs,readonly \
  --entrypoint node --workdir /opt/coding-fleet coding-fleet-runtime:framing-cache-test \
  --test tests/proxy-patch.test.mjs
```

构建与最终测试均退出 **0**，确认相同 patched proxy.js hash。临时 tag 验证后已删除。

### 精确补丁与严格 parser 回归：2/2 通过

`tests/proxy-patch.test.mjs` 验证：

1. 实际安装文件与原文之间仅有该行插入；幂等处理成功；原文/补丁后文件漂移、预期片段变化都拒绝。
2. 从实际 proxy.js 提取原样 replay helper，在已经解析成 Buffer 的边界提供 UTF-8 fixture，使用真实 Node ClientRequest 和严格 HTTP server parser：
   - 原 helper 保留 TE 并新增 CL：**400，HPE_INVALID_CONTENT_LENGTH**。
   - 补丁 helper：**200**，服务器只收到 CL，字节长度和 UTF-8 body 完全一致。

这是稳定验证 framing 根因的测试；不依赖完整应用每次都复现间歇 400。

### 真实 OpenChamber + 托管 OpenCode 回归

`test-framing.sh` 创建唯一名称容器和匿名持久 home，启动真实应用，先用假 UI password 完成认证。`tests/framing.mjs` 使用单个 `http.Agent({keepAlive:true,maxSockets:1})`，明确发送 TE=chunked、分两次写入真实 JSON 字节，断言发送端没有 Content-Length。

最终运行的 3 轮请求全部返回 **200**：

- chunked `POST /api/session`，含 UTF-8 title。
- 同连接 `GET /api/session/<id>`，校验 title。
- chunked `PATCH /api/global/config`，写入假 model。
- 同连接 `GET /api/global/config`，校验写入值。
- chunked `POST /api/session`，合法空对象 `{}`。
- 不声明 JSON body 的无 body `POST /api/session`。
- 同连接 `GET /api/session`。

随后同连接 SSE `GET /api/event` 返回 **200** 并实际收到 `server.connected`。认证之后直至 SSE 的请求均断言 `reusedSocket=true` 且本地 TCP port 一致。关闭无限 SSE 后，新连接的配置 GET 同样为 200。

最终摘要：

```text
AUTHENTICATED CHUNKED / KEEP-ALIVE / SSE REGRESSION PASSED
```

所有请求直接针对隔离 runtime；没有调用模型，没有经过 Gateway，因此整个平台两跳验收仍由主负责人复跑。

## 开发探针边界

- 一次直接探测未打补丁的完整应用也全部通过，与整体验收报告所述的间歇性相符；未把该探针当作稳定负例。稳定原版 400 → 补丁 200 证据来自上述真实 helper + 严格 parser 测试。
- 最初测试将零字节 body 声明为 application/json，收到 400；合法空 JSON 用 `{}`，无 body 请求独立测试。最终套件覆盖这两种有效输入。
- 严格 parser 测试最初写死了另一 Node parser 错误枚举，断言失败；实际枚举为 HPE_INVALID_CONTENT_LENGTH，最终断言 parser 拒绝和 400/200 行为，不绑定跨版本枚举名称。

## 清理

`docker ps -a --filter name=fleet-framing-test-` 最终为空。测试容器与匿名卷由 `docker rm -f -v` 清理；缓存分支测试 tag 已删除。无宿主端口发布、无真实凭据、无模型调用。`bash -n test-framing.sh` 退出 0。保留生产 tag 供主集成使用。
