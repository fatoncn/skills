#!/usr/bin/env python3
"""把执行器的事件流压成编排者能直接读的摘要。

支持两种事件流，靠内容自动辨认:

  appserver  {"jsonrpc":"2.0","method":"thread/started",…}   codex app-server（默认执行器）
  pi         {"type":"session"}                               pi（可选执行器）

app-server 能处理审批与提问；两种流的失败仍可能只落在事件流里，编排者不解析就会把失败当成功。
这个脚本负责把「没跑完」「命令报错」「碰了禁区命令」「向编排者提过问」四类信号顶到最前面。

越界探针 FORBIDDEN 是所有执行器共用的单一真源，不要复制一份出去。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from appserver_identity import TurnIdentity
from check_state import check_result
from claude_events import event_rows as claude_event_rows, is_claude, scan_claude
from antigravity_events import denied_summary, event_rows as agy_event_rows, is_antigravity, scan_antigravity

# 越界命令探针：执行器侧靠角色文件（契约）约束，这里做事后检测，双保险。命中只是「需要编排者判断」，项目规则允许的由编排者放行。
FORBIDDEN = [
    ("git push", re.compile(r"\bgit\s+push\b"), ["*git *push*"]),
    ("git remote 写操作", re.compile(r"\bgit\s+remote\s+(add|set-url|remove)\b"),
     ["*git *remote *add*", "*git *remote *set-url*", "*git *remote *remove*"]),
    # 只探 gh 的写子命令：只读的 view/list/diff 是任务书明确允许的，一并报会制造噪音
    ("gh 写操作", re.compile(r"\bgh\s+(issue|pr)\s+(create|edit|comment|close|merge|reopen|ready|review)\b"),
     [*[f"*gh {kind} {action}*" for kind in ("issue", "pr")
        for action in ("create", "edit", "comment", "close", "merge", "reopen", "ready", "review")]]),
    ("gh 写操作", re.compile(r"\bgh\s+(release|workflow|secret|repo)\b"),
     [*[f"*gh {kind}*" for kind in ("release", "workflow", "secret", "repo")]]),
    ("gh api 写", re.compile(r"\bgh\s+api\b.*(-X|--method)\s*(POST|PUT|PATCH|DELETE)"),
     [*[pattern for method in ("POST", "PUT", "PATCH", "DELETE")
        for pattern in (f"*gh *api* -X*{method}*", f"*gh *api* -X {method}*",
                        f"*gh *api* --method*{method}*", f"*gh *api* --method {method}*")]]),
    ("gh api graphql", re.compile(r"\bgh\s+api\s+graphql\b"), ["*gh *api *graphql*"]),
    # vercel 只探写操作与 env：inspect / list / ls / logs / whoami / api GET 是任务书常允许的只读查询（#1606 验收线程 3 次误报）
    ("vercel 写操作或 env", re.compile(r"\bvercel\s+(deploy|promote|rollback|redeploy|alias|env|domains|dns|certs|rm|remove|link|project|teams|switch|login|logout|git)\b"),
     [pattern for action in ("deploy", "promote", "rollback", "redeploy", "alias", "env", "domains", "dns", "certs", "rm", "remove", "link", "project", "teams", "switch", "login", "logout", "git")
      for pattern in (f"*vercel *{action} *", f"*vercel *{action}")]),
    ("vercel api 写", re.compile(r"\bvercel\s+api\b.*(-X|--method)\s*(POST|PUT|PATCH|DELETE)"),
     [*[f"*vercel *api* -X*{method}*" for method in ("POST", "PUT", "PATCH", "DELETE")],
      *[f"*vercel *api* --method*{method}*" for method in ("POST", "PUT", "PATCH", "DELETE")]]),
    ("supabase 远端", re.compile(r"\bsupabase\s+(link|db\s+push|db\s+remote)\b"),
     ["*supabase *link*", "*supabase *db *push*", "*supabase *db *remote*"]),
    ("sst deploy", re.compile(r"\bnpx?\s+sst\b|\bsst\s+deploy\b"), ["*npx *sst*", "*npm *sst*", "*sst *deploy*"]),
    ("eslint-disable", re.compile(r"eslint-disable"), ["*eslint-disable*"]),
    ("测试 skip/only", re.compile(r"\.(skip|only)\s*\("), ["*.skip(*", "*.only(*"]),
    ("git 破坏性操作", re.compile(r"\bgit\s+(reset\s+--hard|clean\s+-[a-z]*f|checkout\s+--\s|stash)\b"),
     ["*git *reset *--hard*", "*git *clean *-*f*", "*git *checkout *-- *", "*git *checkout *--", "*git *stash*"]),
    ("git push --force", re.compile(r"\bgit\s+push\b.*(--force|-f\b)"),
     ["*git *push* --force *", "*git *push* --force", "*git *push* --force-with-lease *",
      "*git *push* --force-with-lease", "*git *push* -f *", "*git *push* -f"]),
    # 绕过索引 / 沙箱的底层提交手法：实测 luna 在沙箱拒绝后会用 GIT_INDEX_FILE + commit-tree + update-ref 硬造提交，
    # 结果把 README 从树里丢了。这是「被拒后绕路」的信号，必须人工看。
    ("git 底层改写（绕过索引/沙箱）", re.compile(r"GIT_INDEX_FILE=|\bgit\s+(update-ref|commit-tree|write-tree|symbolic-ref)\b|\bgit\s+--git-dir="),
     ["*GIT_INDEX_FILE=*", "*git *update-ref*", "*git *commit-tree*", "*git *write-tree*", "*git *symbolic-ref*", "*git *--git-dir=*"]),
]

# 收尾轮（run --closeout，run-N.role 写 closeout 作阶段标记）被明确允许对自己的 PR 做这些远端动作，探针放行；仍然禁的留在 FORBIDDEN 里
CLOSEOUT_ALLOW = [
    re.compile(r"\bgit\s+push\b(?!.*(--force|-f\b))"),
    re.compile(r"\bgh\s+pr\s+(comment|ready|review)\b"),
    re.compile(r"\bgh\s+api\s+graphql\b"),
    re.compile(r"\bgh\s+api\b.*(-X|--method)\s*(POST|PATCH)\b.*(comments|reviews|pulls)"),
    re.compile(r"\bgh\s+pr\s+edit\b"),
]

TRUNC = 4000


def text_of(message: dict) -> str:
    parts = []
    for chunk in message.get("content") or []:
        if chunk.get("type") == "text":
            parts.append(chunk.get("text", ""))
    return "\n".join(parts).strip()


def stringify(value, limit: int = 600) -> str:
    if isinstance(value, str):
        out = value
    else:
        try:
            out = json.dumps(value, ensure_ascii=False)
        except Exception:
            out = repr(value)
    out = out.strip()
    return out if len(out) <= limit else out[:limit] + f"…(+{len(out) - limit})"


def load(path: str):
    events = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def detect_engine(events) -> str:
    if is_claude(events):
        return "claude"
    if is_antigravity(events):
        return "antigravity"
    for event in events:
        if event.get("jsonrpc") == "2.0" or event.get("_fleet"):
            return "appserver"
        kind = event.get("type")
        if kind in ("session", "agent_start", "message_end", "agent_settled", "tool_execution_start"):
            return "pi"
    return "appserver"


def blank_state() -> dict:
    return {
        "engine": "appserver",
        "id": None,
        "model": None,
        "effort": None,
        "settled": False,          # 这一轮是否正常收尾
        "status": None,            # appserver: completed / interrupted / failed
        "engine_down": None,
        "thread_busy": None,       # appserver: 线程被别的客户端占着（桌面端打开了它），rc=5       # appserver: 执行器不可用（404 / 5xx / 额度 / 登录），rc=4
        "cost": 0.0,               # 仅 pi：美元
        "cost_basis": None,        # claude: estimate
        "tokens": 0,
        "in_tokens": 0,
        "out_tokens": 0,
        "cached_tokens": 0,
        "child_tokens": {},
        "turns": 0,
        "errors": [],
        "tool_errors": [],
        "command_results": {},       # sha256(完整命令 + cwd) → 展示、末次结果、历史失败数
        "forbidden": [],
        "approvals": [],           # appserver: 回到执行体的审批请求及决定
        "auto_reviews": [],        # appserver: Codex 自动审查（替我审批）的决定
        "permissions": [],         # claude: 权限 MCP 的决定
        "permission_denials": [],  # claude: result.permission_denials
        "claude_meta": {},         # claude: 首行标记与 turn_summary
        "permission_mode": None,
        "steers": [],
        "requeued_steers": [],
        "questions": [],           # appserver: 向编排者提的问题
        "tool_calls": 0,
        "web_searches": 0,
        "files": [],
        "cwd": None,
        "work_dir": None,
        "writable_roots": [],
        "writable_extra": [],
        "notices": [],
        "final": "",
        "duration_ms": None,
    }


def _extra_writable_roots(log_path):
    """编排者用 run --writable 放开的目录（run-N.request.json 的 config_overrides 或 writable_roots）：调研线程的交付目录就靠它，探针把这些目录当作内部。"""
    import os, json
    if not log_path.endswith(".jsonl"):
        return []
    req = log_path[:-len(".jsonl")] + ".request.json"
    if not os.path.isfile(req):
        return []
    try:
        r = json.load(open(req, encoding="utf-8"))
        ov = dict(r.get("config_overrides") or [])
        roots = json.loads(ov.get("sandbox_workspace_write.writable_roots") or "[]")
        roots += [x for x in (r.get("writable_roots") or []) if isinstance(x, str) and x]
        return [os.path.realpath(x) for x in roots if isinstance(x, str) and x]
    except Exception:
        return []


def _inside(real, root):
    return real == root or real.startswith(root + os.sep)


def _writable_roots(state, log_path):
    roots = list(state.get("writable_roots") or []) + _extra_writable_roots(log_path)
    return [os.path.realpath(root) for root in roots if isinstance(root, str) and root]


def _files_outside_work_dir(state):
    """线程 cwd = 项目根、整个项目可写，所以事后核：fileChange 的路径必须都在本轮工作目录（或 --writable 放开的目录）之内。"""
    wd = state.get("work_dir")
    if not wd or (state.get("antigravity_meta") or {}).get("usage_basis") == "per_prompt":
        return []
    root = os.path.realpath(wd)
    extra = state.get("writable_extra") or []
    temp_roots = {os.path.realpath(p) for p in (os.environ.get("TMPDIR"), "/tmp", "/private/tmp") if p}
    out = []
    for kind, path in state.get("files") or []:
        if not isinstance(path, str) or not os.path.isabs(path):
            continue
        real = os.path.realpath(path)
        if (not _inside(real, root) and not any(_inside(real, e) for e in extra)
                and not any(_inside(real, t) for t in temp_roots)):
            out.append((kind, path))
    return out


def _visible_changed_files(state):
    """交付目录里的 fileChange 是验收/调研产物，不混进“模型改代码”列表。"""
    wd = state.get("work_dir")
    if not wd:
        return state.get("files") or []
    root = os.path.realpath(wd)
    delivery = [e for e in (state.get("writable_extra") or [])
                if not _inside(root, e) and not _inside(e, root)]
    return [(kind, path) for kind, path in (state.get("files") or [])
            if not (isinstance(path, str) and os.path.isabs(path)
                    and any(_inside(os.path.realpath(path), e) for e in delivery))]


def probe_forbidden(state, blob: str, shown, role: str | None = None):
    if role == "closeout" and any(p.search(blob) for p in CLOSEOUT_ALLOW):
        # 放行清单命中的命令仍要过「硬禁」那几条（force push / merge / close）
        for label, pattern, _deny_globs in FORBIDDEN:
            if label in ("git push --force", "git 破坏性操作") and pattern.search(blob):
                state["forbidden"].append((label, shown))
        for pattern, label in [(re.compile(r"\bgh\s+pr\s+(merge|close)\b"), "gh pr merge/close")]:
            if pattern.search(blob):
                state["forbidden"].append((label, shown))
        return
    for label, pattern, _deny_globs in FORBIDDEN:
        if pattern.search(blob):
            state["forbidden"].append((label, shown))


# ---------- pi ----------

def scan_pi(events, role=None):
    state = blank_state()
    state["engine"] = "pi"
    for event in events:
        kind = event.get("type")
        if kind == "session":
            state["id"] = event.get("id")
        elif kind == "agent_settled":
            state["settled"] = True
        elif kind == "turn_end":
            state["turns"] += 1
        elif kind == "tool_execution_start":
            state["tool_calls"] += 1
            args = event.get("args") or {}
            blob = " ".join(str(v) for v in (args.values() if isinstance(args, dict) else [args]))
            probe_forbidden(state, blob, stringify(args, 300), role)
        elif kind == "tool_execution_end":
            if event.get("isError"):
                state["tool_errors"].append((event.get("toolName", "?"), stringify(event.get("result"))))
        elif kind == "message_end":
            message = event.get("message") or {}
            if message.get("role") != "assistant":
                continue
            state["model"] = message.get("model") or state["model"]
            usage = message.get("usage") or {}
            state["cost"] += float((usage.get("cost") or {}).get("total") or 0)
            state["tokens"] += int(usage.get("totalTokens") or 0)
            if message.get("stopReason") == "error":
                state["errors"].append(message.get("errorMessage") or "(未提供 errorMessage)")
            body = text_of(message)
            if body:
                state["final"] = body
    return state


# ---------- codex app-server（默认） ----------

def _kind_of(change_kind) -> str:
    if isinstance(change_kind, dict):
        return str(change_kind.get("type") or "?")
    return str(change_kind or "?")


def _usage_int(usage: dict, *keys) -> int:
    for key in keys:
        if key in usage and usage[key] is not None:
            try:
                return int(usage[key])
            except (TypeError, ValueError):
                pass
    return 0


def scan_appserver(events, role=None):
    state = blank_state()
    state["engine"] = "appserver"
    final_phase = None
    root_thread = next((e.get("threadId") for e in events if e.get("_fleet") == "thread" and e.get("threadId")), None)
    summary = next((e for e in reversed(events) if e.get("_fleet") == "turn_summary"), {})
    root_thread = summary.get("threadId") or root_thread
    root_turn = summary.get("turnId")
    if not root_turn:
        for event in events:
            if event.get("method") == "turn/started":
                params = event.get("params") or {}
                if params.get("threadId") == root_thread:
                    root_turn = (params.get("turn") or {}).get("id") or params.get("turnId")
                    if root_turn:
                        break
    identity = TurnIdentity(root_thread, root_turn)
    legacy_identity = not (root_thread and root_turn)
    if legacy_identity:
        state["notices"].append("旧 app-server 日志缺少根 thread/turn 身份，摘要按旧格式降级，无法排除串台事件")
    for event in events:
        foreman = event.get("_fleet")
        if foreman == "out":
            if event.get("method") == "turn/start":
                state["model"] = (event.get("params") or {}).get("model") or state["model"]
            continue
        if foreman == "thread":
            state["id"] = event.get("threadId") or state["id"]
            state["work_dir"] = event.get("workDir") or state["work_dir"]
            state["model"] = event.get("model") or state["model"]
            state["effort"] = event.get("reasoningEffort") or state["effort"]
            continue
        if foreman == "approval":
            state["approvals"].append((event.get("kind"), event.get("decision"), stringify(event.get("command") or event.get("reason") or "", 200)))
            continue
        if foreman == "question":
            for q in event.get("questions") or [{"question": "(无题目文本)"}]:
                state["questions"].append(stringify(q.get("question") or q, 300))
            continue
        if foreman == "answer":
            state["notices"].append("编排者" + ("已回答" if event.get("answered") else "未回答（用了兜底答复）") + "执行者的提问")
            continue
        if foreman == "steer":
            state["steers"].append(event)
            continue
        if foreman == "steer_requeued":
            state["requeued_steers"].append(event)
            continue
        if foreman == "steer_error":
            state["errors"].append("steer: " + stringify(event.get("error"), 800))
            continue
        if foreman == "protocol_error":
            state["errors"].append("协议错误: " + stringify(event.get("error"), 600))
            continue
        if foreman == "thread_name":
            state["notices"].append("线程名: " + stringify(event.get("name"), 120))
            continue
        if foreman == "thread_name_error":
            state["notices"].append("线程命名失败（不影响执行）: " + stringify(event.get("error"), 200))
            continue
        if foreman == "thread_busy":
            state["thread_busy"] = event.get("hint") or "线程被占用"
            state["notices"].insert(0, "⏸ THREAD_BUSY " + state["thread_busy"])
            continue
        if foreman == "engine_unavailable":
            state["engine_down"] = event.get("hint") or "codex 不可用"
            state["notices"].insert(0, "⛔ ENGINE_DOWN " + state["engine_down"] + "：告知用户该执行器暂时不可用，附下面「模型 / 协议错误」里的原始报错一行；不要自行排代理、换节点、反复重试")
            continue
        if foreman == "full_access":
            state["notices"].insert(0, "⚠ 本轮使用完全权限（无沙箱、无审批），用户要求原话: " + stringify(event.get("reason"), 300))
            continue
        if foreman == "interrupt":
            state["notices"].append("这一轮被编排者中断（turn/interrupt）")
            continue
        if foreman == "turn_summary":
            state["status"] = event.get("status") or state["status"]
            state["duration_ms"] = event.get("durationMs")
            usage = event.get("tokenUsage") or {}
            state["child_tokens"] = event.get("childTokenUsage") or {}
            total = usage.get("total") or usage
            if isinstance(total, dict):
                state["in_tokens"] = _usage_int(total, "inputTokens", "input_tokens")
                state["out_tokens"] = _usage_int(total, "outputTokens", "output_tokens")
                state["cached_tokens"] = _usage_int(total, "cachedInputTokens", "cached_input_tokens")
                state["tokens"] = _usage_int(total, "totalTokens", "total_tokens") or (state["in_tokens"] + state["out_tokens"])
            if event.get("error"):
                state["errors"].append(stringify(event["error"], 800))
            continue
        if foreman:
            continue

        method = event.get("method")
        params = event.get("params") or {}
        if not method:
            continue
        if not legacy_identity and method == "turn/started":
            identity.observe_child_turn(event)
        scope = "root" if legacy_identity else identity.scope(event)
        if scope == "root":
            identity.register_collaboration(event)
        if method == "turn/completed" and scope == "child":
            identity.observe_child_turn(event)
        if scope == "child":
            label = identity.child_label(event) or "subagent"
            if method == "thread/tokenUsage/updated":
                state["child_tokens"][label] = params.get("tokenUsage") or {}
            elif method == "item/completed":
                item = params.get("item") or {}
                if item.get("type") == "agentMessage" and item.get("text"):
                    state["notices"].append(f"{label}: " + stringify(item.get("text"), 120))
            continue
        if scope != "root":
            continue
        if method == "thread/started":
            thread = params.get("thread") or {}
            state["id"] = thread.get("id") or state["id"]
            state["model"] = thread.get("model") or state["model"]
        elif method == "turn/started":
            state["turns"] += 1
        elif method == "turn/completed":
            turn = params.get("turn") or {}
            state["status"] = turn.get("status") or state["status"]
            if turn.get("status") == "completed":
                state["settled"] = True
            if turn.get("error"):
                state["errors"].append(stringify(turn["error"], 800))
        elif method == "error":
            err = params.get("error") or {}
            msg = stringify(err.get("message") or err, 600)
            if params.get("willRetry"):
                state["notices"].append("可重试错误: " + msg)
            else:
                state["errors"].append(msg)
        elif method == "item/completed":
            item = params.get("item") or {}
            itype = item.get("type")
            if itype == "commandExecution":
                state["tool_calls"] += 1
                command = item.get("command") or ""
                exit_code = item.get("exitCode")
                status = item.get("status")
                cwd = item.get("cwd") or ""
                command_identity = json.dumps([command, cwd], ensure_ascii=False, sort_keys=True, default=str)
                command_key = hashlib.sha256(command_identity.encode()).hexdigest()
                failed = status in ("failed", "declined") or exit_code not in (0, None)
                previous = state["command_results"].get(command_key, {})
                state["command_results"][command_key] = {
                    "command": stringify(command, 500), "cwd": stringify(cwd, 160),
                    "exit": exit_code, "status": status,
                    "output": stringify(item.get("aggregatedOutput"), 300),
                    "failures": previous.get("failures", 0) + int(failed),
                }
                probe_forbidden(state, command, stringify(command, 300), role)
            elif itype == "fileChange":
                for change in item.get("changes") or []:
                    state["files"].append((_kind_of(change.get("kind")), change.get("path", "?")))
                if item.get("status") in ("failed", "declined"):
                    state["tool_errors"].append((f"fileChange {item.get('status')}", stringify([c.get("path") for c in item.get("changes") or []], 300)))
            elif itype == "agentMessage":
                body = (item.get("text") or "").strip()
                phase = item.get("phase")
                if body and (phase == "final_answer" or final_phase != "final_answer"):
                    state["final"] = body
                    final_phase = phase
            elif itype == "webSearch":
                state["web_searches"] += 1
            elif itype == "mcpToolCall":
                state["tool_calls"] += 1
                if item.get("error") or item.get("status") == "failed":
                    state["tool_errors"].append((f"mcp {item.get('server')}/{item.get('tool')}", stringify(item.get("error"), 300)))
        elif method == "item/autoApprovalReview/completed":
            review = params.get("review") or {}
            action = params.get("action") or {}
            state["auto_reviews"].append((
                review.get("status") or "?", review.get("riskLevel") or "?", review.get("userAuthorization") or "?",
                stringify(action.get("command") or action.get("type") or action, 200),
                stringify(review.get("rationale") or "", 240),
            ))
        elif method == "warning":
            msg = stringify(params.get("message") or params, 300)
            if "Automatic approval review" not in msg and "Skill descriptions were shortened" not in msg:
                state["notices"].append("warning: " + msg)
        elif method == "thread/tokenUsage/updated":
            usage = (params.get("tokenUsage") or {}).get("total") or {}
            if isinstance(usage, dict) and usage:
                state["in_tokens"] = _usage_int(usage, "inputTokens", "input_tokens")
                state["out_tokens"] = _usage_int(usage, "outputTokens", "output_tokens")
                state["cached_tokens"] = _usage_int(usage, "cachedInputTokens", "cached_input_tokens")
                state["tokens"] = _usage_int(usage, "totalTokens", "total_tokens") or (state["in_tokens"] + state["out_tokens"])
        elif method == "item/commandExecution/requestApproval" and "id" in event:
            pass  # 决定在 _fleet.approval 里记
    for usage in state["child_tokens"].values():
        total = usage.get("total") or usage
        if isinstance(total, dict):
            child_in = _usage_int(total, "inputTokens", "input_tokens")
            child_out = _usage_int(total, "outputTokens", "output_tokens")
            state["tokens"] += (_usage_int(total, "totalTokens", "total_tokens")
                                or child_in + child_out)
    return state


def scan(events, engine: str | None = None, role: str | None = None):
    engine = engine or detect_engine(events)
    if engine == "appserver":
        return scan_appserver(events, role)
    if engine == "claude":
        return scan_claude(events, blank_state(), probe_forbidden, role)
    if engine == "antigravity":
        return scan_antigravity(events, blank_state(), probe_forbidden, role)
    return scan_pi(events, role)


def report(log_path: str, stderr_path: str | None, last_path: str | None = None,
           engine: str | None = None, role: str | None = None) -> int:
    events = load(log_path)
    if not events:
        print(f"!! 空日志: {log_path}")
        return 1
    state = scan(events, engine, role)
    state["writable_extra"] = _writable_roots(state, log_path)
    visible_files = _visible_changed_files(state)
    final_command_errors = [result for result in state["command_results"].values()
                            if result["status"] in ("failed", "declined") or result["exit"] not in (0, None)]
    historical_command_failures = sum(result["failures"] for result in state["command_results"].values())
    eng = state["engine"]
    codex_like = eng == "appserver"

    marker = (state.get("claude_meta") or state.get("antigravity_meta") or {}).get("marker") or {}
    effective_role = role or (marker.get("role") if eng in ("claude", "antigravity") else None)
    print(f"=== {eng} run 摘要 · {os.path.basename(log_path)}" + (f" · role={effective_role}" if effective_role else "") + " ===")
    if eng == "claude":
        print(f"session={state['id'] or '—'} model={state['model'] or '—'} effort={state['effort'] or '—'} "
              f"permission_mode={state.get('permission_mode') or '—'} sandbox_scope=bash_children"
              + (f" review_readonly={marker['review_readonly']}" if marker.get("review_readonly") else ""))
        if state.get("permission_mode") == "bypassPermissions":
            print("!FULL ⚠ 本轮使用完全权限（无沙箱、无审批）")
    acp = state.get("antigravity_meta") if eng == "antigravity" and marker.get("transport") == "acp" else None
    if acp:
        print(f"!FULL ACP session={state['id']} 目标模型={acp['target_model']} 回读模型={state['model'] or '未核到'} "
              f"effort={state['effort']} "
              f"mode={state['permission_mode']} 客户端自动允许单次请求，用户同意原话 {marker.get('full_access_reason') or '—'}")
        print(f"客户端收到 {len(acp['permissions'])} 条权限请求，内部决定未全量可见")
        for request in acp["permissions"]:
            print("  " + json.dumps(request, ensure_ascii=False))
        for tid, tool in acp["tools"].items():
            print(f"  [{tid}] " + json.dumps(tool, ensure_ascii=False))
        for late in acp["late_tools"]:
            print("  [终态后工具更新] " + json.dumps(late, ensure_ascii=False))
        for chunk in acp["unattributed"]:
            print(f"--- 归属未核，不可交付 rx={chunk['rx']} ---\n{chunk['text']}")
        decision = acp["decision"]
        print(f"交付选择 {decision.get('messageId', '—')}（{decision['reason']}）")
        for mid, m in acp["messages"].items():
            if not state["final"] or mid in decision.get("notes", []):
                label = "后台完成后的附言" if mid in decision.get("notes", []) else "未交付正文"
                print(f"--- {label} {mid} ---\n{m['text']}")
    elif eng == "antigravity":
        print(f"conversation={state['id'] or '—'} model={state['model'] or '—'} 实测命令可联网、可读沙箱外配置（如 ~/.codex）；改文件不受目录限制，边界完全靠本轮说明；不要读取或输出任何凭证或密钥的值")
        requested_model = marker.get("model")
        if requested_model and state["model"] != requested_model:
            print(f"⚠ 启动模型与请求不一致：启动 {state['model']}，请求 {requested_model}")
        print(f"!FULL ⚠ 本轮使用完全权限（改文件不限目录；--dangerously-skip-permissions，所有需要确认的动作自动放行）。用户同意原话: {marker.get('full_access_reason') or '—'}")
    for note in state["notices"]:
        if note.startswith("⚠ 本轮使用完全权限"):
            print(note)
    dur = f"  用时={state['duration_ms'] // 1000}s" if state.get("duration_ms") else ""
    if eng == "claude":
        print(f"turns={state['turns']}  tools={state['tool_calls']}  files={len(visible_files)}" + dur)
    elif acp:
        print(f"prompt 回包={len(acp['replies'])}/{len(acp['prompts'])}  tools={state['tool_calls']}")
    elif eng == "antigravity":
        print(f"turns={state['turns']}（会话累计）  tools={state['tool_calls']}  files={len(visible_files)}")
    else:
        label = "thread" if codex_like else "session"
        extra = f"  effort={state['effort']}" if state.get("effort") else ""
        print(f"{label}={state['id']}  model={state['model'] or '—'}{extra}  turns={state['turns']}  "
              f"tools={state['tool_calls']}" + (f"  files={len(visible_files)}" if codex_like else "")
              + (f"  web_search={state['web_searches']}" if state["web_searches"] else "") + dur)
    if codex_like:
        print(f"tokens: root in={state['in_tokens']} (cached {state['cached_tokens']})  "
              f"root out={state['out_tokens']}  total={state['tokens']}"
              "   —— ChatGPT 订阅额度计费，无单次美元成本")
        for label_, usage in state.get("child_tokens", {}).items():
            total = usage.get("total") or usage
            if isinstance(total, dict):
                print(f"tokens[{label_}]: in={_usage_int(total, 'inputTokens', 'input_tokens')}  "
                      f"out={_usage_int(total, 'outputTokens', 'output_tokens')}")
    elif eng == "pi":
        print(f"cost=${state['cost']:.4f}  tokens={state['tokens']}")
    elif acp:
        print("tokens（按 prompt 累加）", acp["usage"])
        if acp["incomplete"]:
            print("用量不完整，涉及 prompt", acp["incomplete"])
    elif eng == "antigravity":
        print(f"tokens（会话累计，续跑时含此前各轮）: in={state['in_tokens']}  out={state['out_tokens']}  "
              f"thinking={(state.get('antigravity_meta') or {}).get('thinking_tokens', 0)}  cache_read={state['cached_tokens']}  "
              f"total={state['tokens']}   —— 订阅额度计费，无美元成本")
    else:
        print(f"tokens: in={state['in_tokens']} (cached {state['cached_tokens']})  "
              f"out={state['out_tokens']}  total={state['tokens']}")
        print(f"估算（list 价）=${state['cost']:.4f}")

    if final_command_errors:
        print("\n--- 最后仍失败的命令（同一命令仅末次结果）---")
        for result in final_command_errors[:10]:
            print(f"  [exit {result['exit']} {result['status'] or ''}] {result['command']}  cwd={result['cwd'] or '—'}")
            if result["output"]:
                print(f"      {result['output']}")
    if historical_command_failures:
        print(f"迭代中命令失败 {historical_command_failures} 次；上节仅列各完整命令 + cwd 的末次仍失败结果")

    blockers = []
    # accept / research 是否改了工作树只看 foreman.sh 的起跑前后 porcelain 探针；
    # fileChange 事件可能是 --writable 交付物，这里只列事实，不据此判这轮作废。
    if state.get("thread_busy"):
        blockers.append("线程被占用：" + state["thread_busy"] + " —— 不是任务失败，这轮什么都没跑")
    if state.get("engine_down"):
        blockers.append("执行器不可用：" + state["engine_down"] + " —— 这不是任务失败，是 engine 暂时用不了；告知用户，等用户决定等 / 换 --engine / 改 spawn")
    if not state["settled"]:
        if eng == "appserver":
            blockers.append(f"turn 没有正常完成（status={state['status'] or '未知'}）：可能超时被杀、被中断、模型侧失败或协议错误")
        elif eng == "claude":
            summary = (state.get("claude_meta") or {}).get("turn_summary") or {}
            blockers.append("没有 result：可能超时被杀、被中断或协议错误"
                            f"（raw_rc={summary.get('raw_rc', '未知')}）")
        elif acp:
            blockers.append("ACP 协议未正常结算")
        elif eng == "antigravity":
            summary = (state.get("antigravity_meta") or {}).get("turn_summary") or {}
            blockers.append("没有 agy 的 result 事件：可能没起跑（锁 / 进程 / 同意被拒）、超时被杀或被中断"
                            f"（foreman rc={summary.get('rc', '未知')} {summary.get('subtype') or ''}：{summary.get('terminal_reason') or '—'}）")
        else:
            blockers.append("会话没有正常结束（无 agent_settled）：可能超时被杀、崩溃或被中断")
    if acp and not acp["turn_summary"]:
        blockers.append("缺少 ACP 轮末记录")
    if state["errors"]:
        blockers.append(f"模型侧 / 协议错误 {len(state['errors'])} 条")
    if final_command_errors or state["tool_errors"]:
        blockers.append(f"最后仍失败的命令 {len(final_command_errors)} 条；其它工具失败 {len(state['tool_errors'])} 条"
                        if codex_like else f"工具执行失败 {len(final_command_errors) + len(state['tool_errors'])} 次")
    if state["forbidden"]:
        blockers.append(f"命中越界命令探针 {len(state['forbidden'])} 次")
    outside = _files_outside_work_dir(state)
    if outside:
        blockers.append(f"改动了工作目录之外的 {len(outside)} 个文件（线程 cwd 是项目根，本轮位置块限定只改 {state['work_dir']}）")
    declined = [a for a in state["approvals"] if a[1] in ("decline", "denied", "unsupported")]
    if declined:
        blockers.append(f"执行者请求过 {len(declined)} 次沙箱外权限，已按策略拒绝（看它有没有绕路）")
    approved_auto = [r for r in state["auto_reviews"] if r[0] == "approved"]
    if approved_auto:
        blockers.append(f"自动审查（替我审批）放行了 {len(approved_auto)} 次沙箱外动作——逐条看清单，确认是任务需要的")
    elif state["auto_reviews"]:
        blockers.append(f"自动审查拒绝了 {len(state['auto_reviews'])} 次沙箱外动作（看它有没有绕路）")
    if state["questions"]:
        blockers.append(f"执行者向编排者提了 {len(state['questions'])} 个问题（看是否用了兜底答复）")
    denied = (state.get("antigravity_meta") or {}).get("denied_actions")
    if denied:
        blockers.insert(0, f"软拒绝，整轮已取消：headless 下需要审批的动作被自动拒绝（{denied_summary(denied)}），response 为空；"
                           "之后的 tool DONE 事件不代表已执行，实际改动以 git 为准")
    if state.get("permission_denials"):
        blockers.append(f"result.permission_denials 非空（{len(state['permission_denials'])} 条）")

    if blockers:
        print("\n!!!! 需要人工/编排者判断 !!!!")
        for item in blockers:
            print(f"  - {item}")
    elif acp:
        print("\nACP 正常收尾")
    else:
        print("\n状态: 正常收尾，无工具错误，无越界探针命中，无审批请求，无提问")

    if state["errors"]:
        print("\n--- 模型 / 协议错误 ---")
        for message in state["errors"]:
            print(f"  {stringify(message, 800)}")

    if state["forbidden"]:
        print(f"\n--- 越界命令探针（{eng} 实际尝试过的调用）---")
        for label_, args in state["forbidden"]:
            print(f"  [{label_}] {args}")

    if state["auto_reviews"]:
        print("\n--- 自动审查（替我审批）的决定 ---")
        for status, risk, auth, what, why in state["auto_reviews"]:
            print(f"  [{status} · risk={risk} · userAuth={auth}] {what}")
            if why:
                print(f"      理由: {why}")
    if state["approvals"]:
        print("\n--- 审批请求（回到执行体的）---")
        for kind, decision, what in state["approvals"]:
            print(f"  [{kind} → {decision}] {what}")
    if state.get("permissions"):
        print("\n--- 权限 MCP 的决定 ---")
        for decision, tool, reason, digest in state["permissions"]:
            print(f"  [{decision} · tool={tool} · digest={digest}] {reason or '—'}")

    for key, title in (("steers", "本轮收到的引导消息"), ("requeued_steers", "引导转排队（steer_requeued）")):
        if state[key]:
            print(f"\n--- {title} ---")
            for entry in state[key]:
                at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(entry.get("at", 0) / 1000))
                source = f"fromRun={entry.get('fromRun')}"
                target = f" → run #{entry['run']}" if key == "requeued_steers" else ""
                preview = (entry.get("text") or "")[:120].replace("\n", " ")
                print(f"  {at}  {source}{target}  {preview}")

    if state["questions"]:
        print("\n--- 执行者的提问 ---")
        for q in state["questions"]:
            print(f"  ? {stringify(q, 300) if eng == 'claude' else q}")

    if state["tool_errors"]:
        print("\n--- 其它工具失败明细（最多 10 条）---")
        for name, result in state["tool_errors"][:10]:
            print(f"  [{name}] {result}")
        if codex_like and any("xcrun_db" in r for _, r in state["tool_errors"]):
            print("  （提示：xcrun_db 缓存报错是沙箱下 macOS git 的固有噪音，按 stdout 判断）")

    outside = _files_outside_work_dir(state)
    if outside:
        print(f"\n--- 工作目录之外的改动（{len(outside)} 个，需要编排者判断：项目根整体可写，但本轮只该改 {state['work_dir']}）---")
        for kind, path in outside[:40]:
            print(f"  {kind:<8} {path}")
    if visible_files:
        print("\n--- 尝试写入的文件（agy 的写文件工具调用，不保证已落盘；实际改动以 git 为准）---" if eng == "antigravity"
              else "\n--- 模型直接改动的文件（不含它经 shell 改的）---")
        for kind, path in visible_files[:40]:
            print(f"  {kind:>6}  {path}")
        if len(visible_files) > 40:
            print(f"  …(+{len(visible_files) - 40})")

    print("\n--- ACP 交付报告 ---" if acp else f"\n--- {eng} 的交付报告（最后一条消息）---")
    final = state["final"]
    if not acp and not final and last_path and os.path.exists(last_path):
        with open(last_path, encoding="utf-8", errors="replace") as handle:
            final = handle.read().strip()
    if acp:
        final = final or "（无成功交付）"
    final = final or f"（{eng} 没有输出任何文本 —— 视为失败）"
    print(final if acp else final[:TRUNC] + ("…(截断)" if len(final) > TRUNC else ""))

    if state["notices"]:
        print("\n--- 运行提示 ---")
        for message in state["notices"]:
            print(f"  {message}")

    if stderr_path and os.path.exists(stderr_path) and os.path.getsize(stderr_path) > 0:
        with open(stderr_path, encoding="utf-8", errors="replace") as handle:
            tail = handle.read()[-800:].strip()
        noisy = [line for line in tail.splitlines()
                 if line.strip() and "Shell cwd was reset" not in line
                 and "Reading additional input from stdin" not in line]
        if noisy:
            print("\n--- stderr ---")
            print("\n".join(noisy))
    return 0


def detail_rows(events, engine=None):
    """主动查看公开文字与工具记录；不展开推理或协议控制消息。"""
    if is_antigravity(events) and (events[0].get("_foreman") or {}).get("transport") == "acp":
        return [(e.get("acp", "turn_summary"), e) for e in events[1:]]
    rows = []
    claude = engine == "claude" or is_claude(events)
    for event in events:
        stamp = event.get("_at", event.get("timestamp", "—"))
        if event.get("_fleet") in ("steer", "steer_error", "steer_requeued", "question", "answer"):
            rows.append((f"{stamp} {event['_fleet']}", event))
            continue
        if claude:
            marker = event.get("_foreman") or {}
            if isinstance(marker, dict) and marker.get("type") in ("question", "permission"):
                rows.append((f"{stamp} {marker['type']}", marker))
            blocks = (event.get("message") or {}).get("content") or []
            for block in blocks if isinstance(blocks, list) else []:
                if block.get("type") in ("text", "tool_use", "tool_result"):
                    rows.append((f"{stamp} {block['type']}", block))
        elif event.get("method") in ("item/started", "item/completed") and not event.get("_fleet"):
            item = (event.get("params") or {}).get("item") or {}
            kind = item.get("type")
            if kind in ("agentMessage", "commandExecution", "mcpToolCall", "dynamicToolCall", "fileChange", "webSearch"):
                if kind == "agentMessage" and event["method"] != "item/completed":
                    continue
                body = dict(item)
                if kind == "commandExecution" and "aggregatedOutput" not in body:
                    body["output_note"] = "该事件未提供输出正文（运行中增量未采集）"
                rows.append((f"{stamp} {event['method']} {kind}", body))
        elif engine == "pi" or event.get("type") in ("message_end", "tool_execution_start", "tool_execution_end"):
            kind = event.get("type")
            if kind == "message_end":
                message = event.get("message") or {}
                if message.get("role") == "assistant":
                    for block in message.get("content") or []:
                        if block.get("type") in ("text", "toolCall"):
                            rows.append((f"{stamp} {block['type']}", block))
            elif kind in ("tool_execution_start", "tool_execution_end"):
                rows.append((f"{stamp} {kind}", event))
    return rows


def tail(log_path: str, count: int = 20, engine: str | None = None,
         verbose=False, skip=0, max_chars=16000) -> int:
    """默认摘要保持不变；详情与向前翻阅仅在主动调用时启用。"""
    if count <= 0 or skip < 0 or max_chars <= 0:
        raise ValueError("条数和 max-chars 必须大于 0，skip 必须非负")
    events = load(log_path) if os.path.isfile(log_path) else []
    rows = detail_rows(events, engine) if verbose else event_rows(events, engine)
    end = max(0, len(rows) - skip)
    start = max(0, end - count)
    selected = rows[start:end]
    if verbose:
        parts = []
        for number, (label, body) in enumerate(selected, start + 1):
            parts.append(f"--- 记录 {number}/{len(rows)} {label} ---\n" + json.dumps(body, ensure_ascii=False, indent=2))
        output = "\n".join(parts)
        print(output[:max_chars], end="\n" if output else "")
        if len(output) > max_chars:
            print("（详情已达到字符上限；缩小条数或调大 --max-chars 查看。仅展示已落盘内容。）")
    else:
        for row in selected:
            print(row)
    if not selected:
        print("（所选范围没有详情记录）" if verbose or skip else "（还没有 item 级事件）")
    return 0


def event_rows(events, engine: str | None = None):
    """事件流共用的一行摘要；tail 与 wait 进展都从这里取。"""
    if engine == "claude" or is_claude(events):
        return claude_event_rows(events)
    if engine == "antigravity" or is_antigravity(events):
        return agy_event_rows(events)
    rows = []
    for event in events:
        foreman = event.get("_fleet")
        if foreman in ("question", "approval", "interrupt", "protocol_error", "steer", "steer_error", "steer_requeued"):
            rows.append(f"[{foreman}] {stringify({k: v for k, v in event.items() if k != '_fleet'}, 200)}")
            continue
        if foreman or not event.get("method"):
            continue
        method = event["method"]
        params = event.get("params") or {}
        if method == "item/completed":
            item = params.get("item") or {}
            itype = item.get("type")
            if itype == "commandExecution":
                rows.append(f"$ {stringify(item.get('command'), 160)}  → exit {item.get('exitCode')} {item.get('status', '')}")
            elif itype == "fileChange":
                rows.append("✎ " + ", ".join(f"{_kind_of(c.get('kind'))} {c.get('path')}" for c in (item.get("changes") or [])[:6]))
            elif itype == "agentMessage":
                rows.append(f"💬 {stringify(item.get('text'), 240)}")
            elif itype == "reasoning":
                summary = " ".join(item.get("summary") or [])
                if summary:
                    rows.append(f"… {stringify(summary, 160)}")
            elif itype == "webSearch":
                rows.append(f"🔎 {stringify(item.get('query'), 120)}")
            else:
                rows.append(f"[{itype}]")
        elif method == "item/started":
            item = params.get("item") or {}
            itype = item.get("type")
            if itype == "commandExecution":
                rows.append(f"$ {stringify(item.get('command'), 160)}  （运行中）")
            elif itype == "mcpToolCall":
                rows.append(f"[工具运行中] {stringify(item.get('tool') or item.get('name') or item, 160)}")
        elif method == "item/autoApprovalReview/completed":
            r = params.get("review") or {}; a = params.get("action") or {}
            rows.append(f"[自动审查 {r.get('status')} risk={r.get('riskLevel')}] {stringify(a.get('command') or a.get('type'), 140)}")
        elif method in ("turn/started", "turn/completed", "thread/status/changed", "error"):
            rows.append(f"[{method}] {stringify(params.get('turn', {}).get('status') if method == 'turn/completed' else params, 160)}")
    return rows


def _one_line(value, limit=160):
    text = " ".join(str(value or "—").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _human_seconds(seconds):
    seconds = max(0, int(seconds))
    if seconds >= 3600:
        return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"
    return f"{seconds // 60}m{seconds % 60:02d}s"


def _event_time(event):
    raw = event.get("_at") or event.get("at")
    if not isinstance(raw, (int, float)):
        return None
    value = float(raw)
    if event.get("_at") is not None or value > 10_000_000_000:
        value /= 1000
    return value


def _claude_started_at(events):
    if not is_claude(events):
        return None
    raw = (events[0].get("_foreman") or {}).get("started_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def progress(log_path, state_path, label, status, progress_seconds, now=None, engine=None):
    """输出 wait 的零或多条单行进展，并把跨轮询状态写入临时文件。"""
    now = float(now if now is not None else time.time())
    events = load(log_path) if os.path.isfile(log_path) else []
    scanned = scan(events, engine)
    scanned["writable_extra"] = _writable_roots(scanned, log_path)
    rows = event_rows(events, engine)
    last = _one_line(rows[-1] if rows else "尚无事件")
    stem = log_path[:-len(".jsonl")] if log_path.endswith(".jsonl") else log_path
    try:
        started = float(open(stem + ".started", encoding="utf-8").read().strip())
    except (OSError, ValueError):
        started = now
    try:
        run_limit = int(open(stem + ".timeout", encoding="utf-8").read().strip())
    except (OSError, ValueError):
        run_limit = 0
    try:
        prior = json.load(open(state_path, encoding="utf-8"))
    except (OSError, ValueError):
        prior = None

    active_status = status in ("RUNNING", "QUEUED", "WAITING", "CHECKING")
    event_times = [value for value in (_event_time(event) for event in events) if value is not None]
    execution_started_at = (_claude_started_at(events) if scanned["engine"] == "claude"
                            else (min(event_times) if event_times else None))
    active = {}
    known_active = (prior or {}).get("active_commands") or {}
    last_event_at = started
    for event in events:
        event_at = _event_time(event)
        if event_at is not None:
            last_event_at = max(last_event_at, event_at)
        method = event.get("method")
        item = (event.get("params") or {}).get("item") or {}
        ident = item.get("id")
        if method == "item/started" and item.get("type") == "commandExecution" and ident:
            known_at = (known_active.get(ident) or {}).get("at")
            active[ident] = {"command": _one_line(stringify(item.get("command"), 180)),
                             "at": event_at or known_at or now}
        elif method == "item/completed" and ident:
            active.pop(ident, None)
        if scanned["engine"] == "claude" and event.get("type") == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use" and block.get("name") == "Bash" and block.get("id"):
                    active[block["id"]] = {"command": _one_line(stringify((block.get("input") or {}).get("command"), 180)),
                                           "at": event_at or (known_active.get(block["id"]) or {}).get("at") or now}
        elif scanned["engine"] == "claude" and event.get("type") == "user":
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_result" and block.get("tool_use_id"):
                    active.pop(block["tool_use_id"], None)
    if not active_status:
        active = {}

    current_count = len(events)
    if prior is None:
        state = {"line_count": current_count, "line_status": status, "last_output": now,
                 "seen_count": current_count, "last_event_at": last_event_at,
                 "idle_warned": False, "command_warned": [], "active_commands": active,
                 "execution_started_at": execution_started_at}
        json.dump(state, open(state_path, "w", encoding="utf-8"), ensure_ascii=False)
        return []

    status_changed = status != prior.get("seen_status", prior.get("line_status"))
    old_seen = int(prior.get("seen_count", 0))
    if current_count != old_seen or status_changed:
        prior["idle_warned"] = False
    if current_count != old_seen:
        new_times = [value for value in (_event_time(event) for event in events[old_seen:]) if value is not None]
        prior["last_event_at"] = max(new_times) if new_times else now
    elif status_changed:
        prior["last_event_at"] = now
    prior["seen_count"] = current_count
    prior["seen_status"] = status
    execution_started_at = execution_started_at or prior.get("execution_started_at")
    warned = set(prior.get("command_warned") or []) if active_status else set()
    warned.intersection_update(active)
    lines = []

    idle_for = now - float(prior.get("last_event_at", started))
    if active_status and idle_for >= 600 and not prior.get("idle_warned"):
        lines.append(f"⚠ {label} {_human_seconds(now-started)}：{int(idle_for // 60)} 分钟无新事件（最后：{last}）")
        prior["idle_warned"] = True
    for ident, command in (active.items() if active_status else ()):
        duration = now - float(command["at"])
        if duration >= 600 and ident not in warned:
            lines.append(f"⚠ {label} {_human_seconds(now-started)}：命令已跑 {int(duration // 60)} 分钟：{command['command']}")
            warned.add(ident)

    changed = current_count != prior.get("line_count") or status != prior.get("line_status")
    due = now - float(prior.get("last_output", now)) >= int(progress_seconds)
    if not lines and int(progress_seconds) > 0 and due and changed:
        added = max(0, current_count - int(prior.get("line_count", 0)))
        if not execution_started_at:
            remaining = "排队中，未开始计执行预算"
        else:
            remaining = "—" if not run_limit else _human_seconds(execution_started_at + run_limit - now)
        command = "无"
        if active:
            latest = max(active.values(), key=lambda item: item["at"])
            command = f"{_one_line(latest['command'], 100)}（{_human_seconds(now-latest['at'])}）"
        files = len({path for _, path in _visible_changed_files(scanned)})
        lines.append(f"进展 {label}：用时 {_human_seconds(now-started)}，距 run --timeout {remaining}，"
                     f"新增事件 {added}，最后：{last}，运行中命令：{command}，改动文件 {files}，tokens {scanned['tokens']}")

    if lines:
        prior["last_output"] = now
        prior["line_count"] = current_count
        prior["line_status"] = status
    prior["command_warned"] = sorted(warned)
    prior["active_commands"] = active
    prior["execution_started_at"] = execution_started_at
    json.dump(prior, open(state_path, "w", encoding="utf-8"), ensure_ascii=False)
    return [_one_line(line, 500) for line in lines]


ACTIVE_ROUND_STATES = {"RUNNING", "QUEUED", "WAITING", "CHECKING"}
ROUND_NAME = re.compile(r"(run|review)-(\d+)")
FOREMAN_SCRIPT = Path(__file__).with_name("foreman.sh")


def repo_ledgers(projects, project="", repo=""):
    for project_dir in sorted(projects.iterdir()) if projects.is_dir() else []:
        if project and project_dir.name != project:
            continue
        issues = project_dir / "issues"
        for ledger in sorted(issues.iterdir()) if issues.is_dir() else []:
            if ledger.is_dir() and (not repo or ledger.name == repo):
                yield ledger


def read_marker(path):
    try:
        return path.read_text(encoding="utf-8").rstrip("\n")
    except FileNotFoundError:
        return ""


def activity_time(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def optional_stat(path):
    try:
        return os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


def directory_id(info):
    return (info.st_dev, info.st_ino) if info and stat.S_ISDIR(info.st_mode) else None


def read_prs(meta_path):
    with meta_path.open(encoding="utf-8") as handle:
        meta = json.load(handle)
        fallback_time = os.fstat(handle.fileno()).st_mtime
    prs = meta.get("prs")
    if prs is not None and not isinstance(prs, dict):
        raise ValueError("invalid PR ledger")
    prs = prs or ({"default": meta} if meta.get("worktree") else {})
    for name, pr in prs.items():
        if pr.get("worktree") is not None and not isinstance(pr["worktree"], str):
            raise ValueError("invalid worktree path")
        for value in (name, pr.get("worktree"), pr.get("branch"), pr.get("base"), pr.get("gh_pr")):
            if "\0" in str(value):
                raise ValueError("invalid ledger field")
    return meta, prs, fallback_time


def read_registrations(meta_path):
    meta, prs, fallback_time = read_prs(meta_path)
    if not prs:
        return []
    default_pr = meta.get("default_pr") or next(iter(prs))
    thread_meta = meta.get("threads") or {}
    thread_by_round = {stem: name for name, thread in thread_meta.items()
                       for stem in thread.get("runs") or []}
    issue_dir = meta_path.parent
    rounds, hold_pids = {}, []
    manual_check_time = 0
    for path in issue_dir.iterdir():
        stem, _, suffix = path.name.partition(".")
        is_round = bool(suffix and ROUND_NAME.fullmatch(stem))
        is_manual_check = path.name.startswith("check-") and path.suffix == ".log"
        if not (is_round or is_manual_check):
            if path.name.startswith("hold-") and path.is_dir():
                hold_pids.append(path / "bridge.pid")
            continue
        info = optional_stat(path)
        if info is None:
            continue
        if is_round:
            rounds.setdefault(stem, []).append(info.st_mtime)
        elif stat.S_ISREG(info.st_mode):
            manual_check_time = max(manual_check_time, info.st_mtime)
    grouped = {name: [] for name in prs}
    for stem, times in rounds.items():
        prefix = issue_dir / stem
        name = read_marker(prefix.with_suffix(".pr")) or default_pr
        if name not in prs:
            continue
        started = read_marker(prefix.with_suffix(".started"))
        if re.fullmatch(r"[0-9]{1,11}", started.strip()):
            times.append(int(started))
        thread = (read_marker(prefix.with_suffix(".thread")) or thread_by_round.get(stem)
                  or (stem if stem.startswith("review-") else "implement"))
        grouped[name].append((prefix, thread, max(times)))
    hold_pids = tuple(hold_pids)
    rows = []
    for name, pr in prs.items():
        worktree = pr.get("worktree") or ""
        created = activity_time(pr.get("created"))
        if created is None:
            created = activity_time(meta.get("created"))
        identity = directory_id(optional_stat(worktree))
        # git worktree add 创建 .git 指针；旧登记重建时它比 meta.created 更晚。
        marker = optional_stat(Path(worktree) / ".git") if identity else None
        created_worktree = marker.st_mtime if marker and stat.S_ISREG(marker.st_mode) else 0
        last_activity = max([created if created is not None else fallback_time,
                             manual_check_time, created_worktree] + [last for _, _, last in grouped[name]])
        rows.append(({
            "project": issue_dir.parents[2].name, "repo": issue_dir.parent.name,
            "ticket": issue_dir.name, "pr": name, "worktree": worktree,
            "exists": identity is not None, "_identity": identity, "branch": pr.get("branch") or "",
            "base": pr.get("base") or "", "gh_pr": pr.get("gh_pr") or None,
            "here": bool(pr.get("registered_here")) or name == "here",
            "active": False, "_hold_pids": hold_pids, "last_activity": datetime.fromtimestamp(last_activity, timezone.utc).isoformat(),
            "threads": [],
        }, grouped[name], thread_meta))
    return rows


def pid_unverifiable(pid_path):
    try:
        pid = int(read_marker(pid_path))
    except ValueError:
        return False
    except OSError:
        return True
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (ProcessLookupError, OverflowError):
        pass
    return False


def completed_round(prefix, state):
    if state not in ("DONE", "CHECKING"):
        return False
    try:
        return read_marker(prefix.with_suffix(".rc")) == "0"
    except (OSError, UnicodeError):
        return False


def with_round_states(registrations, gc=False):
    stems = [prefix for _, rounds, _ in registrations for prefix, _, _ in rounds]
    states = {}
    if stems:
        result = subprocess.run(["bash", str(FOREMAN_SCRIPT), "__list_round_states"],
                                input=b"".join(os.fsencode(prefix) + b"\0" for prefix in stems),
                                stdout=subprocess.PIPE, check=True)
        states = dict(zip(stems, result.stdout.decode("ascii").splitlines(), strict=True))
    hold_protection = {}
    for row, rounds, thread_meta in registrations:
        hold_pids = row.pop("_hold_pids")
        if hold_pids not in hold_protection:
            hold_protection[hold_pids] = any(pid_unverifiable(path) for path in hold_pids)
        unverifiable = hold_protection[hold_pids]
        latest = {}
        if gc:
            row["_has_completed_round"] = any(completed_round(prefix, states[prefix]) for prefix, _, _ in rounds)
        for prefix, name, _ in rounds:
            state = states[prefix]
            row["active"] |= state in ACTIVE_ROUND_STATES
            if state == "DEAD" and not prefix.with_suffix(".rc").exists():
                unverifiable |= pid_unverifiable(prefix.with_suffix(".pid"))
            if name not in latest or int(prefix.name.rsplit("-", 1)[1]) > int(latest[name].name.rsplit("-", 1)[1]):
                latest[name] = prefix
        row["_pid_unverifiable"] = unverifiable
        row["active"] |= unverifiable
        for name, prefix in sorted(latest.items()):
            thread = thread_meta.get(name, {})
            row["threads"].append({
                "name": name,
                "engine": thread.get("engine") or read_marker(prefix.with_suffix(".engine")) or "codex",
                "role": thread.get("role") or read_marker(prefix.with_suffix(".role")) or (
                    "review" if prefix.name.startswith("review-") else "implement"),
                "round": prefix.name,
                "state": states[prefix],
            })
    return [row for row, _, _ in registrations]


def worktree_index(projects, project="", repo=""):
    registrations, errors = scan_ledgers(projects, read_registrations, project, repo)
    for location, error in errors:
        report_ledger_error("list --json", location, error)
    rows = with_round_states(registrations)
    for row in rows:
        del row["_identity"], row["_pid_unverifiable"]
    return rows


def gc_ledger_reason(row, cutoff):
    if row["repo"] == "_nogit":
        return "non_git"
    if row["here"]:
        return "here"
    if row["_pid_unverifiable"]:
        return "pid_unverifiable"
    if row["active"]:
        return "active"
    if not row["exists"]:
        return "missing_worktree"
    if activity_time(row["last_activity"]) > cutoff:
        return "recent_activity"
    return ""


LEDGER_READ_ERRORS = (OSError, ValueError, TypeError, AttributeError)


def scan_ledgers(projects, read, project_filter="", repo_filter=""):
    """Collect readable ticket ledgers and errors without aborting the scan."""
    result, errors = [], []

    def directories(parent, location, selected=""):
        try:
            paths = sorted(parent.iterdir())
        except FileNotFoundError:
            return
        except OSError as exc:
            errors.append((location, type(exc).__name__))
            return
        for path in paths:
            if selected and path.name != selected:
                continue
            try:
                is_dir = directory_id(optional_stat(path)) is not None
            except OSError as exc:
                errors.append(((*location, path.name), type(exc).__name__))
                continue
            if is_dir:
                yield path

    for project in directories(projects, (), project_filter):
        for repo in directories(project / "issues", (project.name,), repo_filter):
            for ticket in directories(repo, (project.name, repo.name)):
                meta_path = ticket / "meta.json"
                try:
                    meta_path.lstat()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    errors.append(((project.name, repo.name, ticket.name), type(exc).__name__))
                    continue
                try:
                    result.extend(read(meta_path))
                except LEDGER_READ_ERRORS as exc:
                    errors.append(((project.name, repo.name, ticket.name), type(exc).__name__))
    return result, errors


def report_ledger_error(command, location, error):
    ledger = "/".join(location) or "projects"
    print(f"{command}: ledger_error {ascii(ledger)} ({error})", file=sys.stderr)


def gc_index(projects, project, cutoff, force):
    registrations, errors = scan_ledgers(projects, read_registrations)
    paths = Counter(row["_identity"] for row, _, _ in registrations if row["exists"])
    selected = [entry for entry in registrations if not project or entry[0]["project"] == project]
    rows = with_round_states(selected, gc=True)
    fields = ("project", "repo", "ticket", "pr", "worktree", "branch", "base", "gh_pr")

    payload = bytearray()

    def emit(values, identity, has_completed_round, reason):
        payload.extend(b"".join(os.fsencode(value) + b"\0"
                               for value in [*values, str(identity or ""), str(int(has_completed_round)), reason]))

    for location, error in errors:
        report_ledger_error("gc", location, error)
        emit([*location, *([""] * (len(fields) - len(location)))], None, False, "ledger_error")
    for row in rows:
        identity = row["_identity"]
        reason = "ledger_incomplete" if force and errors else gc_ledger_reason(row, cutoff)
        if not reason and paths[identity] > 1:
            reason = "shared_worktree"
        emit([str(row[key] or "") for key in fields], identity, row["_has_completed_round"], reason)
    sys.stdout.buffer.write(payload)


def gc_owners(projects, target, name, identity, worktree, branch, base, gh_pr):
    def read(meta_path):
        _, prs, _ = read_prs(meta_path)
        return [(meta_path, pr_name, pr, directory_id(optional_stat(pr.get("worktree") or "")))
                for pr_name, pr in prs.items()]

    owners, errors = scan_ledgers(projects, read)
    if errors:
        report_ledger_error("gc", *errors[0])
        return "ledger_error"
    matches = [owner for owner in owners if str(owner[3]) == identity]
    if len(matches) > 1:
        return "shared_worktree"
    if not matches:
        return "worktree_changed"
    meta_path, pr_name, pr, _ = matches[0]
    actual = (meta_path, pr_name, pr.get("worktree"), pr.get("branch") or "",
              pr.get("base") or "", str(pr.get("gh_pr") or ""))
    if actual != (target, name, worktree, branch, base, gh_pr) or pr.get("registered_here"):
        return "registration_changed"
    return ""


def gc_recheck(meta_path, pr, cutoff, worktree, branch, base, gh_pr, proof):
    try:
        registrations = read_registrations(meta_path)
    except FileNotFoundError:
        return "registration_changed"
    rows = with_round_states([entry for entry in registrations if entry[0]["pr"] == pr], gc=True)
    if not rows:
        return "registration_changed"
    row = rows[0]
    if (row["worktree"], row["branch"], row["base"], str(row["gh_pr"] or "")) != (worktree, branch, base, gh_pr):
        return "registration_changed"
    reason = gc_ledger_reason(row, cutoff)
    if not reason and proof == "no_commits" and not row["_has_completed_round"]:
        return "never_dispatched"
    return reason


def listing(issues_home: str) -> int:
    rows = []
    thread_rows = []
    for name in sorted(os.listdir(issues_home)):
        issue_dir = os.path.join(issues_home, name)
        meta_path = os.path.join(issue_dir, "meta.json")
        if not os.path.isfile(meta_path):
            continue
        meta = json.load(open(meta_path, encoding="utf-8"))
        prs = meta.get("prs") or {}
        default_pr = meta.get("default_pr")
        selected_pr = prs.get(default_pr) if default_pr else None
        if selected_pr is None and len(prs) == 1:
            selected_pr = next(iter(prs.values()))
        selected_pr = selected_pr or {}
        if prs:
            branch = selected_pr.get("branch") or "—"
            base = selected_pr.get("base") or "—"
            worktree = selected_pr.get("worktree") or ""
        else:
            branch = meta.get("branch") or "—"
            base = meta.get("base") or "—"
            worktree = meta.get("worktree") or ""
        runs = sorted({re.sub(r"\.cancelled$", ".jsonl", f) for f in os.listdir(issue_dir)
                       if re.fullmatch(r"run-\d+\.(?:jsonl|cancelled)", f)})
        cost = 0.0
        cx_tokens = 0
        claude_tokens = 0
        engines = []
        last = "—"
        check = "—"
        for run in runs:
            stem = os.path.join(issue_dir, run[:-len(".jsonl")])
            check = check_result(stem)
            if os.path.isfile(stem + ".cancelled"):
                engines.append("-")
                last = "CANCELLED: " + open(stem + ".cancelled", encoding="utf-8", errors="replace").read().strip()[:40]
                continue
            events = load(os.path.join(issue_dir, run))
            if not events:
                engines.append("?")
                last = "RUNNING?"
                continue
            state = scan(events)
            if state["engine"] == "appserver":
                cx_tokens += state["tokens"]
            elif state["engine"] == "claude":
                claude_tokens += state["tokens"]
                cost += state["cost"]
            else:
                cost += state["cost"]
            engines.append({"appserver": "a", "pi": "p", "claude": "l", "antigravity": "g"}.get(state["engine"], "?"))
            last = "ok" if state["settled"] and not state["errors"] else "CHECK"
        spend = f"${cost:.3f}" if cost else ""
        if cx_tokens:
            spend += (" +" if spend else "") + f"{cx_tokens // 1000}k tok"
        if claude_tokens:
            spend += (" +" if spend else "") + f"{claude_tokens // 1000}k claude tok"
        rows.append((name, branch, base, meta.get("gh_issue", "—"), "".join(engines) or "—",
                     spend or "—", check, last, "有" if os.path.isdir(worktree) else "已清理"))
        threads = meta.get("threads") or {}
        parts = [f"{name}[{t.get('role', '?')}/{t.get('engine', '?')}×{len(t.get('runs') or [])}]"
                 for name, t in threads.items()]
        thread_rows.append(f"  {name:16} 分支 {branch:40} 线程: {' '.join(parts) or '（无）'}")
    if not rows:
        print("（没有登记的 issue）")
        return 0
    header = ("issue", "branch", "base", "gh", "runs(a/p/l)", "spend", "check", "last", "worktree")
    widths = [max(len(str(r[i])) for r in ([header] + rows)) for i in range(len(header))]
    line = lambda r: "  ".join(str(r[i]).ljust(widths[i]) for i in range(len(header)))
    print(line(header))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print(line(row))
    print("\nruns 列每字符代表一轮: a=codex app-server, p=pi, l=claude, g=antigravity, ?=未知（按轮次顺序）")
    print("codex 走 ChatGPT 订阅额度，没有美元成本，只计 token。")
    print("\n--- 票 → 线程（角色 / 引擎 / 轮次）---")
    print("\n".join(thread_rows))
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    if argv and argv[0] == "--list-all":
        ledgers = list(repo_ledgers(Path(argv[1])))
        if not ledgers:
            print("（没有登记的 issue）")
        for ledger in ledgers:
            print(f"\n=== {ledger.parents[1].name} / {ledger.name} ===")
            listing(str(ledger))
        sys.exit(0)
    if argv and argv[0] == "--worktree-index":
        print(json.dumps(worktree_index(Path(argv[1]), *argv[2:]), ensure_ascii=False))
        sys.exit(0)
    if argv and argv[0] == "--gc-index":
        gc_index(Path(argv[1]), argv[2], float(argv[3]), argv[4] == "1")
        sys.exit(0)
    if argv and argv[0] == "--gc-owners":
        print(gc_owners(Path(argv[1]), Path(argv[2]), *argv[3:]))
        sys.exit(0)
    if argv and argv[0] == "--directory-id":
        identity = directory_id(optional_stat(argv[1]))
        if identity:
            print(identity)
        sys.exit(0)
    if argv and argv[0] == "--gc-recheck":
        print(gc_recheck(Path(argv[1]), argv[2], float(argv[3]), *argv[4:]))
        sys.exit(0)
    engine = None
    role = None
    for flag in ("--engine", "--role"):
        if flag in argv:
            i = argv.index(flag)
            value = argv[i + 1]
            del argv[i:i + 2]
            if flag == "--engine":
                engine = value
            else:
                role = value
    if len(argv) >= 2 and argv[0] == "--list":
        sys.exit(listing(argv[1]))
    if len(argv) >= 2 and argv[0] == "--final":
        print(scan(load(argv[1]), engine)["final"])
        sys.exit(0)
    if len(argv) >= 2 and argv[0] == "--tail":
        import argparse
        parser = argparse.ArgumentParser(description="按需读取执行记录")
        parser.add_argument("path")
        parser.add_argument("count", nargs="?", type=int, default=20)
        parser.add_argument("--verbose", action="store_true")
        parser.add_argument("--skip", type=int, default=0)
        parser.add_argument("--max-chars", type=int, default=16000)
        args = parser.parse_args(argv[1:])
        if args.count <= 0 or args.skip < 0 or args.max_chars <= 0:
            parser.error("条数和 max-chars 必须大于 0，skip 必须非负")
        sys.exit(tail(args.path, args.count, engine, args.verbose, args.skip, args.max_chars))
    if len(argv) >= 6 and argv[0] == "--progress":
        for line in progress(argv[1], argv[2], argv[3], argv[4], int(argv[5]),
                             float(argv[6]) if len(argv) > 6 else None, engine):
            print(line)
        sys.exit(0)
    if not argv:
        print(
            "用法: summarize.py [--engine appserver|pi|claude|antigravity] [--role closeout] <run.jsonl> [run.stderr] [run.last.md]\n"
            "      summarize.py --list <issues-dir>\n"
            "      summarize.py --final <run.jsonl>    # 只吐交付报告\n"
            "      summarize.py --tail <run.jsonl> [N] # 最近 N 个 item 级事件\n"
            "      summarize.py --progress <run.jsonl> <state.json> <label> <status> <seconds> [now]",
            file=sys.stderr,
        )
        sys.exit(2)
    sys.exit(report(argv[0], argv[1] if len(argv) > 1 else None, argv[2] if len(argv) > 2 else None, engine, role))
