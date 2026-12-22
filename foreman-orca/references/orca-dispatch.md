# Orca 派发与核查手册

本手册替代原 Foreman 的脚本操作手册，只保留**用 Orca 原生命令落地 Foreman 对象模型、角色派发与事后越界核查**的必要规范。Orca 基础命令语法以本机 `orca skills get orchestration` 与 `orca skills get orca-cli` 为准。

## 一、对象模型映射（Orca 原生）

| 研发概念 | Orca 实体 | 职责与边界 |
|---|---|---|
| **项目根 / 多仓工作区** | 1 个 Folder 项目（如 `<项目根>`）+ 若干真正的主 Git 仓库 | 不把已有 worktree 当仓库导入；主仓承载 `new-child` worktree |
| **独立业务线** | 1 个常驻 **Bot**（`~/.orca/bots/<线名>/`） | 统筹该线全部事项；`SOUL.md` 放薄规矩，`MEMORY.md` 只沉淀经用户确认的长期口径与决策，禁写临时排查日志 |
| **单个事项** | 1 个 **Orchestration Run** + 1 个子 **Worktree**（`--worktree new-child --repo <主仓>`） | 同一 Bot 可并发管多个 Run（操作旧 Run 必带 `--run <id>`）；同事项内不同角色串行共用同一 worktree |
| **角色执行者** | 同一 Run 下的独立 **Task / Worker**（`worker-start`） | 按角色选 `--agent` / `--model` / `--effort` 并注入对应角色契约；完成后默认自动关闭释放资源，返工时再按需唤醒 |

## 二、固定拼接头（每次派发必带，模拟 Foreman 固定拼接层）

Orca 的 `worker-start --spec-file` 不会自动注入角色文件和项目根规则（且子 worktree 的 `cwd` 通常不在多仓父目录下）。**编排者写任何 `--spec-file` 时，顶部必须固定包含以下 4 行**：

```markdown
> 角色契约：先完整读取 `~/.agents/skills/foreman-orca/assets/roles/<role>.md`（或实际安装目录），严格遵守其分工边界、提问方式与强制输出格式。
> 项目规则：先读取项目根 `AGENTS.md`（`<项目根>/AGENTS.md`）及当前仓库内 `AGENTS.md`；与角色契约冲突时以项目规则和本任务书为准。
> 本轮位置：worktree=<路径> | 分支=<分支> | 基线=<origin/base> | 写边界=<只读 / 仅改本 worktree / 额外可写交付目录>
> 批次背景：<BACKGROUND.md 绝对路径；无则省略>
```

禁止省略前两行。没带角色契约路径的派发不算合规派活。

## 三、五类角色与收尾的 Orca 派发动作

以下命令默认在本机执行（带 `--environment local`），派完后**结束本轮 turn 等待 Orca 异步唤醒**，无需手动轮询。

### 1. 立事项（每个事项一次）
```bash
orca orchestration run-create --environment local --objective "<事项标题>"
```
记录返回的 `<run_id>`；同线有多个在途事项时，后续涉及该事项的命令显式带 `--run <run_id>`。

### 2. `research`（只读调研）
- 不新建 PR 分支；直接在最新基线只读检出或指定只读 worktree 中启动，任务书指明交付目录（不进仓库）：
```bash
orca orchestration worker-start --environment local \
  --run <run_id> --worktree current \
  --agent codex --model gpt-6.3-astra --effort medium \
  --spec-file <交付目录>/research-<id>.md
```
- 追问同一调研：对原 `<dispatch_id>` 用 `orca orchestration send` 续跑。

### 3. `implement` / `mechanical`（实现与轻活）
- 首轮为事项创建独立子 worktree（从 Folder 工作区派发时必传 `--repo <主仓选择器>`）：
```bash
orca orchestration worker-start --environment local \
  --run <run_id> --worktree new-child --repo <主仓> --name <事项短名> --setup run \
  --agent <antigravity|codex> --model <指定模型> --effort <档位> \
  --spec-file <任务书目录>/brief-<id>.md
```
- **中途纠偏 / 需求微调 / 返工**：直接向原实现 worker 发消息（已自动关闭的 worker 也会被重新唤醒，保留上一轮上下文）：
```bash
orca orchestration send --environment local \
  --to dispatch:<dispatch_id> \
  --subject "返工 / 纠偏" \
  --body-file <任务书目录>/rework-<id>-N.md
```
- **同一 worktree 互斥**：确认上一轮 worker 已停手（`worker_done` 或已 `worker-stop`）才派下一个角色进入同一 worktree，禁止并发踩同一分支。

