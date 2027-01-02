# skills

个人维护的 Claude Code / Codex skill 集合：

| skill | 一句话 |
| --- | --- |
| [`public-access`](public-access/SKILL.md) | 让本地 HTTP / SSE / WebSocket 项目通过已有公网中转机、reverse SSH 与 Nginx TLS 获得稳定域名入口；提供严格 manifest、本地配置生成、独立隧道常驻和分层排障方法。 |
| [`mac-ai-disk-cleanup`](mac-ai-disk-cleanup/SKILL.md) | 清理被 AI 编程 agent 占满的 Mac 磁盘：按 APFS 真实占用盘点，判断 worktree、依赖、构建产物哪些能安全清，移进废纸篓并核对。自带两个只读盘点脚本，另附一份可改配置的每日自动清理样例。 |
| [`email-receiver`](email-receiver/SKILL.md) | 用 Himalaya v3 只读查收多个邮箱：列信、搜信、读正文、按需下附件，不发信。附 Gmail、Outlook、飞书、QQ、网易、iCloud、阿里邮箱等的配置模板，凭证按规则通过命令取用，不落配置文件。 |

`foreman-orca` 和旧版 `foreman` 2026-12-30 搬到了单独的仓库：[fatoncn/foreman](https://github.com/fatoncn/foreman)。按旧步骤装过的，克隆新仓库后把 skill 链接改指过去；新问题也到那边提。

## 安装

```bash
git clone https://github.com/fatoncn/skills.git ~/skills
ln -s ~/skills/public-access ~/.codex/skills/public-access   # Codex；Claude Code 可改为 ~/.claude/skills/
ln -s ~/skills/mac-ai-disk-cleanup ~/.claude/skills/mac-ai-disk-cleanup   # Codex 同样软链到 ~/.codex/skills/
ln -s ~/skills/email-receiver ~/.claude/skills/email-receiver   # Codex 同样软链到 ~/.codex/skills/，其他 agent 用 ~/.agents/skills/
```

`public-access` 的本地生成与隧道运行依赖 Node.js 和 OpenSSH client；公网中转机需已有 OpenSSH server、Nginx 与可用的 ACME 客户端。

`mac-ai-disk-cleanup` 只支持 macOS，依赖系统自带的 `python3` 和 `git`；移进废纸篓用系统自带的 `/usr/bin/trash`。

`email-receiver` 依赖 [Himalaya](https://github.com/pimalaya/himalaya) v3.0.0 及以上（`brew install himalaya`）和 `jq`；用 OAuth 的邮箱另需 [ortie](https://github.com/pimalaya/ortie)。配置模板不写明文密码，统一通过命令按规则取用凭证。
