#!/usr/bin/env python3
"""Antigravity（agy）假二进制与桥回放。

直接当 agy 执行时回放 tests/fixtures/antigravity/<场景>.{out,err,exit}（场景取自环境变量
AGY_REPLAY_SCENARIO，默认 success）；``--selftest`` 驱动真实桥 scripts/antigravity.py。
全程不调用真 agy：桥只会拿到 FOREMAN_AGY_BIN 指向的本文件。
"""
from __future__ import annotations

import fcntl
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve()
BRIDGE = HERE.parents[1] / "scripts" / "antigravity.py"
FIXTURES = HERE.parent / "fixtures" / "antigravity"
NO_MATCH = "NO-SUCH-AGY-PROCESS-TOKEN"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def fake_agy(argv: list[str]) -> int:
    if "--version" in argv:
        print("agy fake-1.0")
        return 0
    scenario = os.environ.get("AGY_REPLAY_SCENARIO", "success")
    if os.environ.get("AGY_REPLAY_ARGV"):
        pathlib.Path(os.environ["AGY_REPLAY_ARGV"]).write_bytes(b"".join(os.fsencode(a) + b"\0" for a in argv))
        pathlib.Path(os.environ["AGY_REPLAY_ARGV"] + ".cwd").write_text(os.getcwd())
    if scenario in {"hang", "hang_ignore_term"}:
        child = subprocess.Popen(["sleep", "60"])  # 同进程组的子进程，模拟 agy 起的命令
        pathlib.Path(os.environ["AGY_REPLAY_PIDS"]).write_text(f"{os.getpid()} {child.pid}")
        print(json.dumps({"event": "init", "conversation_id": "", "init": {"model": "x"}}), flush=True)
        if scenario == "hang_ignore_term":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        else:
            def on_term(*_):
                child.kill()
                print(json.dumps({"event": "result", "result": {"status": "ERROR", "conversation_id": "", "response": "",
                                                                "error": "interrupted", "finished_reason": "interrupted"}}), flush=True)
                os._exit(1)
            signal.signal(signal.SIGTERM, on_term)
        while True:
            time.sleep(0.1)
    if scenario == "no_result":
        print("some junk, not json", flush=True)
        print("error: boom", file=sys.stderr)
        return 2
    sys.stdout.write((FIXTURES / f"{scenario}.out").read_text(encoding="utf-8"))
    sys.stderr.write((FIXTURES / f"{scenario}.err").read_text(encoding="utf-8"))
    return int((FIXTURES / f"{scenario}.exit").read_text())


