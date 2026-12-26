# HTTP 请求体 framing

固定的 OpenChamber 2.8.0（`30c70496a5ca0105e04e60a783964576973edc8f`）已在上游修复 `packages/web/server/lib/opencode/proxy.ts` 的 `replayParsedBody`：序列化 body 回放前移除 `Transfer-Encoding`，再按 UTF-8 字节数设置 `Content-Length`。无已解析 body 时，只有请求已经携带 Content-Length 才移除 Transfer-Encoding，保留未知长度流的 framing。

`patch-openchamber.mjs` 在 `build:web` 编译前核验上游完整源码 SHA-256：

```text
240ea26298da26081542fd11f15c6fa4222d1c0bdb3f9459358990552b4e2926
```

本地补丁保留未知长度请求中的已解析空 JSON 对象。上游按 `hasParsedBodyValue({}) === false` 和缺少 Content-Length 判断无请求体，会丢失 chunked `{}`，导致 V2 返回 `Expected object`。判断空 body 时同时要求请求未使用 Transfer-Encoding，随后交给上游回放逻辑重新计算长度。

服务端自 OpenChamber 2.7.3 起以 TypeScript 源码存放，运行文件由构建生成到 `packages/web/build`。补丁因此作用于编译前源码，运行镜像不再改写构建产物。

`tests/proxy-patch.test.mjs` 从编译产物提取真实 helper，使用 Node HTTP 服务验证中文 JSON framing。`test-framing.sh` 验证真实认证代理的 UTF-8 chunked 请求、空 JSON 对象、keep-alive 与 SSE；没有请求体的 session 创建按 V2 契约返回400。源码漂移必须先复核再更新 hash。