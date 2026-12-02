#!/usr/bin/env python3
"""Antigravity CLI（agy）stream-json 事件的纯函数解析。

jsonl 里每行要么是 agy 的 NDJSON（顶层 ``event`` = init / step_update / result），
要么是桥补的 ``{"_foreman": ...}`` 账本事件。
"""
from __future__ import annotations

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

