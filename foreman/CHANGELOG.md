# foreman 版本记录

## 1.5.73 — 2026-12-25

- 和 `foreman-orca` 1.0.16 对齐模型选择：`implement` 的推荐引擎按活的类型分，界面、视觉、动效用反重力，其他代码和要斟酌措辞的文案用 codex；`mechanical` 的改文案只指照写好的内容改；复审不和实现用同一个模型，实现用了 codex 时复审改用 Claude 引擎。
- 去掉反重力试行和 2026-12-23 复盘的说法。只改文档，脚本和角色配置不变。
- 依据 cookie 2026-12-25「2个foreman都改下这个吧，虽然旧版不维护了」。

## 1.5.72 — 2026-12-25

- 标记为旧版，暂停维护，由 `foreman-orca` 接替。触发范围收窄到用户点名或已有的 Foreman 票和线程，不再收新 issue。只改文档。
- 依据 cookie 2026-12-25「foreman已经成为旧版skill，暂时不维护了哈」。

## 1.5.71 — 2026-12-23

- 加一句建议：高风险的票，对抗复审可以用两个不同的模型各审一遍，一先一后派。只改文档。

## 1.5.70 — 2026-12-23

- 极简流程的复审最多两轮：第 2 轮之后的修改由编排者自己看增量，拿不准的交给用户；需求变了的仍重新审。只改文档。

## 1.5.69 — 2026-12-23

- 审核范围的措辞改准：除测试代码和生成出来的文件之外，其余改动（含文档）仍要逐文件读完。只改文档。

## 1.5.68 — 2026-12-23

- 审核不再要求逐行读测试代码：只看加了、改了、删了哪些用例；测试代码和生成出来的文件不用逐行读，测试写得真不真由复审者查。
- 按减法复审的结论做轻：复审第⑤条末尾单起的一段并进上一条，极简流程里多余的「low 不处理」和第②条里重复的半句删掉。规则含义不变，只改文档。

## 1.5.67 — 2026-12-22

- 「小修轻量收尾」改名「极简流程」，用户点名的直接走。走极简的每一轮复审都只修 high，复审第⑤条整条提前到第 2 轮（#49）。
- 数值口径、数据丢失、安全、计费、告警失效这几类从「不能记着不修」改为从严：现实里会发生的照样修，造不出触发路径的可以不修。
- 减法复审改为和对抗复审一先一后派：执行器不允许同一张 PR 同时跑两条线程。`TRIM` 任务书的报告改用复审角色的报告标题，否则会被判成没交报告。只改文档，脚本行为不变。

## 1.5.66 — 2026-12-22

- 新增减法复审：第 3 轮复审起（小修轻量收尾从第 2 轮起），用复审角色另开一条线程，任务书用 `TRIM-<id>.md`，和对抗复审同时派，只看做法是不是比需求重了。
- 原来「返工满 2 轮就停下交给用户」改为：第 3 轮起对 high 也不直接修，先对照减法复审的结论；之后再多一轮返工只有做轻或有既定口径支撑的才自己定，其余交用户。
- 小修轻量收尾的内容改为：复审第一轮只修 high，medium 记着不修；减法复审提前到第 2 轮；不写闭环表格；真实复测仍交给合测。
- 简报加一行「减法复审」。只改文档，脚本行为不变。

## 1.5.65 — 2026-12-22

- 小修轻量收尾的适用范围扩大：不进生产逻辑、对用户没有任何直接或间接影响的内部改动也可以走，不限行数。这一档的内容不变，复审照做。只改文档，脚本行为不变。

## 1.5.64 — 2026-12-22

- 返工之后，后面的环节按改了什么重走：机械检查和审核每次重做，代码改过就再审增量，换了实现的审全量；需求变了的先改任务书和完成定义再派（#48）。
- 简报里做完又改过、没有重做的分两种：规则允许不重做的填 ⚠️ 并写明是哪一条，该重做的填 ❌。有 ❌ 的不报可合。需求中途变过的，每变一次写一行，说清之后重走了哪些环节。只改文档，脚本行为不变。

## 1.5.63 — 2026-12-22

- 红线措辞对齐 `foreman-orca`。合并默认由人执行，用户明确要求代合时编排者才合，执行者始终不合。须用户点头的动作收窄到不可逆和会影响线上的，不影响生产的写入直接做、做完汇报。通道定下来之后，只读调研不逐项再问。只改文档，脚本行为不变。
- 新增 Foreman 简报。报可合时，编排者在 PR 描述最后补一张表，逐个环节写明做了、没做全、不做还是未做；没有简报不报可合，走小修轻量收尾的要写明依据。PR 描述模板里原有的 `Code review:` 一行并入简报。

## 1.5.62 — 2026-12-17

- 反重力 ACP 按 PID、启动时间和 UID 识别进程，托管、换组或更名不再误判失核。换组后仍核查原组残留。复查旧账本时，同 UID 的历史误判不再阻止登记后代，UID 确实变化的代次仍被排除。会话发布后失核仍继续执行并交付原结果，迟到的协议错误按具体原因结算失败。清理未核清时提示账本路径，下次派发前自动复查（#44）。

## 1.5.61 — 2026-12-17

- 修复反重力 ACP 在 macOS 进程退出或 `ps` 短暂失败时误判失核的问题。下次派发自动复查 `unverified` 账本，成员和进程组均已清空时原样归档，否则提示存活 PID 和进程组（#44）。

## 1.5.60 — 2026-12-17

- 新增 `foreman watch`，跨仓库逐条通知新旧轮次的提问和结束。`--detach` 派出时无人等待会提示挂监听。
- 指定票的 `status` 只列本票 HOLD，从活执行体统计全机并发，避免扫描历史票。

## 1.5.59 — 2026-12-16

- 反重力试行：implement、mechanical 默认走 agy，复审走 codex，12-23 复盘。

## 1.5.58 — 2026-12-16

- **升级前先排空在跑的 agy 轮次**。反重力 `run` 和独立 `review` 统一走 ACP，删除 print 派发、启动重试和两个实验开关。并发按 `[engines.antigravity] concurrency`（1–3，默认 1）。
- 旧 print 线程和无模型绑定的反重力线程不能续跑，请 `--thread <新名>` 另开线程。历史账本仍可读。其他引擎的老线程续跑规则不变。
- 支持活动轮 steer、单题问答、release 和硬截止回收。清理账本封存时提示人工核对。

## 1.5.57 — 2026-12-15

- ACP 多槽，实验开关后启用，默认仍 1 路。桥被强杀后，下一轮自动复查遗留进程账本。仅 `FOREMAN_AGY_ACP_SLOTS=2` 或 `3` 生效，上限取该值与配置并发的较小值。print 与 ACP 不能混跑。升级到本版或打开实验开关前，先排空在跑的 agy 轮次。
- `--detach` 的 worker 标准错误写入轮次的 `.worker.log`，启动前 PID 核对失败会记录原因。

## 1.5.56 — 2026-12-15

- ACP 真实派发接线，临时开关后启用，默认仍为 print。设置 `FOREMAN_AGY_TRANSPORT=acp` 后，antigravity 的 `run` 和独立 `review` 使用 ACP，同一线程不能切换传输方式。
- 修复双连字符开头的线程名无法回答、首份表单归档时漏列其他问题、其他线程已终态的损坏表单阻碍回答，以及派发中断后自动选错实现线程。

## 1.5.55 — 2026-12-15

- 四个引擎的 `run` 绑定首轮实际派发的完整模型名，反重力包含首轮实际生效的档位。分配轮号后派发失败或取消，绑定仍有效。续跑和收尾沿用原模型与同意原话，角色默认模型变更不影响已有绑定。换模型请用 `--thread <新名>` 另起线程。
- 推理档仍可逐轮调整。反重力允许同族换档，下一轮省略模型和推理档时恢复绑定的档位。
- `run` 前置校验失败不占轮号、不创建绑定。Claude 并发已满时，新老线程均在派发前被拒，老线程也不再记录 CANCELLED。Codex 并发已满仍记录 CANCELLED 并保留绑定。
- 已有派发记录且没有绑定文件的老线程不迁移，横幅提示「老线程未绑定模型」。`review` 仍每次新开线程。

## 1.5.54 — 2026-12-15

- `answer` 在票锁内按题号合并尚未消费的答复。Codex 和 Claude 读到答复即继续，多题请在一条命令中重复 `--qid <题号> <文本>` 一次答完。统一答复会清除之前的逐题答案。
- 内部新增反重力 ACP 单题问答与活动轮 steer，尚未启用，派发仍走 print。

## 1.5.53 — 2026-12-15

- 内部新增反重力 ACP 单槽运行、截止取消、后代回收和清理异常检查，尚未启用，派发仍走 print。

## 1.5.52 — 2026-12-14

- 内部新增反重力 ACP 协议层、配置回读和事件回放，尚未启用，派发仍走 print。

## 1.5.51 — 2026-12-14

- 反重力 `run` / `review` 支持 `--model opus|sonnet|gemini`，默认沿用角色模型的档位后缀，未配置时取 `medium`。换族或角色未配置时仍须逐轮记录模型同意原话。
- 已知模型族的档位在分配轮号前校验。Opus / Sonnet 最高为 high，Gemini Neon 支持 xhigh。请求、横幅、状态和报告都展示完整模型名。
- 从任务书取派发标题时按 Unicode 字符截取前 60 个，修复混排标题截坏汉字导致请求写入失败的问题。反重力缺模型同意时提示指定模型族。
- 操作手册补记 agy 1.5.30 的模型、并发、跨版本续跑和额度查询复验结果。
- `report` 优先展示 agy 启动模型，和请求不一致时并列提示；标题固定输出 UTF-8，并明确手册中的会话计数边界和额度窗口层级。

## 1.5.50 — 2026-12-13

- Codex 的 `implement`、`review` 和 `research` 角色默认使用 `gpt-6.3-astra`，推理档依次为 medium、high、medium。

## 1.5.49 — 2026-12-02

- 按 agy 1.5.20 实测纠正跳过审批后的权限说明：所有需确认动作自动放行，命令可联网并读取沙箱外配置；改文件不限目录，边界靠本轮说明，禁止读取或输出凭证及密钥值。同步引擎事实、位置块、横幅、手册、编排指南和自测。
- 不带跳过审批参数时的沙箱与无人值守取消现象仅作为操作手册中的历史背景。

## 1.5.48 — 2026-12-02

- beta 期间每轮 agy 加 `--dangerously-skip-permissions`，按用户口径自动放行需确认的动作；完全权限同意原话仍为起跑条件。
- 纠正反重力权限说明：改文件不限目录，命令默认在终端沙箱内，绕过沙箱的确认自动放行；同步位置块、引擎事实、横幅、操作手册与自测。

## 1.5.47 — 2026-12-02

反重力引擎放开到全部五个角色和 `foreman review`，角色边界只靠 prompt（改文件不限目录、不做按角色的权限兜底、不新增事后写入核对）。

