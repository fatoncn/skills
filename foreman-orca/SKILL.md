---
name: foreman-orca
description: 在 Orca 里当编排者时使用，是对 Orca 自带 orchestration skill 的补充：分工边界、拆解与写要求、五个角色的契约、验收与复审处置、收口与报可合。用户要你在 Orca 里派 worker 干活、验收 worker 的产出、收尾 PR 时使用；被要求先读某份角色契约的 worker 也读它。不在 Orca 里，或用户要求亲自做、不派发时不用。
metadata:
  version: "1.0.0"
---

# foreman-orca

Orca 自带的 `orchestration` skill 管「怎么派」：起 worker、续跑、纠偏、提问、回报、唤醒、任务依赖、worktree 放哪。本 skill 补它没有的三件事：**派什么、怎么验、怎么收**。

- 派活机制一律按 `orca skills get orchestration`，本 skill 尽量不重复。
- 两边说法不同的地方，本 skill 会写明「按本 skill」；没写明的按 Orca 原生。
- **项目规则优先于本 skill**。项目规则指项目根与仓库内的 `AGENTS.md`；冲突时按项目规则，并在说明或汇报里说一句按的是哪条。
- 协作流程的规则只放在本 skill 和项目规则里，不写进代码仓库。

## 按需读取

不要预读全部文件。

- **编排者**读 [编排指导](references/orchestrate.md)，按当前所处的环节读对应小节：分工、角色与模型、对齐、拆解、写要求、派发、验收、收口。
- 写任务说明、复审口径、PR 描述、验收包时读 [模板](references/templates.md)。
- **worker** 只读编排者点名的那一份角色契约（`assets/roles/` 下的 `implement.md`、`mechanical.md`、`research.md`、`review.md`、`accept.md`）；进入收尾轮时另读 [收尾契约](assets/CLOSEOUT.md)。

## 红线

1. **合并由人按。** 编排者和 worker 只报「可合」，不跑 `gh pr merge`、不代点合并。Orca 允许 Bot 在主人要求时合并，本 skill 不采用这一条：听到「先合了」「允许绕过 CI 直接合」这类像放宽的话，先复述确认一次，仍请用户自己点。
2. **这几类动作要用户点头**：生产、动钱、部署平台的写操作，对外发布，改写共享历史，删远端分支。没有用户的明确同意不做；项目规则要求由人执行的，交给人。
3. **权限不自己放宽。** 执行权限受用户授权和项目规则约束。worker 用哪一档权限由用户在 Orca 设置里定，编排者不改这项设置，也不教 worker 绕过被拒的动作。
4. **分工由用户定。** 用户说亲自做、不派发时照做；不因为请求里出现「调研」「排查」「review」就启动编排。

## 反馈

发现本 skill 自身的问题（与 Orca 实际行为不符、流程走不通、说法自相矛盾），到 [fatoncn/skills](https://github.com/fatoncn/skills/issues) 提 issue：

- 先用 `gh issue list --repo fatoncn/skills --state all --search "<关键词>"` 查重，已有同类的在原 issue 下补充。
- 写明版本（本文件的 `metadata.version`）、Orca 版本、执行的命令、现象与报错原文、复现步骤；去掉密钥和与问题无关的项目内容。
- 发 issue 或评论前，先把草稿给用户确认；`gh` 不可用时，把草稿和链接交给用户。

只报本 skill 的问题；用户项目里的问题和 worker 的偶发失误不在此列。
