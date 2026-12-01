#!/usr/bin/env python3
"""Antigravity CLI（agy）非交互桥（beta，只接实现角色）。

每轮一个 ``agy -p`` 进程；stdout 的 NDJSON 原样写入 jsonl，首尾补 foreman 账本事件。
agy 的退出码不透传：成功只看 result 事件，再按 claude 桥的 rc 语义映射
（0 成功 / 1 agy 跑了但失败 / 3 未开跑 / 143 被 foreman 终止）。
整机同一时间只允许一个 agy（#1884：并发启动会接管别的进程正在跑的会话）：
起跑前拿全机 flock，再查本机有没有别的 agy CLI 进程。
"""
from __future__ import annotations

import fcntl
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from antigravity_events import denied_summary  # noqa: E402

INTERRUPT_GRACE = 20
# Homebrew cask 的 agy 进程命令行含 /antigravity-cli/ 路径段；桌面版是 /Applications/Antigravity.app，不含。
PROCESS_PATTERN = "/antigravity-cli/"
SELFTEST = os.environ.get("FOREMAN_SELFTEST") == "1"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def write_json(path: pathlib.Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(value, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def foreman_event(path: pathlib.Path, payload: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"_foreman": payload}, ensure_ascii=False, separators=(",", ":")) + "\n")


def resolve_agy(req: dict) -> str:
    path = os.environ.get("FOREMAN_AGY_BIN") or req.get("agy_bin") or shutil.which("agy")
    return os.path.realpath(path) if path else ""


def update_thread_ref(meta_path: pathlib.Path, thread: str, conversation_id: str) -> None:
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        meta = {}
    target = meta.setdefault("threads", {}).setdefault(thread, {})
    target["engine"] = "antigravity"
    target["ref"] = conversation_id
    write_json(meta_path, meta)


def take_machine_lock(path: str) -> int | None:
    """整机 agy 锁；持有到 fd 关闭（桌面进程退出也会释放）。拿不到返回 None，不排队。"""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def live_agy_processes() -> list[str]:
    """本机存活的 agy CLI 进程（含用户自己开的）。查不出来就抛异常，由调用方按未开跑处理。"""
    pattern = os.environ.get("FOREMAN_AGY_PROCESS_PATTERN") if SELFTEST else None
    rx = re.compile(pattern or PROCESS_PATTERN)
    # 只认可执行文件路径（comm），不认整条命令行：别的进程只是在参数里提到这个路径不算 agy
    out = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True, timeout=10, check=True).stdout
    found = []
    for line in out.splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdigit() and int(pid) != os.getpid() and rx.search(command):
            found.append(f"{pid} {command[:120]}")
    return found


def classify(res: dict | None, expected: str | None, marker: str = "") -> tuple[int, str, str]:
    """按 result 事件判定 (rc, subtype, 原因)。成功 = SUCCESS + 无 denied_actions + conversation_id 非空 + response 非空。"""
    if res is None:
        return 1, "no_result", "agy 退出前没有 result 事件"
    status, conv = res.get("status"), res.get("conversation_id") or ""
    if status != "SUCCESS":
        return 1, str(res.get("finished_reason") or "error"), f"agy 报告失败 status={status}：{res.get('error') or '无 error 文本'}"
    denied = res.get("denied_actions")
    if denied:
        return 1, "soft_denied", ("软拒绝，整轮已被 agy 取消：headless 下需要审批的动作被自动拒绝（response 为空；"
                                  f"之后的 tool DONE 事件不代表已执行）。被拒动作：{denied_summary(denied)}")
    if not conv:
        return 3, "launch_error", "agy 返回空 conversation_id（按启动失败处理，不写线程 id）"
    if expected and conv != expected:
        return 3, "protocol_error", f"续跑的 conversation_id 与请求不一致（请求 {expected}，返回 {conv}）"
    if not str(res.get("response") or "").strip():
        return 1, "empty_response", "agy 返回空 response"
    if marker and not any(line.strip() == marker for line in str(res.get("response")).splitlines()):
        return 6, "no_report", f"最后一条消息缺 `{marker}`"
    return 0, "success", "success"