- `foreman run` 去掉「只接 implement 角色」的限制：`implement`、`mechanical`、`review`、`research`、`accept`（及自定义角色）均可显式 `--engine antigravity` 派发；仍不会从角色配置或默认引擎里隐式选中。模型取 `[roles.<角色>.antigravity] model`，未配时报错提示去配置或用 `--model` 加 `--model-consent`。
- `foreman review` 支持 `--engine antigravity`：每次照旧开新线程（`conversation_id = null`），交付报告为最后一条消息；没有只读沙箱，须先在本机配置 `[engines.antigravity] full_access_consent`，只读要求写进 prompt 与位置块；复审轮次纳入反重力并发计数、`require_antigravity_slot` 预检和 `foreman release` 停止范围。
- `--writable` 对 antigravity 放开且改用数组保留含空格的完整路径（codex / claude / antigravity 共用，codex 快照不变）：写入 `request.json`、`jsonl` 首行 `_foreman` 标记和位置块，`report`（`summarize.py`）照常把它当作内部目录。
- 位置块 `position_block` 给 antigravity 按角色写醒目边界说明：`review` 只读不改不建不删不 commit、结论放最后一条消息，注明改文件不受目录限制，并去掉「额外可写」与临时文件例外（登记目录仅标为「供参考的材料目录（只读）」）；`research` / `accept` 只往 `--writable` 登记的目录写交付物、不改 worktree、不 commit；`implement` / `mechanical` 只改本轮 worktree 里的文件（带 `--writable` 时注明该目录只用来写交付物）；全角色保留「不改写 git 历史（撤销用 `git revert`）」。同步更新 `antigravity.py` 引擎事实。
- 复审返工 r1 / r2：`project_config.py get --consent-str` 校验 `full_access_consent` 必须是非空且非大小写 `true`/`false` 字面量的字符串，项目级显式配 `false` 视为关闭且不回退全局（run / review / doctor 共用）；`antigravity.py` 支持 `out_path`，在写 `.rc` 前同目录临时文件原子写入目标（符号链接写指向文件、保留已有权限、失败判 rc 1 `out_copy_failed` 且不动旧目标），`exec_call` 恢复基线实现仅跳过 antigravity 的重复拷贝；`--help` 复审行补注 antigravity 改文件不限目录只读靠 prompt。
- 保留拒绝：`--closeout`、`steer`（含 `--from-queue`）、`--thinking`、`--max-turns`、`--max-budget-usd`、`--question-timeout` 仍明确拒绝。
- 文档同步：`references/foreman-operations.md`、`references/project-config.md`、`SKILL.md`（版本号 1.5.47）、`doctor` / `usage` 文案；不动 `references/orchestration-guide.md` 和 `assets/roles/`。
- 自测：改写 `tests/antigravity_selftest.sh` 并补 `tests/antigravity_replay.py` 用例，覆盖五个角色和 `review`（含 rc=0 + `--detach --out` 全程无 DEAD、符号链接保留、写失败 `out_copy_failed`、缺报告标记 rc=6）、含空格 `--writable` 正反例、`full_access_consent` 类型/字面量/项目级关闭校验、复审 prompt 无可写/例外措辞、`release` 停复审轮次、claude `--out` 符号链接回归，以及全部保留拒绝项（含非零退出码校验）。

## 1.5.46 — 2026-12-01

反重力引擎阶段 1（方案和两轮真 agy 实测见批次 antigravity-engine-20261201 的 PLAN-patches.md；叠在 1.5.45 / PR #42 之上）。

- 并发上限可配：`[engines.antigravity] concurrency` 取 1-3（仓库模板和缺省 1；超过 3 明确报错，实测只覆盖到 3）。`run` 预检、`status` 末行、`doctor` 都按这个上限。桥的全机锁 `antigravity.lock` 换成 N 个槽位 `$FOREMAN_HOME/antigravity.slot.<i>`（flock LOCK_NB 逐个尝试，占满判 rc 3「并发已满」；槽位文件登记桥 pid 和 agy pid，持有者已死的内容按过期处理），另加启动锁 `antigravity.launch.lock`：持有到 init 事件、agy 退出或最多 15 秒，锁内查外来 agy 进程（存活的 agy CLI 进程里，pid 和祖先都不在有效槽位登记里的）、启动 agy、立刻登记 pid——启动串行、运行并发，避开同秒启动、日志撞名和 #1956 的竞争。文档写明残留风险：轮次运行期间别自己启动 agy（#1884 原帖形态，foreman 只能在派发时拦住先开着的）。
- 失败自动重试：只在本次尝试还没出现 init 事件时，只重试瞬时原因（`Eligibility check failed` 含 5xx / EOF、空 conversation id、`initialized by another opener`），最多 2 次、间隔 30 / 60 秒；等待只占槽位不占启动锁，SIGTERM 能打断（rc 143，不再重试）；每次重试重新拿启动锁、重查外来进程；续跑重试带同一个 `--conversation`。认证失败、额度用尽、无效模型、软拒绝、init 之后的失败一律不重试。事件流每次尝试留 `_foreman` `attempt` / `retry` 记录；摘要器以 retry 为界，被重试掉的失败不再计入阻塞项（`tail` 显示 `[attempt n]` / `[retry]`）。
- 失败细分 rc 4（引擎不可用）：认证失败、额度用尽（只按文档 / issue 文本判，未实测）、瞬时原因重试用尽；`report` 出 `ENGINE_DOWN` 横幅和阻塞项，`status` 显示 ENGINE_DOWN。认证失败快速失败：无终端时 agy 打出 `Authentication required` 后会干等 60 秒，桥见到这行立即结束 agy 进程组。不用 `AGY_ERROR` 的 `retryable` 决定重试（#1018：额度用尽时它也是 true）。夹具用 Q1c / smoke B 的真实输出，OAuth URL 换占位符。
- 推理档：`run --effort low|medium|high|xhigh`（缺省取 `[roles.<角色>.antigravity] effort`）把模型名的档位后缀换成新档位（`gemini-4-neon-high` + `--effort xhigh` → `gemini-4-neon-xhigh`），桥仍只传 `--model`（agy 的 `--model` 带后缀再传 `--effort` 会冲突）；模型名不带后缀、档位非法在 `begin_dispatch` 之前报错；只改档位不需要 `--model-consent`。`--effort` 移出反重力的拒绝列表。
- `foreman release` 能停反重力轮次：核实 `run-N.pid` 是跑这份 request 的桥（argv 身份，防 pid 复用误杀）后发 SIGTERM，走桥的清理（整组结束，rc 143）；新增内部子命令 `antigravity.py verify <request> <pid> [TERM]`。claude 引擎不变。
- 派发契约：反重力的位置块加一句「不改写 git 历史（不用 `reset --hard` / `push -f` / `rebase -i`），撤销已提交的改动用 `git revert`」（第二轮实测里 agent 自己执行了 `git reset --hard HEAD~1`）。
- 复审返工 r1：`release` 等 rc 文件出现就返回（原先白等满 25 秒）；认证快速失败的监视只管开跑之前（init / step_update 出现即停）；显式 `--model` 时不套角色配置的 effort；登记的 agy 要求父进程是登记它的桥，每次尝试结束把槽位里的 agy pid 写回空；request 缺 `slot_prefix` / `launch_lock_path` 直接失败；`release` 无法核实桥身份时明确提示；文档对齐（rc 列表、重试等待计入 `--timeout`）。
- 自测：假 agy 新增 seq 场景（按调用次数回放不同场景）、启动计时、auth 干等、exec 成独特路径 sleep 等；新增夹具 `eligibility-500` / `auth-required` / `late-error`；覆盖槽位 N=1 / N=3、第 N+1 个被拒不分配轮号、外来进程拒绝、已登记不算外来、过期槽位复用、启动锁串行、重试 / 认证快速失败 / init 后失败不重试 / 等待期 SIGTERM、推理档映射与报错、`release` 停轮次。

## 1.5.45 — 2026-12-01

- 新增 antigravity（反重力官方 CLI `agy`）beta 引擎，第四个引擎；试点只接实现角色，必须显式 `run --role implement --engine antigravity`。`review`、其他角色、`steer`、`--effort` / `--thinking` / `--max-turns` / `--max-budget-usd` / `--writable` 一律明确拒绝，不做提问桥。
- 新桥 `scripts/antigravity.py`：每轮一个 `agy -p <prompt> --output-format stream-json --model <m>`（续线程加 `--conversation <id>`），`stdin=/dev/null`、独立会话、cwd 为 PR 工作树；NDJSON 原样写 `run-N.jsonl`，首尾补账本事件。成功只看 `result` 事件（`SUCCESS`、无 `denied_actions`、`conversation_id` 与 `response` 非空），不看 agy 退出码；agy 的退出码不透传（其 3 = print-timeout，会与账本 rc 3「未开跑」撞车），按 claude 桥的语义映射为 0 / 1 / 3 / 6（缺报告标记）/ 143；桥同时处理 SIGHUP。antigravity 线程拒绝 `--closeout` 与 `--question-timeout`，位置块 cwd 给工作树。foreman 取消或超时时向 agy 进程组发 SIGTERM，宽限期后 SIGKILL。
- 整机并发 1（已知 bug google-antigravity/antigravity-cli#1884：并发 `agy -p` 会接管别的会话、失控扣额度）：桥起跑前拿 `$FOREMAN_HOME/antigravity.lock`（非阻塞，拿不到按未开跑失败），再查本机有没有存活的 agy CLI 进程（`ps` 可执行文件路径含 `/antigravity-cli/`，含用户自己开的交互式 agy），有就拒绝并说明原因；`run` 另有 `require_antigravity_slot` 预检，`status` 末行显示 antigravity 并发 / 上限 1。
- 完全权限同意：agy 无法限制在工作目录内，每轮必须有用户同意原话——`run --full-access "<原话>"`，或本机 `[engines.antigravity] full_access_consent`；`[roles.implement].full_access = true` 不算数。留痕复用 `run-N.full-access` / `!FULL` / report 横幅。仓库模板只给注释示例，不预置同意。
- 配置：`[roles.implement.antigravity] model = "gemini-4-neon-high"`（档位写在 slug 里，传 `--effort` 会与 `--model` 冲突退出 1）；`[engines.antigravity]` 的 `full_access_consent` / `bin`；环境变量 `FOREMAN_AGY_BIN`。`doctor` 加 antigravity 小节（agy 版本、是否配了同意、并发池）。
- 摘要器：`scripts/antigravity_events.py` 解析 agy 的 jsonl（init / step_update / result）；最后一条消息、会话累计用量、`denied_actions` 软拒绝横幅、`run_command` 命令进入禁用命令探针、写文件工具路径列为「尝试写入」。`summarize.py` 的引擎识别认 antigravity，`list` 图例 `g = antigravity`。
- 文档：编排指导角色表加「推荐引擎」一列（全部为 codex）；操作手册新增 antigravity 一节（用法与已知限制）；project-config 补配置键。
- 自测：新增 `tests/antigravity_replay.py`（假 agy + 桥回放）、`tests/antigravity_selftest.sh`、`tests/fixtures/antigravity/`（本机探针的脱敏样本）；selftest 把假 agy 软链到 PATH 最前，自测不会调用真 agy。
- 真 agy 冒烟后补：`edit_file` 计入「尝试写入」；antigravity 并发预检挪到 `begin_dispatch` 之前（被拒不留 CANCELLED 轮次）；操作手册写清 `release` 无效、用 `kill -TERM <status 里的 pid>` 提前停（rc 143）。
- 依据：cookie 2026-12-01 要把反重力接成第四个引擎、「接受完全权限运行」；行为依据为本机对 agy 1.5.20 的实测记录。

## 1.5.44 — 2026-12-01

