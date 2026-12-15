"""Integration checks in selftest.sh's isolated project, using only replay engines."""
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

script, temp, directory = map(Path, sys.argv[1:])
sys.path.insert(0, str(script.parent))
from thread_model import binding_path, create_binding, has_runs, read_binding

tests = script.parents[1] / "tests"
pi = temp / "bin/pi"
pi.write_text("#!/bin/sh\necho pi-completed\n")
pi.chmod(0o755)
env = dict(os.environ, FOREMAN_SELFTEST="1", CLAUDE_BIN=str(tests / "claude_replay.py"),
           CLAUDE_REPLAY_SCENARIO="success", FOREMAN_AGY_BIN=str(tests / "antigravity_replay.py"),
           FOREMAN_AGY_PROCESS_PATTERN="NO-SUCH-AGY-PROCESS-TOKEN", AGY_REPLAY_LOG=str(temp / "binding.json"))


# 直接在分号后触发 TERM，尚未来得及写 .thread。
interrupted = temp / "interrupted-dispatch"
interrupted.mkdir()
functions = re.findall(r"^(?:publish_marker|begin_dispatch|cleanup_failed_dispatch)\(\) \{.*?^\}",
                       script.read_text(), re.M | re.S)
probe = "\n".join(functions) + '\nbegin_dispatch "$1" run 0 named research here\nkill -TERM "$$"'
result = subprocess.run(["bash", "-eu", "-c", probe, "interrupt", interrupted], env=env)
assert result.returncode == 143 and (interrupted / "run-1.cancelled").is_file()
assert has_runs(interrupted, "named") and not has_runs(interrupted, "implement")
(interrupted / "run-2.started").touch()
assert has_runs(interrupted, "implement")

consent = "用户同意\n使用此模型\n\n"
assert create_binding(interrupted, "utf8", "codex", "alternate", consent, 3)
for encoding in ("ascii", "ascii:replace"):
    helper = script.with_name("thread_model.py")
    for action, expected in [("read", f"codex\nalternate\n3\n{consent}.\n"),
                             ("report", f"线程绑定，经同意：{consent}（run-3）\n")]:
        data = subprocess.check_output([sys.executable, helper, action, interrupted, "utf8", "4"],
                                       env=dict(env, PYTHONIOENCODING=encoding))
        assert data == expected.encode("utf-8"), (encoding, action, data)


commands = 0


def command(*args, rc=0):
    global commands
    result = subprocess.run([script, *args], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, timeout=60)
    assert result.returncode == rc, (args, result.returncode, result.stdout[-800:])
    commands += 1
    return result.stdout


def snapshot(thread):
    path = binding_path(directory, thread)
    return (path.read_bytes(), path.stat().st_mtime_ns) if path.exists() else None


def run(thread, *args, expected=None, error=None, rc=4):
    before = snapshot(thread)
    records = set(directory.glob("run-*.*"))
    options = ["--thread", thread] if thread else []
    out = command("run", "role-model", "--pr", "here", "--prompt", temp / "brief.md", "--no-check",
                  "--title", "binding", "--timeout", "0030", *options, *args, rc=1 if error else rc)
    if error:
        assert error in out and records == set(directory.glob("run-*.*")), out
        assert before == snapshot(thread)
        print(next(line for line in out.splitlines() if error in line))
        return
    n = max(int(p.name.split(".")[0][4:]) for p in directory.glob("run-*.argv"))
    stem = directory / f"run-{n}"
    assert stem.with_suffix(".argv") not in records
    assert stem.with_suffix(".timeout").read_text() == "30"
    binding = read_binding(directory, thread or "alternate")
    if before:
        assert before == snapshot(thread)
    if binding and binding["consent"]:
        assert stem.with_suffix(".model-consent").read_text() == binding["consent"]
        if before or not thread:
            notice = f"线程绑定，经同意：{binding['consent']}（run-{binding['run']}）"
            assert notice in out, out
    if binding and binding["engine"] == "pi":
        argv = stem.with_suffix(".argv").read_bytes().split(b"\0")
        actual = argv[argv.index(b"--model") + 1].decode()
    else:
        request = json.loads(stem.with_suffix(".request.json").read_text())
        assert request["timeout"] == 30
        actual = request["model"]
        if request.get("transport") == "acp" and rc == 6:
            actual += "-" + request["effort"]
    assert actual == expected and f"model={expected}" in out, (actual, expected, out)
    print(f"run-{n} {thread or 'closeout'} {args} → {actual}")
    return out


