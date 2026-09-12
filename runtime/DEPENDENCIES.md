# 固定依赖与构建来源

| 项目 | 固定输入 |
|---|---|
| OpenChamber | `https://github.com/openchamber/openchamber.git`，提交 `111c4bf9d18618944fb17ac4a90c30ea4bdb31f7`，应用版本 1.23.0 |
| 本地上游补丁 | `patch-openchamber.mjs`：proxy.js 的 parsed-body replay 移除 Transfer-Encoding 后设置 Content-Length；原文 hash、精确 diff 和测试见 FRAMING-PATCH.md |
| OpenCode | npm `opencode-ai@1.18.30`，`/opt/opencode`；运行时验证实际 `--version` |
| Node | `22.22.0`，`.node-version` + package engines；官方镜像 digest 见 Dockerfile |
| npm | Node 22 官方固定镜像内置 `10.9.4`；直接复制，避免安装 Debian npm 的完整依赖树 |
| Bun | `1.3.14`，官方镜像 digest 见 Dockerfile；Web 依赖使用固定源码的 bun.lock |
| 新适配器依赖 | `ajv@8.20.0`、`ajv-formats@3.0.1`、`jsonc-parser@3.3.1`、`yaml@2.9.0`，package-lock.json 固定所有解析版本和 npm integrity |
| Python | 通过固定 Debian snapshot 安装系统 `python3`，供用户开发；适配器本身不依赖 Python |
| 系统包 | Debian trixie + trixie-updates + trixie-security，snapshot `20260901T000000Z`，签名校验启用、仅关闭过期索引时间限制 |
| cloudflared | 官方固定 digest，见 Dockerfile |
| Dockerfile frontend | 固定官方 digest，见 Dockerfile 首行 |

应用目录 `/opt/openchamber`，OpenCode `/opt/opencode`，适配器与新依赖 `/opt/coding-fleet`。sudo / Docker 客户端或 daemon 均未安装。

`config.schema.json` 是 2026-09-12 下载并随本实现固定的官方 `https://opencode.ai/config.json` 快照，SHA-256：

```text
e8cb6e287a3852ee3403f4803be5ad6b19db94948037eaa9672125c333427922
```

schema 不在构建/启动时联网更新。模型枚举引用按原生 OpenCode 的任意字符串语义解析，允许个人 provider/model 和变量占位符；不以 models.dev 当前模型目录限制用户。官方编辑器 schema 并不是从 npm 二进制中提取的完整运行时 schema：实际固定二进制 debug config 与托管服务测试覆盖本实现使用的配置形状，后续升级需同时复核兼容性。

技能时序的一手源码（均固定 `v1.18.30`）：

- `https://github.com/anomalyco/opencode/blob/v1.18.30/packages/opencode/src/project/bootstrap.ts`
- `https://github.com/anomalyco/opencode/blob/v1.18.30/packages/opencode/src/plugin/index.ts`
- `https://github.com/anomalyco/opencode/blob/v1.18.30/packages/opencode/src/skill/index.ts`
- `https://github.com/anomalyco/opencode/blob/v1.18.30/packages/opencode/src/config/config.ts`
- `https://github.com/anomalyco/opencode/blob/v1.18.30/packages/opencode/src/skill/discovery.ts`

生产默认路径已完整构建，使用上述 snapshot 和 npm。snapshot 的 apt 下载使用 HTTP 引导安装 CA，始终保留 Debian InRelease/包签名链验证；GitHub/npm 访问使用 HTTPS。最终镜像 ID 与验证记录见 `VALIDATION.md`。
