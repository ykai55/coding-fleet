# Controller MVP

Python **3.13.7**、FastAPI、Docker SDK 7.1。仅提供内部认证 API，监听 **8090**。入口：`controller.app:create_app`。镜像默认 `coding-fleet-runtime:1.0`，实例后端固定 **3000**，与 `runtime/entrypoint.sh` 对齐。

## 接入主部署的必要配置

| 环境变量 | 默认值 / 用途 |
|---|---|
| `CONTROLLER_TOKEN` | **必填且非空**，与 gateway 共享；所有 `/v1/*` 请求需 `Authorization: Bearer ...` |
| `DATA_ROOT` | `/srv/coding-fleet`，绝对路径，禁止空格、特殊字符、`..` 和路径中的符号链接 |
| `QUOTA_MODE` | `xfs`；开发环境显式设置 `development` |
| `INSTANCE_IMAGE` | `coding-fleet-runtime:1.0`，管理员部署设置，API 不可覆盖；镜像需预先构建/拉取 |
| `GATEWAY_CONTAINER` | `coding-fleet-gateway`，允许加入/离开用户网络的唯一网关容器名或 ID |
| `CONTROLLER_CONTAINER` | 环境中的 `HOSTNAME`，否则 `coding-fleet-controller`；用于 Docker inspect 验证本容器的存储挂载；自定义 hostname 时建议显式指定容器名 |
| `SOURCE_RELEASE_VOLUME` | 空；development 模式下设置为 **Docker 实际卷名**，并将同一个卷 RW 挂载到控制器的 `${DATA_ROOT}/releases` |
| `SOURCE_CREDENTIAL_VOLUME` | development 模式必填的 Docker 实际卷名；同一卷 RW 挂载到 `${DATA_ROOT}/credentials`，每实例 `instances/<id>` 子目录 RO 挂载到 `/etc/opencode`（Docker Engine API 1.45+） |
| `PROJECT_ID_START` / `PROJECT_ID_END` | `10000` / `999999`；管理员必须在该 XFS 文件系统为本平台独占保留此非零范围 |
| `INSTANCE_INODE_LIMIT` | `0`，表示不限制 inode；正整数表示每个用户 project 的 inode hard limit |
| `DOCKER_TIMEOUT` | `30` 秒，允许 1–120；各 Docker 请求和初始化 wait 的超时 |
| `DOCKER_HOST` | `unix:///var/run/docker.sock`；本地宿主机 socket 为标准部署方式 |

只有 `/health` 不要求 token，且不访问 Docker。缺少/空 token 直接拒绝启动。`/v1/system` 返回 readiness、quota 模式和可行动的错误；未准备好时 PUT/start/restart/rebuild 返回 503。

控制器只能运行 **1 个进程、1 个 worker**。持久目录上的 `flock` 阻止第二个进程同时使用状态；各实例生命周期有重入锁，等待上限 30 秒，超时返回 409。发布/激活有独立锁。同步 FastAPI route 在线程池执行，Docker/XFS 阻塞操作不占用事件循环。Docker 单次 I/O 默认 30 秒、stop grace 10 秒、XFS 子进程 30 秒；一项生命周期可能包含多个有界步骤。网关可为重建等组合操作设置约 180 秒请求期限，超时后读取实例状态并重试。

启动时在线程池异步核对受管容器的 restart policy 和正在运行实例的 gateway 网络接入，不阻塞 `/health`。每次 GET 实例记录也会按需修复 gateway 连接：网关容器 ID 和每实例网络成员关系均缓存 5 秒，因此同名 gateway 被重建后，下一次缓存过期的实例查询自动接入新容器。实例锁串行化 GET 修复与 start/delete，连接前核验网络所有权；Docker 暂不可用时返回脱敏错误并在后续查询重试。

## 生产：XFS 硬配额

管理员先在目标 Linux 主机准备 **XFS + `prjquota`**，同时启用 project quota accounting 和 enforcement。控制器不格式化、挂载、remount 或自动切换配额开关。

必要部署条件：

