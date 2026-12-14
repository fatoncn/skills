"""单轮 ACP 客户端。调用方持有进程、stderr、期限和账本文件。"""
import asyncio
import hashlib
import json
import os
import time
from collections import Counter

from antigravity_events import USAGE, acp_target, acp_tool
from summarize import probe_forbidden, scan

FRAME_LIMIT = 16 * 1024 * 1024
EOF = object()


async def open_acp(*argv, **kwargs):
    """进程所有者传入命令和 stderr 等选项。"""
    return await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE,
                                                stdout=asyncio.subprocess.PIPE, limit=FRAME_LIMIT, **kwargs)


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
        self.received = self.rx = 0
        self.loading_after = self.configured_at = self.first_prompt = None
        self.terminal = self.early_text = self.cancelling = False
        self.rpc_message = ""
        self.stopped = lambda: False
        self.check_startup = lambda: None
        self.results = {}  # 同步 RPC 取走结果后，replies 只保留本轮去重摘要

    def log(self, **event):
        self.events.append(event)
        self.record(event)

    def emit(self, kind, /, **data):
        self.log(acp=kind, rx=self.rx, sessionId=data.pop("sessionId", self.sid), **data)

    def enqueue(self, msg):
        self.received += 1
        self.inbox.put_nowait((self.received, msg))

    async def read(self):
        # 分块组行，调用方注入默认 64 KiB 的 StreamReader 时也按同一字节上限执行。
        line = bytearray()
        try:
            while chunk := await self.reader.read(65536):
                parts = chunk.split(b"\n")
                for i, part in enumerate(parts):
                    require(len(line) + len(part) <= FRAME_LIMIT, "frame_too_large")
                    line.extend(part)
                    if i < len(parts) - 1:
                        self.enqueue(json.loads(line.decode("utf-8")))
                        line.clear()
            require(not line, "incomplete_frame")
        except ProtocolError as exc:
            self.enqueue(exc)
        except (OSError, ValueError, RecursionError):
            self.enqueue(ProtocolError("invalid_frame"))
        self.enqueue(EOF)

    async def drain_received(self):
        """不等待新帧。首发、结算和进程排空共用同一个消费端。"""
        failure = None
        while not self.inbox.empty():
            try:
                await self.receive()
            except ProtocolError as exc:
                if not self.terminal:
                    raise
                failure = failure or exc  # 终态冲突不丢弃队列中其余回执和工具记录
        if failure:
            raise failure
        require(not self.early_text, "pre_prompt_message")

    async def write(self, **msg):
        self.writer.write((json.dumps(dict(jsonrpc="2.0", **msg), ensure_ascii=False) + "\n").encode())
        await asyncio.wait_for(self.writer.drain(), 10)

    async def request(self, method, **params):
        self.serial += 1
        rid = self.serial
        self.pending[rid] = method, self.received
        if method == "session/prompt":
            if self.first_prompt is None:
                self.first_prompt = self.received
            self.emit("prompt", id=rid, boundary=self.received)
        await self.write(method=method, id=rid, params=params)
        return rid

    async def rpc(self, method, **params):
        async with asyncio.timeout(None if method == "session/load" else 30):
            return await self._rpc(method, params)

    async def _rpc(self, method, params):
        self.phase = method
        rid = await self.request(method, **params)
        while rid in self.pending:
            await self.receive()
            if self.early_text:
                await self.drain_received()  # 保留同批正文，不再等待配置回包
        return self.results.pop(rid)

    async def receive(self):
        self.rx, msg = await self.inbox.get()
        try:
            await self.handle_frame(msg)
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ProtocolError("invalid_structure") from exc

    async def handle_frame(self, msg):
        if isinstance(msg, ProtocolError):
            raise msg
        if msg is EOF:
            return require(self.terminal, "eof_without_reply")
        require(isinstance(msg, dict) and msg.get("jsonrpc") == "2.0", "invalid_frame")
        rid, method = msg.get("id"), msg.get("method")
        if "id" in msg:
            require(type(rid) in (int, str), "invalid_rpc_id")
        if "method" in msg:
            require(isinstance(method, str) and not ("result" in msg or "error" in msg), "invalid_method")
            p = msg.get("params", {})
            if "id" in msg and method in ("session/request_permission", "elicitation/create"):
                return await self.respond(rid, method, p)
            require(p.get("sessionId", self.sid) == self.sid, "foreign_update")
            if "id" in msg:
                return await self.write(id=rid, error={"code": -32601, "message": "Method not found"})
            if method == "session/update":
                require(self.sid and "sessionId" in p, "foreign_update")
                if self.loading_after is not None and self.rx > self.loading_after:
                    self.replayed += 1
                elif self.first_prompt is not None and self.rx > self.first_prompt:
                    self.update(p["update"])
                elif p["update"]["sessionUpdate"] == "agent_message_chunk":
                    self.early_text = True
                    self.update(p["update"])
                elif self.configured_at is not None and self.rx > self.configured_at:
                    if p["update"]["sessionUpdate"] in ("current_mode_update", "config_option_update"):
                        self.update(p["update"])
            else:
                self.unknown[method] += 1
            return
        require("id" in msg and ("result" in msg) != ("error" in msg), "bad_response")
        digest = hashlib.sha256(json.dumps(msg, sort_keys=True, separators=(",", ":")).encode()).digest()
        if rid not in self.pending:
            require(self.replies.get(rid) == digest, "unexpected_reply")
            return
        method, boundary = self.pending.pop(rid)
        require(self.rx > boundary, "premature_reply")
        self.replies[rid] = digest
        if self.cancelling and method == "session/prompt" and not self.pending:
            self.terminal = True
        if "error" in msg:
            code = msg["error"]["code"]
            require(type(code) is int, "invalid_error")
            self.rpc_message = str(msg["error"].get("message") or "")
            self.emit("rpc_error", id=rid, method=method, code=code)
            if method == "session/prompt":
                return
            raise ProtocolError("rpc_error")
        result = msg["result"]
        if method != "session/prompt":
            self.results[rid] = result
        else:
            usage = result.get("usage") or {}
            self.emit("reply", id=rid, stopReason=result["stopReason"],
                      usage={k: usage[k] for k in USAGE if type(usage.get(k)) is int and usage[k] >= 0})

    async def respond(self, rid, method, p):
        permission = method == "session/request_permission"
        tool = p.get("toolCall", {}) if permission else p
        self.emit("permission" if permission else "question", id=rid, phase=self.phase, at=time.time(),
                  toolCallId=tool.get("toolCallId"), name=tool.get("name"), kind=tool.get("kind"),
                  target=acp_target(tool) if permission else None, sessionId=p.get("sessionId"),
                  session_mismatch=p.get("sessionId") != self.sid)
        choice, sent = None, False
        try:
            require(self.sid and p.get("sessionId") == self.sid, "foreign_request")
            self.cancelling |= self.stopped()
            require(self.cancelling or not self.terminal, "request_after_terminal")
            if permission and self.cancelling:
                choice, result = "cancelled", {"outcome": {"outcome": "cancelled"}}
            elif permission:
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
        if self.terminal and kind == "tool_call_update":
            return self.emit("late_tool", toolCallId=identifier(u["toolCallId"]), **acp_tool(u, probe_forbidden))
        require(not self.terminal or kind != "tool_call", "activity_after_terminal")
        if kind == "agent_message_chunk":
            c = u["content"]
            require(c["type"] == "text" and isinstance(c["text"], str), "invalid_message")
            mid = u.get("messageId")
            if self.early_text or self.terminal or not isinstance(mid, str) or not mid.strip():
                return self.emit("unattributed", reason="归属未核", deliverable=False, text=c["text"])
            self.emit("message", messageId=mid, text=c["text"])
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
            self.loading_after = self.received
            result = await self.rpc("session/load", sessionId=self.sid, **params)
            require(result["sessionId"] == self.sid, "load_mismatch")
            self.loading_after = None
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
            actual = {k: rows.get(k, {}).get("currentValue") for k in self.target}
            self.emit("config", id=self.serial, expected=expected.copy(), actual=actual)
            require(all(actual[k] == v for k, v in expected.items()), "config_mismatch")
            for name, chosen in expected.items():
                if "options" in rows[name]:
                    require(chosen in [o["value"] for o in rows[name]["options"]], "unsupported_readback")
        self.configured_at = self.rx

    async def prompt(self, text):
        if self.configured_at is not None and self.first_prompt is None:
            await self.drain_received()
            self.check_startup()
            self.phase = "session/prompt"
        require(self.phase == "session/prompt" and not self.terminal and not self.stopped(), "not_ready")
        return await self.request("session/prompt", sessionId=self.sid, prompt=[dict(type="text", text=text)])

    def begin(self, req, ref):
        marker = {k: req.get(k) for k in ("role", "model", "effort", "full_access_reason", "work_dir", "report_marker")}
        self.log(_foreman=dict(engine="antigravity", transport="acp", conversation_id=ref, **marker))

    async def exchange(self, req, prompt, ref):
        await self.start(req, ref)
        await self.prompt(prompt)
        while self.pending:
            await self.receive()
        self.terminal = True
        await self.drain_received()

    async def run(self, req, prompt, ref=None):
        self.begin(req, ref)
        reader = asyncio.create_task(self.read())
        try:
            await self.exchange(req, prompt, ref)
            summary = scan(self.events)["antigravity_meta"]["decision"]
        except (OSError, asyncio.TimeoutError, ValueError, KeyError, TypeError, AttributeError) as exc:
            reason = str(exc) if isinstance(exc, ProtocolError) else type(exc).__name__
            if self.early_text:
                reason = "pre_prompt_message"
            self.emit("protocol_error", phase=self.phase, reason=reason)
            summary = dict(rc=1 if self.early_text or self.first_prompt is not None else 3, reason=reason, phase=self.phase)
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        self.log(_foreman=dict(type="turn_summary", usage_basis="per_prompt", unknown=dict(self.unknown), **summary))
        return summary["rc"]
