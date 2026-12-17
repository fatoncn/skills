#!/usr/bin/env python3
"""Antigravity CLI（agy）ACP 桥。每轮一个进程，启动串行，运行并发，不自动重试。"""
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

SLOT_MAX = 3
PS_TIMEOUT = 2
PS_WINDOW = 30
LAUNCH_WAIT = 15  # 启动锁持有上限：等 session 事件的最长时间
LAUNCH_LOCK_CAP = 120  # 排队等启动锁的上限
AUTH_RX = re.compile(r"Authentication required|authentication (?:timed out|failed)|Please sign in|UNAUTHENTICATED", re.I)
# 额度用尽：只按文档 / issue 文本判，未实测（截至 1.5.22）。不看 AGY_ERROR 的 retryable：额度用尽时它也是 true（#1018）
QUOTA_RX = re.compile(r"RESOURCE_EXHAUSTED|Individual quota reached|credits balance is too low", re.I)
# Homebrew cask 的 agy 进程命令行含 /antigravity-cli/ 路径段；桌面版是 /Applications/Antigravity.app，不含。
PROCESS_PATTERN = "/antigravity-cli/"
SELFTEST = os.environ.get("FOREMAN_SELFTEST") == "1"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def write_json(path: pathlib.Path, value: object, *, readonly=False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            if readonly:
                os.fchmod(fh.fileno(), 0o400)  # 原子替换前封存，避免短暂恢复可写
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


def resolve_agy(req: dict) -> str:
    path = os.environ.get("FOREMAN_AGY_BIN") or req.get("agy_bin") or shutil.which("agy")
    return os.path.realpath(path) if path else ""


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


def reserve_slot(prefix, stack, limit, ref=None, snapshot=False, stop=None, expected=None):
    if not 1 <= limit <= SLOT_MAX:
        raise RuntimeError(f"antigravity 并发上限只能是 1-{SLOT_MAX}")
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
                        if not isinstance(entry, dict) or entry.get("transport") != "acp":
                            raise ValueError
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
                if free and not snapshot and (record.exists() or record.with_suffix(".checking").exists()):
                    pending.append((path, record))
                if not free:
                    free = path, record
        ceiling = min([limit] + [a["limit"] for a in active])
        if snapshot:
            return active, ceiling
        if len(active) >= ceiling:
            raise RuntimeError(f"antigravity ACP 并发已满（全机最多 {ceiling} 个）")
        if ref and any(a["sessionId"] == ref for a in active):
            raise RuntimeError("ACP sessionId 已在使用")
        path, record = free
        fd = os.open(path, os.O_RDWR)
        probe_stack.callback(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if expected is not None and active != expected:
            return None
        # 所有旧账本共享一次池锁内的采样预算，避免阻塞活桥发布和释放。
        check_until = time.monotonic() + 1
        for other, old in pending:
            with open(other, "r+") as probe:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                recheck_acp(old, active, stop, check_until)
        if recheck_acp(record, active, stop, check_until) or pending:
            return None  # 复查期间其他桥可能被强杀，重新核对活槽和外来进程
        if stack is None:  # shell 预检不占用启动中的名额
            return None, record, active, None
        probe_stack.pop_all()
        stack.callback(release_slot, prefix, fd)
        info = dict(bridge_pid=os.getpid(), agy_pid=None, transport="acp", limit=limit, sessionId=ref)
        write_slot(fd, **info)
        return fd, record, active, info


def write_slot(fd: int, **info: object) -> None:
    os.ftruncate(fd, 0)
    data = json.dumps(info).encode()
    if os.pwrite(fd, data, 0) != len(data):
        raise OSError("槽位登记未写完整")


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


def live_agy_processes(members=None, roots=(), stop=None, deadline=None) -> list[str]:
    """仅豁免父链可追到登记根或已核实 ACP 成员的进程。查询失败按未开跑处理。"""
    registered = {}
    pattern = os.environ.get("FOREMAN_AGY_PROCESS_PATTERN") if SELFTEST else None
    rx = re.compile(pattern or PROCESS_PATTERN)
    # 只认可执行文件路径（comm），不认整条命令行：别的进程只是在参数里提到这个路径不算 agy
    if members:
        rows, _, _ = acp_snapshot(deadline)  # 同一张快照校验代次、身份和父链，允许已托管给 PID 1 的成员
        for pid, old in members.items():
            cur = rows.get(pid)
            if cur and cur["start"] == old["start"] and cur["uid"] == old["uid"]:
                registered[int(pid)] = int(cur["ppid"])
        for a in roots:
            root = str(a["agy_pid"])
            if root in rows and int(root) not in registered:
                return ["ACP 根进程身份变化"]
            if root not in rows and str(a["bridge_pid"]) not in rows:
                return ["ACP 桥已退出"]
        entries = ((pid, r["ppid"], r["comm"]) for pid, r in rows.items())
    else:
        timeout = min(PS_TIMEOUT, deadline - time.monotonic()) if deadline is not None else PS_TIMEOUT
        if timeout <= 0 or (stop and stop.is_set()):
            raise TimeoutError("ps budget")
        out = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=timeout, check=True).stdout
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


def engine_failure(text: str) -> str:
    for kind, rx in (("auth", AUTH_RX), ("quota", QUOTA_RX)):
        if rx.search(text):
            return kind
    return ""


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


def acp_processes(timeout=PS_TIMEOUT):
    """只读可执行名，不取 argv。固定区域与时区，让跨轮 lstart 可比较。"""
    out = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,pgid=,uid=,stat=,lstart=,comm="],
                         env=dict(os.environ, LC_ALL="C", TZ="UTC"), capture_output=True, text=True,
                         errors="replace", timeout=timeout, check=True).stdout
    rows = {}
    for line in out.splitlines():
        pid, parent, group, uid, state, *rest = line.split(None, 10)
        if state.startswith("Z"):
            continue
        if len(rest) != 6 or not all(v.isdecimal() for v in (pid, parent, group, uid)):
            raise ValueError("incomplete process row")
        rows[pid] = dict(ppid=parent, pgid=group, uid=uid, stat=state, start=" ".join(rest[:5]), comm=rest[5])
    if str(os.getpid()) not in rows:
        raise ValueError("incomplete process table")
    return rows


