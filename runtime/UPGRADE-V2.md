# OpenChamber / OpenCode V2 升级

> 本文件记录 2026-10 的 V2 升级结果和镜像摘要；日常升级按 [UPGRADE.md](UPGRADE.md) 执行。

## 固定版本

- OpenChamber 2.5.0：`ad73d11a6e7cafa0880e238f92ba7cf5cf2cb1fd`
- OpenCode 2.0.32：`@opencode/cli`
- Node 24.14.0，Bun 1.4.3

## 模型管理

OpenChamber 读取只读 `/etc/openchamber/policy.json`，启用企业模式、允许容器网络访问并固定 OpenCode 二进制。平台后台负责供应商和 API Key，用户通过开发机选择可用模型。

Controller 为每个实例生成只读系统配置：

- `opencode.json`：供应商、平台插件和先拒绝全部再允许指定供应商的 `provider.use` 策略。
- `credentials.json`：独立密钥快照，避免配置 API 返回平台密钥。

平台启动、重启、重建实例时更新快照；公共发布、凭据修改和 OpenCode 子进程重启不刷新运行实例的快照。

启动阶段通过原生 V2 credential API 同步 `coding-fleet.<provider>` 命名空间。平台插件在原生供应商配置加载前固定 integrationID，确保首个请求也不会选择旧个人认证；轮换先激活新值再删除旧值。个人原有认证文件和记录保留。

企业模式关闭 OpenChamber 中新增供应商、API Key 和 OAuth 的入口。系统策略决定可用供应商；它不是按单个模型 ID 的授权，也不隔离开发机内任意用户程序的网络访问。

## 兼容适配

- 配置 schema 同时接受既有 V1 公共发布和 V2 原生格式；平台结构化表单继续使用受支持的既有格式。
- V2 插件采用目录入口 `index.js`。原生技能 ID 来自目录名，平台同时按 ID 和 frontmatter 名称判重，保留本地及远程个人技能优先。
- 上游已修复双 framing；本地哈希校验补丁处理 chunked 空 JSON 对象，保留 UTF-8、keep-alive 和 SSE。
- Session、Skill 和 Config 验收使用 V2 路径、location 参数和响应封装。
- Gateway 支持 V2 按端口命名的 `oc_ui_session_<port>`，兼容滚动升级中的 V1 cookie，且不向浏览器暴露后台认证。
- Bun 内嵌原生模块需要可执行的临时目录；实际容器的挂载兼容性见 `WATCHER-DIAGNOSIS.md`。

## 验证入口

```sh
docker run --rm --entrypoint npm -w /opt/coding-fleet coding-fleet-runtime:1.0 test
docker run --rm --user 0:0 --entrypoint node coding-fleet-runtime:1.0 /opt/coding-fleet/tests/enterprise.mjs
docker run --rm --user 0:0 -e FLEET_TEST_LEGACY=1 --entrypoint node coding-fleet-runtime:1.0 /opt/coding-fleet/tests/enterprise.mjs
```

`enterprise.mjs` 只在一次性容器内运行：创建本机假模型服务，验证项目无法放开供应商、原生凭据轮换和幂等重试、实际请求使用平台密钥、配置 API 不返回该密钥。测试不调用付费推理。

Runtime 目录运行 `bash test-image.sh`、`bash test-framing.sh`；仓库根目录运行 `bash tests/run.sh`。完整验收使用隔离 Compose 前缀和假凭据，保留截图、日志及清理证据。

## 2026-10-21 验证与部署记录

- Controller：61 项通过；Gateway：24 项通过；Runtime：17 项通过。前端此前已通过 44 项测试、类型检查及构建。
- 原生 V2 与兼容 V1 配置的企业认证请求测试通过；Runtime 启动、恢复、热刷新、重启和 framing/SSE 测试通过。
- 完整端到端验收通过：`tests/test-results/coding-e2e-1792570245-2061538/`，23 条 PASS、0 条 FAIL；网关重建恢复及隔离资源清理均成功。
- 沿用 `compose.yaml + compose.dev.yaml` 构建并重建控制面，通过 Controller 逐台重建两台现有开发机，保留 home。四个服务均 healthy，平台健康接口返回200。
- 两台实例均运行 OpenChamber 2.5.0 / OpenCode 2.0.32，企业模式已启用，各列出17个模型，均来自已批准的供应商。升级前的42个和14个会话分别逐一通过新 API 读取检查。
- 配置 API 不返回平台密钥；个人供应商接入返回403。两台实际容器均确认 `/tmp` 保持 noexec，Bun 原生模块从 `/run/opencode-tmp` 成功建立可执行映射。
- 升级前元数据备份、会话清单和部署日志位于 `test-results/v2-upgrade-20261020/`；两个备份归档均为0600，gzip完整性检查通过。回退镜像保留为各服务的 `pre-v2-20261020` 标签。

部署镜像：

```text
Runtime    sha256:52909e6035923a3ada7e97e77eb47cba7fffdc1cd6ee7aa4e10c4baade22fc10
Controller sha256:edc02d5871a7633b9d7b58408d93d956ef878306022a6cdc48f7ef668df4d4ef
Gateway    sha256:19400da2e750098296d3eebfc9d648abe1e65809c55cf75ba7409a96397e7392
```

Runtime 与端到端验收镜像一致；Compose 重建后的 Controller/Gateway 文件系统层与已验收的候选镜像逐项一致。
