# Coding Fleet 管理前端

React 19、TypeScript、MUI 7、React Router 与 Vite 单页应用。构建产物固定使用 `/fleet/` base，输出 `dist/index.html` 和 `dist/assets/*`，由 Gateway 在同源路径下提供。

## 架构

- `src/api.ts`：同源 JSON API、CSRF 写请求与统一错误边界。凭据从不进入浏览器持久存储。
- `src/DraftContext.tsx`：全局单份公共草稿、显式 revision CAS 保存、保存期间继续编辑的数据保护、冲突/跨标签页提示及离页保护。未保存内容仅在当前页面内存中跨路由保留。
- `src/pages/ConfigPages.tsx`：Provider、MCP、规则、Agent 与命令的结构化编辑器。更新目标字段时保留未知 OpenCode 字段。
- `src/pages/SkillsPage.tsx`：目录/ZIP 导入、文件树、UTF-8/二进制预览、执行位、增删和重命名。
- `src/pages/ReleasesPage.tsx`：完整 JSON 导入导出、草稿预览、通过 `POST /fleet/api/draft/publish` 原子发布、历史版本载入与激活。
- `src/auth.ts`：登录/退出时清理应用 storage、cache、IndexedDB 与 service worker；不会尝试清理 HttpOnly 平台认证 cookie。

## 固定工具链

Node 版本由 `.node-version` 固定为 `22.22.0`，依赖由 `package-lock.json` 固定。无需宿主机安装 Node：

```sh
docker run --rm --network none --mount "type=bind,src=$PWD,dst=/app" --workdir /app node:22.22.0-bookworm-slim npm run typecheck
docker run --rm --network none --mount "type=bind,src=$PWD,dst=/app" --workdir /app node:22.22.0-bookworm-slim npm run test
docker run --rm --network none --mount "type=bind,src=$PWD,dst=/app" --workdir /app node:22.22.0-bookworm-slim npm run build
```

首次生成依赖目录或更新 lock 时允许网络：

```sh
docker run --rm --mount "type=bind,src=$PWD,dst=/app" --workdir /app node:22.22.0-bookworm-slim npm ci
```

也可通过 `docker build -t coding-fleet-admin .` 执行安装、类型检查、测试和生产构建。Gateway 的最终 Dockerfile 以仓库根目录为 build context，并复制本目录进行前端构建。
