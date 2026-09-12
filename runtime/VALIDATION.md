# Runtime 验证记录

日期：2026-09-12。Docker 日志使用 UTC 2026-09-11。所有宿主命令的 **workdir 均为 `/Users/ykai/void/platform/runtime`**。

## 已交付的生产镜像

```text
tag: coding-fleet-runtime:1.0
image ID: sha256:08d88adb0f14c753901f7fc0b9e615f782eff8f73a59d7c872011d4842f0fc39
platform: linux/arm64
size: 2220042308 bytes
user: 1000:1000
```

镜像来自 **默认生产多阶段构建**，未传 BASE_IMAGE。固定官方基础 digest、Debian snapshot、OpenChamber 提交、Bun lockfile、OpenCode 1.18.30 和适配器 lockfile。Node 22.22.0 / npm 10.9.4 直接来自官方 Node 镜像。完整 Web 编译实际成功（约 115.6 秒），后续仅适配器层变化复用本次成功构建的缓存。

当前镜像包含单行 parsed-body framing 补丁。该次变更的生产/缓存构建、2 个针对性测试及认证后的 chunked POST/PATCH、连续 keep-alive GET/SSE 回归全部通过，详见 [FRAMING-PATCH.md](FRAMING-PATCH.md)。下述 13 测试及恢复 smoke 是该补丁之前的适配器验收记录；framing 修改后未重复无关的适配器/skill 全套测试。

## 最终执行证据

| 命令 | 退出状态 / 结果 |
|---|---|
| `docker build -t coding-fleet-runtime:1.0 .` | 0；默认生产路径完整成功，最终重建 ID 如上 |
| `docker run --rm --network bridge --cap-drop ALL --security-opt no-new-privileges --entrypoint npm --workdir /opt/coding-fleet coding-fleet-runtime:1.0 test` | 0；13/13 测试通过，22.65 秒 |
| `bash test-image.sh` | 0；最小恢复首启、v1、子进程恢复、v2 容器重启、重建、损坏配置+choices+发布后的恢复全通过 |
| `docker image inspect coding-fleet-runtime:1.0 --format 'id={{.Id}} platform={{.Os}}/{{.Architecture}} size={{.Size}} user={{.Config.User}}'` | 0；独立核对最终 ID、2.22 GB、UID1000 |
| `docker ps -a --filter name=fleet-runtime-test- --format '{{.Names}} {{.Status}}'` | 0；空 |
| `docker volume ls --filter name=fleet-runtime-test- --format '{{.Name}}'` | 0；空 |
| `docker image rm coding-fleet-runtime:review-test` | 0；临时复用 prototype 的验证 tag 已删除 |
| `bash -n test-image.sh && sh -n entrypoint.sh && sh -n fleet-config` | 0 |

最终 npm ci 输出为新适配器依赖树 **0 vulnerabilities**。这不是整个上游依赖树的审计结果。

## 评审修复的真实证据

### 远程 skill 与公共 skill 共存

`tests/skills.test.mjs` 在容器内启动 loopback HTTP 服务，使用官方 discovery 的真实 `index.json` / SKILL.md / supporting files 协议。没有模拟 OpenCode 二进制。

5 次 `opencode debug skill`，cwd `/tmp/fleet-remote-2Kzg80/project`，全部退出 0：

1. 公共 review + 远程 distinct：两者都存在，review 正文为 PUBLIC_REVIEW。
2. 远程改为 review：恰好一个 review，正文为 REMOTE_USER_1。
3. 远程 version=2，supporting file 返回 503：仍为完整的 REMOTE_USER_1 缓存。
4. version=2 supporting file 恢复：采用 REMOTE_USER_2。
5. 个人 YAML 损坏、悬空 symlink、远程 index 不可达：有效 PUBLIC_REVIEW 仍存在，损坏原文件与 symlink 均保留。

测试还断言每次成功源只请求一次 index，证明 hook 把 urls 转换为缓存 paths 后，原生 discovery 没有再次下载。远程请求单次 5 秒、总计 20 秒上限由 AbortSignal 执行；诊断不输出 URL/正文，每项目最多 10 条。

原有本地冲突测试的 6 次 debug skill 也全部退出 0，cwd 为 `/tmp/fleet-real-skills-nuMtLl/{plain,opencode,agents,claude,explicit,plain}`，覆盖项目 `.opencode` / `.agents` / `.claude`、显式 paths、全局个人目录及不同目录名的相同 frontmatter.name。另一次真实 debug config 读取 fake/custom 和 fake/small 成功。

### 写入前校验与启动恢复

适配器测试实际执行：

```text
node /opt/coding-fleet/cli.mjs choose config '["model"]' set '42'
exit: 1
choices.json: 与执行前逐字节相同
```

测试直接写入损坏 config / choices，再运行容器入口使用的 start：

- 从上一份有效 state.config 恢复；原始损坏字节在 recovery/<uuid> 中完全一致。
- recovery.json 不含 fixture 的假密钥标识；status 展示 warning。
- 无效公共 release 保持 applied_release=v1；首次无历史时采用最小有效配置。
- 个人未知 supporting 二进制文件保持原字节。

