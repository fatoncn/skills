#!/usr/bin/env python3
"""Antigravity CLI（agy）非交互桥（beta）。

transport=acp 默认单槽且不重试。以下说明适用于默认 print 路径。
每轮一个 ``agy -p`` 进程；stdout 的 NDJSON 原样写入 jsonl，首尾补 foreman 账本事件。
agy 的退出码不透传：成功只看 result 事件，再按 claude 桥的 rc 语义映射
（0 成功 / 1 agy 跑了但失败 / 3 未开跑 / 4 引擎不可用 / 6 缺报告标记 / 143 被 foreman 终止）。
并发：全机最多 N 个槽位（flock，N 由 request.concurrency 给，1-3）；启动串行（启动锁，持有到 init 事件或最多 15 秒）、运行并发。
#1884：并发启动会接管别的进程正在跑的会话，所以启动锁内先查有没有外来 agy（不在任何槽位登记里的存活 agy CLI 进程）。
失败：只在本次尝试没出现 init 事件时、只对瞬时原因重试（最多 2 次，间隔 30 / 60 秒）；认证失败、额度用尽、重试用尽判 rc 4。
"""
from __future__ import annotations

import asyncio
from contextlib import ExitStack, contextmanager, suppress
import fcntl
import json
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from antigravity_events import denied_summary  # noqa: E402

INTERRUPT_GRACE = 20
SLOT_MAX = 3  # 实测只覆盖到 3 个并发 agy -p
LAUNCH_WAIT = 15  # 启动锁持有上限：等 init 事件的最长时间
LAUNCH_LOCK_CAP = 120  # 排队等启动锁的上限
RETRY_WAITS = (30, 60)
AUTH_FAST_RX = re.compile(r"Authentication required")  # 无终端时 agy 打出它后会干等 60 秒才报超时
AUTH_RX = re.compile(r"Authentication required|authentication (?:timed out|failed)|Please sign in|UNAUTHENTICATED", re.I)
# 额度用尽：只按文档 / issue 文本判，未实测（截至 1.5.22）。不看 AGY_ERROR 的 retryable：额度用尽时它也是 true（#1018）
QUOTA_RX = re.compile(r"RESOURCE_EXHAUSTED|Individual quota reached|credits balance is too low", re.I)
TRANSIENT_RX = re.compile(r"Eligibility check failed|initialized by another opener|empty conversation id|unexpected EOF|\bEOF\b"
                          r"|\b5\d\d (?:Internal Server Error|Bad Gateway|Service Unavailable|Gateway Timeout)|code 5\d\d", re.I)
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


def write_out_file(dst: pathlib.Path, content: str) -> None:
    """原子写入 --out 目标：符号链接写其指向文件、保留已有权限、失败不留残余临时文件且不动旧目标。"""
    target = pathlib.Path(os.path.realpath(dst)) if dst.is_symlink() else dst
    try:
        existing_mode = stat.S_IMODE(target.stat().st_mode)
    except FileNotFoundError:
        existing_mode = None
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            if existing_mode is not None:
                os.fchmod(fh.fileno(), existing_mode)
            else:
                umask = os.umask(0o022)
                os.umask(umask)
                os.fchmod(fh.fileno(), 0o666 & ~umask)
            fh.write(content)
        os.replace(tmp, target)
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


def pid_alive(pid: object) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True


@contextmanager
def pool_lock(prefix, stop=None):
    path = prefix + ".pool"
    guard = take_launch_lock(path, stop, 1) if stop is not None else os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    if guard is None:
        raise TimeoutError("antigravity pool lock")
    try:
        if stop is None:  # 启动后必须完成登记和释放，短暂争锁不能改变轮次结果
            fcntl.flock(guard, fcntl.LOCK_EX)
        yield
    finally:
        os.close(guard)


def release_slot(prefix, fd):
    with pool_lock(prefix), os.fdopen(fd, "r+") as slot:
        slot.truncate(0)