1. 宿主机 `${DATA_ROOT}` 必须原样 RW bind 到控制器 **同一个绝对路径**；例如 `/srv/coding-fleet:/srv/coding-fleet`。Docker 创建实例时使用宿主机视角的同一路径。
2. 控制器运行 UID 0。可先 `cap_drop: [ALL]`，再增加 `SYS_ADMIN`、`CHOWN`、`FOWNER`、`DAC_READ_SEARCH`。`CHOWN` 同时用于将 credentials 目录设为 `root:1000`。`DAC_OVERRIDE` 可替代 `DAC_READ_SEARCH`。这些能力只授予控制器；用户运行时始终 `cap_drop: [ALL]`。
3. 挂载 Docker socket。控制器镜像包含 `xfs_quota`、`xfs_io`、`findmnt`。
4. `xfs_quota` 需要解析并访问目标 XFS 块设备。按主机实际情况使用 `devices` 映射该设备到相同 `/dev/...` 路径，并提供所需 `/dev/mapper` 链接。如果宿主机设备布局要求完整设备发现，可由管理员显式配置 `/dev:/dev:ro` 与目标设备访问规则。单纯只读 `/dev` bind 不替代 device cgroup 授权。默认不需要或使用 `privileged`。
5. 保持目标主机安全配置允许必要的 `quotactl` 和 XFS ioctl。预检失败时根据 `/v1/system.errors` 检查能力、设备和 mount；不能通过 `development` 静默降级。

主 Compose 的生产配置要点（由主部署维护者整合）：

```yaml
controller:
  container_name: coding-fleet-controller
  build: ./controller
  environment:
    CONTROLLER_TOKEN: ${CONTROLLER_TOKEN:?required}
    CONTROLLER_CONTAINER: coding-fleet-controller
    DATA_ROOT: ${DATA_ROOT:-/srv/coding-fleet}
    QUOTA_MODE: xfs
    GATEWAY_CONTAINER: coding-fleet-gateway
  cap_drop: [ALL]
  cap_add: [SYS_ADMIN, CHOWN, FOWNER, DAC_READ_SEARCH]
  volumes:
    - /var/run/docker.sock:/var/run/docker.sock
    - ${DATA_ROOT:-/srv/coding-fleet}:${DATA_ROOT:-/srv/coding-fleet}
  # 按实际 XFS 设备追加 devices / /dev 映射。
  # 8090 只在控制面网络提供服务，无宿主机 published port。
```

预检检查：XFS 类型、prjquota/pquota 挂载选项、accounting/enforcement 均为 ON、管理能力、users 与 DATA_ROOT 同文件系统、users 下无嵌套挂载、Docker 可用、网关与运行时镜像存在、控制器 RW 同路径 bind。项目 ID 分配前拒绝已有 quota accounting 条目的 ID；管理员仍需独占保留范围，避免其他配额管理程序并发分配。

个人树为 `${DATA_ROOT}/users/<32hex-id>`，home 为树内 `home`。首次开通执行 `project -s` 和 `project -c`，设置整个已有受管树的 project ID/继承标志；设置字节 `bhard` 和可选 `ihard`，再读取内核计数验证限额。已有未知目录拒绝自动接管，不改动其内容。之后仅更新 hard limit，stats 使用指定 ID 范围的 `xfs_quota report`，不会递归扫描 home。

状态文件保存 project ID，删除实例也保留它，ID 永不回收。`disk_gb` 按 **GiB（1024³ 字节）**解释；`memory_mb` 按 MiB。生产统计读取 1 KiB block 数再转换为 bytes。预检或读数失败时 `disk_used_bytes=null`、`disk_enforced=false`；不会伪造硬限制。

**验证边界：本地仅 mock 验证 XFS 分支；实际 EDQUOT、设备映射和能力组合需在目标 Linux 的独立验收目录验证。未在 OrbStack 执行特权测试。**

## 开发：Docker Desktop / OrbStack 命名卷

`QUOTA_MODE=development` 始终使用 `coding-home-<id>` 命名卷作为 home。磁盘配额明确 **不强制执行**：`quota_enforced=false`、`disk_enforced=false`、`disk_used_bytes=null`。没有每次 stats 的 `du` 或全树扫描。

macOS bind 路径不是 Linux Docker daemon 的通用宿主机路径。建议控制器状态使用命名卷，发布目录使用另一个显式命名的共享卷：

