"""只读轮次标记。等待者持有登记文件的锁，mtime 是心跳。"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import sys
import time

from check_state import check_state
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
                os.kill(entry["pid"], 0)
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
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False


def state(stem, thread):
    if stem.with_suffix(".cancelled").exists():
        return "CANCELLED"
    if stem.with_suffix(".lost").exists():
        return "DEAD"
    rc = stem.with_suffix(".rc")
    if rc.exists():
        return None if not read(rc) or check_state(stem) == "CHECKING" else "DONE"
    try:
        pid = read_pid(stem.with_suffix(".pid"))
        if pid:
            os.kill(pid, 0)
            if stem.name.startswith("run-") and read(stem.with_suffix(".engine"), "codex") == "codex":
                if not hold_round_alive(stem, thread):
                    return None if rc.exists() else "DEAD"
                hold = stem.parent / ("hold-" + thread)
                if not (hold / "queue" / (stem.name + ".request.json")).exists():
                    active = json.loads(read(hold / "active.json", "{}")).get("run", "")
                    if isinstance(active, str) and re.fullmatch(r"run-\d+", active) and int(active[4:]) > int(stem.name[4:]):
                        return None if rc.exists() else "DEAD"
            return "WAITING" if stem.with_suffix(".questions.json").exists() else None
    except json.JSONDecodeError:
        return None
    except (OSError, ValueError):
        pass
    # 派发写 started、pid 和取消标记期间持 runs 锁。收尾也可能刚写 rc 并删 pid。
    if dispatching(stem.parent) or rc.exists() or stem.with_suffix(".cancelled").exists():
        return None
    return "DEAD"


MARKER = re.compile(r"((?:run|review)-\d+)\.(started|pid|rc|cancelled|lost|check\.pending|argv)$")


def discover(projects, project, issues, stamps, known, pending, initial_scan):
    roots = [projects / project] if project else projects.glob("*")
    for root in roots:
        for repo in (root / "issues").glob("*"):
            dirs = (repo / i for i in issues) if issues else repo.glob("*")
            for directory in dirs:
                try:
                    stamp = directory.stat().st_mtime_ns
                    if stamps.get(directory) == stamp:
                        continue
                    names = os.listdir(directory)
                except OSError:
                    continue
                stamps[directory] = stamp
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
                    # 跳过历史终态；已写 rc 但 check 未结束的轮次仍须跟踪。
                    if initial_scan and markers & {"rc", "cancelled", "lost"} and "check.pending" not in markers:
                        continue
                    pending[stem] = None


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
    stamps, known, pending = {}, set(), {}
    total = 0
    first = True
    registry.mkdir(parents=True, exist_ok=True)
    path = registry / f"watch-{os.getpid()}.json"
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda s, frame: sys.exit(128 + s))
    try:
        with path.open("w") as file:
            while True:
                discover(home / "projects", project, issues, stamps, known, pending, first)
                events = []
                for stem in list(pending):
                    kind, number = stem.name.split("-")
                    thread = read(stem.with_suffix(".thread"), "implement" if kind == "run" else stem.name)
                    status = state(stem, thread)
                    if status == "WAITING":
                        try:
                            question = stem.with_suffix(".questions.json").stat().st_mtime_ns
                        except OSError:
                            continue
                        if pending[stem] == question:
                            continue
                        pending[stem] = question
                    elif status:
                        del pending[stem]
                        if first:
                            continue
                    else:
                        pending[stem] = None
                        continue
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
