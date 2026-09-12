# Controller 实现验证记录

本文件记录首次 MVP 的历史验证；当前复核修复及 API 行为见 `REVIEW-VALIDATION.md` 和 `README.md`。

日期：2026-09-12。所有代码/脚本修改仅位于 `platform/controller/**`，使用 apply_patch。没有 git commit，没有修改宿主机 quota、mount、Docker/firewall 设置，没有 privileged 测试。所有 Python 工具在 Python 3.13 容器中执行。

## 最终结果

| 检查 | 结果 |
|---|---|
| 容器化单元/契约测试 | **31 passed，exit 0**，`unit-tests.log` |
| 真实 development smoke | **PASS，SMOKE_EXIT=0**，`development-smoke.log` |
| production Dockerfile build | **exit 0**，镜像 `coding-fleet-controller:1.0` |
| pip check | **exit 0**，`No broken requirements found.` |
| 两组测试 owner 资源查询 | **exit 0，输出为空**：没有遗留受管容器、网络、home 卷 |
| 真实 XFS / EDQUOT | 未执行；使用 mock 验证预检拒绝、字节/inode readback、统计和生命周期路径 |

最终测试镜像 ID：`sha256:ad89eeef2224e34cc3dc26cdd0f20440627fb747f56acceeda22af8224ee56d5`。

最终生产镜像 ID：`sha256:edf6145fc7f7ff5259af6bf3f486c6653e15f0dd8b8346a763de484315dbe7e0`。

真实 smoke 使用完整 `coding-fleet-runtime:1.0`，并通过其 Docker healthcheck 等待 OpenCode ready。没有模型调用。记录该轮测试的 controller owner 为 `a73a2b642c45aac42f5e9fac741a8043`，instance 为 `897f38d6ffaaa09451aca5df2c9bb089`。该轮测试镜像为 `sha256:939826a3d68408acf9d7bd74fde431b91dee3d6ea367ebaab52c36d149fca2ae`；随后仅补充网关已删除时的网络清理、创建后 label 再核验、禁止覆盖运行时自动更新开关，最终 31 项单元测试覆盖新增分支。

## 精确命令、workdir、状态

以下命令工作目录统一为 **`/Users/ykai/void/platform/controller`**。容器工作目录 `/app`。

### 构建（exit 0）

```bash
docker build --target test -t coding-fleet-controller-test:local . && docker build --target production -t coding-fleet-controller:1.0 .
```

### 最终单元/契约测试（exit 0，31 passed）

```bash
set -o pipefail && docker run --rm --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --security-opt no-new-privileges --memory 512m --memory-swap 512m --pids-limit 128 coding-fleet-controller-test:local python -m pytest -q -p no:cacheprovider 2>&1 | tee unit-tests.log
```

覆盖：token 缺失/错误/空值，health 无 Docker 依赖，输入不回显秘密，env/资源/路径/发布大小约束，不可变发布和原子激活，运行时 config schema 拒绝错误类型，YAML/prototype 防护，状态跨进程恢复与单进程锁，生命周期并发，CPU/内存更新、env 重建语义，home 删除保留和丢失拒绝，外来资源拒绝，失败回收，网关缺失时删除，development 未强制磁盘统计，XFS 非 XFS/accounting-only/命令权限失败拒绝、硬限额 readback、按 project 统计。

### 真实 development smoke（exit 0）

```bash
set -o pipefail && RUN_ID=final-20260912 bash run-smoke.sh 2>&1 | tee development-smoke.log
```

脚本展开的**每一条 Docker 命令**及清理状态在 `development-smoke.log`。runner 的 Docker socket 仅用于控制本次独立实例；没有 host DATA_ROOT 或设备挂载。验证内容：

1. 读取实际运行时配置 schema，拒绝 `config.model=42`。
2. 创建并激活 v1，创建命名 home 卷和共享 release 卷挂载。
3. 运行时 UID1000 可写 home；后台未登录 `/api/session` 返回401，正确实例密码 `/auth/session` 返回200。
4. Docker inspect 验证 CPU period/quota、内存=swap、PID512、只读根、cap-drop、shm、local log、无后端端口发布、release mount 只读。
5. 激活 v2 不改变正在运行实例的状态文件；restart 保持 container ID 且运行时采用 v2。
6. rebuild 改变 container ID，更新 env，保留个人 marker 和 backend password。
7. stats 返回真实内存数值；development 磁盘读数 null 且 enforcement=false。
8. stop 返回 stopped，DELETE 保留 home 卷；测试专用清理再删除该 home 卷与网络。

