#!/usr/bin/env python3
"""Antigravity CLI（agy）事件解析。ACP 轮次以 transport=acp 区分，按 prompt 计量。

print jsonl 里每行要么是 agy 的 NDJSON（顶层 ``event`` = init / step_update / result），
要么是桥补的 ``{"_foreman": ...}`` 账本事件。
"""
from __future__ import annotations

import hashlib
import json

EVENT_KINDS = {"init", "step_update", "result"}
WRITE_TOOLS = {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content", "sed_file"}


def _text(value, limit=600):
    out = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)).strip()
    return out if len(out) <= limit else out[:limit] + f"…(+{len(out) - limit})"


def _marker(events):
    first = (events[0].get("_foreman") if events else None)
    return first if isinstance(first, dict) else {}


def is_antigravity(events):
    """首行 foreman 标记声明 antigravity，或任一行有 agy 的顶层 event 字段。"""
    if _marker(events).get("engine") == "antigravity":
        return True
    return any(isinstance(e, dict) and isinstance(e.get("event"), str) and e["event"] in EVENT_KINDS for e in events)


def _step(event):
    step = event.get("step_update")
    return step if isinstance(step, dict) else {}


def _params(step):
    params = (step.get("tool_info") or {}).get("parameters")
    return params if isinstance(params, dict) else {}


def scan_antigravity(events, state, probe_forbidden, role=None):
    """把一个 agy run 的事件归并进调用方提供的 blank_state。"""
    marker = _marker(events)
    state["engine"] = "antigravity"
    state["id"] = marker.get("conversation_id")
    state["model"] = marker.get("model")
    state["permission_mode"] = marker.get("permission_mode")
    state["cwd"] = marker.get("cwd")
    state["work_dir"] = marker.get("work_dir")
    state["writable_roots"] = marker.get("writable_roots") or []
    state["antigravity_meta"] = {"marker": marker, "turn_summary": {}, "denied_actions": [], "usage_basis": "session_cumulative"}
    role = role or marker.get("role")
    meta = state["antigravity_meta"]
    if marker.get("transport") == "acp":
        return scan_acp(events, state, meta)
    seen_tools, texts, order, response = set(), {}, [], None
    attempt_errors = 0  # 本次尝试开始时 state["errors"] 的长度；被自动重试掉的尝试，它的失败不算阻塞

    for event in events:
        fm = event.get("_foreman")
        if isinstance(fm, dict):
            if fm.get("type") == "attempt":
                attempt_errors = len(state["errors"])
            elif fm.get("type") == "retry":
                del state["errors"][attempt_errors:]
                response, state["settled"] = None, False
                meta.setdefault("retries", []).append(fm)
            elif fm.get("type") == "turn_summary":
                meta["turn_summary"] = fm
                state["status"] = fm.get("subtype") or state.get("status")
                state["id"] = fm.get("conversation_id") or state.get("id")
                if fm.get("rc") not in (0, None):
                    state["errors"].append(f"foreman 判定失败 rc={fm.get('rc')} {fm.get('subtype') or ''}: "
                                           + _text(fm.get("terminal_reason") or "—", 800))
                if fm.get("rc") == 4:  # 引擎不可用（认证 / 额度 / 瞬时失败重试用尽），横幅同 claude / codex
                    state["engine_down"] = "antigravity 不可用（" + _text(fm.get("terminal_reason") or "—", 300) + "）"
                    state["notices"].insert(0, "⛔ ENGINE_DOWN " + state["engine_down"] + "：告知用户该执行器暂时不可用；不要自行重试或换账号")
                elif fm.get("retries"):
                    state["notices"].append(f"agy 启动期瞬时失败，已自动重试 {len(fm['retries'])} 次："
                                            + "；".join(_text(r, 120) for r in fm["retries"]))
            continue
        kind = event.get("event")
        if kind == "init":
            init = event.get("init") or {}
            state["id"] = event.get("conversation_id") or state["id"]
            state["model"] = init.get("model") or state["model"]
        elif kind == "step_update":
            step = _step(event)
            key = (step.get("conversation_id"), step.get("step_index"))
            if step.get("step_type") == "agent_response" and step.get("text_delta"):
                if key not in texts:
                    order.append(key)
                texts[key] = texts.get(key, "") + str(step["text_delta"])
            elif step.get("step_type") == "tool":
                name = step.get("tool_name") or "?"
                params = _params(step)
                if key not in seen_tools:
                    seen_tools.add(key)
                    state["tool_calls"] += 1
                    if name == "run_command":
                        command = str(params.get("CommandLine") or "")
                        probe_forbidden(state, command, _text(command, 300), role)
                    elif name in WRITE_TOOLS and params.get("Path"):
                        state["files"].append(("尝试写入", params["Path"]))
                if step.get("state") == "ERROR":
                    error = (step.get("tool_info") or {}).get("error") or {}
                    state["tool_errors"].append((name, _text(error.get("message") or "(无错误正文)")))
        elif kind == "result":
            res = event.get("result") or {}
            response = res
            state["settled"] = True
            state["turns"] = res.get("num_turns") or state["turns"]
            state["id"] = res.get("conversation_id") or state["id"]
            usage = res.get("usage") or {}
            for field, name in (("in_tokens", "input_tokens"), ("out_tokens", "output_tokens"),
                                ("cached_tokens", "cache_read_tokens"), ("tokens", "total_tokens")):
                state[field] = int(usage.get(name) or 0)  # 会话累计值，覆盖而非累加
            meta["thinking_tokens"] = int(usage.get("thinking_tokens") or 0)
            denied = res.get("denied_actions") or []
            meta["denied_actions"] = denied if isinstance(denied, list) else [denied]
            if res.get("status") != "SUCCESS" or res.get("finished_reason"):
                state["errors"].append(f"result status={res.get('status')} finished_reason={res.get('finished_reason') or '—'}: "
                                       + _text(res.get("error") or "—", 800))
            elif not res.get("conversation_id"):
                state["errors"].append("result.conversation_id 为空")

    final = (response or {}).get("response")
    if not (isinstance(final, str) and final.strip()):
        final = next((texts[k] for k in reversed(order) if texts[k].strip()), "")
    state["final"] = (final or "").strip()
    if meta["turn_summary"].get("rc") not in (0, None):
        state["final"] = ""  # foreman 判失败的轮次不把 agy 的 response 当交付报告；report 回落到带失败原因的 last.md
    return state


