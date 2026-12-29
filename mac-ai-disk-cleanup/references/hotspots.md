# 占用热点

按"增长快、经常被忽略"排序。大小一律用 `scripts/disk_usage.py` 量，不用 `du`。

| 类别 | 常见位置 | 删了会怎样 | 怎么清 |
| --- | --- | --- | --- |
| agent 的 git worktree | `<仓库>/.claude/worktrees`、`<仓库>/.worktrees`、仓库旁的 `worktrees/` | 已合并且已推送的可从 git 找回 | `worktree_check.py` 判为 `remove` 的移进废纸篓 |
| 闲置 worktree 里的依赖 | `node_modules`、`Pods`、`.next` | 重装即可 | `deps-only` 列出的目录；一个 worktree 要么全清要么不清 |
| 测试临时目录 | `$TMPDIR/pytest-of-*`、`pytest --basetemp` 指向的目录、agent 用 `mktemp -d` 建的目录 | 一般没用；正在跑的不能动 | 确认对应进程已退出、没人打开后移走 |
| 临时目录里的大块数据 | `/private/tmp`、`$TMPDIR` 下的 `tmp.*`（`mktemp` 建的）等，里面常是 DuckDB 库或批处理中间文件 | **不一定能再生成** | 逐个看，见下文 |
| agent 任务目录 | 用户约定的数据或任务目录 | **不一定能再生成** | 先归档笔记，再逐个问用户 |
| Xcode DerivedData | `~/Library/Developer/Xcode/DerivedData` | 下次编译变慢 | 每个 worktree 一份，清闲置 14 天以上的。`ModuleCache.noindex` 是所有工程共用的，没有在编译、没开着 Xcode 时才能清 |
| 模拟器设备 | `~/Library/Developer/CoreSimulator/Devices` | 设备里的 app 和数据丢失 | 用户运行 `xcrun simctl delete unavailable`，或对指定设备 `simctl erase` |
| 模拟器运行时 | `xcrun simctl runtime list` | 要重新下载 | 在 Xcode 设置里删不用的版本 |
| Docker / Colima 等虚拟机 | `~/.colima`、`~/.orbstack`、`~/Library/Containers/com.docker.docker` | 见下文 | 见下文 |
| 包管理器缓存 | `~/.gradle/caches`、`~/Library/pnpm/store`、`~/.pnpm-store`、`~/.npm/_cacache`、`~/.cache/uv`、`~/Library/Caches` 下的 `CocoaPods` 和 `Homebrew` | 重新下载 | 用工具自带的清理命令，不进每日清理，见下文 |
| Orca 托管的 worktree | `~/orca/workspaces` | 同上，但 Orca 自己有登记 | 先看 `orca workspace cleanup rules`，见下文 |
| agent 会话记录 | `~/.claude/projects`、`~/.codex/sessions`、`~/Library/Application Support/orca/agy-sessions` | **找不回**，也没法恢复会话 | 只报大小，由用户决定 |
| 多 agent 工具和 IDE 的本地索引 | `~/Library/Application Support/orca/ai-vault`、`DerivedData/*/Index.noindex` | 看是哪一种，见下文 | 见下文 |
| 没有轮转的日志 | 自动化脚本、`~/Library/Logs`、LaunchAgent 的输出文件 | 找不回 | 先确认写日志的进程已停，再移走；同时补上轮转 |
| 应用更新包 | `~/Library/Caches/*/org.sparkle-project.Sparkle/Installation`、`~/Library/Application Support/*` 里的更新目录（如 `LarkShell/update`） | 重新下载 | 先装完更新，确认更新进程已退出再移走，见下文 |
| Spotlight 索引 | `/System/Volumes/Data/.Spotlight-V100` | 自动重建，期间搜索不全 | 见下文 |
| APFS 本地快照 | `tmutil listlocalsnapshots /System/Volumes/Data` | 少一个可回退的时间点 | 多数会自动过期；由用户决定 |

## 临时目录里的大块数据

`/private/tmp` 和 `$TMPDIR` 下的 `tmp.*` 常有 agent 跑分析留下的几 GB 目录：DuckDB 库、导出的数据、批处理中间文件。逐个处理：

1. `lsof +D <目录>` 查有没有人在用，查不了就不动。
2. 看里面是什么。有 `.md` 笔记就先归档到别处并核对数量，数据是不是唯一一份要问用户。
3. 用 `/usr/bin/trash` 移走。

不要在定时清理里写"扫整个临时目录"的规则：`tmp.*` 这样的名字看不出是谁建的、还要不要。每日清理只认有明确前缀和进程锁的，例如 `pytest-of-*`。

## 包管理器缓存

空间紧张时手动清一次可以，**不放进每日自动清理**：

- 清了马上又要重新下载，空间很快涨回来，每次安装还变慢，离线时直接装不上。
- pnpm、uv 在 APFS 上用克隆或硬链接把文件放进各个 worktree。只清 store，已有的 worktree 还占着同一份数据，腾不出多少；之后新装的依赖是另一份，不再和旧的共享，总占用反而变大。

手动清时先停掉正在跑的安装和构建，用自带命令：`pnpm store prune`、`npm cache clean --force`、`uv cache prune`、`pod cache clean --all`、`brew cleanup`。Gradle 先 `./gradlew --stop`，再移走 `~/.gradle/caches`。这些命令多数直接删除，不进废纸篓。

## 应用更新包

