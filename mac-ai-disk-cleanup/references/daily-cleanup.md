# 每日自动清理

[daily_cleanup.py](daily_cleanup.py) 处理 8 类东西。脚本不用改，每台机器的差别写在一份 JSON 配置里。

| 类别 | 清什么 | 默认 |
| --- | --- | --- |
| `worktree` | 已合并、已推送、没有本地文件、48 小时没人用的 worktree，整个移走，再清掉 git 里的登记 | 开 |
| `build_cache` | 留下来的 worktree 里 7 天没动过的构建产物和依赖 | 开 |
| `pytest_tmpdir` | 系统临时目录里，进程已经退出的 pytest 目录 | 开 |
| `derived_data` | 14 天没动过的 Xcode DerivedData，包括各工程共用的 `ModuleCache.noindex` | 开 |
| `app_updater` | 桌面应用更新后留下的安装包和解包目录，7 天没动过 | 开 |
| `basetemp` | `data_dir` 下 24 小时没动过、内容认得出来的测试临时目录 | 设了 `data_dir` 才开 |
| `task_dir` | `data_dir` 下 30 天没动过、agent 也没用过的任务目录，先归档 `.md` 笔记 | 设了 `data_dir` 才开 |
| `docker` | Colima 里 7 天没用的构建缓存和没有标签的旧镜像，再做 trim | 关 |

除了 `docker` 都是移进废纸篓，脚本**从不清空废纸篓**。剩余空间低于阈值时会弹通知，列出最大的几个目录和比上次多了多少。

它拿不准就不动：检查命令失败、会话记录读不了、时间解析不出来，都算"还在用"。移走之前会再查一遍占用。

`ModuleCache.noindex` 和 `app_updater` 比别的类别多几道检查，任何一条不满足都跳过：

- **`ModuleCache.noindex`** 是所有工程共用的。只要有 `Xcode`、`xcodebuild`、`swift-frontend`、`swift-build`、`swift-test`、`SourceKitService`、`clang`、`clang++` 在运行，或里面有文件被打开、14 天内改过（查到最深一层），就不动。删掉后首次编译会变慢。
- **Sparkle 应用**（`~/Library/Caches/<应用 ID>/org.sparkle-project.Sparkle/Installation`）：这个应用的 `Autoupdate` 或 `Updater` 还在运行就不动。它们可能没打开任何文件，只是在等应用退出再安装，所以按应用 ID 认，不只看文件占用。认不出属于哪个应用时，所有 Sparkle 目录都不动，原因是 `updater_unidentified`。
- **飞书 / Lark**（`~/Library/Application Support/LarkShell/update` 下的 `update.noindex` 和 `update_downloading`）：旁边有 `update.task` 说明更新还没装完，不动；`update` 目录里有任何文件被打开也不动。

清掉更新包只影响还没装的更新，应用会重新下载。

## 上线步骤

1. **先查 Spotlight**。对每个放代码或 worktree 的根目录跑一次，大于 0 就先排除，否则清出来的空间会被索引吃回去：

   ```bash
   mdfind -onlyin ~/code -count 'kMDItemFSName == "package.json"'
   ```

2. 和用户确认范围、闲置时间、运行时间。`docker` 会直接删除、没有废纸篓，`data_dir` 会移走任务目录，这两项单独问。
3. 预览安装。只读，列出它找到的代码目录、准备写的配置和定时任务，什么都不改：

   ```bash
   /usr/bin/python3 <skill 目录>/references/daily_cleanup.py --repair
   ```

   `discovered_roots` 是近 30 天 agent 会话用过的主检出所在的目录，和用户核对有没有漏。`warnings` 每条都要看。
4. 写配置文件 `~/.config/mac-ai-disk-cleanup/config.json`，只写和默认不同的项。代码不在 `~/code` 时一定要先写 `worktree_roots`，否则下面的空跑看不到它们：

   ```json
   {
     "worktree_roots": ["~/code", "~/work"],
     "generated_extra": ["src/generated/"],
     "low_space_gib": 80
   }
   ```

   脚本默认读这个位置，没有这个文件就用内置默认值；文件在但读不了或写错了会报错退出。放在别处时每次都传 `--config`。