def read_events(path: pathlib.Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass  # agy 偶发的非 JSON 行原样留在 jsonl 里，解析时跳过
    return out


class Case:
    """一轮桥运行的临时现场。"""

    def __init__(self, root: pathlib.Path, scenario: str, *, conversation: str | None = None, consent: bool = True,
                 pattern: str = NO_MATCH, grace: str = "5", marker: str = ""):
        self.root = root
        self.work = root / "wt"
        self.work.mkdir()
        (root / "brief.md").write_text("# 任务\n\n改点东西\n")
        (root / "dev.md").write_text("# 角色契约\n")
        (root / "meta.json").write_text("{}")
        self.stem = root / "run-1"
        self.lock = root / "antigravity.lock"
        self.argv_file = root / "agy.argv"
        self.pids_file = root / "agy.pids"
        req = {"thread": "implement", "role": "implement", "model": "gemini-4-neon-high", "prompt_path": str(root / "brief.md"),
               "dev_instructions_path": str(root / "dev.md"), "cwd": str(root), "work_dir": str(self.work),
               "conversation_id": conversation, "report_marker": marker, "user_explicitly_approved_full_access": consent,
               "full_access_reason": "测试用同意原话" if consent else "", "lock_path": str(self.lock),
               "jsonl_path": str(root / "run-1.jsonl"), "stderr_path": str(root / "run-1.stderr"),
               "last_path": str(root / "run-1.last.md"), "meta_path": str(root / "meta.json")}
        (root / "run-1.request.json").write_text(json.dumps(req))
        self.env = dict(os.environ, FOREMAN_SELFTEST="1", FOREMAN_AGY_BIN=str(HERE), AGY_REPLAY_SCENARIO=scenario,
                        AGY_REPLAY_ARGV=str(self.argv_file), AGY_REPLAY_PIDS=str(self.pids_file),
                        FOREMAN_AGY_PROCESS_PATTERN=pattern, FOREMAN_AGY_INTERRUPT_GRACE=grace)

    def start(self) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, str(BRIDGE), "run", str(self.root / "run-1.request.json")], env=self.env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    def run(self) -> int:
        proc = self.start()
        proc.communicate(timeout=60)
        return proc.returncode

    @property
    def events(self) -> list[dict]:
        return read_events(self.root / "run-1.jsonl")

    @property
    def summary(self) -> dict:
        return self.events[-1]["_foreman"]

    @property
    def last(self) -> str:
        return (self.root / "run-1.last.md").read_text(encoding="utf-8")

    @property
    def thread_ref(self):
        return (json.loads((self.root / "meta.json").read_text()).get("threads") or {}).get("implement", {}).get("ref")

    def agy_argv(self) -> list[str]:
        return [os.fsdecode(a) for a in self.argv_file.read_bytes().split(b"\0")[:-1]]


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

    def fixture_conv(name: str) -> str:
        for event in read_events(FIXTURES / f"{name}.out"):
            if event.get("conversation_id"):
                return event["conversation_id"]
        return ""

    @case("success")
    def _(root):
        c = Case(root, "success")
        assert c.run() == 0 and (root / "run-1.rc").read_text() == "0"
        argv = c.agy_argv()
        assert argv[0] == "-p" and "改点东西" in argv[1] and "角色契约" in argv[1]
        assert argv[2:] == ["--output-format", "stream-json", "--model", "gemini-4-neon-high"], argv
        assert not {"--effort", "--mode", "--sandbox", "--print-timeout", "--dangerously-skip-permissions", "--conversation"} & set(argv)
        assert os.path.realpath((root / "agy.argv.cwd").read_text()) == os.path.realpath(c.work)
        assert c.thread_ref == fixture_conv("success") != ""
        assert "OK" in c.last and c.summary["usage_basis"] == "session_cumulative" and c.summary["rc"] == 0
        marker = c.events[0]["_foreman"]
        assert marker["engine"] == "antigravity" and marker["full_access_reason"] == "测试用同意原话"
        # stdout 原样落盘：fixture 的每一行都在 jsonl 里
        assert (FIXTURES / "success.out").read_text() in (root / "run-1.jsonl").read_text()
        fd = os.open(c.lock, os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 轮次结束后锁已释放
        os.close(fd)

    @case("soft_denied")
    def _(root):
        c = Case(root, "soft-denied")
        assert c.run() == 1 and c.summary["subtype"] == "soft_denied"
        assert "软拒绝" in c.last and "Bash" in c.last

    @case("empty_conversation_id")
    def _(root):
        c = Case(root, "empty-conversation")
        assert c.run() == 3 and c.summary["subtype"] == "launch_error"
        assert c.thread_ref is None and "空 conversation_id" in c.last

    @case("agy_exit3_is_not_cancelled")
    def _(root):
        c = Case(root, "print-timeout")
        rc = c.run()
        assert rc == 1 and rc != 3 and c.summary["raw_rc"] == 3, (rc, c.summary)
        assert "print_timeout" in c.summary["subtype"] and "print timeout" in c.last

    @case("no_result_event")
    def _(root):
        c = Case(root, "no_result")
        assert c.run() == 1 and c.summary["subtype"] == "no_result" and "error: boom" in c.last

    @case("resume_passes_conversation")
    def _(root):
        conv = fixture_conv("resume")
        c = Case(root, "resume", conversation=conv)
        assert c.run() == 0
        argv = c.agy_argv()
        assert argv[-2:] == ["--conversation", conv], argv
        assert c.thread_ref == conv

    @case("resume_conversation_mismatch")
    def _(root):
        c = Case(root, "resume", conversation="00000000-0000-4000-8000-0000000000ff")
        assert c.run() == 3 and c.summary["subtype"] == "protocol_error"
        assert c.thread_ref is None

    @case("consent_missing_in_request")
    def _(root):
        c = Case(root, "success", consent=False)
        assert c.run() == 3 and not c.argv_file.exists() and "同意原话" in c.last

    @case("machine_lock_busy")
    def _(root):
        c = Case(root, "success")
        fd = os.open(c.lock, os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            assert c.run() == 3 and not c.argv_file.exists() and "全机锁" in c.last
        finally:
            os.close(fd)

    @case("live_agy_process_refused")
    def _(root):
        other = subprocess.Popen(["sleep", "60"])  # ps comm 是 "sleep"：用匹配 comm 的模式模拟存活 agy
        try:
            c = Case(root, "success", pattern=r"(^|/)sleep$")
            assert c.run() == 3 and not c.argv_file.exists()
            assert "1884" in c.last
            fd = os.open(c.lock, os.O_RDWR)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 拒绝后锁也已释放
            os.close(fd)
        finally:
            other.kill()
            other.wait()

    @case("default_pattern_matches_comm_only")
    def _(root):
        sys.path.insert(0, str(BRIDGE.parent))
        import antigravity
        real = antigravity.subprocess.run
        ps = "11 /opt/homebrew/Caskroom/antigravity-cli/1.5.20,1/antigravity\n22 /Applications/Antigravity.app/Contents/MacOS/Electron\n33 sleep\n"
        antigravity.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, ps, "")
        try:
            os.environ.pop("FOREMAN_AGY_PROCESS_PATTERN", None)
            assert [x.split()[0] for x in antigravity.live_agy_processes()] == ["11"]
        finally:
            antigravity.subprocess.run = real

    @case("process_mentioning_path_in_args_is_not_agy")
    def _(root):
        token = "FAKE-ARGS-ONLY-" + str(os.getpid())
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", f"/x/{token}/y"])  # 只在参数里提到
        try:
            assert Case(root, "success", pattern=token).run() == 0
        finally:
            other.kill()
            other.wait()

    @case("report_marker_missing_is_rc6")
    def _(root):
        c = Case(root, "success", marker="## STATUS")
        assert c.run() == 6 and c.summary["subtype"] == "no_report"
        root2 = root / "ok"
        root2.mkdir()
        assert Case(root2, "success", marker="PROBE-MARK").run() == 0  # 有一行恰好等于标记

    def term_case(scenario: str, grace: str):
        def body(root):
            c = Case(root, scenario, grace=grace)
            proc = c.start()
            for _ in range(100):
                if c.pids_file.exists() and c.pids_file.read_text().count(" "):
                    break
                time.sleep(0.1)
            agy_pid, child_pid = (int(x) for x in c.pids_file.read_text().split())
            try:
                started = time.monotonic()
                proc.send_signal(signal.SIGTERM)  # 只发给本用例自己起的桥
                proc.wait(timeout=30)
                took = time.monotonic() - started
                # 转发了 SIGTERM 的 agy 立即退出（远小于宽限期 5s）；忽略 TERM 的要等宽限期后被 SIGKILL
                assert (took < 3) if scenario == "hang" else (took >= 0.9), took
                assert proc.returncode == 143, proc.returncode
                assert c.summary["subtype"] == "interrupted"
                for _ in range(50):
                    if not alive(agy_pid) and not alive(child_pid):
                        break
                    time.sleep(0.1)
                assert not alive(agy_pid) and not alive(child_pid), "桥退出后仍有 agy / 其子进程残留"
            finally:
                for pid in (agy_pid, child_pid):
                    if alive(pid):
                        os.kill(pid, signal.SIGKILL)
        return body

    def summarize(c: Case, *extra: str) -> str:
        r = subprocess.run([sys.executable, "-B", str(BRIDGE.parent / "summarize.py"), *extra, str(root_jsonl(c)),
                            str(c.root / "run-1.stderr"), str(c.root / "run-1.last.md")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def root_jsonl(c: Case) -> pathlib.Path:
        return c.root / "run-1.jsonl"

    @case("summarize_success")
    def _(root):
        c = Case(root, "success")
        assert c.run() == 0
        out = summarize(c)
        assert "=== antigravity run" in out and "PROBE-MARK" in out
        assert "会话累计" in out and "!FULL" in out and "测试用同意原话" in out
        assert "正常收尾" in out and "软拒绝" not in out, out

    @case("summarize_edit_file_counts_as_write")
    def _(root):
        c = Case(root, "edit-file")
        assert c.run() == 0
        out = summarize(c)
        assert "尝试写入的文件" in out and "/WORKDIR/calc.py" in out and "/WORKDIR/test_calc.py" in out and "files=2" in out, out

    @case("summarize_soft_denied")
    def _(root):
        c = Case(root, "soft-denied")
        assert c.run() == 1
        out = summarize(c)
        assert "软拒绝，整轮已取消" in out and "Bash" in out and "正常收尾" not in out
        assert "软拒绝，整轮已被 agy 取消" in out  # last.md 里的失败原因也进了报告

    @case("summarize_forbidden_command_and_writes")
    def _(root):
        c = Case(root, "tool-success")
        assert c.run() == 0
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

    case("term_forwarded_no_orphan")(term_case("hang", "5"))
    case("term_ignored_then_sigkill")(term_case("hang_ignore_term", "1"))
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        raise SystemExit(selftest())
    raise SystemExit(fake_agy(sys.argv[1:]))
