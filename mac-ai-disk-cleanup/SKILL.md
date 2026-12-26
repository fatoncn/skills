---
name: mac-ai-disk-cleanup
description: 清理被 AI 编程 agent（Claude Code、Codex 等）占满的 Mac 磁盘：盘点真实占用、判断哪些能安全删、移进废纸篓并核对结果，也能搭每日自动清理。用户说磁盘快满了、空间不足、看看哪些能清理、worktree / node_modules / DerivedData / 模拟器 / Docker / Colima 太占地方、系统数据太大、du 和实际对不上、想定期自动清理时使用，即使没有提到 AI 或 agent。Use for freeing disk space on a developer Mac, stale git worktrees, APFS clone sizes and scheduled cleanup. 不用于 Linux 服务器或云存储清理。
---

# Mac + AI agent 磁盘清理

大量使用 AI agent 的 Mac，磁盘问题和普通电脑不同：占空间的主要是 agent 每天成批产生的 worktree、依赖、测试临时目录和构建产物，清完几天又会长回来。而且里面混着还没提交的工作，不能按"旧、大、像缓存"来删。

两件事最容易错：**大小算错**（APFS 克隆让 `du` 高估好几倍）和**误判为没用**（"旧"的目录可能还有未推送的代码，或正被别的目录引用）。下面的流程就是围绕这两点设计的。

## 底线

- 盘点阶段只读。删什么由用户按组确认；"清一下"不等于同意你列的每一项。
- 用 `/usr/bin/trash` 移进废纸篓，不用 `rm`。废纸篓由用户清空，这是最后一次反悔的机会。
- 没有废纸篓可退的操作（`docker ... prune`、删虚拟机、`simctl erase` / `delete`、删快照、需要 `sudo` 的），先说清会丢什么，由用户自己运行，或针对这一条明确同意后再做。
- 查不清就不动。检查命令失败、超时、没有权限，都算"不能删"，不算"没发现问题"。
- 不读取、不输出 `.env` 和凭据文件的内容，只报文件名。

## 流程

### 1. 先对账

```bash
df -k /System/Volumes/Data        # 真实的已用和剩余；看 Data 卷，不是 /
python3 scripts/disk_usage.py --children ~ ~/Library   # 按真实占用排序
```

`disk_usage.py` 给三个数：`apparent` 是 `du` 看到的；`private` 是这个目录独占的；`freed` 是把列出的这些一起删掉能腾出的。**给用户报 `freed`，不报 `apparent`**。整批的 `freed` 通常大于逐项相加，因为互相共享的数据要一起删才会释放。家目录很大时按子目录分几条命令并行跑。

**先查 Spotlight 有没有在索引代码目录**，这是常见的大坑：成批的 worktree 会让索引涨到几十 GB，而且普通用户看不到。不用 `sudo`：

```bash
mdfind -onlyin ~/code -count 'kMDItemFSName == "package.json"'    # 每个放代码或 worktree 的根目录都跑一次
```

大于 0 就是正在被索引，先让用户在系统设置里排除。每新增一个放 worktree 的根目录（例如 `~/orca/workspaces`），先排除再开始用。返回 0 时怎么确认、怎么处理，见 [references/hotspots.md](references/hotspots.md) 的「Spotlight 索引」。

各块加起来要能和 `df` 对上。差额照实说是"没能归因的部分"，不要硬塞进某一类；常见去处见 [references/hotspots.md](references/hotspots.md)。

### 2. 找热点

读 [references/hotspots.md](references/hotspots.md)，按表逐类查：在哪、怎么量、能不能再生成、怎么清。先看增长最快的，不只看最大的。

git worktree 用脚本判断：

```bash
python3 scripts/worktree_check.py --size ~/code ~/work    # 换成所有放代码的目录
```

Orca 管理的 worktree 先看 `orca workspace cleanup rules` 和 `orca workspace cleanup preview`，用 `orca worktree rm` 删，不要绕过它直接移走目录。

结论分三档：`remove`（删了不丢东西）、`deps-only`（有未完成的工作，只能清可重装的依赖）、`keep`。它会列出每个目录的**全部**拦截原因。如果某个原因拦下了大多数目录，先弄清是真有东西要保护，还是规则误判，再决定是否用 `--regenerable` 放行项目里能重新生成的文件。

合并方式是 squash 时，已合并的分支也会显示 `unmerged`。需要时用 `gh pr list --state merged --head <分支>` 核对，并确认 PR 合并时的最后提交就是本地 HEAD。

### 3. 和用户确认

用一张表给出：类别、真实可释放、删了会怎样（重装 / 重新下载 / 找不回）、建议。分成"可以直接清"和"需要你决定"两组，后一组逐项问。不要笼统地说"都能再生成"：依赖和构建产物可以，日志、测试数据、任务笔记通常不行。

### 4. 执行

- 分批移进废纸篓，每批动手前重新检查占用。盘点和执行之间可能隔了几分钟，agent 还在干活。
- 剩余空间很少时先清最大的一批，并请用户马上清空废纸篓。**移进废纸篓不会释放空间**，这时继续写入可能把磁盘写满。
- 任务目录里有笔记时，先把 `.md` 归档到别处并逐个核对，再移走原目录。
- 留一份清单：路径、分支、HEAD，方便找回。

### 5. 核对并汇报

- 移走的路径确实不在了，留下的仓库 `git status` 和之前一致，没有新增的失效符号链接。
- 用户清空废纸篓后再看 `df`，报**实际**释放量。和预估差得多就说明原因。
- 说清还剩什么没清、为什么。

### 6. 会长回来的，才考虑自动化

先问能否从源头减少：agent 用完就删 worktree、测试把临时文件写到系统临时目录、测试进程退出时关掉自己启动的服务。

仍需要定期清理时，读 [references/daily-cleanup.md](references/daily-cleanup.md)，给用户的机器写一份 JSON 配置 `~/.config/mac-ai-disk-cleanup/config.json`，[references/daily_cleanup.py](references/daily_cleanup.py) 会自动读，脚本本身不改。它默认只空跑，加 `--run` 才动手；先空跑、独立核对，用户同意后再真跑。

安装每日任务、换了电脑、代码目录或 skill 搬了家，都用同一条命令：`daily_cleanup.py --repair` 只读预览，给用户看过再 `--repair --run` 写入。`data_dir` 不会自动改，要由用户指定。

## 踩过的坑

判断"还在不在用"、写自己的检查，或结果看着不对时，读 [references/pitfalls.md](references/pitfalls.md)。
