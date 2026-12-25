# 每日自动清理

[daily_cleanup.py](daily_cleanup.py) 处理 7 类东西。脚本不用改，每台机器的差别写在一份 JSON 配置里。

| 类别 | 清什么 | 默认 |
| --- | --- | --- |
| `worktree` | 已合并、已推送、没有本地文件、48 小时没人用的 worktree，整个移走，再清掉 git 里的登记 | 开 |
| `build_cache` | 留下来的 worktree 里 7 天没动过的构建产物和依赖 | 开 |
| `pytest_tmpdir` | 系统临时目录里，进程已经退出的 pytest 目录 | 开 |
| `derived_data` | 14 天没动过的 Xcode DerivedData | 开 |
| `basetemp` | `data_dir` 下 24 小时没动过、内容认得出来的测试临时目录 | 设了 `data_dir` 才开 |
| `task_dir` | `data_dir` 下 30 天没动过、agent 也没用过的任务目录，先归档 `.md` 笔记 | 设了 `data_dir` 才开 |
| `docker` | Colima 里 7 天没用的构建缓存和没有标签的旧镜像，再做 trim | 关 |

除了 `docker` 都是移进废纸篓，脚本**从不清空废纸篓**。剩余空间低于阈值时会弹通知，列出最大的几个目录和比上次多了多少。

它拿不准就不动：检查命令失败、会话记录读不了、时间解析不出来，都算"还在用"。移走之前会再查一遍占用。

## 上线步骤

1. **先查 Spotlight**。对每个放代码或 worktree 的根目录跑一次，大于 0 就先排除，否则清出来的空间会被索引吃回去：

   ```bash
   mdfind -onlyin ~/code -count 'kMDItemFSName == "package.json"'
   ```

2. 和用户确认范围、闲置时间、运行时间。`docker` 会直接删除、没有废纸篓，`data_dir` 会移走任务目录，这两项单独问。
3. 写配置文件，例如 `~/.config/disk-daily-cleanup/config.json`，只写和默认不同的项：

   ```json
   {
     "worktree_roots": ["~/code", "~/work"],
     "generated_extra": ["src/generated/"],
     "low_space_gib": 80
   }
   ```

4. 把脚本链到固定位置，skill 更新后自动用上新版本：

   ```bash
   mkdir -p ~/scripts && ln -s <skill 目录>/references/daily_cleanup.py ~/scripts/disk-daily-cleanup.py
   ```

   软链指向的目录要一直在，不能是会被清理的 worktree。想固定版本就改成复制，把 `daily_cleanup.py` 和 `../scripts/worktree_check.py` 放进同一个目录。
5. 空跑，不加 `--run` 就是空跑。它不碰正式日志和锁，日志写在系统临时目录，路径在输出的 `log` 里：

   ```bash
   /usr/bin/python3 ~/scripts/disk-daily-cleanup.py --config ~/.config/disk-daily-cleanup/config.json
   ```

6. 按 [pitfalls.md](pitfalls.md) 的「规则验证」独立核对候选，把清单和真实大小给用户看。
7. 用户同意后加 `--run` 手动真跑一次，核对结果。
8. 装成 LaunchAgent，再用 `launchctl kickstart` 触发一次，确认在 launchd 环境里也正常。

判断"还在不在用"要读三处会话记录：`~/.claude/projects`、`~/.codex/sessions`、Orca 的 `agy-sessions`。没装的工具自动跳过；三处都没有，或某一处存在但读不了，worktree、构建缓存和任务目录就都不清，日志里记一条 `warning`，原因在 `detail`。`~/.foreman/projects` 没有就跳过，有但读不了时 worktree 和构建缓存不清。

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
| `derived_data_idle_days` | `14` | DerivedData 的闲置天数 |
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
| `docker_bin`、`docker_socket`、`colima_bin`、`colima_disk`、`colima_trim_mount` | Homebrew 和 Colima 的默认位置 | 装在别处时改 |
| `low_space_gib` | `50` | 低于多少弹通知，`0` 为不提醒 |
| `space_extra_roots` | `[]` | 空间不足时额外要量的目录 |
| `log_dir` | `~/Library/Logs/disk-daily-cleanup` | 日志、锁和空间快照 |

`garbage_extra`、`ignored_extra`、`generated_extra` 都拿相对 worktree 的路径来匹配。脚本只拦得住 `.+` 这种什么都匹配的写法，拦不住写宽了的正则：每一条都要人工确认只会匹配能重新生成的路径。

内置规则已经把一些文件当作可丢弃：未跟踪的 `.log`、`.venv`、`.claude/`，被忽略的 `dist`、`build`、`out`、`coverage`、`ios/`、`android/` 等。上线前看一遍脚本里的 `GARBAGE`、`IGNORED`、`GENERATED`，如果用户在这些位置放手写的东西，先挪走。

## 上线检查清单

- [ ] 每个代码根目录的 `mdfind` 都是 0，并且确认过命令本身能查到东西
- [ ] `worktree_roots` 写全了，空跑日志里没有 `root_missing`
- [ ] 空跑日志里没有 `error`，每条 `warning` 都知道原因
- [ ] 候选清单独立核对过，用户同意
- [ ] `docker`、`data_dir` 两项单独同意过，或保持关闭
- [ ] LaunchAgent 的参数里有 `--config` 和 `--run`，路径都是绝对路径

## LaunchAgent

存为 `~/Library/LaunchAgents/local.disk-daily-cleanup.plist`，路径写绝对路径：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.disk-daily-cleanup</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string>
    <string>/Users/YOU/scripts/disk-daily-cleanup.py</string>
    <string>--config</string>
    <string>/Users/YOU/.config/disk-daily-cleanup/config.json</string>
    <string>--run</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin</string>
  </dict>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>4</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardErrorPath</key><string>/Users/YOU/Library/Logs/disk-daily-cleanup/launchd.log</string>
</dict></plist>
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.disk-daily-cleanup.plist
```

```bash
launchctl kickstart gui/$(id -u)/local.disk-daily-cleanup
```

launchd 的 PATH 很短，也没有 shell 配置，所以要显式写 `PATH`。加载前先建好日志目录： `mkdir -p ~/Library/Logs/disk-daily-cleanup`。脚本和配置每次从原文件读，改完立即生效，改之前先空跑。停用：`launchctl bootout gui/$(id -u)/local.disk-daily-cleanup`。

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
