# 平台共享 Codex

管理员在 `/fleet/credentials` 的“共享 Codex 账号”区域点击“连接 Codex”，输入名称并获取设备码，在 OpenAI 页面完成授权。平台保存授权并同步模型目录；首次接入后，通过平台重启需要使用 Codex 的开发机，在模型列表中选择“平台 Codex”。

## 使用规则

- 可保存多个授权账号，管理员选择当前共享账号。新会话使用当前账号，已有会话继续使用原账号。
- 账号切换不会改派在途请求。停用或移除账号后，原绑定会话明确失败；请启用原账号或新建会话。
- token 刷新由单个 Broker 进程按账号串行处理。客户端中止模型调用不会丢弃正在刷新的凭据。
- 网络连接失败可重试；无法确认刷新结果、授权失效或刷新中途进程退出时，账号需要重新授权。重新授权保留平台账号 ID 和会话绑定。
- 额度不足直接返回可读错误，由管理员决定等待额度恢复或为新会话选择其他账号。
- 模型目录同步失败保留最近成功目录，并显示异常。刷新目录后通过平台重启实例以更新其模型列表。

## 请求路径

开发机 OpenCode 使用 `fleet-codex` provider，通过 HTTP Responses + SSE 请求 Gateway 的 `/fleet/models/codex/v1/responses`。Gateway 校验独立实例凭证和平台账号状态，然后转发至 CodexBroker。Broker 选择会话绑定账号、刷新 OAuth 凭据，向固定的 Codex 上游发送请求。

每实例凭证格式为 `cfm_<instance-id>_<secret>`，只能访问模型入口。OAuth access/refresh token 保存在 Broker 的私有 SQLite 中；开发机、公共版本和浏览器管理响应只得到各自需要的元数据或平台凭证。

`fleet-codex` 是保留 provider 名称，供应商和模型目录由平台生成。其他 API Key 供应商继续使用原有凭据管理流程。

## 运行与恢复

Compose 增加 `codex-broker`，仅连接 control 网络，不发布宿主端口、不挂载 Docker socket。默认单进程、单副本，内部接口沿用控制面 Bearer 认证。

专用命名卷 `codex-data` 持久化 `/data/codex.sqlite`，文件权限0600。表保存授权账号、待授权任务和用户/会话到账号的绑定。待确认授权可在页面刷新或 Broker 重启后继续查询；已进入一次性 token 交换但被中断的尝试明确失败，需要重新发起。

备份时同时保存 Gateway 账号库、Controller 归属状态、用户 home 和 CodexBroker 数据。使用 SQLite 一致性备份，或停止 Broker 后备份整个卷。恢复旧备份中的 refresh token 可能已经失效，需由管理员重新授权。移除账号会阻止旧绑定自动切到其他账号。

请求体上限32 MiB，Gateway/Broker 分别限制4个并发模型请求；Broker 内存上限1 GiB。实际用量受平台共享账号权益和上游限制约束。该模式管理平台的模型调用，不把用户开发机变成任意程序的网络沙箱。

## 验证

```sh
docker build --target test -t coding-fleet-codex:test codex-broker
docker run --rm coding-fleet-codex:test
FLEET_ACCEPTANCE=codex bash tests/run.sh
```

Codex 验收模式使用 `tests/compose.codex-test.yaml` 和只存在于测试镜像的假上游，浏览器实际完成设备码界面操作，再由原生 OpenCode 通过 Gateway 发起 Responses 请求；不消耗真实账号额度。真实设备授权和付费/额度消耗实测单独进行。

固定协议来源与请求转换见 [PROTOCOL.md](PROTOCOL.md)。
