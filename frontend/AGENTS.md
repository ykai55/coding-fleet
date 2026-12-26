# Frontend：管理后台

本目录负责 React + TypeScript + MUI 单页应用。它只调用 Gateway 的同源 API，不连接 Controller 或 Docker，不承担最终权限判定。

## 入口与页面组织

| 文件 | 作用 |
|---|---|
| `src/main.tsx`、`src/theme.ts` | 应用挂载、主题与组件视觉约定 |
| `src/App.tsx` | 获取当前账号、React Router、懒加载页面和可见页面范围 |
| `src/Shell.tsx` | 桌面侧栏、移动抽屉、全局草稿操作、账号和退出入口 |
| `src/api.ts` | 同源请求、内存中的 CSRF token、错误与认证失效处理 |
| `src/auth.ts` | 登录/退出时清理应用浏览器状态，不处理 HttpOnly cookie |
| `src/DraftContext.tsx`、`src/draft.ts` | 草稿加载、编辑、保存、并发冲突及保存期间的数据保护 |
| `src/publish.ts` | 绑定 revision 的发布请求 |
| `src/accountState.ts` | 账号详情请求代次与表单状态辅助逻辑 |
| `src/files.ts` | 技能文件编码、导入限制、路径及重命名规则 |
| `src/types.ts`、`src/components.tsx` | API 数据类型和后台通用交互组件 |

`src/pages/` 按用户任务组织：`OverviewPage`、`AccountsPage`、`ConfigPages`（Provider/MCP/规则/提示词）、`CredentialsPage`、`SkillsPage`、`ReleasesPage`、`LoginPage`。

## 路由与部署契约

- Router basename 和 Vite base 都是 `/fleet/` 对应的后台前缀。
- `/fleet/` 是后台，`/` 是用户 OpenChamber；打开开发机必须离开 SPA，而不是进入一个新的后台页面。
- 数据 API 是 `/fleet/api/*`；登录、退出使用 `/fleet/login`、`/fleet/logout`。
- 登录 shell 的 `__FLEET_LOGIN_CSRF__` 由 Gateway 替换；挑战失败后通过 login-challenge API 获取新挑战。
- 生产构建输出 `dist/index.html` 与 `dist/assets/*`，由 Gateway 提供。新增可刷新页面时同步 `gateway/gateway/app.py` 的 `SPA_PAGES`，否则浏览器直接访问会404。
- 前端隐藏管理菜单只是交互处理，服务端仍必须执行角色和实例归属校验。

## 公共配置编辑模型

```text
Controller 已保存草稿 {revision, release}
           ↓ GET
DraftContext：baseline + 当前编辑 + dirty/conflict
           ↓ PUT，携带 revision
Controller CAS 保存 → 更新 baseline/revision
           ↓ POST draft/publish，携带保存后的 revision
不可变 release → 可选激活 → 用户容器下次启动采用
```

所有配置页面共享一份内存草稿。页面的“保存到草稿”与全局“保存草稿”、最后“发布”是三个不同动作；不要让某个页面绕开这个模型直接修改运行实例。

- 保存响应回来时可能已存在后续编辑，只推进已提交快照的 baseline，不能清空后来产生的 dirty 内容。
- revision 冲突保留本地修改。载入其他版本、放弃修改和高级 JSON 应用都应明确处理当前草稿。
- 结构化表单只更新自己负责的字段，保留合法的高级 OpenCode 字段。Agent 使用 `prompt`，Command 使用 `template`。
- 已有条目采用稳定 ID；技能文件重命名应原子地移除旧键并拒绝覆盖目标。
- MCP 的自动 OAuth（省略字段）、禁用（false）、显式配置（对象）含义不同。只解析当前连接类型及模式实际使用的输入。

## 账号、凭据与技能

账号详情异步加载必须绑定目标账号，延迟返回不能污染后来选中的账号。操作失败保留可修正输入，成功或取消时清理密码。账号密码最低8位，创建和重置上限256，与 Gateway 保持一致。

平台凭据是独立的只写工作流，不属于公共草稿；API Key 不进入 localStorage、草稿或回显数据。开发机启用企业模式，模型供应商和凭据由管理员统一管理。

`CodexAccounts.tsx` 负责共享 Codex 的设备码授权、当前账号选择、停用/移除和模型目录同步。浏览器只持有授权尝试 ID、一次性设备码和账号元数据，不存 OAuth token。轮询遵循服务端间隔，组件卸载取消客户端请求；重新打开页面可从服务端恢复待授权尝试。

技能支持目录及 ZIP 导入。浏览器目录接口没有源 Unix 执行位，使用文件详情显式设置；二进制文件只改路径/权限时必须保留原字节。后端负责最终导入验证，前端校验用于提前反馈。

## 验证入口

工具链由 `.node-version`、`package.json`、`package-lock.json` 固定。模块内命令为 `npm run typecheck`、`npm test`、`npm run build`；可在本目录用 `docker build -t coding-fleet-admin:verify .` 完整验证。

测试重点是草稿并发、表单失败/取消、账号切换、字段保留和文件操作。涉及 MUI 对话框初始化、浏览器目录输入或同址登录时，还需根目录的真实浏览器验收；单纯 reducer 测试不能替代真实页面行为。
