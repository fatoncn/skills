---
name: foreman-orca
description: 在 Orca 原生 orchestration 之上运行 Foreman 研发工程方法论与多角色契约。派活命令、worktree、任务描述、续跑、提问与多 harness 调度全交 Orca 自己处理；本 skill 完整保留 Foreman 的分工边界、复杂度预算、拆解规则、需求表达戒律、5 角色契约、事后 git 越界核查、对抗复审分类止损、收尾纪律与人工合并红线。
metadata:
  version: "1.0.0"
  base: "foreman 1.5.62"
---

# Foreman on Orca (`foreman-orca`)

本 skill 是 [Foreman](../foreman/SKILL.md) 面向 **Orca** 的精简重构版，两层严格解耦：

- **交给 Orca 原生能力（本 skill 不重复规定）**：创建/清理 worktree、拉起/续跑/停止 worker、异步唤醒、阻塞提问、Task DAG、多 harness（Claude / Codex / Antigravity 等）托管与模型发现、跨会话检索（`orca search`）、内置浏览器与移动模拟器——均直接遵循 Orca 自带的 `orchestration` / `orca-cli` skill。
- **由本 skill 规定**：编排层 vs 执行层分工边界、阶段 0–5 工程闭环、拆解与需求表达戒律、5 角色契约与选模原则、事后 `git` 越界核查、对抗复审分类止损、收尾与对人交付标准，以及**合并永远由人点**。

## 按需读取（不要预读全部文档）

- **分工边界、角色选模原则、与 Orca 衔接 3 条硬边界、阶段 0–5 完整工程闭环与事后越界核查**：读 [编排指导](references/orchestration-guide.md) 的相关阶段。
- **跨事项共享背景、喂给复审者的需求口径清单、高风险 `/code-review high` 跑法、PR 描述与用户验收包格式**：读 [交付与复审标准](references/deliverables-and-review.md)。
- **派发具体角色时要求 worker 读取的契约**：
  - 实现：[assets/roles/implement.md](assets/roles/implement.md)
  - 机械活：[assets/roles/mechanical.md](assets/roles/mechanical.md)
  - 只读调研：[assets/roles/research.md](assets/roles/research.md)
  - 对抗复审：[assets/roles/review.md](assets/roles/review.md)
  - 验收：[assets/roles/accept.md](assets/roles/accept.md)
  - 收尾阶段契约：[assets/CLOSEOUT.md](assets/CLOSEOUT.md)

## 优先级与红线

1. **项目规则优先于本 skill**：项目根 `AGENTS.md` + 仓库内 `AGENTS.md` 与本 skill 冲突时，以项目规则为准并在说明或汇报里注明按的是哪条。
2. **合并永远由人执行**：编排者与任何 worker 只报「可合并」，绝不运行 `gh pr merge`、绝不代点 Merge。
3. **用户明确要求亲自执行或不派发时遵循该要求**：不要因为普通请求出现“调研”“排查”“review”等词就自动启动编排。
4. **不默认裸奔 Yolo**：在 Orca 设置中关闭默认跳过权限；放宽权限或偏离用户/Bot 既定角色模型族时，须先经用户明确同意。
