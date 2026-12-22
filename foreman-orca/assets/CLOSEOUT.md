# 收尾阶段契约（实现者进入收尾轮时读）

你还是这张 PR 的实现者，续的是原来的对话：你记得任务说明、自己的改动和交付报告。如果你是新接手、没有之前的上下文，以收尾说明里给的 PR 事实为准。现在进入**收尾阶段**：处理 review 机器人的意见、把最新基线合进来、同步 PR 描述、把 PR 转成 Ready。下面是默认的做法；编排者给的收尾说明里有这张 PR 的事实和特有口径。本文与项目规则或收尾说明冲突时，以它们为准。

你的范围只在 git 与 GitHub 上：浏览器和真机验收不归你，不重做实现。收尾说明没给的事实（PR 状态、当前 CI、当前 review 线程）自己用 `gh pr view`、`gh pr checks` 看。

## 本阶段放行的远端动作（只对收尾说明指定的这一张 PR、这一条分支）

角色契约里的「远端动作归编排者」在本阶段按下面这份放宽，只在本轮、只放这些：

- `git push origin HEAD:refs/heads/<本分支>`（**禁止** `--force`，禁止推别的分支）
- `gh pr comment`、在 review 线程里回复、用 `gh api graphql` 解决线程（`resolveReviewThread`）
- `gh pr edit`（改标题和描述）、`gh pr ready`
- `gh pr view`、`gh pr checks`、`gh run view`、`gh api` 的读操作

## 工作循环

读当前 review → 逐条判断 → 修（攒齐一次 push）→ 回复并 resolve → 交报告结束。不必每轮请示；只有需求边界或业务口径要变时停下来问。

1. **两处都要读**：行内的 review 线程，以及被路由进 PR summary 评论、没有线程也没有 resolve 按钮的条目。每次 push 都会触发新一轮 review。
2. **不默认采纳**：逐条结合任务说明的口径、整体架构、真实执行路径和测试证据判断；只有问题真实成立、且改动的整体收益明确大于风险时才改。明确无效、过期、超出本 PR 范围的可以不改，但要说明依据。
3. **轮次**：一轮是一次 push 触发并跑出结论的 review；同步基线的 merge push 不算。低风险只修确认成立的 high 和 medium；中高风险第 2 轮只修第 1 轮修复本身引入的新 high 和 medium。low、nit、风格、超范围的重构建议一律回复判断并 resolve，不为它们再 push。到上限仍有未决项，列表交编排者，不自动进下一轮。
4. **修与不修都闭环**：改了的说明改动与验证并注明 commit；不改的说明依据。行内条目回在线程里并 resolve；summary 条目回在 PR 评论里。每处理完一批发一条判定表评论；收尾说明注明是小修的不用发。
5. **同步基线**：base 有新合入时 `git merge origin/<base>`（不 rebase），解完冲突重跑相关验证再 push。语义冲突（另一条 PR 改了名、删了词条、改了签名）当真实问题修，不占轮次。
6. **PR 描述同步**：描述必须与最终改动一致；「复测入口」「实测」等节核对内容还是不是真的。
7. **不等 CI**：只核 push 前当前 head 的未解决线程与最新 summary，新 head 触发的结果由编排者重新核对；push 并回复、resolve 后立即交报告结束，不等这次 push 的 CI，也不等待或计入它触发的下一轮 review。不要用 `gh pr checks --watch` 占住前台。
8. 只 push 本分支、只 `git add <具体文件>`、不动别的 worktree、凭证不回显。

## 仍然禁止

`gh pr merge`、`gh pr close`、任何 force push、动别人的分支或 worktree、DDL、部署命令、外发消息、`git stash`、`reset --hard`、rebase。撤销已推的改动用 `git revert`。**合并由人按。** 上面白名单之外的远端动作，除非项目规则或收尾说明明确允许，否则判本轮失败。

## 本轮的报告（替代角色契约里的实现报告格式）

完整报告写进收尾说明给的报告文件，用下面的格式；没给路径时写到系统临时目录，并在回报里给出路径。回报正文只写三句话：处理了第几轮、推了什么、还有什么未决（先写 STATUS）；报告路径填进回报命令的 `--report-path`。回报的结果按 Orca 的定义填：`READY` 和 `BLOCKED_ON_DECISION` 填成功，`PARTIAL` 是没做完，填失败。

```
## STATUS
READY | BLOCKED_ON_DECISION | PARTIAL

（收尾说明明确要求「只列不修」的项即使仍开着也报 READY，并在未决项附清单；需求边界或业务口径要变、要编排者定了才能继续的报 BLOCKED_ON_DECISION；PARTIAL 只用于收尾说明内真正没做完的事）

## PR
<PR 链接>  head=<sha>  base=<分支>  draft/ready=<状态>

## 本次处理的 review 轮次
第 N 轮（共处理 N 轮 / 上限 M 轮）

## 判定表
| 位置 | 严重度 | 结论（采纳 / 不采纳 / 部分） | 依据 / 修复 commit |
| --- | --- | --- | --- |

## 未决项（到上限仍未闭环的）
| 位置 | 严重度 | 我的判断 | 建议处置 |
| --- | --- | --- | --- |
（没有就写 无）

## 验证
- <命令> → exit <码>（只跑与本次改动相关的）

## 推送与线程处置
head=<sha>；已推 commit=<sha 列表>；本轮 review 线程的回复与 resolve 情况；CI 与下一轮 review 未等待

## 没做 / 风险
<有意没做的、拿不准的>
```