def reject(thread, model, other):
    run(thread, "--model", other, "--model-consent", "仍须拒绝",
        error=f"线程 '{thread}' 的模型是 {model}，线程建立时就绑定了：换模型请 --thread <别的名字> 另起一条")


def preflight_error(message, *args):
    assert snapshot("invalid") is None
    run("invalid", "--role", "implement", *args, error=message)


preflight_error("--thinking 是 pi 档的开关", "--thinking", "high")
preflight_error("--timeout 必须是非负整数", "--timeout", "1.5")
preflight_error("--question-timeout 必须是非负整数", "--question-timeout", "bad")
preflight_error("--question-timeout 必须是非负整数", "--engine", "claude", "--question-timeout", "-1")
preflight_error("pi 不支持 --question-timeout", "--engine", "pi", "--question-timeout", "bad")
for engine in ("codex", "pi", "claude", "antigravity"):
    preflight_error("--full-access 必须带用户明确要求的原话", "--engine", engine, "--full-access", " \t\n　")
preflight_error("--max-turns 必须是正整数", "--engine", "claude", "--max-turns", "01")
preflight_error("--max-budget-usd 必须是正数", "--engine", "claude", "--max-budget-usd", "Infinity")
for key, engine, message in [("FOREMAN_CODEX_BIN", "codex", "找不到 codex 二进制"),
                             ("CLAUDE_BIN", "claude", "找不到 claude 可执行文件"),
                             ("FOREMAN_AGY_BIN", "antigravity", "找不到 agy 可执行文件")]:
    with patch.dict(env, {key: str(temp / "missing-bin")}):
        preflight_error(message, "--engine", engine, "--full-access", "测试同意")
with patch.dict(env, HOME=str(temp / "not-logged-in")):
    preflight_error("codex 未登录")
project = Path(env["FOREMAN_HOME"]) / "projects/proj/foreman.toml"
original_project = project.read_text()
try:
    for old, new, message in [
        ("[codex]", '[codex]\nrequest_user_input = "invalid"', "codex.request_user_input 必须是 true 或 false"),
        ("hold_idle_minutes = 360", 'hold_idle_minutes = "bad"', "codex.hold_idle_minutes 必须是非负数"),
        ("question_timeout = 600", 'question_timeout = "bad"', "--question-timeout 必须是非负整数"),
        ("question_timeout = 600", 'question_timeout = ""', "--question-timeout 必须是非负整数"),
        ("sandbox_network = true", 'sandbox_network = "bad"', "codex.sandbox_network 必须是 true 或 false"),
        ("web_search = true", 'web_search = "bad"', "codex.web_search 必须是 true 或 false"),
        ('approval_policy = "on-request"', 'approval_policy = "bad"', "codex.approval_policy 必须是"),
        ('approvals_reviewer = "auto_review"', 'approvals_reviewer = "bad"', "codex.approvals_reviewer 必须是"),
        ('approvals = "decline"', 'approvals = "bad"', "codex.approvals 必须是 accept 或 decline"),
    ]:
        assert old in original_project
        project.write_text(original_project.replace(old, new, 1))
        preflight_error(message)
finally:
    project.write_text(original_project)

original = snapshot("alternate")
link = temp / "report-link"
link.symlink_to(binding_path(directory, "alternate"))
for target in (link, link.readlink()):
    reviews = set(directory.glob("review-*"))
    assert "--out 不能指向线程模型绑定文件" in command("review", "role-model", "--out", target, rc=1)
    assert snapshot("alternate") == original and set(directory.glob("review-*")) == reviews
command("here", "role-model")
command("bootstrap", "role-model", "--pr", "extra", "--slug", "model-extra", "--no-install")
assert snapshot("alternate") == original
run("alternate", expected="alternate-model")
assert "线程绑定，经同意：x（run-5）" in command("report", "role-model", "6")
run("", "--closeout", expected="alternate-model")
run("alternate", "--model", "alternate-model", expected="alternate-model")
reject("alternate", "alternate-model", "gpt-6.3-astra")
assert (interrupted / "run-1.pr").read_text() == "here"
for marker in interrupted.glob("run-1.*"):
    (directory / marker.name.replace("run-1.", "run-9.")).write_bytes(marker.read_bytes())
