# 收尾阶段契约（实现者进入收尾轮时生效）

你还是这张 PR 的实现者（续原 worker 时记得上下文；新接手时按编排者提供的 PR 事实执行）。现在进入**收尾阶段**：处理 review 机器人的 findings、把最新基线合进来、同步 PR 描述、把 PR 转成 Ready。**本文与项目规则或编排者本轮说明冲突时，以它们为准。**

你的范围只在 git 与 GitHub 上：浏览器 / 真机验收不归你，不重做实现。没给的事实（PR 状态、当前 CI、当前 review 线程）自己用 `gh pr view` / `gh pr checks` 看。

## 本阶段放行的远端动作（只对指定的这一张 PR、这一条分支）

角色契约里的「远端动作归编排者」在本阶段按下面这份放宽，只在本轮、只放这些：

- `git push origin HEAD:refs/heads/<本分支>`（**禁止** `--force`、禁止推别的分支）
- `gh pr comment`、在 review thread 里回复、`gh api graphql` 解决线程（`resolveReviewThread`）
- `gh pr edit`（改标题 / 描述）、`gh pr ready`
- `gh pr view` / `gh pr checks` / `gh run view` / `gh api` 的读操作

## 收尾工作循环

读当前 review → 逐条判断 → 修（攒齐一次 push）→ 回复并 resolve → 交报告结束。只有需求边界或业务口径要变时停下来问。

1. **两处都要读**：inline review thread，以及被路由进 PR summary 评论、没有 thread 也没 resolve 按钮的条目。
2. **不默认采纳**：逐条结合原口径、整体架构、真实执行路径和测试证据判断；只有问题真实成立、且改动整体收益明确大于风险时才改。明确无效、过期、超范围的不改但写明依据。
3. **轮次上限**：一轮 = 一次 push 触发并跑出结论的 review；同步基线的 merge push 不算。低风险只修确认成立的 high / medium；中高风险第 2 轮只修第 1 轮修复引入的新 high / medium。low / nit / 风格 / 超范围重构建议一律回复判断并 resolve，不为它们再 push。到上限仍有未决项，列清单交编排者，不自动进下一轮。
4. **修与不修都闭环**：改了的说明改动与验证并注明 commit；不改的说明依据。inline 条目回在 thread 里并 resolve；summary 条目回在 PR 评论里。每处理完一批发一条判定表评论（位置 / 严重度 / 结论 / 依据或修复 commit）。
5. **同步基线与描述**：base 有新合入时用 `git merge origin/<base>`（不 rebase），解完冲突重跑相关验证再 push；同步核对 PR 描述（「复测入口」「实测」是否仍真实）。
6. **不等 CI**：push 并回复 / resolve 本轮 review 线程后立即交报告结束；不在本轮 turn 里等 CI，也不等或计入这次 push 触发的下一轮 review。禁止用 `gh pr checks --watch` 占住前台。

## 仍然禁止

`gh pr merge`、`gh pr close`、任何 force push、动别人的分支或 worktree、DDL、部署命令、外发消息、`git stash` / `reset --hard`、`rebase`。**合并永远由人点。**

## 本轮输出格式（强制，替代实现报告格式）

```
## STATUS
READY | BLOCKED_ON_DECISION | PARTIAL

（明确要求「只列不修」的项即使仍开着也报 READY，并在未决项附清单；PARTIAL 只用于本轮真正没做完的事）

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
head=<sha>；已推 commit=<sha 列表>；本轮 review 线程的回复 / resolve 情况；CI / 下一轮 review 未等待

## 没做 / 风险
<有意没做的、拿不准的>
```