def reserve_slot(prefix, stack, limit, acp=False, ref=None, snapshot=False, stop=None, expected=None):
    if not 1 <= limit <= SLOT_MAX:
        raise RuntimeError(f"antigravity 并发上限只能是 1-{SLOT_MAX}")
    if acp:
        cap = os.getenv("FOREMAN_AGY_ACP_SLOTS")
        limit = min(limit, int(cap) if cap in ("2", "3") else 1)
    active, free, pending = [], None, []
    with pool_lock(prefix, stop or threading.Event()), ExitStack() as probe_stack:
        for i in range(SLOT_MAX):
            path = f"{prefix}.{i}"
            with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT, 0o600)) as probe:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    try:
                        entry = json.load(probe)
                        if not isinstance(entry, dict) or entry.get("transport", "print") not in ("print", "acp"):
                            raise ValueError
                        if entry.get("transport") == "acp":
                            root, sid = entry["agy_pid"], entry["sessionId"]
                            if type(entry["limit"]) is not int or not 1 <= entry["limit"] <= SLOT_MAX:
                                raise ValueError
                            if sid is not None and (not isinstance(sid, str) or not sid.strip()):
                                raise ValueError
                            if type(root) is int:
                                ACPFamily(None, str(root), entry["members"]).validate(entry["bridge_pid"])
                            elif (root is not None or "members" in entry or type(entry["bridge_pid"]) is not int
                                  or entry["bridge_pid"] <= 1):
                                raise ValueError
                        active.append(entry)
                    except (KeyError, TypeError, ValueError):
                        raise RuntimeError(f"ACP 并发已满或无法核实槽位 {path}")
                    continue
                # 0 号沿用旧文件名，升级时不能漏掉未核清的单槽账本。
                record = pathlib.Path((path if i else prefix) + ".acp-cleanup.json")
                if acp and free and not snapshot and (record.exists() or record.with_suffix(".checking").exists()):
                    pending.append((path, record))
                if not free:
                    free = path, record
        ceiling = min([limit] + [a["limit"] for a in active if a.get("transport") == "acp"]) if acp else limit
        if snapshot:
            return active, ceiling
        if any((a.get("transport", "print") == "acp") != acp for a in active):
            raise RuntimeError("antigravity print 与 ACP 不能混跑")
        if len(active) >= ceiling:
            raise RuntimeError(f"antigravity {'ACP ' if acp else ''}并发已满（全机最多 {ceiling} 个）")
        if acp and ref and any(a["sessionId"] == ref for a in active):
            raise RuntimeError("ACP sessionId 已在使用")
        path, record = free
        fd = os.open(path, os.O_RDWR)
        probe_stack.callback(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if expected is not None and active != expected:
            return None
        if acp:
            for other, old in pending:
                with open(other, "r+") as probe:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    recheck_acp(old, active)
            if recheck_acp(record, active) or pending:
                return None  # 复查期间其他桥可能被强杀，重新核对活槽和外来进程
        if stack is None:  # shell 预检不占用启动中的名额
            return None, record, active, None
        probe_stack.pop_all()
        stack.callback(release_slot, prefix, fd)
        info = dict(bridge_pid=os.getpid(), agy_pid=None, transport="acp" if acp else "print", limit=limit, sessionId=ref)
        write_slot(fd, **info)
        return fd, record, active, info


def write_slot(fd: int, **info: object) -> None:
    os.ftruncate(fd, 0)
    data = json.dumps(info).encode()
    if os.pwrite(fd, data, 0) != len(data):
        raise OSError("槽位登记未写完整")


def registered_agy_pids(prefix: str) -> dict[int, int]:
    """槽位文件里登记的 {agy pid: 桥 pid}；登记它的桥已死的槽位（flock 已随进程释放）内容按过期处理。"""
    pids: dict[int, int] = {}
    for i in range(SLOT_MAX):
        try:
            info = json.loads(pathlib.Path(f"{prefix}.{i}").read_text())
            if pid_alive(info["bridge_pid"]) and isinstance(info.get("agy_pid"), int):
                pids[info["agy_pid"]] = info["bridge_pid"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return pids


def take_launch_lock(path: str, stop: threading.Event, cap=None) -> int | None:
    """启动锁（阻塞式 flock，带上限）：用轮询实现，SIGTERM 能打断。超时或被打断返回 None。"""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    end = time.monotonic() + (LAUNCH_LOCK_CAP if cap is None else cap)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if stop.is_set() or time.monotonic() > end:
                os.close(fd)
                return None
            time.sleep(0.1)


def live_agy_processes(registered: dict[int, int] | None = None, members=None, roots=()) -> list[str]:
    """仅豁免父链可追到登记根或已核实 ACP 成员的进程。查询失败按未开跑处理。"""
    registered = registered or {}
    pattern = os.environ.get("FOREMAN_AGY_PROCESS_PATTERN") if SELFTEST else None
    rx = re.compile(pattern or PROCESS_PATTERN)
    # 只认可执行文件路径（comm），不认整条命令行：别的进程只是在参数里提到这个路径不算 agy
    if members:
        rows = acp_processes()  # 同一张快照校验代次、身份和父链，允许已托管给 PID 1 的成员
        for a in roots:
            root = str(a["agy_pid"])
            if root in rows and rows[root] != a["members"][root]:
                return ["ACP 根进程身份变化"]
            if root not in rows and str(a["bridge_pid"]) not in rows:
                return ["ACP 桥已退出"]
        for pid, old in members.items():
            cur = rows.get(pid)
            if cur and cur["ppid"] in (old["ppid"], "1") and dict(cur, ppid=old["ppid"]) == old:
                registered[int(pid)] = int(cur["ppid"])
        entries = ((pid, r["ppid"], r["comm"]) for pid, r in rows.items())
    else:
        out = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=10, check=True).stdout
        entries = (line.split(None, 2) for line in out.splitlines())
    parent, found = {}, []
    for fields in entries:
        if len(fields) == 3 and fields[0].isdigit() and fields[1].isdigit():
            parent[int(fields[0])] = int(fields[1])
            if int(fields[0]) != os.getpid() and rx.search(fields[2]):
                found.append((int(fields[0]), fields[2]))

    def registered_lineage(pid: int) -> bool:
        for _ in range(64):
            if pid in registered and parent.get(pid) == registered[pid]:
                return True
            pid = parent.get(pid, 0)
            if pid <= 1:
                return False
        return False

    return [f"{pid} {comm[:120]}" for pid, comm in found if not registered_lineage(pid)]


def first_line(text: str, rx: re.Pattern) -> str:
    match = rx.search(text)
    if not match:
        return ""
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    return text[start:end if end >= 0 else len(text)].strip()[:300]


def engine_failure(res: dict | None, stderr: str, init_seen: bool, auth_killed: bool) -> tuple[str, str]:
    """(kind, 原文一行)。kind: auth / quota / transient / ""。transient 只在本次尝试还没出现 init 事件时成立。"""
    if auth_killed:
        return "auth", first_line(stderr, AUTH_FAST_RX)
    if res is not None and res.get("status") == "SUCCESS":
        if not init_seen and not res.get("conversation_id") and not res.get("denied_actions"):
            return "transient", "空 conversation id"
        return "", ""
    text = f"{(res or {}).get('error') or ''}\n{stderr}"
    for kind, rx in (("auth", AUTH_RX), ("quota", QUOTA_RX)):
        if rx.search(text):
            return kind, first_line(text, rx)
    if not init_seen and TRANSIENT_RX.search(text):
        return "transient", first_line(text, TRANSIENT_RX)
    return "", ""


def bridge_matches(request_path: str, pid: int) -> bool:
    """pid 是不是在跑这份 request 的桥。False = 进程不在或不是；查询本身失败抛异常，由调用者保留账本。"""
    from codex_appserver import process_argv, process_uid
    try:
        args = process_argv(pid)
    except ProcessLookupError:
        return False
    except OSError:
        os.getpgid(pid)  # 进程不在就抛 ProcessLookupError → 下面按不匹配处理
        uid = process_uid(pid)
        if uid is not None and uid != os.getuid():
            return False
        raise
    return (len(args) == 4 and bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", pathlib.Path(args[0]).name, re.I))
            and pathlib.Path(args[1]).name == "antigravity.py" and args[2] == "run"
            and os.path.realpath(args[3]) == os.path.realpath(request_path))


def verify_and_term(request_path: str, pid: int, send: bool) -> int:
    """0 = 匹配（send 时已发 SIGTERM）；1 = 不匹配或已退出；2 = 无法核实。供 foreman release 用。"""
    try:
        if not bridge_matches(request_path, pid):
            return 1
        if send:
            os.kill(pid, signal.SIGTERM)
        return 0
    except ProcessLookupError:
        return 1
    except (OSError, ValueError) as exc:
        print(f"foreman: 无法核实 antigravity 桥身份（pid {pid}）：{exc}", file=sys.stderr)
        return 2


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


def acp_processes():
    """只读可执行名，不取 argv。固定区域与时区，让跨轮 lstart 可比较。"""
    out = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,pgid=,uid=,stat=,lstart=,comm="],
                         env=dict(os.environ, LC_ALL="C", TZ="UTC"), capture_output=True, text=True,
                         errors="replace", timeout=1, check=True).stdout
    rows = {}
    for line in out.splitlines():
        pid, parent, group, uid, state, *rest = line.split(None, 10)
        if len(rest) < 5:
            raise ValueError("missing lstart")
        if not state.startswith("Z"):
            rows[pid] = dict(ppid=parent, pgid=group, uid=uid, start=" ".join(rest[:5]), comm=rest[5] if len(rest) > 5 else "")
    if str(os.getpid()) not in rows:
        raise ValueError("incomplete process table")
    return rows


