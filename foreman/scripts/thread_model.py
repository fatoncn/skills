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


def thread_runs(directory, thread, *, requests=False):
    suffix = r"request\.json" if requests else "argv|jsonl|rc|cancelled|started"
    marker = re.compile(rf"run-(\d+)\.(?:{suffix})")
    numbers = {m[1] for p in directory.iterdir() if (m := marker.fullmatch(p.name)) and p.is_file()}
    for n in sorted(numbers, key=int, reverse=True):
        try:
            name = (directory / f"run-{n}.thread").read_text().strip()
        except FileNotFoundError:
            name = "implement"
        if name == thread:
            yield directory / f"run-{n}"


def has_runs(directory, thread):
    return any(thread_runs(directory, thread))


def cancelled_before_start(directory, thread, runs):
    """仅允许派发中断或有证据确认 ACP 未启动的历史轮次。"""
    for name in runs:
        if not re.fullmatch(r"run-\d+", name):
            return False
        stem = directory / name
        if stem.with_suffix(".acp-unstarted").is_file():
            try:
                req = json.loads(stem.with_suffix(".request.json").read_text())
                if (req["transport"] != "acp" or req["thread"] != thread or stem.with_suffix(".thread").read_text().strip() != thread
                        or stem.with_suffix(".rc").read_text().strip() not in ("3", "143")):
                    return False
                with stem.with_suffix(".jsonl").open(encoding="utf-8", newline="\n") as stream:
                    events = stream.readlines()
                if not events or any(json.loads(line).get("acp") in ("session", "prompt") for line in events):
                    return False
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                return False
            continue
        if not stem.with_suffix(".cancelled").is_file():
            return False
        if any(stem.with_suffix(ext).exists() for ext in (".started", ".pid", ".argv", ".jsonl", ".request.json")):
            return False
        if stem.with_suffix(".thread").read_text().strip() != thread:
            return False
    return bool(runs)


def check_transport(directory, thread, binding, transport, recorded_role, ref, runs):
    # 分号后可能在写请求前中断，只认最近一份实际请求。
    stem = next(thread_runs(directory, thread, requests=True), None)
    if transport == "acp" and not binding and (recorded_role or stem or has_runs(directory, thread)):
        raise ValueError(f"线程 '{thread}' 未绑定模型，使用 ACP 请另起一条线程")
    if recorded_role and not stem and (binding or transport == "acp"):
        # 登记角色后、追加 runs 前也可能中断，两边出现的轮次都必须能确认未开跑。
        previous = {p.name for p in thread_runs(directory, thread)}
        previous.update(runs.split(",") if runs else [])
        if binding and not ref and cancelled_before_start(directory, thread, previous):
            return
        raise ValueError(f"线程 '{thread}' 缺少请求记录，无法确认 transport，请另起一条线程")
    if stem:
        path = stem.with_suffix(".request.json")
        try:
            request = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(request, dict):
                raise ValueError
        except (OSError, ValueError, RecursionError):
            raise ValueError(f"线程 '{thread}' 请求文件损坏或无法读取：{path}") from None
        if request.get("thread", thread) != thread:
            raise ValueError(f"线程 '{thread}' 请求与线程不符：{path}")
        if request.get("transport", "print") != transport:
            raise ValueError(f"线程 '{thread}' 不能切换 transport，请 --thread <别的名字> 另起一条")


def emit(text):
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))


def main():
    action, directory, thread, *args = sys.argv[1:]
    directory = Path(directory)
    if action == "create" and create_binding(directory, thread, *args):
        return
    data = read_binding(directory, thread)
    if action == "read" and args[:1] in (["print"], ["acp"]):
        check_transport(directory, thread, data, *args)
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