- 现象：codex 引擎的完全权限轮次（`run --full-access "<原话>"`，或本机 `config.toml` 里 `[roles.<名>].full_access = true`）全部启动失败，rc=3，`turn_summary.status` 为 `not_started`，报错「hold 启动失败（线程没载入）: sandbox=danger-full-access 被拒绝：只有用户明确要求……才允许」。
- 原因：`hold_dispatch` 起常驻执行体时，从本轮 `request.json` 挑字段写 `hold.json`，清单里有 `sandbox`，漏了 `user_explicitly_approved_full_access` 和 `full_access_reason`；执行体启动时的硬规矩检查因此认定「用户没有明确要求」。
- 影响范围：从常驻执行体上线起，codex 的完全权限从来没有生效过，真实账本里 11 轮全部未开跑。
- 修法：`hold.json` 的字段清单补上这两项；启动时的硬规矩检查不变。自测新增用例：假 codex app-server 跑完一轮完全权限，断言 `hold.json` 带这两项且轮次不是 `not_started`。
- 依据 fatoncn/skills#41，cookie 2026-12-01「修，直接push」。

## 1.5.43 — 2026-12-01

- `run` / `review` 在输出管道提前关闭后继续派发。交接前中断的轮次显示 `CANCELLED` 并注明未开跑。SIGKILL（`kill -9`）或断电恰好落在派发窗口时，仍可能来不及记录失败。
- 常驻执行体按 PID、argv 和 hold 目录核实身份。读不到 argv 时按存活处理，保留原执行体和队列。确认失联后，旧排队轮和已领取但未完成的轮次记为 `DEAD`，新执行体只跑新请求。
- `release`、`cleanup` 和 `gc` 发信号前再次核对身份，正常释放排队轮会跳过自动检查。核对 argv 与发送信号之间仍有 PID 被复用的竞态。
- 读不到 argv 且进程属主不是当前用户时（macOS 读他人进程 argv 报 EINVAL），判为确定不是本执行体，不再永久按存活处理。属主是本用户但读不到 argv 仍按存活处理。
- `wait` 选目标时跳过开始前就已是 `DEAD` 的轮次（不论有无 `.lost`），与 1.5.42 一致，并打印一行提示（哪些票、哪些轮次，不改返回码）；只有 `wait` 期间从 QUEUED / RUNNING / WAITING / CHECKING 变成 `DEAD` 的轮次才按失败返回 1。避免 release 后另起新线程时，旧线程遗留的带 `.lost` 轮次让此后每次 `wait` 都返回 1、盖住新线程的返回 2。
- 操作手册：后台派发成功以退出码为准，「末行」指 stdout 的最后一行，stdout 与 stderr 合流后的先后顺序不保证。
- PID 原子发布。同批有提问和失败时，`wait` 列出失败轮并优先返回 3。复审取材料时跳过已取消和未开跑的轮次。
- 依据 fatoncn/skills#38、#39，cookie 2026-11-30「foreman 派实现开 PR」。

## 1.5.42 — 2026-12-01

- 复审循环先分类再处置（编排指导阶段 4 第②条）。每条 medium 以上的意见，先对着 base 核，判属于三类中的哪一类：
  - 本 PR 引入的回归或验收失败：修；
  - 本 PR 引入、但只在罕见或理论场景触发：默认记着不修，写进已知限制；
  - 不是本 PR 引入的既有问题：另开 issue，不阻塞本 PR。

  返工任务书只写分到「修」的那些。第 2 轮起只处理上一轮修复新引入的问题。返工满 2 轮还在冒新的 medium 以上，就停下交用户定（原来是 3 轮）。新增三个「把复审意见全当要求、方案一路膨胀」的反例。
- 阶段 0 新增「复杂度预算」：开工前定要防的现实场景、改动量级和风险档，推到预算的两倍以上就停下问用户。阶段 2 新增第六条戒律「范围封闭、不加设计」，任务书模板加了规模上限和「票面之外做了什么」。这两条来自原先只记在单个项目记忆里的用户口径（11-05、11-24）。
- 「低风险改进直接修」和「廉价可修吗」都限定在本 PR 已触碰的面。
- 复审角色文件新增「严重度与来源」：按现实触发路径和后果定 high / medium / low；每条意见标明是「本次引入」还是「本次放大」，既有问题只放进「需求口径之外的观察」。已有的本机 `~/.foreman/roles/review.md` 不会自动更新，要手动从 `assets/roles/review.md` 同步。
- 修正 REVIEW 模板与 brief 模板里的规则引用；原来按序号写的「第四条戒律」本就指错了条，现在改为按条目名称引用。
- 依据：cookie 2026-12-01「我发现不止一次出现这个情况，我怀疑现在是有什么文档或者话存在误导的倾向」「按这四处改」。

## 1.5.41 — 2026-11-27

- 修复编排者把只读复审误判为「没干活」：编排者常在复审任务书里要求「把结果写到某文件」，但复审是只读沙箱，写不了，只能在消息里说明；编排者去找文件没找到，就以为它没干活。历史留存里两条复审路径都出现过。
- `foreman review --out <文件>`：复审跑完，由脚本把报告（复审者的最后一条消息）拷到指定文件，复审者照旧只读。目录不存在时自动建；不能落在被审的 worktree 里。
- `wait` / `report` 在复审轮的摘要后点明：报告就是最后一条消息，给出 `review-N.last.md` 的路径；用了 `--out` 时一并给出拷贝位置，拷贝失败时告警。
- 操作手册、REVIEW 模板、角色表与命令速查写明：复审报告就是最后一条消息，任务书里不要写输出路径或交付目录，要留档用 `--out`。
- 依据 cookie 2026-11-27「编排者要求只读的review角色也写文档（复审结果），结果review本来就不能写啊，所以只能返回消息，但是编排者以为执行者写了任务书去看发现没有，就以为没干活」「问题一我同意你的改法」。

## 1.5.40 — 2026-11-27

- `foreman` 可以加到 PATH：`foreman.sh` 经软链调用时逐跳解析到脚本本身再定位 skill 目录（以前经软链调用会找错目录，加载不到配套脚本）。「第一次用」第一行改为建软链 `ln -sfn ~/.claude/skills/foreman/scripts/foreman.sh ~/.local/bin/foreman`，文档里的 `$FOREMAN` 统一改成 `foreman`，没加 PATH 时退回安装目录下的全路径。
- `doctor` 检查 PATH 上的 `foreman`：没加时提示建软链；指向的不是本脚本（同名工具或旧安装）时告警。只提示，不自动建。
- 依据 cookie 2026-11-27「foreman每次用的时候都要写绝对路径，能不能加到path里面」「foreman的setup指导也建议加到path」。

## 1.5.39 — 2026-11-26

- Codex 实现角色的指定模型由 `gpt-6.2-sol` 改为 `gpt-6.2-astra`，默认推理档仍为 medium。角色表、setup 模板、项目配置示例与自测同步。已有的本机 `config.toml` 不会自动改写，要手动把 `[roles.implement]` 的 `model` 改成新值。
- 依据 cookie 2026-11-26「把 codex 的实现推荐模型改为 6.2astra」。

## 1.5.38 — 2026-11-24

- SKILL.md 末尾新增「反馈」一节：使用中发现 Foreman 自身的问题时，查重、整理草稿，经用户确认后到 fatoncn/skills 提 issue；`gh` 不可用时把草稿和链接交给用户。
- 依据 cookie 2026-11-24「按你的建议加」。

## 1.5.37 — 2026-11-24

- 本机 `config.toml` 的 `[roles.<名>]` 可写 `full_access = true`，让该角色的 codex 轮次常开完全权限，效果与留痕同 `run --full-access`；review 角色不生效，默认关闭。

## 1.5.36 — 2026-11-24

- 每轮位置块提示测试和脚本的临时文件写入系统临时目录，交付目录只放交付物。

## 1.5.35 — 2026-11-24

- `run` 必须指定角色，显式续已有线程和收尾轮可沿用线程角色。角色表改用指定模型，派发偏离须先经用户同意，Foreman 用 `--model-consent` 记录原话。
- 拆解方案不再逐票给用户过目，只上报影响结果的取舍和需要用户拍板的点。
- 升级前启动的 Codex 常驻执行体仍运行旧代码。若要派发偏离指定模型的轮次，先用 `release <id> --thread <名>` 释放对应的旧执行体，新启动的执行体才会按轮传模型。

## 1.5.34 — 2026-11-20

- 新增 `foreman gc`，默认预览，显式执行时按闲置时间和 Git/PR 状态回收 worktree。HEAD 已进入基线时按无新提交判断，须至少有一轮未取消且退出码为 0 才能回收。外部命令失败时可查看脱敏诊断。新增 `list --json` 与 `--all-projects`。cleanup 显式检查未跟踪文件。手动 check 在票锁内确认登记和目录身份并写入开始日志。
- 起因：#35 第 1 条，票合并后 worktree 无人回收，是本机磁盘堆积的主因。
- 依据 cookie 2026-11-20「按这个开工」「收窄范围，继续推进」。

## 1.5.33 — 2026-11-20

- doctor 列出 `rateLimits` 与 `rateLimitsByLimitId` 的全部额度窗口，按展示内容消重，同一额度桶同一窗口的展示内容不一致、或默认快照缺 id 且同时返回具名桶时标明来源；读取失败或字段缺失时降级为「额度未知」，不阻断其余诊断。
- 起因：#35 第 3 条，只读 primary 窗口导致额度误报，按「额度告急就改道」的编排指导差点改错执行通道。
- 依据 cookie 2026-11-20「按这个开工」。

## 1.5.32 — 2026-11-20

- codex 二进制查找顺序改为跟随桌面端：`FOREMAN_CODEX_BIN` → 桌面端自带 `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex` → 旧位置 `…/Resources/codex` → PATH 上的 `codex`。原顺序 PATH 优先，且桌面端路径已过时，本机实际用的是 npm 装的 0.159.2，看不到桌面端（0.171.0-alpha.13）已支持的 gpt-6.2 系列。
- 推荐模型升到 6.2：旗舰 gpt-6-astra → gpt-6.2-astra（review / research），次旗舰 gpt-6.1-sol → gpt-6.2-sol（implement / accept），档位不变；mechanical 推荐改为 gpt-6.1-terra / medium（Claude 仍 low）。编排指导角色表、`setup` 生成的角色模板、`project-config.md` 示例与分发快照同步。已有本机配置不受影响，按需自己改。
- 依据 cookie 2026-11-20 口径「把foreman的推荐模型astra和sol提到6.2」「desktop已经支持了，我记得codex-server是跟着desktop的」，并按用户确认并入 11-19 未提交的 mechanical 推荐改动。

## 1.5.31 — 2026-11-20

- codex 并发上限的默认值由 5 提到 20：本机 `config.toml` 首次生成的默认、读取兜底、`init` 生成的项目骨架、`foreman.toml.example` 与文档同步改；已存在的本机 / 项目配置不受影响，按需自己改。
- 起因：本机多项目并行时，合计在跑的 codex 线程常超过 10，从上限 10 的项目派发被拒；codex 订阅额度并不紧张，限制来自 foreman 自己的闸门。
- 依据 cookie 2026-11-20 口径「默认改成20，10提到20」。

## 1.5.30 — 2026-11-19

