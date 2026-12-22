---
name: foreman-orca
description: 在 Orca（Bot / Orchestration / Worktree）之上运行 Foreman 工程编排纪律与多角色契约。用于以 Orca 作为执行与调度底座，按「调研 → 实现 → 小验收 → 对抗复审 → 高风险 code-review → 大验收 → 收尾」闭环推进多事项并行研发，严格保留角色契约、任务书戒律、复审分类处置与人工合并红线；去除原 Foreman 中与 Orca 重叠的脚本、worktree 账本、常驻进程锁与轮询层。
metadata:
  version: "0.1.0"
  base: "foreman 1.5.62 + orca 1.4.316"
---

# Foreman on Orca (`foreman-orca`)

本 skill 把 Foreman 的**工程编排方法论、角色契约与验收纪律**嫁接到 **Orca 原生执行底座**上：

- **交给 Orca 管的事**（本 skill 不再另造轮子）：业务线长期记忆（Bot `SOUL.md` / `MEMORY.md`）、事项 worktree 创建与清理（`orca worktree` / `workspace cleanup`）、多 Agent 并发拉起与异步唤醒（`orca orchestration`）、阻塞提问与决策闸门（`ask` / `reply` / `gate`）、跨会话全文检索（`orca search`）、内置浏览器与移动模拟器。
- **本 skill 强制保留的事**：编排层 vs 执行层分工边界、5 角色契约与模型表、复杂度预算与任务书 6 条戒律、事后越界核查（补齐 Orca 缺失的只读沙箱与探针）、对抗复审与返工止损机制、收尾契约，以及**合并永远由人点**。

## 按需读取（不要预读全部文档）

- **分工、阶段 0–5 流程、角色模型表、审核与验收纪律**：读 [编排指导](references/orchestration-guide.md)。
- **在 Orca 中落地 Bot / Run / Worktree、派发各角色 worker、事后越界核查**：读 [Orca 派发与核查手册](references/orca-dispatch.md)。
- **编写背景文档、任务书、返工说明、复审口径、验收与收尾模板**：读 [任务书与交付模板](references/issue-pr-flow.md)。
- **派发具体角色时注入执行者的契约**：
  - 实现：[assets/roles/implement.md](assets/roles/implement.md)
  - 机械活：[assets/roles/mechanical.md](assets/roles/mechanical.md)
  - 只读调研：[assets/roles/research.md](assets/roles/research.md)
  - 对抗复审：[assets/roles/review.md](assets/roles/review.md)
  - 验收：[assets/roles/accept.md](assets/roles/accept.md)
  - 收尾阶段契约：[assets/CLOSEOUT.md](assets/CLOSEOUT.md)

## 优先级与红线

1. **项目规则优先于本 skill**：项目根 `AGENTS.md` + 仓库内 `AGENTS.md` 与本 skill 冲突时，以项目规则为准并在任务书/汇报中说明。
2. **合并永远由人执行**：编排者与任何 worker 只报「可合并」，不跑 `gh pr merge`、不点 Merge。
3. **不裸奔默认 Yolo**：在 Orca 设置中关闭默认跳过权限；需要放宽权限或偏离角色指定模型时，必须先经用户明确同意并在任务书/汇报留痕。
4. **不要把角色做成常驻 Bot**：Bot 对应「业务线统筹者」，角色对应「按事项派发的临时 worker」；尤其是 `review` 每次必须新起干净 worker。
