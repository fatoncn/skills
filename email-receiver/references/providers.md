# 各邮箱只收信配置

写进 `~/.config/himalaya/config.toml`，按需要的邮箱取用。键名按 Himalaya v3.0.0 核对；写错的键会直接报错，不会被忽略。

- 都不写 `smtp` 段。只有一个账号能写 `default = true`。
- 示例里的 `alice@example.com` 换成自己的完整邮箱地址。
- 钥匙串条目的命名：`-s himalaya-<账号名> -a <邮箱地址>`，录入命令见 [SKILL.md](../SKILL.md)「首次配置」。
- **`sasl.plain` 和 `sasl.login` 不能随便换**：前者发 `AUTHENTICATE PLAIN`，后者发 IMAP `LOGIN`。163、126、阿里邮箱只认后者。报 `Not support mechanism` 或 `invalid command` 时先查这里。
- 专用密码本身通常也能发信和删信，只读靠的是不配 `smtp` 加上遵守 SKILL.md 的底线。能申请只读令牌的（Gmail API、Graph、Fastmail）优先用只读令牌。

## Gmail / Google Workspace

**方式 A，应用专用密码**（个人号推荐）：开启两步验证，在 <https://myaccount.google.com/apppasswords> 生成。

```toml
[accounts.personal]
default = true
imap.server = "imaps://imap.gmail.com:993"
imap.sasl.plain.username = "alice@example.com"
imap.sasl.plain.password.command = ["security", "find-generic-password", "-s", "himalaya-personal", "-a", "alice@example.com", "-w"]
mailbox.alias.sent = "[Gmail]/Sent Mail"
mailbox.alias.drafts = "[Gmail]/Drafts"
mailbox.alias.trash = "[Gmail]/Trash"
mailbox.alias.archive = "[Gmail]/All Mail"
```

界面不是英文时，`[Gmail]/` 下的名字会变，以 `himalaya mailbox list` 的输出为准。