def denied_summary(denied):
    return "、".join(f"{d.get('display_name') or d.get('action') or '?'}({d.get('action') or '?'})"
                    if isinstance(d, dict) else str(d) for d in denied)


def event_rows(events):
    """tail / wait 进展用的一行事件摘要。"""
    if _marker(events).get("transport") == "acp":
        return [f"[{e.get('acp', 'turn_summary')}] {_text(e.get('_foreman', e), 300)}" for e in events[1:]]
    rows, texts = [], {}
    for event in events:
        fm = event.get("_foreman")
        if isinstance(fm, dict):
            if fm.get("type") == "turn_summary":
                rows.append(f"[turn_summary] rc={fm.get('rc')} subtype={fm.get('subtype')} terminal={fm.get('terminal_reason') or '—'}")
            elif fm.get("type") == "attempt" and fm.get("attempt", 1) > 1:
                rows.append(f"[attempt {fm.get('attempt')}]")
            elif fm.get("type") == "retry":
                rows.append(f"[retry] attempt={fm.get('attempt')} wait={fm.get('wait_s')}s reason={_text(fm.get('reason') or '—', 160)}")
            continue
        kind = event.get("event")
        if kind == "init":
            rows.append(f"[init] model={(event.get('init') or {}).get('model')}")
        elif kind == "step_update":
            step = _step(event)
            key = (step.get("conversation_id"), step.get("step_index"))
            if step.get("step_type") == "agent_response":
                texts[key] = texts.get(key, "") + str(step.get("text_delta") or "")
                if step.get("state") == "DONE" and texts[key].strip():
                    rows.append("💬 " + _text(texts[key], 240))
            elif step.get("step_type") == "tool" and step.get("state") in ("ACTIVE", "ERROR"):
                params = _params(step)
                arg = params.get("CommandLine") or params.get("Path") or ""
                if step["state"] == "ERROR":
                    arg = _text((step.get("tool_info") or {}).get("error") or {}, 160)
                rows.append(f"[{step.get('tool_name') or 'tool'} {step['state']}] {_text(arg, 200)}")
        elif kind == "result":
            res = event.get("result") or {}
            rows.append(f"[result] {res.get('status')} {res.get('finished_reason') or ''}"
                        + (f" denied={denied_summary(res['denied_actions'])}" if res.get("denied_actions") else ""))
    return rows


