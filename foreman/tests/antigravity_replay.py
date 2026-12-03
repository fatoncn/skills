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
import stat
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
        with open(os.environ["AGY_REPLAY_ARGV"] + ".log", "a", encoding="utf-8") as fh:  # 每次调用一行，重试时能看到每次的 argv
            fh.write(json.dumps(argv[argv.index("--model"):], ensure_ascii=False) + "\n")
    if os.environ.get("AGY_REPLAY_STARTS"):  # 启动时刻，断言启动锁把启动串行化
        with open(os.environ["AGY_REPLAY_STARTS"], "a", encoding="utf-8") as fh:
            fh.write(f"{time.time()}\n")
    n = 0  # 第几次调用（0 起）；没给 AGY_REPLAY_COUNT 就不计数
    if os.environ.get("AGY_REPLAY_COUNT"):
        count_file = pathlib.Path(os.environ["AGY_REPLAY_COUNT"])
        n = int(count_file.read_text()) if count_file.exists() else 0
        count_file.write_text(str(n + 1))
    sleep_bin = os.environ.get("AGY_REPLAY_SLEEP_BIN", "sleep")  # 自测给它一个独特路径名的 sleep，进程模式才不会撞上别的 sleep
    if scenario.startswith("seq:"):  # seq:a,b,c：第 n 次调用回放第 n 个场景，超出取最后一个
        names = scenario[4:].split(",")
        scenario = names[min(n, len(names) - 1)]
    if scenario == "slow_init":  # init 前先拖一会儿：占着启动锁的时间
        time.sleep(float(os.environ.get("AGY_REPLAY_DELAY", "1")))
        scenario = "success"
    if scenario == "auth_late":  # 开跑后（init 之后）stderr 才出现 Authentication required，轮次照常跑完
        lines = (FIXTURES / "success.out").read_text(encoding="utf-8").splitlines(True)
        sys.stdout.write(lines[0])
        sys.stdout.flush()
        time.sleep(0.6)
        sys.stderr.write("Authentication required. Please visit the URL to log in:\n")
        sys.stderr.flush()
        time.sleep(1.0)
        sys.stdout.write("".join(lines[1:]))
        return 0
    if scenario == "auth_hang":  # Q1c：无终端时打出 Authentication required 后干等，直到被杀
        sys.stderr.write("".join((FIXTURES / "auth-required.err").read_text(encoding="utf-8").splitlines(True)[:3]))
        sys.stderr.flush()
        time.sleep(30)
        return 1
    if scenario == "hang_exec_sleep":  # agy 进程本身就是匹配进程模式的 sleep
        print(json.dumps({"event": "init", "conversation_id": "", "init": {"model": "x"}}), flush=True)
        pathlib.Path(os.environ["AGY_REPLAY_PIDS"]).write_text(f"{os.getpid()} 0")
        os.execv(sleep_bin, [sleep_bin, "60"])
    if scenario in {"hang", "hang_ignore_term"}:
        child = subprocess.Popen([sleep_bin, "60"])  # 同进程组的子进程，模拟 agy 起的命令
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
    if scenario == "review_success":
        model = os.environ.get("AGY_REPLAY_INIT_MODEL", argv[argv.index("--model") + 1])
        print(json.dumps({"event": "init", "conversation_id": "conv-review-ok", "init": {"model": model}}), flush=True)
        print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "conversation_id": "conv-review-ok",
                                                        "response": "## 总体印象\n\n本次改动符合约定，无阻塞意见。\n",
                                                        "num_turns": 1, "usage": {"input_tokens": 10, "output_tokens": 20, "total_tokens": 30}}}), flush=True)
        return 0
    stdout = (FIXTURES / f"{scenario}.out").read_text(encoding="utf-8")
    if scenario == "success":
        first, rest = stdout.split("\n", 1)
        init = json.loads(first)
        init["init"]["model"] = argv[argv.index("--model") + 1]
        stdout = json.dumps(init, ensure_ascii=False) + "\n" + rest
    sys.stdout.write(stdout)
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
                 pattern: str = NO_MATCH, grace: str = "5", marker: str = "", locks: pathlib.Path | None = None,
                 concurrency: int = 1, waits: str = "0.3,0.3", extra_env: dict | None = None,
                 writable_roots: list[str] | None = None, role: str = "implement", out_path: str | None = None):
        self.root = root
        self.work = root / "wt"
        self.work.mkdir()
        (root / "brief.md").write_text("# 任务\n\n改点东西\n")
        (root / "dev.md").write_text("# 角色契约\n")
        (root / "meta.json").write_text("{}")
        self.stem = root / "run-1"
        self.locks = locks or root  # 槽位和启动锁所在目录；多个桥共用同一个目录就是同一台机器
        self.slot_prefix = self.locks / "antigravity.slot"
        self.argv_file = root / "agy.argv"
        self.pids_file = root / "agy.pids"
        req = {"thread": role, "role": role, "model": "gemini-4-neon-high", "prompt_path": str(root / "brief.md"),
               "dev_instructions_path": str(root / "dev.md"), "cwd": str(root), "work_dir": str(self.work),
               "writable_roots": writable_roots or [],
               "conversation_id": conversation, "report_marker": marker, "user_explicitly_approved_full_access": consent,
               "full_access_reason": "测试用同意原话" if consent else "", "slot_prefix": str(self.slot_prefix),
               "launch_lock_path": str(self.locks / "antigravity.launch.lock"), "concurrency": concurrency,
               "jsonl_path": str(root / "run-1.jsonl"), "stderr_path": str(root / "run-1.stderr"),
               "last_path": str(root / "run-1.last.md"), "meta_path": str(root / "meta.json")}
        if out_path is not None:
            req["out_path"] = out_path
        (root / "run-1.request.json").write_text(json.dumps(req))
        self.env = dict(os.environ, FOREMAN_SELFTEST="1", FOREMAN_AGY_BIN=str(HERE), AGY_REPLAY_SCENARIO=scenario,
                        AGY_REPLAY_ARGV=str(self.argv_file), AGY_REPLAY_PIDS=str(self.pids_file),
                        FOREMAN_AGY_PROCESS_PATTERN=pattern, FOREMAN_AGY_INTERRUPT_GRACE=grace, FOREMAN_AGY_RETRY_WAITS=waits,
                        AGY_REPLAY_COUNT=str(root / "agy.count"), AGY_REPLAY_STARTS=str(root / "agy.starts"), **(extra_env or {}))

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
    def calls(self) -> int:
        return int((self.root / "agy.count").read_text()) if (self.root / "agy.count").exists() else 0

    def wait_pids(self) -> tuple[int, int]:
        for _ in range(100):
            if self.pids_file.exists() and self.pids_file.read_text().count(" "):
                break
            time.sleep(0.1)
        a, b = (int(x) for x in self.pids_file.read_text().split())
        return a, b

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

    def wait_retry(root: pathlib.Path) -> None:
        for _ in range(100):
            if (root / "run-1.jsonl").exists() and '"retry"' in (root / "run-1.jsonl").read_text():
                return
            time.sleep(0.1)
        raise AssertionError("没等到 retry 事件")

    def marker_sleep(root: pathlib.Path) -> tuple[str, str]:
        """独特路径名的 sleep（符号链接）：(进程模式, 可执行路径)。进程模式只会匹配本用例起的进程。"""
        token = f"AGYMARK{os.getpid()}x{abs(hash(str(root))) % 10**8}"
        path = root / f"{token}-sleep"
        path.symlink_to("/bin/sleep")
        return token, str(path)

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
        assert argv[2:] == ["--output-format", "stream-json", "--model", "gemini-4-neon-high", "--dangerously-skip-permissions"], argv
        assert not {"--effort", "--mode", "--sandbox", "--print-timeout", "--conversation"} & set(argv)
        assert os.path.realpath((root / "agy.argv.cwd").read_text()) == os.path.realpath(c.work)
        assert c.thread_ref == fixture_conv("success") != ""
        assert "OK" in c.last and c.summary["usage_basis"] == "session_cumulative" and c.summary["rc"] == 0
        marker = c.events[0]["_foreman"]
        assert marker["engine"] == "antigravity" and marker["full_access_reason"] == "测试用同意原话"
        # stdout 原样落盘：fixture 的每一行都在 jsonl 里
        fixture = (FIXTURES / "success.out").read_text().replace('"model": "gemini-4-carbon-medium"', '"model": "gemini-4-neon-high"', 1)
        assert fixture in (root / "run-1.jsonl").read_text()
        fd = os.open(f"{c.slot_prefix}.0", os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 轮次结束后槽位已释放，登记已清空
        assert os.read(fd, 100) == b""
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

    @case("slots_n1_second_bridge_refused")
    def _(root):
        (root / "a").mkdir()
        a = Case(root / "a", "hang_ignore_term", grace="1", locks=root)
        proc = a.start()
        try:
            a.wait_pids()
            (root / "b").mkdir()
            b = Case(root / "b", "success", locks=root, concurrency=1)
            assert b.run() == 3 and not b.argv_file.exists() and "并发已满" in b.last, b.last
            assert b.summary["subtype"] == "launch_error"
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=30)

    @case("slots_n3_three_run_fourth_refused_and_slot_reused")
    def _(root):
        bridges = []
        try:
            for name in "abc":
                (root / name).mkdir()
                c = Case(root / name, "hang", locks=root, concurrency=3)
                bridges.append((c, c.start()))
                c.wait_pids()
            (root / "d").mkdir()
            d = Case(root / "d", "success", locks=root, concurrency=3)
            assert d.run() == 3 and "并发已满" in d.last and not d.argv_file.exists()
            c0, p0 = bridges[0]
            p0.send_signal(signal.SIGTERM)
            p0.wait(timeout=30)
            (root / "e").mkdir()
            assert Case(root / "e", "success", locks=root, concurrency=3).run() == 0  # 腾出的槽位可复用
        finally:
            for _, proc in bridges:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                    proc.wait(timeout=30)

    @case("concurrency_above_3_rejected")
    def _(root):
        c = Case(root, "success", concurrency=4)
        assert c.run() == 3 and not c.argv_file.exists() and "1-3" in c.last

    @case("registered_agy_is_not_foreign")
    def _(root):
        # A 的 agy 进程本身（exec 成独特名字的 sleep）匹配进程模式，但已登记在槽位里：B 不能把它当外来进程
        token, sleeper = marker_sleep(root)
        env = {"AGY_REPLAY_SLEEP_BIN": sleeper}
        (root / "a").mkdir()
        a = Case(root / "a", "hang_exec_sleep", locks=root, concurrency=3, pattern=token, extra_env=env)
        proc = a.start()
        foreign = None
        try:
            a.wait_pids()
            time.sleep(0.3)
            (root / "b").mkdir()
            assert Case(root / "b", "success", locks=root, concurrency=3, pattern=token).run() == 0
            foreign = subprocess.Popen([sleeper, "60"])  # 没登记的才是外来的
            (root / "c").mkdir()
            c = Case(root / "c", "success", locks=root, concurrency=3, pattern=token)
            assert c.run() == 3 and "1884" in c.last and not c.argv_file.exists()
        finally:
            if foreign:
                foreign.kill()
                foreign.wait()
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=30)

    @case("registered_agy_children_are_not_foreign")
    def _(root):
        # hang 场景的 agy 起了一个 sleep 子进程：子孙进程跟着登记的 agy 走，不算外来
        token, sleeper = marker_sleep(root)
        (root / "a").mkdir()
        a = Case(root / "a", "hang", locks=root, concurrency=3, pattern=token, extra_env={"AGY_REPLAY_SLEEP_BIN": sleeper})
        proc = a.start()
        try:
            a.wait_pids()
            (root / "b").mkdir()
            assert Case(root / "b", "success", locks=root, concurrency=3, pattern=token).run() == 0
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=30)

    @case("stale_slot_is_reusable_and_its_registration_ignored")
    def _(root):
        token, sleeper = marker_sleep(root)
        dead = subprocess.Popen(["true"])
        dead.wait()
        foreign = subprocess.Popen([sleeper, "60"])
        try:
            # 过期登记写在新桥（concurrency=1 只会取 slot.0）拿不到的 slot.2 里：它必须被 pid_alive 判作废
            (root / "antigravity.slot.2").write_text(json.dumps({"bridge_pid": dead.pid, "agy_pid": foreign.pid}))
            sys.path.insert(0, str(BRIDGE.parent))
            import antigravity
            assert antigravity.registered_agy_pids(str(root / "antigravity.slot")) == {}  # 持有者已死：登记不算数
            (root / "antigravity.slot.2").write_text(json.dumps({"bridge_pid": os.getpid(), "agy_pid": foreign.pid}))
            assert antigravity.registered_agy_pids(str(root / "antigravity.slot")) == {foreign.pid: os.getpid()}  # 对照：桥还活着就有效
            (root / "antigravity.slot.2").write_text(json.dumps({"bridge_pid": dead.pid, "agy_pid": foreign.pid}))
            c = Case(root, "success", locks=root, concurrency=1, pattern=token)
            assert c.run() == 3 and "1884" in c.last, c.last  # 活着的 sleep 仍是外来进程
        finally:
            foreign.kill()
            foreign.wait()
        root2 = root / "again"
        root2.mkdir()
        assert Case(root2, "success", locks=root, concurrency=1, pattern=token).run() == 0

    @case("registered_agy_must_be_child_of_its_bridge")
    def _(root):
        token, sleeper = marker_sleep(root)
        foreign = subprocess.Popen([sleeper, "60"])  # 父进程是本测试进程
        try:
            # 登记它的桥是别的活进程（本测试的父进程）：父子关系对不上，不能豁免
            (root / "antigravity.slot.2").write_text(json.dumps({"bridge_pid": os.getppid(), "agy_pid": foreign.pid}))
            assert Case(root, "success", locks=root, concurrency=1, pattern=token).run() == 3
            (root / "antigravity.slot.2").write_text(json.dumps({"bridge_pid": os.getpid(), "agy_pid": foreign.pid}))
            (root / "again").mkdir()
            assert Case(root / "again", "success", locks=root, concurrency=1, pattern=token).run() == 0  # 父子对上才豁免
        finally:
            foreign.kill()
            foreign.wait()

    @case("slot_agy_pid_cleared_after_attempt")
    def _(root):
        c = Case(root, "seq:eligibility-500", waits="3,3")
        proc = c.start()
        try:
            wait_retry(root)
            info = json.loads((root / "antigravity.slot.0").read_text())
            assert info["agy_pid"] is None and info["bridge_pid"] == proc.pid, info  # 重试等待期间旧 agy pid 已作废
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=30)

    @case("request_without_slot_paths_fails_without_creating_files")
    def _(root):
        c = Case(root, "success")
        req = json.loads((root / "run-1.request.json").read_text())
        del req["slot_prefix"]
        (root / "run-1.request.json").write_text(json.dumps(req))
        (root / "cwd").mkdir()
        r = subprocess.run([sys.executable, str(BRIDGE), "run", str(root / "run-1.request.json")], env=c.env, cwd=root / "cwd", capture_output=True)
        assert r.returncode == 3 and "slot_prefix" in c.last and not list((root / "cwd").iterdir()) and c.calls == 0

    @case("launch_lock_serializes_agy_starts")
    def _(root):
        procs, cases = [], []
        for name in "ab":
            (root / name).mkdir()
            cases.append(Case(root / name, "slow_init", locks=root, concurrency=3, extra_env={"AGY_REPLAY_DELAY": "1"}))
        for c in cases:
            procs.append(c.start())
        for proc in procs:
            proc.communicate(timeout=60)
        assert [p.returncode for p in procs] == [0, 0]
        starts = sorted(float((c.root / "agy.starts").read_text().split()[0]) for c in cases)
        assert starts[1] - starts[0] >= 0.9, starts  # 第二个 agy 要等第一个出 init（约 1 秒）才起

    @case("launch_lock_released_at_init_not_at_exit")
    def _(root):
        (root / "a").mkdir()
        a = Case(root / "a", "hang", locks=root, concurrency=3)  # 打出 init 后一直跑
        proc = a.start()
        try:
            a.wait_pids()
            (root / "b").mkdir()
            started = time.monotonic()
            assert Case(root / "b", "success", locks=root, concurrency=3).run() == 0
            assert time.monotonic() - started < 10  # A 还在跑，B 没被启动锁堵住
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=30)

    @case("live_agy_process_refused")
    def _(root):
        token, sleeper = marker_sleep(root)
        other = subprocess.Popen([sleeper, "60"])  # ps comm 是这个独特路径：用匹配 comm 的模式模拟存活 agy
        try:
            c = Case(root, "success", pattern=token)
            assert c.run() == 3 and not c.argv_file.exists()
            assert "1884" in c.last
            for path in (f"{c.slot_prefix}.0", str(c.locks / "antigravity.launch.lock")):
                fd = os.open(path, os.O_RDWR)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 拒绝后槽位和启动锁也已释放
                os.close(fd)
        finally:
            other.kill()
            other.wait()

    @case("default_pattern_matches_comm_only")
    def _(root):
        sys.path.insert(0, str(BRIDGE.parent))
        import antigravity
        real = antigravity.subprocess.run
        ps = "11 1 /opt/homebrew/Caskroom/antigravity-cli/1.5.20,1/antigravity\n22 1 /Applications/Antigravity.app/Contents/MacOS/Electron\n33 1 sleep\n"
        antigravity.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, ps, "")
        try:
            os.environ.pop("FOREMAN_AGY_PROCESS_PATTERN", None)
            assert [x.split()[0] for x in antigravity.live_agy_processes()] == ["11"]
            assert antigravity.live_agy_processes({11: 1}) == []  # 已登记且父进程对得上的不算外来
            assert [x.split()[0] for x in antigravity.live_agy_processes({11: 99})] == ["11"]  # 父进程对不上仍是外来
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

    def summarize(c: Case, *extra: str) -> str:
        r = subprocess.run([sys.executable, "-B", str(BRIDGE.parent / "summarize.py"), *extra, str(root_jsonl(c)),
                            str(c.root / "run-1.stderr"), str(c.root / "run-1.last.md")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def root_jsonl(c: Case) -> pathlib.Path:
        return c.root / "run-1.jsonl"

    @case("retry_eligibility_500_then_success")
    def _(root):
        c = Case(root, "seq:eligibility-500,success")  # 第 1 次照 smoke/B：eligibility 500，没有 init
        assert c.run() == 0 and c.calls == 2 and c.summary["rc"] == 0
        assert c.summary["attempts"] == 2 and len(c.summary["retries"]) == 1 and "500" in c.summary["retries"][0]
        types = [e["_foreman"].get("type") for e in c.events if "_foreman" in e]
        assert types.count("attempt") == 2 and types.count("retry") == 1, types
        assert "OK" in c.last and c.thread_ref == fixture_conv("success")
        out = summarize(c)  # 报告不因为被重试掉的第一次失败标阻塞
        assert "需要人工" not in out and "模型侧 / 协议错误" not in out and "已自动重试 1 次" in out, out
        assert "[retry] attempt=1" in subprocess.run([sys.executable, "-B", str(BRIDGE.parent / "summarize.py"), "--tail", str(root_jsonl(c)), "20"],
                                                     capture_output=True, text=True).stdout
        assert "--- attempt 2 ---" in (root / "run-1.stderr").read_text()

    @case("retry_resume_uses_same_conversation")
    def _(root):
        conv = fixture_conv("resume")
        c = Case(root, "seq:eligibility-500,resume", conversation=conv)
        assert c.run() == 0 and c.calls == 2
        calls = [json.loads(x) for x in (root / "agy.argv.log").read_text().splitlines()]
        assert len(calls) == 2 and all(x[-2:] == ["--conversation", conv] for x in calls), calls

    @case("retry_exhausted_is_rc4")
    def _(root):
        c = Case(root, "seq:eligibility-500")
        assert c.run() == 4 and c.calls == 3  # 1 次 + 重试 2 次
        assert c.summary["subtype"] == "engine_down" and c.summary["engine_down_kind"] == "transient"
        assert "已自动重试 2 次" in c.last and "Eligibility check failed" in c.last
        out = summarize(c)
        assert "ENGINE_DOWN" in out and "执行器不可用" in out, out

    @case("auth_required_not_retried_rc4")
    def _(root):
        c = Case(root, "auth-required")  # Q1c 夹具：agy 自己跑完，result.error 是 authentication failed or timed out
        assert c.run() == 4 and c.calls == 1
        assert c.summary["engine_down_kind"] == "auth" and "认证失败" in c.last
        assert "oauth.example.invalid" not in c.last  # 原因只取命中的那一行，不带 OAuth 链接

    @case("auth_required_fails_fast")
    def _(root):
        c = Case(root, "auth_hang")  # 真 agy 此时会干等 60 秒；桥见到 Authentication required 就整组结束
        started = time.monotonic()
        assert c.run() == 4
        assert time.monotonic() - started < 10 and c.calls == 1
        assert c.summary["engine_down_kind"] == "auth" and "Authentication required" in c.last

    @case("quota_exhausted_rc4_not_retried")
    def _(root):
        c = Case(root, "quota-exhausted")  # 文本取自 #1018，未实测（1.5.20）
        assert c.run() == 4 and c.calls == 1 and c.summary["engine_down_kind"] == "quota"

    @case("auth_text_after_start_does_not_kill_the_turn")
    def _(root):
        c = Case(root, "auth_late")
        assert c.run() == 0 and c.summary["rc"] == 0 and c.summary["engine_down_kind"] is None

    @case("other_transient_reasons_are_retried")
    def _(root):
        for i, name in enumerate(("another-opener", "empty-conv-id", "success-noinit-emptyconv")):
            (root / str(i)).mkdir()
            c = Case(root / str(i), f"seq:{name},success")
            assert c.run() == 0 and c.calls == 2 and len(c.summary["retries"]) == 1, (name, c.summary)

    @case("failure_after_init_not_retried")
    def _(root):
        c = Case(root, "seq:late-error,success")  # init 之后才 500：不重试
        assert c.run() == 1 and c.calls == 1 and c.summary["attempts"] == 1 and c.summary["retries"] == []
        assert c.summary["subtype"] == "error"

    @case("soft_denied_and_invalid_model_not_retried")
    def _(root):
        c = Case(root, "seq:soft-denied,success")
        assert c.run() == 1 and c.calls == 1
        (root / "m").mkdir()
        m = Case(root / "m", "seq:error-exit1,success")  # invalid model selection
        assert m.run() == 1 and m.calls == 1

    @case("sigterm_during_retry_wait_is_143_no_more_attempts")
    def _(root):
        c = Case(root, "seq:eligibility-500", waits="20,20")
        proc = c.start()
        wait_retry(root)
        started = time.monotonic()
        proc.send_signal(signal.SIGTERM)  # 只发给本用例自己起的桥
        proc.wait(timeout=30)
        assert time.monotonic() - started < 3 and proc.returncode == 143, proc.returncode
        assert c.calls == 1 and c.summary["subtype"] == "interrupted"
        # 等待期间只占槽位、不占启动锁：别的桥此时能起跑
        # （桥已退出，这里只核对它没留下残余锁）
        fd = os.open(str(c.locks / "antigravity.launch.lock"), os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.close(fd)

    @case("retry_wait_holds_slot_not_launch_lock")
    def _(root):
        (root / "a").mkdir()
        a = Case(root / "a", "seq:eligibility-500", locks=root, concurrency=3, waits="20,20")
        proc = a.start()
        try:
            wait_retry(root / "a")
            fd = os.open(str(root / "antigravity.launch.lock"), os.O_RDWR)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 启动锁此刻是空的
            os.close(fd)
            fd = os.open(f"{root}/antigravity.slot.0", os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                raise AssertionError("重试等待期间槽位应仍被占用")
            except BlockingIOError:
                pass
            finally:
                os.close(fd)
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=30)

    @case("verify_identifies_bridge_before_term")
    def _(root):
        c = Case(root, "hang", grace="5")
        proc = c.start()
        try:
            agy_pid, child_pid = c.wait_pids()
            req = str(root / "run-1.request.json")
            def verify(pid, *extra):
                return subprocess.run([sys.executable, str(BRIDGE), "verify", req, str(pid), *extra], capture_output=True).returncode
            assert verify(proc.pid) == 0  # 只核实不发信号
            assert verify(agy_pid) == 1 and verify(os.getpid()) == 1  # 别的进程（包括 agy 自己）不算
            assert proc.poll() is None
            assert verify(proc.pid, "TERM") == 0
            proc.wait(timeout=30)
            assert proc.returncode == 143 and not alive(agy_pid) and not alive(child_pid)
            assert verify(proc.pid) == 1  # 已退出
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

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

    @case("summarize_success")
    def _(root):
        c = Case(root, "success")
        assert c.run() == 0
        out = summarize(c)
        assert "=== antigravity run" in out and "PROBE-MARK" in out
        assert "会话累计" in out and "!FULL" in out and "测试用同意原话" in out
        assert "正常收尾" in out and "软拒绝" not in out, out
        assert "model=gemini-4-neon-high" in out and "启动模型与请求不一致" not in out

    @case("summarize_model_mismatch")
    def _(root):
        c = Case(root, "review_success", extra_env={"AGY_REPLAY_INIT_MODEL": "claude-sonnet-5-5-high"})
        assert c.run() == 0
        out = summarize(c)
        assert "model=claude-sonnet-5-5-high" in out
        assert "⚠ 启动模型与请求不一致：启动 claude-sonnet-5-5-high，请求 gemini-4-neon-high" in out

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

    @case("summarize_writable_roots_treated_as_internal")
    def _(root):
        c = Case(root, "success", writable_roots=["/workspace/deliver dir"], role="research")
        assert c.run() == 0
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

    @case("out_path_symlink_preserves_link_and_mode")
    def _(root):
        archive_dir = root / "archive"
        archive_dir.mkdir()
        target = archive_dir / "old.md"
        target.write_text("old-archive", encoding="utf-8")
        target.chmod(0o644)
        link = root / "report-link.md"
        link.symlink_to(target)
        c = Case(root, "review_success", marker="## 总体印象", role="review", out_path=str(link))
        assert c.run() == 0 and (root / "run-1.rc").read_text() == "0"
        assert link.is_symlink() and os.path.realpath(link) == os.path.realpath(target)
        assert target.read_text(encoding="utf-8") == c.last and "## 总体印象" in target.read_text(encoding="utf-8")
        assert stat.S_IMODE(target.stat().st_mode) == 0o644

    @case("out_path_write_failure_is_rc1_out_copy_failed")
    def _(root):
        ro = root / "ro_dir"
        ro.mkdir()
        keep = ro / "keep.md"
        keep.write_text("old-keep", encoding="utf-8")
        ro.chmod(0o555)
        try:
            c = Case(root, "review_success", marker="## 总体印象", role="review", out_path=str(keep))
            assert c.run() == 1 and (root / "run-1.rc").read_text() == "1"
            assert c.summary["subtype"] == "out_copy_failed", c.summary
            assert keep.read_text(encoding="utf-8") == "old-keep"
            out = summarize(c)
            assert "out_copy_failed" in out and "需要人工/编排者判断" in out, out
        finally:
            ro.chmod(0o755)

    case("term_forwarded_no_orphan")(term_case("hang", "5"))
    case("term_ignored_then_sigkill")(term_case("hang_ignore_term", "1"))
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        raise SystemExit(selftest())
    raise SystemExit(fake_agy(sys.argv[1:]))