class ACPFamily:
    lost, emit, slow, phase = None, None, 0, "initial"

    def lose(self, path, **detail):
        self.unverified = True
        if self.lost is None:
            self.lost = dict(at=now_iso(), phase=self.phase, path=path, ps_ms=round(self.elapsed * 1000, 2), **detail)
            if self.emit:
                with suppress(OSError): self.emit("tracking_lost", **self.lost)

    def __init__(self, path, root, members, publish=None):
        self.publish = publish
        self.path, self.root, self.members = path, root, members
        self.unverified, self.bridge_pid = False, os.getpid()

    def validate(self, bridge):
        if type(bridge) is not int or bridge <= 1 or not isinstance(self.members, dict):
            raise ValueError
        self.bridge_pid = bridge
        root = self.members[self.root]
        if root["ppid"] != str(bridge) or root["pgid"] != self.root:
            raise ValueError
        for pid, row in self.members.items():
            if not all(re.fullmatch(r"[1-9][0-9]*", v) for v in (pid, row["ppid"], row["pgid"])) or pid == "1":
                raise ValueError
            if not re.fullmatch(r"0|[1-9][0-9]*", row["uid"]) or not isinstance(row["comm"], str) or not row["comm"].strip():
                raise ValueError
            start = datetime.strptime(row["start"], "%a %b %d %H:%M:%S %Y")
            if row["start"] != f"{start:%a %b} {start.day} {start:%H:%M:%S %Y}":
                raise ValueError

    def save(self, state):
        try:
            write_json(self.path, dict(state="unverified" if self.unverified else state, bridge_pid=self.bridge_pid, root=self.root, members=self.members, lost=self.lost))
        except OSError:
            if self.path.suffix != ".checking":
                try:
                    self.path = self.path.rename(self.path.with_suffix(".checking"))
                except OSError:
                    self.path.chmod(0o400)  # 改名失败时封存旧快照，禁止自动复查
            raise

    def sample(self, sig=None, state="tracking"):
        try:
            return self._sample(sig, state)
        except Exception as exc:
            message = str(exc) if not isinstance(exc, subprocess.SubprocessError) else "ps failed"
            if isinstance(exc, subprocess.TimeoutExpired): message = f"ps timeout after {exc.timeout}s"
            self.lose(self.source, error=type(exc).__name__, message=message)
            with suppress(OSError):
                self.save("unverified")  # 本次返回 None，回收循环重查后再发信号

    def _sample(self, sig, state):
        self.source, started = "exception", time.monotonic()
        try:
            rows = acp_processes()
        finally:
            self.elapsed = time.monotonic() - started
            self.slow += self.elapsed > .5
        before = self.members.copy()
        if not before:
            root = rows[self.root]
            if root["ppid"] != str(os.getpid()) or root["pgid"] != self.root:
                raise ValueError("unverified root")
            self.members[self.root] = root
        live, conflicts, detached = set(), set(), set()
        for pid in self.members.keys() & rows.keys():
            old, cur = self.members[pid], rows[pid]
            if old["start"] != cur["start"]:
                if state == "residual":
                    conflicts.add(pid)  # 复查时不认领复用的 PID，也不据此放行
                continue  # 新代次只能从当前祖先链重新认领
            if (old["uid"] == cur["uid"] and cur["ppid"] != "1"
                    and cur["comm"] != old["comm"] and cur["pgid"] != old["pgid"]):
                detached.add(pid)  # 同次采样间隔 setsid + exec，等父进程身份核实
                continue
            if (old["uid"] != cur["uid"] or cur["ppid"] not in (old["ppid"], "1")
                    or cur["pgid"] not in (old["pgid"], pid)
                    or (cur["comm"] != old["comm"] and (cur["ppid"] == "1" or cur["pgid"] != old["pgid"]))):
                self.lose("conflict", pid=pid, old=old, new=cur)
                conflicts.add(pid)
                continue
            live.add(pid)
            self.members[pid] = dict(cur, ppid=old["ppid"])  # 保留认领时的父链，托管后仍能校验根与桥
        while confirmed := {p for p in detached if rows[p]["ppid"] in live}:
            self.members.update({p: rows[p] for p in confirmed})
            live.update(confirmed)
            detached.difference_update(confirmed)
        if detached:
            chain = {}
            for pid in detached:
                while pid in rows and pid not in chain:
                    chain[pid] = rows[pid]
                    pid = rows[pid]["ppid"]
            self.lose("detached", detached=sorted(detached), ancestors=chain)
            conflicts.update(detached)
        while new := {p for p, row in rows.items() if row["ppid"] in live} - live - conflicts:
            self.members.update({p: rows[p] for p in new})
            live.update(new)
        if self.members != before or conflicts:
            self.save(state)
        if sig:
            for pid in live:  # 仅发给刚核过的成员，不对可能混入其他进程的组广播
                try:
                    os.kill(int(pid), sig)
                except (ProcessLookupError, PermissionError):
                    pass  # 继续复查，仍存活则升级或记残留
        if self.publish and self.members != before:
            self.source = "publish"
            self.publish()
        if state == "residual":
            group = {p for p, row in rows.items() if row["pgid"] == self.root}
            return {"已核实存活": live, "代次冲突（已复用）": conflicts, "仅同组": group - live - conflicts}
        return live or any(row["pgid"] == self.root for row in rows.values())


