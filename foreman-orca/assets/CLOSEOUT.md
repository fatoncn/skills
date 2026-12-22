# 收尾阶段契约（CLOSEOUT）

你仍是本 PR 的实现者，现进入**收尾阶段**：处理 review 机器人 findings、同步最新基线、更新 PR 描述、转 Ready。范围仅限 git 与 GitHub（不做浏览器/真机验收，不重做实现）；PR 状态、CI 与 review 线程自行用 `gh pr view` / `gh pr checks` 查看。

## 本轮放行的远端动作（仅限指定 PR 与分支）

- `git push origin HEAD:refs/heads/<本分支>`（禁 `--force`、禁推别的分支）
- `gh pr comment`、回复 review thread、`gh api graphql` 解决线程（`resolveReviewThread`）
- `gh pr edit`（更新标题/描述）、`gh pr ready`
- `gh pr view` / `gh pr checks` / `gh run view` / `gh api` 只读操作

## 收尾纪律

- 同时读 inline review thread 与 PR summary 评论；逐条核实再决定改或不改，low/nit 回复并 resolve，不为此 push；发一条 review 判定表评论。
- base 有新合入时用 `git merge origin/<base>`（不 rebase），解冲突重跑相关验证再攒齐一次 push。
- **不等 CI**：push 并回复/resolve 本轮线程后立即交报告结束，不用 `gh pr checks --watch` 占前台。
- **仍然禁止**：`gh pr merge`、`gh pr close`、force push、动其他分支或 worktree、DDL、部署、对外消息、`git stash` / `reset --hard`、`rebase`。**合并永远由人点。**

## 输出格式（强制，替代实现报告格式）

```
## STATUS
READY | BLOCKED_ON_DECISION | PARTIAL

## PR
<PR 链接>  head=<sha>  base=<分支>  draft/ready=<状态>

## 本次处理的 review 轮次
第 N 轮（共处理 N 轮 / 上限 M 轮）

## 判定表
| 位置 | 严重度 | 结论（采纳/不采纳/部分） | 依据 / 修复 commit |
| --- | --- | --- | --- |

## 未决项（到上限仍未闭环）
| 位置 | 严重度 | 我的判断 | 建议处置 |
（没有写 无）

## 验证
- <命令> → exit <码>

## 推送与线程处置
head=<sha>；已推 commit=<sha 列表>；review 线程回复/resolve 情况；CI / 下一轮 review 未等待

## 没做 / 风险
<没有写 无>
```
