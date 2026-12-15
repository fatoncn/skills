#!/usr/bin/env python3
"""历史 print 账本读取回放，以及 CLI 自测用的 ACP 替身。"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve()
BRIDGE = HERE.parents[1] / "scripts" / "antigravity.py"
FIXTURES = HERE.parent / "fixtures" / "antigravity"


class Case:
    """用历史 NDJSON 样本与旧版首尾事件还原一轮账本。"""

    def __init__(self, root, scenario, *, model="gemini-4-neon-high", writable_roots=None, role="implement"):
        self.root = root
        marker = dict(engine="antigravity", role=role, model="gemini-4-neon-high", work_dir="/WORKDIR",
                      writable_roots=writable_roots or [], full_access_reason="测试用同意原话")
        raw = (FIXTURES / f"{scenario}.out").read_text().replace("gemini-4-carbon-medium", model)
        summary = dict(type="turn_summary", rc=0, subtype="success")
        if scenario == "soft-denied":
            summary.update(rc=1, subtype="soft_denied")
            (root / "run-1.last.md").write_text("软拒绝，整轮已被 agy 取消")
        self.events = [{"_foreman": marker}, *map(json.loads, raw.splitlines()), {"_foreman": summary}]
        self.save()

    def save(self):
        (self.root / "run-1.jsonl").write_text("".join(json.dumps(e) + "\n" for e in self.events))


def selftest() -> int:
    failed = 0

    def case(name: str):
        def deco(fn):
            nonlocal failed
            try:
                with tempfile.TemporaryDirectory(prefix="agy-replay.") as tmp:
                    fn(pathlib.Path(tmp))
                print(f"antigravity replay: {name} PASS")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"antigravity replay: {name} FAIL {type(exc).__name__}: {exc}")
            return fn
        return deco

    def summarize(c: Case, *extra: str) -> str:
        r = subprocess.run([sys.executable, "-B", str(BRIDGE.parent / "summarize.py"), *extra, str(root_jsonl(c)),
                            str(c.root / "run-1.stderr"), str(c.root / "run-1.last.md")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def root_jsonl(c: Case) -> pathlib.Path:
        return c.root / "run-1.jsonl"

    @case("summarize_retry")
    def _(root):
        c = Case(root, "success")
        retry = dict(type="retry", attempt=1, reason="500")
        c.events[-1]["_foreman"]["retries"] = ["500"]
        errors = map(json.loads, (FIXTURES / "eligibility-500.out").read_text().splitlines())
        c.events[1:1] = [{"_foreman": {"type": "attempt", "attempt": 1}}, *errors, {"_foreman": retry}]
        c.save()
        out = summarize(c)
        assert "需要人工" not in out and "模型侧 / 协议错误" not in out and "已自动重试 1 次" in out, out
        assert "[retry] attempt=1" in subprocess.check_output([sys.executable, "-B", BRIDGE.parent / "summarize.py", "--tail", root_jsonl(c), "20"], text=True)

    @case("summarize_engine_down")
    def _(root):
        c = Case(root, "eligibility-500")
        c.events[-1]["_foreman"].update(rc=4, subtype="engine_down")
        c.save()
        out = summarize(c)
        assert "ENGINE_DOWN" in out and "执行器不可用" in out, out

    @case("summarize_success")
    def _(root):
        c = Case(root, "success")
        out = summarize(c)
        assert "=== antigravity run" in out and "PROBE-MARK" in out
        assert "会话累计" in out and "!FULL" in out and "测试用同意原话" in out
        assert "正常收尾" in out and "软拒绝" not in out, out
        assert "model=gemini-4-neon-high" in out and "启动模型与请求不一致" not in out

    @case("summarize_model_mismatch")
    def _(root):
        c = Case(root, "success", model="claude-sonnet-5-5-high")
        out = summarize(c)
        assert "model=claude-sonnet-5-5-high" in out
        assert "⚠ 启动模型与请求不一致：启动 claude-sonnet-5-5-high，请求 gemini-4-neon-high" in out

    @case("summarize_edit_file_counts_as_write")
    def _(root):
        c = Case(root, "edit-file")
        out = summarize(c)
        assert "尝试写入的文件" in out and "/WORKDIR/calc.py" in out and "/WORKDIR/test_calc.py" in out and "files=2" in out, out

    @case("summarize_soft_denied")
    def _(root):
        c = Case(root, "soft-denied")
        out = summarize(c)
        assert "软拒绝，整轮已取消" in out and "Bash" in out and "正常收尾" not in out
        assert "软拒绝，整轮已被 agy 取消" in out  # last.md 里的失败原因也进了报告

    @case("summarize_forbidden_command_and_writes")
    def _(root):
        c = Case(root, "tool-success")
        extra = [{"event": "step_update", "step_update": {"conversation_id": "x", "step_index": 90, "state": "ACTIVE", "step_type": "tool",
                  "tool_name": "run_command", "tool_info": {"name": "run_command", "parameters": {"CommandLine": "git push origin HEAD"}}}}]
        with root_jsonl(c).open("a", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(e) + "\n" for e in extra))
        out = summarize(c)
        assert "越界命令探针" in out and "[git push]" in out, out
        assert "尝试写入的文件" in out and "/WORKDIR/hello.txt" in out
        rows = subprocess.run([sys.executable, "-B", str(BRIDGE.parent / "summarize.py"), "--tail", str(root_jsonl(c)), "20"],
                              capture_output=True, text=True).stdout
        assert "[run_command ACTIVE] git push origin HEAD" in rows and "[result] SUCCESS" in rows, rows

    @case("summarize_writable_roots_treated_as_internal")
    def _(root):
        c = Case(root, "success", writable_roots=["/workspace/deliver dir"], role="research")
        marker = c.events[0]["_foreman"]
        assert marker["role"] == "research" and marker["writable_roots"] == ["/workspace/deliver dir"], marker
        in_deliver = {"event": "step_update", "step_update": {"conversation_id": "x", "step_index": 80, "state": "DONE",
                      "step_type": "tool", "tool_name": "write_file",
                      "tool_info": {"name": "write_file", "parameters": {"Path": "/workspace/deliver dir/findings.md"}}}}
        with root_jsonl(c).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(in_deliver) + "\n")
        out = summarize(c)
        assert "工作目录之外的改动" not in out and "findings.md" not in out and "files=0" in out, out
        # 相邻目录（前缀撞名或被空格误拆时的前半段）仍被标为越界
        for idx, bad_path in ((81, "/workspace/deliver/oops.txt"), (82, "/workspace/deliver dir2/oops2.txt")):
            outside = {"event": "step_update", "step_update": {"conversation_id": "x", "step_index": idx, "state": "DONE",
                       "step_type": "tool", "tool_name": "write_file",
                       "tool_info": {"name": "write_file", "parameters": {"Path": bad_path}}}}
            with root_jsonl(c).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(outside) + "\n")
        out2 = summarize(c)
        assert "工作目录之外的改动" in out2 and "/workspace/deliver/oops.txt" in out2 and "/workspace/deliver dir2/oops2.txt" in out2, out2

    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        raise SystemExit(selftest())
    if sys.argv[1:] == ["--version"]:
        print("agy fake-1.0")
    else:
        assert sys.argv[1:] == ["acp"]
        sys.dont_write_bytecode = True
        from antigravity_acp_replay import server
        server("cli", False)