**方式 B，OAuth**（组织禁用应用密码时）：用 [ortie](#oauth-令牌ortie) 取令牌，走 Gmail API。组织也可能限制第三方应用，那要管理员放行。

```toml
[accounts.work]
gmail.auth.token.command = ["ortie", "token", "show", "-a", "google-work"]
```

## Outlook / Microsoft 365

微软不接受密码登录，只能用 [ortie](#oauth-令牌ortie) 取令牌。Graph 可以申请只读权限，优先用：

```toml
[accounts.outlook]
msgraph.auth.token.command = ["ortie", "token", "show", "-a", "msgraph-outlook"]
```

需要按未读搜索时改用 IMAP。两者的令牌不通用，ortie 里要各建一个账号：

```toml
[accounts.outlook-imap]
imap.server = "imaps://outlook.office365.com:993"
imap.sasl.xoauth2.username = "alice@example.com"
imap.sasl.xoauth2.token.command = ["ortie", "token", "show", "-a", "msimap-outlook"]
```

## 网易 163 / 126 / Coremail

网页版「设置 › POP3/SMTP/IMAP」开启 IMAP 并生成授权码。126 把服务器换成 `imap.126.com`。

```toml
[accounts.netease]
imap.server = "imaps://imap.163.com:993"
imap.id.auto = true        # 不发 ID 会报 Unsafe Login
imap.sasl.login.username = "alice@example.com"
imap.sasl.login.password.command = ["security", "find-generic-password", "-s", "himalaya-netease", "-a", "alice@example.com", "-w"]
```

其他 Coremail 企业邮向管理员要服务器地址，同样保留 `imap.id.auto = true`。用 `sasl.plain` 或 `sasl.xoauth2` 时再加 `imap.sasl-ir = false`：它会声明支持 SASL-IR，却拒绝这种登录。

## QQ 邮箱 / 腾讯企业邮

QQ 邮箱用网页版设置里生成的授权码；企业邮用客户端专用密码，服务器换成 `imaps://imap.exmail.qq.com:993`。

```toml
[accounts.qq]
imap.server = "imaps://imap.qq.com:993"
imap.id.auto = true
imap.sasl.plain.username = "alice@example.com"
imap.sasl.plain.password.command = ["security", "find-generic-password", "-s", "himalaya-qq", "-a", "alice@example.com", "-w"]
```

只能看到最近 30 天的信时，去网页版的收发信设置里把收取范围改成「全部」。

## 飞书邮箱

先由管理员开启第三方邮箱客户端登录，再到飞书**桌面端**「设置 › 邮箱 › 第三方邮箱客户端登录」生成专用密码，手机和网页端没有这个入口。

```toml
[accounts.feishu]
imap.server = "imaps://imap.feishu.cn:993"
imap.sasl.plain.username = "alice@example.com"
imap.sasl.plain.password.command = ["security", "find-generic-password", "-s", "himalaya-feishu", "-a", "alice@example.com", "-w"]
```

## iCloud Mail

在 Apple 账户页面生成 App 专用密码。登录名先用 `@` 前面的部分，连不上再换完整地址。

```toml
[accounts.icloud]
imap.server = "imaps://imap.mail.me.com:993"
imap.sort.fallback = true  # iCloud 的服务器排序不可信；v3.0.0 会自动识别，这里写明
imap.sasl.plain.username = "alice"
imap.sasl.plain.password.command = ["security", "find-generic-password", "-s", "himalaya-icloud", "-a", "alice@example.com", "-w"]
mailbox.alias.sent = "Sent Messages"
```

## 阿里邮箱

管理员允许第三方客户端登录后，在网页版生成第三方客户端安全密码。

```toml
[accounts.aliyun]
imap.server = "imaps://imap.qiye.aliyun.com:993"
imap.sasl.login.username = "alice@example.com"
imap.sasl.login.password.command = ["security", "find-generic-password", "-s", "himalaya-aliyun", "-a", "alice@example.com", "-w"]
```

## 通用 IMAP / JMAP

自建 IMAP 照飞书的模板换服务器。只支持 STARTTLS 时写 `imap.server = "imap://mail.example.com:143"` 加 `imap.starttls = true`。

JMAP 以 Fastmail 为例，生成 API token 时选只读：

```toml
[accounts.fastmail]
jmap.server = "https://api.fastmail.com/jmap/session"
jmap.auth.bearer.token.command = ["security", "find-generic-password", "-s", "himalaya-fastmail", "-a", "alice@example.com", "-w"]
```

## OAuth 令牌：ortie

`brew install pimalaya/tap/ortie`。从 [ortie README](https://github.com/pimalaya/ortie#configuration) 复制 Google 或 Microsoft 的现成账号到 `~/.config/ortie/config.toml`。

**每个邮箱加协议的组合用一个独立别名**，如 `google-work`、`msgraph-outlook`、`msimap-outlook`；同一厂商的多个邮箱也要分开。ortie 不会按账号隔离存储，共用钥匙串条目时，后登录的会覆盖前一个的令牌，甚至读到别人的信箱。同一个别名要出现在四处：

- ortie 配置的表头 `[accounts.<ortie别名>]`
- 两条 `storage` 命令的 `-s ortie-<ortie别名> -a <邮箱地址>`
- 登录命令 `ortie auth get -a <ortie别名>`
- Himalaya 配置的 `["ortie", "token", "show", "-a", "<ortie别名>"]`

复制后改这几处：

1. 表头换成自己的别名。
2. `scopes` 收窄成只读，原样照抄会带上发信和日历、联系人权限：
   - Google：`["https://www.googleapis.com/auth/gmail.readonly"]`
   - Microsoft Graph：`["offline_access", "https://graph.microsoft.com/User.Read", "https://graph.microsoft.com/Mail.Read"]`
   - Microsoft IMAP：`["offline_access", "https://outlook.office.com/IMAP.AccessAsUser.All"]`，这个权限能改信，但不能发信
3. 令牌存进钥匙串，每个别名各用各的条目（下面省略了照抄的 `client-id`、`endpoints` 等）：

   ```toml
   [accounts.google-work]
   storage.read.command = "security find-generic-password -s ortie-google-work -a alice@example.com -w"
   storage.write.command = "security add-generic-password -U -s ortie-google-work -a alice@example.com -w \"$(cat)\""

   [accounts.msgraph-outlook]
   storage.read.command = "security find-generic-password -s ortie-msgraph-outlook -a alice@example.com -w"
   storage.write.command = "security add-generic-password -U -s ortie-msgraph-outlook -a alice@example.com -w \"$(cat)\""

   [accounts.msimap-outlook]
   storage.read.command = "security find-generic-password -s ortie-msimap-outlook -a alice@example.com -w"
   storage.write.command = "security add-generic-password -U -s ortie-msimap-outlook -a alice@example.com -w \"$(cat)\""
   ```

   `-w "$(cat)"` 会在登录和每次刷新写回的瞬间，把令牌放进本机进程参数，`ps` 能短暂看到。只适合个人单用户的 Mac，多人共用的机器不要用，改用专用密码、只读 API token，或能从 stdin 直接写系统 Keychain API 的工具。
4. 仅 Google：上游模板里有 `client-secret.raw`，删掉它，把值按 [SKILL.md](../SKILL.md)「首次配置」的办法交互录入钥匙串（`-s ortie-client-<ortie别名>`，`-w` 不带值），再改成读命令，这样 ortie 配置里也没有 `.raw`：

   ```toml
   client-secret.command = "security find-generic-password -s ortie-client-google-work -a alice@example.com -w"
   ```

最后由用户在自己的终端逐个别名运行 `ortie auth get -a <ortie别名>` 完成登录，再用 `ortie token inspect -a <ortie别名>` 核对实际授予的 scope 是否只读、有没有 refresh token（不会打印令牌）。有 refresh token 时，过期会自动刷新。

## 多台 Mac 同步

`config.toml` 只有账号名、服务器地址和读钥匙串的命令，没有密码，可以用 dotfiles 同步；里面有邮箱地址，放私有仓库。每台机器各自装好 `himalaya`，往本机钥匙串录入同名条目，再跑一遍 `himalaya account check -a <账号名>`。用 ortie 的账号在每台机器上各登录一次。
