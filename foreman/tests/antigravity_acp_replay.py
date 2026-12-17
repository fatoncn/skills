"""agy 1.5.30 精简帧。直接运行做测试，acp 参数启动 stdio 替身。"""
import asyncio
import contextlib
from functools import wraps
import errno
import io
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time
from unittest.mock import AsyncMock, Mock, patch
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from antigravity_acp import ACPClient, EOF, FRAME_LIMIT, USAGE, open_acp
import summarize
import turn_mail as mail
import antigravity as bridge

MODEL, BG, FINAL = "claude-sonnet-5-5", "STEERED_BG_130", "FINAL_REPORT_130"
# input / output / cachedRead / cachedWrite / thought / total
A = (48714, 3789, 234433, 0, 1981, 286936)
B = [(7310, 897, 63522, 0, 671, 71729), (11987, 835, 113231, 0, 408, 126053),
     (4483, 455, 47475, 0, 230, 52413)]
G = [(21494, 953, 0, 0, 693, 22447), (8293, 382, 60311, 0, 191, 68986)]
S = [(24921, 376, 9171, 0, 0, 34468), (1957, 65, 102492, 0, 0, 104514)]


def frames_from(name):
    path = Path(__file__).parent / "fixtures/antigravity" / name
    return list(map(json.loads, path.read_text().splitlines()))


def send(**msg):
    print(json.dumps({"jsonrpc":"2.0", **msg}), flush=True)


def read(method=None):
    m = json.loads(input())
    assert m["jsonrpc"] == "2.0" and m.get("method") == method
    return m


def update(kind, /, sid="s", **values):
    send(method="session/update", params=dict(sessionId=sid, update=dict(sessionUpdate=kind, **values)))


def text(step, value):
    update("agent_message_chunk", messageId=f"step-{step}", content=dict(type="text", text=value))


def command(tid, status="in_progress", **extra):
    update("tool_call" if status == "in_progress" else "tool_call_update", toolCallId=tid,
           name="run_command", kind="execute", status=status, **extra)


def reply(rid, values):
    send(id=rid, result=dict(stopReason="end_turn", usage=dict(zip(USAGE, values))))