USAGE = ("inputTokens", "outputTokens", "cachedReadTokens", "cachedWriteTokens", "thoughtTokens", "totalTokens")


def acp_target(tool):
    """同一目标可关联，不在权限回执中复制命令、参数或文件内容。"""
    for args in (tool.get("args"), tool.get("rawInput")):
        for key in ("CommandLine", "Path"):
            if isinstance(args, dict) and isinstance(args.get(key), str):
                return key + "#" + hashlib.sha256(args[key].encode()).hexdigest()[:12]


def acp_tool(u, probe):
    """仅保留动作事实。命令原文在内存中跑共用探针。"""
    facts = {k: u[k] for k in ("name", "kind", "status") if u.get(k)}
    facts["target"] = acp_target(u)
    args = {**(u.get("rawInput") or {}), **(u.get("args") or {})}
    if isinstance(args.get("BypassSandbox"), bool):
        facts["BypassSandbox"] = args["BypassSandbox"]
    if args.get("CommandLine"):
        hit = {"forbidden": []}
        probe(hit, args["CommandLine"], None)
        facts["hits"] = [label for label, _ in hit["forbidden"]]
    output = u.get("rawOutput")
    if isinstance(output, dict) and type(output.get("exit_code")) is int:
        facts["exit_code"] = output["exit_code"]
    paths = [d.get("path") for d in u.get("content", []) if d.get("type") == "diff"]
    paths += [loc.get("path") for loc in u.get("locations", [])] + [args.get("Path")]
    facts["paths"] = [p for p in paths if isinstance(p, str) and p]
    return facts


def select_report(messages, tools, marker, prompt_boundary, work_boundary):
    """只在最近一次工作之后取答复。消息首块决定范围，工具终态不能移动范围。"""
    answers = [m for m in messages.values() if m["first"] > prompt_boundary and m["text"].strip()]
    candidates = [m for m in answers if m["first"] > work_boundary]

    def marked(m):
        return marker and any(line.strip() == marker for line in m["text"].splitlines())

    crossed = {}
    for tid, t in tools.items():
        if t.get("name") != "run_command" and t.get("kind") != "execute":
            continue
        before = [m for m in answers if t["first"] < m["first"] < t.get("end", float("inf"))]
        if before:
            crossed[tid] = before[-1]
    if len(crossed) > 1:
        return dict(rc=1, reason="multiple_background")
    if not candidates:
        return dict(rc=1, reason="no_answer")
    latest = candidates[-1]
    if crossed:
        tid, answer = next(iter(crossed.items()))
        end = tools[tid].get("end")
        if not end or answer["last"] > end:
            return dict(rc=1, reason="ambiguous_background")
        after = [m for m in candidates if m["first"] > end]
        if answer["first"] > work_boundary and marked(answer) and not any(map(marked, after)):
            return dict(rc=0, reason="before_completion", messageId=answer["messageId"],
                        background=tid, notes=[m["messageId"] for m in after])
    if not marked(latest):
        return dict(rc=6, reason="no_report", messageId=latest["messageId"])
    return dict(rc=0, reason="latest", messageId=latest["messageId"])


