# foreman.toml 字段说明（项目配置；项目规则在项目根 AGENTS.md，不在这里）

位置：`~/.foreman/projects/<项目目录名>/foreman.toml`，**一个项目一份、兼容多仓库**。项目 = Claude 的工作目录：从仓库上一级向上找第一个带 `AGENTS.md` / `CLAUDE.md` 的目录，找不到就是仓库本身；不在 git 仓库里时从当前目录向上找。
`foreman init` 只生成骨架（中性默认），项目特有字段由编排者按项目规则填；`foreman config show` 查看；改完直接生效。`init --force` 会覆盖手改，慎用。

## 三层怎么叠

| 层 | 在哪 | 例子 |
|---|---|---|
| 运行时事实 | 不写文件，每次从当前检出推导 | origin、slug、远端默认分支、lockfile → 装依赖命令、package.json → 验收命令 |
| 项目级默认 | 顶层各表 | worktree 落点、分支规范、gh 入口、review 轮次、规则文件 |
| 按仓库覆盖 | `[repos."<slug>"]`，键名与顶层同名 | `repo.default_base = "staging"`、`repo.copy_env = [".env.local"]` |

读取顺序：`[repos."<当前仓库 slug>"]` 同名键 > 顶层 > 运行时事实（仅 default_base / install_cmd / verify.commands 有回落）。派活时 `bootstrap --base` / `--copy-env` 可临时指定。仓库 slug = origin 的 `<owner>--<repo>`，`foreman doctor` 会打印。

## [project]

| 字段 | 含义 | 默认 |
|---|---|---|
| `root` | 项目根 | 探测 |

## [repo]（项目里每个仓库的默认）

| 字段 | 含义 | 默认 |
|---|---|---|
| `default_base` | 票与 PR 的基线分支 | 空 = 远端默认分支；按仓库写 `[repos]` 或 `--base` |
| `branch_template` / `branch_pattern` | 分支名模板与正则，`{type} {yy} {mm} {dd} {slug}` | `{type}/{yy}-{mm}-{dd}/{slug}` |
| `branch_check` | `strict` 不合规 bootstrap 直接拒；`warn` 只提示 | warn；仓库有校验脚本就改 strict |
| `worktree_root` / `worktree_prefix` | worktree 落点 `<root>/<prefix><issue-id>`；占位符 `{repo}` 仓库主 checkout、`{project}` 项目根、`{name}` 仓库目录名 | `{repo}/.claude/worktrees` + `foreman-`；按项目规则改 |
| `copy_env` | bootstrap 从主 checkout 拷进 worktree 的未跟踪文件 | 空；按仓库写 `[repos]` 或 `--copy-env` |
| `install_cmd` | bootstrap 装依赖命令（`--no-install` 跳过） | 空 = 按 lockfile 自动 |

## [verify]

`commands`：`foreman check <id>` 默认命令；空 = 取当前仓库 package.json 的 type-check / lint；票的完成定义可覆盖（`foreman check <id> "<cmd>" ...`）。

## [github]

| 字段 | 含义 | 默认 |
|---|---|---|
| `gh` | gh 入口，可以是包装脚本 | `gh`；项目要求包装脚本就填它 |
| `pr_draft` | 默认开 draft | true |

## [engines]

`concurrency`：codex 池从本项目派发时的并发上限，覆盖本机默认；`default`：角色没写 engine 时的默认执行器 `codex` / `claude` / `pi`。

`[engines.claude] concurrency`：Claude 独立池上限，默认 3；与 codex 一样按本机所有项目的活进程合计，两个池不混算。

