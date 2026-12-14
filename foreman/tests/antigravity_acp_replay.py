"""agy 1.5.30 精简帧。直接运行做测试，acp 参数启动 stdio 替身。"""
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from antigravity_acp import ACPClient, USAGE
import summarize

MODEL, BG, FINAL = "claude-sonnet-5-5", "STEERED_BG_130", "FINAL_REPORT_130"
# input / output / cachedRead / cachedWrite / thought / total
A = (48714, 3789, 234433, 0, 1981, 286936)
B = [(7310, 897, 63522, 0, 671, 71729), (11987, 835, 113231, 0, 408, 126053),
     (4483, 455, 47475, 0, 230, 52413)]
G = [(21494, 953, 0, 0, 693, 22447), (8293, 382, 60311, 0, 191, 68986)]
S = [(24921, 376, 9171, 0, 0, 34468), (1957, 65, 102492, 0, 0, 104514)]


def send(**msg):
    print(json.dumps(dict(jsonrpc="2.0", **msg)), flush=True)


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


def server(case, load):
    def config():
        return dict(configOptions=[dict(id=k, currentValue=v, options=[dict(value=x) for x in choices[k]])
                                   for k, v in current.items()])
    current = dict(mode="default", model="gemini-4-neon", thought_level="high")
    choices = dict(mode=["default", "auto"], model=[current["model"], MODEL], thought_level=["high", "low", "xhigh"])
    if case == "A":  # 载入后即使值相同也须逐项重设
        current.update(mode="auto", model=MODEL, thought_level="low")
    init = read("initialize")
    assert init["params"]["protocolVersion"] == 1 and init["params"]["clientCapabilities"] == dict(
        fs=dict(readTextFile=False, writeTextFile=False), terminal=False, elicitation=dict(form={}))
    send(id=init["id"], result=dict(protocolVersion=1, agentCapabilities=dict(loadSession=case != "unsupported")))
    if case == "unsupported":
        return
    m = read("session/load" if load else "session/new")
    assert m["params"] == dict(cwd=os.getcwd(), mcpServers=[], **({"sessionId": "s"} if load else {}))
    if load:
        if case == "foreign_history":
            return update("usage_update", sid="other", used=999)
        text(5, "HISTORY")
        update("tool_call", toolCallId="x", name="ask_question", status="completed")
        update("usage_update", used=999)
    send(id=str(m["id"]) if case == "wrong_id" else m["id"],
         result=dict(sessionId="other" if case == "wrong_session" else "s", **config()))
    if case in ("wrong_id", "wrong_session"):
        return
    for key, value in (("mode", "auto"), ("model", MODEL), ("thought_level", "low")):
        m = read("session/set_config_option")
        assert m["params"] == dict(sessionId="s", configId=key, value=value)
        update("config_option_update", **config())  # 迟到的旧通知
        if key != case:
            current[key] = value
        if key == "model":
            choices["thought_level"] = ["high"] if case == "changed" else ["low", "high"]
        if key == "thought_level" and case == "drift":
            current["mode"] = "default"
        send(id=m["id"], result=config())
        if key == case or (key == "model" and case == "changed") or (key == "thought_level" and case == "drift"):
            return
    m = read("session/prompt")
    assert m["params"] == dict(sessionId="s", prompt=[dict(type="text", text="task")])
    rid = m["id"]
    if case in ("G", "S", "multiple", "first", "reverse"):
        command("bg")
        if case == "multiple":
            command("other")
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
        if case == "multiple":
            command("other", "completed")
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


class SampleClient(ACPClient):
    """仅用样本屏障制造多个在途 RPC，不接收 steer。"""
    async def receive(self):
        await super().receive()
        last = self.events[-1]
        if last.get("text") == "old" or last.get("toolCallId") in ("0", "1"):
            await self.prompt("next")


class Replay(unittest.IsolatedAsyncioTestCase):
    async def play(self, case, rc=0, load=False):
        proc = await asyncio.create_subprocess_exec(sys.executable, "-B", __file__, "acp", case, str(int(load)),
                                                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        events = []
        client = SampleClient(proc.stdout, proc.stdin, events.append)
        marker = BG if case in ("G", "S", "reverse", "multiple", "first") else "## STATUS"
        req = dict(model=MODEL, effort="low", work_dir=os.getcwd(), user_explicitly_approved_full_access=True,
                   full_access_reason="test", report_marker=FINAL if case in ("B", "rpc_error") else marker)
        try:
            actual = await asyncio.wait_for(client.run(req, "task", "s" if load else None), 5)
        finally:
            proc.stdin.close()
            self.assertEqual(await asyncio.wait_for(proc.wait(), 5), 0, case)
        self.assertEqual(actual, rc, case)
        self.assertNotIn("OMIT", str(events))
        self.assertNotIn("HISTORY", str(events))
        state = summarize.scan(events)
        self.assertEqual(bool(state["final"]), rc == 0, case)
        self.assertFalse(summarize.scan(events[:-1])["final"])
        self.events, self.meta = events, state["antigravity_meta"]
        return state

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
        for case, rc in (("eof", 1), ("work", 1), ("last", 6), ("multiple", 1), ("first", 0)):
            await self.play(case, rc)
        self.assertEqual(self.meta["decision"]["messageId"], "step-7")

    async def test_callbacks(self):
        for case in ("foreign", "deny"):
            await self.play(case, 1)
            self.assertFalse(self.meta["permissions"][0]["sent"])
        state = await self.play("permission")
        self.assertEqual(state["questions"][0]["choice"], "cancel")
        self.assertEqual([(p["id"], p["sent"]) for p in self.meta["permissions"]], [("6", True), (6, True)])
        with tempfile.NamedTemporaryFile("w") as log, contextlib.redirect_stdout(io.StringIO()) as out:
            log.writelines(json.dumps(e) + "\n" for e in self.events)
            log.flush()
            self.assertEqual(summarize.report(log.name, None), 0)
        self.assertEqual(out.getvalue().count("this-one"), 2)
        self.assertNotIn("skip-permissions", out.getvalue())


if __name__ == "__main__":
    if sys.argv[1:2] == ["acp"]:
        server(sys.argv[2], bool(int(sys.argv[3])))
        assert not sys.stdin.read(), "unexpected extra RPC"
    else:
        unittest.main()