- review 机器人轮次规则补明：同步 base 的 push 本身不占一轮，但它触发的重审也不重新起算，重审出的条目计入原有上限，到上限照旧交人拍板。
- 起因：原句「同步 base 的 push 不算一轮」单独看，容易被读成同步 base 后轮次重新起算；同步 base 常触发全量重审，按那种读法会一轮轮修下去。
- 依据 cookie 2026-11-19 确认补这半句。

## 1.5.29 — 2026-11-18

- 编排指导两处「默认次旗舰 / 如 opus」改为按角色表选模型；规则句只指向角色表，不在别处重抄角色到模型的映射，避免角色表更新后口径再次不一致；子 agent 显式传 `model`，不继承主会话模型。
- 起因：这两句与同文件角色表的 Claude 列不一致（`implement` / `mechanical` / `accept` 是 Sonnet，`review` / `research` 是 Opus），按这两句派 spawn 时子 agent 几乎都传了 Opus。
- 依据 cookie 2026-11-18：「其实就是让各处文档对齐口径对吧」「最好去掉"默认用XX模型"这种，因为理想情况下就是按角色选模型，这个默认的说法，鼓励使用者不看角色来定模型」。

## 1.5.28 — 2026-11-18

- 高风险的票，对抗复审循环结束后、大验收和报可合之前，再补一次 Claude Code 内置的 `/code-review`（high 档）。单票流水线变为：调研 → 实现 → 小验收 → 复审 ↔ 改 → 高风险再补 `/code-review` → 大验收。
- 风险档从「低 | 中高」改成「低 | 中 | 高」。高 = 项目规则点名的核心链路、数据写路径 / 迁移 / 权限 / 计费、会在生产上无人值守执行的操作，或面积大（几十个文件、跨多个区域）；由编排者判，写进任务书和 PR 描述。review 机器人的轮次上限不变（低 1 轮，中、高 2 轮）。
- 跑法：另起一张票，`run --role review --engine claude --model <Opus 系列旗舰，如 claude-opus-5-5>`，任务书用新增的 `CR-<id>.md` 模板，只调用内置 `code-review` skill、结论原样进报告。**这一轮的 claude 引擎不算 beta、不需要用户另行点名**；claude 引擎的其他用途仍是 beta、用户明确要求才派。
- 结论仅供参考，不一定都是真问题：编排者逐条对着代码核实，成立且影响本 PR 正确性的才派返工，其余记「不是问题 + 理由」；返工后只对增量再跑，最多 2 轮，不占对抗复审的轮次，到上限交用户。PR 描述加一行 `Code review: …` 记录。
- 依据 cookie 2026-11-18：「foreman这边我想复审完对于高风险的需求，再补一次claude /code-review（其实就是aha项目新增的规则，但是我觉得这挺好，补进foreman流程里）」「claude code-review，出来的问题一样仅供参考，不一定都是真问题」「这里注意推荐opus系列旗舰模型（如Opus 5.5）」「仅把claude-review视为非beta，其他的claude引擎依然保留beta和必须明确指定」。来源做法：Ahaboard `AGENTS.md` 第七节（Peter 2026-10-29）。

## 1.5.27 — 2026-11-15

- 验收证据不因隐私打遮盖：`accept` 角色文件新增一条——截图保留原图，不涂抹、不打码、不裁掉账号信息或内容；验收小任务书模板的「证据要求」同步加一条，并提醒编排者不要在任务书里写「截图里有就遮盖」。密钥 / 令牌 / 密码不进证据、任务书点名不许看的不截，这两条不变。
- 起因：移动端导入 P0 的 iOS / Android 验收里，编排者在任务书写了「证据里不出现账号身份，截图里有就遮盖」，执行器把截图里的对话标题、消息正文、状态栏直接涂成色块再保存、没留原图；负责人要问题截图时拿到大片灰块，像素已被覆盖去不掉，只能重新上真机截。
- 证据可以上传：验收截图会被贴到 issue / PR 里给同事看，角色文件不写「证据不提交不上传」这类限制。
- 依据 cookie 2026-11-15：「以后验收不能因为隐私而遮盖。」「foreman验收角色也记录下这点」「另外证据并不是不能上传」。

## 1.5.26 — 2026-11-13

- 修复本机 Codex 并发数虚高、未达真实线程上限却拒绝派发的问题：一轮执行期间会把自动检查多算一次，执行结束后仍会把尚未结束的检查算作 Codex 线程。
- 原因：计数遍历的 `run-*.pid` / `review-*.pid` 同时匹配 `.check.pid`；检查没有 `.check.engine`，被默认归为 Codex，且 `.check.rc` 直到检查结束才写入。
- Codex / Claude 两个计数函数统一只接受 `run-<数字>.pid` / `review-<数字>.pid`，排除自动检查等带后缀的 PID 文件；selftest 覆盖两种引擎的执行中、执行已结束而检查仍存活，以及 review 与文件名过滤场景。
- 依据 cookie 2026-11-13：「可以修」。

## 1.5.25 — 2026-11-10

- 外派只用 codex 引擎：claude 引擎仍是 beta，**用户没有明确要求就不派 `--engine claude`**。写进编排指导的通道表和「已知降级」。
- 已知降级补一条：claude 引擎每一轮都在执行目录起一个 `claude -p` 会话并照常保存，会话沿用编排会话的入口标记（桌面版 / VSCode），因此会出现在用户自己的 Claude 会话列表里；codex 引擎与宿主 spawn 的子 agent 不会。
- 依据 cookie 2026-11-10：「foreman 的 claude 引擎应该还是 beta，除非明确要求暂时不用」。

## 1.5.24 — 2026-11-03

- 分工明确化：**实现者不做真机 / 浏览器 / 模拟器上的真实验收**，实现票的完成定义只写退出码可判定的项（类型检查、lint、单测、集成测试、本地打接口、prompt 抽样）；真实验收拆成独立的小验收票派 `accept` 角色。实现者的模型按擅长写代码选，驱动真机 / 浏览器不是它的长处；排查时仍可起模拟器 / 浏览器当调试手段，不作交付证据。
- 单票流水线定型：调研 → 实现 → 小验收（本 PR 触碰的面在真机 / 浏览器上跑通，问题在复审 1 前改掉） → 复审 ↔ 改（轮次按风险档，上限 2） → 大验收（用户整条流程；是否上真机按 09-13 的四种情况，四种之外 = CI + 逐行审 + 小验收证据）。写进阶段 4 与角色文件 `implement.md`。
- 依据 cookie 2026-11-03：「实现者的模型是按照擅长写代码选的，这里其实不太合适」「明确一下实现者不要负责真机、浏览器等真实验收，这部分可以交给一个小的验收票」「调研-实现-小验收-复审1-改1-复审2-改2-大验收」。取代 09-12「自测可含本 PR 触碰的面的浏览器自证」口径。

## 1.5.23 — 2026-10-23

- 编排指导阶段 4 新增一条建议（非硬规则）：同一批次里同产品 / 同主题的几张 PR，编排者可以合成一组派一条复审线程，一次报可合、按组合入；实现阶段仍一票一张 PR 并发，不汇总成一张 PR。
- 依据 cookie 2026-10-23：「实现并发开 PR 没问题，进 review 阶段可以把同类的 PR 合在一起 review」，并要求只作建议、不设硬规则。

## 1.5.22 — 2026-10-21

- 编排指导阶段 4：复审循环的终点由「没有 medium 以上真问题」改为「每条 medium 以上都有处置」：处置 = 修，或编排者判定「记着不修」（三条判据，影响数值 / 口径、数据丢失、告警失效不可记着不修），记着不修的写进 PR 正文「已知限制」，长期影响另立票；复审者分档不变。
- 依据 cookie 2026-10-21：复审有些 medium 是过渡性的或没必要改，硬要清零会改不该改的东西。

## 1.5.21 — 2026-10-19

- 编排指导「spawn 通道的具体规则」新增硬规则：每次 spawn 的 prompt 必须带角色文件（`~/.foreman/roles/<角色>.md`），任务书只写本票特有内容；没带角色文件的 spawn 不算合规派活。
- 依据 cookie 2026-10-19：spawn 复审 / 实现一直没拿到角色契约，复审把「同名不同口径」报成备注，真问题被注释关掉后合入。

## 1.5.20 — 2026-10-16

- 编排指导阶段 4：新增「复审是每张票的硬步骤，不按风险豁免；修复后必再派一轮只审增量，循环到没有 medium 以上真问题才报可合；超过 3 轮不收敛交用户定」。
- 阶段 5「小修轻量收尾」改为「复审只审增量不做全范围」，不再豁免复审。
- 依据 cookie 2026-10-16：一张数据票修复后未再复审即报可合；09-28 一批子 PR 同类教训。

## 1.5.19 — 2026-10-15

- 任务书第五条戒律「写结果判据，不写机制」；任务书模板完成定义加「真实数据回放」必填项。
- 编排指导阶段 4：需求符合度审核加「自报限制逐条问廉价可修吗」；新增「真实数据回放是交付前硬性一步」「低风险明显改进直接修」两段。
- review 角色默认清单加真实样本回放与自报限制逐条问；implement 角色「没做 / 风险」注明低风险可修项直接修。
- 依据 cookie 2026-10-15 复盘：几次基本问题漏网的共性是只对任务书与合成用例验、自报限制被默认接受。

## 1.5.18 — 2026-10-08

- `tail` 支持按线程或轮次主动读取详情，包含公开文字、工具参数和已落盘结果；可向前翻阅，并限制详情字符数。
- 常规 `tail`、`wait` 和报告输出保持原样，不增加自动提醒或必做检查。

## 1.5.17 — 2026-09-30

- Codex implement / mechanical / accept 由 gpt-6-sol → gpt-6.1-sol，档位不变。
- 依据 cookie 09-30 拍板；GPT-6.1 Sol 09-29 发布，需 Codex CLI ≥ 0.159.2。

## 1.5.16 — 2026-09-29

- Claude `implement` 由 claude-opus-5-5 / medium → claude-sonnet-5-5 / medium。
- Claude `mechanical` 由 sonnet / low → claude-sonnet-5-5 / low。
- Claude `accept` 由 claude-opus-5-5 / high → claude-sonnet-5-5 / high。
- Claude `review` 由 claude-fable-5-1 / high → claude-opus-5-5 / xhigh。
- 依据 cookie 2026-09-29 拍板；Sonnet 5.5 已发布，API 价格与 Sonnet 5 相同。

## 1.5.15 — 2026-09-28

- 收敛文档写明 Monitor 单次 30 分钟、Bash 后台 10 分钟上限，以及 Monitor 到期先查 `status` 再重挂的操作。
- `wait` 在目标转入终态时打印一次专用行，按 rc 区分正常完成与异常结束；收尾状态分三组并汇总数量。
- 非 git 的 `here` 票执行 `cleanup --force` 时释放常驻执行体并删除账本，不触发 git 清理。

## 1.5.14 — 2026-09-25

- Claude `implement` 由 sonnet / high → claude-opus-5-5 / medium。
- Claude `review` 由 claude-opus-5-5 / xhigh → claude-fable-5-1 / high。
- Claude `accept` 由 sonnet / xhigh → claude-opus-5-5 / high。
- 依据 cookie 2026-09-25 拍板；Fable 5.1 API 价格为 Opus 5.5 的 2.5 倍，`review` 只看 diff、用量较小，可以承担。

## 1.5.13 — 2026-09-24

