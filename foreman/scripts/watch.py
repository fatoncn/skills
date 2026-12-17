"""只读轮次标记。等待者持有登记文件的锁，mtime 是心跳。"""
import argparse
from contextlib import nullcontext
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import sys
import time

from check_state import check_state, pid_alive
from codex_appserver import hold_round_alive, read_pid


def register(file, project, issues, targets=None, interval=3):
    fcntl.flock(file, fcntl.LOCK_EX)
    json.dump(dict(pid=os.getppid() if targets else os.getpid(), project=project,
                   issues=issues, targets=targets, ttl=max(90, interval + 60)), file)
    file.flush()


def covered(registry, project, repo, issue, kind, number):
    for path in registry.glob("*.json"):
        try:
            with path.open() as file:
                try:
                    fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    continue  # 无持锁者，即使 pid 已被复用也不认
                except BlockingIOError:
                    pass
                entry = json.load(file)
                if entry["pid"] <= 0 or not pid_alive(entry["pid"]):
                    continue
                if time.time() - path.stat().st_mtime > entry["ttl"]:
                    continue
                if entry["project"] not in (None, project):
                    continue
                if entry["issues"] and issue not in entry["issues"]:
                    continue
                if not entry["targets"] or f"{repo}|{issue}|{kind}|{number}" in entry["targets"]:
                    return True
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            continue
    return False


def read(path, default=""):
    try:
        return path.read_text().strip()
    except OSError:
        return default


def dispatching(directory):
    try:
        with (directory / ".runs.lock").open() as file:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except OSError:
        return True  # 锁被占用或暂时无法核实
    return False


def recheck_missing(stem):
    # 转引导会在派发锁内删除整轮文件。锁忙或无法确认时留到下一轮。
    lock = stem.parent / ".runs.lock"
    try:
        with (lock.open() if lock.exists() else nullcontext()) as file:
            if file:
                fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
            names = {name for name in os.listdir(stem.parent) if name.startswith(stem.name + ".")}
            if not names:
                return "WITHDRAWN"
            if names.intersection(stem.name + ext for ext in (".rc", ".cancelled", ".lost")):
                return None  # 判活后才发布终态，下次按完整标记读取
            return "MISSING"
    except OSError:
        return None


def state(stem, thread):
    if stem.with_suffix(".cancelled").exists():
        return "CANCELLED"
    if stem.with_suffix(".lost").exists():
        return "DEAD"
    rc = stem.with_suffix(".rc")
    if rc.exists():
        code = read(rc)
        if not code or check_state(stem) == "CHECKING" or (code == "130" and dispatching(stem.parent)):
            return None
        # release 先写 rc=130，再写 cancelled。交给下一次轮询确认。
        return "RELEASING" if code == "130" else "DONE"
    try:
        if stem.name.startswith("run-") and read(stem.with_suffix(".engine"), "codex") == "codex":
            alive = hold_round_alive(stem, thread)
            hold = stem.parent / ("hold-" + thread)
            if alive and not (hold / "queue" / (stem.name + ".request.json")).exists():
                active = json.loads(read(hold / "active.json", "{}")).get("run", "")
                if isinstance(active, str) and re.fullmatch(r"run-\d+", active):
                    alive = int(active[4:]) <= int(stem.name[4:])
        else:
            pid = read_pid(stem.with_suffix(".pid"))
            alive = pid and pid_alive(pid)
        if alive:
            return "WAITING" if stem.with_suffix(".questions.json").exists() else "RUNNING"
    except (OSError, ValueError):
        return None
    # 派发、释放持锁；driver 退出后 worker 也可能仍在复制报告。
    if rc.exists() or stem.with_suffix(".cancelled").exists():
        return None
    return "MISSING"


MARKER = re.compile(r"((?:run|review)-\d+)\.(started|pid|rc|cancelled|lost|check\.rc|check\.status|check\.pending|argv)$")


