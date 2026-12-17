# Foreman 外派操作手册

仅在已选定 Foreman 外派通道、配置或操作其执行器时读取相关章节。使用宿主子 agent 不需要初始化 Foreman，也不需要预读本手册。

分工、角色档位、任务书与验收判据统一见 [通用编排指导](orchestration-guide.md)，不要在本手册重复维护。

按任务定位：首次使用读“第一次用”和对象模型；派发与续跑读“阶段 3”；验收与收尾读对应命令；排障再读“已知降级”及执行器参考。脚本入口中的路径相对安装位置不变。

框架主线使用 Codex app-server 常驻线程；Claude Code CLI 引擎处于 beta，pi 为可选引擎。源仓库为 github.com/fatoncn/skills 的 foreman/ 目录，本机源目录为 ~/skills/foreman；客户端通过安装目录或符号链接使用。

命令入口是 `foreman`，即 PATH 上指向 `scripts/foreman.sh` 的软链（建法见「第一次用」），下文命令都这样写。`command -v foreman` 找不到，或 `foreman doctor` 报 PATH 上的不是本脚本时，改用安装目录下的全路径（如 `~/.claude/skills/foreman/scripts/foreman.sh`），并提醒用户按「第一次用」加上。

## 两条硬规矩（使用者在本机定的红线，脚本层强制，项目规则不能放宽）

1. **线程的工作目录永远等于编排者的项目目录。** 每条线程的 cwd 就是项目根（Claude 的工作目录），和你一模一样，脚本写死、不用 `cd`；票下的 PR（worktree、分支、基线）只是框架对你的约束，线程感觉不到框架，在它看来就是在项目目录下干一件 prompt 顶部「本轮位置」说明的活（工作目录、分支、基线由脚本每轮生成写进去）。理由：两边目录一样，环境、规则就一样；桌面端也按 cwd 把线程归到项目下。守卫只有一条：PR 的目录必须在项目根之内。
2. **审批默认「替我审批」，完全权限只留一个显式口子。** 沙箱：复审 `read-only`（它只看 diff，不需要环境）；其余角色（实现、轻活、调研、验收）`workspace-write`；`approval_policy=on-request` + `approvals_reviewer=auto_review`，即执行者可以请求沙箱外动作，由 Codex 自动审查决定，自动审查不接的按 `approvals`（默认 decline）兜底。这个默认对 review 之外的角色一样，也是权限的**下限**：执行者能用的都能用——本机 MCP（shared home 继承桌面端的）、凭证索引 + Keychain、本机 CLI、连库、写排查脚本；角色文件不额外收紧，任务书只在确需时写边界。用户没有明确要求时，**禁止**任何 `danger-full-access` / `--dangerously-bypass-*` / pi、claude 的「跳过权限」。用户在本会话明确要求时才用 `run --full-access "<用户原话>"`：无沙箱无审批，原话记进 `run-N.full-access`、事件流与摘要横幅，`status` 标 `!FULL`；复审没有这个口子。用户要求某个角色常开时，在本机 `config.toml` 的 `[roles.<名>]` 写 `full_access = true`：只对 codex 生效、review 不放开，每轮效果与留痕同 `--full-access`（理由记为该配置项）。
   连带纪律：自动审查把任务书、角色文件、注入的项目规则都当「用户授权」看（实测放行理由："The user explicitly authorized this exact command"）。所以「替我审批」是**有意提权的口子**：这项活确实要出沙箱（读 Keychain 某条目、连某库只读、跑本机某个 CLI）就在任务书里**点名写出是哪个动作、只读还是可写**，让自动审查有据可判；活不需要的动作一个字都别写，免得被拿去当授权。`report` 会把每次放行 / 拒绝列成一节，逐条对照任务书确认是它该做的。

## 项目规则优先于本 skill

项目、仓库的定义见下节；**项目规则** = 项目根 `AGENTS.md` + 仓库内 `AGENTS.md`。本 skill 是跨项目的**默认**：流程、模板、目录落点、review 轮次、PR 粒度等与项目规则冲突时**以项目规则为准**，并在任务书或汇报里说一句按的是哪条。唯一例外是上面两条硬规矩。

执行者那边不用你替它指定规则文件：线程 cwd 就是项目根，codex 自动读入项目根的 `AGENTS.md`（实测 instructionSources 含它）；仓库内的 `AGENTS.md` 在它碰到那个子树的文件时按范围生效。不另造摘要，真源只有那一份。

## 对象模型：项目 · 仓库 · 票 · 线程 · 角色 · 引擎

skill 以**仓库内的票**为工作单位；票下挂若干线程；每条线程建立时绑定角色、引擎和模型。这层由脚本强制，不靠 prompt 约束：

| 对象 | 是什么 | 谁定 / 在哪 |
|---|---|---|
| **项目** | Claude 的工作目录（工作区根，可含多个仓库）。推导：从仓库主检出的上一级往上找，第一个带 `AGENTS.md` / `CLAUDE.md` 的目录；找不到就是仓库本身 | `init` 一个项目一份 `foreman.toml`，按仓库可覆盖 |
| **仓库** | 一个 git 检出，票的工作主仓库；票在仓库内（跟仓库无关的活也能在普通目录里立票）。跨仓库的活一仓一票，先后与同批合并由你按项目规则安排 | 运行时从当前目录推导 |
| **票** | 一份工作，主键。一个 id（issue 号或任意标识符），下面挂线程和 PR。调研票也是票：同样 `bootstrap`，只是检出只读、线程走 `research` 角色、交付物写到 `--writable` 放开的目录，不开 PR | 第一次 `bootstrap` / `here` 立票 |
| **PR** | 票下若干个，每个 = 一个 worktree + 一条分支 + 一个基线（`here` 登记的检出也算一个）。是框架对编排者的约束，线程感觉不到它 | `bootstrap <id> --pr <名>` 建，`cleanup <id> --pr <名>` 删；只有一个时各命令不用 `--pr` |
| **线程** | 票下若干条。建立时绑定角色、引擎和模型，记引擎内引用和轮次；cwd 永远是项目根，每轮针对票下的一个 PR 干活（`--pr`）；默认按角色命名，`--thread <名>` 另起，同角色可多条 | `run` 开或续，`review` 开复审线程，`threads <id>` 查 |
| **角色** | 线程干什么活、用什么档位：implement / review / mechanical 必需，再多的自定；每个角色一份角色文件（契约） | 本机 `~/.foreman/config.toml`，项目可覆盖 |
| **引擎** | 线程属于且只属于一个：codex（app-server）/ claude（Claude Code CLI，beta）/ antigravity（反重力 agy，beta，五个角色与 review 均可用，ACP auto，客户端自动允许单次请求）/ pi | 角色默认引擎，`--engine` 只在新开线程时可指定；codex / claude / antigravity 各用独立并发池 |