- Codex `implement` 由 gpt-5.6-sol / medium → gpt-6-sol / medium。
- Codex `review` 由 gpt-6-astra / medium → gpt-6-astra / high。
- Codex `mechanical` 由 gpt-5.6-terra / medium → gpt-6-sol / low。
- Codex `research` 由 gpt-5.6-sol / high → gpt-6-astra / medium。
- Codex `accept` 由 gpt-5.6-sol / high → gpt-6-sol / high。
- Claude `review` 由 opus / xhigh → claude-opus-5-5 / xhigh。
- Claude `research` 由 opus / high → claude-opus-5-5 / high。
- 依据 2026-09-24 调研：gpt-6-sol 相比 gpt-5.6-sol 的 API 与 Codex credits 均为半价，AA Index 48 对 47；cookie 拍板 `review` 升 high、`research` 用 gpt-6-astra / medium。

## 1.5.12 — 2026-09-20

- 明确模型与推理档位的使用顺序：派发优先沿用 Foreman 已配置值，不因角色推荐表主动覆盖；推荐表只用于首次配置或用户要求重新选型，用户对本次派发的明确指定优先。
- Codex `research` 默认档位由 gpt-6-astra / medium 恢复为 gpt-5.6-sol / high，降低调研的旗舰模型消耗；Claude `research` 档位及其他角色不变。

## 1.5.11 — 2026-09-20

- review 机器人反馈到达默认 1～2 轮上限后交用户拍板，不自行进入第 3 轮；用户明确开启第 3 轮时保持最大克制，只处理严重影响功能口径、触发概率高、严重影响用户体验的缺陷，其余回复并 resolve，不改代码、不顺带重构。
- Codex `research` 默认档位由 gpt-5.6-sol / high 改为 gpt-6-astra / medium；Claude `research` 档位及其他角色不变。

## 1.5.10 — 2026-09-19

- 收窄 Foreman 技能触发条件：明确要求 Foreman 外派或管理已有 Foreman 票、线程时使用，普通调研、排查和代码审查不再自动触发。
- 将 `SKILL.md` 从 326 行精简为 21 行的按需文档入口；通用分工、通道选择、角色档位、任务书、审核、验收与收尾指导移至 `references/orchestration-guide.md`。
- 将初始化、权限边界、对象模型、派发、线程生命周期、命令速查与执行器限制移至 `references/foreman-operations.md`；仅使用宿主子 agent 或查编排指导时无需加载外派操作手册或初始化 Foreman。
- 更新任务书模板中的指导引用。保留既有指导策略及全部 9 个 Bash 命令块，本次不改执行器脚本。

## 1.5.9 — 2026-09-17

- `cfg` / `cfg_opt` 在没有项目配置文件时回落全局配置，再回落调用方默认值。
- `doctor` 握手只读全局层，不再依赖 git 仓库或项目配置（修 #31）。
- app-server 握手失败时追加 stderr 尾部，便于区分登录、额度、参数和进程崩溃。

## 1.5.8 — 2026-09-15

- 每轮「本轮位置」补充实际时限；Claude 轮同时写明工具调用轮数与美元预算。
- 五份角色文件改为引擎无关的沙箱、MCP 与提问措辞，并明确 turn 结束前缺交付报告即失败。
- Claude 引擎事实补齐一轮一进程、禁止后台等待与改写依赖、IDE 目录不可写及环境失败如实阻塞的边界。
- Codex / Claude 桥按角色或收尾契约传入的报告标记校验最后消息；正常结束但缺标记时返回 rc 6、subtype `no_report`，且不触发自动 check。
- `review` 角色 Codex 档位由 gpt-6-astra / high 降为 gpt-6-astra / medium（cookie 09-15）；Claude 档位不变。

## 1.5.7 — 2026-09-15

- 任务书改为四条戒律：固定拼接层已有的内容不再在任务书、复审关注点或收尾任务书中赘述。
- 复审需求口径强调越全越好，并说明复审者自动有角色文件、上一轮任务书、交付报告和完整 diff；不会自动有批次背景、会话里的用户口径与拍板、相关 issue / 文档。
- 复审者新增「与原口径的对齐风险」一节（看什么第 5 条 + 输出格式）：不判需求，只列确实对不齐的风险交编排者核，要求客观、不夸大。

## 1.5.6 — 2026-09-15

- `research` 角色的 codex 档位由 gpt-6-astra / high 降为 gpt-5.6-sol / high（cookie 09-15：调研用旗舰太奢侈，与实现者同级即可）；claude 档位不变。

## 1.5.5 — 2026-09-14

- claude 引擎五个角色默认档位调整（cookie 09-14）：`review` fable/high → opus/xhigh，`research` sonnet/xhigh → opus/high，`implement` sonnet/medium → sonnet/high，`accept` sonnet/high → sonnet/xhigh，`mechanical` 不变（sonnet/low）。依据两天四张真实票的表现：implement 用 sonnet/medium 修脚本两轮没到根因；review 用 fable/high 意见全部成立但贵。

## 1.5.4 — 2026-09-14

- 分工第二级回到最初版本（cookie 09-14，参照 foreman 之前工作区规则「开工前先对齐模式」）：派 spawn 还是 foreman 开工前由用户定，会话开头、派出第一项执行工作之前必须让用户二选一，不再预设「优先外派 foreman」；「各自擅长」表只作用户定通道的参考、不是路由判据；核心口径、第一次用、互斥、阶段 1 调研票、阶段 4 验收派谁的散见说法同步对齐。

## 1.5.3 — 2026-09-13

- 修 #25：codex 桥写第一条 initialize 时子进程已经退出的话，stdin 拿到的 EPIPE 会作为未捕获异常把执行体打挂——前台 run 落不下 rc、常驻执行体也不给排队轮次判失败，shell 侧只能按「没跑起来」补 rc 3；改成把写失败转成带 `engine_exit` 标记的协议错误，和 stdout 读到 EOF 走同一条「只看子进程 stderr 尾部」的不可用分类（先等进程真正退出，再在 1s 判定窗口里轮询重读，免得读得比子进程写得早），起不来的 codex 在前台 run、常驻执行体、review、research / accept 各条派发路径上都稳定判 rc 4。新增三条回放用例：`immediate_exit_before_first_write_is_engine_down` 钉住前台 run 的 EPIPE 路径、`holder_boot_failure_marks_queued_runs_engine_down` 钉住常驻执行体把 boot 失败落成排队轮次的 rc 4、`immediate_exit_slow_stderr_still_classifies_unavailable` 钉住 stderr 迟到时仍按判定窗口轮询重读（孙进程的 stdout 重定向到 /dev/null，桥读到 EOF 时 stderr 还是空的，只读一次必然误判 rc 3）。
- 修 #27：claude 桥在坏 JSON 触发 protocol_error 之后，把子进程 stdout 显式排空到 EOF 再落 `.jsonl`（带硬超时 `STDOUT_DRAIN_TIMEOUT`，防子进程真挂住不退出）；同时把 `claude_replay.py --selftest` 的每个用例都套进独立的 `case()` 上下文，单个用例断言失败只标那一条 FAIL，不再让整个进程崩溃、拖累其余二十多条「Claude 回放」用例一起显示 FAIL。也修了假 claude 夹具里 `bad_json` 场景的信号竞态（先装 SIGTERM 忽略再吐坏行）。

## 1.5.2 — 2026-09-13

- 通道收为两条：删掉「外部会话转发」通道的章节、表格行与散见说法，只留外派 foreman 与宿主 spawn 子 agent；用户点名「外包」不再是一条通道。来源：cookie 09-13「只留 spawn 和外派两种，不然口径容易混淆」。

## 1.5.1 — 2026-09-13

- 文档口径：SKILL 描述与开头把 skill 定为「一份分工指导 + 一套外派框架」。分工指导（统筹 / 执行怎么切、三条通道怎么选、任务书与验收纪律）任何编排会话都适用，走 spawn 或外部会话时同样按它；外派框架只在要把活外派给 spawn 之外的 Agent 时才启用，也只在那时才需要初始化，未初始化只是 foreman 通道暂不可用、通道退到 spawn。来源：Codex 侧会话把「脚本没初始化」当成「整份 skill 不用」而绕开分工指导，cookie 09-13 拍板补上。
- claude 引擎标注 beta：只跑过一张真实票；沙箱内跑 `pnpm` 脚本会损坏 `node_modules`（issue #26 待修），修好前只派不跑包管理器脚本的活。
- spawn 通道说明补上 Codex 宿主的子 agent，不再只写 Claude Code 的 `Agent` 工具。
- 验收口径收紧（cookie 09-13）：真实浏览器 / 真机验收默认不做，只有用户明确要求、破坏性重构、大型功能开发、较大的产品口径调整四种情况才上；返工增量 Preview 冒烟与批次合测是否上浏览器随之按这四种情况判；低风险 PR 靠逐行审加测试 / CI。

## 1.5.0 — 2026-09-12

- C1：新增 Claude Code CLI 一轮一进程桥、session resume、原生 `auto` + 权限 MCP、独立并发池、严格 full-access 双层授权与 Codex 分发快照门。
- C2：新增 Claude stream-json 事件解析、report / progress / listing 集成、权限拒绝与目录外改动探针，并保留旧 Codex / pi 黄金输出。
- C3：新增 Claude 只读工具级复审、下一轮 steer 队列、零 token doctor 自检、`review_readonly=tools_only` 横幅与完整配置 / CLI 文档。
- 允许例外：`listing` 为新引擎增加 `l = claude` 图例而变更表头 / 列宽；report、event rows 与 progress 的旧引擎输出仍逐字节不变。
- 凭证落盘：用户 MCP 配置只写入 0600 的本轮临时 `mcp.json`，成功、失败或中断都在统一收尾删除；持久 `claude.json` 只留 server 名字。

## 1.4.1 — 2026-09-12

- 收口阶段新增「返工复测按改动性质分两档」：用户可见的返工项在报可合前补一次增量 Preview 冒烟（只点被改路径，可攒到最后一轮），纯 API / 内部行为返工靠单测 + CI。来源：#1808 返工四轮均未回浏览器、用户可见修复只有单测钉住，cookie 拍板补上这层。

## 1.4.0 — 2026-09-12

- 退役 `codex-exec` 引擎，删除脚本执行入口、旧事件摘要和配置 / 帮助枚举；旧线程改用 codex 新线程继续，旧 `codex exec` 事件日志不再解析。
- 把仍适用于 app-server 的 common gitdir、网络、只读缓存噪音、二进制宿主与会话 home 经验合并到 app-server 文档，删除独立 CLI 文档。
- 纠正文档中旧执行器对比、CODEX_HOME 固定隔离、项目根不可写和已删除规则文件配置等与当前实现冲突的说明。
- doctor 增加 ripgrep 检测与安装建议，减少执行者因搜索工具缺失浪费的轮次。

## 1.3.2 — 2026-09-12

- issue #22：新增隔离 CODEX_HOME / 插件环境的可编排 app-server stdio 回放夹具，固定协议基线并纳入 selftest。
- issue #20：app-server 响应按请求 id 与 deadline 分发到独立槽，嵌套等待、超时、EOF、重复和迟到响应均有界收尾；仅在 stdout EOF 时读取 stderr 末尾 8 KB 辅助判定执行器不可用。
- issue #21：实时桥与摘要共用根 thread/turn 身份判定，启动前通知缓冲回放，协作子线程跨轮跟踪，token 按根/子分列并计合计。
- issue #18：写码轮 rc=0 后自动 detached 跑 check；worker 不继承运行锁，派发失败会撤回未领取请求并写取消终态，Holder 跨重启等待且 release 可打断，状态判定由桥、shell 与 list 统一，支持单轮 `--no-check`。