5. 空跑，不加 `--run` 就是空跑。它不碰正式日志和锁，日志写在系统临时目录，路径在输出的 `log` 里：

   ```bash
   /usr/bin/python3 <skill 目录>/references/daily_cleanup.py
   ```

6. 按 [pitfalls.md](pitfalls.md) 的「规则验证」独立核对候选，把清单和真实大小给用户看。
7. 用户同意后加 `--run` 手动真跑一次，核对结果。
8. 装成每日任务，默认每天 04:00。再用 `launchctl kickstart` 触发一次，确认在 launchd 环境里也正常（标签以输出里的 `label` 为准）：

   ```bash
   /usr/bin/python3 <skill 目录>/references/daily_cleanup.py --repair --run
   ```

   ```bash
   launchctl kickstart gui/$(id -u)/local.mac-ai-disk-cleanup
   ```

判断"还在不在用"要读三处会话记录：`~/.claude/projects`、`~/.codex/sessions`、Orca 的 `agy-sessions`。没装的工具自动跳过；三处都没有，或某一处存在但读不了，worktree、构建缓存和任务目录就都不清，日志里记一条 `warning`，原因在 `detail`。`~/.foreman/projects` 没有就跳过，有但读不了时 worktree 和构建缓存不清。

## 换电脑、搬目录

都是同一条命令：先 `--repair` 预览，没问题再 `--repair --run`。它可以重复运行，每次做这些事：

- **配置**：没有就按找到的代码目录生成一份。已有的只改 `worktree_roots`（和下面说的 `log_dir`）：去掉已经不存在的，补上新找到的；其余设置原样保留，都还在就不改文件。换掉了哪些、补了哪些都写进 `warnings`，要确认搬家后的新位置在里面：补上的只是会话里出现过的目录，不一定就是搬走的那个。找不到替代的目录、或目录在没接上的外接磁盘里，也会写明。
- **`data_dir` 不会自动改**：里面的闲置目录会被移走，不能靠猜。它不存在时只在 `missing_data_dir` 里标出，要改由用户自己填。
- **`log_dir` 跟着目录一起没了**：改回默认的 `~/Library/Logs/disk-daily-cleanup`。还在、但放在代码目录或 `data_dir` 里面时只提醒：目录搬走后 launchd 可能打不开日志，建议移到外面。
- **启动器**：写 `~/.config/mac-ai-disk-cleanup/run.sh`，并把同目录的 `daily_cleanup.py` 软链指向当前脚本。
- **LaunchAgent**：已经有一份在跑清理的，沿用它的标签、文件名、运行时间和 `--config`，不会装出第二份。它用的配置和默认位置的配置同时存在时，`warnings` 会写明用的是哪份；它用的配置已经没了也会写明。有好几份时报错，用 `--label` 指定一份；`--label` 填的不是已有的那几份也报错。只是参数里提到这个名字、并不运行清理脚本的任务不会动，写进 `warnings` 请人看一眼。

写入前先校验 plist，不通过就什么都不改。新任务加载失败时放回原来的 plist 并重新加载，报错里有失败的命令和原因。

平时尽量不打扰：

| 情况 | 会怎样 |
| --- | --- |
| skill 换了位置 | `run.sh` 依次找 `~/.agents/skills`、`~/.claude/skills`、`~/.codex/skills`、`~/skills`，再看软链原来指的位置和安装时的位置。找到就更新软链，照常运行；旧副本没删也会用新的 |
| skill 整个没了 | 弹一次通知，之后不再弹；装回来自动恢复 |
| 一部分代码目录没了 | 只记日志（`root_missing`） |
| 代码目录全没了 | 弹一次通知；缺的还是同一组就不再弹 |
| `log_dir` 所在的代码目录或 `data_dir` 没了 | 日志先写到默认的 `~/Library/Logs/disk-daily-cleanup`，不会把旧目录重新建出来 |
| `data_dir` 没了 | 只记日志（`data_dir_missing`），`basetemp` 和 `task_dir` 跳过 |