### 4. `review`（对抗性复审，强制新起干净 worker）
- **绝不续用实现者 worker**；确认实现者已停手。
- 派单前由编排者先导出完整 diff（第 2 轮起导出增量 `git diff <上轮head>..HEAD`），准备三件套文件路径并写进 `REVIEW-<id>.md` 顶部：
  - `REVIEW_DIFF.patch`：`git -C <wt> diff <base_ref>..HEAD > <批次目录>/REVIEW_DIFF-<id>-r<N>.patch`
  - `REVIEW_BRIEF.md`：原实现任务书路径
  - `REVIEW_REPORT.md`：实现者交付报告（可用 `orca orchestration worker-read --dispatch <impl_dispatch>` 导出保存）
- 对该事项 worktree **新起**复审 worker：
```bash
orca orchestration worker-start --environment local \
  --run <run_id> --worktree <该事项worktree选择器> \
  --agent codex --model gpt-6.3-astra --effort high \
  --spec-file <批次目录>/REVIEW-<id>.md
```
- 高风险票补跑 Claude `/code-review high` 时，同样对同一 worktree 新起 `--agent claude --model claude-opus-5-5 --effort xhigh` worker，传入 `CR-<id>.md`。

### 5. `accept`（小验收 / 大验收）
- 确认实现者已停手，对同一 worktree 新起验收 worker（可直接调用 Orca 内置浏览器 `orca snapshot/click/screenshot` 或模拟器 `orca emulator`，或项目规定的测试浏览器）：
```bash
orca orchestration worker-start --environment local \
  --run <run_id> --worktree <该事项worktree选择器> \
  --agent codex --model gpt-6.2-sol --effort high \
  --spec-file <批次目录>/accept-brief-<id>.md
```

### 6. `closeout`（收尾阶段）
- **不另建角色**，直接用 `orca orchestration send` 续原 `implement` / `mechanical` worker（若原实现用 `antigravity` 且不便收尾，可新起 `codex` worker 并补齐 PR 上下文）。
- 发送内容头部明确引用 `~/.agents/skills/foreman-orca/assets/CLOSEOUT.md`，正文为 `HANDOFF-<PR>-closeout.md`。

## 四、提问、决策与异常处置

- Worker 遇红线或无法自决的口径时，调用 `orca orchestration ask` 并结束 turn；Orca 会唤醒编排者。
- 编排者能按既有口径拍板的，直接 `orca orchestration reply --id <msg_id> --body '<回答>'`；需请示用户的，先用 `send` 告知 worker 等待，再向用户汇报（每次拍板点不超过 3 个）。
- 收到 `escalation`（`lost` / `exited`）时，先用 `orca orchestration worker-show` 核实状态，不凭沉默或超时擅自重派。

## 五、事后越界核查（硬步骤，补齐 Foreman 探针与只读沙箱）

Orca 没有按角色隔离的 OS 只读沙箱与自动越界探针。**编排者在每轮 `worker_done` 后、进入下一步或向用户汇报前，必须亲自执行对应机械检查**：

### 1. 只读角色（`research` / `review` / `accept` / `/code-review`）收工必查
```bash
git -C <wt> status --porcelain
git -C <wt> rev-parse HEAD
```
- 工作区出现任何未跟踪/已修改文件，或 `HEAD` 发生变化 → **立即判本轮违规**，清理/回退后重审原因。

### 2. 写码角色（`implement` / `mechanical`）收工必查
```bash
git -C <wt> status --porcelain
git -C <wt> log --oneline <base_ref>..HEAD
git -C <wt> diff --stat <base_ref>..HEAD
```
逐条核对以下越界红线（命中任一条即判本轮不通过，不进入复审）：
1. **范围越界**：改动了任务书「不可以改」的文件，或改动量远超复杂度预算（超过 2 倍先停下问用户）。
2. **偷跑远端动作**：非收尾轮擅自 `git push` 或调用 `gh` 写操作（核对远端分支与 PR 时间线）。
3. **作弊过检**：diff 中新增未经授权的 `eslint-disable`、`@ts-ignore` / `@ts-expect-error`、`.skip` / `.only`、或明显放宽断言。
4. **验证缺失**：交付报告未按强制格式贴出完成定义每条命令的真实退出码与关键输出。
5. **机械复跑**：按任务书完成定义重跑关键检查，不轻信口头 DONE。

## 六、跨会话上下文与防膨胀纪律（发挥 Orca 优势）

- **Bot 记忆分级**：长期通用规矩留在项目根 `AGENTS.md`；本线已拍板口径与否决方案沉淀在 Bot 的 `MEMORY.md`；脏活细节留在子 worker 里，不塞进主 Bot 聊天流。
- **定期换新对话**：Bot 聊天窗口变重时放心新开对话（自动继承 `SOUL.md` + `MEMORY.md`）。
- **冷档案回捞**：怀疑遗漏早先对齐过的冷门细节时，直接用 `orca search "<关键词>" --agent claude --path <项目路径> --json` 检索历史对话原话，不必死守超长单会话。
- **清理 worktree 前核对未推送提交**：`git -C <wt> status --porcelain` 与 `git -C <wt> log --oneline @{u}..HEAD` 确认干净后再执行 `orca worktree rm`。
