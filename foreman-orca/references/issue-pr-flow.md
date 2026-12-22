# 任务书与交付模板（Orca 版）

十份文档职责不同，不要混用。角色契约放 `assets/roles/<role>.md`，**本文件只放编排者每轮写给 worker 的任务书、交接书与对外交付模板**。

> **派发硬规矩**：除 `BACKGROUND.md`、PR 描述、`ACCEPT-<PR>.md` 外，所有交给 Orca worker 的 `--spec-file` 文件顶部必须先加 [Orca 派发与核查手册](orca-dispatch.md#二固定拼接头每次派发必带模拟-foreman-固定拼接层) 规定的 **4 行固定拼接头**（角色契约路径 + 项目根 `AGENTS.md` + 本轮位置 + 批次背景）。

| 文件 | 投递方式（Orca） | 内容 | 谁读 |
|---|---|---|---|
| `BACKGROUND.md` | 路径写在各任务书固定拼接头第 4 行 | 批次整体目标、拆分范围、共享契约、共同约束 | 全部 worker |
| `research-<id>.md` | `worker-start --agent codex`（`research` 角色） | 事实问题清单、数据源、只读交付目录 | 调研 worker + 编排者 |
| `brief-<id>.md` | `worker-start --worktree new-child`（`implement` / `mechanical`） | 单事项任务书（首段真源、范围、要求、机械完成定义） | 实现 worker + 人 |
| `rework-<id>-N.md` | `orca orchestration send --to dispatch:<id>` | 证据、行号、期望行为（续原 worker，不复述全任务书） | 原实现 worker |
| `REVIEW-<id>.md` | 新起 `worker-start --agent codex`（`review` 角色） | 需求口径 + 关注点 + diff/brief/report 三件套路径 | 复审 worker（只提意见） |
| `CR-<id>.md` | 高风险票新起 `worker-start --agent claude` | 调用内置 `/code-review high`、背景、报告路径 | Claude worker + 编排者 |
| `accept-brief-<id>.md` | 新起 `worker-start`（`accept` 角色） | 复测入口、逐项操作与期望、证据目录、只报不修 | 验收 worker + 编排者 |
| PR 描述 | `gh pr create / edit --body-file` | 风险档、真源、改动面、复测入口、实测证据 | 机器人 + 收尾者 + 合并人 |
| `HANDOFF-<PR>-closeout.md` | `orca orchestration send` 续原实现 worker（顶部引 `CLOSEOUT.md`） | 收尾任务书与 review 处置轮次口径 | 原实现 worker（收尾轮） |
| `ACCEPT-<PR>.md` | 报可合时交给用户 | 验收包三件（操作流程 / 证据 / 数据注意与范围外） | 亲自验收的人 |

---

## BACKGROUND.md

```markdown
# 批次背景：<一句话目标>

## 我们在做什么
<2-4 句。为什么做这件事，做完之后系统行为有什么不同。>

## 这批活的整体拆分
- <id-a>: <一句话>（<负责的文件范围>）
- <id-b>: <一句话>（<负责的文件范围>）
你只负责分配给你的那一个。**不要改别人范围内的文件**——同一时刻有别的 worker 在改它们。

## 共享契约（照抄，不要自己发明）
<跨票的类型 / schema / 函数签名 / 表结构 / 事件名，直接贴代码。>

## 这批活特有的约束
<仅限本批次特殊的约束。>

## 现状与已知坑
<相关模块当前状态、已知踩过的坑。>
```

---

## research-<id>.md

```markdown
> 角色契约：先完整读取 `~/.agents/skills/foreman-orca/assets/roles/research.md` 并严格按其边界与输出格式执行。
> 项目规则：先读取项目根 `AGENTS.md` 及当前仓库内 `AGENTS.md`。
> 本轮位置：worktree=<路径> | 基线=<origin/base> | 写边界=代码只读，交付物仅写 <交付目录>

真源: <issue #n | 用户口径「原话」+ 日期>

## 要回答的问题
1. <问事实不问方案：在哪一行、数据长什么样、在途 PR 碰了哪些文件、复现现象是什么>
2. …

## 看哪里
- 检出：<最新 origin/<base> 目录>（只读）
- <数据源：哪个库、只读凭证怎么内联取用、允许的查询范围>
- <在途 PR / issue 查询入口>

## 交付物（只写到交付目录）
- `FACTS.md`：每个问题一节；每条事实带出处（`文件:行号@commit` + 最小代码摘录、命令与原文输出、查询与结果形状）；分开「看到的」与「推断的」；未核到的单列

## 边界
- 代码只读：不改检出、不 commit、不动数据；不给方案、不下判断
```

---

## brief-<id>.md

```markdown
> 角色契约：先完整读取 `~/.agents/skills/foreman-orca/assets/roles/<implement|mechanical>.md` 并严格按其边界与输出格式执行。
> 项目规则：先读取项目根 `AGENTS.md` 及当前仓库内 `AGENTS.md`。
> 本轮位置：worktree=<当前 worktree> | 分支=<分支> | 基线=<origin/base> | 写边界=仅改本 worktree
> 批次背景：<BACKGROUND.md 绝对路径；无则删>

真源: <GitHub issue #n | 文档链接 | 用户口径「原话」+ 日期>

## 目标
<一句话说清做完之后什么变了。>

## 背景
<最小上下文；跨票共享信息放 BACKGROUND.md，不重复。>

## 范围
你可以改：
- <路径/文件，尽量枚举到文件>
你不可以改：
- <容易被改坏或属于别的事项的文件>
规模上限：<按复杂度预算，预期文件数与生产代码行数量级；超过先用 orca orchestration ask 提问>
不新增抽象层、配置项、开关、兼容层，不顺手重构、改名或补无关测试和文档；报告单列「票面之外做了什么」，期望为空。

## 要求
1. <具体行为要求>
2. 测试：<写在哪、覆盖什么>

## 完成定义（机械可判定）
每条必须真跑并在报告贴退出码与关键输出：
- [ ] `<type-check 命令>` exit 0
- [ ] `<lint 命令>` exit 0
- [ ] `<具体测试文件命令>` exit 0，含用例 <用例名>
- [ ] 真实数据回放（判定 / 过滤 / 分组 / 匹配类必填）：<样本来源与条数> → <期望结果>
与基线逐条比对：既有失败集合不可扩大。

## 风险档
低 | 中 | 高

## 红线
- <本票特别容易越界的地方>

## 工作纪律（可选，只写本票需强调的）
- 发现触碰代码内几行可修、不改口径、不增状态的低风险明显改进，直接修进本 PR 并写进报告。
- 测试命令不接管道（避免吞退出码）；临时文件放 `$TMPDIR` 或 `/tmp`，不留仓库内。
```

---

## rework-<id>-N.md（用 `orca orchestration send` 续原实现 worker）

```markdown
## 你上一轮的问题
1. <问题一句话>
   证据：
   ```
   <失败命令的真实输出原文>
   ```
   位置：<file:line>
   期望：<具体行为>

## 这一轮只做这些
<只列按阶段 4 分类为「修」的条目，防止顺手重构别处>

## 完成定义不变
重跑原完成定义中的相关命令，贴出真实退出码与关键输出，按角色契约强制格式回报。
```

---

## REVIEW-<id>.md（新起 `review` worker）

```markdown
> 角色契约：先完整读取 `~/.agents/skills/foreman-orca/assets/roles/review.md` 并严格按其清单与强制格式执行。
> 项目规则：先读取项目根 `AGENTS.md` 及当前仓库内 `AGENTS.md`。
> 本轮位置：worktree=<路径> | 基线=<origin/base> | 写边界=绝对只读（禁止增删改任何文件、禁止 commit/push/gh，结束后编排者会用 git status 验收）

## 输入三件套
- `REVIEW_DIFF.patch`：<编排者导出的 diff 补丁绝对路径；第 2 轮起为增量 diff>
- `REVIEW_BRIEF.md`：<原任务书绝对路径>
- `REVIEW_REPORT.md`：<实现者交付报告绝对路径>

## 需求口径（复审者最需要的上下文）
- 为什么做：<前因>
- 做到什么程度：<权衡后的边界>
- 有意不做的：<明确排除项>
- 用户原话：<带日期的原话>
- 定过的口径 / 否决过的方案：<已拍板决定>
- 相关材料：<issue / 文档 / 批次背景要点>
- 上一轮复审：<第 2 轮起：采纳与否决记录；注明本轮只审增量>
- 风险档：低 | 中 | 高

## 关注点（可选；只写本票特有）
- 真实数据回放：<样本路径或取法，判定/过滤/分组/匹配类必给>
```

---

## CR-<id>.md（高风险票新起 Claude worker 跑 `/code-review high`）

```markdown
> 写边界：绝对只读，不改代码、不 commit、不 push、不在 PR 上评论，仅将报告写入指定报告路径。

真源: <用户口径 / 项目规则 + 日期；PR #n>

# 用 Claude Code 内置 `/code-review`（high 档）审 <PR #n>

本轮只做一件事：调用内置 `code-review` skill，参数以 `high` 开头，后跟审查目标。不要自造审查流程替代；跑不起来就把报错原文写进报告首行后结束。

## 对象
- worktree HEAD 应为 <sha>；范围 = `git diff <base sha>..HEAD`（第 2 轮起为增量）。

## 背景（减少误报）
- <本 PR 做什么；按设计不变的部分；已拍板接受的事项>

## 报告
写入 `<报告绝对路径>`：首行写跑完与否、总条数、最严重条目；逐条照原输出列（文件与行、问题、触发输入/状态、严重度与把握度），不删减不裁决；末尾附运行情况。
```

---

## accept-brief-<id>.md（新起 `accept` worker）

```markdown
> 角色契约：先完整读取 `~/.agents/skills/foreman-orca/assets/roles/accept.md` 并严格按其边界与输出格式执行。
> 项目规则：先读取项目根 `AGENTS.md` 及当前仓库内 `AGENTS.md`。
> 本轮位置：worktree=<路径> | 写边界=源码绝对只读，证据与报告仅写 <交付目录>

真源: <PR #n + 任务书路径 + 用户口径>

## 复测入口
- <预览 / 测试环境 URL 或本地启动命令；测试账号（凭证内联取用）；写入落库位置>

## 逐项验收（做什么 → 应看到什么）
1. <步骤> → <可观察期望>；证据：<截图名 / 输出>
2. …
只判本 PR 触碰面；范围外失败一律归「范围外观察」。

## 证据要求
- 截图与输出落 `<交付目录>`，文件名标步骤号与 head sha；
- 截图保留原图，不打码、不遮盖、不裁剪；密钥/令牌/密码不进证据。

## 交付物
- `<交付目录>/ACCEPT-<PR>.md` + 逐项结果表；发现问题只报不修。
```

---

## PR 描述

```markdown
<一段：改了什么、为什么。首段写明「本 PR 按低 / 中 / 高风险处理 review」>

实现真源: <GitHub issue #n | 文档链接 | 用户口径「原话」+ 日期>
Code review: /code-review high，<轮次与处置>，clean at <sha>   ← 仅高风险票

## 改动
- <按用户面列，不按文件名流水账>

## 复测入口
<页面 / 命令 / 账号 / 落库位置>

## 实测
<按项目规则要求的证据；无则写「不适用」>

## 不在本 PR 范围
<已知问题、留给后续票的>

Refs #<issue>
```

---

## HANDOFF-<PR>-closeout.md（`orca orchestration send` 续原实现 worker）

```markdown
> 收尾阶段契约：先完整读取 `~/.agents/skills/foreman-orca/assets/CLOSEOUT.md`，本轮严格按其远端动作白名单与强制输出格式执行。

# 收尾任务书：PR #<n>（<一句话>）

> 目标：处理当前 review findings → 同步 base → 描述同步 → `gh pr ready` → push 后立即交报告（**不 merge，不等 CI / 下一轮 review**）。<日期时间>

## PR 事实
- PR 链接、head sha、draft/ready、base、worktree 路径
- CI 现状、已闭环轮次、已知无关红
- 风险档：低 / 中 / 高 → 最多处理 N 轮
- 主会话已拍板、不用再问的取舍清单

## 工作循环
1. 同时读 inline review thread 与 PR summary 评论。
2. 逐条核实再决定改或不改；低风险只修确认成立的 high/medium；中高风险第 2 轮只修第 1 轮引入的新 high/medium；low/nit 回复并 resolve，不为此 push。
3. base 有新合入时 `git merge origin/<base>`（不 rebase），解冲突重跑验证再攒齐一次 push。
4. 同步 PR 描述；发一条 review 判定表评论（位置 / 严重度 / 结论 / 依据或修复 commit）。
5. push 并回复/resolve 后立即交报告结束，不占住前台等 CI。

## 本 PR 特有
<必需检查、review 机器人来源、同步 base 注意点>
```

---

## ACCEPT-<PR>.md（用户亲自验收包）

```markdown
# #<PR> <标题> 验收包

PR：<链接>   Head：<sha>   复测入口：<URL 或命令>   分支 / 工作树：<…>

## 操作流程（做什么 → 应看到什么，附估时）
### 主流程
1. <登录账号 → 页面 → 应看到什么>
### 分支 / 可选
…

## 证据
<截图目录或命令输出路径>，标明步骤与 head sha

## 数据注意
<环境与落库说明>

## 已知、不在本 PR 范围
- <既有问题及票号>
```