想固定版本，先删掉 `~/.config/mac-ai-disk-cleanup/daily_cleanup.py` 这个自动软链（不删的话会复制进 skill 目录里的原文件），再把 `daily_cleanup.py` 和 `../scripts/worktree_check.py` 都复制到 `~/.config/mac-ai-disk-cleanup/`。那里是普通文件时，`--repair` 不会替换它，每天运行的也是它。

## 配置项

路径要以 `/` 或 `~/` 开头；只有 `build_caches` 例外，写相对 worktree 的路径。配置里有不认识的键、类型不对、路径格式不对，都会报错退出，不会悄悄用默认值。写了某一项就整个替换默认值，列表不会合并。

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `worktree_roots` | `["~/code"]` | 所有放代码的目录。漏掉的目录如果借用了别处的依赖，脚本不会知道 |
| `managed_worktree_roots` | `["~/orca/workspaces"]` | 由别的工具负责删除的 worktree 放在哪。这里面的 worktree 整树和缓存都不碰，由工具自己的规则清理（Orca 是 `orca workspace cleanup rules`）；但会查它们有没有借用别处的依赖。没有这类工具时填 `[]` |
| `worktree_idle_hours` | `48` | worktree 多久没有 git 活动和 agent 会话才算闲置 |
| `base_branches` | `main`、`master`、`staging`、`dev`、`development` | 合进 `origin` 的这些分支才算已合并 |
| `cache_idle_days` | `7` | 构建产物和依赖的闲置天数 |
| `build_caches` | `.next`、`.expo`、`android/app/build`、`ios/build` 等 | 构建产物，相对 worktree 的路径。没写这一项时，从 `dep_dirs` 去掉的目录名（如 `.next`）也不会从这里清 |
| `dep_dirs` | `node_modules`、`Pods`、`.next` | 可重装的目录名，任意深度，一个 worktree 要么全清要么不清 |
| `derived_data_idle_days` | `14` | DerivedData 的闲置天数，`ModuleCache.noindex` 也用它 |
| `app_updater` | `true` | 是否清理应用留下的更新包 |
| `app_updater_idle_days` | `7` | 更新包的闲置天数，看目录里最近一次修改 |
| `garbage_extra` | `[]` | 正则，匹配到的**未跟踪**文件不再保护 |
| `ignored_extra` | `[]` | 正则，匹配到的**被 git 忽略**的文件不再保护 |
| `generated_extra` | `[]` | 同上，但要匹配整个路径，目录以 `/` 结尾 |
| `empty_ignored_dirs` | `[]` | 被忽略的目录名，里面没有文件和软链时才放行 |
| `data_dir` | `null` | agent 任务目录的上级。设了才有 `basetemp` 和 `task_dir`；**里面每个闲置的子目录都可能被移走**，不要填 `~/Documents` 这类目录。放在 git 仓库里面时什么都不清 |
| `notes_archive_dir` | `<data_dir>-notes-archive` | 笔记归档到哪里，不能在 `data_dir` 里面 |
| `task_idle_days`、`task_min_kib` | `30`、`102400` | 任务目录的闲置天数；还在用的任务目录里，闲置子目录至少多大才清 |
| `task_skip` | `["worktrees"]` | `data_dir` 下第一层不碰的目录名，`basetemp` 和 `task_dir` 都跳过；点开头的也不碰 |
| `basetemp_extra_patterns` | `[]` | 正则，`*-tmp` 目录里额外认得的子目录名，要匹配整个名字 |
| `docker` | `false` | 只支持 Colima |
| `docker_keep_hours` | `168` | 保留最近多久的缓存和镜像 |
| `docker_bin`、`docker_socket`、`colima_bin`、`colima_disk`、`colima_trim_mount` | 自动查找；Colima 的默认位置 | 两个 `_bin` 没写时先查 `PATH`，再查 Homebrew 在 Apple 芯片和 Intel 上的目录。装在别处时改 |
| `low_space_gib` | `50` | 低于多少弹通知，`0` 为不提醒 |
| `space_extra_roots` | `[]` | 空间不足时额外要量的目录 |
| `log_dir` | `~/Library/Logs/disk-daily-cleanup` | 日志、锁和空间快照。不要放在代码目录或 `data_dir` 里面 |

