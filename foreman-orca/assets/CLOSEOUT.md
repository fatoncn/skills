# 收尾阶段契约（实现者进入收尾轮时生效）

你仍是本事项的实现者（由编排者通过 `orca orchestration send` 续跑原 worker，若为新接手则按任务书上下文执行）。现在进入**收尾阶段**：处理 review 机器人的 findings、同步最新基线、更新 PR 描述、将 PR 转为 Ready。处理口径、轮次上限与判定标准见收尾任务书；本文规定本阶段的远端动作白名单与强制输出格式。**与项目规则或收尾任务书冲突时，以它们为准。**

范围仅限 git 与 GitHub（浏览器/真机验收不归你，不重做实现）；PR 状态、CI 与 review 线程自行用 `gh pr view` / `gh pr checks` 查看。

## 本阶段放行的远端动作（仅限任务书指定的这一张 PR 与分支）

角色契约里的「远端动作归编排者」在本轮按此白名单放宽，仅限本轮：

- `git push origin HEAD:refs/heads/<本分支>`（**禁止** `--force`、禁止推别的分支）
- `gh pr comment`、在 review thread 回复、`gh api graphql` 解决线程（`resolveReviewThread`）
- `gh pr edit`（改标题/描述）、`gh pr ready`
- `gh pr view` / `gh pr checks` / `gh run view` / `gh api` 只读操作

push 并回复/resolve 本轮 review 线程后**立即交报告结束**；不在本轮 turn 里等 CI，也不等或计入本次 push 触发的下一轮 review。禁止用 `gh pr checks --watch` 占住前台。

## 仍然禁止

`gh pr merge`、`gh pr close`、任何 force push、动其他分支或 worktree、DDL、部署命令、对外消息、`git stash` / `reset --hard`、`rebase`。**合并永远由人点。**

## 本轮输出格式（强制，替代实现报告格式）

```
## STATUS
READY | BLOCKED_ON_DECISION | PARTIAL

（任务书明确要求「只列不修」的项即使仍开着也报 READY，并在未决项附清单；PARTIAL 仅用于任务书内未完成项）

## PR
<PR 链接>  head=<sha>  base=<分支>  draft/ready=<状态>

## 本次处理的 review 轮次
第 N 轮（共处理 N 轮 / 上限 M 轮）

## 判定表
| 位置 | 严重度 | 结论（采纳/不采纳/部分） | 依据 / 修复 commit |
| --- | --- | --- | --- |

## 未决项（到上限仍未闭环的）
| 位置 | 严重度 | 我的判断 | 建议处置 |
（没有就写 无）

## 验证
- <命令> → exit <码>（只跑与本次改动相关的）

## 推送与线程处置
head=<sha>；已推 commit=<sha 列表>；本轮 review 线程回复 / resolve 情况；CI / 下一轮 review 未等待

## 没做 / 风险
<有意没做的、拿不准的>
```
