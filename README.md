# skills

个人维护的 Claude Code / Codex skill 集合：

| skill | 一句话 |
| --- | --- |
| [`foreman-orca`](foreman-orca/SKILL.md) | 在 Orca 里当编排者时用，是对 Orca 自带 `orchestration` skill 的补充。派活机制全部交给 Orca 原生；本 skill 只补「派什么、怎么验、怎么收」：复杂度预算与拆解规则、写要求的戒律、五个角色的契约与默认模型、验收与复审处置、止损、收口与报可合，以及配套模板。自包含，不依赖 `foreman`。 |
| [`public-access`](public-access/SKILL.md) | 让本地 HTTP / SSE / WebSocket 项目通过已有公网中转机、reverse SSH 与 Nginx TLS 获得稳定域名入口；提供严格 manifest、本地配置生成、独立隧道常驻和分层排障方法。 |
| [`mac-ai-disk-cleanup`](mac-ai-disk-cleanup/SKILL.md) | 清理被 AI 编程 agent 占满的 Mac 磁盘：按 APFS 真实占用盘点，判断 worktree、依赖、构建产物哪些能安全清，移进废纸篓并核对。自带两个只读盘点脚本，另附一份可改配置的每日自动清理样例。 |
| [`email-receiver`](email-receiver/SKILL.md) | 用 Himalaya v3 只读查收多个邮箱：列信、搜信、读正文、按需下附件，不发信。附 Gmail、Outlook、飞书、QQ、网易、iCloud、阿里邮箱等的配置模板，密码只存系统钥匙串。 |
| [`foreman`](foreman/SKILL.md)（旧版，暂不维护） | **已由 [`foreman-orca`](foreman-orca/SKILL.md) 接替，新任务请用它。** 以下是原介绍：编排层统筹、执行层干活。一份**分工指导**（统筹 / 执行怎么切、外派 foreman / spawn 两条通道怎么选、任务书与验收纪律，任何编排会话都适用）加一套**外派框架**（只在要把活外派给 spawn 之外的 Agent 时启用）：Claude Code 当编排者，指挥本地 codex（`codex app-server` 协议；claude 引擎 beta）在独立 git worktree 里调研、实现、交叉复审、验收、收尾成 PR，票 / 线程 / 角色由脚本强制，验收靠机械检查 + 事后越界探针。 |

## 安装

```bash
git clone https://github.com/fatoncn/skills.git ~/skills
ln -s ~/skills/foreman-orca ~/.agents/skills/foreman-orca   # Orca 里用；Claude Code、Codex 同样软链到各自的 skills 目录
ln -s ~/skills/public-access ~/.codex/skills/public-access   # Codex；Claude Code 可改为 ~/.claude/skills/
ln -s ~/skills/mac-ai-disk-cleanup ~/.claude/skills/mac-ai-disk-cleanup   # Codex 同样软链到 ~/.codex/skills/
ln -s ~/skills/email-receiver ~/.claude/skills/email-receiver   # Codex 同样软链到 ~/.codex/skills/，其他 agent 用 ~/.agents/skills/
```

`foreman`（旧版，暂不维护）依赖 `codex` CLI（已登录）、`python3`、`git`。第一次用先跑 `scripts/foreman.sh doctor` 和 `setup`，步骤见 [foreman/SKILL.md](foreman/SKILL.md)「第一次用」一节；变更记录在 [foreman/CHANGELOG.md](foreman/CHANGELOG.md)。

`public-access` 的本地生成与隧道运行依赖 Node.js 和 OpenSSH client；公网中转机需已有 OpenSSH server、Nginx 与可用的 ACME 客户端。

`mac-ai-disk-cleanup` 只支持 macOS，依赖系统自带的 `python3` 和 `git`；移进废纸篓用系统自带的 `/usr/bin/trash`。

`email-receiver` 依赖 [Himalaya](https://github.com/pimalaya/himalaya) v3.0.0 及以上（`brew install himalaya`）和 `jq`；用 OAuth 的邮箱另需 [ortie](https://github.com/pimalaya/ortie)。配置模板按 macOS 钥匙串写。