- 飞书 / Lark 的 `update` 目录里有 `update.task`，说明更新还没装完，先重启应用装完再看。
- Sparkle 应用的 `Autoupdate`、`Updater` 会等应用退出后再安装。应用一直不退出，它们就一直留着，父进程变成 1，几 GB 的 `Installation` 也就一直清不掉：

  ```bash
  ps -axo pid,ppid,etime,command | grep -E 'Sparkle.*/(Autoupdate|Updater)( |$)' | grep -v grep
  ```

  `ppid` 是 1 本身是正常的，运行了好几天才算滞留。先让用户正常退出并重新打开对应的应用，更新装完它们会自己退出。还在的话核对属于哪个应用，经用户同意再对那个 PID 用 `SIGTERM`，不要按名字批量杀。

## Docker 和虚拟机

- 先看 `docker system df -v`。能再生成的只有构建缓存和没有标签的旧镜像。
- **卷、容器、带标签的镜像可能是唯一副本**。不要用 `system prune`、`--volumes`、`image prune -a`：最后一个会把当前没有容器在用的镜像全部删掉，包括本地构建的。
- 测试容器删除时没带 `-v`，会留下大量匿名卷。里面可能有数据，列出来由用户运行 `docker volume prune`，不要加 `-a`：不加时只删没有容器在用的匿名卷，加了会连没在用的命名卷一起删。
- 列出的缓存大小会高估，因为各层互相共享。以 prune 自己报告的数字为准。
- 虚拟机的磁盘文件不会随 prune 自动变小，还要在虚拟机里做一次 trim，例如 `colima ssh -- sudo fstrim -av`。用 `du -k <磁盘文件>` 对比前后，不要看 `ls -l` 的大小，那是上限。
- **Colima 可能不止一个 profile**，每个都有自己的虚拟机和磁盘。先看 `colima list`，再用 `du -k ~/.colima/_lima/_disks/*/datadisk` 量每一个。停着的 profile 也占空间，常被漏掉。非默认的 profile 要指明：`colima ssh -p <profile> -- sudo fstrim -av`，Docker 命令也要用 `docker context use` 或 `-H` 单独指到同一个虚拟机。每日清理的 `docker` 和其中的 trim 按默认 profile 设计，改 `docker_socket` 不会让 trim 跟着换虚拟机，非默认的 profile 要手动清。
- 顺序是先清匿名卷和缓存，再 trim；只做前一步，Mac 上看不到空间变化。

## Orca

- `~/orca/workspaces` 里是 Orca 建的 worktree。先看 `orca workspace cleanup rules`（自动清理规则）和 `orca workspace cleanup preview`（现在会删哪些、其余为什么留），能用规则解决就不另写脚本。
- 要删单个用 `orca worktree rm --worktree path:<路径>`，它会检查未提交的改动并停掉里面的会话。不要直接移走还在用的目录，也不要顺手加 `--force`。
- `agy-sessions` 是 Orca 里反重力的会话记录，删了找不回。它同时是判断 worktree 还在不在用的依据，`worktree_check.py` 和 `daily_cleanup.py` 都会读。

## 多 agent 工具和 IDE 的本地索引

对账时先认出它们，再分清是哪一种：

- **能重建的索引**：Xcode 的 `~/Library/Developer/Xcode/DerivedData/*/Index.noindex`。随所在的 DerivedData 一起清，下次打开工程会重建。
- **不能盲删的状态库**：和会话数据放在一起的 SQLite 库。例如 Orca 的 `ai-vault/session-search.sqlite` 是会话全文检索库，会话多了能到几百 MB。没确认能不能重建之前只报大小，不删；应用开着时更不能动，也不要只删 `.sqlite` 旁边的 `-wal`、`-shm`。
- 分不清属于哪一种，按状态库处理。

## Spotlight 索引

成千上万个 worktree 会让索引涨到几十 GB，且普通用户看不到，表现为"对不上账"。

先查有没有在索引代码目录，不用 `sudo`：

```bash
mdfind -onlyin ~/code -count 'kMDItemFSName == "package.json"'
```

- 大于 0：正在被索引。每个放代码或 worktree 的根目录各查一次，包括新增的，例如 `~/orca/workspaces`。
- 等于 0：换一个确实存在的文件名再查，并对一个没排除的目录跑同样的命令，确认能查到东西。以点开头的隐藏目录本来就查不到，要查它外面的根目录。

`sudo du -sh /System/Volumes/Data/.Spotlight-V100` 能看到索引的实际大小，由用户运行。处理：在系统设置的 Spotlight 搜索隐私里排除代码目录，再由用户运行 `sudo mdutil -E /System/Volumes/Data` 重建。只重建不排除，很快又会涨回来。

## 和 df 对不上时

- 先看 Data 卷，不是 `/`；统一用 GiB（系统设置显示的是 GB，数字约大 7%）。
- 不要漏掉 `/System/Volumes/Data/System`（系统下载的资源和模拟器运行时）、`/private/var`（临时文件和交换文件）、`/opt`、`/usr/local`。
- 用 `du -x`，否则会走进已挂载的模拟器镜像，把同一份数据算两遍。
- 没有权限的目录（邮件、废纸篓、其他应用的数据）会被静默跳过。看命令的报错输出，需要时请用户授予"完全磁盘访问权限"。
- 系统设置里的"系统数据"包括所有隐藏目录，例如 `.git`、`node_modules/.pnpm`、`.colima`，不代表是系统占的。
- 内存紧张时交换文件会涨到几十 GB，重启后恢复。
