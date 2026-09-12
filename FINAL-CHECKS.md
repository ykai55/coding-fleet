# 最终检查记录

当前同址反向代理版本的验收见 [INTEGRATION.md](INTEGRATION.md)：`coding-e2e-1789175222-4022`，25 PASS / 0 FAIL。Gateway 为 `sha256:e5462c77702e7427372e1769177b90736bfbbd514e3995c0cff5ea4a24a209b6`，19 项模块测试通过。主代理复核逐项断言，并在现有本地部署验证登录后根路径直接返回 OpenChamber HTTP 200、无实例重定向。以下记录保留首次完整交付的检查证据。

日期：2026-09-12。实现及 Docker 镜像已完成；目标生产服务器未配置。

## 代码复核

独立子代理分别执行行为契约审查和代码规范/可靠性审查；主代理统筹修复，随后由独立审查代理复核。

- Standards：未发现阻断交付的独立规范违规。
- Spec / correctness：已修复配额修改清空 env、配置损坏失去 Web 修复入口、远程技能误抑制公共技能、网关重建丢失网络连接、损坏个人技能中断扫描、已采用版本读回等问题。
- 真实集成中发现的 HTTP framing 及 WS query 日志问题已修复并做回归。OpenChamber 精确源码补丁见 [FRAMING-PATCH.md](runtime/FRAMING-PATCH.md)。
- 修复后复审：此前发现全部关闭，本轮限定范围无新增未解决 correctness 问题。

## 主代理最终执行

以下命令工作目录均为 `/Users/ykai/void/platform`，均 **exit 0**。模块测试在 Docker 内执行，不使用宿主机语言运行时。

### 整体端到端

```bash
bash tests/run.sh
```

实际日志：`tests/test-results/coding-e2e-1789162519-97701/`。19 PASS / 0 FAIL，其中 16 项功能检查、1 项阶段标记、2 项清理检查。使用真实 Chromium、平台账号、Controller、OpenChamber、终端 WS、SSE 和应用 API；没有真实模型调用。主代理另读取浏览器截图和网关日志，确认页面渲染及不输出 URL token。

### Gateway：15 项

```bash
docker run --rm --name coding-final-gateway-tests --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 1 --memory 512m --memory-swap 512m --pids-limit 128 coding-gateway-test-suite
```

15 tests / 20.634s / OK。包含真实协议连接、混合 keep-alive framing、长度限制、WS token 日志过滤、env 省略与清空、授权及流撤销。上游 websocket 兼容 API 打印 deprecation 提示，不影响本次结果。

### Controller：48 项

```bash
docker run --rm --name coding-final-controller-tests --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --cpus 1 --memory 512m --memory-swap 512m --pids-limit 128 coding-fleet-controller-test:local python -m pytest -q -p no:cacheprovider
```

48 passed / 0.90s。XFS 分支为 mock；真正的 Docker 生命周期、env 保留、发布读回和 Gateway 重建另有模块 smoke 和最终 E2E 证据。

### Runtime：15 项

```bash
docker run --rm --name coding-final-runtime-tests --network bridge --cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 1024m --memory-swap 1024m --pids-limit 256 --entrypoint npm --workdir /opt/coding-fleet coding-fleet-runtime:1.0 test
```

15 passed / 0 failed / 0 skipped，约 31.28s。包括原子状态、损坏配置恢复、无效 choice 写前拒绝、精确 framing 补丁与真实 parser、固定 OpenCode CLI 多项目/远程技能发现。假 provider，不调用模型。

### 生产 Compose 语法

```bash
env ADMIN_PASSWORD=compose-check-only-password CONTROLLER_TOKEN=compose-check-only-token XFS_DEVICE=/dev/compose-check-only docker compose --env-file /dev/null -f compose.yaml -f compose.xfs.yaml config --quiet
```

这是语法/变量合并检查，不启动服务、不访问示例设备，不证明 XFS 可用。development Compose 已在 E2E 实际启动。

## 交付镜像

以下为本机 Linux ARM64 镜像 ID，不是 registry manifest digest：

| 镜像 | Image ID |
|---|---|
| `coding-fleet-gateway:1.0` | `sha256:f4a322c61a2f2885f2a31a51906ea237948f19b73f44145e8fd6176421ffb8b1` |
| `coding-fleet-controller:1.0` | `sha256:4478fba4069bba64f527e877bd1fa009c044fd3965782c247eb2320269d0a1b0` |
| `coding-fleet-runtime:1.0` | `sha256:08d88adb0f14c753901f7fc0b9e615f782eff8f73a59d7c872011d4842f0fc39` |

Runtime 默认生产 Dockerfile 已实际完整构建，后续 framing 修订复用该固定构建缓存；运行时不依赖 scratch 目录或原型镜像。镜像尚未推送 registry。

## 验收边界

- 本轮为 Linux ARM64 / OrbStack 的开发 Compose，磁盘明确未强制限额。
- XFS 硬额度实现及严格预检已交付，目标机需验证设备权限、project quota enforcement、EDQUOT 和恢复。
- 实际生产 TLS、目标 CPU 架构、真实模型/MCP/OAuth 和项目负载需目标环境测试。
- 测试运行服务、动态实例、网络和专属卷均已清理；保留产品/测试镜像与日志。初始调研阶段的镜像和测试卷不属于此次 E2E 清理范围。