def acp_snapshot(deadline=None, members=None):
    timeout = PS_TIMEOUT if deadline is None else min(PS_TIMEOUT, deadline - time.monotonic())
    if timeout <= 0:
        raise TimeoutError("ps budget")
    # stat 只用于诊断，不参与身份比较或触发账本写入。
    rows = {pid: row.copy() for pid, row in acp_processes(timeout=timeout).items()}
    states = {pid: row.pop("stat", None) for pid, row in rows.items()}
    # 退出行只保留可核实的父链入口，不计入存活、同组检查或信号集合。
    exiting = set()
    for pid in (p for p, state in states.items() if state and "E" in state):
        row = rows.pop(pid)
        if members and pid in members and all(row[k] == members[pid][k] for k in ("start", "uid")):
            exiting.add(pid)
    return rows, states, exiting


def validate_generation(pid, row):
    if not all(re.fullmatch(r"[1-9][0-9]*", v) for v in (pid, row["pgid"])):
        raise ValueError
    start = datetime.strptime(row["start"], "%a %b %d %H:%M:%S %Y")
    if row["start"] != f"{start:%a %b} {start.day} {start:%H:%M:%S %Y}":
        raise ValueError


def descendants(rows, parents, excluded=()):
    live = set(parents)
    while new := {p for p, row in rows.items() if row["ppid"] in live and p not in excluded} - live:
        live.update(new)
    return {pid: rows[pid] for pid in live - parents}