## 1.3.1 — 2026-09-12

- issue #14：run 到时仍按原语义硬中断并记 rc=143；report 自动从事件流与 worktree 合成 commit、未提交文件、末尾事件及被打断命令，不主动向 turn 注入 prompt。
- issue #15：收尾执行者 push 并回复 / resolve 本轮线程后立即交报告；CI 与下一轮 review 改由编排者在宿主后台等待，红了或有新 finding 再派下一轮。
- issue #16：list 直接从新版 `prs` 账本取默认（或唯一）PR 的分支 / 基线，缺失统一显示 `—`；引擎列保持每字符代表一轮并补清晰图例。
- issue #17：wait 支持有变化才按 `--progress` 周期输出单行进展，长时间无事件 / 长命令各单次提示，rc=2 超时附事件尾；tail 也会列出 started 的命令 / 工具事件；文档按 Monitor、后台一次性 Bash、前台三种跑法说明 timeout。

## 1.3.0 — 2026-09-12

- issue #1-1：多 PR 默认用 `<角色>@<pr>` 线程并行，已有角色线程稳定复用。
- issue #1-2：`release` 先取消排队轮，TERM 宽限后 KILL；RUNNING 以执行体存活为准。
- issue #1-3：`cleanup --discard-unpushed` 直接强制删分支；普通 cleanup 识别已合入 base 的分支。
- issue #1-4：`report` 支持指定 run / review 轮次与 `--pr`，在跑时提示上一轮交付。
- issue #1-5：`wait <id...>` 等给定票的全部线程并逐线程打印状态。
- issue #1-6：越界探针忽略系统临时目录。
- issue #1-7：文档补充实现轮工作树外交付物的 `--writable`。
- issue #1-8：RUNNING 主用时从 request 派发起算，QUEUED 交接不归零。
- issue #1-noise-a：探针 stderr 不直通，报告过滤 skill descriptions 良性告警。
- issue #1-noise-b：`review` 命令表补齐 `--title`。
- issue #1-noise-c：派发位置块按环境标注 `rg` 可用性。
- issue #2-1：无 id 的 `wait` 遇 WAITING 先打问题摘要再打全表；指定 id 不受无关票影响。
- issue #2-2：沿用 issue #1-8 的派发起算用时口径。
- issue #2-3：只看不改以 porcelain 前后对比判定，fileChange 排除 writable roots 后只列事实。
- issue #2-4：`--closeout` 默认续目标 PR 最近的 implement / mechanical 实现线程。
- issue #2-5：升级前执行体的 steer 提示保持过渡期行为，未新增兼容层。
- issue #2-6：沿用 issue #1-noise-c 的 `rg` 环境事实。
- issue #2-7：命令失败按完整命令 + cwd 去重，末次成功不再列为最终失败。
- issue #2-8：accept 把 PR 触碰面外的失败统一归为范围外观察。
- issue #2-9：收尾等 CI 改为最多 5 分钟的轮询 + sleep，不用前台 `--watch`。
- issue #2-10：未增加 ci-baseline 命令。
- issue #2-11：沿用既有的 wait 后台运行指引。

## 1.2.3 — 2026-09-11

- 档位调整（cookie 09-12）：描述定为 research / review 用旗舰，implement / accept 用旗舰或次旗舰（accept 比 implement 高一档）。今天的对应：`implement` = gpt-5.6-sol / medium，`accept` = gpt-5.6-sol / high（多是浏览器脏活，gpt-6 太奢侈），review / research 仍 gpt-6-astra / high，mechanical 仍 gpt-5.6-terra / medium。配置模板同步。
- **先发消息，再改引导**（cookie 09-11 晚口径）：编排者追加内容默认 `run`，turn 在跑就安全排队，结束了就起下一轮。排队输出明确指出当前 run 和新 run，并给出 `foreman steer <id> --from-queue N --thread <名>`；要立刻纠偏才转换。直接 `steer <id> [--thread <名>] "文本"` / `--file <f>` 也保留。
- 引导走 `turn/steer`，以提交时的活动 turn 为前置条件；处理中 turn 已结束或 ID 不匹配就建齐新轮次（标题「引导转排队」），记 `steer_requeued`，不丢消息、不误投下一轮。已被拿起的 queue 轮次不再撤回。成功 / 失败回执最多等待 30 秒，失败保留消息。
- `--from-queue` 清理原轮次全部账本及线程 runs；`prompt_source` 保存原任务书绝对路径，旧请求回退到去掉位置块的 prompt 正文。轮次定位扫描现存最大编号，允许撤回产生空号；队列取出、撤回和分配在短文件锁内完成。report 增加引导列表（时间、fromRun、前 120 字）和转排队记录。
- **Default 模式提问由执行体开启**：先探测并缓存 `codex features list`；功能位存在时 app-server 进程默认覆盖 `features.default_mode_request_user_input=true` 和 `suppress_unstable_features_warning=true`，不改用户级配置；功能位缺失或探测失败不传该位，仅记 `feature_missing`，doctor 展示名称、阶段、生效值与是否携带；项目 `codex.request_user_input=false` 可关闭。编排者 probe-ask run #2 已验证 request_user_input → WAITING → answer → 复述回答全链路，44 秒完成。五份角色样例与 SKILL 恢复工具提问：只有红线和真正定不了的口径才问，其它合理完成后列「需要澄清」。
- 脚本以同一行 `main "$@"; exit $?` 收尾，避免运行中改文件后 bash 从旧偏移继续解析，污染 wait 返回码。

## 1.2.2 — 2026-09-11

- 调研配方加一句：有背景 issue 就 `bootstrap --gh-issue` 挂上，线程名 `{ids}` 才带号（cookie 09-11 在桌面端看到三条只有词没有号的调研线程）。调研不必先建 issue，这点不变。
- 用法文案里的 `<issue-id>` 全改成 `<票 id>`（cookie 09-11 看到调研票的线程名没有 issue 号，追问「框架是不是定死了有 issue」）：1.1 起票的 id 是任意标识符、issue 可选，但脚本用词没跟着改；目录名 `issues/` 与 meta 键 `gh_issue` 不动，改了现有票就认不出来。
- `wait` 遇到执行者提问（WAITING）立即打出问题并以 rc=3 返回（cookie 09-11 同意）：后台挂一个 `wait` 就同时覆盖「做完了」和「它在问你」两种叫醒，不用再另写轮询 status 的循环。selftest 加两项。
- `question_timeout` 默认 600 → 1800（cookie 09-11「不要卡太紧」）：执行者用 `request_user_input` 提问时等编排者 30 分钟再兜底。
- 验收任务书改名 `accept-brief-<id>.md`：原来叫 `accept-<id>.md`，与交付物 `ACCEPT-<PR>.md` 只差大小写，macOS 默认文件系统不区分大小写，验收者一落盘就把任务书覆盖了（#1606 实测）。
- `vercel` 探针收窄到写操作子命令与 `env`，`inspect` / `list` / `logs` 这类只读查询不再误报。
- `foreman.sh` 的命令派发段包进 `main()`：bash 逐段读脚本，`wait` 跑到一半时脚本被改会读到错位内容报 unexpected EOF；包进函数后整段先解析完再执行。
- SKILL.md 阶段 3 补一句：调研 / 验收线程最容易提问，派出后要盯 WAITING，别把 `wait` 丢后台就走（问题超时兜底等于白跑一轮）。
- 修 `wait` 竞态：只把 RUNNING / WAITING 当在跑，`run --detach` 刚把轮次放进常驻执行体的线程队列（QUEUED，几秒的交接窗口；与并发上限无关）时立刻 `wait` 会误报「没有正在运行的会话」直接返回（#1606 验收线程派发后实测）。现在 QUEUED 也算在跑；selftest 加一项。

## 1.2.1 — 2026-09-11

- **发布到 github.com/fatoncn/skills，仓库为真源**（cookie 09-11）：skill 以 `foreman/` 子目录放在个人公开仓库里，本机 `~/.claude/skills/foreman` 是指向克隆的符号链接；此前的本地仓库连历史归档到 `~/.foreman/archive/`，不再维护。
- **常规对外动作不再「先跟用户确认」**（cookie 09-11「对外动作并不是都需要我拍板，每个任务都要执行、没有破坏性的完全你自己拍板」）：首次 push、建 draft PR、建 issue 由编排者直接做；仍要人按的只有项目规则点名的合并由人、生产 / 动钱 / 部署平台写操作、改写共享历史、删远端分支。SKILL.md 阶段 2 / 阶段 5 / 命令速查与 `pr` 的提示语一起改；`--yes` 语义不变（不带只打印预览）。反例：#1606 验收通过后编排者停下来问「要不要 push」，多耗一个来回。

## 1.2.0 — 2026-09-11（晚，核心口径收口）