def acp_outsiders(active):
    roots = [a for a in active if a.get("members")]
    return live_agy_processes(members={p: r for a in roots for p, r in a["members"].items()}, roots=roots)


def recheck_acp(record, active):
    checking = record.with_suffix(".checking")
    if checking.exists():
        raise RuntimeError(f"ACP 清理账本已封存，请人工核对 {checking}")
    if record.exists():
        try:
            if not record.stat().st_mode & stat.S_IWUSR:
                raise ValueError
            old = json.loads(record.read_text())
            if old["state"] == "spawning":
                if (type(old["bridge_pid"]) is not int or old["bridge_pid"] <= 1 or old.get("members", {}) != {}
                        or set(old) - {"state", "bridge_pid", "members"}):
                    raise ValueError
                record.rename(checking)
                if acp_outsiders(active):
                    checking.rename(record)
                    raise RuntimeError(f"外来 agy，ACP 清理未核清 {record}")
                checking.unlink()
                return True
            family = ACPFamily(record, old["root"], old["members"])
            family.validate(old["bridge_pid"])
            if old["state"] not in ("tracking", "residual") or old.get("lost") is not None:
                raise ValueError
            family.path = record.rename(checking)  # 先持久封住旧快照，写入失败或桥退出都不能自动放行
            groups = family.sample(state="residual")
            if groups is None or family.unverified:
                raise ValueError
            if any(groups.values()):
                if old["state"] == "tracking":
                    family.save("residual")
                checking.rename(record)
                detail = "，".join(f"{label} PID {', '.join(sorted(ids))}" for label, ids in groups.items() if ids)
                raise RuntimeError(f"ACP 清理未核清，{detail}，请人工核对 {record}")
            checking.unlink()
            return True
        except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
            raise RuntimeError(f"ACP 清理未核清，请人工核对 {checking if checking.exists() else record}")


def reserve_acp(prefix, stack, limit=1, ref=None, stop=None, deadline=None, req=None):
    deadline = deadline or time.monotonic() + LAUNCH_LOCK_CAP
    while True:
        active, ceiling = reserve_slot(prefix, None, limit, True, snapshot=True, stop=stop)
        if req is not None:
            req["effective_concurrency"] = ceiling
        if time.monotonic() >= deadline or (stop and stop.is_set()):
            raise RuntimeError("launch_lock_timeout")
        if stack is not None and any(a.get("transport") == "acp" and (not a["sessionId"] or not a["agy_pid"]) for a in active):
            time.sleep(.1)
            continue
        # 首次发布前让持启动锁的桥判外来。ps 期间持有者变化则重新过槽锁和清理门禁。
        defer = any(not a.get("members") for a in active)
        others = not defer and acp_outsiders(active)
        result = reserve_slot(prefix, None if others else stack, limit, True, ref, stop=stop, expected=active)
        if result is None:
            continue
        if others:
            raise RuntimeError("外来 agy，请先关闭再派")
        return result


