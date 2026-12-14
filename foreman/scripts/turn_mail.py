"""ACP 单题表单、活动轮收件箱和状态。"""
import json
import os
import sys
import time
import uuid
from pathlib import Path

from codex_appserver import runs_lock, write_json


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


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
    if any(stem.with_suffix(ext).exists() for ext in (".sealed", ".rc", ".cancelled", ".lost", ".reaping")):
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
        {"steer": steer, "status": status}[cmd](Path(directory), *args)
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
