"""单轮 ACP 客户端。调用方持有进程、stderr、期限和账本文件。"""
import asyncio
import fcntl
import hashlib
import json
import os
import time
from collections import Counter
from contextlib import asynccontextmanager

from antigravity_events import USAGE, acp_target, acp_tool
from summarize import probe_forbidden, scan
from thread_model import cancelled_before_start
from turn_mail import content, load, question, write_json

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


def verify_model(req, result):
    rows = options(result)
    bases = {identifier(o["value"]) for o in rows["model"]["options"]}
    tiers = {identifier(o["value"]) for o in rows["thought_level"]["options"]}

    def split(slug):
        if slug in bases:
            return slug, None
        matches = [(b, t) for b in bases for t in tiers if slug == f"{b}-{t}"]
        full = result.get("models", {}).get("availableModels", [])
        require(len(matches) == 1 and any(o["modelId"] == slug for o in full),
                "unsupported_model_slug")
        return matches[0]

    base, tier = split(req["model_slug"])
    bound, default = split(req["bound_slug"])
    require(base == bound == req["model"], "bound_model_mismatch")
    require(req["effort"] == identifier(req["effort_override"] or tier or default), "effort_mismatch")


class ACPClient:
    """传入 asyncio 子进程的 stdout、stdin 和逐行写 JSONL 的回调。"""

    def __init__(self, reader, writer, record, stem=None):
        self.stem, self.form, self.blocks, self.asked = stem, None, set(), {}
        self.abort_answer = None
        if stem:
            self.box = stem.with_suffix(".steer")
            self.qpath, self.apath = stem.with_suffix(".questions.json"), stem.with_suffix(".answer.json")
        self.reader, self.writer, self.record = reader, writer, record
        self.inbox, self.events = asyncio.Queue(), []
        self.pending, self.replies, self.unknown = {}, {}, Counter()
        self.sid, self.serial, self.replayed = None, 0, 0
        self.phase = "initialize"
        self.received = self.rx = self.prompt_boundary = 0
        self.message_first = {}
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
        self.inbox.put_nowait((self.received, time.monotonic(), msg))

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
            self.prompt_boundary = self.received
            self.emit("prompt", id=rid, boundary=self.prompt_boundary)
            if self.stem:
                self.stem.with_suffix(".reply").unlink(missing_ok=True)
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
        try:
            async with asyncio.timeout(.1 if self.stem and self.first_prompt is not None else None):
                self.rx, self.arrival, msg = await self.inbox.get()
        except TimeoutError:
            return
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
                self.receipt(rid, "failed")
                return
            raise ProtocolError("rpc_error")
        result = msg["result"]
        if method != "session/prompt":
            self.results[rid] = result
        else:
            self.receipt(rid, "sent" if result["stopReason"] == "end_turn" else "failed")
            usage = result.get("usage") or {}
            self.emit("reply", id=rid, stopReason=result["stopReason"],
                      usage={k: usage[k] for k in USAGE if type(usage.get(k)) is int and usage[k] >= 0})

    def receipt(self, rid, state):
        if self.stem:
            for path in self.box.glob(f"*.{rid}.processing"):
                path.rename(path.with_suffix("." + state))
                self.emit("steer", id=rid, message=path.name.split(".")[0], state=state)

    def ask(self, rid, p):
        try:
            tid = identifier(p.get("toolCallId"))
            self.blocks.add(tid)
            q = question(p, f"{self.stem.name}.{len(self.asked)}")
        except (KeyError, TypeError, AttributeError, ValueError):
            self.emit("form", id=rid, state="unsupported")
            return False
        if self.form or time.monotonic() >= self.arrival + self.timeout:
            self.emit("form", id=rid, state="busy" if self.form else "timeout")
            return False
        self.form = dict(rpcId=rid, sessionId=self.sid, itemId=tid, isBlocking=True, questions=[q],
                         ordinal=len(self.asked), requestedSchema=p["requestedSchema"],
                         askedAt=int(time.time()*1000), timeoutSeconds=self.timeout, deadline=self.arrival + self.timeout)
        write_json(self.qpath, self.form)
        return True

    def take_answer(self, abort=False):
        d = self.form
        q = d["questions"][0]
        result, state = dict(action="cancel"), "aborted" if abort else "timeout"
        if self.apath.exists() and not abort:
            given = load(self.apath)
            require(set(given) == {"all"} or set(given.get("answers", {})) == {q["id"]}, "answer_mismatch")
            values = given.get("answers", {}).get(q["id"], [given.get("all")])
            require(isinstance(values, list), "answer_mismatch")
            if values:
                require(len(values) == 1 and isinstance(values[0], str), "answer_mismatch")
                state, result = "answered", dict(action="accept", content=content(q, values[0]))
            else:
                state = "cancelled"
        elif not abort and time.monotonic() < d["deadline"]:
            return
        # 先整组迁走上一题。超时题没有答复，不能继承上一题的答复文件。
        last_q = self.stem.with_suffix(".questions.answered.json")
        last_a = self.stem.with_suffix(".answer.json.answered")
        if last_q.exists():
            previous = load(last_q)["ordinal"]
            if last_a.exists():
                last_a.rename(self.stem.with_suffix(f".{previous}.previous.answer.json.answered"))
            last_q.rename(self.stem.with_suffix(f".{previous}.previous.questions.answered.json"))
        self.qpath.rename(last_q)
        if self.apath.exists():
            self.apath.rename(last_a)
        self.form = None
        self.emit("form", id=d["rpcId"], state=state)
        return d["rpcId"], result

    async def send_answer(self, rid, result):
        sent = False
        try:
            await self.write(id=rid, result=result)
            sent = True
        finally:
            self.emit("response", id=rid, choice=result["action"], sent=sent)

    async def respond(self, rid, method, p):
        permission = method == "session/request_permission"
        if not permission:
            if rid in self.asked:
                return require(self.asked[rid] == p, "conflicting_question")
            self.asked[rid] = p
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
                if self.stem and self.first_prompt is not None and not self.cancelling and self.ask(rid, p):
                    return
                choice, result = "cancel", {"action": "cancel"}
            await self.write(id=rid, result=result)
            sent = True
        finally:
            if not self.form or self.form["rpcId"] != rid or permission:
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
            first = self.message_first.setdefault(mid, self.rx)
            if self.stem and first > self.prompt_boundary and c["text"].strip() and not self.stem.with_suffix(".reply").exists():
                self.stem.with_suffix(".reply").touch()
            self.emit("message", messageId=mid, text=c["text"])
        elif kind in ("tool_call", "tool_call_update"):
            require(u.get("status") in (None, "pending", "in_progress", "completed", "failed"), "unknown_tool_status")
            if u.get("status") in ("completed", "failed"):
                self.blocks.discard(u["toolCallId"])
            elif u.get("name") == "ask_question" and u.get("status") == "pending":
                self.blocks.add(u["toolCallId"])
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

    async def check_session(self, req, ref, publish=False):
        if "meta_path" not in req:
            return
        async with self.mail_lock():
            path = self.stem.parent / "meta.json"
            meta = load(path)
            thread = meta["threads"][req["thread"]]
            require(thread["engine"] == "antigravity" and thread["runs"][-1] == self.stem.name
                    and thread.get("ref") == ref, "thread_conflict")
            if ref is None and len(thread["runs"]) > 1:
                require(cancelled_before_start(path.parent, req["thread"], thread["runs"][:-1]), "missing_session_ref")
            if publish and ref is None:
                thread["ref"] = self.sid
                write_json(path, meta)

    async def start(self, req, ref):
        reason = req.get("full_access_reason")
        require(req.get("user_explicitly_approved_full_access") is True and isinstance(reason, str)
                and reason.strip().lower() not in ("", "true", "false"), "missing_consent")
        await self.check_session(req, ref)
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
        await self.check_session(req, ref, publish=True)
        if "model_slug" in req:
            verify_model(req, result)
        self.target = dict(mode="auto", model=identifier(req["model"]), thought_level=identifier(req["effort"]))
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
            if self.stem:
                async with self.mail_lock():
                    initial = self.claim(True)
                if initial:
                    text += "\n\n## 编排者追加说明\n" + initial
        require(self.phase == "session/prompt" and not self.terminal and not self.stopped(), "not_ready")
        return await self.request("session/prompt", sessionId=self.sid, prompt=[dict(type="text", text=text)])

    def begin(self, req, ref):
        marker = {k: req.get(k) for k in ("role", "model", "effort", "full_access_reason", "work_dir", "report_marker")}
        self.log(_foreman=dict(engine="antigravity", transport="acp", conversation_id=ref, **marker,
                               full_access_source=req.get("full_access_source"), concurrency=req.get("concurrency"),
                               effective_concurrency=req.get("effective_concurrency")))

    @asynccontextmanager
    async def mail_lock(self):
        # 其他 CLI 可能正持有票锁，不能阻塞硬截止和进程采样。
        with (self.stem.parent / ".runs.lock").open("a") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(.03)
            yield

    async def close_mail(self):
        if self.terminal:
            return
        async with self.mail_lock():
            self.stem.with_suffix(".sealed").touch()
            self.abort_answer = self.take_answer(True) if self.form else None
            for path in self.box.glob("*.processing"):
                path.rename(path.with_suffix(".unknown"))
                self.emit("steer", message=path.name.split(".")[0], state="unknown")

    def claim(self, initial):
        # 与发布方同锁。processing 带预留的 RPC id，任何未核回包都不能重放。
        if not self.pending:
            require(not any(self.box.glob("*.processing")), "steer_unknown")
            self.blocks.clear()
        if self.blocks or self.form:
            return
        paths = sorted(self.box.glob("*.queued"))
        if paths:
            if not initial and not self.inbox.empty():
                return
            require(self.stem.name.startswith("run-"), "review_steer")
            batch = [p.rename(p.with_suffix(f".{self.serial+1}.processing")) for p in paths]
            return "\n".join(f"[{p.name.split('.')[0]}] {load(p)['text']}" for p in batch)
        if not initial and not self.pending:
            self.stem.with_suffix(".sealed").touch()
            self.terminal = True

    async def exchange(self, req, prompt, ref):
        await self.start(req, ref)
        if self.stem:
            self.timeout = 0 if self.stem.name.startswith("review-") else int(req.get("question_timeout", 1800))
        await self.prompt(prompt)
        while self.pending or (self.stem and not self.terminal):
            if self.stem and (self.form or not self.pending or self.inbox.empty()):
                async with self.mail_lock():
                    require(not self.stopped(), "interrupted")
                    answer = self.take_answer() if self.form else None
                    batch = None if answer else self.claim(False)
                if answer:
                    await self.send_answer(*answer)
                    continue
                if batch:
                    await self.prompt(batch + "\n请按最新要求重新给出完整报告。")
                    continue
                if self.terminal:
                    break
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