其余测试覆盖 generation 原子提交故障、迁移中断恢复、JSONC 原文备份、多全局候选检测、删除/禁用/替换跨公共移除重加、恢复 follow 后再次个人编辑、provider/MCP/command 变更、二进制 supporting 文件和回滚。

## 生产镜像完整服务 smoke

最后一次资源前缀为 `fleet-runtime-test-1789159748-90823`。容器命令 cwd 均为 `/home/openchamber`，全部检查退出 0。

| 阶段 | 实际 generation | 结果 |
|---|---|---|
| 全新 home：损坏个人配置、损坏 choices、无效发布 | `b26e512b-5f5d-49a9-8b3a-e745f9842290` | applied_release=null；health ready、登录和 HTML 成功；recovery warning 可读 |
| 发布 v1 后容器重启 | `d66e905e-c22a-42e0-85f3-327ca95840af` | 正常采用 v1 |
| 发布 v2 后杀死托管 OpenCode | 与 v1 相同 | 自动恢复；仍 v1，不采用 v2 |
| 同容器 stop/start | `614bd411-9f91-4ffc-b972-adf04b946e4e` | v2，个人 model 保留 |
| 新容器挂同一 home | `e124ad8a-a74e-4e85-b725-48a77f6228ba` | v2，个人 model 保留 |
| 再次损坏 config/choices，并激活无效发布后重启 | `9b8288af-d8b4-475d-b1fc-52e6ed454b8e` | 恢复 v2，个人 model 保留；health、登录、HTML、项目 skill 全通过 |

实际命令序列可直接重放 `test-image.sh`：publish bad → corrupt → check none → recovery → publish v1 → stop/start → check v1 → edit → publish v2 → child → stop/start → check v2 → recreate → check v2 → corrupt + publish bad → stop/start → check v2 → recovery personal-config/public-release。

edit 使用固定 OpenChamber 的真实 shared.js，调用 readConfigLayers/getJsonWriteTarget/writeConfig，断言唯一 canonical 路径并重读。每次正常 release 的 check 都通过登录后的 HTTP `/api/skill?directory=...` 验证同一长期托管服务内公共项目与个人项目分别选择正确 skill，包含 OpenChamber 自身的插件注入。

约束实测：只读 rootfs、`--init`、UID1000、cap-drop ALL、no-new-privileges、1536 MiB、2 CPU、256 PIDs、64 MiB shm、持久 home；`/opt` 写失败，sudo/Docker 不存在；真实 OpenCode `/proc/<pid>/environ` 不含 OPENCODE_CONFIG_DIR。stop inspect 为 `exit=143 oom=false user=1000:1000 init=true readonly=true`。

## 生产构建过程与失败修正

早期缓存镜像上的 13 测试先通过，随后执行默认生产构建：

1. 原 Bun 基础缺 CA，HTTPS snapshot 引导安装失败：Docker build 退出 1（apt 内部 100）。snapshot 改为带 Debian 签名验证的 HTTP 引导；未禁用包签名或 TLS 验证。
2. Bun fallback 执行 Vite，且 runtime apt 同时运行，Web SIGKILL/OOM：退出 1。改为 Node22 堆上限 2048 MiB，并通过阶段依赖串行化 Web 与 apt。
3. Node stage 声明顺序错误：退出 1，修正为先声明 Node 阶段。
4. 完整 Web 成功，但 Debian npm 的大依赖树下载超出宿主 600 秒超时：无最终 shell 成功状态。改用官方 Node 镜像自带 npm，新增系统包降为 65 个。
5. 默认生产构建成功：退出 0。已成功编译的 Web 层随后复用，未重复编译整应用。

长构建日志由 harness 保存：

- OOM：`/Users/ykai/.local/share/opencode/tool-output/tool_09229d566001ULSz8t45TUPbWv`
- Web 编译成功但 apt 超时：`/Users/ykai/.local/share/opencode/tool-output/tool_0922de164001HZ7HV7fiEqMyPn`
- 完整默认生产构建成功：`/Users/ykai/.local/share/opencode/tool-output/tool_092364621001K07PrTKLO3ij4q`

最终小层重建与所有测试的完整输出在本轮工具记录中。

## 集成与清理

Controller/Gateway 可读取用户 home 下 `.config/coding-fleet/recovery.json`，其固定提示、kind、时间、backup 路径和 applied_release 均不含配置值。本实现已提供文件与 CLI 展示；Controller 的公开 API 字段接入归对应 owner。

所有测试容器和 home/release 卷已删除，无运行服务、无发布宿主端口、无新增专用网络。保留生产 `coding-fleet-runtime:1.0` 与构建缓存。临时 review-test tag 已删除，未改其他 owner 文件或 scratch 内容，未提交 Git。

未执行付费模型调用、真实私有远程凭据测试、浏览器自动化或 XFS 配额测试。公共版本仍仅在容器启动采用；个人原生多来源之间的同名优先级继续遵循上游行为。
