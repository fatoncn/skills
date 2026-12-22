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

- **第一次在这台机器上用、第一次接一个项目、或第一次往某个仓库派活**：先读 [首次使用](references/setup.md)。本机还没有确认过的角色配置时不派活。
- **编排者**读 [编排指导](references/orchestrate.md)，按当前所处的环节读对应小节：分工、角色与模型、对齐、拆解、写要求、派发、验收、收口。
- 写任务说明、复审口径、PR 描述、验收包时读 [模板](references/templates.md)。
- **worker** 只读编排者点名的那一份角色契约；进入收尾轮时另读 [收尾契约](assets/CLOSEOUT.md)。五份默认契约在 `assets/roles/` 下：`implement.md`、`mechanical.md`、`research.md`、`review.md`、`accept.md`。

## 红线

1. **合并默认由人按。** 编排者和 worker 只报「可合」。只有用户明确要求代合时编排者才合：用户对这张 PR 说了，或项目规则点名了允许 agent 合并的仓库或分支。代合只合检查通过的，不绕过失败的检查、不强推。「先合了」「尽快合」「允许绕过 CI 直接合」这类话说的是用户自己可以合，不算要求代合；拿不准先复述确认一次。worker 任何时候都不合并。
2. **不可逆的、会影响线上的动作要用户点头**：删除资源或数据，动钱，会让线上用户受影响的操作，对外发布，改写共享历史，删远端分支。不影响生产、做错了撤得回来的写入（测试环境、预览环境、新增且用完可撤的资源）直接做，做完汇报。项目规则划了更细的线的按项目规则。
3. **权限由用户定。** worker 用哪一档权限是用户在 Orca 里的设置。动作被拒不换手法绕过；确实需要更高权限，告诉用户要什么、为什么，由用户放开。
4. **分工由用户定。** 用户说亲自做、不派发时照做；不因为请求里出现「调研」「排查」「review」就启动编排。分工定下来之后不逐项再问：回答当前问题所需的只读调研直接派，实现类的活只派用户点名的。

## 反馈

发现本 skill 自身的问题（与 Orca 实际行为不符、流程走不通、说法自相矛盾），到 [fatoncn/skills](https://github.com/fatoncn/skills/issues) 提 issue：

- 先用 `gh issue list --repo fatoncn/skills --state all --search "<关键词>"` 查重，已有同类的在原 issue 下补充。
- 写明版本（本文件的 `metadata.version`）、Orca 版本、执行的命令、现象与报错原文、复现步骤；去掉密钥和与问题无关的项目内容。
- 发 issue 或评论前，先把草稿给用户确认；`gh` 不可用时，把草稿和链接交给用户。

只报本 skill 的问题；用户项目里的问题和 worker 的偶发失误不在此列。
