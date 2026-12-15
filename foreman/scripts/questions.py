"""foreman questions / answer 的 CLI 文件操作。消费时机由各引擎决定。"""
import json
import re
import sys
import time
from pathlib import Path

from codex_appserver import runs_lock, write_json


def forms(directory, target="", qids=None):
    latest, damaged = {}, []
    paths = ((int(m[1]), p) for p in directory.glob("*-*.questions.json")
             if (m := re.fullmatch(r"(?:run|review)-(\d+)\.questions\.json", p.name)))
    for _, path in sorted(paths, reverse=True):
        stem = directory / path.name.removesuffix(".questions.json")
        thread = stem.with_suffix(".thread")
        default = "implement" if stem.name.startswith("run-") else stem.name
        name = thread.read_text().strip() if thread.exists() else default
        if target and name != target:
            continue
        try:
            form = json.loads(path.read_text(encoding="utf-8"))
            ids = {q["id"] for q in form["questions"]}
            if not ids or any(not isinstance(o, dict) for q in form["questions"] for o in q.get("options") or []):
                raise ValueError
            if "rpcId" in form and any("free" not in q for q in form["questions"]):
                raise ValueError
            time.localtime(form.get("askedAt", 0)/1000)
        except FileNotFoundError:  # Codex 和 Claude 可能已消费并归档
            continue
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            error = f"{directory.name}/{stem.name} 提问文件损坏或不可读"
            if qids is not None and name not in latest:
                damaged.append((stem, name))
            print(error, file=sys.stderr)
            continue
        if not qids or qids <= ids:
            latest.setdefault(name, (stem, name, form))
    rows = list(latest.values())
    # 前台等待超时可能先写 rc，只有跨线程消歧时才参考终态。
    def finished(stem):
        return any(stem.with_suffix(ext).exists() for ext in (".rc", ".cancelled", ".lost"))
    if len(rows) > 1 or damaged:
        rows = [row for row in rows if not finished(row[0])]
    if damaged and (len(rows) != 1 or any(name == rows[0][1] or not finished(stem) for stem, name in damaged)):
        raise ValueError("无法确认目标，请核对 --thread")
    return rows


def questions(directory):
    with runs_lock(directory):
        rows = forms(directory)
    for stem, thread, d in rows:
        print(f"########## {directory.name}  {stem.name}.questions.json  线程 {thread} ##########")
        print(f"asked {time.strftime('%H:%M:%S', time.localtime(d.get('askedAt', 0)/1000))}  blocking={d.get('isBlocking')}  timeout={d.get('timeoutSeconds')}s")
        for q in d.get("questions") or []:
            print(f"  [{q.get('id')}] {q.get('header','')}: {q.get('question') or q.get('text')}")
            for o in q.get("options") or []:
                print(f"       - {o.get('label')}: {o.get('description')}")
            if "rpcId" in d:
                print("  可用 answer --cancel", "可填自由文本" if q["free"] else "仅精确单选")


def answer(directory, thread, cancel, *pairs):
    replies = dict(zip(pairs[::2], pairs[1::2]))
    if len(replies) * 2 != len(pairs):
        raise ValueError("一次回答不能重复指定同一题号")
    qids = replies.keys() - {""}
    with runs_lock(directory):
        matches = forms(directory, thread, qids)
        if len(matches) != 1:
            raise ValueError("没有待回答的提问、题号不匹配或定位不唯一，请用 questions 核对题号并用 --thread 指定线程")
        stem, _, d = matches[0]
        path = stem.with_suffix(".answer.json")
        if "rpcId" in d:
            from turn_mail import closed, content
            if path.exists() or time.monotonic() >= d["deadline"] or closed(stem):
                raise ValueError("提问已答或已过期")
            q = d["questions"][0]
            text = next(iter(replies.values()))
            if not cancel:
                content(q, text)
            payload = {"answers": {q["id"]: [] if cancel else [text]}}
        elif cancel:
            raise ValueError("--cancel 仅支持 ACP 提问")
        elif qids:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                payload = {}
            payload.setdefault("answers", {}).update({qid: [text] for qid, text in replies.items()})
        else:
            payload = {"all": replies[""]}
        write_json(path, payload)
    print(f"已写入 {path}，等待执行体读取")


if __name__ == "__main__":
    cmd, directory, *args = sys.argv[1:]
    try:
        {"questions": questions, "answer": answer}[cmd](Path(directory), *args)
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
