"""指定票的 status：从本用户的 Python 执行体反查候选目录，避免遍历历史票。"""
import os
from pathlib import Path
import re
import subprocess
import sys

from codex_appserver import hold_round_alive, process_argv, read_pid


def candidates(projects):
    processes = subprocess.check_output(["ps", "-xww", "-o", "pid=,comm="], text=True)
    for line in processes.splitlines():
        fields = line.split(None, 1)
        if len(fields) != 2 or "python" not in fields[1].lower():
            continue
        try:
            args = process_argv(int(fields[0]))
        except OSError:
            continue
        if len(args) != 4:
            continue
        script, mode = Path(args[1]).name, args[2]
        if (script, mode) == ("codex_appserver.py", "serve"):
            directory = Path(args[3]).parent
        elif mode == "run" and script in ("codex_appserver.py", "claude_code.py", "antigravity.py"):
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
        for marker in directory.glob("*.pid"):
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
                os.kill(pid, 0)
                pools[name].add(pid)
            except (OSError, ValueError):
                continue
    return [len(pool) for pool in pools.values()]


if __name__ == "__main__":
    print(*counts(Path(sys.argv[1]), map(Path, sys.argv[2:])))
