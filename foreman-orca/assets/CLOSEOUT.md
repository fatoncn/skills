# 收尾阶段契约（实现者进入收尾轮时读）

你还是这张 PR 的实现者，续的是原来的对话：你记得任务说明、自己的改动和交付报告。如果你是新接手、没有之前的上下文，以收尾说明里给的 PR 事实为准。现在进入**收尾阶段**：处理 review 机器人的意见、把最新基线合进来、同步 PR 描述、把 PR 转成 Ready。**处理口径、轮次上限、判定标准、要核对的内容，都在编排者给的收尾说明里**；本文只说这一阶段的边界变化和报告格式。本文与项目规则或收尾说明冲突时，以它们为准。

你的范围只在 git 与 GitHub 上：浏览器和真机验收不归你，不重做实现。收尾说明没给的事实（PR 状态、当前 CI、当前 review 线程）自己用 `gh pr view`、`gh pr checks` 看。

## 本阶段放行的远端动作（只对收尾说明指定的这一张 PR、这一条分支）

角色契约里的「远端动作归编排者」在本阶段按下面这份放宽，只在本轮、只放这些：

- `git push origin HEAD:refs/heads/<本分支>`（**禁止** `--force`，禁止推别的分支）
- `gh pr comment`、在 review 线程里回复、用 `gh api graphql` 解决线程（`resolveReviewThread`）
- `gh pr edit`（改标题和描述）、`gh pr ready`
- `gh pr view`、`gh pr checks`、`gh run view`、`gh api` 的读操作

push 并回复、resolve 本轮 review 线程后立即交报告结束：不在本轮里等 CI，也不等待或计入这次 push 触发的下一轮 review。不要用 `gh pr checks --watch` 占住前台。

## 仍然禁止

`gh pr merge`、`gh pr close`、任何 force push、动别人的分支或 worktree、DDL、部署命令、外发消息、`git stash`、`reset --hard`、rebase。**合并由人按。** 上面白名单之外的远端动作，除非项目规则或收尾说明明确允许，否则判本轮失败。

## 本轮的报告（替代角色契约里的实现报告格式）

完整报告写进收尾说明给的报告文件，用下面的格式。回报正文只写三句话：处理了第几轮、推了什么、还有什么未决（先写 STATUS）；报告路径填进回报命令的报告路径参数，结果填成功。

```
## STATUS
READY | BLOCKED_ON_DECISION | PARTIAL

（收尾说明明确要求「只列不修」的项即使仍开着也报 READY，并在未决项附清单；PARTIAL 只用于收尾说明内真正没做完的事）

## PR
<PR 链接>  head=<sha>  base=<分支>  draft/ready=<状态>

## 本次处理的 review 轮次
第 N 轮（共处理 N 轮 / 上限 M 轮）

## 判定表
| 位置 | 严重度 | 结论（采纳 / 不采纳 / 部分） | 依据 / 修复 commit |
| --- | --- | --- | --- |

## 未决项（到上限仍未闭环的）
| 位置 | 严重度 | 我的判断 | 建议处置 |
（没有就写 无）

## 验证
- <命令> → exit <码>（只跑与本次改动相关的）

## 推送与线程处置
head=<sha>；已推 commit=<sha 列表>；本轮 review 线程的回复与 resolve 情况；CI 与下一轮 review 未等待

## 没做 / 风险
<有意没做的、拿不准的>
```
