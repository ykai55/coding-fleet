# 固定依赖与构建来源

| 项目 | 固定输入 |
|---|---|
| OpenChamber | `https://github.com/openchamber/openchamber.git`，`30c70496a5ca0105e04e60a783964576973edc8f`（2.8.0） |
| OpenCode | npm `@opencode/cli@2.3.2`，安装至 `/opt/opencode` |
| Node / npm | 官方 Node `24.14.0` 镜像及内置 npm `11.9.0` |
| Bun | `1.4.4`，固定上游 bun.lock 和原生 patchedDependencies |
| 适配器 | `ajv@8.20.0`、`ajv-formats@3.0.1`、`jsonc-parser@3.3.1`、`yaml@2.9.0` |
| 系统包 | Debian trixie / updates / security，snapshot `20261020T000000Z` |
| cloudflared / Dockerfile frontend | 官方固定 digest，见 Dockerfile |

基础镜像 digest 见 Dockerfile。安装阶段保留 Debian 签名验证；GitHub/npm 使用 HTTPS。

`config.schema.json` 合并保留的 V1 编辑器 schema 与 `@opencode/schema@2.3.2` 的 `Config.Info` JSON Schema，接受现有公共发布及 V2 原生配置。V2 定义由 `effect@4.1.0` 导出，不从 V1 的在线编辑器 schema 推断。重生成：

```sh
node generate-schema.mjs /absolute/path/to/node_modules
```

该 node_modules 需包含上述固定的 `@opencode/schema` 与 Effect。schema 随仓库固定，实例启动无需联网获取。配置验证之外仍需真实 OpenCode 集成验证。

技能插件采用 V2 `setup` / `ctx.skill.transform`，模型限制采用只读系统配置的 `provider.use` 策略。参考：

- https://opencode.ai/v2/docs/migrate-v1
- https://opencode.ai/v2/docs/build/plugins
- https://opencode.ai/v2/docs/policies
- https://github.com/openchamber/openchamber/blob/v2.8.0/packages/docs/content/docs/security.mdx

OpenChamber 2.8.0 已包含双 framing 修复。服务端自 2.7.3 起为 TypeScript 源码，`patch-openchamber.mjs` 在 `build:web` 前校验固定 `packages/web/server/lib/opencode/proxy.ts` 的 SHA-256：`240ea26298da26081542fd11f15c6fa4222d1c0bdb3f9459358990552b4e2926`，再补上空 JSON 对象的 chunked 回放；详见 `FRAMING-PATCH.md`。