`[engines.antigravity]`（beta，本机 `config.toml`，见[操作手册](foreman-operations.md#antigravity反重力beta引擎)）：`full_access_consent`（可写在全局 `config.toml`，也可写在项目的本机 `foreman.toml`，都在本机、都不进仓库）= 用户对「Foreman 不为 agy 提供目录隔离、完全权限运行」的同意原话（非空字符串；用户明确同意后才写，模板只留注释示例；`[roles.implement].full_access` 不算）；`bin` = agy 路径（环境变量 `FOREMAN_AGY_BIN` 优先，默认取 PATH 上的 `agy`）。`concurrency` = 全机 ACP 实际并发上限，含 run 和独立 review，取 1–3，缺省 1。不同配置同时在用时取活跃槽位与当前配置的最小值。

## 全局配置 `~/.foreman/config.toml`（本机一份，跨项目）

| 字段 | 含义 | 默认 |
|---|---|---|
| `codex.home` | 执行者的 CODEX_HOME 模式，**初始化时必须显式选**，不设 `run` / `review` / `setup --confirm` 拒绝：`shared` 共用桌面端 `~/.codex`（桌面端能看到线程；执行者继承桌面端 MCP / 插件 / notify / 全局 AGENTS.md）；`isolated` 独立 `~/.foreman/codex-home`（只共用登录态）。`foreman setup --codex-home <模式>` 写入；环境变量 `FOREMAN_CODEX_HOME=<路径>` 可绕过 | 无默认 |
| `roles_confirmed` | 角色分工是否已由使用者过目确认；false 时 `run` / `review` 拒绝派活 | false |
| `codex.thread_name` | 线程命名模板，须含 `{ids}`（相关 issue / PR 号）与 `{title}`（工作内容） | `foreman {ids}: {title}` |
| `engines.concurrency` | 在跑 codex 线程上限的本机默认（run + review，计数是所有项目合计）；项目 foreman.toml 同名键覆盖 | 20 |
| `engines.claude.concurrency` | 在跑 Claude 轮次上限，独立计数 | 3 |
| `roles.<名>` | 角色 = `engine` / `model` / `effort` + 角色文件；implement / review / mechanical 三个都必需，再多的自定 | Codex 档位 |
| `roles.<名>.claude` | 该角色在 Claude 引擎下的 `model` / `effort`；缺失则 `--engine claude` 直接拒绝 | 见[角色表](orchestration-guide.md#角色与模型档位) |
| `roles.<名>.antigravity` | 该角色在反重力引擎下的 `model`（带档位后缀 `-low` / `-medium` / `-high` / `-xhigh`，即默认档）和可选的 `effort`（换掉后缀；`--effort` 优先）；五个角色均可用，未配时派发报错提示配置或用 `--model` 加 `--model-consent` | 试行预置为 `implement` 用 `gemini-4-neon-high`、`mechanical` 用 `gemini-4-neon-medium` |
| `roles.<名>.full_access` | 该角色的 codex 轮次常开完全权限（无沙箱、无审批，同 `run --full-access`，理由记为该配置项）；review 角色不生效；用户明确要求才打开 | false |
| `roles.<名>.prompt` | 角色文件路径（契约：位置 / 沙箱事实 / 分工边界 / 提问 / 输出格式，不含干活纪律） | `~/.foreman/roles/<名>.md`，`setup` 从 `assets/roles/` 拷样例 |

项目 foreman.toml 里写同名 `[roles.<名>]` 可覆盖档位与角色文件。项目级 `[roles.*]` 修改 `model` 视为偏离角色表的指定模型，须经用户同意后再加。

四个引擎的 `run` 新线程在首轮绑定角色、引擎和模型。改角色默认模型后，已有绑定继续生效，续跑和收尾复用首轮同意原话。要用新的默认模型，请用 `--role <角色> --thread <新名>` 另起线程。旧 print 线程和无绑定的反重力线程须另开新线程。其他引擎的无绑定老线程不迁移，仍逐轮按显式模型或当前角色默认值派发并校验同意。推理档可逐轮调整。

## [codex]

| 字段 | 含义 | 默认 |
|---|---|---|
| `sandbox_network` | workspace-write 沙箱是否开 shell 网络 | true |
| `web_search` | 服务端联网搜索 | true |
| `approval_policy` / `approvals_reviewer` | `on-request` + `auto_review` = 「替我审批」 | on-request / auto_review |
| `approvals` | 自动审查不接、回到执行体时 `decline` / `accept` | decline |
| `request_user_input` | Default 模式是否开放提问工具；执行体用进程级功能位覆盖，修改后重起 hold 生效 | true |
| `question_timeout` | 执行者提问时等编排者回答的秒数；0 = 立即兜底 | 1800 |
| `hold_idle_minutes` | 常驻执行体占着线程（写锁）、空闲多久自动释放；`foreman release` / `cleanup` 之前桌面端打不开这条线程 | 360 |

## [claude]

| 字段 | 含义 | 默认 |
|---|---|---|
| `max_turns` | 每轮 Claude Code 最大 turn 数，可用 `run --max-turns` 覆盖 | 80 |
| `max_budget_usd` | 每轮 CLI 预算上限，可用 `run --max-budget-usd` 覆盖 | 5 |
| `question_timeout` | AskUserQuestion 等编排者回答的秒数；复审固定 0 | 1800 |

反重力角色的 `model` 写带档位后缀的完整名。`run` / `review` 支持 `--model opus|sonnet|gemini` 简写，依次对应 `claude-opus-5-5`、`claude-sonnet-5-5`、`gemini-4-neon`。新线程和复审的简写优先取 `--effort`，否则沿用角色模型后缀，角色未配模型时取 `medium`。Opus 和 Sonnet 支持 low / medium / high，Gemini 还支持 xhigh。显式指定 `--model` 时不套用角色的 `effort`，只有省略 `--model` 和 `--effort` 时才使用角色档位。这些派发偏离角色模型族或角色未配模型时须带 `--model-consent "<用户原话>"`。新线程绑定首轮实际生效的模型名和档位。已有绑定的 ACP 线程只允许同族换档，简写沿用绑定后缀，续跑的 `--effort` 只改变本轮后缀。完全权限同意另配在本机的 `[engines.antigravity] full_access_consent`。

反重力试行配置示例。初始化脚本只预置 `implement`，新装时需在本机 `config.toml` 补上 `mechanical`。

```toml
[roles.implement.antigravity]
model = "gemini-4-neon-high"
# effort = "xhigh"   # 可选：换成 gemini-4-neon-xhigh

[roles.mechanical.antigravity]
model = "gemini-4-neon-medium"
```

Claude 角色完整例子：

```toml
[roles.implement]
engine = "codex"
model = "gpt-6.3-astra"
effort = "medium"

[roles.implement.claude]
model = "claude-sonnet-5-5"
effort = "medium"
```
