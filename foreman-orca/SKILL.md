---
name: foreman-orca
description: 在 Orca 原生 orchestration 之上叠加的极简研发质量门禁与多角色契约。派活、worktree、任务描述、续跑与提问全交 Orca 自己处理；本 skill 只规定 5 角色契约、事后 git 越界核查、对抗复审分类止损、验收红线与人工合并纪律。
metadata:
  version: "0.3.0"
  base: "foreman 1.5.62"
---

# Foreman on Orca (`foreman-orca`)

**怎么派活、怎么写 spec、怎么建 worktree、怎么续跑和提问，全部交由 Orca 原生 `orchestration` / `orca-cli` 处理，本 skill 不重复规定。**

本 skill 只补齐 Orca 原生没有的研发质量门禁：

## 一、角色契约与选模原则（不把角色做成 Bot）

Bot 对应长期业务线统筹者（`MEMORY.md` 只沉经确认的长期口径与决策，禁写临时排查日志）；以下 5 个角色均按需作为临时 worker 派发，派发时指定对应契约文件，并要求先读项目根 `AGENTS.md` 与仓库内 `AGENTS.md`（冲突时项目规则优先）：

| 角色 | 边界定位 | 选模与调度原则（多 Harness 通用） | 契约文件 |
|---|---|---|---|
| `implement` | 写码、补测试、本地 commit；不做真机/浏览器验收 | 按用户/Bot 既定主力写码模型；返工续原 worker | [assets/roles/implement.md](assets/roles/implement.md) |
| `mechanical` | 按既定契约接线、改文案、批量改动；不做设计取舍 | 选轻快模型/中低档位；返工续原 worker | [assets/roles/mechanical.md](assets/roles/mechanical.md) |
| `research` | 排查、核事实、找锚点、复现；**只交事实不下判断，代码只读** | 选检索与取证严谨的模型；交付物写仓库外 | [assets/roles/research.md](assets/roles/research.md) |
| `review` | 对抗性复审：只看 diff 挑约定/实践/口径对齐问题；**只提意见不裁决，绝对只读** | **优先跨模型（与实现者不同模型族）+ 高推理档**，**每次强制新起干净 worker** | [assets/roles/review.md](assets/roles/review.md) |
| `accept` | 把产品真跑起来对清单取证；**只报不修，源码只读** | 选擅长工具/浏览器/模拟器操作的模型；证据写仓库外 | [assets/roles/accept.md](assets/roles/accept.md) |

- **模型同意**：编排者可按难度微调推理档；偏离用户/Bot 既定角色模型族时，先说明理由并获明确同意。
- **单工位互斥**：同一 worktree 同一时刻只跑一个 worker，派下一个角色前确认前一个已停手。
- **不默认 Yolo**：在 Orca 设置中关闭默认跳过权限。

## 二、事后 `git` 越界核查（补齐 Orca 缺失的只读沙箱与探针）

每轮 worker 结束后、进入下一步或汇报前，编排者必须核查目标 worktree：

- **只读角色（`research` / `review` / `accept`）**：跑 `git -C <wt> status --porcelain` 与 `git -C <wt> rev-parse HEAD`；有任何改动或 `HEAD` 变化直接判本轮违规。
- **写码角色（`implement` / `mechanical`）**：核 `git -C <wt> status --porcelain`、`git -C <wt> diff --stat <base>..HEAD` 与 commit 记录：
  1. 无范围外文件改动，无无节制顺手重构或过度设计（改动远超预期先停下问用户）；
  2. 非收尾轮无偷跑 `git push` 或 `gh` 写操作；
  3. diff 中无未授权的 `eslint-disable`、`@ts-ignore` / `@ts-expect-error`、`.skip` / `.only` 或放宽断言；
  4. 关键检查命令真跑过且贴出真实退出码与输出，**不轻信口头 DONE**。

## 三、验收与对抗复审门禁

标准流水线：`调研（按需） → 实现 → 越界核查与编排者逐行审 diff → 小验收（有可见面时） → 对抗复审 ↔ 返工 → 高风险 /code-review high → 大验收（仅 4 种情况） → 收尾`

1. **编排者亲自逐行审 diff**：首轮读全量、返工读增量，核对需求符合度、是否作弊、是否留退化代码、自报限制是否廉价可修。
2. **真实数据回放**：凡判定、过滤、分组、匹配类改动，实现与复审都必须拿真实样本回放并贴命中结果，不能只靠单测推理。
3. **对抗复审（每张 PR 必跑，PR 机器人不能替代）**：
   - **先分类，再处置**（每条 medium 以上先对着 base 核一遍）：
     - **本 PR 引入的回归或判据失败** → 修（每点一 commit + 用例）；
     - **本 PR 引入但仅罕见/理论场景触发** → 默认记进 PR「已知限制」不修（数据丢失、安全、计费、数值口径、告警失效除外；仅编排者可判）；
     - **base 上既有问题** → 另开 issue，不阻塞本 PR（被本 PR 明显放大者按本 PR 引入算）。
   - 有修的**必再新起一轮只审增量**（`git diff <上轮head>..HEAD`），第 2 轮起只修上轮修复新引入的问题。
   - **2 轮止损**：返工满 2 轮仍冒新 medium 以上立即停下，把剩余条目和分类交用户拍板（优先思考做减法）。
4. **高风险补审**：核心链路、数据写路径/迁移/权限/计费、生产无人值守操作、或改动面极大的 PR，对抗复审闭环后新起 Claude worker 调用内置 `/code-review high`（结论仅供参考，由编排者逐条对着代码核实）。
5. **大验收触发条件**：默认不做全链路真实浏览器/真机大验收，仅在 4 种情况触发——用户明确要求、破坏性重构、大型功能开发、较大产品口径调整。

## 四、收尾与合并红线

- 首次 push / 建 draft PR 由编排者执行；后续处理 review 机器人、同步 base、转 Ready 续原实现 worker 并附 [assets/CLOSEOUT.md](assets/CLOSEOUT.md)。
- review 机器人按风险分档处理（低风险 ≤50 行 1 轮，中高风险最多 2 轮；low/nit 回复并 resolve 不为此 push）；**执行者 push 后立即结束，不在 turn 内等 CI**。
- **合并永远由人点**：编排者与任何 worker 只报「可合并」（附 PR 链接与复测入口），绝不执行 `gh pr merge`。
- 清理 worktree 前确认无未提交、未推送改动。