def scan_acp(events, state, meta):
    """一份账本只允许一个 session。在线与回放共用计算，缺最终回执不发布交付。"""
    messages, tools, prompts, replies, permissions = {}, {}, {}, {}, []
    meta.update(usage_basis="per_prompt", messages=messages, tools=tools, permissions=permissions,
                prompts=prompts, replies=replies)
    meta.update(target_model=state["model"], late_tools=[], unattributed=[])
    state["model"] = None
    prompt_boundary = work_boundary = 0
    pending = {}
    for e in events[1:]:
        kind, rid = e.get("acp"), e.get("id")
        if "_foreman" in e:
            if e["_foreman"].get("type") == "turn_summary":
                meta["turn_summary"] = e["_foreman"]
            continue
        seq = e["rx"]
        if kind == "session":
            state["id"] = state["id"] or e["sessionId"]
        if e.get("sessionId") != state["id"]:
            state["errors"].append("foreign_session")
            if kind not in ("permission", "question"):
                continue
        if kind == "config":
            state["model"] = e["actual"].get("model")
            state["permission_mode"] = e["actual"].get("mode")
            state["effort"] = e["actual"].get("thought_level")
        elif kind == "prompt":
            prompts[rid] = prompt_boundary = e["boundary"]
        elif kind == "reply":
            if rid not in prompts or replies.setdefault(rid, e) != e:
                state["errors"].append("unexpected_reply")
        elif kind == "unattributed":
            meta["unattributed"].append(e)
            state["errors"].append("归属未核")
        elif kind == "late_tool":
            meta["late_tools"].append(e)
        elif kind == "message":
            mid = e["messageId"]
            m = messages.setdefault(mid, dict(first=seq, messageId=mid, text=""))
            m["text"] += e["text"]
            m["last"] = seq
        elif kind == "tool":
            tid = e["toolCallId"]
            if tid not in tools:
                tools[tid] = dict(first=seq, paths=[], hits=[])
                work_boundary = seq
            t = tools[tid]
            for key in ("paths", "hits"):
                t[key] = list(dict.fromkeys(t[key] + e.get(key, [])))
            if "end" in t and e.get("status") in ("completed", "failed") and t["status"] != e["status"]:
                state["errors"].append("conflicting_terminal")
            for key in ("name", "kind", "target", "BypassSandbox", "exit_code"):
                if e.get(key) is not None:
                    if key in t and t[key] != e[key]:
                        state["errors"].append("conflicting_tool")
                    t[key] = e[key]
            if e.get("status") and "end" not in t:
                t["status"] = e["status"]
            if e.get("status") in ("completed", "failed"):
                t.setdefault("end", seq)
        elif kind in ("permission", "question"):
            if rid in pending:
                state["errors"].append("missing_response")
            pending[rid] = e.copy()
            if kind == "permission":
                permissions.append(pending[rid])
            else:
                state["questions"].append(pending[rid])
                work_boundary = seq
        elif kind == "form" and rid in pending:
            pending[rid]["state"] = e["state"]
        elif kind == "response" and rid in pending:
            pending.pop(rid).update(choice=e["choice"], sent=e["sent"])
            if not e["sent"]:
                state["errors"].append("response_not_sent")
        elif kind == "thinking":
            work_boundary = seq
        elif kind == "protocol_error":
            state["errors"].append(f"{e['phase']} {e['reason']}")
        elif kind == "rpc_error":
            state["errors"].append(f"{e['method']} id={rid!r} code={e['code']}")

    state["tool_calls"] = len(tools)
    for tid, t in tools.items():
        state["forbidden"].extend((label, tid) for label in t["hits"])
        if t.get("status") == "failed" or t.get("exit_code") not in (None, 0):
            state["tool_errors"].append((tid, f"{t.get('status')} exit={t.get('exit_code')}"))
        if t.get("kind") == "edit" or t.get("name") in WRITE_TOOLS:
            state["files"].extend(("尝试写入", path) for path in t["paths"])
    usage = meta["usage"] = {k: sum(r["usage"].get(k, 0) for r in replies.values()) for k in USAGE}
    meta["incomplete"] = [i for i in prompts if not all(k in replies.get(i, {}).get("usage", {}) for k in USAGE)]
    state.update(in_tokens=usage["inputTokens"], out_tokens=usage["outputTokens"],
                 cached_tokens=usage["cachedReadTokens"], tokens=usage["totalTokens"])
    state["settled"] = bool(prompts and not pending and prompts.keys() == replies.keys()
                            and all(r["stopReason"] == "end_turn" for r in replies.values()) and not state["errors"])
    if state["settled"]:
        decision = select_report(messages, tools, meta["marker"].get("report_marker"), prompt_boundary, work_boundary)
    else:
        decision = dict(rc=1, reason="unattributed_message" if meta["unattributed"] else "unsettled")
    meta["decision"] = decision
    summary = meta["turn_summary"]
    state["status"] = summary.get("reason")
    if summary.get("rc") == decision["rc"] == 0 and summary.get("messageId") == decision["messageId"]:
        state["final"] = summary.get("cleanup_note", "") + messages[decision["messageId"]]["text"]
    elif summary:
        if summary.get("cleanup_note"):
            state["notices"].append(summary["cleanup_note"].strip())
        state["errors"].append(f"ACP rc={summary.get('rc')} {state['status']} / {decision['reason']}")
    return state