def registered_group_processes(rows, pgids):
    return {pid: row["pgid"] for pid, row in rows.items() if row["pgid"] in pgids}


class ACPFamily:
    lost, emit, slow, phase = None, None, 0, "initial"

    def trace(self, event, **detail):
        if SELFTEST and self.emit and os.getenv("FOREMAN_TEST_ACP_TRACE"):
            self.emit("test_timing", event=event, at=time.monotonic(), **detail)

    def lose(self, path, **detail):
        self.unverified = True
        if self.lost is None:
            self.lost = dict(at=now_iso(), phase=self.phase, path=path, ps_ms=round(self.elapsed * 1000, 2), **detail)
            if self.emit:
                with suppress(OSError): self.emit("tracking_lost", **self.lost)

    def __init__(self, path, root, members, publish=None):
        self.publish = publish
        self.published = False
        self.conflicts = set()
        self.readonly = False
        self.deadline = self.failed_since = None
        self.ps_failures = 0
        self.signalled = False
        self.pgids = set()  # 成员换组或 PID 复用不能抹掉已登记的组
        self.group_only = set()
        self.path, self.root, self.members = path, root, members
        self.unverified, self.bridge_pid = False, os.getpid()

    def validate(self, bridge):
        if type(bridge) is not int or bridge <= 1 or not isinstance(self.members, dict):
            raise ValueError
        self.bridge_pid = bridge
        root = self.members[self.root]
        if root["ppid"] != str(bridge):
            raise ValueError
        for pid, row in self.members.items():
            if not re.fullmatch(r"[1-9][0-9]*", row["ppid"]) or pid == "1":
                raise ValueError
            if not re.fullmatch(r"0|[1-9][0-9]*", row["uid"]) or not isinstance(row["comm"], str) or not row["comm"].strip():
                raise ValueError
            validate_generation(pid, row)

    def save(self, state):
        try:
            write_json(self.path, dict(state="unverified" if self.unverified else state, bridge_pid=self.bridge_pid, root=self.root,
                                       members=self.members, pgids=sorted(self.pgids), lost=self.lost),
                       readonly=self.readonly)
        except OSError:
            if self.path.suffix != ".checking":
                try:
                    self.path = self.path.rename(self.path.with_suffix(".checking"))
                except OSError:
                    self.readonly = True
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
            rows, states, exiting = acp_snapshot(self.deadline, self.members)
        except (subprocess.SubprocessError, OSError, ValueError):
            self.ps_failures += 1
            now = time.monotonic()
            if self.failed_since is None:
                self.failed_since = now
            if now - self.failed_since < PS_WINDOW:
                return None  # 未知，保留上一帧，下一拍再核实
            raise
        else:
            self.failed_since = None
        finally:
            self.elapsed = time.monotonic() - started
            self.slow += self.elapsed > .5
            self.trace("ps", ms=round(self.elapsed * 1000, 2), failed=self.failed_since is not None)
        before, was_lost = self.members.copy(), self.unverified
        if not before:
            root = rows[self.root]
            if root["ppid"] != str(os.getpid()) or root["pgid"] != self.root:
                raise ValueError("unverified root")
            self.members[self.root] = root
        live, conflicts = set(), set()
        for pid in self.members.keys() & rows.keys():
            old, cur = self.members[pid], rows[pid]
            if old["start"] != cur["start"]:
                if state == "residual":
                    conflicts.add(pid)  # 复查时不认领复用的 PID，也不据此放行
                continue  # 新代次只能从当前祖先链重新认领
            if old["uid"] != cur["uid"] or (pid, cur["start"]) in self.conflicts:
                self.conflicts.add((pid, cur["start"]))  # 本代次失核后不再发信号
                self.lose("conflict", pid=pid, old=old, new=dict(cur, stat=states[pid]))
                conflicts.add(pid)
                continue
            live.add(pid)
            # ppid 保留认领时的父链，托管后仍能校验根与桥。
            self.members[pid] = cur if cur["ppid"] == old["ppid"] else dict(cur, ppid=old["ppid"], current_ppid=cur["ppid"])
        new = descendants(rows, live, conflicts)
        self.members.update(new)
        live.update(new)
        # 退出父链的新后代先登记，下一帧独立核实后才可发信号。
        exiting = {p for p in exiting if (p, self.members[p]["start"]) not in self.conflicts}
        pending = descendants(rows, exiting, live | conflicts) if exiting else {}
        self.members.update(pending)
        self.pgids.update(row["pgid"] for row in before.values())
        self.pgids.update(row["pgid"] for row in self.members.values())
        if self.lost and self.lost["path"] == "conflict":
            self.pgids.add(self.lost["new"]["pgid"])
        if self.members != before or self.unverified != was_lost:
            self.save(state)
        if sig:
            for pid in live:  # 仅发给刚核过的成员，不对可能混入其他进程的组广播
                if self.deadline is not None and time.monotonic() >= self.deadline:
                    break
                try:
                    os.kill(int(pid), sig)
                    self.signalled = True
                except (ProcessLookupError, PermissionError):
                    pass  # 继续复查，仍存活则升级或记残留
        if self.publish and self.members != before:
            self.source = "publish"
            self.publish()
        grouped = registered_group_processes(rows, self.pgids)
        self.group_only = grouped.keys() - live - conflicts - pending.keys()
        if state == "residual":
            return {"已核实存活": live, "代次冲突（已复用）": conflicts, "等待确认退出": pending,
                    "仅同组": self.group_only}
        return live or set(pending) or bool(conflicts or grouped)


