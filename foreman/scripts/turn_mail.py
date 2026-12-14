"""票内短锁、问答文件和 ACP 活动轮收件箱。"""
import fcntl
import json
import os
import sys
import time
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path


@contextmanager
def runs_lock(issue_dir):
    with open(Path(issue_dir) / ".runs.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def write_json(path, value):
    """只发布完整的状态文件；源码文件的修改仍原地写入。"""
    path = Path(path)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def wait_answers(qpath, apath, record, canned, suffix, poll, tick=lambda: None, stopped=lambda: False):
    """Codex / Claude 等齐题号再消费。期限内已有的部分答案保留，其余兜底。"""
    keys = [q.get("id", "") for q in record["questions"]] or [""]
    deadline = time.monotonic() + record["timeoutSeconds"]
    while True:
        done = not apath or stopped() or time.monotonic() >= deadline
        if not done:
            tick()
        if done or Path(apath).exists():
            with runs_lock(Path(apath or qpath).parent) if apath or qpath else nullcontext():
                given = load(Path(apath)) if apath and Path(apath).exists() else {}
                answers = given.get("answers", {})
                if done or "all" in given or all(k in answers for k in keys):
                    if apath and Path(apath).exists():
                        os.replace(apath, str(apath) + suffix)
                    if qpath and Path(qpath).exists():
                        os.replace(qpath, str(qpath).replace(".questions.json", ".questions.answered.json"))
                    values = {k: answers.get(k, [given.get("all", canned)]) for k in keys}
                    return {k: v if isinstance(v, list) else [str(v)] for k, v in values.items()}, bool(given)
        time.sleep(min(poll, max(0, deadline - time.monotonic())))


def forms(directory):
    for path in directory.glob("*-*.questions.json"):
        stem = directory / path.name.removesuffix(".questions.json")
        thread = stem.with_suffix(".thread")
        yield stem, thread.read_text().strip() if thread.exists() else stem.name, load(path)


def questions(directory):
    if not any(directory.glob("*-*.questions.json")):
        return
    with runs_lock(directory):
        rows = list(forms(directory))
    for stem, thread, d in rows:
        print(f"########## {directory.name}  {stem.name}.questions.json  线程 {thread} ##########")
        print(f"asked {time.strftime('%H:%M:%S', time.localtime(d.get('askedAt', 0)/1000))}  blocking={d.get('isBlocking')}  timeout={d.get('timeoutSeconds')}s")
        for q in d.get("questions") or []:
            print(f"  [{q.get('id')}] {q.get('header','')}: {q.get('question') or q.get('text')}")
            for o in q.get("options") or []:
                print(f"       - {o.get('label')}: {o.get('description')}")
            if "rpcId" in d:
                print("  可用 answer --cancel", "可填自由文本" if q["free"] else "仅精确单选")


def answer(directory, thread, qid, text, cancel):
    with runs_lock(directory):
        matches = [(s, d) for s, t, d in forms(directory) if (not thread or thread == t)
                   and (not qid or any(q.get("id") == qid for q in d["questions"]))]
        if len(matches) != 1:
            raise ValueError("没有待回答的提问、题号不匹配或定位不唯一，请用 questions 核对线程和题号")
        stem, d = matches[0]
        path = stem.with_suffix(".answer.json")
        payload = load(path) if path.exists() else {}
        if "rpcId" in d:
            if payload or time.monotonic() >= d["deadline"] or closed(stem):
                raise ValueError("提问已答或已过期")
            qid = d["questions"][0]["id"]
            if not cancel:
                content(d["questions"][0], text)
        elif cancel:
            raise ValueError("--cancel 仅支持 ACP 提问")
        if qid:
            payload.setdefault("answers", {})[qid] = [] if cancel else [text]
        else:
            payload["all"] = text
        write_json(path, payload)
    print(f"已写入 {path}，等待执行体读取")


def question(p, prefix):
    """B:22/33/44/55 的 oneOf 和可选 other，或单个无约束文本框。"""
    schema = p["requestedSchema"]
    props = schema["properties"]
    key, = [k for k in props if not k.endswith("_other")]
    field, other = props[key], key + "_other"
    basic = {"type", "title", "description"}
    required = schema.get("required", [])
    if (p["mode"] != "form" or schema["type"] != "object" or not key
            or schema.keys() - basic - {"properties", "required", "additionalProperties"}
            or not isinstance(schema.get("additionalProperties", False), bool)
            or required not in ([], [key]) or props.keys() - {key, other}
            or field.keys() - basic - {"oneOf"} or not field["title"].strip()):
        raise ValueError
    options, free = [], None
    if "oneOf" in field:
        typ = {"string": str, "integer": int}[field["type"]]
        for o in field["oneOf"]:
            if o.keys() - {"title", "const", "description"} or type(o["const"]) != typ or not o["title"].strip():
                raise ValueError
            options.append(dict(label=o["title"], description=o.get("description", ""), const=o["const"]))
        if not options or any(len({o[k] for o in options}) != len(options) for k in ("label", "const")):
            raise ValueError
        if other in props:
            if props[other]["type"] != "string" or props[other].keys() - basic:
                raise ValueError
            free = None if required else other
    elif field["type"] == "string" and len(props) == 1:
        free = key
    else:
        raise ValueError
    return dict(id=f"{prefix}.{key}", key=key, free=free, header=p.get("message", ""),
                question=field["title"], options=options)


def content(q, text):
    for option in q["options"]:
        if text == option["label"]:
            return {q["key"]: option["const"]}
    if q["free"] and text.strip():
        return {q["free"]: text}
    raise ValueError("答案不匹配，请精确输入单个选项")


def closed(stem):
    if any(stem.with_suffix(ext).exists() for ext in (".sealed", ".rc", ".cancelled", ".reaping")):
        return True
    try:
        pid = int(stem.with_suffix(".pid").read_text())
        if pid <= 0:
            return True
        os.kill(pid, 0)
        return False
    except (OSError, ValueError):
        return True


def steer(directory, thread, text, file, source):
    if file:
        text = Path(file).read_text()
    with runs_lock(directory):
        meta = load(directory / "meta.json")["threads"][thread]
        if meta.get("kind") == "review" or meta.get("ephemeral"):
            raise ValueError("独立 review 不接 steer")
        stem = directory / meta["runs"][-1]
        req = load(stem.with_suffix(".request.json"))
        if not stem.name.startswith("run-") or req.get("transport") != "acp":
            raise ValueError("antigravity print 不支持 steer，请写进下一轮 run 的任务书")
        if source:
            raise ValueError("ACP 不支持 --from-queue")
        if req.get("thread", thread) != thread or closed(stem):
            raise ValueError("该轮已结束，请随下一次 run 重新提交")
        if not text.strip():
            raise ValueError("steer: 引导消息不能为空")
        box = stem.with_suffix(".steer")
        box.mkdir(exist_ok=True)
        mid = f"{len(list(box.iterdir())) + 1:08}-{uuid.uuid4().hex}"
        write_json(box / (mid + ".queued"), dict(id=mid, thread=thread, engine="antigravity",
                                                 run=stem.name, at=time.time_ns(), text=text))
    print(f"已入箱，目标 {stem.name}，消息 {mid}")


def status(stem, state):
    req = load(stem.with_suffix(".request.json"))
    if req.get("model"):
        print(f"  model={req['model']}", end="")
    if req.get("transport") != "acp":
        return
    box = stem.with_suffix(".steer")
    print(f"  steer 待送 {len(list(box.glob('*.queued')))}", end="")
    if state == "WAITING":
        print("  表单待答", end="")
    elif stem.with_suffix(".questions.answered.json").exists():
        print("  表单已关闭", end="")
    if state == "RUNNING" and stem.with_suffix(".reply").exists() and not stem.with_suffix(".reaping").exists():
        print("  已有答复，仍在等终态", end="")
    if any(box.glob("*.failed")):
        print("  投递失败", end="")
    if any(box.glob("*.unknown")) or state not in ("WAITING", "RUNNING") and any(box.glob("*.processing")):
        print("  投递不明", end="")


if __name__ == "__main__":
    cmd, directory, *args = sys.argv[1:]
    try:
        {"questions": questions, "answer": answer, "steer": steer, "status": status}[cmd](Path(directory), *args)
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
