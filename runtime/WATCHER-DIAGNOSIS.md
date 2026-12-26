# OpenCode V2 文件监听失败定位

定位日期：2026-10-21。目标版本：OpenCode 2.0.32 / OpenChamber 2.5.0。

## 根因

Controller 为 `/tmp` 配置了 Docker tmpfs，但没有显式指定 `exec`。Docker 实际挂载结果包含 `noexec`：

```text
tmpfs /tmp tmpfs rw,nosuid,nodev,noexec,relatime,inode64
```

Bun 会将内嵌原生模块释放到临时目录，再加载 `.node` / `.so`。`noexec` 不仅阻止执行程序，也阻止共享库的可执行内存映射。因此监听模块加载失败，OpenCode 最终记录 `watcher backend not supported`，已经加载的配置继续使用旧缓存。

对应配置位于 `controller/controller/service.py` 的容器 `tmpfs` 参数。配置文件能够成功写入；问题发生在原生模块加载和后续变更通知链路。

## 实验证据

1. 将同一个原生模块复制到 `/tmp` 并加载：默认 tmpfs 返回 `ERR_DLOPEN_FAILED: failed to map segment from shared object`。
2. 只给 `/tmp` 的挂载参数增加 `exec`：同一模块成功加载。
3. 相同镜像、用户、只读根、capability 限制和资源配额下，增加 `exec` 后，OpenCode 日志恢复 `backend=inotify`，配置修改被运行中的服务读到。
4. 保留 `/tmp` 的 `noexec`，另挂可执行 tmpfs `/run/opencode-tmp` 并设置 `TMPDIR=/run/opencode-tmp`：同样通过配置热刷新测试。
5. 屏蔽排查期间额外安装的 Parcel 包，第 4 项仍通过，证明不需要额外补装监听依赖。
6. 进程 `/proc/<pid>/maps` 显示 Bun 内嵌模块从新目录加载，例如 `.bun-1000-*.node` 和 `.bun-1000-*.so`，具有 `r-xp` 映射。

CPU 从 1 核增至 2 核、内存从 1 GiB 增至 4 GiB、提高 PID 限额、移除只读根或 no-new-privileges，均不能单独解决此故障。

## 可重复测试

本次隔离诊断脚本保存在 Git 忽略的 `test-results/v2-upgrade-20261020/`，使用假凭据，自动删除测试容器和卷。复现需使用排查时的镜像 `coding-fleet-runtime:watcher-diagnosis-2.0.32`（`sha256:b90e77a274e45f141a4535c2c53c1ad9e504ce528704efc707e5e633500fe729`），避免修复后的候选镜像改变实验条件：

```sh
sed 's/coding-fleet-runtime:v2-candidate/coding-fleet-runtime:watcher-diagnosis-2.0.32/g' test-results/v2-upgrade-20261020/repro-watch-no-release.sh | bash
# 失败：配置缓存不更新，watcher backend not supported

sed 's/coding-fleet-runtime:v2-candidate/coding-fleet-runtime:watcher-diagnosis-2.0.32/g' test-results/v2-upgrade-20261020/repro-watch-exec-tmp.sh | bash
# 通过：/tmp 显式 exec

sed 's/coding-fleet-runtime:v2-candidate/coding-fleet-runtime:watcher-diagnosis-2.0.32/g' test-results/v2-upgrade-20261020/repro-watch-private-tmp.sh | bash
# 通过：仅新增专用可执行临时目录

sed 's/coding-fleet-runtime:v2-candidate/coding-fleet-runtime:watcher-diagnosis-2.0.32/g' test-results/v2-upgrade-20261020/repro-watch-bundled-only.sh | bash
# 通过：专用临时目录，且不使用额外安装的原生包
```

## 修复方向与状态

建议为运行时提供独立、限容量、UID/GID 1000 所有的可执行 tmpfs，并通过 `TMPDIR` 使用它。这样可保留通用 `/tmp` 的现有挂载限制。另一项已验证的较小配置改动是在 `/tmp` 参数中显式加入 `exec`。

实现采用 `/run/opencode-tmp`：64 MiB tmpfs、exec/nosuid/nodev、UID/GID 1000、mode0700，并由入口固定 TMPDIR。Controller 和 Runtime 实机测试使用同一挂载契约，验收检查原生 inotify 监听与配置热刷新。无效的额外依赖尝试和临时诊断插桩已从产品源码移除。