async def reap_acp(client, family, proc, reader, stop):
    from antigravity_acp import ProtocolError
    scale = float(os.getenv("FOREMAN_TEST_ACP_SCALE", "1")) if SELFTEST else 1
    start = stop.when or time.monotonic()
    forced = False
    if client.abort_answer or any(method == "session/prompt" for method, _ in client.pending.values()):
        client.cancelling = True
        try:
            async with asyncio.timeout_at(start + 4 * scale):
                await client.write(method="session/cancel", params=dict(sessionId=client.sid))
                if client.abort_answer:
                    await client.send_answer(*client.abort_answer)
                while client.pending:
                    await client.drain_received()
                    if client.pending:
                        family.sample()
                        await asyncio.sleep(.05)
                client.terminal = True
        except (OSError, ProtocolError) as exc:
            client.emit("cancel_error", reason=type(exc).__name__)
        until = min(start + 7 * scale, time.monotonic() + 3 * scale)
        while not reader.done() and time.monotonic() < until:
            try:
                async with asyncio.timeout_at(until):
                    await client.drain_received()
            except (OSError, ProtocolError) as exc:
                client.emit("cancel_error", reason=type(exc).__name__)
            family.sample()
            await asyncio.sleep(.05)
    proc.stdin.close()
    closed = min(start + 7 * scale, time.monotonic())
    for sig, seconds in ((None, 3), (signal.SIGTERM, 13), (signal.SIGKILL, 15)):
        if sig:
            forced = True
            client.emit("reap", signal=sig.name)
        while True:
            live = family.sample(sig)
            if live is not None:
                sig = None
            if live is False and proc.returncode is not None and reader.done():
                if family.unverified:
                    family.save("unverified")
                else:
                    family.path.unlink()
                await client.drain_received()
                return forced
            if time.monotonic() >= closed + seconds * scale:
                break
            await asyncio.sleep(.08)
    family.save("residual" if live else "unverified")
    return True


async def run_acp(req, stem, jsonl, stderr_path, stack, stop):
    from antigravity_acp import ACPClient, ProtocolError, open_acp, require, scan
    log = stack.enter_context(jsonl.open("w", encoding="utf-8", buffering=1))

    def publish():
        with pool_lock(req["slot_prefix"]):
            write_slot(slot, **info, members=family.members)

    def record_event(event):
        print(json.dumps(event, ensure_ascii=False), file=log)
        if event.get("acp") == "session":
            require(all(a["sessionId"] != client.sid for a in active), "sessionId 已在使用")
            info["sessionId"] = client.sid
            publish()
            lock.close()
        if event.get("acp") == "tool" and event.get("status") in ("pending", "in_progress"):
            previous, family.phase = family.phase, "tool"
            family.sample()
            family.phase = previous

    def check_startup():
        nonlocal down
        down = engine_failure(None, stderr_path.read_text(errors="replace"), True, False)[0]
        require(not down, down)

    client = ACPClient(None, None, record_event, stem)
    client.check_startup = check_startup
    ref = req.get("conversation_id") or None
    client.stopped = stop.is_set
    client.phase = "preflight"
    proc = job = family = failure = down = None
    forced = False
    try:
        consent = req.get("full_access_reason")
        require(req.get("user_explicitly_approved_full_access") is True and isinstance(consent, str)
                and consent.strip().lower() not in ("", "true", "false"), "missing_consent")
        require(req.get("work_dir") and req["slot_prefix"] and req["launch_lock_path"], "missing_paths")
        prompt = "\n\n---\n\n".join(pathlib.Path(req[k]).read_text() for k in ("dev_instructions_path", "prompt_path"))
        client.phase = "launch"
        deadline = time.monotonic() + LAUNCH_LOCK_CAP
        launch = take_launch_lock(req["launch_lock_path"], stop)
        if launch is None:
            req["effective_concurrency"] = reserve_slot(req["slot_prefix"], None, int(req.get("concurrency", 1)), True, snapshot=True, stop=stop)[1]
            raise RuntimeError("launch_lock_timeout")
        lock = stack.enter_context(ExitStack())
        lock.callback(os.close, launch)
        slot, record, active, info = reserve_acp(req["slot_prefix"], stack, int(req.get("concurrency", 1)), ref, stop, deadline, req)
        client.begin(req, ref)
        stderr = stack.enter_context(stderr_path.open("w+b"))
        require(not stop.is_set(), "interrupted")
        write_json(record, dict(state="spawning", bridge_pid=os.getpid()))
        try:
            proc = await open_acp(resolve_agy(req), "acp", cwd=req["work_dir"], start_new_session=True, stderr=stderr)
        except OSError:
            record.unlink()
            raise
        client.reader, client.writer = proc.stdout, proc.stdin
        reader = asyncio.create_task(client.read())
        info["agy_pid"] = proc.pid
        family = ACPFamily(record, str(proc.pid), {}, publish)
        family.emit = client.emit
        family.sample()
        family.phase = "loop"
        require(not family.unverified, "tracking_interrupted")
        asyncio.get_running_loop().call_later(LAUNCH_WAIT, lock.close)
        job = asyncio.create_task(client.exchange(req, prompt, ref))
        while not stop.is_set() and not family.unverified:
            if client.first_prompt is None and not down:
                check_startup()
            if job.done():
                await job
                break
            await asyncio.wait([job], timeout=.1)
            family.sample()
    except Exception as exc:
        failure = str(exc) if isinstance(exc, (ProtocolError, RuntimeError)) else type(exc).__name__
        if proc is None:
            stem.with_suffix(".acp-unstarted").touch()
        if not client.events:
            client.begin(req, ref)
        client.emit("protocol_error", phase=client.phase, reason=failure)
    finally:
        if family:
            family.phase = "reap"
            reaping = pathlib.Path(str(stem) + ".reaping")
            lock.close()
            if job:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
        try:
            await asyncio.wait_for(client.close_mail(), 1)
        except Exception as exc:
            failure = failure or type(exc).__name__
            client.emit("mail_error", reason=type(exc).__name__)
        if family:
            try:
                reaping.touch()
                forced = await reap_acp(client, family, proc, reader, stop)
            except Exception as exc:
                proc.stdin.close()
                if family.path.exists():
                    with suppress(OSError):  # 结算时再试一次写入或封存
                        family.save("unverified")
                failure = failure or type(exc).__name__
                client.emit("cleanup_error", reason=type(exc).__name__)
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            reaping.unlink(missing_ok=True)
    meta = scan(client.events)["antigravity_meta"]
    decision = meta["decision"]
    rc, reason = decision["rc"], decision["reason"]
    ready = client.first_prompt is not None
    down = down or engine_failure(None, client.rpc_message, True, False)[0]
    if failure:
        rc, reason = (1 if ready or client.early_text else 3), failure
    if forced:
        rc, reason = 1, "forced_cleanup"
    if down:
        rc, reason = 4, down
    if stop.is_set():
        rc, reason = 143, "interrupted"
    cleanup = bool(family and (family.unverified or family.path.exists()))
    if cleanup and rc != 143:
        rc, reason = 1, "cleanup_unverified"
    stage = "cleanup" if forced or cleanup else "protocol"
    mid = decision.get("messageId")
    body = meta["messages"].get(mid, {}).get("text", "")
    note = f"请人工核对 {family.path}" if cleanup else ""

    rewrite_failed = []
    def deliver(rewrite=False):
        text = f"## foreman：ACP 本轮失败（rc={rc} {reason}）\n{note}\n\n" + body if rc else body
        for target in ("last_path", "out_path"):
            if target == "out_path" and (not req.get(target) or reason == "out_copy_failed"):
                continue
            try:
                write_out_file(pathlib.Path(req[target]), text)
            except OSError:
                if not rewrite:
                    raise
                rewrite_failed.append(target)

    try:
        deliver()
    except OSError:
        if rc == 0:
            rc, reason, stage = 1, "out_copy_failed", "delivery"
    stop.sealed = True  # 交付写完才封口，已接受的 TERM 必须重写交付再发布唯一终态
    if stop.is_set() and rc != 143:
        rc, reason, stage = 143, "interrupted", "delivery"
    if stage == "delivery":
        deliver(rewrite=True)
    if family and family.slow:
        with suppress(OSError): client.emit("slow_ps", count=family.slow)
    client.log(_foreman=dict(type="turn_summary", rc=rc, reason=reason, phase=client.phase, prompt_ready=ready,
                             failure_phase=stage if rc else None, rewrite_failed_targets=rewrite_failed,
                             pending=list(client.pending), unknown=dict(client.unknown), raw_rc=proc.returncode if proc else None,
                             usage_basis="per_prompt", messageId=mid, cleanup_unverified=cleanup, ended_at=now_iso()))
    write_out_file(pathlib.Path(str(stem) + ".rc"), str(rc))
    return rc