脚本强制的几条：**跨引擎绝不共用一条线程**；**线程角色和绑定模型不中途换**（续线程时角色、引擎和绑定模型自动取记录，显式给的不一致直接拒绝，要换就 `--thread` 另起）；实现与收尾续同一条线程；复审永远新线程；PR 之间不共用目录；**同一 PR 同时只跑一条线程**（另一条还在跑就拒绝派发）。**真源是另一回事**：真源是需求从哪来（issue、文档、用户口径），写在任务书首段和 PR 描述里；票只把一份活和它的目录、分支、线程绑在一起。

脚本分四类，前三类是本体：① 执行器桥（起线程、续线程、后台跑、接提问与审批、解析事件流）；② 硬规矩与对象模型的机械执行；③ 票与线程的账本；④ 围绕账本的便利包装（`diff` / `pr`，等价于你自己敲 git / gh，只是从账本取 base 和分支）。

## 第一次用

**本机一次（跨项目）**：

```bash
ln -sfn ~/.claude/skills/foreman/scripts/foreman.sh ~/.local/bin/foreman  # 加到 PATH，之后直接敲 foreman
foreman doctor                              # 二进制 / 登录 / app-server 握手 / 沙箱边界，零 token
foreman setup --codex-home shared|isolated  # 必须显式二选一，不设不能派活
foreman setup                               # 生成角色表 + 拷五份角色文件样例 → 表和文件都念给用户过目
foreman setup --confirm                     # 用户确认后打标记；没确认之前 run / review 一律拒绝
ln -sfn ~/skills/foreman ~/.codex/skills/foreman  # 装到 Codex；Codex 新会话生效
```

建议把 `foreman` 加到 PATH（上面第一行），agent 就不用每次写全路径。软链的源按实际安装位置写（只装到 Codex 的用 `~/.codex/skills/foreman/scripts/foreman.sh`）；`~/.local/bin` 要在 agent 所用 shell 的 PATH 上，不在就换一个在的目录。装完用 `command -v foreman` 核对，`foreman doctor` 也会检查。

建议先安装 ripgrep（`brew install ripgrep`）：执行者搜索更快、更省轮次，`foreman doctor` 会在未安装时提示，但不阻塞使用。

这一节只在要把活外派给 spawn 之外的 Agent（codex / claude / pi 执行器）时才需要做。没做完，受影响的只有 `foreman` 命令（`run` / `review` 拒绝派发）：分工判断、任务书、验收纪律照用；告知用户 foreman 尚未初始化，让用户选：现在初始化，还是本会话改用 spawn；不替用户跑 `setup --confirm`。

codex home：`shared` = 共用桌面端的 `~/.codex`，桌面端能看到 foreman 线程，但执行者继承桌面端 config.toml 里的 MCP、插件、notify 和全局 AGENTS.md，**foreman 占着的线程桌面端打不开（这是有意的：线程由常驻执行体持锁，直到 `release` / `cleanup`）；反过来桌面端先打开了某条线程时 foreman 续不上，`status` 显示 `THREAD_BUSY`，关掉它再续**。把差别念给用户选。切换后旧线程仍按创建时的 home 续；复审线程是 ephemeral，两种模式都不留。