这不是浏览器、gateway 账号管理或全链路代理验收；FastAPI 端使用 TestClient，Docker 和运行时 HTTP/认证路径是真实的。

### 依赖检查（exit 0）

```bash
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges coding-fleet-controller:1.0 python -m pip check
```

### 资源清理与核验（exit 0）

探索轮的独立 harness 清理：

```bash
docker network rm void-controller-9d8e-harness && docker volume rm void-controller-9d8e-data void-controller-9d8e-releases
```

按两个确切 owner 复核的命令，输出均为空：

```bash
docker ps -a --filter label=io.coding-fleet.controller=a73a2b642c45aac42f5e9fac741a8043 --format '{{.Names}}' && docker network ls --filter label=io.coding-fleet.controller=a73a2b642c45aac42f5e9fac741a8043 --format '{{.Name}}' && docker volume ls --filter label=io.coding-fleet.controller=a73a2b642c45aac42f5e9fac741a8043 --format '{{.Name}}' && docker ps -a --filter label=io.coding-fleet.controller=3fc6cab0df1d5bde2fb144c0fb9c31a9 --format '{{.Names}}' && docker network ls --filter label=io.coding-fleet.controller=3fc6cab0df1d5bde2fb144c0fb9c31a9 --format '{{.Name}}' && docker volume ls --filter label=io.coding-fleet.controller=3fc6cab0df1d5bde2fb144c0fb9c31a9 --format '{{.Name}}'
```

## 调试轮发现与修复

前期 mock 测试 25 项通过；真实 Docker smoke 曾 exit1，并由 finally 清理当轮实例资源。实际暴露并修复：

- Docker SDK 7.1 `update_container` 不接受 `nano_cpus/pids_limit`：CPU 改为 SDK 支持的 period/quota，固定 PID 限制在 create 设置。
- 运行时镜像已有 root-owned `.config`，卷自动复制会导致 permission denied：home 卷 `NoCopy`，仅设置空卷根权限。
- local log driver 的压缩模式不能配 max-file=1：初始化容器设置 max-file=2。
- SDK 对 command 字符串拆词会破坏 `sh -c`：固定脚本通过单元素 command list 传入。
- 新增 XFS 集成 mock 初次出现 29 passed/1 failed：`MagicMock` 拒绝未声明的 `assert_available` 属性，已改为以 `XFSQuota` 为 spec 的 mock。

最终测试没有残留失败。详细探索命令/输出保留在本任务工具记录；上述最终日志是可复现交付依据。

## 契约补充和接入事项

1. **实例端口为3000**，匹配运行时入口；原契约只规定 controller8090/gateway8080，没有规定实例监听端口。
2. **`SOURCE_RELEASE_VOLUME`** 为开发模式必要的 Docker Desktop 共享发布方案：真实卷名同时配置到 controller 环境和 `${DATA_ROOT}/releases` 的 RW mount，实例 RO mount `/platform/releases`。
3. **`CONTROLLER_CONTAINER`** 用于检查实际挂载；生产拒绝 DATA_ROOT 不同路径 bind。所需 caps、设备映射、独占 project ID 范围见 README。
4. **`applied_release=null`**：该可选字段不推测运行时采用结果，真实状态由 runtime 的 home 状态文件提供。重启采用发布的行为已实测。
5. **PUT 创建停止态；rebuild 重建并启动**。CPU/内存/disk 限制立即更新；env 通过 rebuild 生效。restart 保留 container/image/env。
6. **禁用账号由 gateway 撤销会话并调用 stop**；没有额外的 controller disable endpoint。
7. 发布/激活依赖 Docker 和配置运行时镜像中的 config schema，验证失败不移动 current marker。
8. production XFS 无开发降级；目标机 EDQUOT 与存储权限仍需独立验收。

## 本地复核

按 ownership/代码规范与 IMPLEMENTATION 契约分别复核了最终文件；修复了上述 SDK、挂载、权限与错误处理问题。该工作区没有 Git 基线，未使用基于 commit diff 的评审流程，也未创建 tracker、分支或 commit。standards 方面保持直接的本地实现；spec 的已知边界是上述可选 applied_release 和尚未实测的生产 XFS 部署条件。