- **核心口径改写（cookie 09-11 晚）：编排层统筹，执行层干活。** 编排层只做需求分析、规划、推进、审核（增量代码逐行）；用户确认通道后，所有能独立切分的执行工作都交给执行层（排查、调研、实现、复审、验收冒烟、收尾）；拿 bug 举例：排查交给执行，下判断交给编排；留给自己的只有三类（要本会话独有的上下文 / MCP、要来回确认口径、一两步的小事）；已有口径能覆盖的小风险决定直接拍板并注明按的哪条，拿不准的问用户。取代 1.1.0 的「按工作量判」。
- **改掉四处自相矛盾**（编排者自己没照文档做，追根是文档打架）：① 开头前提「验收必须机械可判定，写不出的不派、自己做」把调研排除在外，改为两类票各有完成定义（实现票 = 退出码；调研票 = 交付物清单）；② 阶段 1「什么能派」只承认实现类任务，改为「先核事实：够量就派调研线程」；③ 阶段 1 规则 8 / 9 把「看 origin/<base>」「读在途 PR 的 diff」写成编排者亲自做的步骤，改为「核现状的人（多半是调研线程）」；④ 对象模型里只有实现票的形状，票的定义加上调研票（同样 bootstrap、检出只读、线程走 research 角色、交付物写到 --writable 目录、不开 PR）。判断的触发点改为「每一段活」而不是整个任务判一次。适合 / 不适合派出去的清单从旧版工作区 AGENTS.md 收回。
- **第四个参考角色 `research`**（只读调研；档位与实现者同级 + high 及以上，cookie 09-11）：`assets/roles/research.md` 契约 = 代码只读、交付物只写交付目录、排查归它判断归编排者、每条事实带出处、判断题给候选项不替编排者选；`setup` 一并拷、配置模板一并生成；三个必需角色不变，research 建议保留。不加新票种、不加新参数：调研线程 = `bootstrap --no-install` + `run --role research --writable <交付目录>`。
- **权限下限：review 之外的角色一律 workspace-write + 替我审批**（cookie 09-11：research 要 MCP、凭证库 + Keychain、写脚本、连库；验收要操作浏览器 / computer-use）。review 保持 read-only（它只看 diff，不需要环境）。角色文件写明能用的都能用、凭证内联取用；探针对 review / accept 挂「改了文件即阻塞」（`review-N.role` 落盘）。
- **review 定位改为对抗性视角**（cookie 09-11：子 agent 没有完整上下文，判不了需求做对没有）：只看 diff，挑破坏项目约定 / 仓库约定 / 最佳实践的地方，给意见 + 依据，采不采纳编排者逐条拍板；它最需要的上下文是编排者写的需求口径（前因后果、做到什么程度、有意不做的），`REVIEW-<id>.md` 模板首段改为需求口径；输出从 BLOCK / CONCERNS / LGTM 判决改为按严重度排的意见列表 + 一行总体印象 + 口径之外的观察；需求符合度由编排者自己审。
- **第五个参考角色 `accept`（验收）**：把产品真跑起来对清单看（浏览器 / 预览 / 查库），证据落交付目录，发现问题只报不修，逐项通过 / 不通过 / 未能验证；档位与实现者同级 + low～medium；走法 `run --role accept --writable <证据目录>`（位置是那张 PR 的 worktree，实现者已停手）；模板 `accept-<id>.md`；`ACCEPT-<PR>.md` 由它填好、编排者核过再给用户。
- **交叉复审按风险档跑**（cookie 09-11）：低风险跳过（编排者逐行审 + accept 冒烟够了），中高必跑；复审输出多一张「要求 → diff 位置」对照表，是给编排者逐行审的索引，不是判决。
- **同一 PR 同时只准一条线程在跑，脚本强制**（cookie 09-11「更多是框架层约束」）：`run` / `review` 前查同一 PR 上其它线程的轮次，RUNNING / QUEUED / WAITING 即拒绝（同一线程自己排队不在此限）；`review-N.pr` 随之落盘。selftest 加两项。
- accept 档位定为与实现者同级 + medium（比实现者高一档，假「通过」最贵）；research 交付物要求每个锚点附最小代码摘录，编排者不用再打开文件。
- 「本轮位置」块瘦成纯事实（cookie 09-11：和角色文件重复）：只写 cwd / 工作目录 / 分支 / 基线 / 交付目录，规矩只在角色文件说一遍；去掉与角色文件打架的「沙箱可写范围以这个目录及其 git 目录为准」（项目整体可写才是事实）。
- 探针补一道 git 事实：事件流里的 fileChange 只有 apply_patch 才有，执行者用 heredoc / 脚本写文件时 `files=0`（#1606 首轮实测：32 个文件改动、探针计数 0）。review / accept / research 起跑前记一份 worktree 的 `git status --porcelain`，`report` 时不一样就标「只看不改的角色改动了 worktree」并阻塞。
- 探针：`report` 把 `run --writable` 放开的目录当作内部（从 `run-N.request.json` 的 writable_roots 读），调研线程的交付物不再被标成「工作目录之外的改动」；改到检出里的照样标。selftest 加两项。
- 模板：`references/issue-pr-flow.md` 加 `research-<id>.md`（问事实不问方案）；阶段 4 加「调研票的验收」；命令速查 / usage 补 `--writable`、调研走法；usage 里过期的硬规矩 1 措辞（「派活前要 cd 进去」「目录必须等于编排者所在检出」）改为线程 cwd = 项目根。描述加「排查一下」「调研一下」触发词。工作区 AGENTS.md 分工节按同一口径重写。

## 1.1.2 — 2026-09-11（晚，18:5x～19:1x：线程 cwd = 项目根、票下多 PR、线程加锁；在 1.1.1 之后）

- **分工改成两级决定**（cookie 09-11 晚）：亲自做还是派出去由编排者按情况判——执行者读同一份项目规则、走同一条审批链，同样可信，差别只在模型弱一档、上下文窄一些；必须亲自的只有要会话上下文 / MCP、要来回确认、小改强依赖上下文三类，派不派主要看工作量值不值得付固定成本，查生产 / 动数据同样按量判（任务书写死边界 + 逐条核产出），「高危一律亲自」不作硬约束；阶段 1「不能派」改为「先拍板再派」+「视情况派」；验收行改为不派回同一执行者、派谁由用户定；描述改「三条通道各自擅长什么、由谁定」；派 spawn 还是 foreman 由用户定，两条通道地位相同，编排者不按判据自动路由，只提建议；判据表改为「各自擅长」参考表。工作区 AGENTS.md 同步。
- **线程加锁（cookie 09-11 晚「foreman 管理的线程要由编排脚本加锁，解锁由编排者明确结束工作再做」）**：codex 线程改由常驻执行体（`serve` 模式）占着写锁，每轮往队列丢请求；`release <id>` / `cleanup` 释放，`codex.hold_idle_minutes` 空闲自动释放；`status` 列 HOLD 与 QUEUED；`--new-thread` 先放掉旧的。「本轮位置」随之从开发者指令挪到 prompt 顶部。
- `--new-thread` 取消（cookie 09-11：同名线程不该被顶掉）：重开 = `release` 旧的 + `--thread <新名>` 另起，账本只增不改。
- `selftest` 零 token 自测（隔离目录 + 假 codex + 本地 bare 远端）；skill 目录纳入 git。另一会话 1.1.1 的五处修正全部保留。
- **硬规矩 1 纠偏（cookie 09-11 晚）**：线程 cwd 永远 = 编排者的项目根（`thread/start` cwd=PROJECT_ROOT），不再是 worktree、编排者不用 cd；桌面端按 cwd 与项目 rootPaths 精确相等归类，新线程自动落到项目下（已跑的线程 cwd 不可改，留在 Tasks）。**票下可挂多个 PR**（`meta.prs.<名>` = worktree / 分支 / 基线；`bootstrap --pr`、`run/review/check/diff/pr/cleanup --pr`，只有一个时省略；`here` 登记为 PR「here」；旧格式按 default 读）。每轮开发者指令顶部生成「本轮位置」（cwd、工作目录、分支、基线）。`rules.executor_rules_file` 删除：cwd = 项目根后 codex 自己读项目根 AGENTS.md（instructionSources 实测）。摘要器新增「工作目录之外的改动」探针（`work_dir` → `_fleet thread.workDir`），doctor 探针改在项目根跑、验「$HOME 不可写」。角色文件位置段同步（样例 + 本机）。撤销临时加过的桌面项目 root。
- 通道判据放宽（cookie 09-11「替我审批就是可以提权，查库 / 绕出沙盒也可以派 foreman」）：本机凭证、CLI、网络不再是改走 spawn 的理由，只读调研按开销选，spawn 只在「要接着编排者会话上下文 / 会话 MCP / 要来回确认」时必选；硬规矩 2 连带纪律改为「确需出沙箱就在任务书点名动作，不需要的一个字别写」；边界一节加凭证内联取用。工作区 AGENTS.md 同步。

## 1.1.1 — 2026-09-11（首张真票 #1626 实跑修正）