`garbage_extra`、`ignored_extra`、`generated_extra` 都拿相对 worktree 的路径来匹配。脚本只拦得住 `.+` 这种什么都匹配的写法，拦不住写宽了的正则：每一条都要人工确认只会匹配能重新生成的路径。

内置规则已经把一些文件当作可丢弃：未跟踪的 `.log`、`.venv`、`.claude/`，被忽略的 `dist`、`build`、`out`、`coverage`、`ios/`、`android/` 等。上线前看一遍脚本里的 `GARBAGE`、`IGNORED`、`GENERATED`，如果用户在这些位置放手写的东西，先挪走。

## 上线检查清单

- [ ] 每个代码根目录的 `mdfind` 都是 0，并且确认过命令本身能查到东西
- [ ] `worktree_roots` 写全了，空跑日志里没有 `root_missing`
- [ ] 空跑日志里没有 `error`，每条 `warning` 都知道原因
- [ ] 候选清单独立核对过，用户同意
- [ ] `docker`、`data_dir` 两项单独同意过，或保持关闭
- [ ] `--repair` 的 `warnings` 是空的，或每条都知道原因
- [ ] `launchctl print gui/$(id -u)/<label>` 能看到任务，参数是 `run.sh --run --config <配置文件>`

## LaunchAgent

由 `--repair --run` 生成在 `~/Library/LaunchAgents/<label>.plist`，默认标签是 `local.mac-ai-disk-cleanup`。它运行 `/bin/sh ~/.config/mac-ai-disk-cleanup/run.sh --run --config <配置文件>`（写的是绝对路径）。配置总是写明，文件丢了就报错停清，不会退回默认值。任务里显式设好 `HOME` 和 `PATH`，因为 launchd 的 PATH 很短，也没有 shell 配置。launchd 自己的输出在 `<log_dir>` 的 `launchd.stdout.log` 和 `launchd.stderr.log`。

- 改运行时间：改 plist 里的 `StartCalendarInterval`，再跑一次 `--repair --run`，它会保留改过的时间并重新加载。
- 脚本和配置每次从原文件读，改完立即生效，改之前先空跑。改了 `log_dir` 要再跑一次 `--repair --run`。
- 停用：`launchctl bootout gui/$(id -u)/<label>`，再把 plist 移走，否则下次登录又会加载。标签和 plist 的位置以 `--repair` 输出的 `label`、`plist_path` 为准。

## 看日志

真跑的日志在 `<log_dir>/<日期>.jsonl`，一行一个事件，字段有 `timestamp`、`module`、`component`、`operation`、`status`、`level`。每个类别最后一行是 `run.succeeded`，带 `counts` 和 `skip_reasons`。大小是 `du` 的数字（`size_basis` 为 `apparent_du_sk`），会高估，真实释放量看清空废纸篓前后的 `df`。

进程检查失败或配置有误时什么都不清，弹通知并以非零退出。上一次还没跑完时直接退出，不算失败。

## 加自己的规则

- 先看配置项够不够用，不够再改脚本。
- 每条规则只回答"为什么不能动"，返回一个原因；`None` 才是候选。查不了就抛 `CheckFailed`，会记成跳过。
- 每个跳过的目录都记下原因。清得太少时，按原因计数就能看出是哪条规则误拦。
- 移动前重新检查一次，`Cleaner.execute` 已经这样做。
- 一条新规则先只空跑几天，再真跑。
- 清理 agent 任务目录要格外小心：先归档笔记并核对数量和内容；用 agent 工具调用的**输入**判断最近有没有用过；目录里有仓库就跳过。`task_dir` 已经这样做。

运行几天后回看日志：有没有 `warning` / `error`，候选是否稳定，剩余空间是不是真的不再下降。如果每天清出的量一直很大，说明该回到源头去改。