def large_tool(size):
    body = "OMIT" * (size // 4)
    update("tool_call_update", toolCallId="large", status="completed", name="read_file", kind="read",
           rawOutput=body, content=[dict(type="content", content=dict(type="text", text=body))])


def server(case, load):
    def config():
        return dict(configOptions=[dict(id=k, currentValue=v, options=[dict(value=x) for x in choices[k]])
                                   for k, v in current.items()])
    current = dict(mode="default", model="gemini-4-neon", thought_level="high")
    choices = dict(mode=["default", "auto"], model=[current["model"], MODEL], thought_level=["high", "low", "xhigh"])
    if case == "cli":
        choices["model"] += ["claude-opus-5-5", "foo-bar"]
        choices["thought_level"].append("medium")
        send_models = dict(models=dict(availableModels=[dict(modelId=f"{b}-{t}") for b in choices["model"] for t in choices["thought_level"]]))
    elif case == "dispatch":
        models = [dict(modelId=MODEL + "-" + tier) for tier in ("low", "high")]
        send_models = dict(models=dict(availableModels=models))
    else:
        send_models = {}
    if case == "A":  # 载入后即使值相同也须逐项重设
        current.update(mode="auto", model=MODEL, thought_level="low")
    if "ACP_CASE" in os.environ:
        assert os.getpgrp() == os.getpid()
        with open("starts", "a") as fh:
            print(os.getpid(), file=fh)
    init = read("initialize")
    if case == "auth":
        print("Authentication required", file=sys.stderr, flush=True)
        return
    if case == "startup":
        return send(id=init["id"], error=dict(code=500, message="Eligibility check failed"))
    assert init["params"]["protocolVersion"] == 1 and init["params"]["clientCapabilities"] == dict(
        fs=dict(readTextFile=False, writeTextFile=False), terminal=False, elicitation=dict(form={}))
    send(id=init["id"], result=dict(protocolVersion=1, agentCapabilities=dict(loadSession=case != "unsupported")))
    if case == "unsupported":
        return
    if case == "cli":
        m = json.loads(input())
        load = m["method"] == "session/load"
        assert load or m["method"] == "session/new"
    else:
        m = read("session/load" if load else "session/new")
    if case == "fast_auth":
        print("Authentication required", file=sys.stderr, flush=True)
    assert m["params"] == dict(cwd=os.getcwd(), mcpServers=[], **({"sessionId": "s"} if load else {}))
    if load:
        if case == "foreign_history":
            return update("usage_update", sid="other", used=999)
        if case == "large_history":
            large_tool(41000)
        text(5, "HISTORY")
        update("tool_call", toolCallId="x", name="ask_question", status="completed")
        update("usage_update", used=999)
    if case == "slow":
        time.sleep(16)
    sid = case if case in ("run-4", "run-5", "slow") else "s"
    send(id=str(m["id"]) if case == "wrong_id" else m["id"],
         result=dict(sessionId="other" if case == "wrong_session" else sid, **send_models, **config()))
    if case in ("wrong_id", "wrong_session"):
        return
    effort = os.environ["ACP_EFFORT"] if case == "dispatch" else "low"
    for key, value in (("mode", "auto"), ("model", MODEL), ("thought_level", effort)):
        m = read("session/set_config_option")
        if case == "cli" and key != "mode":
            value = m["params"]["value"]
            assert value in choices[key]
        assert m["params"] == dict(sessionId=sid, configId=key, value=value)
        update("config_option_update", sid=sid, **config())  # 迟到的旧通知
        if key != case:
            current[key] = value
        if key == "model" and case != "cli":
            choices["thought_level"] = ["high"] if case == "changed" else ["low", "high"]
        drift = key == "thought_level" and case in ("drift", "model_drift")
        if drift:
            current.update({"mode": "default"} if case == "drift" else {"model": "gemini-4-neon"})
        if key == "thought_level" and case in ("early_before", "early_no_id"):
            if case == "early_before":
                text(5, "## STA")
            else:
                update("agent_message_chunk", content=dict(type="text", text="## STA"))
            text(5, "TUS")
            if case == "early_no_id":
                return send(method="barrier")  # 不再回 setter
        send(id=m["id"], result=config())
        if key == case or (key == "model" and case == "changed") or drift:
            return
    setter_id = m["id"]
    if case == "early_setter":
        send(result=config(), id=setter_id)
        send(method="barrier")
    if case == "early_mode":
        update("current_mode_update", currentModeId="default")
        return send(method="barrier")
    if case == "early_text":
        text(5, "## STA")
        text(5, "TUS")
    if case in ("early_text", "early_before"):
        return send(method="barrier")
    m = read("session/prompt")
    if case == "cli":
        prompt = m["params"]["prompt"][0]["text"]
        slug = current["model"] + "-" + current["thought_level"]
        Path(os.environ["AGY_REPLAY_LOG"]).write_text(json.dumps(dict(model=slug, prompt=prompt, ref=sid if load else None)))
        scenario = os.getenv("AGY_REPLAY_SCENARIO")
        if scenario == "hang":
            with subprocess.Popen(["sleep", "90"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL) as child:
                command("sleep")
                Path(os.environ["AGY_REPLAY_PIDS"]).write_text(f"{os.getpid()} {child.pid}\n")
                read("session/cancel")
                child.terminate()
                return send(id=m["id"], result=dict(stopReason="cancelled"))
        text(5, "## 总体印象" if scenario == "review_success" else "OK")
        return reply(m["id"], A)
    if case == "dispatch":
        prompt = m["params"]["prompt"][0]["text"]
        assert "ACP auto" in prompt and "--dangerously-skip-permissions" not in prompt
        text(5, "## 总体印象" if "REVIEW_DIFF.patch" in prompt else "## STATUS")
        return reply(m["id"], A)
    expected = "role\n\n---\n\ntask" if "ACP_CASE" in os.environ else "task"
    if case == "slow":
        while not Path("ok.rc").exists():
            time.sleep(.05)
        update("agent_message_chunk", sid=sid, messageId="step-7", content=dict(type="text", text="## STATUS"))
        return reply(m["id"], A)
    if sid != "s":
        ask, _, done = frames_from("acp-b.jsonl")[:3]
        ask["params"]["sessionId"] = done["params"]["sessionId"] = sid
        send(**ask)
        assert read()["result"]["content"] == {"q1_other": "answer-" + case}
        send(**done)
        new = read("session/prompt")
        assert "steer-" + case in new["params"]["prompt"][0]["text"]
        reply(m["id"], G[0])
        update("agent_message_chunk", sid=sid, messageId="step-7", content=dict(type="text", text="## STATUS"))
        return reply(new["id"], G[1])
    if case in ("run-1", "run-2", "run-3", "review-1"):
        # B:22–23,25,33–34,36,44–45,47,55,58–60,57，只替换会话 ID。
        frames = frames_from("acp-b.jsonl")
        rid = m["id"]
        if case == "run-1":
            assert m["params"]["prompt"][0]["text"].startswith(expected) and "startup" in str(m)
            for i in range(0, 12, 3):
                send(**frames[i])
                send(**frames[i])
                assert read() == frames[i+1]
                if i == 9:
                    send(**frames[12])
                    assert not select.select([sys.stdin], [], [], .25)[0]
                send(**frames[i+2])
            for i, token in enumerate(("waiting", "active1", "active2")):
                new = read("session/prompt")
                assert token in str(new)
                reply(rid, B[i])
                rid = new["id"]
                text(i, "## STATUS")
        elif case == "run-2":
            text(0, "ready")
            new = read("session/prompt")
            send(**frames[9])
            send(id=new["id"], error=frames[-1]["error"])
            assert read() == frames[10]
        else:
            send(**frames[6])
            assert read() == frames[7]
            for i, props in enumerate(({"q1": {}, "q2": {}}, {"q1": {"type": "array"}}, {"q1": {"type": "unknown"}})):
                params = frames[0]["params"]
                params["requestedSchema"]["properties"] = props
                send(id=i, method="elicitation/create", params=params)
                assert read()["result"] == {"action":"cancel"}
        text(38, "## STATUS")
        return reply(rid, A)
    assert m["params"] == dict(sessionId="s", prompt=[dict(type="text", text=expected)])
    rid = m["id"]
    if case in ("quota", "business"):
        return send(id=rid, error=dict(code=429, message="RESOURCE_EXHAUSTED" if case == "quota" else "429"))
    if case == "hold":
        if "ACP_SLEEP" in os.environ:
            subprocess.run([sys.executable, "-c", """
import os, pathlib, subprocess, time
child = subprocess.Popen([os.environ["ACP_SLEEP"], "18"], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
pathlib.Path("child").write_text(str(child.pid))
while not pathlib.Path("release-parent").exists() and child.poll() is None:
    time.sleep(.04)
"""], check=True)
        command("sleep")
        Path("ready").touch()
        assert read("session/cancel") == dict(jsonrpc="2.0", method="session/cancel", params=dict(sessionId="s"))
        send(id=rid, result=dict(stopReason="cancelled"))
        send(id="q", method="elicitation/create", params=dict(sessionId="s"))
        send(id=7, method="session/request_permission", params=dict(sessionId="s"))
        assert read()["result"] == dict(action="cancel")
        assert read()["result"] == dict(outcome=dict(outcome="cancelled"))
        time.sleep(.05)
        command("sleep", "failed")
        return
    if case == "orphan":
        child = subprocess.Popen([sys.executable, "-c", "import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(8)"],
                                 start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        Path("child").write_text(str(child.pid))
        command("bg")
        time.sleep(.4)
        command("bg", "completed")
    if case == "before_next":
        text(3, "old")
        text(5, "## STATUS")
        send(method="barrier")
        new = read("session/prompt")["id"]
        reply(rid, G[0])
        return reply(new, G[1])
    if case in ("multiple", "overlap", "separate"):
        command("a")
        if case == "multiple":
            command("b")
        text(3, "## STATUS")
        if case == "overlap":
            command("b")
        command("a", "completed")
        if case == "separate":
            command("b")
        if case != "multiple":
            text(5, "## STA")
            text(5, "TUS")
        command("b", "completed")
        text(7, "note")
        return reply(rid, A)
    if case == "oversize":
        return large_tool(FRAME_LIMIT // 2)
    if case == "large_live":
        large_tool(41000)
    if case == "missing_id":
        update("agent_message_chunk", content=dict(type="text", text="## STATUS"))
        update("agent_message_chunk", messageId=" ", content=dict(type="text", text="待核"))
    if case in ("G", "S", "first", "reverse"):
        command("bg")
        text(3, "old")
        new = read("session/prompt")["id"]
        old_usage, new_usage = S if case == "S" else G
        if case != "reverse":
            reply(rid, old_usage)
        if case == "G":
            text(3, "\n" + BG)
        text(5, "progress" if case == "first" else BG[:6] if case == "S" else BG)
        if case == "S":
            text(5, BG[6:])
        command("bg", "completed", rawOutput={"exit_code": 0})
        text(7, BG if case == "first" else "note")
        reply(new, new_usage)
        if case == "reverse":
            reply(rid, old_usage)
        return
    if case in ("B", "rpc_error"):
        for i in range(2):
            command(str(i), "completed")
            new = read("session/prompt")["id"]
            if case == "rpc_error" and i == 1:
                send(id=rid, error=dict(code=-32603, message="OMIT"))
            else:
                reply(rid, B[i])
                reply(rid, B[i])  # 构造重复帧，不能多计
            rid = new
        text(38, FINAL)
        text(38, ": function" if case == "B" else "\nfunction")
        return reply(rid, B[2])
    if case in ("permission", "deny", "foreign"):
        for rpc in (str(rid), rid):
            options = [dict(kind="reject_once", optionId="no")]
            if case != "deny":
                options.append(dict(kind="allow_once", optionId="this-one"))
            send(id=rpc, method="session/request_permission", params=dict(
                sessionId="x" if case == "foreign" else "s", toolCall=dict(toolCallId="c", kind="execute"), options=options))
            if case != "permission":
                return
            assert read() == dict(jsonrpc="2.0", id=rpc, result=dict(outcome=dict(outcome="selected", optionId="this-one")))
        send(id="q", method="elicitation/create", params=dict(sessionId="s", toolCallId="q"))
        assert read() == dict(jsonrpc="2.0", id="q", result=dict(action="cancel"))
    command("c", rawInput=dict(CommandLine="echo OMIT"))
    command("c", "completed", rawOutput=dict(exit_code=128, output="OMIT"))
    if case == "conflict":
        command("c", "failed")
    command("retry", "completed", args=dict(BypassSandbox=True), rawOutput=dict(exit_code=0))
    command("retry")  # 补到的创建帧不能回退终态
    update("agent_thought_chunk", messageId="step-5", content=dict(type="text", text="OMIT"))
    update("usage_update", used=999, _meta=dict(antigravity=dict(turnUsage=dict(zip(USAGE, A)))))
    text(5, "  ## STATUS  \n答复")
    if case == "work":
        command("next")
    if case == "last":
        text(6, "progress")
    if case == "eof":
        sys.exit(0)
    reply(rid, A[:-1] if case == "partial" else A)
    if case.startswith("late_"):
        if case in ("late_duplicate", "late_usage"):
            reply(rid, A if case == "late_duplicate" else S[0])
        elif case == "late_error":
            send(id=rid, error=dict(code=-32603, message="OMIT"))
            command("c", "failed")
        elif case == "late_setter":
            send(result=config(), id=setter_id)
        elif case in ("late_permission", "late_missing", "late_null"):
            if case == "late_missing":
                send(method="session/update", params=dict(sessionId="s"))
            elif case == "late_null":
                command("c", "failed", content=None)
            send(id="p", method="session/request_permission", params=dict(sessionId="s", toolCall=dict(toolCallId="c"),
                 options=[dict(kind="allow_once", optionId="yes")]))
            if case != "late_permission":
                command("c", "failed")
                return os.close(sys.stdout.fileno())
        else:
            command("c", "failed", sid="other" if case == "late_foreign" else "s")
        send(method="barrier")


class SampleClient(ACPClient):
    """仅用样本屏障制造多个在途 RPC，不接收 steer。"""
    def enqueue(self, msg):
        super().enqueue(msg)
        if msg is EOF or (isinstance(msg, dict) and msg.get("method") == "barrier"):
            self.barrier.set()

    async def prompt(self, text):
        if (text == "task" and self.case.startswith("early_")) or (text == "next" and self.case == "before_next"):
            await self.barrier.wait()
        return await super().prompt(text)

    async def receive(self):
        await super().receive()
        if self.early_text and self.case.startswith("early_"):
            await self.barrier.wait()
        if self.case.startswith("late_") and not self.pending and self.events[-1].get("acp") == "reply":
            await self.barrier.wait()
        last = self.events[-1]
        if last.get("text") == "old" or last.get("toolCallId") in ("0", "1"):
            await self.prompt("next")


class Replay(unittest.IsolatedAsyncioTestCase):
    async def play(self, case, rc=0, load=False):
        proc = await open_acp(sys.executable, "-B", __file__, "acp", case, str(int(load)))
        events = []
        client = SampleClient(proc.stdout, proc.stdin, events.append)
        client.case, client.barrier = case, asyncio.Event()
        marker = BG if case in ("G", "S", "reverse", "first") else "## STATUS"
        req = dict(model=MODEL, effort="low", work_dir=os.getcwd(), user_explicitly_approved_full_access=True,
                   full_access_reason="test", report_marker=FINAL if case in ("B", "rpc_error") else marker)
        try:
            actual = await asyncio.wait_for(client.run(req, "task", "s" if load else None), 5)
        finally:
            proc.stdin.close()
            self.assertEqual(await asyncio.wait_for(proc.wait(), 5), 0, case)
        self.assertEqual(actual, rc, case)
        if case in ("late_missing", "late_null"):
            self.assertTrue(client.inbox.empty())
        self.assertNotIn("OMIT", str(events))
        self.assertNotIn("HISTORY", str(events))
        state = summarize.scan(events)
        self.assertEqual(bool(state["final"]), rc == 0, case)
        self.assertFalse(summarize.scan(events[:-1])["final"])
        self.events, self.meta = events, state["antigravity_meta"]
        return state

    async def test_b_archives(self):
        # B:22、33、44，第二题无人工答复，分别检查当前归档和迁移后的历史归档。
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "run-1"
            client = ACPClient(None, None, lambda e: None, stem)
            client.sid, client.first_prompt, client.timeout = "s", 0, 60
            frames = frames_from("acp-b.jsonl")
            for n, value in enumerate(("MUL", None, "SUB"), 1):
                client.enqueue(frames[(n-1)*3])
                await client.receive()
                if value:
                    mail.write_json(client.apath, {"answers": {f"run-1.{n}.q1": [value]}})
                else:
                    client.form["deadline"] = time.monotonic() - 1
                rid, result = client.take_answer()
                self.assertEqual((rid, result["action"]), (str(n), "accept" if value else "cancel"))
                for i in range(1, n+1):
                    prefix = f".{i}.previous" if i < n else ""
                    qid = f"run-1.{i}.q1"
                    self.assertEqual(mail.load(stem.with_suffix(prefix+".questions.answered.json"))["questions"][0]["id"], qid)
                    answer = stem.with_suffix(prefix+".answer.json.answered")
                    if i == 2:
                        self.assertFalse(answer.exists())
                    else:
                        self.assertEqual(set(mail.load(answer)["answers"]), {qid})

    async def test_g_reply_marker(self):
        # G:21 首块、22 steer、23 旧回包、24 旧消息续写、28 新答复。
        first, steer, old_reply, continuation, fresh = frames_from("acp-g.jsonl")
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "run-1"
            marker = stem.with_suffix(".reply")
            client = ACPClient(None, None, lambda e: None, stem)
            client.sid, client.serial, client.phase = "s", 4, "session/prompt"
            with patch.object(client, "write"):
                await client.prompt("task")
                client.enqueue(first)
                await client.receive()
                self.assertTrue(marker.exists())
                self.assertEqual(await client.prompt(steer["params"]["prompt"][0]["text"]), steer["id"])
            self.assertFalse(marker.exists())
            for frame in (old_reply, continuation, fresh):
                client.enqueue(frame)
                await client.receive()
                self.assertEqual(marker.exists(), frame is fresh)

    async def test_receive_boundary(self):
        for case in ("early_before", "early_text", "early_no_id"):
            await self.play(case, 1, case != "early_no_id")
            self.assertFalse(self.meta["prompts"])
            self.assertEqual(self.meta["turn_summary"]["reason"], "pre_prompt_message")
            self.assertEqual([e["text"] for e in self.meta["unattributed"]], ["## STA", "TUS"])
            self.assertTrue(all(not e["deliverable"] for e in self.meta["unattributed"]))
        await self.play("before_next", 1, True)
        self.assertEqual(self.meta["decision"]["reason"], "no_answer")
        self.assertLessEqual(self.meta["messages"]["step-5"]["first"], max(self.meta["prompts"].values()))
        await self.play("early_mode", 3)
        self.assertFalse(self.meta["prompts"])
        self.assertEqual(self.meta["turn_summary"]["reason"], "mode_drift")

    async def test_setter_duplicates(self):
        for case in ("early_setter", "late_setter"):
            await self.play(case)
            self.assertEqual(len(self.meta["prompts"]), 1)
            self.assertEqual(sum(e.get("acp") == "config" for e in self.events), 3)

    async def test_malformed_drain(self):
        for case in ("late_missing", "late_null"):
            state = await self.play(case, 1)
            self.assertFalse(state["settled"])
            self.assertEqual(self.meta["turn_summary"]["reason"], "invalid_structure")
            self.assertEqual([p["sent"] for p in self.meta["permissions"]], [False])
            self.assertEqual([t["status"] for t in self.meta["late_tools"]], ["failed"])

    async def test_frames(self):
        for case in ("large_live", "large_history"):
            await self.play(case, load=case == "large_history")
            self.assertEqual("large" in self.meta["tools"], case == "large_live")
        self.assertEqual(self.events[1]["count"], 4)
        await self.play("oversize", 1)
        self.assertEqual(self.meta["turn_summary"]["reason"], "frame_too_large")

    async def test_drain(self):
        for case, reason in (("duplicate", "latest"), ("usage", "unexpected_reply"), ("error", "unexpected_reply"),
                             ("permission", "request_after_terminal"), ("foreign", "foreign_update"), ("tool", "latest")):
            state = await self.play("late_" + case, 0 if reason == "latest" else 1)
            self.assertEqual(self.meta["turn_summary"]["reason"], reason)
            self.assertEqual(state["tokens"], A[-1])
            if case in ("usage", "error", "foreign"):
                failure = self.events[-2]
                self.assertEqual((failure["acp"], failure["phase"], failure["reason"]),
                                 ("protocol_error", "session/prompt", reason))
                self.assertFalse(state["settled"])
                self.assertFalse(summarize.scan(self.events[:-1])["settled"])
                self.assertEqual(self.meta["decision"]["rc"], 1)
            if case == "error":
                self.assertEqual(len(self.meta["late_tools"]), 1)
            if case == "permission":
                self.assertFalse(self.meta["permissions"][0]["sent"])
        self.assertEqual(self.meta["late_tools"][0]["status"], "failed")
        self.assertEqual(self.meta["tools"]["c"]["status"], "completed")

    async def test_unattributed(self):
        await self.play("missing_id", 1)
        self.assertEqual(self.meta["turn_summary"]["reason"], "unattributed_message")
        self.assertEqual([e["text"] for e in self.meta["unattributed"]], ["## STATUS", "待核"])
        self.assertIn("归属未核，不可交付", self.report())

    async def test_zero_prompt(self):
        for case in ("mode", "model", "thought_level", "drift", "changed", "wrong_id", "wrong_session",
                     "unsupported", "foreign_history"):
            await self.play(case, 3, True)
            self.assertFalse(self.meta["prompts"])

    async def test_samples(self):
        for case, total in (("G", 91433), ("S", 138982), ("reverse", 91433), ("B", 250195), ("A", 286936)):
            state = await self.play(case, 6 if case == "B" else 0, case == "A")
            self.assertEqual(state["tokens"], total)
            self.assertFalse(self.meta["incomplete"])
            if case == "A":
                self.assertEqual(self.events[1]["count"], 3)
                self.assertEqual(state["tool_errors"], [("c", "completed exit=128")])
                self.assertTrue(self.meta["tools"]["retry"]["BypassSandbox"])
                self.assertEqual(self.meta["tools"]["retry"]["status"], "completed")
                self.assertEqual((state["tool_calls"], state["questions"]), (2, []))
                self.assertEqual(tuple(self.meta["usage"].values()), A)
            elif case != "B":
                self.assertEqual(self.meta["decision"]["messageId"], "step-5")
                self.assertEqual(self.meta["decision"]["notes"], ["step-7"])
                self.assertEqual(state["final"], BG)
            print(case, total, self.meta["decision"])

    async def test_incomplete(self):
        state = await self.play("partial")
        self.assertEqual((state["tokens"], self.meta["incomplete"]), (0, [6]))
        state = await self.play("rpc_error", 1)
        self.assertEqual((state["tokens"], self.meta["incomplete"]), (71729 + 52413, [7]))
        self.assertIn("conflicting_terminal", (await self.play("conflict", 1))["errors"])

    async def test_selection(self):
        for case, rc in (("eof", 1), ("work", 1), ("last", 6), ("first", 0)):
            await self.play(case, rc)
        self.assertEqual(self.meta["decision"]["messageId"], "step-7")

        for case in ("multiple", "overlap", "separate"):
            await self.play(case, 1)
            self.assertEqual(self.meta["decision"]["reason"], "multiple_background")

    async def test_attribution(self):
        state = await self.play("model_drift", 3)
        self.assertFalse(self.meta["prompts"])
        self.assertEqual(state["model"], "gemini-4-neon")
        self.assertIn(f"目标模型={MODEL} 回读模型=gemini-4-neon", self.report())

    async def test_callbacks(self):
        for case in ("foreign", "deny"):
            await self.play(case, 1)
            self.assertFalse(self.meta["permissions"][0]["sent"])
            self.assertEqual(self.meta["permissions"][0]["session_mismatch"], case == "foreign")
            self.assertIn('"sessionId": "x"' if case == "foreign" else '"sessionId": "s"', self.report())
        state = await self.play("permission")
        self.assertEqual(state["questions"][0]["choice"], "cancel")
        self.assertEqual([(p["id"], p["sent"]) for p in self.meta["permissions"]], [("6", True), (6, True)])
        report = self.report()
        self.assertEqual(report.count("this-one"), 2)
        self.assertNotIn("skip-permissions", report)

    def report(self):
        with tempfile.NamedTemporaryFile("w") as log, contextlib.redirect_stdout(io.StringIO()) as out:
            log.writelines(json.dumps(e) + "\n" for e in self.events)
            log.flush()
            self.assertEqual(summarize.report(log.name, None), 0)
        return out.getvalue()


def trace_on_failure(test):
    @wraps(test)
    def run(self):
        self.env["FOREMAN_TEST_ACP_TRACE"] = "1"
        try:
            test(self)
        except Exception as exc:
            for path in self.d.glob("*.log"):
                for line in path.read_text().splitlines():
                    with contextlib.suppress(ValueError):
                        event = json.loads(line)
                        if event.get("acp") == "test_timing":
                            exc.add_note(f"{path.name} {event['at']:.3f} {event['event']} "
                                         f"ms={event.get('ms')} failed={event.get('failed')}")
            raise
    return run


class Lifecycle(unittest.TestCase):
    # 轮次计时从启动前开始，给根身份采样和假服务端握手留出时间，再触发超时取消。
    HOLD_TIMEOUT = 5

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = self.d = Path(tmp.name).resolve()
        (d / "agy").write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{Path(__file__).resolve()}" "$@" "$ACP_CASE" 0\n')
        (d / "agy").chmod(0o700)
        (d / "dev").write_text("role")
        (d / "task").write_text("task")
        self.env = dict(os.environ, FOREMAN_SELFTEST="1", FOREMAN_TEST_ACP_SCALE=".12",
                        FOREMAN_AGY_PROCESS_PATTERN="NO-SUCH-AGY", FOREMAN_AGY_BIN=str(d / "agy"), PYTHONDONTWRITEBYTECODE="1")
        self.req = dict(transport="acp", model=MODEL, effort="low", work_dir=str(d), timeout=10, concurrency=3,
                        dev_instructions_path=str(d / "dev"), prompt_path=str(d / "task"), slot_prefix=str(d / "slot"),
                        launch_lock_path=str(d / "launch"), report_marker="## STATUS", full_access_reason="test",
                        user_explicitly_approved_full_access=True)

    def request(self, case, **extra):
        path = self.d / (case + ".request.json")
        path.write_text(json.dumps(dict(self.req, jsonl_path=extra.pop("jsonl_path", str(self.d / (case + ".log"))),
                                        last_path=str(self.d / (case + ".last.md")), **extra)))
        return path

    def launch(self, case, **extra):
        path = self.request(case, **extra)
        return subprocess.Popen([sys.executable, bridge.__file__, "run", str(path)], env=dict(self.env, ACP_CASE=case))

    def check(self, case, rc, proc=None, **extra):
        proc = proc or self.launch(case, **extra)
        self.assertEqual(proc.wait(timeout=24), rc, case)
        self.assertEqual((self.d / (case + ".rc")).read_text(), str(rc))
        events = list(map(json.loads, (self.d / (case + ".log")).read_text().splitlines()))
        self.summary = events[-1]["_foreman"]
        self.assertEqual(self.summary["rc"], rc)
        return events

    def mailbox(self, case, issue="1"):
        self.cwd = self.d
        self.env["FOREMAN_HOME"] = str(self.cwd)
        project = self.cwd / "projects" / self.cwd.name
        self.d = project / "issues/_nogit" / issue
        self.d.mkdir(parents=True)
        (project/"foreman.toml").touch()
        mail.write_json(self.d/"meta.json", dict(threads=dict(implement=dict(engine="antigravity", runs=[case]))))
        for ext, value in (("thread","implement"), ("engine","antigravity"), ("pid",str(os.getpid())), ("argv","")):
            (self.d/f"{case}.{ext}").write_text(value)
        self.request(case)

    def cli(self, cmd, *args, rc=0):
        res = subprocess.run([Path(bridge.__file__).with_name("foreman.sh"), cmd, self.d.name, *args], cwd=self.cwd,
                             env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10)
        self.assertEqual(res.returncode, rc, res.stdout)
        return res.stdout

    def until(self, predicate):
        for _ in range(200):
            if predicate():
                return
            time.sleep(.03)
        self.fail("未到达预期状态 " + "".join(f.read_text() for f in self.d.glob("*.stderr")))

    def test_startup_overlap(self):
        # 两个桥都跑真实 ps，给自然退出留足正常回收预算。
        self.env["FOREMAN_TEST_ACP_SCALE"] = "1"
        prefix = self.req["slot_prefix"]
        async def barrier(*args, **kwargs):
            child = await open_acp(*args, **kwargs)
            cmd = [sys.executable, bridge.__file__, "acp-preflight", prefix, "3"]
            subprocess.run(cmd, env=dict(self.env, FOREMAN_AGY_PROCESS_PATTERN=".*"), check=True)
            waiting.append(self.launch("ok", timeout=35))
            self.until((self.d/"ok.log").exists)
            return child
        for case, rc in (("startup", 3), ("slow", 0)):
            waiting = []
            with patch.dict(os.environ, self.env, ACP_CASE=case), patch.object(bridge, "SELFTEST", True), \
                    patch("antigravity_acp.open_acp", barrier):
                self.assertEqual(bridge.run_bridge(self.request(case, concurrency=2, timeout=35)), rc)
            events = self.check("ok", 0, waiting[0])
            self.assertEqual(events[0]["_foreman"]["effective_concurrency"], 2 if case == "slow" else 3)
            (self.d/"ok.log").unlink()
            (self.d/"ok.rc").unlink()

    def contend(self, prefix):
        fd = bridge.take_launch_lock(str(prefix) + ".pool", threading.Event())
        threading.Timer(1.3, os.close, (fd,)).start()

    @trace_on_failure
    def test_cancel_pool(self):
        reap = bridge.reap_acp
        async def late_child(client, family, proc, reader, stop):
            rows = bridge.acp_processes()
            rows["99999999"] = dict(rows[family.root], ppid=family.root)
            self.contend(self.req["slot_prefix"])
            with patch.object(bridge, "acp_processes", return_value=rows):
                family.sample()
                self.assertIn("99999999", family.members)
            return await reap(client, family, proc, reader, stop)
        with patch.dict(os.environ, self.env, ACP_CASE="hold", FOREMAN_TEST_ACP_SCALE="1"), \
                patch.object(bridge, "SELFTEST", True), patch.object(bridge, "reap_acp", late_child):
            self.assertEqual(bridge.run_bridge(self.request("hold", timeout=self.HOLD_TIMEOUT)), 143)
        self.assertTrue((self.d/"ready").exists())
        self.assertFalse((self.d/"slot.acp-cleanup.json").exists())

    def test_launch_timeout_retry(self):
        self.req["full_access_reason"] = "同意\u2028测试"
        self.mailbox("run-1")
        meta = self.d/"meta.json"
        with patch.dict(os.environ, self.env, ACP_CASE="ok"), patch.object(bridge, "SELFTEST", True):
            def failed(name, reason):
                (self.d/f"{name}.thread").write_text("implement")
                log = self.d/f"{name}.jsonl"
                self.assertEqual(bridge.run_bridge(self.request(name, thread="implement", jsonl_path=str(log))), 3)
                self.assertIn(reason, json.loads(log.read_text().splitlines()[-1])["_foreman"]["reason"])
                return log
            with bridge.pool_lock(self.req["slot_prefix"]):
                failed("run-1", "TimeoutError")
            with patch.object(bridge, "live_agy_processes", return_value=["foreign"]):
                with contextlib.ExitStack() as stack, patch.object(bridge, "LAUNCH_LOCK_CAP", .2):
                    bridge.reserve_slot(self.req["slot_prefix"], stack, 3)
                    bridge.reserve_acp(self.req["slot_prefix"], None, 3)  # 首桥未发布，预检延后判外来
                    failed("run-2", "launch_lock_timeout")
                log = failed("run-3", "外来")
                self.assertIn("同意\u2028测试", log.read_text())
            mail.write_json(meta, dict(threads=dict(implement=dict(engine="antigravity", runs=["run-1","run-2","run-3","run-4"]))))
            self.assertEqual(bridge.run_bridge(self.request("run-4", thread="implement", meta_path=str(meta))), 0)
            from thread_model import cancelled_before_start
            for event in ("prompt", "session"):
                log.write_text(json.dumps({"acp":event}))
                self.assertFalse(cancelled_before_start(self.d, "implement", ["run-3"]))
            self.assertEqual(mail.load(meta)["threads"]["implement"]["ref"], "s")

    def test_slot_identity(self):
        prefix = self.req["slot_prefix"]
        row = dict(ppid="100", pgid="101", uid="501", comm="agy", start="Mon Dec 7 16:00:00 2026")
        with contextlib.ExitStack() as stack:
            fd, record, _, info = bridge.reserve_slot(prefix, stack, 3, "busy")
            info.update(bridge_pid=100, agy_pid=101, members={"101": row})
            for change in (dict(bridge_pid=200), dict(agy_pid=201), dict(sessionId=123)):
                bridge.write_slot(fd, **dict(info, **change))
                with self.assertRaisesRegex(RuntimeError, "无法核实"):
                    bridge.reserve_acp(prefix, None, 3)
            bridge.write_slot(fd, **info)
            with patch.object(bridge, "acp_processes", return_value={"101": dict(row, ppid="1", pgid="42", comm="(agy)")}):
                bridge.reserve_acp(prefix, None, 3)
            with patch.object(bridge, "acp_processes", return_value={"101": dict(row, ppid="1", uid="502")}):
                with self.assertRaisesRegex(RuntimeError, "外来"):
                    bridge.reserve_acp(prefix, None, 3)
            with patch.object(bridge, "acp_processes", return_value={"100": dict(row, ppid="1")}):
                bridge.reserve_acp(prefix, None, 3)  # live-S2 根先退出，桥仍持锁
            def lost(timeout):
                record.write_text('{"state":"unverified"}')
                stack.close()
                return {"101": row}
            with patch.object(bridge, "acp_processes", lost), self.assertRaisesRegex(RuntimeError, "人工核对"):
                bridge.reserve_acp(prefix, None, 3)

    def test_parallel(self):
        root, tickets = self.d, []
        for case in ("run-4", "run-5"):
            self.d = root
            self.mailbox(case, case[-1])
            proc = self.launch(case, timeout=40, thread="implement")
            self.addCleanup(proc.__exit__, None, None, None)
            tickets.append((self.d, case, proc))
            self.until((self.d / f"{case}.questions.json").exists)
        for directory, case, _ in tickets:
            self.d = directory
            self.assertIn("WAITING", self.cli("wait", "--no-report", rc=3))
            self.cli("steer", "steer-" + case)
        self.check("collision", 3, conversation_id="run-5", thread="other")
        self.assertIn("sessionId", self.summary["reason"])
        self.assertEqual(len((root/"starts").read_text().splitlines()), 2)
        hold = self.launch("hold")
        self.until((root/"ready").exists)
        self.check("fourth", 3)
        self.assertIn("并发已满", self.summary["reason"])
        self.assertEqual(bridge.verify_and_term(str(self.d/"hold.request.json"), hold.pid, True), 0)
        self.check("hold", 143, hold)
        events = self.check("orphan", 1)
        self.assertEqual([e["signal"] for e in events if "signal" in e], ["SIGTERM", "SIGKILL"])
        for self.d, case, proc in reversed(tickets):
            self.cli("answer", "answer-" + case)
            self.check(case, 0, proc)

    def test_adopted(self):
        sleeper = self.d / f"marked-sleep-{os.getpid()}"
        self.env.update(FOREMAN_AGY_PROCESS_PATTERN=sleeper.name, ACP_SLEEP=str(sleeper))
        sleeper.symlink_to("/bin/sleep")
        proc = self.launch("hold", timeout=15)
        try:
            self.until(lambda: (self.d/"child").stat().st_size if (self.d/"child").exists() else False)
            pid = (self.d/"child").read_text()
            self.until(lambda: pid in mail.load(self.d/"slot.acp-cleanup.json")["members"])
            (self.d/"release-parent").touch()
            self.until((self.d/"ready").exists)
            row = bridge.acp_processes()[pid]
            self.assertEqual((row["ppid"], row["pgid"]), ("1", pid))
            self.assertIn(sleeper.name, row["comm"])
            self.check("startup", 3)
            self.assertEqual(len((self.d/"starts").read_text().splitlines()), 2)
            with subprocess.Popen([sleeper, "5"]) as foreign:
                try:
                    self.check("foreign", 3)
                    self.assertIn("外来", self.summary["reason"])
                finally:
                    foreign.terminate()
        finally:
            proc.terminate()
            self.check("hold", 143, proc)
        self.assertNotIn(pid, bridge.acp_processes())

    def test_other_slots(self):
        for suffix in ("json", "checking"):
            record = self.d / ("slot.2.acp-cleanup." + suffix)
            record.write_text('{"state":"unverified"}')
            self.check("blocked", 3)
            self.assertIn(str(record), self.summary["reason"])
            self.assertEqual(record.read_text(), '{"state":"unverified"}')
            record.unlink()

    def test_dialogue(self):
        self.mailbox("run-1")
        self.assertIn("已入箱，目标 run-1", self.cli("steer", "startup"))
        self.assertIn("--from-queue", self.cli("steer", "--from-queue", "1", rc=1))
        proc = self.launch("run-1", timeout=30)
        self.addCleanup(proc.__exit__, None, None, None)
        def current_question():
            try:
                return (self.d / "run-1.questions.json").read_text()
            except FileNotFoundError:  # 上题归档与下题发布之间没有当前文件
                return ""
        for i, value in enumerate(("MUL", "CINNAMON-130", "--cancel", "VIOLET"), 1):
            qid = f"run-1.{i}.q1"
            self.until(lambda: qid in current_question())
            self.assertIn(qid, self.cli("questions"))
            if i == 4:
                self.cli("steer", "--thread", "implement", "waiting")
                self.assertIn("steer 待送 1", self.cli("status"))
                self.assertIn("WAITING", self.cli("wait", "--no-report", rc=3))
                self.cli("answer", "--qid", "run-1.1.q1", value, rc=1)
            self.cli("answer", "--qid", qid, value)
        box = self.d/"run-1.steer"
        for i in (1, 2):
            self.until(lambda: len(list(box.glob("*.sent"))) == i)
            self.assertIn("已有答复，仍在等终态", self.cli("status"))
            (self.d/"instruction").write_text(f"active{i}")
            self.cli("steer", "--file", self.d/"instruction")
        events = self.check("run-1", 0, proc)
        self.assertEqual(sum(e.get("acp") == "response" for e in events), 4)
        self.assertEqual(len(list(box.glob("*.sent"))), 4)
        self.assertEqual(len(list(self.d.glob("*.questions.answered.json"))), 4)
        self.assertIn("该轮已结束，请随下一次 run 重新提交", self.cli("steer", "late", rc=1))
        self.cli("answer", "late", rc=1)
        mail.write_json(self.d/"meta.json", dict(threads=dict(review=dict(engine="antigravity", kind="review"))))
        self.assertIn("独立 review", self.cli("steer", "--thread", "review", "late", rc=1))

    def test_rejection(self):
        self.mailbox("run-2")
        proc = self.launch("run-2")
        self.until((self.d/"run-2.reply").exists)
        self.cli("steer", "reject")
        self.until((self.d/"run-2.questions.json").exists)
        self.cli("answer", "VIOLET")
        self.check("run-2", 1, proc)
        failed, = (self.d/"run-2.steer").glob("*.failed")
        self.assertEqual(mail.load(failed)["text"], "reject")

    def test_cancel_forms(self):
        for case in ("run-3", "review-1"):
            events = self.check(case, 0, question_timeout=1 if case == "run-3" else 30)
            self.assertEqual([e["state"] for e in events if e.get("acp") == "form"], ["timeout"]+["unsupported"]*3)

    def test_seal_and_partial_write(self):
        self.mailbox("run-1")
        client = ACPClient(None, None, lambda e: None, self.d/"run-1")
        client.phase = "session/prompt"
        async def race():
            # 旧 prompt 已结清，封口锁先后各到一件。先到的必须认领，即使写了一半就断管。
            async def seal():
                async with client.mail_lock():
                    return client.claim(False)
            with mail.runs_lock(self.d):
                closing = asyncio.create_task(seal())
                await asyncio.sleep(0)
                self.assertFalse(closing.done())
                client.box.mkdir()
                mail.write_json(client.box / "1.queued", {"text": "before"})
            batch = await closing
            self.assertIn("before", batch)
            class Broken:
                def write(self, data):
                    self.partial = data[:10]
                    raise BrokenPipeError
            client.writer = Broken()
            with self.assertRaises(BrokenPipeError):
                await client.prompt(batch)
            self.assertEqual(len(client.writer.partial), 10)
            await client.close_mail()
            self.assertIn("该轮已结束", self.cli("steer", "after", rc=1))
            unknown, = client.box.iterdir()
            self.assertEqual(unknown.suffix, ".unknown")
            self.assertIn("投递不明", self.cli("status"))
        asyncio.run(race())

    def test_merge(self):
        self.mailbox("run-1")
        apath = self.d / "run-1.answer.json"
        mail.write_json(self.d / "run-1.questions.json", {"questions": [{"id": "a"}, {"id": "b"}]})
        self.cli("answer", "--qid", "a", "甲")
        self.cli("answer", "--qid", "b", "乙")
        self.assertEqual(mail.load(apath), {"answers": {"a": ["甲"], "b": ["乙"]}})
        self.cli("answer", "统一")
        self.assertEqual(mail.load(apath), {"all": "统一"})
        self.cli("answer", "--qid", "a", "新甲")
        self.assertEqual(mail.load(apath), {"all": "统一", "answers": {"a": ["新甲"]}})
        apath.rename(self.d / "run-1.answer.json.consumed")
        self.cli("answer", "--qid", "a", "一次 甲", "--qid", "b", "一次 乙")
        expected = {"answers": {"a": ["一次 甲"], "b": ["一次 乙"]}}
        self.assertEqual(mail.load(apath), expected)
        self.cli("answer", "--qid", "a", "新甲", "--qid", "wrong", "乙", rc=1)
        self.assertEqual(mail.load(apath), expected)

    def test_first_question_archived(self):
        self.mailbox("run-2")
        # 首项仍在 glob 结果内，读取时已不存在。
        (self.d / "run-1.questions.json").symlink_to("gone")
        mail.write_json(self.d / "run-2.questions.json", {"questions": [{"id": "scope"}]})
        self.assertIn("run-2.questions.json", self.cli("questions"))

    def test_finished_questions(self):
        self.mailbox("run-4")
        for n, ext in enumerate(("rc", "cancelled", "lost", None), 1):
            stem = self.d / f"run-{n}"
            stem.with_suffix(".thread").write_text("implement")
            mail.write_json(stem.with_suffix(".questions.json"), {"questions": [{"id": "scope"}]})
            if ext:
                stem.with_suffix("." + ext).write_text("143")
        listing = self.cli("questions")
        self.assertEqual(listing.count("[scope]"), 1)
        self.assertIn("run-4.questions.json", listing)
        self.cli("answer", "--thread", "implement", "--qid", "scope", "新答复")
        self.assertEqual(mail.load(self.d / "run-4.answer.json"), {"answers": {"scope": ["新答复"]}})
        (self.d / "run-3.thread").write_text("other")  # 两线程均有终态
        (self.d / "run-4.rc").write_text("0")
        self.cli("answer", "--qid", "scope", "迟到", rc=1)
        self.assertEqual(list(self.d.glob("*.answer.json")), [self.d / "run-4.answer.json"])

    def test_queued_question(self):
        from codex_appserver import Runner
        self.mailbox("run-10")
        (self.d / "run-9.thread").write_text("implement")
        (self.d / "run-9.argv").touch()  # 失联旧轮，无终态
        mail.write_json(self.d / "run-9.questions.json", {"questions": [{"id": "scope"}]})
        runner = Runner(dict(question_timeout=5, questions_path=str(self.d / "run-10.questions.json"),
                             answer_path=str(self.d / "run-10.answer.json")))
        runner.server = unittest.mock.Mock()
        def foreground_timeout():
            (self.d / "run-10.rc").write_text("143")  # 排队耗尽前台时限，holder 仍在等答
            (self.d / "run-10.pid").unlink()
            listing = self.cli("questions")
            self.assertIn("run-10.questions.json", listing)
            self.assertNotIn("run-9.questions.json", listing)
            self.cli("answer", "--qid", "scope", "继续")
        runner.consume_steers = foreground_timeout
        runner.handle_questions(1, {"questions": [{"id": "scope"}]})
        runner.server.respond.assert_called_once_with(1, {"answers": {"scope": {"answers": ["继续"]}}})

    def test_dash_thread(self):
        self.mailbox("run-1")
        (self.d / "run-1.thread").write_text("--trial")
        mail.write_json(self.d / "run-1.questions.json", {"questions": [{"id": "scope"}]})
        for option in ("--qid", "--cancel", "--file", "--thread"):
            self.assertIn("缺少参数", self.cli("answer", "--thread", option, "误投", rc=1))
        self.cli("answer", "--thread", "--trial", "答复")
        self.assertEqual(mail.load(self.d / "run-1.answer.json"), {"all": "答复"})

    def test_question_threads(self):
        self.mailbox("run-1")
        mail.write_json(self.d / "run-1.questions.json", {"questions": [{"id": "scope"}]})
        for args in [(), ("",), ("a/b",), ("implement", "--thread", "implement")]:
            self.cli("answer", "误投", "--thread", *args, rc=1)
        for n in (2, 3):
            (self.d / f"run-{n}.thread").write_text("other")
            (self.d / f"run-{n}.questions.json").write_text("{")
        listing = self.cli("questions")
        for part in ("run-2 提问文件损坏", "run-3 提问文件损坏", "[scope]"):
            self.assertIn(part, listing)
        self.cli("answer", "--qid", "scope", "误投", rc=1)
        self.assertFalse(list(self.d.glob("*.answer.json")))
        self.cli("answer", "--thread", "implement", "明确")
        self.assertEqual(mail.load(self.d / "run-1.answer.json"), {"all": "明确"})

    def test_damaged_terminal_thread(self):
        self.mailbox("run-1")
        mail.write_json(self.d / "run-1.questions.json", {"questions": [{"id": "scope"}]})
        (self.d / "run-2.questions.json").write_text("{")
        (self.d / "run-2.thread").write_text("other")
        for ext in ("rc", "cancelled", "lost"):
            marker = self.d / f"run-2.{ext}"
            marker.touch()
            self.cli("answer", "--qid", "scope", ext)
            self.assertEqual(mail.load(self.d / "run-1.answer.json"), {"answers": {"scope": [ext]}})
            marker.unlink()
        (self.d / "run-2.rc").touch()
        (self.d / "run-2.thread").write_text("implement")
        self.cli("answer", "同线程不确定", rc=1)

    def test_model_options(self):
        from antigravity_acp import verify_model, ProtocolError
        base = "model-2-high"
        result = dict(configOptions=[dict(id=k, options=[dict(value=v) for v in values]) for k, values in
                                     [("model", ["model-2", base]), ("thought_level", ["low", "high"])]],
                      models=dict(availableModels=[dict(modelId=base), dict(modelId=base+"-low")]))
        req = dict(model_slug=base, bound_slug=base+"-low", model=base, effort="low", effort_override="")
        verify_model(req, result)  # 完整基础 ID 优先，不能把 high 当档位
        for name in ("model-2-low", "model-2-high-bad", "model-2"):
            with self.assertRaises(ProtocolError):
                verify_model(dict(req, model_slug=name), result)

    def test_pre_prompt_guards(self):
        self.check("no_consent", 3, full_access_reason="true")
        self.assertFalse((self.d / "starts").exists())
        path = self.d / "meta.json"
        mail.write_json(path, dict(threads=dict(task=dict(engine="antigravity", ref="changed", runs=["conflict"]))))
        self.check("conflict", 3, meta_path=str(path), thread="task")
        self.assertEqual(self.summary["reason"], "thread_conflict")
        self.assertFalse(self.summary["prompt_ready"])
        self.assertEqual(mail.load(path)["threads"]["task"]["ref"], "changed")

    def test_codes(self):
        for case, rc in (("startup", 3), ("auth", 4), ("quota", 4), ("business", 1), ("last", 6), ("ok", 0)):
            self.check(case, rc, out_path=str(self.d / "out"))
            self.assertEqual(self.summary["prompt_ready"], case not in ("startup", "auth"))
        self.assertEqual(len((self.d / "starts").read_text().splitlines()), 6)
        self.assertEqual((self.d / "out").read_text(), "  ## STATUS  \n答复")
        self.env["FOREMAN_AGY_PROCESS_PATTERN"] = ".*"
        self.check("foreign", 3)
        self.assertIn("外来", self.summary["reason"])

    @trace_on_failure
    def test_cancel(self):
        for release in (True, False):
            proc = self.launch("hold", concurrency=1, timeout=10 if release else self.HOLD_TIMEOUT)
            if release:
                for _ in range(100):
                    if (self.d / "ready").exists():
                        break
                    time.sleep(.05)
                self.check("busy", 3)
                self.assertIn("并发", self.summary["reason"])
                self.assertEqual(bridge.verify_and_term(str(self.d / "hold.request.json"), proc.pid, True), 0)
            events = self.check("hold", 143, proc)
            self.assertEqual([e["choice"] for e in events if "choice" in e], ["cancel", "cancelled"])
            self.assertEqual([e["status"] for e in events if e.get("acp") == "late_tool"], ["failed"])

    @trace_on_failure
    def test_orphan(self):
        events = self.check("orphan", 1)
        self.assertEqual(self.summary["failure_phase"], "cleanup")
        self.assertEqual([e["signal"] for e in events if "signal" in e], ["SIGTERM", "SIGKILL"])
        self.assertNotIn((self.d / "child").read_text(), bridge.acp_processes())
        self.assertFalse((self.d / "slot.acp-cleanup.json").exists())

    def test_residual(self):
        record = self.d / "slot.acp-cleanup.json"
        sample = bridge.ACPFamily.sample
        with patch.dict(os.environ, self.env, ACP_CASE="orphan"), patch.object(bridge, "SELFTEST", True), \
                patch.object(bridge.ACPFamily, "sample", lambda family, sig=None: sample(family)):
            self.assertEqual(bridge.run_bridge(self.request("orphan")), 1)
        self.assertEqual(json.loads(record.read_text())["state"], "residual")
        self.check("blocked", 3)
        self.assertIn("人工核对", self.summary["reason"])
        child = (self.d / "child").read_text()
        for _ in range(90):
            if child not in bridge.acp_processes():
                break
            time.sleep(.1)
        self.check("clear", 0)
        self.assertFalse(record.exists())

    def test_delivery(self):
        self.check("fast_auth", 4)
        self.assertEqual((self.summary["failure_phase"], self.summary["prompt_ready"]), ("protocol", False))
        self.check("bad", 1, out_path=str(self.d / "absent/out"))
        self.assertEqual((self.summary["failure_phase"], self.summary["phase"]), ("delivery", "session/prompt"))
        write, out = bridge.write_out_file, self.d / "out"
        def interrupt(path, body):
            write(path, body)
            if path == out and "rc=143" not in body:
                os.kill(os.getpid(), signal.SIGTERM)
        with patch.dict(os.environ, self.env, ACP_CASE="ok"), patch.object(bridge, "SELFTEST", True), patch.object(bridge, "write_out_file", interrupt):
            self.assertEqual(bridge.run_bridge(self.request("ok", out_path=str(out))), 143)
        self.assertEqual(json.loads((self.d / "ok.log").read_text().splitlines()[-1])["_foreman"]["rc"], 143)
        self.assertEqual((self.d / "ok.rc").read_text(), "143")
        self.assertEqual(out.read_text(), (self.d / "ok.last.md").read_text())
        self.assertIn("rc=143", out.read_text())

        def fail_rewrite(path, body):
            if path == out and "rc=143" in body:
                raise OSError(errno.ENOSPC, "out")
            interrupt(path, body)
        with patch.dict(os.environ, self.env, ACP_CASE="ok"), patch.object(bridge, "SELFTEST", True), patch.object(bridge, "write_out_file", fail_rewrite):
            self.assertEqual(bridge.run_bridge(self.request("rewrite", out_path=str(out))), 143)
        summary = json.loads((self.d / "rewrite.log").read_text().splitlines()[-1])["_foreman"]
        self.assertEqual((summary["rc"], summary["rewrite_failed_targets"]), (143, ["out_path"]))
        self.assertEqual((self.d / "rewrite.rc").read_text(), "143")
        self.assertIn("rc=143", (self.d / "rewrite.last.md").read_text())
        self.assertNotIn("rc=143", out.read_text())

    def test_exiting(self):
        # #44 两次 conflict 的身份字段。旧事件没有 stat，用不带 E 的状态回放。
        for pid, parent, group, second, comm, after in (
            ("75785", "74977", "75785", "34", "/opt/homebrew/Cellar/node@24/24.16.0/bin/node", "(node)"),
            ("71291", "71215", "71215", "26", ".venv/bin/python3", "(python3.12)"),
        ):
            start = f"Wed Dec 16 15:06:{second} 2026"
            old = dict(ppid=parent, pgid=group, uid="501", start=start, comm=comm)
            for stat in ("S", "?E", "Z+"):
                family = bridge.ACPFamily(self.d / "ledger.json", group, {pid: old})
                bridge_row = f"{os.getpid()} 1 9 501 S {start} bridge"
                with patch.object(subprocess, "run") as ps, patch.object(os, "kill") as kill:
                    ps.return_value.stdout = f"{bridge_row}\n{pid} 1 {group} 501 {stat} {start} {after}"
                    self.assertEqual(family.sample(), {pid} if stat == "S" else False)
                    ps.return_value.stdout = bridge_row
                    self.assertFalse(family.sample(signal.SIGTERM))
                    kill.assert_not_called()
                    self.assertFalse(family.unverified)

    def test_exiting_parent(self):
        path, start = self.d / "slot.acp-cleanup.json", "Wed Dec 16 15:06:26 2026"
        root = dict(ppid=str(os.getpid()), pgid="66846", uid="501", start=start, comm="agy")
        family = bridge.ACPFamily(path, "66846", {"66846": root, "74977": dict(root, ppid="66846", comm="node")})
        family.save("unverified")
        with patch.object(subprocess, "run") as ps, patch.object(os, "kill") as kill:
            ps.return_value.stdout = (f"{os.getpid()} 1 9 501 S {start} bridge\n74977 1 66846 501 ?E {start} (node)\n"
                                      f"75785 74977 75785 501 S {start} node")
            with self.assertRaisesRegex(RuntimeError, "1 个 PID 75785，存活进程组 75785"):
                bridge.recheck_acp(path, [])
            self.assertEqual(mail.load(path)["members"]["75785"]["pgid"], "75785")
            self.assertEqual(family.sample(signal.SIGTERM), {"75785"})
            kill.assert_not_called()

    def test_conflicted_exiting_parent(self):
        parent = dict(ppid="100", pgid="101", uid="501", start="Thu Dec 17 07:24:30 2026", comm="node")
        child = dict(parent, ppid="101", pgid="103")
        family = bridge.ACPFamily(self.d/"ledger.json", "100", {"101": parent})
        with patch.object(bridge, "acp_processes") as ps, patch.object(os, "kill") as kill:
            ps.side_effect = [{"101": dict(parent, uid="0"), "103": child},
                              {"101": dict(parent, stat="?E", pgid="120"), "103": child},
                              {"103": dict(child, ppid="1")}]
            for _ in range(3): family.sample(signal.SIGTERM)
            kill.assert_not_called()
            self.assertNotIn("103", family.members)

    def test_adopted_descendants(self):
        for root, parent, child, group in (("68777", "74977", "75785", "75785"),
                                           ("76315", "71215", "71291", "71215")):
            path = self.d / "slot.acp-cleanup.json"
            row = dict(ppid=root, pgid=parent, uid="501", start="Wed Dec 16 15:06:26 2026", comm="node")
            process = dict(row, ppid=parent, pgid=group)
            family = bridge.ACPFamily(path, root, {root: dict(row, ppid=str(os.getpid()), pgid=root), parent: row})
            with patch.object(bridge, "acp_processes") as ps, patch.object(os, "kill") as kill:
                ps.return_value = {parent: dict(row, ppid="1", comm="(node)"), child: process}
                self.assertEqual(family.sample(), {parent, child})
                kill.assert_not_called()
                self.assertEqual(mail.load(path)["members"][child], process)
                ps.return_value = {child: dict(process, ppid="1")}
                self.assertEqual(family.sample(), {child})
                self.assertFalse(family.unverified)
                ps.return_value = {}
                self.assertFalse(family.sample())

    def test_adopted_survivor(self):
        old = dict(ppid="45235", pgid="45383", uid="501", start="Thu Dec 17 07:24:30 2026",
                   comm="/opt/homebrew/Cellar/node@24/24.16.0/bin/node")
        path = self.d / "slot.acp-cleanup.json"
        for survives in (False, True):
            family = bridge.ACPFamily(path, "45383", {"45383": old})
            client = Mock(abort_answer=None, pending={}, drain_received=AsyncMock())
            with patch.object(bridge, "acp_processes") as ps, patch.object(os, "kill") as kill, \
                    patch.object(bridge, "SELFTEST", True), patch.dict(os.environ, FOREMAN_TEST_ACP_SCALE=".05"):
                ps.return_value = {"45383": dict(old, ppid="1", comm="(node)", stat="Ss")}
                self.assertEqual([family.sample() for _ in range(3)], [{"45383"}] * 3)
                self.assertEqual(family.members["45383"], dict(old, comm="(node)", current_ppid="1"))
                if not survives:
                    ps.return_value = {}
                kill.side_effect = lambda *_: ps.return_value.clear()
                self.assertEqual(asyncio.run(bridge.reap_acp(client, family, Mock(returncode=0),
                                 Mock(done=lambda: True), Mock(when=None))), survives)
                if survives:
                    kill.assert_called_once_with(45383, signal.SIGTERM)
                else:
                    kill.assert_not_called()
                self.assertFalse(family.unverified or path.exists())

    def test_tracking_lost(self):
        sample = bridge.ACPFamily._sample
        path = self.d / "slot.acp-cleanup.json"
        def inject(f, sig, state):
            if not f.published or (f.phase != "tool" and not f.lost):
                return sample(f, sig, state)
            child = dict(f.members[f.root], ppid=f.root, pgid="999999", uid="501")
            f.members["999999"] = child
            rows = bridge.acp_processes()
            rows["999999"] = dict(child, uid="502", stat="Ss")
            with patch.object(bridge, "acp_processes", return_value=rows):
                return sample(f, sig, state)
        for case, rc, reason in (("ok", 0, "latest"), ("last", 6, "no_report")):
            with patch.dict(os.environ, self.env, ACP_CASE=case), patch.object(bridge, "SELFTEST", True), \
                    patch.object(bridge.ACPFamily, "_sample", inject), patch.object(os, "kill") as kill:
                self.assertEqual(bridge.run_bridge(self.request(case, out_path=str(self.d/"out"))), rc)
                self.assertNotIn(999999, [c.args[0] for c in kill.call_args_list])
            events = list(map(json.loads, (self.d/f"{case}.log").read_text().splitlines()))
            summary = events[-1]["_foreman"]
            self.assertEqual((summary["rc"], summary["reason"], summary["cleanup_unverified"]), (rc, reason, True))
            body = (self.d/f"{case}.last.md").read_text()
            self.assertEqual(body, (self.d/"out").read_text())
            self.assertIn(f"清理未核清，账本 {path}，下次派发前会自动复查", body)
            self.assertEqual("ACP 本轮失败" in body, bool(rc))
            if rc:
                self.assertIn(summary["cleanup_note"].strip(), summarize.scan(events)["notices"])
            else:
                self.assertEqual(summarize.scan(events)["final"], body)
                self.assertTrue(body.endswith("  ## STATUS  \n答复"))
            book = mail.load(path.rename(self.d/"lost"))
            self.assertEqual([{k: e[k] for k in book["lost"]} for e in events if e.get("acp") == "tracking_lost"], [book["lost"]])
            self.assertEqual((book["state"], book["lost"]["path"], book["lost"]["new"]["stat"]), ("unverified", "conflict", "Ss"))

    def test_tracking_recovered(self):
        sample = bridge.ACPFamily._sample
        def inject(f, sig, state):
            if f.phase == "tool" and not f.lost:
                if path == "publish":
                    rows = {f.root: dict(f.members[f.root], comm="exec")}
                    with patch.object(bridge, "acp_processes", return_value=rows), patch.object(f, "publish", side_effect=OSError):
                        return sample(f, sig, state)
                with patch.object(bridge, "PS_WINDOW", 0), patch.object(bridge, "acp_processes", side_effect=subprocess.TimeoutExpired("ps", 2)):
                    return sample(f, sig, state)
            return sample(f, sig, state)
        for path in ("exception", "publish"):
            with patch.dict(os.environ, self.env, ACP_CASE="ok"), patch.object(bridge, "SELFTEST", True), \
                    patch.object(bridge.ACPFamily, "_sample", inject):
                self.assertEqual(bridge.run_bridge(self.request("recover")), 0)
            events = list(map(json.loads, (self.d/"recover.log").read_text().splitlines()))
            self.assertEqual([e["path"] for e in events if e.get("acp") == "tracking_lost"], [path])
            self.assertEqual(events[-1]["_foreman"]["reason"], "latest")
            self.assertFalse(events[-1]["_foreman"]["cleanup_unverified"])
            self.assertFalse((self.d/"slot.acp-cleanup.json").exists())

    async def timed_run(self, count=0, cost=.06, exit_at=2.93, late=None):
        # 仅替换启动握手、传输、时钟和 ps，实际消费队列并经过回收、交付、写 rc。
        clock = 0.
        stop = threading.Event()
        stop.when = None
        stem = self.d / f"timed-{count}-{cost}-{late}"
        proc = Mock(pid=100, returncode=None, stdout=asyncio.StreamReader())
        root = dict(ppid=str(os.getpid()), pgid="100", uid="501", start="Wed Dec 16 15:06:26 2026", comm="agy")
        async def start(client, req, ref):
            client.sid, client.phase = "s", "session/prompt"
            client.emit("session")
        async def write(client, method, **msg):
            if method != "session/prompt":
                return
            def update(**data):
                client.enqueue(dict(jsonrpc="2.0", method="session/update", params=dict(sessionId="s", update=data)))
            for i in range(count):
                update(sessionUpdate="tool_call", toolCallId=str(i), status="in_progress", name="run_command")
            if not count:
                update(sessionUpdate="agent_message_chunk", messageId="m", content=dict(type="text", text="## STATUS"))
                client.enqueue(dict(jsonrpc="2.0", id=msg["id"], result=dict(stopReason="end_turn")))
                if late:
                    def close():
                        client.enqueue(dict(jsonrpc="2.0", id=msg["id"], error=dict(code=-32603, message="late_error")))
                        proc.stdout.feed_eof()
                    proc.stdin.close.side_effect = close
        async def sleep(seconds):
            nonlocal clock
            clock += seconds
            await tick(0)
        def sample(timeout):
            nonlocal clock
            if late and late != "normal":
                uid = "501" if ps.call_count == 1 else "502"
                child = {"101": dict(root, ppid="100", pgid="101", uid=uid)}
                if proc.stdin.close.called:
                    proc.returncode = 0
                    return child if late == "residual" else {}
                return {"100": root, **child}
            if count and ps.call_count > 1:
                if not stop.is_set():
                    stop.when = clock
                    stop.set()
                clock += timeout
                raise subprocess.TimeoutExpired("ps", timeout)
            if proc.stdin.close.called:
                clock += min(cost, timeout)
                if timeout < cost:
                    raise subprocess.TimeoutExpired("ps", timeout)
                if clock >= exit_at:
                    proc.returncode = 0
                    return {}
            return {"100": root}
        tick = asyncio.sleep
        if not count:
            proc.stdin.close.side_effect = proc.stdout.feed_eof
        req = dict(self.req, slot_prefix=str(stem)+".slot", last_path=str(stem)+".last", out_path=str(self.d/"absent/out"))
        if late:
            req.pop("out_path")
        with contextlib.ExitStack() as stack, patch.object(time, "monotonic", lambda: clock), \
                patch.object(asyncio, "sleep", sleep), patch.object(ACPClient, "start", start), patch.object(ACPClient, "write", write), \
                patch("antigravity_acp.open_acp", return_value=proc), patch.object(bridge, "live_agy_processes", return_value=[]), \
                patch.object(bridge, "acp_processes", side_effect=sample) as ps, patch.object(os, "kill") as kill, \
                patch.object(bridge, "SELFTEST", True), patch.dict(os.environ, FOREMAN_TEST_ACP_TRACE="1", FOREMAN_TEST_ACP_SCALE="1"):
            rc = await bridge.run_acp(req, stem, Path(str(stem)+".log"), Path(str(stem)+".stderr"), stack, stop)
            kill.assert_not_called()
        self.assertEqual(Path(str(stem)+".rc").read_text(), str(rc))
        events = list(map(json.loads, Path(str(stem)+".log").read_text().splitlines()))
        self.assertEqual(sum(e.get("acp") == "tool" for e in events), count)
        if late:
            self.assertEqual([e["reason"] for e in events if e.get("acp") == "protocol_error"], ["unexpected_reply"])
            self.assertEqual([e["path"] for e in events if e.get("acp") == "tracking_lost"],
                             [] if late == "normal" else ["conflict"])
        if count:
            self.assertEqual([(e["count"], e["failures"]) for e in events if e.get("acp") == "slow_ps"], [(12, 12)])
        return events[-1]["_foreman"], next(e["at"] for e in events if e.get("event") == "reap_start"), clock

    def test_late_error_after_tracking_loss(self):
        for late in ("normal", "clean", "residual"):
            with self.subTest(late=late):
                summary, _, _ = asyncio.run(self.timed_run(late=late))
                self.assertEqual(summary["cleanup_unverified"], late == "residual")
                self.assertEqual((summary["rc"], summary["reason"], summary["failure_phase"]),
                                 (1, "unexpected_reply", "protocol"))

    def test_stop_queue(self):
        for count in (1, 2, 5):
            with self.subTest(count=count):
                summary, entered, finished = asyncio.run(self.timed_run(count))
                self.assertEqual((summary["rc"], entered, finished), (143, 2, 22))
                self.assertTrue(summary["cleanup_unverified"])

    def test_natural_exit_delivery(self):
        for cost, exit_at in ((.06, 2.93), (.2, 2.85), (.8, 1.9)):
            with self.subTest(cost=cost):
                summary, _, _ = asyncio.run(self.timed_run(cost=cost, exit_at=exit_at))
                self.assertEqual((summary["failure_phase"], summary["phase"]), ("delivery", "session/prompt"))
                self.assertEqual(summary["reason"], "out_copy_failed")

    def test_reap_previous_group(self):
        path = self.d/"slot.acp-cleanup.json"
        root = dict(ppid=str(os.getpid()), pgid="100", uid="501", start="Thu Dec 17 07:24:30 2026", comm="agy")
        child = dict(root, ppid="100", pgid="120")
        orphan = {"120": dict(child, ppid="1")}
        family = bridge.ACPFamily(path, "100", {"100": root, "101": child})
        family.save("tracking")
        client = Mock(abort_answer=None, pending={}, drain_received=AsyncMock())
        with patch.object(bridge, "acp_processes") as ps, patch.object(os, "kill") as kill, \
                patch.object(bridge, "SELFTEST", True), patch.dict(os.environ, FOREMAN_TEST_ACP_SCALE=".01"):
            ps.return_value = {"101": child, **orphan}
            family.sample()
            self.assertEqual(family.group_only, {"120"})
            ps.return_value.update({"101": dict(child, pgid="130"), "130": dict(child, ppid="1", pgid="130")})
            family.sample()
            self.assertEqual(family.group_only, {"120", "130"})
            ps.return_value = orphan
            asyncio.run(bridge.reap_acp(client, family, Mock(returncode=0), Mock(done=lambda: True), Mock(when=None)))
            kill.assert_not_called()
            self.assertTrue(path.exists())
            book = mail.load(path)
            self.assertEqual(book["state"], "residual")
            self.assertIn("120", book["pgids"])
            for state in ("residual", "unverified"):
                mail.write_json(path, dict(book, state=state))
                with self.assertRaisesRegex(RuntimeError, "仅同组 PID 120"):
                    bridge.recheck_acp(path, [])
                self.assertTrue(path.exists())
            kill.assert_not_called()

    def test_reap_nonroot_group(self):
        async def run(recover):
            path = self.d / "slot.acp-cleanup.json"
            root = dict(ppid=str(os.getpid()), pgid="76315", uid="501", start="Wed Dec 16 15:06:26 2026", comm="agy")
            parent = dict(root, ppid="76315", pgid="71215", comm="python")
            orphan = {"71291": dict(parent, ppid="1")}
            family = bridge.ACPFamily(path, "76315", {"76315": root, "71215": parent})
            family.save("tracking")
            clock = 0.
            async def sleep(seconds):
                nonlocal clock
                clock += seconds
            def sample(timeout):
                nonlocal clock
                if ps.call_count == 1:
                    return {"71215": parent}
                if recover and ps.call_count > 2:
                    return orphan
                clock += timeout
                raise subprocess.TimeoutExpired("ps", timeout)
            client = Mock(abort_answer=None, pending={}, drain_received=AsyncMock())
            with patch.object(time, "monotonic", lambda: clock), patch.object(asyncio, "sleep", sleep), \
                    patch.object(bridge, "acp_processes", side_effect=sample) as ps, patch.object(os, "kill") as kill:
                await bridge.reap_acp(client, family, Mock(returncode=0), Mock(done=lambda: True), Mock(when=None))
                self.assertEqual(mail.load(path)["state"], "residual")
                if recover:
                    client.emit.assert_called_with("group_only", pids=["71291"])
                ps.side_effect, ps.return_value = None, orphan
                with self.assertRaisesRegex(RuntimeError, "仅同组 PID 71291"):
                    bridge.recheck_acp(path, [])
                self.assertNotIn("71291", mail.load(path)["members"])
                kill.assert_not_called()
        for recover in (True, False):
            with self.subTest(recover=recover):
                asyncio.run(run(recover))

    def test_reap_budget(self):
        async def run(cancel, fast=False):
            clock = 0.
            points = []
            stop = threading.Event()
            stop.when = None
            def advance(seconds):
                nonlocal clock
                clock += seconds
            async def sleep(seconds):
                advance(seconds)
            def timeout(timeout):
                self.assertGreater(timeout, 0)
                self.assertLessEqual(timeout, 2)
                if fast:
                    advance(min(timeout, .01))
                    raise subprocess.CalledProcessError(1, "ps")
                advance(timeout)
                raise subprocess.TimeoutExpired("ps", timeout)
            def emit(kind, **data):
                if kind == "reap":
                    points.append((data["signal"], clock))
            path = self.d / "slot.acp-cleanup.json"
            family = bridge.ACPFamily(path, "100", {})
            client = Mock(abort_answer=None, pending={1: ("session/prompt", None)} if cancel else {},
                          emit=emit, write=AsyncMock(), drain_received=AsyncMock())
            proc, reader = Mock(returncode=None), Mock()
            reader.done.return_value = False
            with patch.object(time, "monotonic", lambda: clock), patch.object(asyncio, "sleep", sleep), \
                    patch.object(bridge, "write_json", wraps=bridge.write_json) as save, patch.object(bridge, "SELFTEST", False), \
                    patch.object(bridge, "acp_processes", side_effect=timeout) as ps, patch.object(os, "kill") as kill:
                self.assertFalse(await bridge.reap_acp(client, family, proc, reader, stop))
                kill.assert_not_called()
                save.assert_called_once()
                self.assertLess(ps.call_count, 180)
            offset = 7 if cancel else 0
            self.assertEqual(points, [("SIGTERM", offset + 3), ("SIGKILL", offset + 13)])
            self.assertEqual(clock, offset + 15)
            self.assertLess(clock, 25)
            self.assertEqual(mail.load(path)["state"], "unverified")
        for cancel in (False, True):
            asyncio.run(run(cancel))
        asyncio.run(run(False, fast=True))

    def test_pool_budget(self):
        root = dict(ppid="99", pgid="100", uid="501", start="Wed Dec 16 15:06:26 2026", comm="agy")
        book = dict(state="unverified", bridge_pid=99, root="100", members={"100": root})
        for slot in ("slot", "slot.1"):
            mail.write_json(self.d / (slot + ".acp-cleanup.json"), book)
        clock = 0.
        def snapshot(timeout):
            nonlocal clock
            if not clock:
                clock += .75
                return {}
            clock += timeout
            raise subprocess.TimeoutExpired("ps", timeout)
        with patch.object(time, "monotonic", lambda: clock), patch.object(bridge, "acp_processes", side_effect=snapshot):
            with self.assertRaisesRegex(RuntimeError, "人工核对.*checking"):
                bridge.reserve_slot(self.req["slot_prefix"], None, 1)
            self.assertEqual(clock, 1.)

    def test_incomplete_ps(self):
        start = "Wed Dec 16 15:06:26 2026"
        root = dict(ppid=str(os.getpid()), pgid="100", uid="501", start=start, comm="agy")
        table = f"{os.getpid()} 1 9 501 S {start} bridge\n100 {os.getpid()} 100 501 S {start} agy"
        for incomplete in ("200 1", f"200 1 200 501 S {start}"):
            with self.subTest(incomplete=incomplete):
                family = bridge.ACPFamily(self.d / "ledger", "100", {"100": root})
                with patch.object(subprocess, "run", side_effect=[Mock(stdout=table+"\n"+incomplete), Mock(stdout=table)]):
                    self.assertIsNone(family.sample())
                    self.assertEqual(family.sample(), {"100"})
                    self.assertEqual((family.failed_since, family.ps_failures, family.unverified), (None, 1, False))

    def test_ps_unknown(self):
        root = dict(ppid=str(os.getpid()), pgid="100", start="Wed Dec 16 15:06:26 2026", comm="agy", uid="501")
        path = self.d / "slot.acp-cleanup.json"
        family = bridge.ACPFamily(path, "100", {"100": root})
        error = subprocess.TimeoutExpired("ps", 2)
        with patch.object(time, "monotonic", return_value=0) as clock, patch.object(os, "kill") as kill, \
                patch.object(bridge, "acp_processes", side_effect=[error, {"100": root}, error,
                    subprocess.CalledProcessError(1, "ps"), ValueError("missing lstart")]) as ps:
            self.assertIsNone(family.sample(signal.SIGTERM))
            ps.assert_called_once_with(timeout=2)
            self.assertEqual(family.members, {"100": root})
            self.assertEqual(family.sample(), {"100"})
            clock.return_value = 29
            self.assertIsNone(family.sample())
            clock.return_value = 58
            self.assertIsNone(family.sample())
            self.assertFalse(family.unverified or path.exists())
            clock.return_value = 59
            self.assertIsNone(family.sample())
            self.assertEqual(family.lost["error"], "ValueError")
            self.assertEqual(mail.load(path)["state"], "unverified")
            kill.assert_not_called()
        with patch.object(bridge, "acp_processes", return_value={}):
            self.assertTrue(bridge.recheck_acp(path, []))
            self.assertFalse(path.exists())

    def test_tracking_gap(self):
        # 根身份核实后、会话发布前失核仍然阻断。
        sample = bridge.ACPFamily._sample
        def inject(f, sig, state):
            result = sample(f, sig, state)
            if f.phase == "initial":
                raise subprocess.TimeoutExpired("ps", 2)
            return result
        with patch.dict(os.environ, self.env, ACP_CASE="ok"), patch.object(bridge, "SELFTEST", True), \
                patch.object(bridge.ACPFamily, "_sample", inject):
            self.assertEqual(bridge.run_bridge(self.request("gap")), 1)
        path = self.d / "slot.acp-cleanup.json"
        book = mail.load(path)
        self.assertEqual(book["state"], "unverified")
        self.assertEqual(book["lost"]["error"], "TimeoutExpired")
        with patch.object(bridge, "acp_processes", return_value=book["members"]):
            with self.assertRaisesRegex(RuntimeError, "存活成员"):
                bridge.recheck_acp(path, [])
        self.assertEqual(mail.load(path), book)
        self.check("recovered", 0)

    def test_killed_bridge(self):
        prefix = self.req["slot_prefix"]
        path = self.d/"slot.1.acp-cleanup.json"
        root = dict(ppid="86212", pgid="86300", uid="501", start="Tue Dec 15 16:58:57 2026", comm="agy")
        tracking = dict(state="tracking", bridge_pid=86212, root="86300", members={"86300":root})
        with patch.object(bridge, "live_agy_processes", return_value=[]) as foreign, patch.object(bridge, "acp_processes", return_value={}) as ps:
            mail.write_json(path, tracking)
            bridge.reserve_acp(prefix, None)
            self.assertFalse(path.exists())
            for row in (dict(root, ppid="1"), dict(root, start="new", pgid="42")):
                mail.write_json(path, tracking)
                ps.return_value = {"86300":row}
                label = "已核实存活" if row["ppid"] == "1" else "代次冲突.*已复用.*"
                with self.assertRaisesRegex(RuntimeError, label + " PID 86300"):
                    bridge.reserve_acp(prefix, None)
                self.assertEqual(mail.load(path)["state"], "residual")
            mail.write_json(path, dict(state="spawning", bridge_pid=86212))
            foreign.return_value = ["foreign"]
            with self.assertRaisesRegex(RuntimeError, "外来"):
                bridge.reserve_acp(prefix, None)
            self.assertEqual(mail.load(path)["state"], "spawning")
            foreign.return_value = []
            bridge.reserve_acp(prefix, None)
            self.assertFalse(path.exists())

            with contextlib.ExitStack() as held:
                fd, _, _, info = bridge.reserve_slot(prefix, held, 3, "busy")
                bridge.write_slot(fd, **dict(info, bridge_pid=100, agy_pid=101, members={"101":dict(root, ppid="100", pgid="101")}))
                mail.write_json(path, tracking)
                def drop_bridge(timeout):
                    bridge.fcntl.flock(fd, bridge.fcntl.LOCK_UN)
                    return {}
                ps.side_effect, foreign.side_effect = drop_bridge, [[], ["orphan"]]
                with self.assertRaisesRegex(RuntimeError, "外来"), contextlib.ExitStack() as new:
                    bridge.reserve_acp(prefix, new, 3)
                self.assertFalse(foreign.call_args.kwargs["roots"])

    def test_tracking_enospc(self):
        self.enterContext(patch.object(bridge, "live_agy_processes", return_value=[]))
        root = dict(ppid=str(os.getpid()), pgid="55887", uid="501", comm="agy", start="Mon Dec 14 13:24:59 2026")
        child = dict(root, ppid="55887", pgid="58172", comm="Python")
        for fail in (False, True):
            with self.subTest(rename_fails=fail), patch.object(bridge, "acp_processes", return_value={"55887":root}) as ps:
                prefix = str(self.d / f"slot-{fail}")
                path = Path(prefix + ".acp-cleanup.json")
                family = bridge.ACPFamily(path, "55887", {})
                family.sample()  # T:81
                rename = patch.object(Path, "rename", side_effect=OSError(errno.ENOSPC, "rename")) if fail else contextlib.nullcontext()
                with rename, patch.object(bridge, "write_json", side_effect=OSError(errno.ENOSPC, "ledger")):
                    ps.return_value.update({"58172":child, "55917":dict(root, ppid="55887", comm="node"), "56150":dict(root, ppid="55917", comm="node")})
                    self.assertIsNone(family.sample())  # T:82
                    family.sample()  # T:83
                if fail:
                    self.assertEqual(path.stat().st_mode & 0o777, 0o400)
                    family.save("unverified")  # 写盘恢复也不能解除只读封存
                    self.assertIn("58172", mail.load(path)["members"])
                    self.assertEqual(path.stat().st_mode & 0o777, 0o400)
                    ps.return_value = {}
                    with self.assertRaisesRegex(RuntimeError, "人工核对"):
                        bridge.recheck_acp(path, [])
                else:
                    path = path.with_suffix(".checking")
                ps.return_value = {"58172":dict(child, ppid="1")}
                for _ in range(3):  # T:84–86，写盘恢复
                    with self.assertRaisesRegex(RuntimeError, "人工核对" if fail else "已封存.*checking"):
                        bridge.reserve_acp(prefix, None)
                    self.assertTrue(path.exists())

    def test_unverified(self):
        path = self.d / "slot.acp-cleanup.json"
        checking = path.with_suffix(".checking")
        root = dict(ppid="99", pgid="100", start="Wed Dec 16 15:06:26 2026", comm="agy", uid="501")
        child = dict(root, ppid="100", pgid="101", comm="node")
        changed = dict(child, pgid="102", start="Wed Dec 16 15:06:27 2026")
        old = dict(state="unverified", root="100", bridge_pid=99, members={"100": root, "101": child},
                   lost=dict(path="conflict", pid="101", old=child, new=changed))
        def sample(timeout):
            self.assertTrue(checking.exists())
            self.assertFalse(path.exists())
            return rows
        with patch.object(bridge, "acp_processes", side_effect=sample), patch.object(os, "kill") as kill:
            for rows, detail in (
                ({"100": root, "101": child}, "2 个 PID 100, 101，存活进程组 100, 101"),
                ({"101": dict(changed, pgid="900")}, "1 个 PID 101，存活进程组 无"),
                ({"200": child, "201": changed}, "0 个 PID 无，存活进程组 101, 102，仅同组 PID 200, 201"),
                ({"101": dict(child, ppid="1", comm="(node)")}, "1 个 PID 101，存活进程组 101"),
                ({"101": dict(child, pgid="900", start="Wed Dec 16 15:06:28 2026")}, None),
                ({}, None),
            ):
                path.write_text(json.dumps(old))
                if detail:
                    with self.assertRaisesRegex(RuntimeError, detail):
                        bridge.recheck_acp(path, [])
                    self.assertEqual(mail.load(path), old)
                else:
                    with contextlib.redirect_stderr(io.StringIO()) as log:
                        self.assertTrue(bridge.recheck_acp(path, []))
                    event = json.loads(log.getvalue())
                    archive = Path(event["archive"])
                    self.assertEqual(archive.parent.parent, self.d / "acp-cleanup-archive")
                    self.assertEqual(archive.read_bytes(), json.dumps(old).encode())
                    self.assertEqual((event["state"], event["ledger"], event["member_count"]),
                                     ("auto_archived", str(path), 2))
                    self.assertFalse(path.exists() or checking.exists())
            kill.assert_not_called()
        path.write_text(json.dumps(old))
        with patch.object(bridge, "acp_processes", side_effect=[{"101": dict(child, ppid="1", comm="(node)")}, {}]):
            with self.assertRaisesRegex(RuntimeError, "存活成员"):
                bridge.recheck_acp(path, [])
            self.assertTrue(bridge.recheck_acp(path, []))
        self.assertEqual(len(list(self.d.glob("acp-cleanup-archive/*/*.json"))), 3)

        path.write_text(json.dumps(old))
        with patch.object(bridge, "acp_processes", return_value={}), \
                patch.object(tempfile, "mkdtemp", side_effect=OSError(errno.ENOSPC, "archive")):
            with self.assertRaisesRegex(RuntimeError, "人工核对.*checking"):
                bridge.recheck_acp(path, [])
            self.assertEqual(mail.load(checking), old)
            with self.assertRaisesRegex(RuntimeError, "已封存"):
                bridge.recheck_acp(path, [])

    def test_legacy_conflict(self):
        root = dict(ppid="99", pgid="45235", uid="501", start="Thu Dec 17 07:24:29 2026", comm="agy")
        parent = dict(root, ppid="45235", pgid="45383", start="Thu Dec 17 07:24:30 2026",
                      comm="/opt/homebrew/Cellar/node@24/24.16.0/bin/node")
        child = dict(parent, ppid="45383", pgid="50000")
        book = dict(state="unverified", root="45235", bridge_pid=99, members={"45235": root, "45383": parent})
        for case, change, claim in (("adopted", dict(ppid="1", comm="(node)", stat="Ss"), True),
                                    ("regrouped", dict(pgid="46000"), True), ("uid", dict(uid="502"), False)):
            with self.subTest(case=case), patch.object(bridge, "acp_processes") as ps, patch.object(os, "kill") as kill:
                path = self.d / (case + ".json")
                changed = dict(parent, **change)
                lost = dict(path="conflict", pid="45383", old=parent, new=changed)
                mail.write_json(path, dict(book, lost=lost))  # 旧账本没有 pgids
                ps.return_value = {"45383": dict(changed, uid="501"), "50000": child}
                with self.assertRaisesRegex(RuntimeError, "存活成员"):
                    bridge.recheck_acp(path, [])
                recorded = mail.load(path)
                ps.return_value = {"50000": dict(child, ppid="1")}
                if claim:
                    with self.assertRaisesRegex(RuntimeError, "1 个 PID 50000，存活进程组 50000"):
                        bridge.recheck_acp(path, [])
                    self.assertEqual(recorded["members"]["50000"], child)
                    self.assertIn("50000", recorded["pgids"])
                    ps.return_value = {}
                else:
                    self.assertNotIn("50000", recorded["members"])
                with contextlib.redirect_stderr(io.StringIO()) as log:
                    self.assertTrue(bridge.recheck_acp(path, []))
                self.assertEqual(json.loads(log.getvalue())["state"], "auto_archived")
                self.assertFalse(path.exists())
                kill.assert_not_called()

        for key in ("old", "new"):
            with self.subTest(missing=key), patch.object(bridge, "acp_processes", return_value={}):
                path = self.d / (key + ".json")
                broken = dict(book, lost=dict(path="conflict", pid="45383", old=parent.copy(), new=parent.copy()))
                del broken["lost"][key]["uid"]
                mail.write_json(path, broken)
                with self.assertRaisesRegex(RuntimeError, "人工核对.*checking"):
                    bridge.recheck_acp(path, [])
                self.assertEqual(mail.load(path.with_suffix(".checking")), broken)

    def test_unverified_descendants(self):
        path = self.d / "slot.acp-cleanup.json"
        root = dict(ppid="99", pgid="66846", uid="501", start="Wed Dec 16 15:06:26 2026", comm="agy")
        parent = dict(root, ppid="66846", comm="node")
        child = dict(parent, ppid="74977", pgid="75785")
        book = dict(state="unverified", root="66846", bridge_pid=99, members={"66846": root, "74977": parent},
                    lost=dict(path="exception", error="TimeoutExpired"))
        mail.write_json(path, book)
        with patch.object(bridge, "acp_processes") as ps:
            ps.return_value = {"74977": parent, "75785": child}
            with self.assertRaisesRegex(RuntimeError, "2 个 PID 74977, 75785"):
                bridge.recheck_acp(path, [])
            self.assertEqual(mail.load(path)["members"]["75785"], child)
            ps.return_value = {"75785": dict(child, ppid="1")}
            with self.assertRaisesRegex(RuntimeError, "1 个 PID 75785，存活进程组 75785"):
                bridge.recheck_acp(path, [])
            self.assertEqual(mail.load(path)["lost"], book["lost"])
            mail.write_json(path, book)
            ps.return_value = {"74977": parent, "75785": child}
            with patch.object(bridge, "write_json", side_effect=OSError(errno.ENOSPC, "ledger")):
                with self.assertRaisesRegex(RuntimeError, "人工核对.*checking"):
                    bridge.recheck_acp(path, [])
            self.assertTrue(path.with_suffix(".checking").exists())

    def test_recheck(self):
        root = dict(ppid=str(os.getpid()), pgid="55887", uid="501", comm="agy", start="Mon Dec 7 16:00:00 2026")
        child = dict(root, ppid="55887", pgid="58172", comm="python")
        prefix = self.req["slot_prefix"]
        path = Path(prefix + ".acp-cleanup.json")
        def blocked():
            with self.assertRaisesRegex(RuntimeError, "人工核对"), contextlib.ExitStack() as stack:
                bridge.reserve_acp(prefix, stack)
        with patch.object(bridge, "live_agy_processes", return_value=[]), patch.object(bridge, "acp_processes") as ps:
            for fail in (False, True):
                bridge.ACPFamily(path, "55887", {"55887": root}).save("residual")  # T:81
                ps.return_value = {"55887": dict(root, ppid="1"), "58172": child}  # T:83
                if fail:
                    with patch.object(bridge, "write_json", side_effect=OSError(errno.ENOSPC, "ledger")) as write:
                        blocked()
                        self.assertEqual(write.call_count, 2)
                else:
                    blocked()
                    self.assertIn("58172", json.loads(path.read_text())["members"])
                ps.return_value = {"58172": dict(child, ppid="1")}  # T:84
                blocked()
                ps.return_value = {}
                if fail:
                    blocked()
                else:
                    with contextlib.ExitStack() as stack:
                        bridge.reserve_acp(prefix, stack)
                    self.assertFalse(path.exists())

    def test_family(self):
        root = dict(ppid=str(os.getpid()), pgid="55887", uid="501", comm="agy", start="Mon Dec 14 16:00:00 2026")
        child = dict(root, ppid="55887", pgid="58172", comm="python")
        orphan = dict(child, ppid="1")
        path = self.d / "slot.acp-cleanup.json"
        dates = ("Tue Dec 14", "Mon Dec  14", "Mon dec 14", "Mon Dec 07")
        for bad in ({"58172": dict(child, uid=501)}, {"58172": dict(child, start="")}, {"55887": {}},
                    *({"58172": dict(child, start=f"{day} 16:00:00 2026")} for day in dates)):
            bridge.ACPFamily(path, "55887", {"55887": root, **bad}).save("residual")
            self.check("bad", 3)
            self.assertTrue(path.exists())
        family = bridge.ACPFamily(path, "55887", {"55887": root, "58172": dict(child, start="Mon Dec 14 15:59:59 2026")})
        with patch.object(bridge, "acp_processes") as ps, patch.object(os, "kill") as kill:
            ps.return_value = {"55887": root, "58172": child, "55917": dict(root, ppid="55887"), "56150": dict(root, ppid="55917")}
            ps.return_value["58172"] = dict(child, pgid="55887", comm="sh")
            self.assertEqual(family.sample(), ps.return_value.keys())  # T:82
            ps.return_value["58172"] = child  # 同一间隔内 setsid + exec
            ps.return_value["55917"] = dict(root, ppid="55887", comm="sh")
            self.assertEqual(family.sample(), ps.return_value.keys())  # T:83，附加合法 exec
            self.assertEqual(family.members["58172"], child)
            self.assertFalse(family.unverified)
            ps.return_value = {"58172": orphan}
            self.assertEqual([family.sample() for _ in range(3)], [{"58172"}] * 3)  # T:84–86
            ps.return_value = {"42": orphan}  # 仅同组，阻止清账但不发信号
            self.assertTrue(family.sample(signal.SIGTERM))
            kill.assert_not_called()
            ps.return_value = {"42": dict(orphan, pgid="42")}  # 独立同名外来进程
            self.assertFalse(family.sample(signal.SIGTERM))
            ps.return_value = {"58172": orphan}
            family.sample(signal.SIGTERM)
            kill.assert_called_once_with(58172, signal.SIGTERM)
            ps.return_value = {"58172": dict(orphan, comm="other", pgid="42"), "42": dict(orphan, pgid="42")}
            family.sample(signal.SIGKILL)
            self.assertEqual([c.args[0] for c in kill.call_args_list], [58172, 58172])
            self.assertEqual(family.group_only, {"42"})
            self.assertFalse(family.unverified)

    def test_identity(self):
        rows = bridge.acp_processes()
        pid = str(os.getpid())
        family = bridge.ACPFamily(self.d / "slot.acp-cleanup.json", pid, {pid: dict(rows[pid], start="old")})
        with patch.object(os, "kill") as kill:
            family.sample(signal.SIGTERM)
            kill.assert_not_called()


if __name__ == "__main__":
    if sys.argv[1:2] == ["acp"]:
        server(sys.argv[2], bool(int(sys.argv[3])))
        assert not sys.stdin.read(), "unexpected extra RPC"
    else:
        unittest.main()