def acp_outsiders(active, stop=None, deadline=None):
    roots = [a for a in active if a.get("members")]
    return live_agy_processes(members={p: r for a in roots for p, r in a["members"].items()}, roots=roots, stop=stop, deadline=deadline)


def recheck_unverified(record, checking, book, deadline):
    members, lost = book["members"], book.get("lost")
    # 同一 PID 可能记录过不同代次或进程组，不能用新快照覆盖旧身份。
    recorded = list(members.items())  # validate 已确认包含 root
    if lost is not None:
        if lost["path"] == "conflict":
            recorded.extend((lost["pid"], lost[key]) for key in ("old", "new"))
        elif lost["path"] not in ("exception", "publish") or "pid" in lost:
            raise ValueError
        for pid, row in recorded[len(members):]:
            validate_generation(pid, row)

    rows, _, exiting = acp_snapshot(deadline, members)
    live = {pid for pid, row in recorded if pid in rows and rows[pid]["start"] == row["start"]}
    verified = {p for p in live & members.keys() if all(rows[p][k] == members[p][k] for k in ("start", "uid"))}
    if lost and lost["path"] == "conflict":
        pid, old, current = lost["pid"], lost["old"], lost["new"]
        if not all(re.fullmatch(r"0|[1-9][0-9]*", row["uid"]) for row in (old, current)):
            raise ValueError
        # 旧账本也会把同 UID 的托管、更名或换组记为冲突。
        if old["uid"] != current["uid"] and members.get(pid, {}).get("start") == old["start"]:
            exiting.discard(pid)
            verified.discard(pid)
    new = descendants(rows, verified | exiting, live - verified)
    pgids = set(book.get("pgids", ())) | {row["pgid"] for _, row in recorded}
    observed = {rows[p]["pgid"] for p in verified | new.keys()}
    if new:
        if new.keys() & members.keys():
            raise ValueError  # 不覆盖已复用 PID 的旧代次和进程组
        members.update(new)
        live.update(new)
    if new or observed - pgids:
        pgids.update(observed)
        book["pgids"] = sorted(pgids)
        write_json(checking, book)
    grouped = registered_group_processes(rows, pgids)
    groups = set(grouped.values())
    others = grouped.keys() - live
    if live or groups:
        checking.rename(record)
        raise RuntimeError(f"ACP 清理未核清，存活成员 {len(live)} 个 PID {', '.join(sorted(live)) or '无'}，"
                           f"存活进程组 {', '.join(sorted(groups)) or '无'}，"
                           f"仅同组 PID {', '.join(sorted(others)) or '无'}，请人工核对 {record}")

    archive = record.parent / "acp-cleanup-archive"
    archive.mkdir(mode=0o700, exist_ok=True)
    folder = tempfile.mkdtemp(dir=archive, prefix=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M-"))
    target = checking.rename(pathlib.Path(folder) / record.name)
    print(json.dumps(dict(state="auto_archived", ledger=str(record), member_count=len(members),
                          archive=str(target)), ensure_ascii=False), file=sys.stderr)
    return True


def recheck_acp(record, active, stop=None, deadline=None):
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
                if acp_outsiders(active, stop, deadline):
                    checking.rename(record)
                    raise RuntimeError(f"外来 agy，ACP 清理未核清 {record}")
                checking.unlink()
                return True
            family = ACPFamily(record, old["root"], old["members"])
            family.validate(old["bridge_pid"])
            pgids = old.get("pgids", [])
            if not isinstance(pgids, list) or any(not re.fullmatch(r"[1-9][0-9]*", g) for g in pgids):
                raise ValueError
            family.pgids.update(pgids)
            if old["state"] == "unverified":
                record.rename(checking)
                return recheck_unverified(record, checking, old, deadline)
            if old["state"] not in ("tracking", "residual") or old.get("lost") is not None:
                raise ValueError
            family.path = record.rename(checking)  # 先持久封住旧快照，写入失败或桥退出都不能自动放行
            family.deadline = deadline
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
        active, ceiling = reserve_slot(prefix, None, limit, snapshot=True, stop=stop)
        if req is not None:
            req["effective_concurrency"] = ceiling
        if time.monotonic() >= deadline or (stop and stop.is_set()):
            raise RuntimeError("launch_lock_timeout")
        if stack is not None and any(not a["sessionId"] or not a["agy_pid"] for a in active):
            time.sleep(.1)
            continue
        # 首次发布前让持启动锁的桥判外来。ps 期间持有者变化则重新过槽锁和清理门禁。
        defer = any(not a.get("members") for a in active)
        others = not defer and acp_outsiders(active, stop, deadline)
        result = reserve_slot(prefix, None if others else stack, limit, ref, stop=stop, expected=active)
        if result is None:
            continue
        if others:
            raise RuntimeError("外来 agy，请先关闭再派")
        return result


async def reap_acp(client, family, proc, reader, stop):
    from antigravity_acp import ProtocolError
    scale = float(os.getenv("FOREMAN_TEST_ACP_SCALE", "1")) if SELFTEST else 1
    start = stop.when if stop.when is not None else time.monotonic()
    family.trace("reap_start")

    async def pause(interval):
        await asyncio.sleep(max(0, min(interval, family.deadline - time.monotonic())))

    if client.abort_answer or any(method == "session/prompt" for method, _ in client.pending.values()):
        client.cancelling = True
        try:
            family.deadline = start + 4 * scale
            family.trace("cancel")
            async with asyncio.timeout_at(family.deadline):
                await client.write(method="session/cancel", params=dict(sessionId=client.sid))
                if client.abort_answer:
                    await client.send_answer(*client.abort_answer)
                while client.pending:
                    await client.drain_received()
                    if client.pending:
                        if time.monotonic() >= family.deadline:
                            raise TimeoutError
                        family.sample()
                        await pause(.05)
                client.terminal = True
        except (OSError, ProtocolError) as exc:
            client.emit("cancel_error", reason=type(exc).__name__)
        until = min(start + 7 * scale, time.monotonic() + 3 * scale)
        family.deadline = until
        family.trace("drain")
        while not reader.done() and time.monotonic() < until:
            try:
                async with asyncio.timeout_at(until):
                    await client.drain_received()
            except (OSError, ProtocolError) as exc:
                client.emit("cancel_error", reason=type(exc).__name__)
            if time.monotonic() < until:
                family.sample()
                await pause(.05)
    proc.stdin.close()
    closed = min(start + 7 * scale, time.monotonic())
    last_live = None
    for sig, seconds in ((None, 3), (signal.SIGTERM, 13), (signal.SIGKILL, 15)):
        family.deadline = closed + seconds * scale
        family.trace(sig.name if sig else "closed")
        if sig:
            client.emit("reap", signal=sig.name)
        while time.monotonic() < family.deadline:
            live = family.sample(sig)
            sent_kill = sig == signal.SIGKILL and live is not None
            if live is not None:
                last_live = live  # 无信息不能抹掉已确认的残留，也不能用旧帧清账
                sig = None
            if live is False and proc.returncode is not None and reader.done():
                if family.unverified and (not family.published or family.lost["phase"] == "reap"
                                          or family.readonly or family.path.suffix == ".checking"):
                    family.save("unverified")
                else:
                    family.path.unlink()
                return family.signalled
            await pause(.01 if sent_kill else .08)
    family.save("residual" if last_live else "unverified")
    if family.group_only:
        client.emit("group_only", pids=sorted(family.group_only))
    return family.signalled


async def run_acp(req, stem, jsonl, stderr_path, stack, stop):
    from antigravity_acp import ACPClient, ProtocolError, open_acp, require, scan
    log = stack.enter_context(jsonl.open("w", encoding="utf-8", buffering=1))

    def publish():
        with pool_lock(req["slot_prefix"]):
            write_slot(slot, **info, members=family.members)

    def record_event(event):
        print(json.dumps(event, ensure_ascii=False), file=log)
        if event.get("acp") == "session":
            require(not family.unverified, "tracking_interrupted")
            require(all(a["sessionId"] != client.sid for a in active), "sessionId 已在使用")
            info["sessionId"] = client.sid
            publish()
            family.published = True
            lock.close()
        if (event.get("acp") == "tool" and event.get("status") in ("pending", "in_progress")
                and not stop.is_set() and family.phase != "reap"):
            previous, family.phase = family.phase, "tool"
            family.sample()
            family.phase = previous

    def check_startup():
        nonlocal down
        down = engine_failure(stderr_path.read_text(errors="replace"))
        require(not down, down)

    client = ACPClient(None, None, record_event, stem)
    client.check_startup = check_startup
    ref = req.get("conversation_id") or None
    client.stopped = stop.is_set
    client.phase = "preflight"
    proc = job = family = failure = down = None
    forced = False
    late_failure = None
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
            req["effective_concurrency"] = reserve_slot(req["slot_prefix"], None, int(req.get("concurrency", 1)), snapshot=True, stop=stop)[1]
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
        family.trace("start")
        while not stop.is_set():
            family.sample()
            require(family.published or not family.unverified, "tracking_interrupted")
            if stop.is_set():
                break
            if not family.members:  # 首帧未知，核实根身份后才能发布会话
                await asyncio.sleep(.1)
                continue
            if job is None:
                family.phase = "loop"
                asyncio.get_running_loop().call_later(LAUNCH_WAIT, lock.close)
                job = asyncio.create_task(client.exchange(req, prompt, ref))
            if client.first_prompt is None and not down:
                check_startup()
            if job.done():
                await job
                break
            await asyncio.wait([job], timeout=.1)
    except Exception as exc:
        failure = str(exc) if isinstance(exc, (ProtocolError, RuntimeError)) else type(exc).__name__
        if proc is None:
            stem.with_suffix(".acp-unstarted").touch()
        if not client.events:
            client.begin(req, ref)
        client.emit("protocol_error", phase=client.phase, reason=failure)
    finally:
        preserve = family and family.published and family.unverified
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
                family.trace("reap_done")
            except Exception as exc:
                proc.stdin.close()
                if family.path.exists():
                    with suppress(OSError):  # 结算时再试一次写入或封存
                        family.save("unverified")
                if not preserve:
                    failure = failure or type(exc).__name__
                client.emit("cleanup_error", reason=type(exc).__name__)
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            reaping.unlink(missing_ok=True)
            # 核清和硬截止都消费已收到的帧。迟到的协议错误属于执行结果。
            try:
                await client.drain_received()
            except Exception as exc:
                late_failure = str(exc) if isinstance(exc, ProtocolError) else type(exc).__name__
                client.emit("protocol_error", phase=client.phase, reason=late_failure)
    meta = scan(client.events)["antigravity_meta"]
    decision = meta["decision"]
    rc, reason = decision["rc"], decision["reason"]
    ready = client.first_prompt is not None
    down = down or engine_failure(client.rpc_message)
    if failure:
        rc, reason = (1 if ready or client.early_text else 3), failure
    if forced and not preserve:
        rc, reason = 1, "forced_cleanup"
    if down:
        rc, reason = 4, down
    if stop.is_set():
        rc, reason = 143, "interrupted"
    cleanup = bool(family and family.path.exists())
    if cleanup and rc != 143 and not preserve:
        rc, reason = 1, "cleanup_unverified"
    stage = "cleanup" if (forced or cleanup) and not preserve else "protocol"
    if late_failure and not (failure or down or stop.is_set()):
        rc, reason, stage = (1 if ready or client.early_text else 3), late_failure, "protocol"
    mid = decision.get("messageId")
    body = meta["messages"].get(mid, {}).get("text", "")
    note = ""
    if cleanup:
        action = "下次派发前会自动复查" if preserve and not family.readonly and family.path == record else "请人工核对"
        note = f"提示：ACP 清理未核清，账本 {family.path}，{action}。\n\n"
        body = note + body

    rewrite_failed = []
    def deliver(rewrite=False):
        text = f"## foreman：ACP 本轮失败（rc={rc} {reason}）\n\n" + body if rc else body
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
    if family and (family.slow or family.ps_failures):
        with suppress(OSError): client.emit("slow_ps", count=family.slow, failures=family.ps_failures)
    client.log(_foreman=dict(type="turn_summary", rc=rc, reason=reason, phase=client.phase, prompt_ready=ready,
                             failure_phase=stage if rc else None, rewrite_failed_targets=rewrite_failed,
                             pending=list(client.pending), unknown=dict(client.unknown), raw_rc=proc.returncode if proc else None,
                             usage_basis="per_prompt", messageId=mid, cleanup_unverified=cleanup, cleanup_note=note, ended_at=now_iso()))
    write_out_file(pathlib.Path(str(stem) + ".rc"), str(rc))
    return rc


def run_bridge(request_path: pathlib.Path) -> int:
    req = json.loads(request_path.read_text(encoding="utf-8"))
    if req.get("transport") != "acp":
        print("foreman: 仅支持 ACP 请求", file=sys.stderr)
        return 3
    stem = pathlib.Path(str(request_path)[:-len(".request.json")])
    jsonl = pathlib.Path(req["jsonl_path"])
    stderr_path = pathlib.Path(req.get("stderr_path") or str(stem) + ".stderr")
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


def main() -> int:
    if len(sys.argv) in (3, 4) and sys.argv[1] in ("acp-preflight", "acp-limit"):
        try:
            limit = int(sys.argv[3]) if len(sys.argv) == 4 else 1
            if sys.argv[1] == "acp-limit":
                print(reserve_slot(sys.argv[2], None, limit, snapshot=True)[1])
                return 0
            reserve_acp(sys.argv[2], None, limit)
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
