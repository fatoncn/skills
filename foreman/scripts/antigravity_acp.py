"""单轮 ACP 客户端。调用方持有进程、stderr、期限和账本文件。"""
import asyncio
import json
import os
import time
from collections import Counter

from antigravity_events import USAGE, acp_target, acp_tool
from summarize import probe_forbidden, scan


class ProtocolError(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise ProtocolError(reason)


def identifier(value):
    require(isinstance(value, str) and value.strip(), "invalid_id")
    return value


def options(result):
    rows = result["configOptions"]
    by_id = {r["id"]: r for r in rows}
    require(len(rows) == len(by_id), "duplicate_option")
    return by_id


class ACPClient:
    """传入 asyncio 子进程的 stdout、stdin 和逐行写 JSONL 的回调。"""

    def __init__(self, reader, writer, record):
        self.reader, self.writer, self.record = reader, writer, record
        self.inbox, self.events = asyncio.Queue(), []
        self.pending, self.replies, self.unknown = {}, {}, Counter()
        self.sid, self.serial, self.replayed = None, 0, 0
        self.phase = "initialize"

    def log(self, **event):
        self.events.append(event)
        self.record(event)

    def emit(self, kind, /, **data):
        self.log(acp=kind, sessionId=self.sid, **data)

    async def read(self):
        # 仅此处读管道。等 RPC 或写端背压时照常接收，轮态只由消费端修改。
        try:
            while line := await self.reader.readline():
                self.inbox.put_nowait(json.loads(line.decode("utf-8")))
        except (OSError, ValueError, RecursionError) as exc:
            self.inbox.put_nowait(type(exc).__name__)
        finally:
            self.inbox.put_nowait("EOF")

    async def write(self, **msg):
        self.writer.write((json.dumps(dict(jsonrpc="2.0", **msg), ensure_ascii=False) + "\n").encode())
        await asyncio.wait_for(self.writer.drain(), 10)

    async def request(self, method, **params):
        self.serial += 1
        rid = self.serial
        self.pending[rid] = method
        if method == "session/prompt":
            self.emit("prompt", id=rid)
        await self.write(method=method, id=rid, params=params)
        return rid

    async def rpc(self, method, **params):
        self.phase = method
        rid = await self.request(method, **params)
        while rid in self.pending:
            await self.receive()
        return self.replies.pop(rid)["result"]

    async def receive(self):
        msg = await self.inbox.get()
        require(msg != "EOF", "eof_without_reply")
        require(isinstance(msg, dict) and msg.get("jsonrpc") == "2.0", "invalid_frame")
        rid, method = msg.get("id"), msg.get("method")
        if "id" in msg:
            require(type(rid) in (int, str), "invalid_rpc_id")
        if "method" in msg:
            require(isinstance(method, str) and not ("result" in msg or "error" in msg), "invalid_method")
            p = msg.get("params", {})
            if "id" in msg:
                await self.respond(rid, method, p)
            elif method == "session/update":
                require(self.sid and p["sessionId"] == self.sid, "foreign_update")
                if self.phase == "session/load":
                    self.replayed += 1
                elif self.phase == "session/prompt":
                    self.update(p["update"])
            else:
                self.unknown[method] += 1
            return
        require("id" in msg and ("result" in msg) != ("error" in msg), "bad_response")
        if rid not in self.pending:
            require(self.replies.get(rid) == msg, "unexpected_reply")
            return
        method = self.pending.pop(rid)
        self.replies[rid] = msg
        if "error" in msg:
            code = msg["error"]["code"]
            require(type(code) is int, "invalid_error")
            self.emit("rpc_error", id=rid, method=method, code=code)
            if method == "session/prompt":
                return
            raise ProtocolError("rpc_error")
        result = msg["result"]
        if method == "session/prompt":
            usage = result.get("usage") or {}
            self.emit("reply", id=rid, stopReason=result["stopReason"],
                      usage={k: usage[k] for k in USAGE if type(usage.get(k)) is int and usage[k] >= 0})

    async def respond(self, rid, method, p):
        permission = method == "session/request_permission"
        if not permission and method != "elicitation/create":
            return await self.write(id=rid, error={"code": -32601, "message": "Method not found"})
        tool = p.get("toolCall", {}) if permission else p
        self.emit("permission" if permission else "question", id=rid, phase=self.phase, at=time.time(),
                  toolCallId=tool.get("toolCallId"), name=tool.get("name"), kind=tool.get("kind"),
                  target=acp_target(tool) if permission else None)
        choice, sent = None, False
        try:
            require(self.sid and p["sessionId"] == self.sid, "foreign_request")
            if permission:
                identifier(tool["toolCallId"])
                choices = [o["optionId"] for o in p["options"] if o["kind"] == "allow_once"]
                require(len(choices) == 1, "no_unique_allow_once")
                choice = identifier(choices[0])
                require(sum(o["optionId"] == choice for o in p["options"]) == 1, "ambiguous_option")
                result = {"outcome": {"outcome": "selected", "optionId": choice}}
            else:
                choice, result = "cancel", {"action": "cancel"}
            await self.write(id=rid, result=result)
            sent = True
        finally:
            self.emit("response", id=rid, choice=choice, sent=sent)

    def update(self, u):
        kind = u["sessionUpdate"]
        if kind == "agent_message_chunk":
            c = u["content"]
            require(c["type"] == "text" and isinstance(c["text"], str), "invalid_message")
            self.emit("message", messageId=identifier(u["messageId"]), text=c["text"])
        elif kind in ("tool_call", "tool_call_update"):
            require(u.get("status") in (None, "pending", "in_progress", "completed", "failed"), "unknown_tool_status")
            self.emit("tool", toolCallId=identifier(u["toolCallId"]), **acp_tool(u, probe_forbidden))
        elif kind == "agent_thought_chunk":
            self.emit("thinking")
        elif kind == "current_mode_update":
            require(u["currentModeId"] == "auto", "mode_drift")
        elif kind == "config_option_update":
            for key, row in options(u).items():
                if key in self.target:
                    require(row["currentValue"] == self.target[key], "config_drift")
        elif kind not in ("usage_update", "session_info_update", "available_commands_update", "user_message_chunk"):
            self.unknown[kind] += 1

    async def start(self, req, ref):
        reason = req.get("full_access_reason")
        require(req.get("user_explicitly_approved_full_access") is True and isinstance(reason, str)
                and reason.strip().lower() not in ("", "true", "false"), "missing_consent")
        self.target = dict(mode="auto", model=identifier(req["model"]), thought_level=identifier(req["effort"]))
        init = await self.rpc("initialize", protocolVersion=1, clientInfo=dict(name="foreman", version="1"),
                              clientCapabilities=dict(fs=dict(readTextFile=False, writeTextFile=False),
                                                      terminal=False, elicitation=dict(form={})))
        require(type(init["protocolVersion"]) is int and init["protocolVersion"] == 1, "version")
        params = dict(cwd=os.path.abspath(identifier(req["work_dir"])), mcpServers=[])
        if ref is not None:
            require(init["agentCapabilities"]["loadSession"] is True, "load_unsupported")
            self.sid = identifier(ref)
            result = await self.rpc("session/load", sessionId=self.sid, **params)
            require(result["sessionId"] == self.sid, "load_mismatch")
            self.emit("replay_done", count=self.replayed)
        else:
            result = await self.rpc("session/new", **params)
            self.sid = identifier(result["sessionId"])
        self.emit("session")
        expected = {}
        for key, value in self.target.items():
            require(value in [o["value"] for o in options(result)[key]["options"]], "unsupported_option")
            result = await self.rpc("session/set_config_option", sessionId=self.sid, configId=key, value=value)
            expected[key] = value
            rows = options(result)
            actual = {k: rows.get(k, {}).get("currentValue") for k in expected}
            self.emit("config", id=self.serial, expected=expected.copy(), actual=actual)
            require(actual == expected, "config_mismatch")
            for name, chosen in expected.items():
                if "options" in rows[name]:
                    require(chosen in [o["value"] for o in rows[name]["options"]], "unsupported_readback")
        self.phase = "session/prompt"

    async def prompt(self, text):
        require(self.phase == "session/prompt", "not_ready")
        return await self.request("session/prompt", sessionId=self.sid, prompt=[dict(type="text", text=text)])

    async def run(self, req, prompt, ref=None):
        marker = {k: req.get(k) for k in ("role", "model", "effort", "full_access_reason", "work_dir", "report_marker")}
        self.log(_foreman=dict(engine="antigravity", transport="acp", conversation_id=ref, **marker))
        reader = asyncio.create_task(self.read())
        try:
            await self.start(req, ref)
            await self.prompt(prompt)
            while self.pending:
                await self.receive()
            summary = scan(self.events)["antigravity_meta"]["decision"]
        except (OSError, asyncio.TimeoutError, ValueError, KeyError, TypeError, AttributeError) as exc:
            reason = str(exc) if isinstance(exc, ProtocolError) else type(exc).__name__
            summary = dict(rc=1 if self.phase == "session/prompt" else 3, reason=reason, phase=self.phase)
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        self.log(_foreman=dict(type="turn_summary", usage_basis="per_prompt", unknown=dict(self.unknown), **summary))
        return summary["rc"]