- **修复：`review` 起不来**。`foreman.sh` 复审分支 `write_request` 的参数列表里有一行多余的 `\ \` 续行、下一行又缺 `\`，导致 `"out_jsonl=…"` 起被当成独立命令执行（`line 1075: out_jsonl=…: No such file or directory`），复审线程根本没启动；顺手删掉同一列表里重复的空 `"meta_path="`（它会把前一行写的 `meta_path` 覆盖成空，复审线程的引用就记不进 meta.json）。1.1.0 的 review 路径在真仓库上从没跑通过，scratch 仓库闭环测的是改这段之前的版本。
- 复审（ephemeral）线程不再调 `thread/name/set`：app-server 对 ephemeral 线程回 -32600「不支持 metadata 更新」，1.1.0 每次复审都留一条「线程命名失败（不影响执行）」；桌面端本来也看不到 ephemeral 线程，命名没有意义。
- 参考文档记下 shared home 的一个实测坑：桌面端打开了 foreman 线程时 `thread/resume` 被拒（active writer），run rc=3；处置是 `--new-thread` 补上下文或 isolated home。SKILL.md「第一次用」的 shared / isolated 说明加上这一句代价。
- **修复：`foreman pr --yes` 推完分支就中止**。`gh pr create` 没带 `--head`，在包装脚本注入 token 的环境下 gh 认不出刚 `push -u` 的上游，报「you must first push the current branch to a remote, or use the --head flag」；现在显式传 `--head <票的分支>`。
- 任务书模板「工作纪律」加一条示例：验证日志写到工作树之外 —— 首张真票的执行者把日志写进了仓库目录 `data/<id>/`（未跟踪），收尾时容易被 `git add -A` 扫进去。

## 1.1.0 — 2026-09-11（下午～傍晚，1.1.1 之前）

- 线程命名模板归使用者（cookie 09-11）：本机 config.toml `codex.thread_name`，skill 只约束须含 `{ids}` 与 `{title}`，缺一拒绝；中性默认 `foreman {ids}: {title}`，本机设为 `【Foreman】{ids}：{title}`。
- 三个守卫：项目 foreman.toml 语法错误直接拦（以前 cfg 静默回落默认值）；`review` 先验 `origin/<base>` 在本地存在（以前是 git fatal）；前台 `run` 把执行体退出码透传（以前恒 0）。doctor 去掉 closeout 角色残留。
- 并发上限支持项目覆盖（cookie 09-11「当前项目允许 10 并发」）：项目 foreman.toml `[engines] concurrency` > 本机 config.toml 默认；计数仍是本机所有项目合计。
- 再收三个「读了但没决策」的键（cookie 09-11「不光读取，确实都有用」）：`codex.sandbox`（实现只能 workspace-write、复审固定 read-only，是常量不是开关，改为写死）；`engines.review_default`（与 roles.review.engine + engines.default 重复）；`codex.service_tier`（pi-fleet 环境变量的透传，app-server 下从未验证；shared 模式本就继承桌面端配置）。
- 配置层按「脚本读什么」收（cookie 09-11）：删 `project.rules_file`、`github.pr_base` / `batch_branch` / `close_issue_manually` / `issue_first_line`、`engines.pi_enabled`、全局 `[claude]` 段——都是 1.0.0 按文档口径造的开关，脚本从不读；生成器、样例、字段说明、SKILL.md 引用、doctor 的 claude 行一起删。`project.root` 改成真守卫：项目目录名撞车时 require_project 拒绝串用。
- SKILL.md 精简 312→277 行（cookie 09-11）：项目 / 仓库 / 项目规则只在对象模型定义一次；角色表、复审新线程、收尾续线程、并发上限、单执行者各只说一处；配置字段表整块移到 references/project-config.md；「审核逐文件读完」并入阶段 4；边界一节删掉与判据表、codex home 重复的两条。修正两处不自洽：`--new-thread` 语义（同名线程重开、角色引擎不变）；「永远不要把执行者指向主仓库」与 `here` 冲突，改为「主检出只在用户点名 here 时才是票目录」。
- `[rules]` 收成只剩 `executor_rules_file`（cookie 09-11：review 轮次、merge_by 是规则不是配置，且脚本从不读；`extra_rules_file` 与 `project.rules_file` 重复）。SKILL.md 阶段 5 改为「项目规则有规定按项目的，没有按默认」。
- 修复：`init` 尾行 `$PROJECT_TOML，` 未加花括号导致 unbound variable（全文件再扫一遍，已无同类写法）。
- SKILL.md：去掉项目专有词（治理 PR / promote / 规则激活迁移 / data/<批次>），改成「走项目自己的流程」；`foreman.toml` 措辞改为按项目生成、按仓库覆盖；安装说明去掉用户/日期专属口径；角色表只留「第一次用」一份，阶段 3 指回。
- 「分工模式」整节重写为**三条通道（foreman 派 codex / 宿主 spawn 子 agent / 外部会话转发）对同一项活互斥**：会话开头对齐默认通道，每项活按判据表选（进 PR 且机械可判 → foreman；只读调研 / 要宿主工具 → spawn；≤50 行强依赖上下文 → 自己做；验收永不派回 codex；额度告急改 spawn 不降沙箱）。spawn 通道的具体规则（次旗舰模型、同消息并发派、SendMessage 续同一 agent、不单独放宽权限）并入。来源：工作区 AGENTS.md「分工协作模式」+ cookie 09-11 晚的补充。
- **角色文件归使用者**：每个角色一份角色文件（契约），运行时读 `~/.foreman/roles/<名>.md`（或 `[roles.<名>].prompt`）。pi-fleet 的 implement / mechanical / review 作为 skill 的**参考角色**放 `assets/roles/`，`setup` 拷过去；**implement / review / mechanical 三个参考角色都必需**（cookie 09-11 晚），角色档位按**描述**定义、不绑死模型名（实现者 = 旗舰或次旗舰 + low～medium；复审 = 旗舰 + high；轻活 = 次旗舰 + low～medium、便宜但精准），模型名只作当日对应；再多的可选、使用者自定。缺必需角色或缺文件，`run` / `review` / `setup --confirm` 拒绝。
- **closeout 角色取消**（cookie 09-11 晚：实现者带着初始口径收尾更合理）：`run --closeout` 改为实现者续同一 `codex_thread`，把 `assets/CLOSEOUT.md`「收尾阶段契约」（放行对自己 PR 的 push / gh 写 + 本轮输出格式）放在那一轮 prompt 顶部；契约 skill 持有、只给实现角色；`codex_closeout_thread` 线程键与 `[roles.closeout]` 示例删除。
- **角色文件只写契约，干活纪律出注入文件**（cookie 09-11 晚：skill 管「如何分工」，「如何干活」由编排者写进 prompt）：ROLE / REVIEWER / CLOSEOUT 瘦身到位置、沙箱事实、分工边界（探针会查什么；与项目规则冲突以项目规则为准）、提问、输出格式。拿出来的内容进模板：任务书加可选「工作纪律」段、新增 `REVIEW-<id>.md` 复审关注点模板（`foreman review --prompt` 传入）、收尾任务书模板并入工作循环与轮次规则。
- 顶部新增「项目规则优先于本 skill」；`executor_rules_file` 明确只放仓库外规则（实测 codex 只注入仓库根到 cwd 链上的 AGENTS.md）。
- 阶段 1 加「在最新 base 上拆票」「追加范围前先看在途 PR 的 diff」；阶段 2 加写任务书三戒律（不自造数值约束 / UI 判据写成产品口径 / 写日期先 `date`）；阶段 4 加审核范围（第 N 轮只审增量、整文件删除按文件名核）。触发词加「处理 review 反馈」「报可合」。
- 工作区 AGENTS.md 的「分工协作模式」「review 反馈闭环」两节同日收成指向本 skill 的短段（cookie 拍板）。
- 收尾最佳实践加「没有 CI run 先查冲突」（阶段 5 + 收尾任务书模板；项目规则优先）。
- **去工作区烙印**（cookie 09-11：skill 只留分工机制与通用最佳实践）：分工判据里的工具名改成泛称、「报可合」不再默认预览 URL、模板里的项目特定例子（真实模型抽样、哪门课 / 哪个空间、vitest）改成泛例、示例配置改中性值。
- **对象模型定稿**（cookie 09-11 晚：skill 以仓库内的票为单位，票下挂线程，线程有角色、属于一个引擎；靠框架 + prompt 自洽而不是靠 prompt 约束）：线程建立时绑定角色与引擎，续线程自动取记录、显式不一致拒绝；SKILL.md 从对象模型讲起；`list` 显示票 → 线程。
- **票下若干线程、引擎无关的账本**（cookie 09-11：一份工作必须由一张票立起来，票下可以有若干线程，规划者才找得到之前的线程）：meta.threads.<名> = {engine, ref, role, kind, home, runs}；`run --thread <名>`，默认按角色命名，`--closeout` 续 implement，复审入账为 review-N；换引擎不能续同一条；新命令 `foreman threads <id>`；status 显示 `角色@线程`。继承自 pi-fleet 的「每票一条隐式线程」模型，改成显式多线程。
- **配置改按项目、兼容多仓库、非 git 也能派**（cookie 09-11：仓库配置要留但不能一个项目只有一个仓库；skill 也可能派跟仓库无关的活）：`~/.foreman/projects/<项目>/foreman.toml` 顶层 = 项目级默认，`[repos."<slug>"]` = 按仓库覆盖，origin / 远端默认分支 / 装依赖 / 验收命令运行时推导；`bootstrap --base / --copy-env` 可临时指定；worktree 落点支持 `{repo}` `{project}` `{name}` 占位符；不在 git 仓库里 `here` / `run` / `status` / `report` / `check` / `cleanup` 照用，bootstrap / diff / review / pr 明确拒绝。
- **init 瘦身**（cookie 09-11：过头了，每个项目结构不同）：只生成骨架（git 事实 + 中性默认 + lockfile / package.json 通用探测），删掉工作区特有的探测（gh 包装脚本、data/worktrees、需求首行契约、分支校验脚本、staging 偏好）；项目特有字段由编排者读项目规则填，`init` 打印清单。
- **术语改口径**（cookie 09-11）：项目 = Claude 工作目录（工作区根）、项目规则 = 根目录 AGENTS.md + 仓库内 AGENTS.md；skill 按仓库生成的配置改叫**仓库配置** `~/.foreman/repos/<owner--repo>/repo.toml`（原 projects/project.toml）；`executor_rules_file` 默认指向根目录 AGENTS.md 整份注入，不再另造规则文件。
- **线程命名**（cookie 09-11）：`run` / `review` 自动 `thread/name/set` 为 `【Foreman】<issue/PR 号，+ 连接>：<工作内容>`（`--title` > 任务书首标题 > 阶段默认）；探针实测 `thread/name/set {threadId,name}` 返回 `{}`、`thread/read` 回读、通知 `thread/name/updated`。
- **改名 foreman、只装 Claude**（cookie 09-11）：skill 真身 `~/.claude/skills/foreman`，数据目录 `~/.foreman`，环境变量前缀 `FOREMAN_`；不放 `~/.agents/skills`（Codex 扫该目录，桌面端会话曾因此直接用上）。
- **codex home 模式必须显式选**（cookie 09-11：不默认隔离也不默认共用）：`foreman setup --codex-home shared|isolated` 写入全局 `[codex] home`，不设则 doctor 只提示、run / review / setup --confirm 拒绝；shared 共用桌面端 `~/.codex`（脚本不再往里写 auth 软链和 config.toml）、isolated 独立 home；续线程按创建时的 home（meta.codex_home，或在两个 home 的 sessions/ 里找 rollout），切换模式不丢旧线程。
- **执行器不可用只告知用户**（cookie 09-11：404 这类宕机不排障）：执行体把 404 / 5xx / 连接失败 / 429 / 401 判成 `ENGINE_DOWN`（rc=4、`_fleet: engine_unavailable`），`status` / `wait` 标出、`report` 顶部横幅、`doctor` 握手失败同样提示；SKILL.md 写明只告知用户等其决定。
- 阶段 5 并入工作区 AGENTS.md 的「小修轻量收尾」与「批次合测只做集成态冒烟」两条。
- 修正：项目规则表里 `codex` 行的默认值写成了 `approval_policy=never`，与硬规矩 2 矛盾，改为 on-request + auto_review；命令速查补 `foreman here`。
- 真源口径（同日下午）：任务书首段写真源、每个 PR 注明实现真源；建 issue 降为建议。

## 1.0.0 — 2026-09-11

从 Derek 团队的 `pi-fleet`（2026-08-26 版）改造而来，面向「Claude Code 当编排者、codex 当执行器」的跨项目通用版。

继承（实测过，原样或近原样）：worktree 生命周期、detach / watchdog / 状态机、summarize 的探针与 pi / codex-exec 解析、review 三件输入与一次性副本、check / diff / cleanup / list、doctor 沙箱断言、ROLE / REVIEWER、codex-cli.md / pi-cli.md、阶段 0～5 方法论。

新增：
- 默认执行器换成 `codex app-server` 协议（`scripts/codex_appserver.py`）：线程级 developerInstructions、轮级 model / effort、审批策略、执行者向编排者提问（`foreman questions` / `answer`）、`turn/interrupt` 优雅中断。
- `codex exec` 路径保留为 `--engine codex-exec` 备用引擎。
- 全 skill 一份隔离 CODEX_HOME（`~/.foreman/codex-home`），不再每票一份。
- 仓库配置 `repo.toml`（`foreman init` 探测生成）：角色 → 模型 / 推理档默认表、基线、验收命令、gh 入口、汇总分支开关、review 轮次、合并归人。
- 收尾角色 `CLOSEOUT.md` + `run --role closeout`；`tail`、`pr`（打印命令，--yes 才执行）、`cleanup` 拒绝未推送提交。
- 把工作区 AGENTS.md 的协作纪律（任务书自包含、审核逐文件读完、PR 粒度按用户面、review 轮次按风险、报可合三件、合并归人、外部会话转发格式）通用化后并入 SKILL.md。
- 副线说明 `references/orchestrator-codex.md`（Codex 编排 / Claude 执行器，未实现）。

未实现 / 未验证：claude 执行器；app-server 首跑前的 8 条未验证项见 `references/codex-app-server.md`。

### 1.0.0 当日补充（2026-09-11 下午，用户两条硬规矩）
- 派活目录必须等于编排者当前所在的检出目录：`run` / `review` 前比对，不一致直接拒绝；新增 `foreman here <id>` 把当前检出登记为执行目录。
- 审批默认「替我审批」：`approval_policy=on-request` + `approvals_reviewer=auto_review`；`codex-exec` 加 `--approve-for-me`。沙箱只允许 workspace-write / read-only。
- 完全权限只留一个口子 `run --full-access "<用户原话>"`：无沙箱无审批，原话进 `run-N.full-access` / 事件流 / 摘要横幅 / `status !FULL`；执行体拒绝没有用户标记的 danger-full-access；复审无此口子。
- 修复：turn 级 sandboxPolicy 导致 git 写 gitdir EPERM（已不传）；`codex` 软链需同目录 `codex-code-mode-host`；`exec_call` 同行 local 引用；`$var` 后紧跟全角标点被吃成变量名。
- 角色收成两个（用户拍板）：implement = gpt-6-astra/low（实现+测试等一切写码活，收尾也用它）、review = gpt-6-astra/high；`--role` 改为 `--closeout` 开关只换提示词；去掉「复审必须换模型」警告。只保留两个角色。
- 角色分工跨项目：角色表挪到 `~/.foreman/config.toml`（`foreman setup` 生成 / 查看，`--confirm` 确认后才能派活；项目同名 `[roles.<名>]` 可覆盖）；名字自定，pi-fleet 的 mechanical / closeout 留作注释示例。本机并发上限 5 也在全局并强制。复审永远新线程，`--closeout` 走独立线程键。