```yaml
services:
  controller:
    container_name: coding-fleet-controller
    build: ./controller
    environment:
      CONTROLLER_TOKEN: ${CONTROLLER_TOKEN:?required}
      QUOTA_MODE: development
      DATA_ROOT: /srv/coding-fleet
      CONTROLLER_CONTAINER: coding-fleet-controller
      GATEWAY_CONTAINER: coding-fleet-gateway
      SOURCE_RELEASE_VOLUME: coding-fleet-releases
      SOURCE_CREDENTIAL_VOLUME: coding-fleet-credentials
    cap_drop: [ALL]
    cap_add: [CHOWN]
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - controller-data:/srv/coding-fleet
      - public-releases:/srv/coding-fleet/releases
      - platform-credentials:/srv/coding-fleet/credentials
volumes:
  controller-data:
  public-releases:
    name: coding-fleet-releases
  platform-credentials:
    name: coding-fleet-credentials
```

两个 `SOURCE_*_VOLUME` 都必须是 `name:` 的真实值，不能误填 Compose 逻辑 key。控制器验证卷和 RW 挂载；实例分别 RO 挂到 `/platform/releases` 与 `/platform/credentials`。development 缺少凭据卷时 readiness 失败，避免凭据 API 成功但无法分发。生产不需要该环境变量，使用 `${DATA_ROOT}/credentials` 同路径 bind；旧生产配置会在启动时安全创建该目录。

首次 home 卷初始化禁用镜像内容复制（`NoCopy`），使用配置镜像中的固定 `/bin/sh`、`chown`、`chmod` 命令，仅设置卷根 UID/GID 1000 和模式 0700。初始化容器无网络、只读根、64 MiB 内存且无 swap、0.1 CPU、PID16，仅有 CHOWN/FOWNER 能力；完成后删除。不会递归 chown、删除或覆盖个人文件。检测到已初始化 home 卷/目录丢失时返回 409，要求恢复数据。

## API 和生命周期语义

路径及主体遵循 `../IMPLEMENTATION.md`。

管理配置 API：`GET/PUT /v1/draft` 使用持久原子 revision CAS，首次从 active release 复制或创建空 draft；冲突返回 409。`POST /v1/draft/publish` 接受 `{"revision":n,"id":"v2","activate":false}`，在同一 draft CAS 锁内读取快照、创建不可变 release，并仅在显式请求时激活；过期 revision 返回409且不创建 release。成功返回 `{"id":"v2"}`，激活时另含 `"current":"v2"`。`GET /v1/releases/{id}` 返回完整不可变快照；原始 `POST /v1/releases` 保留作高级导入兼容入口。`POST /v1/skills/import` 接受契约中的 directory 或严格 base64 ZIP，只返回标准化单个 skill，不修改 draft 或发布。

凭据 API：`GET /v1/credentials` 仅返回 provider、configured、updated_at 和 revision；`PUT /v1/credentials/{provider}` 的 key 永不回显，`DELETE` 撤销平台密钥。权威存储 `${DATA_ROOT}/credentials/credentials.json` 为 root mode0600。平台启动、重启、重建实例前生成 `instances/<id>/opencode.json`（供应商与系统白名单）和 `credentials.json`（密钥），文件为 `root:1000` mode0640、目录 mode0750。运行中的实例不采用新快照。`defaults.json` 及 `/platform/credentials` 挂载保留给升级期间的 V1 实例和回退镜像；V2 Runtime 使用每实例快照与原生 credential API。

| 操作 | 行为 |
|---|---|
| `PUT /v1/instances/{id}` | 创建停止态容器或更新期望配置；已有容器 CPU/内存立即更新，生产 disk hard limit 立即更新；省略 env 保留已有值，新实例省略时为 `{}`，显式 `env:{}` 清空；env 等待 rebuild |
| `start` | 已运行时幂等；缺少容器时按保留的 home 创建；启动前检查存储和连接 gateway 网络 |
| `stop` | 保留容器和 home；即使 quota 预检失败仍可停止；网关禁用账号时调用本接口 |
| `restart` | 同一个容器 stop/start，采用入口此时选择的公共版本；保留原容器 env 和 image |
| `rebuild` | 停止、删除旧容器，按当前 `INSTANCE_IMAGE` 和期望 env 重建并启动；home、backend password、project ID 保留 |
| `DELETE` | 移除容器和受管网络，保留 home/卷、quota 和状态 tombstone；再次 PUT 同 ID 恢复同一个人存储及密码 |

