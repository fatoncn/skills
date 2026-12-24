# 每日自动清理

[daily_cleanup.py](daily_cleanup.py) 是一份通用样例，约 200 行，设计成改完配置就能用，也方便继续加规则。它处理：

- 已合并、已推送、闲置的 worktree：整个移进废纸篓。
- 有未完成工作的闲置 worktree：只移走可重装的依赖。
- 指定目录下闲置的子目录，默认只有 DerivedData。
- 可选：Docker 的旧构建缓存和没有标签的旧镜像。

它**从不清空废纸篓**。剩余空间低于阈值时会弹通知，提醒用户自己清空。

## 上线步骤

1. 和用户确认范围、闲置天数、运行时间。Docker 那项会直接删除、没有废纸篓，要单独问，默认关闭。
2. 把 `daily_cleanup.py` 和 `../scripts/worktree_check.py` 复制到同一个固定目录，不要放在会被清理的 worktree 里。修改 `CONFIG`：
   - `worktree_roots` 写全所有放代码的目录，漏掉的目录如果借用了别处的依赖，脚本不会知道。
   - `regenerable` 只加亲自确认过能重新生成的路径。
3. 空跑：`python3 daily_cleanup.py`，看 `~/Library/Logs/disk-daily-cleanup/<日期>.jsonl`。
4. 按 [pitfalls.md](pitfalls.md) 的"规则验证"独立核对候选，把清单和真实大小给用户看。
5. 用户同意后手动真跑一次：`python3 daily_cleanup.py --run`，核对结果。
6. 装成 LaunchAgent，再用 `launchctl kickstart` 触发一次，确认在 launchd 环境里也正常。

## LaunchAgent

存为 `~/Library/LaunchAgents/local.disk-daily-cleanup.plist`，路径写绝对路径：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.disk-daily-cleanup</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string>
    <string>/Users/YOU/scripts/disk-daily-cleanup/daily_cleanup.py</string>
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

launchd 的 PATH 很短，也没有 shell 配置，所以要显式写 `PATH`。脚本每次从原文件运行，改完立即生效，改之前先空跑。停用：`launchctl bootout gui/$(id -u)/local.disk-daily-cleanup`。

## 加自己的规则

- 每条规则只回答"为什么不能动"，返回原因列表；空列表才是候选。查不了就返回 `check_failed`。
- 每个跳过的目录都记下原因。清得太少时，按原因计数就能看出是哪条规则误拦。
- 移动前重新检查一次，`Cleanup.move` 已经这样做。
- 一条新规则先只空跑几天，再真跑。
- 清理 agent 任务目录要格外小心：先归档笔记并核对数量和内容；用 agent 工具调用的**输入**判断最近有没有用过；目录里有仓库就跳过。这类规则和个人目录约定绑定太紧，样例没有包含。

运行几天后回看日志：有没有 `warning` / `error`，候选是否稳定，剩余空间是不是真的不再下降。如果每天清出的量一直很大，说明该回到源头去改。
