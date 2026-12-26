# Controller：实例、配额和配置权威

Controller 是内部控制面。它通过 Docker socket 管理用户开发机，所有 `/v1/*` 接口要求内部 Bearer token。它不维护浏览器账号表，不替 Gateway 判断“当前登录用户是谁”。

## 模块结构

| 文件 | 作用 |
|---|---|
| `controller/app.py` | FastAPI 工厂、内部认证、请求边界、路由和异常脱敏 |
| `controller/config.py` | DATA_ROOT、镜像、网关容器、存储模式、共享卷及配额配置 |
| `controller/models.py` | 实例/草稿/发布/技能/凭据的结构与大小校验 |
| `controller/service.py` | Docker 生命周期、网络协调、统计、草稿/发布、技能导入、凭据管理 |
| `controller/storage.py` | 持久状态、进程锁、实例锁、原子写入与 fsync |
| `controller/quota.py` | XFS project quota 预检、设置、读回及统计 |

同步路由在线程池执行 Docker/文件系统工作；单次操作有超时。DATA_ROOT 上的进程锁只允许一个 Controller 进程占用状态，各实例操作另行串行化。组合草稿/发布/凭据操作按既有锁顺序处理，避免新增相反锁序。

## 持久化布局

```text
DATA_ROOT/
  controller/state.json        owner、实例期望配置、配额归属
  controller/draft.json        revision + release 草稿
  releases/current            当前公共版本 ID
  releases/<id>/release.json   不可变公共版本
  credentials/credentials.json 管理员凭据及迁移状态，仅控制器读取
  credentials/defaults.json    升级期间供 V1 实例及回退镜像使用的默认快照
  credentials/instances/<id>/opencode.json 只读挂载到实例 /etc/opencode 的模型策略快照
  credentials/instances/<id>/credentials.json 同一只读目录内的平台凭据快照
  users/<id>/home/             XFS 模式的个人目录
```

开发模式个人 home 使用 `coding-home-<id>` 命名卷。release/credential 共享命名卷通过 `SOURCE_RELEASE_VOLUME`、`SOURCE_CREDENTIAL_VOLUME` 传入，并校验真实挂载关系。

凭据目录为 root:1000 可遍历，默认快照为0640；仅元数据可经 API 返回。控制器因此需要 CHOWN，生产配额还需要 XFS 相关权限，配置以根 Compose 及本目录 README 为准。

## 生命周期和资源归属

- 用户 ID 与实例 ID 一致。容器、网络、卷名称分别为 `coding-user-<id>`、`coding-net-<id>`、`coding-home-<id>`。
- 名称不是充分归属依据：访问或删除资源前核对 controller owner、instance、project labels；不要接管同名外来资源。
- PUT 保存期望配置并更新可在线调整的配额。省略 `env` 保留原值，显式 `{}` 清空；新环境变量在 rebuild 时采用。
- start 启动实例；restart 对同一容器 stop/start；rebuild 用期望配置重建并启动，保留 home；DELETE 移除执行资源但保留个人数据和归属状态。
- Gateway 容器重建后会丢失动态网络连接，`reconcile_gateway`/`reconcile_all` 负责将当前网关重新连接到有效实例网络。
- 实例运行普通用户、只读根、有限额临时目录、无特权及独立后端密码，OpenChamber 端口不直接发布到宿主机。
- Controller 固定 `TMPDIR=/run/opencode-tmp`，对应 64 MiB、UID/GID 1000、mode0700、exec/nosuid/nodev 的独立 tmpfs；普通 `/tmp` 和 `/run` 保持 noexec。TMPDIR 属于保留环境变量。
- `applied_release` 必须读取 Runtime 实际状态，不能用当前激活版本推测；不可读时返回未知。

## 发布、技能与凭据

草稿 GET 首次从当前发布版本或空配置初始化，PUT 按 revision 做 CAS。`publish_draft` 在锁内取得同一草稿快照、校验 revision、创建不可变版本，并按请求决定是否激活。激活不启动或重启用户容器。

配置 schema 来自所选 Runtime 镜像中的 `config.schema.json`，缓存按实际 image ID 建立。新增模型配置能力应验证真实镜像 schema，不能只放宽 Pydantic 外壳。

技能导入仅返回规范化文件集合，不发布、不执行脚本。ZIP 和目录都按 frontmatter.name 识别技能；路径规范化、冲突检测、二进制和执行位约定与 Gateway/Runtime 保持一致。

平台 API Key 独立保存。平台启动/重启/重建实例前，Controller 从激活版本和凭据生成每实例系统配置；发布或轮换不会改写运行实例的快照。系统配置只读挂载到 `/etc/opencode`，以 `provider.use` 限制供应商。开发模式使用 Docker volume subpath（Engine API 1.45+），生产模式挂载对应目录。旧格式和 V2 格式的 Provider apiKey 均有脱敏迁移，保留 env/file 引用、不覆盖新凭据，并防止删除后被旧版本重新导入。

配置 `CODEX_BROKER_URL` 后，Controller 在快照生成时读取集中模型目录。Broker 不可用应明确失败，不能当作空目录覆盖当前策略。已连接时生成保留供应商 `fleet-codex`（原生 Responses、HTTP、无压缩）及指向 Gateway 的地址。每实例 `model_proxy_token` 只存于私有状态，经 `/v1/instances/<id>/model-access` 供 Gateway 验证；实例拿到的快照是平台代理凭证，不含 OAuth token。

## 存储模式与验证

`xfs` 模式要求实际文件系统、project quota accounting/enforcement、设备访问和目录归属均符合条件，预检失败拒绝开通。`development` 模式明确不强制磁盘额度，统计不得伪装为已执行。

本目录作为 Docker build context。`Dockerfile` 的 `test` 阶段运行 `tests/test_controller.py`；`run-smoke.sh` 使用真实 Docker 开通隔离实例，覆盖网络、重建、版本及凭据挂载。XFS mock 测试只能证明分支逻辑，硬配额和 EDQUOT 需要目标 Linux 验证。