容器启动成功表示 Docker 已启动进程，OpenCode/OpenChamber 可能仍在初始化；网关应重试健康/认证请求。`applied_release` 从运行时实际 home 的 `.config/coding-fleet/current/state.json` 读取，兼容 `applied_release` / `release` 字段；只返回经过 ID 格式验证的值，不返回个人 config/状态正文。Docker 在容器命名空间解析 `current`，控制器不在宿主机上跟随 home 符号链接、不解包 tar，拒绝最终文件为 symlink/hardlink/目录。文件上限4 MiB，归档上限4 MiB+64 KiB，独立只读 Docker 客户端 I/O 超时5秒，读取循环截止5秒。结果缓存5秒，生命周期操作和容器 ID/StartedAt/status 改变使缓存失效；读取失败或还未生成时返回 `null`。

容器非正常退出（非0/143）、OOM 或运行中 healthcheck unhealthy 时，记录返回 `status:error` 和可行动的通用 `error`，指向配置、home 权限或内存检查。控制器主动 stop 成功后保存该次运行的 container ID/StartedAt/FinishedAt，明确停止的这次运行显示 stopped；该标识不会掩盖下一次运行的失败。不会转发 Docker `State.Error`、health 日志或 runtime 原始日志。错误来自当前容器状态，不写成永久故障；恢复后查询自动消除。

实例记录中的 `env` 和 `backend_password` 只通过带 token 的内部 API 返回。网关必须剥离这些字段后再返回浏览器，并用实例独立的 `OPENCHAMBER_UI_PASSWORD` 调用后端 `/auth/session`。每实例密码随机生成并持久化。状态与 env 明文保存于 mode0600 的 `${DATA_ROOT}/controller/state.json`，其父目录 mode0700。

运行时固定 `TMPDIR=/run/opencode-tmp`，使用 64 MiB、UID/GID 1000、mode0700、exec/nosuid/nodev 的独立 tmpfs。Bun 从中加载内嵌原生模块；通用 `/tmp` 和 `/run` 保持 noexec。TMPDIR 不接受用户环境变量覆盖。修改此挂载需要重建实例，单纯 restart 不会更新 Docker 挂载。

不设独立 disable API：账号启用状态由 gateway 管理，禁用必须撤销会话/连接并调用 `POST .../stop`。控制器不持有 gateway 账号数据库。

资源命名有固定前缀，并同时验证 project、controller-owner、instance 三个 Docker label。遇到同名外来容器/网络/卷返回 409；只操作受管资源。`GATEWAY_CONTAINER` 是管理员指定的网络接入端点例外，只做受管网络的 connect/disconnect。网络使用私有 user-defined bridge，保留模型/Git 出网，不发布后端宿主机端口；后端认证始终启用。

实例资源：CPU period/quota，memory=memory_swap（禁用 swap），PID512，UID/GID1000，init，只读根，cap-drop ALL，no-new-privileges，`/tmp` 256 MiB、`/run` 16 MiB、`/dev/shm` 64 MiB，local 日志 10 MiB×3，Docker restart policy=**unless-stopped**。宿主机/daemon 重启后由 Docker 恢复运行中的开发机；用户手动 stop 的实例保持停止。启动核对也会更新已有受管容器的 policy，不主动启动已停止容器。tmpfs 计入内存预算，日志不计入个人 XFS project，单独限制。

失败保留所有个人数据、卷和稳定 ID。明确未创建容器时回收本次新建网络；Docker 超时导致结果不确定时保留受管资源供重试检查。不存在删除个人数据的 API。

## 发布和输入验证

