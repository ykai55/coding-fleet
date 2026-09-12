# Controller 复核修复与验证

日期：2026-09-12。修改范围：`platform/controller/**`。所有 Python/测试/构建工具均运行在容器内；未修改主契约、gateway/runtime 文件，未提交 Git，未执行宿主机 quota 或 privileged 测试。

## 当前 API 行为（供主部署和 gateway 接入）

没有新增 endpoint，现有路由和记录字段保持兼容。

1. **PUT 的 env 可省略**：使用 Pydantic `model_fields_set` 区分未提供字段与显式空对象。已有实例省略 env 保留原值；新实例省略 env 为 `{}`；显式 `env:{}` 清空；`env:null` 返回422。gateway 做 quota-only 更新时必须省略 env，不应自动补 `{}`。env 仍通过 rebuild 进入运行时。
2. **gateway 网络自动核对**：controller 启动时异步核对现有受管实例；运行中实例的 GET 记录会修复 gateway 连接。网关 ID 和每实例网络连接缓存5秒，失效后解析同名新容器并连接已有受管网络。每实例锁覆盖 GET/start/delete，所有修改前校验 labels；不会创建或接管外来网络。连接冲突只在确认同一 gateway endpoint 已存在时视为成功。
3. **实际 applied_release**：通过5秒 I/O 超时的独立 Docker 客户端读取 `/home/openchamber/.config/coding-fleet/current/state.json`。Docker 在容器命名空间解析父目录 current；tar 只允许一个常规 state.json，拒绝最终 symlink/hardlink/目录、超限内容。文件≤4 MiB、归档≤4 MiB+64 KiB，只返回格式合法的 `applied_release` 或兼容 `release` ID。个人 config/其他状态不进入响应或日志。缓存5秒，生命周期以及 container ID/StartedAt/status 变化使缓存失效；读取失败返回 null。
4. **启动/运行失败可见**：非0/143退出、OOM、运行中 unhealthy 返回脱敏 `error` 和 `status:error`。错误提示指向个人配置、home 权限或内存检查，原始 Docker Error/health 输出不会返回。控制器明确 stop 的那一次运行按 ID/StartedAt/FinishedAt 记录并显示 stopped；后续运行失败仍能被识别。
5. **restart policy**：新实例和已有受管实例采用 `unless-stopped`；启动核对迁移已有 policy，保持 Docker 的手动 stop 语义，不主动启动停止态实例。临时初始化/schema 容器保持一次性任务语义。

## 验证结果

| 项目 | 最终结果 |
|---|---|
| 单元/契约测试 | **48 passed，exit 0**，`review-unit-tests.log` |
| 完整 development smoke | **PASS / SMOKE_EXIT=0**，`review-final-smoke.log` |
| test/production 镜像构建 | **exit 0** |
| 两轮实例资源及 gateway 探测容器清理核验 | **exit 0，输出为空** |

最终 test 镜像：`sha256:96036d1c5944b94ab3d5452feef14d53e2720d25c25ac93434f25edd3a5db628`。

最终 production 镜像 `coding-fleet-controller:1.0`：`sha256:4478fba4069bba64f527e877bd1fa009c044fd3965782c247eb2320269d0a1b0`。

### 新增回归覆盖

- 设置 provider key → PUT quota 不传 env → rebuild 后 key 保留；显式空 env 清除；新实例默认空 env。
- 同名不同 ID 的 mock gateway 被 GET 自动接入；12 个并发 record 请求只发生一次 gateway ID 查询，后端没有 stop/start。
- 新 controller 进程的 lifespan 自动核对既有运行实例；启动迁移 policy 保留停止状态，外来容器/网络不修改。
- applied_release 从实际状态返回，缓存命中、生命周期失效、StartedAt 变化失效、缺失/无效/超限/符号链接/硬链接都经过测试；个人 config 密钥不出现在响应。
- 退出码1/127可见，0/143正常；OOM、health unhealthy 脱敏；主动 stop 的这次退出不掩盖下一次失败。

### 真实 Docker / runtime smoke

完整运行时镜像：`coding-fleet-runtime:1.0`。测试实例 `c879fc258d3fb1f3021393b5648916c9`，controller owner `bb1272f169ddfb5e195971c465b44c85`。

实际创建独立 gateway 探测容器，验证后端401与密码握手；**删除 gateway，再以同名创建不同 Docker ID 的新容器**，仅调用 GET 实例记录恢复网络，从新 gateway 成功解析后端 DNS 并完成认证。后端 container ID 始终不变。

API applied_release 实测为 v1；激活 v2 后运行中仍报告 v1，restart 后报告 v2。显式设置新 env 后再进行不带 env 的 quota 更新，rebuild 后运行时仍取得该 env，个人 marker 与密码保留。inspect 验证 unless-stopped、CPU/memory/PID/只读根等限制；stop、stats、DELETE 和数据保留均通过。

首次复核 smoke 在已通过 gateway 重建等检查后，停止态断言失败（`review-development-smoke.log`，exit1）。补充主动 stop 运行标识和仅对运行中容器报告 health 故障后，完整重跑通过。失败轮和成功轮资源均已清理。

验证边界：没有重启宿主机/Docker daemon；宿主机恢复行为通过 Docker restart policy inspect 与手动 stop 回归覆盖。启动配置错误使用 mock Docker State 验证 controller 的脱敏反馈；runtime 的 last-good 恢复由 runtime 自身负责。未执行生产 XFS 实验。

## 精确命令 / workdir / 状态

全部宿主机工作目录：**`/Users/ykai/void/platform/controller`**；Python 容器工作目录 `/app`。

构建，exit0：

```bash
docker build --target test -t coding-fleet-controller-test:local . && docker build --target production -t coding-fleet-controller:1.0 .
```

最终单元测试，exit0：

```bash
set -o pipefail && docker run --rm --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --memory 512m --memory-swap 512m --pids-limit 128 coding-fleet-controller-test:local python -m pytest -q -p no:cacheprovider 2>&1 | tee review-unit-tests.log
```

首次复核 smoke，exit1：

```bash
set -o pipefail && RUN_ID=review-20260912 bash run-smoke.sh 2>&1 | tee review-development-smoke.log
```

最终完整 smoke，exit0：

```bash
set -o pipefail && RUN_ID=review-final-20260912 bash run-smoke.sh 2>&1 | tee review-final-smoke.log
```

脚本逐条展开 Docker 命令、创建资源、cleanup 和最终退出码；具体证据在对应日志，Docker SDK 的 gateway 重建/实例操作断言在 `tests/development_smoke.py`。

资源清理核验，两个命令均 exit0 且无输出：

```bash
for owner in 595ea9f5110ee7ea5e86e3e574a65069 bb1272f169ddfb5e195971c465b44c85; do docker ps -a --filter label=io.coding-fleet.controller="$owner" --format '{{.Names}}' && docker network ls --filter label=io.coding-fleet.controller="$owner" --format '{{.Name}}' && docker volume ls --filter label=io.coding-fleet.controller="$owner" --format '{{.Name}}'; done
docker ps -a --filter label=io.coding-fleet.test=dbc72a7d2a6298142949bdb091143c81 --format '{{.Names}}' && docker ps -a --filter label=io.coding-fleet.test=c879fc258d3fb1f3021393b5648916c9 --format '{{.Names}}'
```