run("", "--role", "implement", expected="alternate-model")
assert (directory / "run-10.thread").read_text() == "alternate"

for engine, model, other, rc in [("pi", "test/pi", "gpt-6.3-astra", 0), ("claude", "haiku", "opus", 0)]:
    run(engine, "--role", "implement", "--engine", engine, "--model", model,
        "--model-consent", "同意", expected=model, rc=rc)
    run(engine, expected=model, rc=rc)
    run(engine, "--model", model, expected=model, rc=rc)
    reject(engine, model, other)


def agy(thread, expected, *args):
    run(thread, "--full-access", "测试同意", *args, expected=expected, rc=6)
    assert json.loads((temp / "binding.json").read_text())["model"] == expected


for role, alias, full in [("research", "sonnet", "claude-sonnet-5-5-medium"),
                          ("implement", "opus", "claude-opus-5-5-high")]:
    agy(alias, full, "--role", role, "--engine", "antigravity", "--model", alias, "--model-consent", "同意")
    agy(alias, full)
    agy(alias, full, "--model", alias)
    reject(alias, full, "gemini")
agy("opus", "claude-opus-5-5-medium", "--model", "claude-opus-5-5-medium")
agy("opus", "claude-opus-5-5-low", "--effort", "low")
agy("opus", "claude-opus-5-5-high")
run("opus", "--effort", "max", error="只接受 low / medium / high / xhigh")


for suffix in ("", "-neon", "-argon"):
    for effort in ((), ("--effort", "high")):
        preflight_error("ACP 每轮必须设置档位，该模型不支持", "--engine", "antigravity",
                        "--model", "gemini-pro-orchestrator" + suffix, "--model-consent", "同意",
                        "--full-access", "测试同意", *effort)

config = Path(env["FOREMAN_HOME"]) / "config.toml"
saved = config.read_text()
try:
    config.write_text(saved.replace('home = "shared"', 'home = "invalid"'))
    with patch.dict(env, FOREMAN_CODEX_HOME=""):
        preflight_error("home 只能是 shared / isolated")
    config.write_text(saved.replace("\nconcurrency = 3\n", "\nconcurrency = 0\n", 1))
    (directory / "run-50.thread").write_text("old-claude")
    (directory / "run-50.cancelled").write_text("旧记录")
    for name in ("invalid", "old-claude"):
        run(name, "--role", "implement", "--engine", "claude", error="个 claude 线程在跑")
        assert snapshot(name) is None
    default = 'model = "gemini-4-neon-high"'
    assert default in saved
    config.write_text(saved.replace(default, 'model = "gemini-4-neon-xhigh"', 1))
    preflight_error("不支持档位 'xhigh'", "--engine", "antigravity", "--model", "opus", "--model-consent", "同意", "--full-access", "测试")
    agy("first-low", "claude-opus-5-5-low", "--role", "implement", "--engine", "antigravity",
        "--model", "opus", "--model-consent", "同意", "--effort", "low")
    assert read_binding(directory, "first-low")["model"] == "claude-opus-5-5-low"
    agy("first-low", "claude-opus-5-5-low")
    config.write_text(saved.replace(default, default + '\neffort = "low"', 1))
    agy("role-low", "gemini-4-neon-low", "--role", "implement", "--engine", "antigravity")
    assert read_binding(directory, "role-low")["model"] == "gemini-4-neon-low"
    agy("role-low", "gemini-4-neon-low")
    agy("role-low", "gemini-4-neon-high", "--effort", "high")
    agy("role-low", "gemini-4-neon-low")
    config.write_text(saved.replace("gpt-6.3-astra", "new-default"))
    run("implement", expected="gpt-6.3-astra")
    run("fresh", "--role", "implement", expected="new-default")
    (directory / "run-80.thread").write_text("old")
    (directory / "run-80.cancelled").write_text("旧记录")
    assert "老线程未绑定模型" in run("old", "--role", "implement", expected="new-default")
    run("old", "--model", "custom", "--model-consent", "同意", expected="custom")
    assert "老线程未绑定模型" in run("old", "--engine", "codex", expected="new-default")
    assert read_binding(directory, "old") is None
finally:
    config.write_text(saved)