- 只接受契约字段，禁止 API 注入 image、mount、network。
- 实例 ID：32 位小写十六进制。release/rule ID：首字符字母数字，随后字母数字/下划线/连字符，共 1–64 字符；release `current` 保留。
- CPU 0.1–128，内存 128–1048576 MiB，磁盘 1–1048576 GiB。
- env 最多 128 项、编码后 64 KiB，值最多 8 KiB，禁止 NUL；key 为大写环境变量格式。
- 禁止 HOME/PATH、认证/配置路径、OpenChamber、平台、XDG 和进程加载器等系统变量。**不整体禁止 `OPENCODE_`**；普通自定义变量及 `OPENAI_API_KEY`、`ANTHROPIC_API_KEY` 等 provider 凭据允许。保留变量的精确名单在 `controller/models.py`。
- 普通 HTTP body 上限 3 MiB；draft、release 与 skill import 为 32 MiB。发布 JSON 编码后≤32 MiB、嵌套深度32、rules256、skills128、每 skill 最多512文件、单文件≤4 MiB、单 skill decoded≤16 MiB、全部 skills decoded≤24 MiB。
- skill key 为小写连字符名称，≤64字符；导入时将安全 Unicode 相对路径规范化为 NFC，拒绝控制字符、穿越、绝对路径、反斜杠、重复标准化名称、文件/目录冲突和嵌套 SKILL.md。历史字符串文件继续支持；扩展文件为严格 `{"base64":"...","mode":420|493}`。
- ZIP 压缩数据≤16 MiB，拒绝加密、symlink、device、特殊文件、重复成员和 zip slip；允许一层可选 wrapper。技能名只取根 `SKILL.md` frontmatter，不取上传目录名。
- 凭据处理覆盖 `config.provider.<id>.options.apiKey` 和 V2 的 `config.providers.<id>.settings.apiKey`，不递归拦截其他业务字段。literal key 从公开 draft/readback/新 release 中移除，仅在 provider 尚未配置且未被明确删除时迁移到独立凭据管理器。已有较新凭据不覆盖，DELETE 的 tombstone 防止读取旧 release 时复活密钥。env/file 引用保留。历史 immutable release 保持原字节，GET、activate 和系统策略快照使用脱敏副本；Runtime 不将 literal 写入个人 generation/state。
- SKILL.md YAML frontmatter 必须有匹配的 name，description 如有必须为文本，禁止 alias/anchor 与重复顶层键。拒绝 JS prototype 污染相关对象键。
- OpenCode `config` 按**配置运行时镜像自带的 `/opt/coding-fleet/config.schema.json`**验证。控制器从一个未启动、无网络的临时受管容器读取有界 tar 内容，按 immutable image ID 缓存 validator，再删除临时容器。不会执行镜像或访问远端 schema。模型 schema 与 runtime 一致，允许自定义模型字符串。发布/激活因此要求该镜像和 Docker 可用。
- config schema 失败返回最多8项 `{"loc":["body","config",...],"msg":"<固定类别>","type":"value_error"}`。路径来自有界、安全的 `absolute_path`；additionalProperties 定位父对象。文案只按 validator 关键字选择，不包含 jsonschema 原始 message、输入值、schema context、API key 或配置正文。
- 发布写入同文件系统临时目录，fsync 后 rename 成不可变 ID；只存 `release.json`。已有 ID 不覆盖。activate 验证已存发布并原子替换 current 文件，不重启任何实例。

日志不打印请求 body、env、password、token 或原始 SDK 异常。验证响应也不回显输入；非预期错误仅记录异常类型。Uvicorn 默认关闭 access log。

## 容器化验证

工作目录：仓库内的 `controller/`。

```bash
docker build --target test -t coding-fleet-controller-test:local .
docker run --rm --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m --cap-drop ALL --cap-add CHOWN --security-opt no-new-privileges --memory 512m --memory-swap 512m --pids-limit 128 coding-fleet-controller-test:local python -m pytest -q -p no:cacheprovider
bash run-smoke.sh
docker build --target production -t coding-fleet-controller:1.0 .
```

`run-smoke.sh` 新建唯一测试卷/网络；Python 测试在容器内通过真实 Docker API 开通完整运行时，无模型调用。使用可替换的独立 gateway 探测容器，真实删除并同名重建 gateway 后，仅通过 GET 实例触发恢复，再从新 gateway 验证 DNS/后端鉴权。还验证 quota-only PUT 后重建保留 env 和 API 返回实际发布 ID。脚本逐条打印精确 Docker 命令、workdir、`SMOKE_EXIT`，结束移除本次容器/网络/卷。测试 runner 只有 Docker socket，没有宿主机 DATA_ROOT、设备或特权挂载。构建镜像保留供复测。

当前复核结果与实际执行记录见 `REVIEW-VALIDATION.md`；首次 MVP 验证记录见 `VALIDATION.md`。
