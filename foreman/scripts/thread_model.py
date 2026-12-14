"""Immutable model binding per issue/thread. No dependency on meta.json."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time


def binding_path(directory, thread):
    key = hashlib.sha256(thread.encode()).hexdigest()
    return Path(directory) / f"thread-model-{key}.json"


def validate(data, thread):
    if not isinstance(data, dict) or data["thread"] != thread:
        raise ValueError
    if data["engine"] not in ("codex", "pi", "claude", "antigravity"):
        raise ValueError
    model, consent = data["model"], data["consent"]
    if not isinstance(model, str) or not model.strip() or any(c in model for c in "\0\r\n"):
        raise ValueError
    if consent is not None and (not isinstance(consent, str) or not consent.strip() or "\0" in consent):
        raise ValueError
    for field in ("run", "created_at"):
        if type(data[field]) is not int or data[field] < 1:
            raise ValueError
    model.encode()
    if consent:
        consent.encode()


def read_binding(directory, thread):
    """Return a validated dict, None if absent, or raise ValueError with the path."""
    path = binding_path(directory, thread)
    try:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(mode):
            raise ValueError
        data = json.loads(path.read_text(encoding="utf-8"))
        validate(data, thread)
        return data
    except (OSError, ValueError, KeyError, RecursionError) as exc:
        raise ValueError(f"线程模型绑定文件损坏或无法读取：{path}") from exc


def create_binding(directory, thread, engine, model, consent, run):
    path = binding_path(directory, thread)
    data = dict(thread=thread, engine=engine, model=model, consent=consent or None,
                run=int(run), created_at=int(time.time()))
    validate(data, thread)
    # mkstemp uses O_CREAT|O_EXCL. Only publish the fully written inode.
    fd, tmp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(data, output, ensure_ascii=False)
            output.flush()
            os.fsync(output)
        try:
            os.link(tmp, path)
        except FileExistsError:
            return False
        return True
    finally:
        os.unlink(tmp)


def has_runs(directory, thread):
    marker = re.compile(r"run-(\d+)\.(?:argv|jsonl|rc|cancelled|started)")
    numbers = {m[1] for p in directory.iterdir() if (m := marker.fullmatch(p.name)) and p.is_file()}
    for n in numbers:
        try:
            name = (directory / f"run-{n}.thread").read_text().strip()
        except FileNotFoundError:
            name = "implement"
        if name == thread:
            return True
    return False


def emit(text):
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))


def main():
    action, directory, thread, *args = sys.argv[1:]
    directory = Path(directory)
    if action == "create" and create_binding(directory, thread, *args):
        return
    data = read_binding(directory, thread)
    if action == "report":
        if data and data["consent"] and str(data["run"]) != args[0]:
            emit(f"线程绑定，经同意：{data['consent']}（run-{data['run']}）")
    elif data:
        # Fixed header, then verbatim consent. Sentinel protects trailing newlines in Bash.
        emit(f"{data['engine']}\n{data['model']}\n{data['run']}\n{data['consent'] or ''}.")
    elif action == "create":
        raise ValueError
    else:
        emit("legacy" if has_runs(directory, thread) else "new")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(str(exc) or "无法建立线程模型绑定")