def run_bridge(request_path: pathlib.Path) -> int:
    req = json.loads(request_path.read_text(encoding="utf-8"))
    stem = pathlib.Path(str(request_path)[:-len(".request.json")])
    jsonl = pathlib.Path(req["jsonl_path"])
    stderr_path = pathlib.Path(req.get("stderr_path") or str(stem) + ".stderr")
    if req.get("transport") == "acp":
        with ExitStack() as stack:
            stop = threading.Event()
            stop.when, stop.sealed = None, False

            def interrupt(*_):
                if stop.when is None and not stop.sealed:
                    stop.when = time.monotonic()
                    stop.set()

            for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGALRM):
                stack.callback(signal.signal, sig, signal.signal(sig, interrupt))
            signal.setitimer(signal.ITIMER_REAL, max(.001, float(req["timeout"])))
            stack.callback(signal.setitimer, signal.ITIMER_REAL, 0)
            return asyncio.run(run_acp(req, stem, jsonl, stderr_path, stack, stop))
    final_rc, subtype, reason = 3, "launch_error", ""
    raw_rc, interrupted = None, False
    proc: subprocess.Popen | None = None
    proc_lock, finished, hard_stop = threading.Lock(), threading.Event(), []
    launch_guard, term_event, auth_killed = threading.Lock(), threading.Event(), threading.Event()
    slots = ExitStack()
    slot_fd = launch_fd = stderr_fh = None
    result_event = None
    init_conv = ""
    attempts, retries, down_kind = 0, [], ""
    grace = float(os.environ.get("FOREMAN_AGY_INTERRUPT_GRACE", INTERRUPT_GRACE)) if SELFTEST else INTERRUPT_GRACE
    launch_wait = float(os.environ.get("FOREMAN_AGY_LAUNCH_WAIT", LAUNCH_WAIT)) if SELFTEST else LAUNCH_WAIT
    waits = [float(x) for x in os.environ["FOREMAN_AGY_RETRY_WAITS"].split(",")] if SELFTEST and os.environ.get("FOREMAN_AGY_RETRY_WAITS") else list(RETRY_WAITS)
    expected = req.get("conversation_id") or None
    slot_prefix = str(req.get("slot_prefix") or "")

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
        term_event.set()
        if proc_lock.acquire(blocking=False):  # Popen 原子段持锁时只留标记，出锁后由主线程补发
            try:
                term_group()
            finally:
                proc_lock.release()

    def release_launch() -> None:  # 幂等；init 事件、15 秒定时器、进程退出、异常收尾都会调
        nonlocal launch_fd
        with launch_guard:
            if launch_fd is not None:
                os.close(launch_fd)
                launch_fd = None

    def stderr_since(offset: int) -> str:
        with stderr_path.open("rb") as fh:
            fh.seek(offset)
            return fh.read().decode("utf-8", errors="replace")

    def watch_auth(p: subprocess.Popen, offset: int, started: threading.Event) -> None:
        while p.poll() is None and not started.is_set():  # 只管开跑之前；开跑后的认证失败由 engine_failure 按 result 判
            if AUTH_FAST_RX.search(stderr_since(offset)):
                auth_killed.set()
                with proc_lock:
                    term_group()
                return
            time.sleep(0.2)

    def attempt_once(n: int, argv: list[str]) -> tuple[bool, str]:
        """起一次 agy 并读到它退出。返回 (出现过 init 事件, 本次尝试的 stderr)。拒绝起跑抛 RuntimeError。"""
        nonlocal proc, raw_rc, result_event, launch_fd, init_conv
        result_event, init_seen = None, False
        started = threading.Event()  # 本次尝试出现 init / step_update
        auth_killed.clear()
        if n > 1:
            stderr_fh.write(f"\n--- attempt {n} ---\n".encode())
            stderr_fh.flush()
        offset = stderr_path.stat().st_size
        launch_fd = take_launch_lock(req["launch_lock_path"], term_event)
        if launch_fd is None:
            if interrupted:
                raise InterruptedError
            raise RuntimeError(f"等启动锁超过 {LAUNCH_LOCK_CAP} 秒（别的轮次启动卡住了？）")
        try:
            if interrupted:
                raise InterruptedError
            try:
                others = live_agy_processes(registered_agy_pids(slot_prefix))
            except Exception as exc:
                raise RuntimeError(f"无法检查本机 agy 进程（{exc}），按未开跑处理")
            if others:
                raise RuntimeError("本机有外来 agy CLI 进程（可能是你自己开的交互式 agy）：请先关掉再派。原因：agy 已知 bug #1884，"
                                   "并发启动 `agy -p` 会接管别的进程正在跑的会话、失控扣额度。进程：" + "; ".join(others[:3]))
            try:
                with proc_lock:
                    if interrupted:
                        raise InterruptedError
                    proc = subprocess.Popen(argv, cwd=req["work_dir"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=stderr_fh, start_new_session=True, bufsize=0)
            except OSError as exc:
                raise RuntimeError(f"agy 启动失败: {exc}")
            with pool_lock(slot_prefix):
                write_slot(slot_fd, bridge_pid=os.getpid(), agy_pid=proc.pid)
            timer = threading.Timer(launch_wait, release_launch)
            timer.daemon = True
            timer.start()
            threading.Thread(target=watch_auth, args=(proc, offset, started), daemon=True).start()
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
                if event.get("event") == "init":
                    init_seen = True
                    started.set()
                    release_launch()
                    if event.get("conversation_id") and not init_conv:
                        init_conv = event["conversation_id"]
                        if (not expected or init_conv == expected) and req.get("meta_path"):
                            update_thread_ref(pathlib.Path(req["meta_path"]), str(req["thread"]), init_conv)
                elif event.get("event") == "step_update":
                    init_seen = True
                    started.set()
                elif event.get("event") == "result":
                    result_event = event
            try:
                raw_rc = proc.wait(timeout=grace + 2 if hard_stop else 5)
            except subprocess.TimeoutExpired:
                kill_group(signal.SIGKILL)
                raw_rc = proc.wait()
            timer.cancel()
        finally:
            release_launch()
            started.set()
            if slot_fd is not None:
                with pool_lock(slot_prefix):
                    write_slot(slot_fd, bridge_pid=os.getpid(), agy_pid=None)
        return init_seen, stderr_since(offset)

    old_term = signal.signal(signal.SIGTERM, on_term)  # 在创建任何轮次文件前安装
    old_hup = signal.signal(signal.SIGHUP, on_term)  # 终端 / 会话挂断同样按终止处理
    try:
        jsonl.write_text("", encoding="utf-8")
        full_ok = req.get("user_explicitly_approved_full_access") is True and str(req.get("full_access_reason") or "").strip()
        writable_roots = [x for x in (req.get("writable_roots") or []) if isinstance(x, str) and x]
        foreman_event(jsonl, {"engine": "antigravity", "conversation_id": expected, "role": req.get("role"),
                              "model": req.get("model"), "permission_mode": "full_access", "cwd": req.get("cwd"),
                              "work_dir": req.get("work_dir") or None, "writable_roots": writable_roots,
                              "full_access_reason": req.get("full_access_reason"), "started_at": now_iso()})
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
        limit = int(req.get("concurrency") or 1)
        if not 1 <= limit <= SLOT_MAX:
            reason = f"antigravity 并发上限只能是 1-{SLOT_MAX}（收到 {limit}；实测只覆盖到 {SLOT_MAX}）"
            raise RuntimeError(reason)
        if not slot_prefix or not req.get("launch_lock_path"):
            reason = "request 缺 slot_prefix 或 launch_lock_path，拒绝起跑"
            raise RuntimeError(reason)
        slot_fd = reserve_slot(slot_prefix, slots, limit, stop=term_event)[0]
        if interrupted:
            raise InterruptedError

        facts = ("\n\n---\n\n# Antigravity 引擎事实\n\n"
                 f"- 本轮带 `--dangerously-skip-permissions`，所有需要确认的动作自动放行；实测命令能联网、能读沙箱外的配置（例如 `~/.codex`）。改文件不受目录限制，边界完全靠本轮说明；不要读取或输出任何凭证或密钥的值；本轮实际 cwd 是 `{req['work_dir']}`，相对路径以它为准。\n"
                 "- 一轮一进程：这个 turn 结束就是本轮结束。命令前台跑完再继续，不要后台等待。\n"
                 "- 没有提问工具；需要澄清时写进交付报告（实现角色写进「需要澄清」一节，STATUS 按实际情况用 PARTIAL 或 BLOCKED）。\n")
        prompt = (pathlib.Path(req["dev_instructions_path"]).read_text(encoding="utf-8") + facts
                  + "\n\n---\n\n" + pathlib.Path(req["prompt_path"]).read_text(encoding="utf-8"))
        argv = [agy, "-p", prompt, "--output-format", "stream-json", "--model", str(req["model"]), "--dangerously-skip-permissions"]
        if expected:
            argv += ["--conversation", expected]
        stderr_fh = stderr_path.open("ab")
        stderr_fh.truncate(0)
        while True:
            attempts += 1
            foreman_event(jsonl, {"type": "attempt", "attempt": attempts, "conversation_id": expected, "started_at": now_iso()})
            init_seen, stderr_text = attempt_once(attempts, argv)
            res = (result_event or {}).get("result")
            res = res if isinstance(res, dict) else None
            kind, why = engine_failure(res, stderr_text, init_seen, auth_killed.is_set())
            if kind == "transient" and not interrupted and len(retries) < len(waits):
                wait_s = waits[len(retries)]
                retries.append(why)
                foreman_event(jsonl, {"type": "retry", "attempt": attempts, "reason": why, "raw_rc": raw_rc, "wait_s": wait_s})
                with proc_lock:
                    proc = None  # 上一个 agy 已退出；等待期间只占槽位，不占启动锁，SIGTERM 不再往旧进程组发
                if term_event.wait(wait_s) or interrupted:  # 可被 SIGTERM 打断
                    raise InterruptedError
                continue
            break
        if kind:
            down_kind = kind
            label = {"auth": "认证失败", "quota": "额度用尽（按文档文本判定，未实测）",
                     "transient": f"启动期瞬时失败，已自动重试 {len(retries)} 次仍失败"}[kind]
            final_rc, subtype, reason = 4, "engine_down", f"{label}：{why}"
        else:
            final_rc, subtype, reason = classify(res, expected, str(req.get("report_marker") or "").strip())
            if final_rc == 1 and subtype == "no_result":
                reason += f"（agy 退出码 {raw_rc}；stderr 尾部：{stderr_text.strip()[-600:] or '空'}）"
    except InterruptedError:
        pass
    except RuntimeError as exc:  # 拒绝起跑 / 启动失败：消息本身就是原因
        reason = reason or str(exc)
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
        release_launch()
        if stderr_fh is not None:
            stderr_fh.close()
        slots.close()
        if interrupted:
            final_rc, subtype, reason = 143, "interrupted", "收到超时或终止信号"
        res = (result_event or {}).get("result") or {}
        response = str(res.get("response") or "")
        body = response if final_rc == 0 else (f"## foreman：antigravity 本轮失败（rc={final_rc} {subtype}）\n\n{reason}\n"
                                                 + (f"\n---\n\n{response}\n" if response.strip() else ""))
        if req.get("last_path"):
            pathlib.Path(req["last_path"]).write_text(body, encoding="utf-8")
        if req.get("out_path") and body:
            try:
                write_out_file(pathlib.Path(req["out_path"]), body)
            except OSError as exc:
                if final_rc == 0:
                    final_rc, subtype, reason = 1, "out_copy_failed", f"无法写入 --out 目标 {req['out_path']}：{exc}"
        foreman_event(jsonl, {"type": "turn_summary", "rc": final_rc, "raw_rc": raw_rc, "subtype": subtype,
                              "terminal_reason": reason, "conversation_id": res.get("conversation_id") or None,
                              "usage": res.get("usage") or {}, "usage_basis": "session_cumulative",
                              "num_turns": res.get("num_turns"), "attempts": attempts, "retries": retries,
                              "engine_down_kind": down_kind or None, "ended_at": now_iso()})
        pathlib.Path(str(stem) + ".rc").write_text(str(final_rc), encoding="utf-8")
    return final_rc


def main() -> int:
    if len(sys.argv) in (3, 4) and sys.argv[1] in ("acp-preflight", "print-preflight", "acp-limit"):
        try:
            limit = int(sys.argv[3]) if len(sys.argv) == 4 else 1
            if sys.argv[1] == "acp-limit":
                print(reserve_slot(sys.argv[2], None, limit, True, snapshot=True)[1])
                return 0
            reserve = reserve_acp if sys.argv[1] == "acp-preflight" else reserve_slot
            reserve(sys.argv[2], None, limit)
            return 0
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"foreman: {exc}", file=sys.stderr)
            return 3
    if len(sys.argv) in (4, 5) and sys.argv[1] == "verify" and sys.argv[2:4] and sys.argv[3].isdigit():
        return verify_and_term(sys.argv[2], int(sys.argv[3]), send=sys.argv[4:] == ["TERM"])
    if len(sys.argv) != 3 or sys.argv[1] != "run":
        print("用法: antigravity.py run <request.json> | verify <request.json> <pid> [TERM]", file=sys.stderr)
        return 2
    return run_bridge(pathlib.Path(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