assert create_binding(directory, "race", "codex", "winner", "同意", 83)
before = snapshot("race")
assert not create_binding(directory, "race", "codex", "loser", None, 84)
assert before == snapshot("race")
run("race", "--role", "implement", "--model", "loser", error="另起")
run("race", "--role", "implement", expected="winner")
for name, content in [("broken", "{"), ("missing", "{}")]:
    path = binding_path(directory, name)
    path.write_text(content)
    run(name, "--role", "implement", error=f"线程模型绑定文件损坏或无法读取：{path}")


# 完全权限覆盖后再校验，空 reviewer 可以省略。
try:
    project.write_text(original_project.replace('approval_policy = "on-request"', 'approval_policy = "bad"')
                       .replace('approvals_reviewer = "auto_review"', 'approvals_reviewer = "bad"'))
    run("override", "--role", "implement", "--full-access", "同意", expected="gpt-6.3-astra")
    n = read_binding(directory, "override")["run"]
    req = json.loads((directory / f"run-{n}.request.json").read_text())
    assert req["approval_policy"] == "never" and req["approvals_reviewer"] == ""
    for reviewer in ("user", "guardian_subagent", ""):
        project.write_text(original_project.replace('approvals_reviewer = "auto_review"',
                                                    f'approvals_reviewer = "{reviewer}"'))
        run("alternate", expected="alternate-model")
finally:
    project.write_text(original_project)