def discover(projects, project, issues, stamps, pending, started_ns):
    roots = [projects / project] if project else projects.glob("*")
    removed = set(stamps)
    for root in roots:
        for repo in (root / "issues").glob("*"):
            dirs = (repo / i for i in issues) if issues else repo.glob("*")
            for directory in dirs:
                try:
                    info = directory.stat()
                    identity = (info.st_dev, info.st_ino)
                    removed.discard(directory)
                    old_id, stamp, known = stamps.get(directory, (identity, None, set()))
                    if old_id != identity:
                        for stem in known:
                            pending.pop(stem, None)
                        known = set()
                    elif stamp == info.st_mtime_ns:
                        continue
                    names = os.listdir(directory)
                except FileNotFoundError:
                    if directory in stamps:
                        removed.add(directory)
                    continue
                except OSError:
                    removed.discard(directory)
                    continue
                stamps[directory] = identity, info.st_mtime_ns, known
                rounds = {}
                for name in names:
                    match = MARKER.fullmatch(name)
                    if match:
                        rounds.setdefault(match[1], set()).add(match[2])
                for name, markers in rounds.items():
                    stem = directory / name
                    if stem in known:
                        continue
                    known.add(stem)
                    terminal = markers & {"rc", "cancelled", "lost", "check.rc"}
                    if stamp is None and terminal:
                        try:
                            latest = max(stem.with_suffix("." + m).stat().st_mtime_ns for m in terminal)
                            if latest < started_ns:
                                if not markers & {"check.pending", "check.status"}:
                                    continue
                                if check_state(stem) != "CHECKING":
                                    # 检查可能在枚举前后异常结束，只发布 FAILED 并删除 pending。
                                    ends = [stem.with_suffix(".check.rc")]
                                    status = stem.with_suffix(".check.status")
                                    if re.match(r"^FAILED(:|$)", read(status)):
                                        ends.append(status)
                                    if not any(p.exists() and p.stat().st_mtime_ns >= started_ns for p in ends):
                                        continue
                        except OSError:
                            pass  # 标记正在交接，保留到状态复核
                    pending[stem] = None
    for directory in removed:
        # glob 可能吞掉父目录的权限错误，仅在确认消失后清理。
        try:
            directory.stat()
        except FileNotFoundError:
            for stem in stamps.pop(directory)[2]:
                pending.pop(stem, None)
        except OSError:
            pass


def watch(home, project, registry, args):
    parser = argparse.ArgumentParser(prog="foreman watch")
    parser.add_argument("--issue", default=None)
    parser.add_argument("--all-projects", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--timeout", type=int, default=1780)
    options = parser.parse_args(args)
    issues = [] if options.issue is None else options.issue.split(",")
    if options.timeout < 0 or any(not i or "/" in i or i in (".", "..") for i in issues):
        parser.error("请指定非负秒数和逗号分隔的票名")
    if options.all_projects:
        project = None
    deadline = time.monotonic() + options.timeout
    started_ns = time.time_ns()
    stamps, pending = {}, {}
    total = 0
    first = True
    registry.mkdir(parents=True, exist_ok=True)
    path = registry / f"watch-{os.getpid()}.json"
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda s, frame: sys.exit(128 + s))
    try:
        with path.open("w") as file:
            while True:
                discover(home / "projects", project, issues, stamps, pending, started_ns)
                events = []
                for stem in list(pending):
                    kind, number = stem.name.split("-")
                    thread = read(stem.with_suffix(".thread"), "implement" if kind == "run" else stem.name)
                    status = state(stem, thread)
                    if status == "MISSING":
                        status = "UNSEEN" if pending[stem] in (None, "RELEASING") else recheck_missing(stem)
                    if status in ("WITHDRAWN", "UNSEEN"):
                        # 撤销或从未观察到存活。允许同号重派，也能接住迟到的 rc。
                        del pending[stem]
                        stamps[stem.parent][2].discard(stem)
                        continue
                    if status in ("MISSING", "RELEASING"):
                        if pending[stem] != status:
                            pending[stem] = status
                            continue
                        status = "DEAD" if status == "MISSING" else "DONE"
                    if status == "WAITING":
                        try:
                            question = stem.with_suffix(".questions.json").stat().st_mtime_ns
                        except OSError:
                            continue
                        if pending[stem] == question:
                            continue
                        pending[stem] = question
                    elif status in ("RUNNING", None):
                        if status == "RUNNING" or pending[stem] == "MISSING":
                            pending[stem] = "RUNNING"  # 存活过，失联需连续确认
                        continue
                    else:
                        del pending[stem]
                    proj, _, repo, issue = stem.parent.parts[-4:]
                    arg = shlex.quote(issue)
                    report = number if kind == "run" else "review" + number
                    command = f"questions {arg}" if status == "WAITING" else f"report {arg} {report}"
                    rc = read(stem.with_suffix(".rc")) or "—"
                    events.append(f"{proj}/{repo} 票={issue} 线程={thread} {kind}#{number} {status} rc={rc} → foreman {command}")
                if first:
                    register(file, project, issues)
                    print(f"watch 项目={project or '全部'} 仓库=全部 票={options.issue or '全部'} 在跑={len(pending)}", flush=True)
                    first = False
                os.utime(path, None)
                for event in events:
                    print(event, flush=True)
                    total += 1
                    if options.once:
                        return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print(f"watch 到期 事件={total} 在跑={len(pending)}，请核对 foreman status 并重挂")
                    return
                time.sleep(min(3, remaining))
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    mode, root, project, *args = sys.argv[1:]
    registry = Path(root) / "listeners"
    if mode == "watch":
        watch(Path(root), project, registry, args)
    elif mode == "wait":
        repo, interval, *targets = args
        with os.fdopen(8, "w") as file:
            register(file, project, [t.split("|")[0] for t in targets], [repo + "|" + t for t in targets], int(interval))
    elif mode == "covered":
        sys.exit(0 if covered(registry, project, *args) else 1)