def run_bridge(request_path: pathlib.Path) -> int:
    req = json.loads(request_path.read_text(encoding="utf-8"))
    stem = pathlib.Path(str(request_path)[:-len(".request.json")])
    jsonl = pathlib.Path(req["jsonl_path"])
    stderr_path = pathlib.Path(req.get("stderr_path") or str(stem) + ".stderr")
    final_rc, subtype, reason = 3, "launch_error", ""
    raw_rc, interrupted = None, False
    proc: subprocess.Popen | None = None
    proc_lock, finished, hard_stop = threading.Lock(), threading.Event(), []
    lock_fd = stderr_fh = None
    result_event = None
    init_conv = ""
    grace = float(os.environ.get("FOREMAN_AGY_INTERRUPT_GRACE", INTERRUPT_GRACE)) if SELFTEST else INTERRUPT_GRACE
    expected = req.get("conversation_id") or None

    def kill_group(sig: int) -> None:
        with proc_lock:
            if proc is not None:
                try:
                    os.killpg(proc.pid, sig)
                except ProcessLookupError:
                    pass

    def term_group() -> None:  # 调用者保证 proc_lock 已持有或确认无竞争；SIGTERM 之后宽限期到仍不退就 SIGKILL 整个进程组
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        if not hard_stop:
            hard_stop.append(True)
            threading.Thread(target=lambda: finished.wait(grace) or kill_group(signal.SIGKILL), daemon=True).start()

    def on_term(_sig, _frame):
        nonlocal interrupted
        interrupted = True
        if proc_lock.acquire(blocking=False):  # Popen 原子段持锁时只留标记，出锁后由主线程补发
            try:
                term_group()
            finally:
                proc_lock.release()

    old_term = signal.signal(signal.SIGTERM, on_term)  # 在创建任何轮次文件前安装
    old_hup = signal.signal(signal.SIGHUP, on_term)  # 终端 / 会话挂断同样按终止处理
    try:
        jsonl.write_text("", encoding="utf-8")
        full_ok = req.get("user_explicitly_approved_full_access") is True and str(req.get("full_access_reason") or "").strip()
        foreman_event(jsonl, {"engine": "antigravity", "conversation_id": expected, "role": req.get("role"),
                              "model": req.get("model"), "permission_mode": "full_access", "cwd": req.get("cwd"),
                              "work_dir": req.get("work_dir") or None, "full_access_reason": req.get("full_access_reason"),
                              "started_at": now_iso()})
        if interrupted:
            raise InterruptedError
        if not full_ok:
            reason = "antigravity 无法限制在工作目录内，请求缺少用户同意原话，拒绝起跑"
            raise RuntimeError(reason)
        agy = resolve_agy(req)
        if not agy:
            reason = "找不到 agy 可执行文件（装 Antigravity CLI，或设 FOREMAN_AGY_BIN / [engines.antigravity] bin）"
            raise RuntimeError(reason)
        if not req.get("work_dir"):
            reason = "antigravity 必须在 PR 工作树里跑（本轮没有工作目录）"
            raise RuntimeError(reason)
        lock_fd = take_machine_lock(req["lock_path"])
        if lock_fd is None:
            reason = "整机已有一个 antigravity 轮次在跑（全机锁被占用，不排队）；等它结束再派"
            raise RuntimeError(reason)
        try:
            others = live_agy_processes()
        except Exception as exc:
            reason = f"无法检查本机 agy 进程（{exc}），按未开跑处理"
            raise RuntimeError(reason)
        if others:
            reason = ("本机有存活的 agy CLI 进程（可能是你自己开的交互式 agy）：请先关掉再派。原因：agy 已知 bug #1884，"
                      "并发启动 `agy -p` 会接管别的进程正在跑的会话、失控扣额度。进程：" + "; ".join(others[:3]))
            raise RuntimeError(reason)
        if interrupted:
            raise InterruptedError

        facts = ("\n\n---\n\n# Antigravity 引擎事实\n\n"
                 f"- 本轮按完全权限运行，没有沙箱也没有审批：只改工作目录 `{req['work_dir']}` 内的文件，不碰别处；本轮实际 cwd 就是它，相对路径以它为准。\n"
                 "- 一轮一进程：这个 turn 结束就是本轮结束。命令前台跑完再继续，不要后台等待。\n"
                 "- 没有提问工具；需要澄清时写进交付报告的「需要澄清」一节，STATUS 按实际情况用 PARTIAL 或 BLOCKED。\n")
        prompt = (pathlib.Path(req["dev_instructions_path"]).read_text(encoding="utf-8") + facts
                  + "\n\n---\n\n" + pathlib.Path(req["prompt_path"]).read_text(encoding="utf-8"))
        argv = [agy, "-p", prompt, "--output-format", "stream-json", "--model", str(req["model"])]
        if expected:
            argv += ["--conversation", expected]
        stderr_fh = stderr_path.open("wb")
        try:
            with proc_lock:
                if interrupted:
                    raise InterruptedError
                proc = subprocess.Popen(argv, cwd=req["work_dir"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=stderr_fh, start_new_session=True, bufsize=0)
        except OSError as exc:
            reason = f"agy 启动失败: {exc}"
            raise RuntimeError(reason)
        if interrupted:
            with proc_lock:
                term_group()
        assert proc.stdout
        for raw in iter(proc.stdout.readline, b""):
            with jsonl.open("ab") as fh:
                fh.write(raw)
            try:
                event = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not isinstance(event, dict):
                continue
            if event.get("event") == "init" and event.get("conversation_id") and not init_conv:
                init_conv = event["conversation_id"]
                if (not expected or init_conv == expected) and req.get("meta_path"):
                    update_thread_ref(pathlib.Path(req["meta_path"]), str(req["thread"]), init_conv)
            elif event.get("event") == "result":
                result_event = event
        try:
            raw_rc = proc.wait(timeout=grace + 2 if hard_stop else 5)
        except subprocess.TimeoutExpired:
            kill_group(signal.SIGKILL)
            raw_rc = proc.wait()
        res = (result_event or {}).get("result")
        final_rc, subtype, reason = classify(res if isinstance(res, dict) else None, expected, str(req.get("report_marker") or "").strip())
        if final_rc == 1 and subtype == "no_result":
            tail = stderr_path.read_text(encoding="utf-8", errors="replace").strip()[-600:]
            reason += f"（agy 退出码 {raw_rc}；stderr 尾部：{tail or '空'}）"
    except InterruptedError:
        pass
    except Exception as exc:
        reason = reason or f"antigravity 桥异常: {exc}"
    finally:
        if proc is not None and proc.poll() is None:
            with proc_lock:
                term_group()
            try:
                raw_rc = proc.wait(timeout=grace + 2)
            except subprocess.TimeoutExpired:
                kill_group(signal.SIGKILL)
                raw_rc = proc.wait()
        finished.set()
        signal.signal(signal.SIGTERM, old_term)
        signal.signal(signal.SIGHUP, old_hup)
        if stderr_fh is not None:
            stderr_fh.close()
        if lock_fd is not None:
            os.close(lock_fd)  # agy 已退出才放锁
        if interrupted:
            final_rc, subtype, reason = 143, "interrupted", "收到超时或终止信号"
        res = (result_event or {}).get("result") or {}
        if req.get("last_path"):
            response = str(res.get("response") or "")
            body = response if final_rc == 0 else (f"## foreman：antigravity 本轮失败（rc={final_rc} {subtype}）\n\n{reason}\n"
                                                     + (f"\n---\n\n{response}\n" if response.strip() else ""))
            pathlib.Path(req["last_path"]).write_text(body, encoding="utf-8")
        foreman_event(jsonl, {"type": "turn_summary", "rc": final_rc, "raw_rc": raw_rc, "subtype": subtype,
                              "terminal_reason": reason, "conversation_id": res.get("conversation_id") or None,
                              "usage": res.get("usage") or {}, "usage_basis": "session_cumulative",
                              "num_turns": res.get("num_turns"), "ended_at": now_iso()})
        pathlib.Path(str(stem) + ".rc").write_text(str(final_rc), encoding="utf-8")
    return final_rc


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "run":
        print("用法: antigravity.py run <request.json>", file=sys.stderr)
        return 2
    return run_bridge(pathlib.Path(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