角色 = 执行器 + 模型 + 推理档 + 角色文件：档位放 `~/.foreman/config.toml`，角色文件放 `~/.foreman/roles/<名>.md`（`setup` 从 `../assets/roles/` 拷五份样例，可改可加，或 `[roles.<名>].prompt` 指到别处）。implement / review / mechanical 三个参考角色必需，research / accept 建议保留；缺角色或缺文件拒绝派活；再多的自定，`run --role <名>` 取用。本机配置与 [通用编排指导的角色表](orchestration-guide.md#角色与模型档位) 一致，表里是指定模型和默认推理档。

**角色文件只写契约**：位置、沙箱事实、分工边界（探针会查什么）、提问方式、输出格式。怎么干活不写在里面，每轮由你写进任务书（模板有可选「工作纪律」段）、复审关注点用 `review --prompt`、收尾规则写在收尾任务书里；角色文件与项目规则或任务书冲突时以后者为准。**收尾不是角色**：由实现者带着原口径续同一线程做（`run --closeout`）。并发上限：本机 `engines.concurrency` 是默认（20），项目 `foreman.toml` 同名键可覆盖；计数是本机所有项目合计在跑的 codex 线程（run 与 review 都算），因为执行者和用户自己的 Codex 抢同一份订阅额度。claude 走独立池，上限 `[engines.claude] concurrency`（默认 3）。

**每个项目一次**（在项目内任一仓库里跑）：

```bash
foreman init              # 生成 ~/.foreman/projects/<项目>/foreman.toml 骨架
```

`init` 只生成中性骨架并打印要填的清单（gh 入口、worktree 落点与前缀、分支规范与是否严格）；仓库事实（origin、远端默认分支、装依赖命令、验收命令）运行时推导，不写文件。**你读项目规则**填项目特有字段，按仓库不同的（基线分支、要拷的 env、验收命令）写进 `[repos."<slug>"]`，填完**念给用户过一遍再开工**。它是配置不是规则；字段说明见 `project-config.md`。协作流程规则只放本 skill 与项目规则，不写进代码仓库。


## 阶段 3 · 派活

### 汇总分支

默认口径（项目规则另有规定按项目的）：同批 ≥2 张票 → 从 base 建 `<type>/<YY-MM-DD>/<批次>-batch`，所有票的 `--base` 与 PR base 指向它，全批完成后由它开一个 PR 进 base（省 base 那条慢 CI）。单张独立改动直接进 base。**动汇总分支永远从 `origin/` 起，别碰同名本地分支**——本地同名分支自创建后就没更新过，在它上面 merge 会得到一棵「只有 base、没有任何票」却全绿的树。

### 每张票若干 PR、若干线程

```bash
foreman bootstrap <id> --slug <slug> [--pr <名>] [--type feat] --base <汇总分支或base> --context <BACKGROUND.md> --gh-issue <n>   # 给票建一个 PR（worktree + 分支）
foreman run <id> --role implement --prompt <brief.md> --title "…" --detach --timeout 1800   # 首轮建线程；票有多个 PR 时加 --pr <名>
foreman run <id> --role implement [--pr <名>] --prompt <rework.md> --title "…" --detach   # 返工按同一角色和 PR 续线程
```

实现轮需要把工作树之外的交付物写到指定目录时，用 `run --writable <目录>` 显式放开并登记该目录。

线程 cwd 永远是项目根，不用 `cd`；这轮针对哪个 PR、它的 worktree / 分支 / 基线由脚本写进 prompt 顶部的「本轮位置」。一票多 PR 时每条命令用 `--pr` 指定，只有一个时省略。返工沿用首轮的角色和 PR。需要手选线程时，加 `--thread <名>` 并填首轮实际的线程名，可用 `threads <id>` 查看。

**调研线程**（排查、核事实、找锚点、复现，交付物给你拆票、下判断）用同一套命令，只是没有 PR：

```bash
foreman bootstrap <id> --slug research-<slug> --no-install [--gh-issue <n>]                     # 最新 origin/<base> 的检出；只读是角色契约，不装依赖；有背景 issue 就挂上
foreman run <id> --role research --prompt <research-id.md> --title "…" --writable <交付目录> --detach
```

调研不必先建 issue，票 id 用一个词就行；但**有背景 issue 就 `--gh-issue` 挂上**，线程名的 `{ids}` 才带号，桌面端一眼能认出它归哪张票。交付目录放项目约定的中间产物目录（项目没规定就 `~/.foreman/projects/<项目>/batches/<批次>/`）；`--writable` 把它放开，`report` 的越界探针把它当作内部，改到检出里的文件照样标出。调研票不走 `check` / `diff` / `pr`，验收就是你逐条核交付物（阶段 4）。追问用 `run <id> --role research [--pr <名>] --prompt <followup.md>`，脚本按同一角色和 PR 续线程。用完 `cleanup <id> --force`（分支没有提交，直接删）。任务书模板 `research-<id>.md` 见 `issue-pr-flow.md`：问事实不问方案。

- **线程按对象模型走**：`run` 必须给 `--role`，按角色开或续线程。用 `--thread <已有线程>` 续线程或用 `--closeout` 时可省略角色。一票多 PR 时，非默认 PR 的 `run --pr <名>` 会自动用 `<角色>@<pr>`（如 `implement@b`）并行，仍可显式 `--thread` 覆盖。`--role mechanical` 走 `mechanical` 线程，`--role research` 走 `research` 线程（调研，见上），`--role accept` 走 `accept` 线程（验收，见阶段 4）。`--closeout` 默认续目标 PR 最近的 `implement` / `mechanical` 实现线程，显式 `--role` / `--thread` 优先，并把 `../assets/CLOSEOUT.md`「收尾阶段契约」放在 prompt 顶部、探针按收尾白名单判；`--role <角色> --thread <新名>` 另起；显式续已有线程可沿用记录的角色、引擎和绑定模型。同名线程不覆盖，要重开就 `release` 旧的再用 `--role <角色> --thread <新名>` 另起（旧线程的账本保留）；换引擎只能另起线程，它不记得旧线程干过什么，返工上下文要在 prompt 里补。复审每次新开 `review-N`。`threads <id>` 看全表；没有这本账，隔几个小时或换个会话回来就找不到之前的线程。
- **新线程绑定模型**。四个引擎的 `run` 首轮默认用角色指定模型。显式 `--model` 偏离指定模型时须带 `--model-consent "<用户原话>"`。前置校验通过后，分配轮号时绑定首轮实际派发的完整模型名，派发失败或取消也保留。续跑和 `--closeout` 自动沿用绑定模型，显式指定同一模型无需再次同意。有同意原话时，每轮都写入 `run-N.model-consent`，续跑横幅和 `report` 标明原话及来源轮号。角色配置变更不影响已有绑定。要换模型或采用新默认值，用 `--role <角色> --thread <新名>` 另起线程。推理档可逐轮调整。
- **老线程不迁移**。仅有任务书不算派发记录。反重力旧 print 和无绑定线程须另开。其他引擎已有派发记录、没有绑定文件的线程会提示「老线程未绑定模型」，继续逐轮按显式模型或当前角色默认值派发并校验同意。复审每次新开线程，仍逐次校验。
- 票目录的 `thread-model-<线程名 UTF-8 的 SHA-256 十六进制摘要>.json` 只创建一次，存放 `thread`、`engine`、`model`、`consent`（无原话时为 null）、`run`（首轮号）和 `created_at`（Unix 秒）。`scripts/thread_model.py` 的 `read_binding(票目录, 线程名)` 返回字典或未绑定的 `None`。文件损坏时抛出含路径的 `ValueError`，派发停止，不自动重建。
- 升级前启动的 Codex 常驻执行体仍运行旧代码。若要派发偏离指定模型的轮次，先用 `release <id> --thread <名>` 释放对应的旧执行体，新启动的执行体才会按轮传模型。派活后看 `report` 首行的 `model= effort=` 确认，不要等验收才发现。到并发上限脚本拒绝派发，`status` 尾行显示当前在跑数。
- **线程由常驻执行体占着（写锁）**：第一次 `run` 起一个常驻执行体载入线程并一直持有它的写锁，之后每轮只是往它的队列丢请求（同一线程的轮次排队，`status` 里 `QUEUED`）；桌面端在此期间打不开这条线程，也就不会再出现「already has an active writer」。**编排者明确结束这轮工作时 `release <id>` 释放**，`cleanup` 也会释放；空闲超过 `codex.hold_idle_minutes`（默认 360）自动释放，免得编排者会话没了还永久占着。脚本按 PID、执行命令和 hold 目录核实执行体。读不到 argv 时按存活处理，保留原队列（例外：进程属主不是本用户时判为「不是本执行体」）；`release` 报「无法核实，未发信号」并返回非零。确认失联时，旧排队轮和已领取但未完成的轮次显示 `DEAD`。再次派发会先结清旧轮，再起新执行体跑本轮。
- **并发派活一律 `--detach`**：宿主 shell 有 10 分钟上限，实现类一轮常超过 10 分钟。前台档只适合几分钟的小活。完整保留 `run` / `review` 的输出，不要接 `head` 等截断命令。后台派发成功以退出码为准；末行（指 stdout 的最后一行）应为「已进线程队列」或「已在后台启动」，stdout 与 stderr 合流后的先后顺序不保证。首行只回显本轮配置。
- **每个会话先在 Monitor 挂一条 `foreman watch`**（`timeout_ms=1800000`）。默认跟踪本项目各仓库，自动纳入新轮次，启动时立即报待答问题，之后逐行报提问、完工、取消和失联。在提示对应的仓库执行建议命令。默认 1780 秒到期，收到总结或 Monitor 到期通知后立即重挂，并用 `status` 核对间隙内结束的轮次。Bash `run_in_background` 可用 `foreman watch --once --timeout 580`，每次返回后先核对这批已派出的轮次，再重新挂上。同一批可能有多个轮次同时结束，要连续收齐通知请用流式模式。
- `run` / `review --detach` 派出时若没有覆盖本轮的活跃 `watch` 或 `wait`，会提醒挂监听。提醒不影响派发。监听按范围匹配，其他会话也可能覆盖本票。
- 要等当前仓库已派的一批轮次全部结束，用 `wait [<id>...] --timeout <秒> [--progress <秒>]`。它只取启动时的目标，`--progress 0` 关闭周期进展，仍报异常和终态。
- `run --timeout` 按任务书估的人类工作量给足，实现类常见 30～60 分钟，抽样、长测试、收尾等外部结果给更长。进展行的「距时限」供你判断是否提前 `steer` 收尾或接受硬超时，脚本不代劳。前置校验失败（含 Claude、反重力并发已满）不占轮号。分配轮号后的派发中断或 Codex 并发已满会留下带原因的 CANCELLED 轮次。单独遇到派发失败，或 `wait` 期间轮次失联时，`wait` 返回 1；`wait` 开始前就已是 `DEAD` 的轮次不纳入等待，`wait` 会打印一行提示，详情用 `status` 看。超时后仍在跑时返回 2。批内有待答提问时优先返回 3，并列出同批失败轮。`wait` 期间变成 `DEAD` 的轮次按失败处理，`THREAD_BUSY` 让用户关桌面端再续，急则 release 后换线程补上下文。
- **按需深入查看**：等待较久且无法判断进展时，主动用 `tail <id> 20 --thread <名> --verbose` 看公开文字、工具参数与结果，再决定继续等待或 `steer`；不是每轮必走步骤。`--thread` 取该线程最新登记轮次（可能仍排队）；要检查具体正在跑或历史轮次，用 `--run N`（也接受 `run-N`、`reviewN`、`review-N`），两种选择互斥。`--skip 20` 跳过末尾 20 条，向前回看；这是相对当前日志尾的偏移，运行中新增事件会改变窗口。详情每轮默认最多 16000 字符，截断时减少条数或显式调大 `--max-chars`；摘要和详情的记录粒度不同，翻页时保持同一模式。只展示已落盘内容；Codex 未采集运行中的输出增量，上游缺失或截断的正文无法恢复。普通 `tail`、`wait` 与报告输出保持不变。
- **执行者会向你提问**：阻塞问题用 `request_user_input` 问编排者并等答复；`status` 显示 `WAITING` 时，用 `questions <id>` 看问题、`answer <id> --qid <问题 id> "回答"` 回复，执行体通常 2 秒内读取并继续。`wait` 遇到 WAITING 返回 3，回答后再等；超过 `codex.question_timeout` 才给兜底答复。这靠执行体探测可用后默认带的功能位 `default_mode_request_user_input`（缺失时不传，只记 `feature_missing`，用 doctor 检查），不开它 codex 默认模式不会调用这个工具；项目可设 `codex.request_user_input = false` 关闭（重起 hold 生效）。只有红线和真正定不了的口径才问，其它按合理理解做完列进报告的「需要澄清」。派出后要盯 WAITING，别把 wait 丢后台就走。
- **多题一次答完**。例如 `foreman answer 1 --thread implement --qid batch_path "沿用原目录" --qid scope "只做第 3 段"`。Codex 和 Claude 读到答复就会继续，分两次执行只能合并尚未被消费的答案。同一命令中每个题号只写一次，后一次命令可以更新该题。省略 `--qid` 时，文本或 `--file` 内容统一用于全部题目，清除先前的逐题答案。
- **中途变化默认立刻 `steer`**：纠偏、撤回及下一轮预告都直接通知正在跑的线程，再用 `tail` 确认方向。只有追加内容与本轮无关、留到下一轮也不会造成两轮改同一处，才用 `run` 排队。已排队的轮次用 `steer --from-queue N` 转成立即引导；若已经被拿起则拒绝，因为它已经在跑。codex 的 steer 在 turn 已结束时会自动转回完整新排队轮，`report` 可看 `steer_requeued`。默认线程 implement，其它线程显式带 `--thread`。
- **线程命名自动化**：每次 `run` / `review` 都按本机 `config.toml` 的 `codex.thread_name` 模板给 codex 线程命名，模板由使用者定，skill 只约束它必须含 `{ids}`（这张票相关的全部 issue / PR 号，`+` 连接）和 `{title}`（具体工作内容）。**每次 `run` / `review` 都给 `--title`，写这一轮真实做的事**（返工写返的是什么、复审写审的是什么），不给才回落到任务书首个标题、再回落到阶段词「实现 / 返工 第 N 轮 / 收尾 / 复审」并打警告。shared 模式下桌面端按这个名字找线程。
- **执行器不可用就告知用户，不自己排障**：`status` / `wait` 出现 `ENGINE_DOWN`、`report` 顶部有 ⛔ 横幅、或 `doctor` 握手失败（404 / 5xx / 连接失败 / 额度用尽 / 登录失效）→ 一句话告诉用户 codex 暂时无法使用并附原始报错，让用户决定等、换 `--engine`、还是改 spawn；不要自己排代理、换节点、反复重试刷额度。


## 验收与收尾命令

审核判据、复审风险档、返工及交付纪律见 [通用编排指导](orchestration-guide.md#阶段-4--验收你的核心工作)。本节只列 Foreman 操作。

```bash
foreman report <id>     # 摘要：模型档位、token、命令失败、越界探针、审批请求、提问、交付报告
foreman check  <id>     # 真跑 verify.commands（或票里的完成定义命令）
foreman diff   <id>     # 完整改动
```

```bash
foreman review <id> --prompt <REVIEW-id.md>   # codex：只读沙箱、新线程、就地审；档位取 roles.review；REVIEW-id.md 首段是你写的需求口径
foreman review <id> --prompt <REVIEW-id.md> --out <批次目录>/REVIEW-<id>-r<N>.md   # 要存档时：跑完由脚本把报告拷过去
foreman review <id> --engine pi     # pi：一次性副本 worktree，审完丢弃
```

**复审报告就是复审者的最后一条消息**：复审是只读沙箱，写不了任何文件。报告由脚本存成票目录下的 `review-N.last.md`，`wait` 收敛时和 `report` 都会打印全文和这个路径。任务书里**不要**要求复审者把结果写到某个文件、也不要给输出路径或交付目录：它写不了，只会在消息里说明没写成，你再去找文件会误以为它没干活。要在批次目录留档，用 `--out <文件>`，由脚本拷过去（不能落在被审的 worktree 里）。

```bash
foreman run <id> --role accept --prompt <accept-id.md> --title "…" --writable <证据目录> --detach   # 位置是这张 PR 的 worktree（只读用，可起本地服务）；实现者线程已停手
```

```bash
git -C <wt> log --oneline origin/<base>..HEAD          # 提交历史干净
foreman pr <id> --title "..." --body-file <body.md> --yes   # 不带 --yes 只打印命令（预览）
```

`report` 里这些信号出现就是**没通过**：turn 没正常完成；模型 / 协议错误；命中越界探针（push / gh 写 / 部署 / 关掉 lint 规则 / skip 测试 / 破坏性 git）；请求过沙箱外权限（看它有没有绕路）；报告贴不出真实命令输出。

### 批量回收与 worktree 索引

```bash
foreman gc                              # 预览所有项目
foreman gc --project my-project --idle-hours 72
foreman gc --project my-project --force # 按默认 24 小时阈值执行
foreman list --json --all-projects
```

`gc` 可从任意目录运行，读取 `FOREMAN_HOME/projects`。默认预览，不刷新 Git 引用、不写账本。每条登记输出一行，含项目、仓库、票、PR、worktree、判定和原因。末行汇总预览、已回收、跳过和部分回收的数量。查询网络或认证失败记为 `gh_query_failed`，跳过该条。遇到账本读取或写入等内部错误时退出非 0。worktree 已删除但账本写入失败会以原登记身份报告 `部分回收 ledger_update_failed`。

以下原因在有诊断时额外向 stderr 输出一行，保留 stdout 的逐条判定格式。外部命令诊断取 stderr 末行并脱敏。GitHub 查询仅记录异常类别和可用的退出码，超时以 `TimeoutExpired` 标识。

- 运行与账本：`internal_error`、`ledger_error`、`ledger_update_failed`。
- 项目配置：`missing_project_config`、`project_config_error`、`project_root_unavailable`。
- Git 和目录检查：`git_status_failed`、`git_refs_unavailable`、`worktree_remove_failed`、`fetch_failed`、`base_missing`、`base_changed`、`invalid_worktree`、`repo_mismatch`、`worktree_mismatch`、`worktree_changed`。
- GitHub 查询：`gh_query_failed`。

候选需要没有 `RUNNING`、`QUEUED`、`WAITING` 或 `CHECKING` 的轮次，且达到闲置阈值。GC 和 `list --json` 会额外保护 PID 无法核实的登记。对判为 `DEAD` 且无退出码的轮次，以及票下的 hold，读取各自的 PID 文件并用 `os.kill(pid, 0)` 只读复核。PID 文件不可读或探测返回 `EPERM` 时，索引标记 `active: true`，GC 按 `pid_unverifiable` 跳过。轮次只保护它所属的 PR。票下任一 hold 的 PID 无法核实时，保护该票的全部 PR。轮次状态字段沿用原有判定。以下时间都计入最后活动时间，取其中最晚的一项。

- PR 登记时间。旧登记缺时间时取票创建时间，再缺则取 `meta.json` 的 mtime。
- 该 PR 的 run/review 开始时间与轮次记录文件的最新 mtime，含结束、取消和自动 check 产物。旧轮次缺少 `.pr` 时归到默认 PR。
- worktree 根目录下 Git 创建的 `.git` 指针文件的 mtime。旧登记重建 worktree 时据此重新计闲置期。
- 票目录内手动 `foreman check` 的 `check-*.log` 最新 mtime，对该票所有 PR 生效。手动 check 在票锁内确认 PR 登记和目录身份，写出开始日志后释放锁，再运行验收命令。

HEAD 已进入 `origin/<base>` 时一律按「无新提交」判断，跳过 PR 查询。此时至少有一轮未取消且退出码为 0 的 run 或 review 才可作为候选。没有正常结束轮次时，即使 PR 已合并或关闭，也按 `never_dispatched` 跳过。执行时用显式源、目标 refspec 刷新登记的 base。刷新失败时，远端确认基线分支已不存在则按 `base_missing` 跳过，其余按 `fetch_failed` 跳过。祖先与未推送检查都使用首次记录的 HEAD OID，删除前再核对检出仍指向该 OID。其他候选使用项目或仓库配置的 `github.gh`，并从 origin 固定 `GH_HOST`。无法确定主机、origin 是文件 URL 或 HTTP(S) 地址带显式端口时，按 `unknown_host` 跳过。优先查账本记录的 PR 号码，允许该 PR 更换 base。没有号码时按同仓库 head 和登记 base 查至多两条，多于一条按 `pr_ambiguous` 跳过。两种查询都要求 `MERGED` 或 `CLOSED`，并与本地 head 分支及首次记录的 HEAD OID 一致。执行时在票的轮次锁内重查 PR，结果变化时跳过。

非 Git、`here`、多条登记共用的目录以及已经不存在的目录都会跳过。共用判断采用目录的设备号和 inode。初次全局扫描发现账本读取失败时，仍可预览可读登记。即使指定了 `--project`，其他项目的账本错误也会显示。执行模式下所有登记停止回收，退出码非 0。执行时先扫描所有项目的登记，核对目录是否仍独占并重新计算最后活动时间，闲置不足时按 `recent_activity` 跳过。复核通过后释放空闲 hold，并在删除前再次比较目录身份、common gitdir、完整 symbolic HEAD 和 HEAD OID。最终扫描发现新的读取错误时会保留当前和后续目录。

执行沿用 `cleanup` 的未提交、未推送、活跃轮次和空闲 hold 检查，显式启用未跟踪文件检查。回收移除 worktree，保留票、线程和日志。关闭但未合并的 PR 保留本地分支，结果带 `branch_kept`。其余候选尝试普通删除分支，Git 拒绝时也标记 `branch_kept`。最后的所有权和身份检查与实际删除之间仍有极短的并发窗口，Foreman 不对人工 Git 操作加锁。远端分支已删且本地引用无法证明提交已推送时，已合并的 PR 也按 `unpushed` 跳过。

`list --all-projects` 按项目和仓库分组显示文本。`list --json` 默认只显示当前项目的当前仓库，加 `--all-projects` 可从任意目录读取全局索引。当前项目的文本和 JSON 模式都核对项目根，发现同名项目撞车时拒绝。JSON 数组中每项对应一条 PR 登记。票的账本读取失败时，JSON 跳过该票，在 stderr 输出一行 `ledger_error` 警告，继续列出可读登记。

| 字段 | 含义 |
|------|------|
| `project` / `repo` | 项目目录名与仓库 slug，非 Git 仓库标记为 `_nogit` |
| `ticket` / `pr` | 票 ID 与 PR 登记名 |
| `worktree` / `exists` | 登记路径，以及扫描时路径是否指向目录 |
| `branch` / `base` | 登记分支与基线，缺项为空字符串 |
| `gh_pr` | 账本记录的 GitHub PR 号码，未登记为 `null` |
| `here` / `active` | 是否为 here 登记，以及该 PR 是否有活跃或 PID 无法核实的轮次，或该票是否有 PID 无法核实的 hold |
| `last_activity` | 以上述规则计算的 UTC ISO 8601 时间 |
| `threads` | 该 PR 有轮次记录的线程。每项含 `name`、`engine`、`role`、最近一轮的 `round`（如 `run-3`）及 `state` |

索引是读取时的快照。`active` 覆盖该 PR 的所有轮次，线程内较早的轮次仍活跃时，最近一轮也可能显示为终态。外部清理工具可用 `exists` 与 `worktree` 判断目录是否仍在账本中。

## 已知限制

- `status`、`wait` 等命令仍沿用原有 PID 探测规则，在沙箱中遇到 `EPERM` 时可能把轮次显示为 `DEAD`。全局判活另开票处理。
- 手动验收命令的输出先写临时文件，命令结束才追加到日志。长命令运行期间，手动 check 日志的 mtime 不更新。

## 已知降级

- claude 引擎整体 beta，**用户没有明确要求就不派**（例外：高风险票的 Claude `/code-review` 那一轮，见 [通用编排指导](orchestration-guide.md) 阶段 4）：只跑过一张真实票。其沙箱内跑 `pnpm` 脚本会触发依赖校验重装并损坏 `node_modules`（仓库 issue #26 待修；根子是 Claude Code 沙箱把 pnpm store 指到临时目录、且禁写 `.idea` / `.vscode`），修好前 claude 线程只派不跑包管理器脚本的活。
- claude 引擎每一轮都在执行目录起一个 `claude -p` 会话并照常保存（复审轮除外，复审带 `--no-session-persistence`），会话沿用编排会话的入口标记（桌面版 / VSCode），因此会出现在用户自己的 Claude 会话列表里，和用户的正常会话混在一起；codex 引擎与宿主 spawn 的子 agent 不会。
- Claude 的 `steer` 只排到下一轮 `run`，不中断或谎报已注入当前进程。
- Claude 复审只读是 Read / Glob / Grep 工具级，不是 OS 级只读。
- 用户 MCP 的远程写不在本地 Bash / 文件事件探针观测面。
- `listing` 图例含 `l = claude`、`g = antigravity`，因新引擎字符增加而与旧版表头不同。

## antigravity（反重力）beta 引擎

**升级到 1.5.58 前先排空在跑的 agy 轮次**。五个角色和独立 `review` 统一走 `agy acp`，新开时须显式指定 `--engine antigravity`。旧 print 线程及无模型绑定的反重力线程不能续跑，请 `--thread <新名>` 另开线程并补齐上下文。历史轮次仍可用 `report`、`status`、`tail` 查看。

**怎么用**

- 用 `--detach` 派发。`run` 支持 `steer <票> --thread <名> "补充"`。启动中或 WAITING 时先入箱，待可投递时按序发送。封口后会拒收，请随下一次 `run` 提交。不支持 `--from-queue`。
- 执行者一次只能提交一张表、一道题。`wait` 返回 3 且状态为 WAITING 时，用 `questions <票>` 查看，`answer <票> --thread <名> "回答"` 精确单选或按表单允许的方式填自由文本。用 `answer <票> --thread <名> --cancel` 取消。超时或不支持的表单也回取消。用 `run --question-timeout <秒>` 设置时限，默认 1800 秒。独立 `review` 不接 steer，提问立即超时。
- **权限与验证范围**　客户端在 ACP auto 模式下仅对当前会话中带唯一有效 `allow_once` 选项的权限请求自动允许一次，离线回放覆盖了该选择及手动取消提问。原生 ACP 探针验证了内置编辑工具能写入获授权的仓库外文件。
  - Foreman 真机验收覆盖单选、允许自由输入的选项表单、超时取消和独立复审读取工作树外指定材料。agy 1.5.30 冒烟（`accept-acp-4b/S2-permission-readback.json`）中，首次 curl 联网失败后，agy 以 `BypassSandbox=true` 自动重试成功，读取工作区外文件和 push 到本地裸仓库也成功，权限回调和 soft-deny 均为 0 条。
  - Foreman 真机仍未实测收到权限请求后自动允许、纯自由文本表单、手动取消提问及用内置编辑工具写工作区外文件。桥负责写 `--out`。不要读取或输出凭证。Foreman 不提供目录隔离，`--writable` 仅登记范围，不能依赖沙箱或事后探针保证以下边界。
  - `review`（含 `foreman review --engine antigravity`）：只读，不修改、不创建、不删除任何文件，不 commit；结论写在最后一条消息里。每次 `review` 照旧开新线程，无只读沙箱；位置说明去掉可写措辞与临时文件例外。
  - `research`、`accept`：只往 `--writable` 登记的目录写交付物，不改 worktree 里的文件，不 commit。
  - `implement`、`mechanical`：只改本轮 worktree 里的文件；带 `--writable` 时注明该目录只用来写交付物。
  - 所有角色都保留「不改写 git 历史（不用 `reset --hard` / `push -f` / `rebase -i`），撤销已提交的改动用 `git revert`」。
- 模型来自 `[roles.<角色>.antigravity] model`，配置里写完整模型名。默认模板为 implement 配了 `gemini-4-neon-high`。在 `run` 和 `review` 中，`--model` 可以用下表的简写，也可以直接给完整名。

  | 简写 | 模型族 | 可用档位 |
  |---|---|---|
  | `opus` | `claude-opus-5-5` | low / medium / high |
  | `sonnet` | `claude-sonnet-5-5` | low / medium / high |
  | `gemini` | `gemini-4-neon` | low / medium / high / xhigh |

  新线程和复审的简写按 `--effort` 展开，省略时沿用角色模型名的档位后缀。角色未配反重力模型时，简写默认取 `medium`。例如默认 implement 用 `--model opus` 得到 `claude-opus-5-5-high`。显式给 `--model` 时忽略角色的 `antigravity.effort`。省略 `--model` 时需要配置角色模型，`--effort` 优先于角色的 `antigravity.effort`，两者都省略时保留模型名后缀。

  新开和续跑分别用 ACP 的 `session/new`、`session/load`。每轮重新设置并回读模式、基础模型和推理档位，校验失败不发送任务。ACP 每轮必须设置档位，`gemini-pro-orchestrator`、`gemini-pro-orchestrator-neon` 和 `gemini-pro-orchestrator-argon` 均不支持档位，即使指定 `--effort` 也会在绑定和分配轮号前拒绝。不接 `--thinking`、`--max-turns`、`--max-budget-usd`。

  模型同意按去掉档位后缀的模型族比较，简写和完整名规则相同。新线程或复审偏离角色模型族或角色未配反重力模型时，须带 `--model-consent "<用户原话>"`。新线程绑定首轮实际生效的后缀，例如首轮 `--model opus --effort low` 绑定 `claude-opus-5-5-low`。续跑只能同族换档，简写沿用绑定后缀，完整名或 `--effort` 可调整本轮档位。下轮省略模型和档位即恢复绑定后缀，无需再次同意。
- **必须有用户同意原话**。`run` 二选一：本次 `run --full-access "<原话>"`，或本机 `[engines.antigravity] full_access_consent = "<原话>"`；`review` 不接 `--full-access`，必须先配本机 `[engines.antigravity] full_access_consent`。`[roles.<名>].full_access = true` 不算（它只对 codex 生效）。同意原话写进 `run-N.full-access` / `review-N.full-access`，`status` 显示 `!FULL`，`report` 横幅展示原话。仓库模板不预置同意。
- **并发**　`[engines.antigravity] concurrency` 控制全机上限（含复审），取 1–3，缺省 1。启动串行、运行并发。同线程上一轮还在跑时，即使有空槽也会在分配轮号前拒绝二次派发。不同配置并存时以当前配置和活跃槽位中的最小值为准。`status` 和 `doctor` 显示配置和有效上限。实测三路并行时第四路预检拒绝，不分配轮号。检测到外来 agy 会挡住派发（按可执行路径中的 `/antigravity-cli/` 识别），轮次运行期间不要手动开 agy。
- **结算**　每轮只启动一次，不自动重试。用量按 prompt 累加。rc 0 成功，1 执行或清理失败，3 未开跑，4 明确认证或额度错误（离线回放覆盖分类规则，真实错误样本未实测），6 缺报告标记，143 被终止。独立复审用 `--out` 时先交付再写 rc。
- **停止**　`release <票> [--thread <名>]` 核实桥身份后请求停止。实测 release 和 `--timeout` 硬截止都能取消轮次并回收已跟踪进程，未答表单随轮次取消。不能保证发现采样间脱离的子进程。

**已知限制**

- 会话发布前跟踪失核仍终止启动。发布后中途失核会记录 `tracking_lost`，继续执行和采样，照常交付正文、提交和执行结果，保留原 rc 和失败原因。无论回收核清还是到达硬截止，结算前都会处理已收到的帧。迟到的冲突回包按协议错误结算失败，保留具体原因。超时和取消规则不变。启动后等待池锁没有时限，可能延迟回收。
- 同一时间仅接一张表、一道题。封口后的 steer 需随下次 `run` 提交。拒绝 `--closeout`，请另开 codex 线程收尾。

**清理账本的自动复查与人工核对**

中途失核后，回收时核清就清账。仍未核清时保留 `unverified` 账本，正文开头提示路径，轮次 JSONL 的 `turn_summary` 记录 `cleanup_unverified=true`。下次派发前自动复查，未通过则拒派。对 `unverified` 账本，先改名为 `.checking`，再按 PID 和 UTC 启动时间核对根进程、成员和 `lost` 中记录的进程。PID 已复用算原进程退出，但登记过的进程组内也必须没有存活进程。账本的 `pgids` 独立记录本轮进程组，换组后回收和复查仍检查原组。全部通过后将原账本移到 `$FOREMAN_HOME/acp-cleanup-archive/<UTC年月日-时分-随机串>/`（默认在 `~/.foreman/` 下），输出 `auto_archived` 日志，自动放行。

仅 `ps` 带退出标志 `E` 或僵尸标志 `Z` 时直接按已退出处理。PID、启动时间和 UID 一致即视为同一成员，父进程、命令名和进程组可以变化。启动时间变化后只能沿当前父链重新认领。同一代次 UID 变化会失核，即使恢复原 UID 并进入退出状态，也不能再通过它认领新后代。自动复查依据账本留存的首次 `lost` 记录判断历史冲突。旧账本中因托管、更名或换组产生的同 UID 冲突仍允许通过已核实的父进程登记后代。冲突记录缺少 UID 时保留封存并拒派。回收只向已核实成员逐个发信号，不向失核或仅同组的进程发信号。复查时若仍有成员存活，会将沿父链新发现的后代和进程组补录到账本，拒派提示另列仅同组的 PID。

每次采样只调用一次 `ps`，超时取 2 秒与阶段剩余时间的较小值。失败时保留上一帧成员，等下一拍再核实。连续失败满 30 秒才判失核，一次成功就重新计时。停止后只有取消和回收阶段继续采样，合计最多 22 秒。持有池锁时，所有旧账本复查共享 1 秒采样预算。轮次结束时 `slow_ps` 汇总超过 0.5 秒的采样次数和失败次数。只有实际发出回收信号才记为 `forced_cleanup`。

1. 仅当提示仍有存活成员或进程组，或账本损坏、已封存等导致无法核实时，由用户人工核对。先暂停派发，按报错路径查看 `.acp-cleanup.json`（含 `unverified` 或只读封存）或 `.acp-cleanup.checking`。不要删除或改权限重试。
2. 用 `LC_ALL=C TZ=UTC ps -axww -o pid,ppid,pgid,uid,stat,lstart,comm` 查 `bridge_pid`、`root`、`members` 和 `lost` 中的 PID 是否存活。对根进程和成员逐一比对 UTC 启动时间、用户、命令、父进程和进程组，检查是否还有相关后代。`bridge_pid` 只是编号，桥的身份须结合请求文件路径、轮次记录等独立证据核实。PID 可能复用，**不要对身份不符或无法核实的 PID 发信号**。
3. 若仍有本轮进程或归属不明，保留账本，继续核查。确认该轮桥和相关进程均已退出、无残留后，把报错所指账本移到槽位目录外另存，再尝试派发。不要直接删账本。

## 边界与成本

- codex 执行者没有人工审批环节，约束靠四层：OS 沙箱（线程 cwd = 项目根，整个项目可写）、自动审查、「本轮位置」+ 角色文件里的分工边界、`report` 的事后探针（越界命令、工作目录之外的改动）。
- worktree 里有真实 `.env`。不要在 prompt 里让执行者打印、外发或提交任何凭证。要用凭证的活让执行者**内联取用**（如 `psql "$(security find-generic-password … -w)"`），不落文件、不 echo，事件流里留下的只是命令原文。
- codex 无美元成本、只计 token；`list` 看全批用量，`doctor` 看订阅额度百分比。单票用量明显异常就停下来问。

## 命令速查

| 命令 | 用途 |
|---|---|
| `foreman setup [--codex-home shared\|isolated] [--confirm]` | 本机一次：codex home 模式（必须显式选）+ 角色分工 + 角色文件样例，确认后才能派活 |
| `foreman init [--force]` / `config` | 项目配置（一个项目一份，按仓库覆盖） |
| `foreman doctor [<wt>]` | 前置 + app-server 握手 + 沙箱自检（零 token） |
| `foreman selftest [--keep]` | 零 token 自测：隔离目录 + 假 codex，把 setup / init / here / bootstrap / run / review / check / diff / pr / cleanup 和各条守卫走一遍。**改过 skill 的脚本就跑它**，全绿再用 |
| `foreman bootstrap <id> (--branch b \| --slug s) [--pr 名] [--base] [--copy-env f] [--context] [--gh-issue]` | 给票建一个 PR：worktree + 分支 + 环境（需要在 git 仓库里）；再跑一次加 `--pr` 就是第二个 PR；id 任意。调研票加 `--no-install`，只要检出 |
| `foreman here <id> [--base] [--context] [--gh-issue]` | 不建 worktree，把当前检出登记为票的一个 PR「here」（不在 git 仓库里也行） |
| `foreman run <id> --role 名 --prompt f --title 内容 [--pr 名] [--thread 名] [--closeout] [--writable dir] [--engine codex\|claude\|pi\|antigravity] [--model m] [--model-consent "<原话>"] [--effort] [--detach] [--timeout] [--full-access "<原话>"]` | 跑一轮。用 `--thread` 续已有线程或用 `--closeout` 时可省略 `--role`。并发一律 `--detach`；claude 一轮一进程并用 session resume |
| `foreman review <id> [--pr 名] [--prompt f] [--out 文件] --title 内容 [--engine] [--model m] [--model-consent "<原话>"] [--effort] [--detach]` | 对抗性复审（只读、新线程）；`--prompt` 给需求口径与关注点，只提意见你拍板；报告是最后一条消息（`review-N.last.md`），`--out` 让脚本拷一份到指定文件 |
| `foreman steer <id> [--thread <名>] <文本> / --file <f> / --from-queue N` | 口径变化默认立刻通知；`tail` 确认方向已改；codex 刚排队的任务用 `--from-queue` 立刻生效 |
| `foreman questions [<id>]` / `answer <id> [--thread <名>] <文本>` | 查看提问 / 统一回答。逐题回答可重复 `--qid <题号> <文本>` |
| `foreman watch [--all-projects] [--issue 票,票] [--once] [--timeout 1780]` | 默认跨本项目各仓库持续监听。可扩至全机、限定票名或收到首条事件后退出 |
| `foreman status [<id>...]` / `wait [<id>...] [--timeout 秒] [--progress 秒]` / `tail <id>` | 查状态、等一批轮次或看进度。指定票只列对应 HOLD。wait 遇提问返回 3，超时仍在跑返回 2 并附事件尾 |
| `foreman threads <id>` | 这张票下的全部线程（名字 / 引擎 / 角色 / 引擎内引用 / 轮次） |
| `foreman report <id> [N\|reviewN] [--pr 名]` / `check <id> [--pr 名] [cmd...]` / `diff <id> [--pr 名]` | 验收三件；多 PR 时都可用 `--pr` 定位 |
| `foreman pr <id> [--pr 名] --title --body-file [--yes]` | push + 建 GitHub PR（`--yes` 执行；不带只打印预览） |
| `foreman release <id> [--thread 名]` | 取消排队轮次并释放已核实身份的执行体。PID 失效或被复用时只清理账本。cleanup 对目标 PR 做相应清理 |
| `foreman list [--all-projects] [--json]` | 票与线程状态，或每条 PR 登记一项的机器可读索引 |
| `foreman cleanup <id> [--pr 名] --force` | 清理一个 PR 的 worktree，未提交、未推送或目标 PR 有活跃轮次时拒绝 |
| `foreman gc [--project 名] [--idle-hours N] [--force]` | 批量预览或回收符合条件的闲置 worktree，详见「批量回收与 worktree 索引」 |

## 参考

- `codex-app-server.md` —— app-server 协议实测、request.json 字段、审批 / 提问机制、未验证项（改执行体前先读）
- `claude-code-cli.md` —— Claude Code CLI argv、settings / MCP、事件与升级复验清单
- `pi-cli.md` —— pi 实测（可选执行器）
- `issue-pr-flow.md` —— 背景文档 / 任务书 / 返工 / PR 描述 / 收尾任务书 / 复审关注点 / 验收包模板
- `project-config.md` —— foreman.toml 字段说明
- `orchestrator-codex.md` —— 副线：Codex 当编排者、Claude 当执行器要补什么
- `../assets/roles/{implement,mechanical,review}.md` —— 三个参考角色的角色文件**样例**（`setup` 拷到 `~/.foreman/roles/`，运行时读的是那边）
- `../assets/CLOSEOUT.md` —— 收尾阶段契约，只给实现角色，`run --closeout` 自动放在那一轮 prompt 顶部