# 从真实 run / review 入口到 ACP 假服务端，使用 print 线程作隔离对照。
fake = temp / "bin/acp"
fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{tests}/antigravity_acp_replay.py" "$@" dispatch "$ACP_LOAD"\n')
fake.chmod(0o700)
slug = "claude-sonnet-5-5-high"
opts = ("--engine", "antigravity", "--model", slug, "--model-consent", "测试")
try:
    with patch.dict(env, FOREMAN_AGY_BIN=str(fake), ACP_EFFORT="high", ACP_LOAD="0"):
        preflight_error("必须有用户同意原话", *opts)
        (directory / "run-97.thread").write_text("old-agy")
        (directory / "run-97.request.json").write_text('{"transport":"acp"}')
        run("old-agy", "--role", "implement", "--engine", "antigravity", error="未绑定模型，不能续跑 ACP，请 --thread <新名> 另开线程")
        assert create_binding(directory, "printed", "antigravity", slug, "同意", 98)
        meta_path = directory / "meta.json"
        meta = json.loads(meta_path.read_text())
        meta["threads"]["printed"] = dict(engine="antigravity", role="implement", runs=["run-98"], ref="old")
        meta_path.write_text(json.dumps(meta))
        header = json.dumps({"_foreman": dict(engine="antigravity", model=slug, role="implement")})
        for ext, value in dict(thread="printed", engine="antigravity", role="implement", rc="0",
                               jsonl=header + "\n" + (tests / "fixtures/antigravity/success.out").read_text()).items():
            (directory / f"run-98.{ext}").write_text(value)
        (directory / "run-98.request.json").write_text(json.dumps(dict(model=slug, thread="printed")))
        run("printed", error="使用过 print，不能续跑 ACP，请 --thread <新名> 另开线程")
        assert "PROBE-MARK" in command("report", "role-model", "98")
        assert "[result] SUCCESS" in command("tail", "role-model", "--run", "98")
        assert re.search("run#98 .*antigravity .*DONE .*model=" + slug, command("status", "role-model"))
        project.write_text(original_project.replace("commands = []", 'commands = ["echo acp-check"]') +
                           '\n[engines.antigravity]\nconcurrency = 3\nfull_access_consent = "同意"\n')
        start = ("run", "role-model", "--pr", "here", "--thread", "acp", "--prompt", temp / "brief.md", "--timeout", "30")
        command(*start, "--role", "implement", *opts, "--question-timeout", "5", "--full-access", "本轮授权")
        bound = snapshot("acp")
        data = read_binding(directory, "acp")
        n = data["run"]
        req = json.loads((directory / f"run-{n}.request.json").read_text())
        assert (req["transport"], req["model"], req["effort"], req["question_timeout"]) == ("acp", slug[:-5], "high", 5)
        assert req["full_access_source"] == "--full-access"
        assert req["full_access_reason"] == "本轮授权" and (directory / f"run-{n}.check.rc").read_text() == "0"
        assert data["model"] == slug and "acp-check" in (directory / f"run-{n}.check.log").read_text()
        assert "配置 3，ACP 有效 3" in command("status", "role-model")
        reject("acp", slug, "gemini")
        for i, (tier, args) in enumerate([("low", ("--model", slug, "--effort", "low")),
                                         ("low", ("--model", "claude-sonnet-5-5-low")), ("high", ())], 1):
            with patch.dict(env, ACP_LOAD="1", ACP_EFFORT=tier):
                command(*start, *args)
            assert snapshot("acp") == bound
            req = json.loads((directory / f"run-{n+i}.request.json").read_text())
            assert (req["transport"], req["model"], req["effort"], req["conversation_id"]) == ("acp", slug[:-5], tier, "s")
        out = temp / "acp-review.md"
        out.write_text("旧报告")
        inode = out.stat().st_ino
        command("review", "role-model", "--pr", "here", *opts, "--out", out, "--timeout", "30")
        review = json.loads((directory / "review-1.request.json").read_text())
        assert review["full_access_source"] == "full_access_consent"
        assert review["conversation_id"] is None and review["question_timeout"] == 0
        assert out.read_text() == "## 总体印象" and out.stat().st_ino != inode
        assert out.stat().st_mtime_ns <= (directory / "review-1.rc").stat().st_mtime_ns
        assert "独立 review 不接 steer" in command("steer", "role-model", "--thread", "review-1", "test", rc=1)
        run("review-1", *opts, error="每次复审请用 foreman review 新开")
        with patch.dict(env, ACP_LOAD="1"):
            command(*start, "--model", "claude-sonnet-5-5-medium", rc=3)
        log = list(map(json.loads, (directory / f"run-{n+4}.jsonl").read_text().splitlines()))
        assert not any(e.get("acp") == "prompt" for e in log)
        assert log[-1]["_foreman"]["reason"] == "unsupported_model_slug"

        run("ordinary-review", "--role", "review", *opts, expected=slug[:-5], rc=0)
        with patch.dict(env, ACP_LOAD="1"):
            run("ordinary-review", expected=slug[:-5], rc=0)
        broken = directory / f"run-{n+6}.request.json"
        original = broken.read_bytes()
        broken.write_text("{")
        run("ordinary-review", error=f"线程 'ordinary-review' 请求文件损坏或无法读取：{broken}")
        broken.write_bytes(original)

        project.write_text(project.read_text() + '\n[roles.implement.antigravity]\nmodel = "gemini-4-neon-xhigh"\n')
        alias = ("--role", "implement", "--engine", "antigravity", "--model", "sonnet", "--model-consent", "同意")
        run("retry-tier", *alias, error="模型族 'claude-sonnet-5-5' 不支持档位 'xhigh'")
        assert snapshot("retry-tier") is None
        run("retry-tier", *alias, "--effort", "high", expected=slug[:-5], rc=0)
        assert read_binding(directory, "retry-tier")["model"] == slug

        # 已登记线程和绑定，尚未写 request 就中断。
        def retry_interrupted(name):
            number = 1 + max(int(p.stem[4:]) for p in directory.glob("run-*.thread"))
            stem = directory / f"run-{number}"
            assert create_binding(directory, name, "antigravity", slug, "同意", number)
            for ext, value in (("thread", name), ("role", "implement"), ("pr", "here"), ("rc", "3"), ("cancelled", "派发中断")):
                stem.with_suffix("." + ext).write_text(value)
            meta = json.loads(meta_path.read_text())
            rec = meta["threads"][name] = dict(engine="antigravity", role="implement", kind="run", runs=[stem.name])
            rec["ephemeral"] = True
            meta_path.write_text(json.dumps(meta))
            run(name, error="每次复审请用 foreman review 新开")
            del rec["ephemeral"]
            rec["ref"] = "existing"
            meta_path.write_text(json.dumps(meta))
            run(name, error="缺少请求记录")
            del rec["ref"]
            meta_path.write_text(json.dumps(meta))
            stem.with_suffix(".started").touch()
            run(name, error="缺少请求记录")
            stem.with_suffix(".started").unlink()
            run(name, expected=slug[:-5], rc=0)
            assert json.loads(meta_path.read_text())["threads"][name]["ref"] == "s"
        retry_interrupted("retry-acp")
finally:
    project.write_text(original_project)
print(f"线程绑定自测通过，{commands} 次 CLI 调用符合预期")
