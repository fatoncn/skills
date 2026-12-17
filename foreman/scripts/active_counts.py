"""指定票的 status：从本用户的执行体和交接中的 worker 反查候选目录，避免遍历历史票。"""
import os
from pathlib import Path
import re
import subprocess
import sys

from check_state import pid_alive
from codex_appserver import hold_round_alive, process_argv, read_pid


def candidates(projects):
    processes = subprocess.check_output(["ps", "-xww", "-o", "pid=,comm="], text=True)
    for line in processes.splitlines():
        fields = line.split(None, 1)
        if len(fields) != 2:
            continue
        comm = Path(fields[1]).name.lower()
        if "python" not in comm and comm != "bash":
            continue
        pid = int(fields[0])
        try:
            args = process_argv(pid, lengths=(4, 7, 10))
        except ProcessLookupError:
            continue
        except OSError:
            if not pid_alive(pid):
                continue
            # 枚举后才退出的进程仍可能通过 kill -0。只在 argv 不可读时复查该 PID。
            probe = subprocess.run(["ps", "-p", str(pid), "-o", "stat="],
                                   capture_output=True, text=True, timeout=1)
            state = probe.stdout.strip()
            if probe.returncode == 0 and (state.startswith(("Z", "X")) or "E" in state):
                continue
            if pid_alive(pid):
                raise  # 仍存活且归属不明，不能把任一池的下界当成确定计数
            continue
        # --detach 先经 python setsid 包装，再 exec bash，最后发布 driver PID。
        if len(args) == 10 and args[1] == "-c":
            args = args[3:]
        if len(args) == 7 and Path(args[1]).name == "foreman.sh" and args[2] == "__exec":
            directory = Path(args[4])
        elif len(args) == 4 and (Path(args[1]).name, args[2]) in {
            ("codex_appserver.py", "serve"), ("codex_appserver.py", "run"),
            ("claude_code.py", "run"), ("antigravity.py", "run"),
        }:
            directory = Path(args[3]).parent
        else:
            continue
        if directory.parent.parent.name == "issues" and directory.parent.parent.parent.parent == projects:
            yield directory


def counts(projects, selected):
    pools = {"codex": set(), "claude": set(), "antigravity": set()}
    directories = set(selected)
    try:
        directories.update(candidates(projects))
    except (OSError, subprocess.SubprocessError):
        return ("?", "?", "?")
    for directory in directories:
        try:
            with os.scandir(directory) as entries:
                names = {entry.name for entry in entries}
        except FileNotFoundError:
            continue
        except OSError:
            return ("?", "?", "?")
        if "meta.json" not in names:
            continue
        for marker in (directory / name for name in names if name.endswith(".pid")):
            if not re.fullmatch(r"(run|review)-[0-9]+", marker.stem) or marker.with_suffix(".rc").exists():
                continue
            try:
                pid = read_pid(marker)
                if not pid:
                    continue
                engine = marker.with_suffix(".engine")
                name = engine.read_text().strip() if engine.exists() else "codex"
                if name not in pools:
                    continue
                if name == "codex" and marker.stem.startswith("run-"):
                    thread = marker.with_suffix(".thread")
                    if not hold_round_alive(marker.with_suffix(""), thread.read_text() if thread.exists() else "implement"):
                        continue
                else:
                    # 与派发预检的 kill -0 一致；watch 另按保留跟踪处理。
                    try:
                        os.kill(pid, 0)
                    except (PermissionError, ProcessLookupError):
                        continue
                pools[name].add(pid)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                return ("?", "?", "?")
    return [len(pool) for pool in pools.values()]


if __name__ == "__main__":
    print(*counts(Path(sys.argv[1]), map(Path, sys.argv[2:])))
