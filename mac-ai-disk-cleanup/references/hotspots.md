# 占用热点

按"增长快、经常被忽略"排序。大小一律用 `scripts/disk_usage.py` 量，不用 `du`。

| 类别 | 常见位置 | 删了会怎样 | 怎么清 |
| --- | --- | --- | --- |
| agent 的 git worktree | `<仓库>/.claude/worktrees`、`<仓库>/.worktrees`、仓库旁的 `worktrees/` | 已合并且已推送的可从 git 找回 | `worktree_check.py` 判为 `remove` 的移进废纸篓 |
| 闲置 worktree 里的依赖 | `node_modules`、`Pods`、`.next` | 重装即可 | `deps-only` 列出的目录；一个 worktree 要么全清要么不清 |
| 测试临时目录 | `$TMPDIR/pytest-of-*`、`pytest --basetemp` 指向的目录、agent 用 `mktemp -d` 建的目录 | 一般没用；正在跑的不能动 | 确认对应进程已退出、没人打开后移走 |
| agent 任务目录 | 用户约定的数据或任务目录 | **不一定能再生成** | 先归档笔记，再逐个问用户 |
| Xcode DerivedData | `~/Library/Developer/Xcode/DerivedData` | 下次编译变慢 | 每个 worktree 一份，清闲置 14 天以上的 |
| 模拟器设备 | `~/Library/Developer/CoreSimulator/Devices` | 设备里的 app 和数据丢失 | 用户运行 `xcrun simctl delete unavailable`，或对指定设备 `simctl erase` |
| 模拟器运行时 | `xcrun simctl runtime list` | 要重新下载 | 在 Xcode 设置里删不用的版本 |
| Docker / Colima 等虚拟机 | `~/.colima`、`~/.orbstack`、`~/Library/Containers/com.docker.docker` | 见下文 | 见下文 |
| 包管理器缓存 | `~/Library/Caches`、`~/.npm`、`~/Library/pnpm/store`、`~/.cache/uv`、`~/.gradle` | 重新下载 | 用工具自带的清理命令 |
| agent 会话记录 | `~/.claude/projects`、`~/.codex/sessions` | **找不回**，也没法恢复会话 | 只报大小，由用户决定 |
| 没有轮转的日志 | 自动化脚本、`~/Library/Logs`、LaunchAgent 的输出文件 | 找不回 | 先确认写日志的进程已停，再移走；同时补上轮转 |
| 应用更新包 | `~/Library/Caches/*/org.sparkle-project.Sparkle`、`~/Library/Application Support/*` 里的更新目录 | 重新下载 | 退出应用后移走 |
| Spotlight 索引 | `/System/Volumes/Data/.Spotlight-V100` | 自动重建，期间搜索不全 | 见下文 |
| APFS 本地快照 | `tmutil listlocalsnapshots /System/Volumes/Data` | 少一个可回退的时间点 | 多数会自动过期；由用户决定 |

## Docker 和虚拟机

- 先看 `docker system df -v`。能再生成的只有构建缓存和没有标签的旧镜像。
- **卷、容器、带标签的镜像可能是唯一副本**。不要用 `system prune`、`--volumes`、`image prune -a`：最后一个会把当前没有容器在用的镜像全部删掉，包括本地构建的。
- 测试容器删除时没带 `-v`，会留下大量匿名卷。里面可能有数据，列出来由用户运行 `docker volume prune`。
- 列出的缓存大小会高估，因为各层互相共享。以 prune 自己报告的数字为准。
- 虚拟机的磁盘文件不会随 prune 自动变小，还要在虚拟机里做一次 trim，例如 `colima ssh -- sudo fstrim -av`。用 `du -k <磁盘文件>` 对比前后，不要看 `ls -l` 的大小，那是上限。

## Spotlight 索引

成千上万个 worktree 会让索引涨到几十 GB，且普通用户看不到，表现为"对不上账"。`sudo du -sh /System/Volumes/Data/.Spotlight-V100` 能确认。处理：在系统设置的 Spotlight 搜索隐私里排除代码目录，再由用户运行 `sudo mdutil -E /System/Volumes/Data` 重建。只重建不排除，很快又会涨回来。

## 和 df 对不上时

- 先看 Data 卷，不是 `/`；统一用 GiB（系统设置显示的是 GB，数字约大 7%）。
- 不要漏掉 `/System/Volumes/Data/System`（系统下载的资源和模拟器运行时）、`/private/var`（临时文件和交换文件）、`/opt`、`/usr/local`。
- 用 `du -x`，否则会走进已挂载的模拟器镜像，把同一份数据算两遍。
- 没有权限的目录（邮件、废纸篓、其他应用的数据）会被静默跳过。看命令的报错输出，需要时请用户授予"完全磁盘访问权限"。
- 系统设置里的"系统数据"包括所有隐藏目录，例如 `.git`、`node_modules/.pnpm`、`.colima`，不代表是系统占的。
- 内存紧张时交换文件会涨到几十 GB，重启后恢复。
