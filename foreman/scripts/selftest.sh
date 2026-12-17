#!/usr/bin/env bash
# foreman selftest：零 token 自测。隔离 FOREMAN_HOME + 假 codex（连接被拒）+ 本地 bare 远端，把主要命令和守卫走一遍。
# 改过 scripts/ 就跑它；任何一项 FAIL 都别把 skill 交出去。用法: foreman selftest [--keep]
set -uo pipefail
SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"; F="$SKILL_DIR/scripts/foreman.sh"
KEEP=0; [ "${1:-}" = "--keep" ] && KEEP=1
T="$(mktemp -d "${TMPDIR:-/tmp}/foreman-selftest.XXXXXX")"
REAL_PYTHON="$(command -v python3)"; export REAL_PYTHON
mkdir -p "$T/bin"
cat > "$T/bin/python3" <<'SH'
#!/bin/sh
case "${1:-} ${2:-}" in
  *codex_appserver.py\ serve)
    { printf '%s\0' python3; for arg in "$@"; do printf '%s\0' "$arg"; done; } > "$3/start.argv"
    ;;
esac
exec "$REAL_PYTHON" "$@"
SH
chmod +x "$T/bin/python3"
export PATH="$T/bin:$PATH"
export FOREMAN_HOME="$T/home" FOREMAN_CODEX_BIN="$T/fake-codex"
cat > "$T/fake-codex" <<'PY'
#!/usr/bin/env python3
import json, os, sys

if os.environ.get("FOREMAN_DOCTOR_FAKE") != "1":
    print("fake codex: connection refused", file=sys.stderr)
    raise SystemExit(1)

with open(os.environ["FOREMAN_DOCTOR_ARGV_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:], ensure_ascii=False) + "\n")
args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli fake-doctor")
elif args[:2] == ["login", "status"]:
    print("Logged in (fake)")
elif args[:2] == ["features", "list"]:
    print("default_mode_request_user_input under-development false")
elif args and args[0] == "app-server":
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method = message.get("method")
        if method == "initialize":
            result = {"codexHome": os.environ.get("CODEX_HOME"), "userAgent": "fake-doctor"}
        elif method == "account/read":
            result = {"account": {"type": "chatgpt", "planType": "test"}}
        elif method == "account/rateLimits/read":
            case = os.environ.get("FOREMAN_DOCTOR_QUOTA_CASE", "multi")
            if case == "error":
                print(json.dumps({"id": message["id"], "error": {"code": -1, "message": "private-error-sentinel"}}), flush=True)
                continue
            primary = {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1800000000}
            secondary = {"usedPercent": 20, "windowDurationMins": 10080, "resetsAt": 1800000300}
            snapshot = {"limitId": "codex", "primary": primary, "secondary": secondary}
            result = {"rateLimits": snapshot, "rateLimitsByLimitId": {
                "codex": snapshot, "other-models": {"limitId": "other-models", "normalModelSlug": "fixture-model", "primary": secondary}}}
            if case == "empty":
                result = {"rateLimits": {}}
            elif case in ("name-only", "conflict", "no-id"):
                default = {"limitId": "codex", "limitName": "default name", "primary": dict(primary, usedPercent=13)}
                mapped = dict(default, limitName="mapped name")
                if case == "conflict":
                    mapped["primary"] = dict(primary, usedPercent=14)
                elif case == "no-id":
                    default.pop("limitId")
                result = {"rateLimits": default, "rateLimitsByLimitId": {"codex": mapped}}
            elif case == "non-dict":
                result = {"rateLimits": {"primary": primary},
                          "rateLimitsByLimitId": [{"limitId": "codex", "primary": primary}]}
            elif case in ("partial", "large"):
                result = {"rateLimits": {"primary": {"usedPercent": 0, "windowDurationMins": 60}}}
            elif case == "invalid":
                result = {"rateLimits": {"primary": {"usedPercent": "bad", "windowDurationMins": None, "resetsAt": 1e100}}}
        elif method == "thread/start" and os.environ.get("FOREMAN_FAKE_TURN") == "1":
            result = {"thread": {"id": "fake-turn-thread"}}
        elif method == "turn/start" and os.environ.get("FOREMAN_FAKE_TURN") == "1":
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"turn": {"id": "fake-turn"}}}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "method": "item/completed", "params": {"threadId": "fake-turn-thread", "item": {"id": "m1", "type": "agentMessage", "text": "## STATUS\nDONE", "phase": "final_answer"}}}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "method": "turn/completed", "params": {"threadId": "fake-turn-thread", "turn": {"id": "fake-turn", "status": "completed"}}}), flush=True)
            continue
        elif method == "model/list":
            result = {"data": []}
            if os.environ.get("FOREMAN_DOCTOR_QUOTA_CASE") == "large":
                result["data"] = [{"id": "large-output", "defaultReasoningEffort": "low",
                                   "description": "x" * 65536}]
        else:
            result = {}
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
else:
    raise SystemExit(2)
PY
chmod +x "$T/fake-codex"
ln -s "$SKILL_DIR/tests/claude_replay.py" "$T/bin/claude"
ln -s "$SKILL_DIR/tests/antigravity_replay.py" "$T/bin/agy"; export FOREMAN_AGY_BIN="$T/bin/agy"   # 假 agy 排在 PATH 最前：自测里任何路径都碰不到真 agy
ln -s "$F" "$T/bin/foreman.real"; ln -s foreman.real "$T/bin/foreman"   # 模拟加到 PATH：两跳、第二跳是相对目标
pass=0; fails=()
ok()   { pass=$((pass+1)); echo "  [OK]  $1"; }
bad()  { fails+=("$1"); echo "  [!!]  $1${2:+ —— $2}"; }
expect_grep() { local name="$1" pat="$2"; shift 2; local out; out="$("$@" 2>&1)"; if printf '%s' "$out" | grep -q -- "$pat"; then ok "$name"; else bad "$name" "没找到「${pat}」；输出尾行: $(printf '%s' "$out" | tail -1 | cut -c1-120)"; fi; }
expect_no_grep() { local name="$1" pat="$2"; shift 2; local out rc; out="$("$@" 2>&1)"; rc=$?; if [ "$rc" -eq 0 ] && ! printf '%s' "$out" | grep -q -- "$pat"; then ok "$name"; else bad "$name" "rc=${rc}，不应出现「${pat}」"; fi; }
expect_rc()   { local name="$1" want="$2"; shift 2; "$@" >/dev/null 2>&1; local rc=$?; if [ "$rc" = "$want" ]; then ok "$name"; else bad "$name" "rc=${rc}，期望 ${want}"; fi; }
# 只模拟进程行为，argv 与真实 bridge 相同；每条线程独占一个进程。
cat > "$T/codex_appserver.py" <<'PY'
import os, signal, sys, time
from pathlib import Path
if os.environ.get("FIXTURE_IGNORE_TERM") == "1":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
pid_path = Path(sys.argv[2]) / "bridge.pid"
tmp = pid_path.with_suffix(f".{os.getpid()}.tmp")
tmp.write_text(str(os.getpid()))
tmp.replace(pid_path)
time.sleep(600)
PY
start_fixture_hold() {
  mkdir -p "$1/queue"
  "$REAL_PYTHON" "$T/codex_appserver.py" serve "$1" </dev/null >/dev/null 2>&1 &
  fixture_pid=$!
  local i
  for i in $(seq 1 100); do
    [ "$(cat "$1/bridge.pid" 2>/dev/null)" != "$fixture_pid" ] || return 0
    sleep .02
  done
  bad "模拟执行体未发布 PID" "$1"
  return 1
}
make_hold_fixture() { # <票目录> <线程> <轮次> <bridge pid> <PR> <角色>
  local dir="$1" thread="$2" n="$3" pid="$4" pr="$5" role="$6" hd="$1/hold-$2" prefix="$1/run-$3"
  mkdir -p "$hd/queue"
  printf '{"idle_seconds":3600}' > "$hd/hold.json"; printf '%s' "$pid" > "$hd/bridge.pid"
  python3 - "$prefix.request.json" "$prefix" <<'PY2'
import json,sys
p,prefix=sys.argv[1:3]
json.dump({"prompt":"# 本轮位置\n\n---\n\nfixture", "cwd":"/tmp", "timeout":60,
           "out_jsonl":prefix+".jsonl", "out_stderr":prefix+".stderr",
           "out_last":prefix+".last.md", "out_rc":prefix+".rc"}, open(p,"w"))
PY2
  cp "$prefix.request.json" "$hd/queue/run-$n.request.json"
  printf '%s' "$thread" > "$prefix.thread"; printf '%s' "$pr" > "$prefix.pr"; printf '%s' "$role" > "$prefix.role"
  printf '%s' "$pid" > "$prefix.pid"; printf '%s' "$(date +%s)" > "$prefix.started"; printf 'codex' > "$prefix.engine"
  : > "$prefix.argv"; printf 'fixture' > "$prefix.prompt.md"
  python3 - "$dir/meta.json" "$thread" "$role" "$n" <<'PY2'
import json,sys
p,thread,role,n=sys.argv[1:5]; m=json.load(open(p)); t=m.setdefault("threads",{}).setdefault(thread,{"engine":"codex","role":role,"runs":[]})
t["engine"]="codex"; t["role"]=role
if "run-"+n not in t.setdefault("runs",[]): t["runs"].append("run-"+n)
json.dump(m,open(p,"w"),indent=2,ensure_ascii=False)
PY2
}

replay_out="$(python3 -B "$SKILL_DIR/tests/appserver_replay.py" --selftest 2>&1)"; replay_rc=$?
if [ "$replay_rc" -eq 0 ] && printf '%s\n' "$replay_out" | grep -q 'fixture baseline:'; then ok "app-server 可编排 stdio 回放夹具自检"; else bad "app-server 回放夹具" "$replay_out"; fi
for replay_case in outer-first inner-first 'timeout cleanup' 'nested error' 'EOF cleanup' 'unknown/late diagnostic' \
  'EOF-only stderr classification' 'immediate exit + backgrounded slow stderr still classifies ENGINE_DOWN' \
  'probe failure prints stderr tail' \
  'engine exits before first write -> ENGINE_DOWN' 'holder boot failure marks queued runs ENGINE_DOWN' \
  'expired nested response' 'pending duplicate + diagnostic suppression' \
  'request_user_input -> consume_steers -> turn/steer'; do
  if printf '%s\n' "$replay_out" | grep -q "request routing: ${replay_case} PASS"; then ok "请求 id 分发：${replay_case}"; else bad "请求 id 分发：${replay_case}"; fi
done
for replay_case in 'root final survives child final' 'stale turn ignored' 'child completion does not settle root' 'pre-response notifications replayed' 'no inferred root completion' 'child second turn tracked'; do
  if printf '%s\n' "$replay_out" | grep -q "turn identity: ${replay_case} PASS"; then ok "主轮身份：${replay_case}"; else bad "主轮身份：${replay_case}"; fi
done
for replay_case in 'missing -> no_report' 'present unchanged'; do
  if printf '%s\n' "$replay_out" | grep -q "report marker: ${replay_case} PASS"; then ok "Codex 回放报告标记：${replay_case}"; else bad "Codex 回放报告标记：${replay_case}"; fi
done

grep -P '' /dev/null >/dev/null 2>&1; grep_p_rc=$?
if [ "$grep_p_rc" -ne 2 ]; then
  bare_unicode_hits="$(grep -nP '\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7F]' "$F" "$SKILL_DIR/scripts/selftest.sh" 2>/dev/null || true)"
else
  bare_unicode_hits="$(python3 - "$F" "$SKILL_DIR/scripts/selftest.sh" <<'PY2'
import re,sys
pattern=re.compile(r'\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7f]')
for path in sys.argv[1:]:
    for n,line in enumerate(open(path,encoding="utf-8"),1):
        if pattern.search(line): print(f"{path}:{n}:{line.rstrip()}")
PY2
)"
fi
if [ -z "$bare_unicode_hits" ]; then ok "shell 禁止裸变量紧跟非 ASCII 字符"; else bad "shell 存在裸变量的 Unicode 边界"; printf '%s\n' "$bare_unicode_hits"; fi

# ---- 布局：项目 proj（AGENTS.md）/ 仓库 app（origin = 本地 bare）----
mkdir -p "$T/proj/app" "$T/bare"; echo "# rules" > "$T/proj/AGENTS.md"
git init -q --bare "$T/bare"; git -C "$T/proj/app" init -q -b main
git -C "$T/proj/app" -c user.email=t@t -c user.name=t commit -q --allow-empty -m init
git -C "$T/proj/app" remote add origin "$T/bare"; git -C "$T/proj/app" push -q origin main
cd "$T/proj/app" || exit 1
echo "== 本机初始化 =="
expect_rc   "setup --codex-home shared" 0 "$F" setup --codex-home shared
expect_rc   "setup（生成角色表 + 角色文件）" 0 "$F" setup
mkdir -p "$T/nogit-doctor" "$T/doctor-home"
doctor_nogit_out="$(cd "$T/nogit-doctor" && FOREMAN_DOCTOR_FAKE=1 FOREMAN_DOCTOR_ARGV_LOG="$T/doctor.argv" FOREMAN_CODEX_HOME="$T/doctor-home" "$F" doctor 2>&1)"; doctor_nogit_rc=$?
if [ "$doctor_nogit_rc" -eq 0 ] && ! printf '%s\n' "$doctor_nogit_out" | grep -q '需要 --path' && printf '%s\n' "$doctor_nogit_out" | grep -q -- '--- app-server 握手' && printf '%s\n' "$doctor_nogit_out" | grep -q '执行体进程值=true' && grep -q 'features.default_mode_request_user_input=true' "$T/doctor.argv"; then
  ok "非 git 目录 doctor 不读项目配置且握手携带 request_user_input=true"
else
  bad "非 git 目录 doctor" "rc=${doctor_nogit_rc}，输出尾行: $(printf '%s\n' "$doctor_nogit_out" | tail -1)"
fi
if printf '%s\n' "$doctor_nogit_out" | grep -qxF "foreman: $T/bin/foreman"; then ok "doctor 认出 PATH 上的 foreman 是本脚本"; else bad "doctor PATH 检查" "没找到 foreman: ${T}/bin/foreman"; fi
mkdir -p "$T/otherbin"; printf '#!/bin/sh\nexit 0\n' > "$T/otherbin/foreman"; chmod +x "$T/otherbin/foreman"
doctor_dup_out="$(cd "$T/nogit-doctor" && PATH="$T/otherbin:$PATH" FOREMAN_DOCTOR_FAKE=1 FOREMAN_CODEX_HOME="$T/doctor-home" "$F" doctor 2>&1)"
if printf '%s\n' "$doctor_dup_out" | grep -qF "!! PATH 上的 foreman 是 $T/otherbin/foreman"; then ok "doctor 标出 PATH 上的同名 foreman 不是本脚本"; else bad "doctor 同名 foreman" "输出里没有同名告警"; fi
if printf '%s\n' "$doctor_nogit_out" | python3 -E -c '
import sys
out=sys.stdin.read()
assert "quota [codex/primary]: used 100% of 300min window, resets " in out
assert "quota [codex/secondary]: used 20% of 10080min window, resets " in out
assert "quota [other-models/primary]: used 20%" in out
assert out.count("quota [") == 3
assert out.count("normalModelSlug=fixture-model") == 1
assert not any(word in out.lower() for word in ("用完", "告急", "exhausted", "depleted"))
'; then ok "doctor 列出所有额度桶、去重且不推断耗尽"; else bad "doctor 多额度桶展示"; fi
for quota_case in error empty partial invalid large; do
  quota_out="$(FOREMAN_DOCTOR_FAKE=1 FOREMAN_DOCTOR_ARGV_LOG="$T/doctor.argv" FOREMAN_DOCTOR_QUOTA_CASE="$quota_case" python3 "$SKILL_DIR/scripts/codex_appserver.py" probe --home "$T/doctor-home" --codex "$T/fake-codex" 2>&1)"; quota_rc=$?
  if [ "$quota_rc" -eq 0 ] && printf '%s\n' "$quota_out" | python3 -E -c '
import sys
out=sys.stdin.read()
assert "额度未知（" in out
assert "models:" in out.splitlines()
assert "private-error-sentinel" not in out
if sys.argv[1] == "large": assert len(out) > 65536
' "$quota_case"; then
    ok "doctor 额度 ${quota_case} 降级并继续模型检查"
  else
    bad "doctor 额度 ${quota_case} 降级" "rc=${quota_rc}，输出: $quota_out"
  fi
done
for quota_case in name-only conflict no-id non-dict; do
  quota_out="$(FOREMAN_DOCTOR_FAKE=1 FOREMAN_DOCTOR_ARGV_LOG="$T/doctor.argv" FOREMAN_DOCTOR_QUOTA_CASE="$quota_case" python3 "$SKILL_DIR/scripts/codex_appserver.py" probe --home "$T/doctor-home" --codex "$T/fake-codex" 2>&1)"; quota_rc=$?
  if [ "$quota_rc" -eq 0 ] && printf '%s\n' "$quota_out" | python3 -E -c '
import sys
out=sys.stdin.read()
lines=[line for line in out.splitlines() if line.startswith("quota [")]
case=sys.argv[1]
if case == "name-only":
    assert len(lines) == 1 and "[codex/primary]: used 13%" in lines[0]
    assert "source=" not in lines[0]
elif case == "non-dict":
    assert len(lines) == 1 and "[rateLimits/primary]: used 100%" in lines[0]
    assert "source=" not in lines[0]
else:
    assert len(lines) == 2
    assert lines[0].endswith("; source=rateLimits")
    assert lines[1].endswith("; source=rateLimitsByLimitId")
    if case == "conflict":
        assert "[codex/primary]: used 13%" in lines[0]
        assert "[codex/primary]: used 14%" in lines[1]
    else:
        assert "[rateLimits/primary]: used 13%" in lines[0]
        assert "[codex/primary]: used 13%" in lines[1]
' "$quota_case"; then
    ok "doctor 额度 ${quota_case} 按展示消重并区分来源"
  else
    bad "doctor 额度 ${quota_case} 边界" "rc=${quota_rc}，输出: $quota_out"
  fi
done
expect_grep "init 生成骨架" "骨架已生成" "$F" init
echo task > "$T/brief.md"
expect_grep "here 登记为 PR「here」" "PR「here」" "$F" here 1
expect_grep "无可续接 turn 时 steer 被拒" "用 run 起新一轮" "$F" steer 1 "纠偏"
expect_grep "confirm 前 run 被拒" "确认" "$F" run 1 --role implement --prompt "$T/brief.md"
expect_rc   "setup --confirm" 0 "$F" setup --confirm
source "$SKILL_DIR/tests/dispatch_selftest.sh"
dispatch_selftest
printf '# 缺报告标记\n\n## 输出格式（强制）\n\n正文里没有二级标题。\n' > "$T/role-without-report-marker.md"
cp "$FOREMAN_HOME/roles/implement.md" "$T/implement-role.saved.md"
cp "$T/role-without-report-marker.md" "$FOREMAN_HOME/roles/implement.md"
missing_run_marker_out="$("$F" run 1 --role implement --prompt "$T/brief.md" --title x 2>&1)"; missing_run_marker_rc=$?
cp "$T/implement-role.saved.md" "$FOREMAN_HOME/roles/implement.md"
if [ "$missing_run_marker_rc" -ne 0 ] && printf '%s' "$missing_run_marker_out" | grep -q '角色 implement 的输出格式段没有二级标题，无法生成报告标记'; then ok "run 拒绝缺报告标记的角色文件"; else bad "run 缺报告标记守卫" "rc=$missing_run_marker_rc"; fi
cp "$FOREMAN_HOME/roles/review.md" "$T/review-role.saved.md"
cp "$T/role-without-report-marker.md" "$FOREMAN_HOME/roles/review.md"
missing_review_marker_out="$("$F" review 1 --engine codex --title x 2>&1)"; missing_review_marker_rc=$?
cp "$T/review-role.saved.md" "$FOREMAN_HOME/roles/review.md"
if [ "$missing_review_marker_rc" -ne 0 ] && printf '%s' "$missing_review_marker_out" | grep -q '角色 review 的输出格式段没有二级标题，无法生成报告标记'; then ok "review 拒绝缺报告标记的角色文件"; else bad "review 缺报告标记守卫" "rc=$missing_review_marker_rc"; fi
retired_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/1/meta.json' -print -quit)")"
retired_before="$(find "$retired_dir" -maxdepth 1 \( -name 'run-*' -o -name 'review-*' \) -print | sort)"
retired_run_out="$("$F" run 1 --role implement --thread retired-run --engine codex-exec --prompt "$T/brief.md" --title x 2>&1)"; retired_run_rc=$?
retired_after_run="$(find "$retired_dir" -maxdepth 1 \( -name 'run-*' -o -name 'review-*' \) -print | sort)"
if [ "$retired_run_rc" -ne 0 ] && printf '%s' "$retired_run_out" | grep -q '只能是 codex / pi' && [ "$retired_before" = "$retired_after_run" ]; then ok "run 拒绝已退役引擎且不落轮次文件"; else bad "run 已退役引擎守卫" "rc=$retired_run_rc"; fi
retired_review_out="$("$F" review 1 --engine codex-exec 2>&1)"; retired_review_rc=$?
retired_after_review="$(find "$retired_dir" -maxdepth 1 \( -name 'run-*' -o -name 'review-*' \) -print | sort)"
if [ "$retired_review_rc" -ne 0 ] && printf '%s' "$retired_review_out" | grep -q '只能是 codex / pi' && [ "$retired_before" = "$retired_after_review" ]; then ok "review 拒绝已退役引擎且不落轮次文件"; else bad "review 已退役引擎守卫" "rc=$retired_review_rc"; fi
echo "== 票 / PR / 线程 =="
echo task > "$T/brief.md"
expect_rc   "假 codex 下前台 run 返回 4（ENGINE_DOWN）" 4 "$F" run 1 --role implement --prompt "$T/brief.md" --title "自测" --timeout 30
req="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/1/run-*.request.json 2>/dev/null | head -1)"
steer_dir="$(dirname "$req")"; make_hold_fixture "$steer_dir" steer-path 90 999999 here implement
rm -f "$steer_dir/hold-steer-path/hold.json" "$steer_dir/hold-steer-path/queue/run-90.request.json"
steer_path_out="$("$F" steer 1 --thread steer-path "纠偏" 2>&1)"; steer_path_rc=$?
if [ "$steer_path_rc" -ne 0 ] && printf '%s\n' "$steer_path_out" | grep -q "消息已保留在 .*，用 run 起新一轮"; then ok "steer 保留路径变量边界正确"; else bad "steer 保留路径变量边界正确" "rc=$steer_path_rc"; fi
rm -rf "$steer_dir/hold-steer-path"; rm -f "$steer_dir"/run-90.*
python3 - "$steer_dir/meta.json" <<'PY2'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m.get("threads",{}).pop("steer-path",None); json.dump(m,open(p,"w"),indent=2,ensure_ascii=False)
PY2
[ -n "$req" ] && python3 - "$req" "$T/proj" "$T/proj/app" <<'PY' && ok "run 请求：cwd = 项目根、work_dir = 票目录、可写根含票目录" || bad "run 请求：cwd / work_dir / 可写根"
import json,sys,os
r=json.load(open(sys.argv[1])); root=os.path.realpath(sys.argv[2]); wt=os.path.realpath(sys.argv[3])
assert os.path.realpath(r["cwd"])==root, r["cwd"]; assert os.path.realpath(r["work_dir"])==wt, r["work_dir"]
ov=dict(r["config_overrides"]); assert wt in ov["sandbox_workspace_write.writable_roots"], ov
PY
[ -n "$req" ] && python3 -c 'import json,sys; assert dict(json.load(open(sys.argv[1]))["config_overrides"])["features.default_mode_request_user_input"] == "true"' "$req" && ok "提问功能位默认开启" || bad "提问功能位默认开启"
ask_toml="$FOREMAN_HOME/projects/proj/foreman.toml"
python3 - "$ask_toml" <<'PY2'
import pathlib,sys
p=pathlib.Path(sys.argv[1]); s=p.read_text(); assert "[codex]" in s
p.write_text(s.replace("[codex]", "[codex]\nrequest_user_input = false",1))
PY2
expect_rc "关闭提问功能仍正常派发（假 codex）" 4 "$F" run 1 --role implement --prompt "$T/brief.md" --title "提问关闭" --timeout 30
ask_req="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/1/run-*.request.json | head -1)"
python3 -c 'import json,sys; assert dict(json.load(open(sys.argv[1]))["config_overrides"])["features.default_mode_request_user_input"] == "false"' "$ask_req" && ok "项目可关闭提问功能位" || bad "项目关闭提问功能位"
python3 - "$ask_toml" <<'PY2'
import pathlib,sys
p=pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace("\nrequest_user_input = false", "",1))
PY2
expect_grep "prompt 顶部有「本轮位置」" "本轮位置" head -1 "${req%.request.json}.prompt.md"
expect_grep "位置块提示系统临时目录" '临时文件：本轮需要写测试或脚本的临时文件时，写系统临时目录（\$TMPDIR' cat "${req%.request.json}.prompt.md"
expect_grep "位置块注明临时目录是写入范围的例外" '这是上面写入范围的例外。不要写进工作树或交付目录，交付目录只放交付物。' cat "${req%.request.json}.prompt.md"
expect_grep "位置块按环境写 rg 可用性" "执行环境：rg:" cat "${req%.request.json}.prompt.md"
expect_grep "Codex 位置块写本轮 timeout" "本轮时限：30 秒" cat "${req%.request.json}.prompt.md"
expect_no_grep "Codex 位置块不写 Claude 轮数 / 美元预算" "Claude 预算" cat "${req%.request.json}.prompt.md"
python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["report_marker"] == "## STATUS"' "$req" && ok "run 请求从角色输出格式解析报告标记" || bad "run 请求报告标记"
expect_grep "accept 角色把范围外失败归观察" "通过（范围外 N 条）" cat "$SKILL_DIR/assets/roles/accept.md"
expect_grep "收尾契约禁用 CI 前台 watch" "不要用.*--watch" cat "$SKILL_DIR/assets/CLOSEOUT.md"
expect_grep "收尾契约 push 后立即报告且不等 CI" "push 并回复 / resolve.*立即交报告结束.*不在执行者 turn 里等 CI" cat "$SKILL_DIR/assets/CLOSEOUT.md"
expect_grep "closeout 文档与实现线程筛选一致" "目标 PR 最近的.*implement.*mechanical" "$F" help
python3 - "$F" <<'PY' && ok "release TERM 等待覆盖执行体 interrupt grace" || bad "release grace 不足"
import re,sys
s=open(sys.argv[1]).read(); assert int(re.search(r'^HOLD_TERM_GRACE=(\d+)',s,re.M).group(1)) >= 25
PY
expect_grep "release：没有占着的线程" "没有被占着" "$F" release 1
if [ -n "$req" ]; then
  rd="$(dirname "$req")"; mkdir -p "$rd/hold-release-test/queue"
  FIXTURE_IGNORE_TERM=1 start_fixture_hold "$rd/hold-release-test"; release_pid=$fixture_pid
  printf '%s' "$release_pid" > "$rd/hold-release-test/bridge.pid"
  cp "$req" "$rd/hold-release-test/queue/run-88.request.json"; printf '%s' "$release_pid" > "$rd/run-88.pid"
  printf 'release-test' > "$rd/run-88.thread"; : > "$rd/run-88.argv"
  start_fixture_hold "$rd/../other/hold-other"; other_pid=$fixture_pid
  single_status="$("$F" status 1)"
  if grep -q '^HOLD   1 .*release-test' <<< "$single_status" && ! grep -q '^HOLD   other ' <<< "$single_status"; then
    ok "单票 status 只列本票 HOLD"
  else bad "单票 status 的 HOLD 范围"; fi
  kill "$other_pid"; wait "$other_pid" 2>/dev/null || true
  rm -rf "$rd/../other"
  expect_grep "release 丢弃排队轮次" "已丢弃 run #88" "$F" release 1 --thread release-test
  [ "$(cat "$rd/run-88.rc" 2>/dev/null)" = 130 ] && ! kill -0 "$release_pid" 2>/dev/null && ok "release TERM 超时后 KILL 且轮次可读为 CANCELLED" || bad "release 强杀 / CANCELLED 状态"
  expect_grep "status 展示统一 CANCELLED 状态" "run#88.*CANCELLED.*release" "$F" status 1
  expect_grep "report 对 CANCELLED 不报空日志" "run#88 CANCELLED.*release" "$F" report 1 88
  expect_grep "list 展示 CANCELLED 原因" "CANCELLED:.*release" "$F" list
  expect_grep "wait 展示 CANCELLED 终态" "run#88 CANCELLED.*release" "$F" wait 1 --timeout 1 --no-report
  rm -rf "$rd/hold-release-test" "$rd"/run-88.*
fi
expect_grep "status 能跑（无 HOLD）" "本机 codex 线程在跑" "$F" status
expect_grep "经 PATH 上的软链调用（多跳、相对目标）能定位 skill 目录" "本机 codex 线程在跑" foreman status

# 用两个不同的活 PID 模拟执行体与自动检查，避免 PID 去重掩盖重复计数。
count_dir="$FOREMAN_HOME/projects/pid-count/issues/test/1"
mkdir -p "$count_dir"; printf '{}' > "$count_dir/meta.json"
expect_grep "超时现场报告测试登记" "PR「here」" "$F" here 47
timeout47_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/47/meta.json' -print -quit)")"
# 在 Python driver 接手之前固定 Bash worker，比较两张票和派发预检共用的全量计数。
printf '%s\n' 'for ((i=0; i<300; i++)); do [ ! -f "$3/go" ] || break; sleep .1; done' > "$T/foreman.sh"
bash "$T/foreman.sh" __exec "$T/proj/app" "$timeout47_dir" review 1 &
worker_pid=$!
printf '%s' "$worker_pid" > "$timeout47_dir/review-1.pid"
printf claude > "$timeout47_dir/review-1.engine"
count_all="$("$F" status | tail -1)"
if grep -q 'claude: 1 /' <<< "$count_all" &&
   [ "$("$F" status 1 | tail -1)" = "$count_all" ] &&
   [ "$("$F" status 47 | tail -1)" = "$count_all" ]; then
  ok "交接中的 Bash worker 在不同票与派发预检计数一致"
else bad "Bash worker 漏计" "$count_all"; fi
touch "$timeout47_dir/go"; wait "$worker_pid"
rm -f "$timeout47_dir/go" "$timeout47_dir/review-1.pid" "$timeout47_dir/review-1.engine"
start_fixture_hold "$count_dir/hold-implement"; count_run_pid=$fixture_pid
sleep 300 & count_check_pid=$!
for count_engine in codex claude; do
  for count_kind in run review; do
    count_prefix="$count_dir/$count_kind-12"
    printf '%s' "$count_run_pid" > "$count_prefix.pid"
    printf '%s' "$count_engine" > "$count_prefix.engine"
    printf '%s' "$count_check_pid" > "$count_prefix.check.pid"
    if [ "$count_engine" = codex ]; then count_expected='codex 线程在跑: 1 / 上限 .* | claude: 0 / 上限'
    else count_expected='codex 线程在跑: 0 / 上限 .* | claude: 1 / 上限'; fi
    expect_grep "$count_engine $count_kind 执行体与自动检查同时存活只计 1" "$count_expected" "$F" status 1
    printf 0 > "$count_prefix.rc"
    expect_grep "$count_engine $count_kind 已有 rc 而自动检查存活计 0" 'codex 线程在跑: 0 / 上限 .* | claude: 0 / 上限' "$F" status 1
    rm -f "$count_prefix.pid" "$count_prefix.engine" "$count_prefix.check.pid" "$count_prefix.rc"
  done
  # 即使后缀文件有 engine 标记，也不能把它当执行体；非数字轮次同样排除。
  for count_name in run-12.check review-12.extra run-invalid review-12x; do
    printf '%s' "$count_check_pid" > "$count_dir/$count_name.pid"
    printf '%s' "$count_engine" > "$count_dir/$count_name.engine"
  done
  expect_grep "$count_engine 排除有 engine 的后缀 PID 与非数字轮次" 'codex 线程在跑: 0 / 上限 .* | claude: 0 / 上限' "$F" status 1
  rm -f "$count_dir"/*.pid "$count_dir"/*.engine
done
kill "$count_run_pid" "$count_check_pid" 2>/dev/null || true
wait "$count_run_pid" "$count_check_pid" 2>/dev/null || true
rm -rf "$FOREMAN_HOME/projects/pid-count"
expect_grep "status 说明用时从派发起算且交接不归零" "QUEUED→RUNNING 不归零" "$F" status
printf '%s\n' '{"_fleet":"thread","threadId":"timeout-test"}' '{"method":"item/started","params":{"item":{"id":"cmd-1","type":"commandExecution","command":"long-running-command"}}}' '{"method":"item/completed","params":{"item":{"id":"msg-1","type":"agentMessage","text":"partial progress"}}}' '{"_fleet":"turn_summary","rc":143,"status":"interrupted","hasFinalText":false}' > "$timeout47_dir/run-1.jsonl"
: > "$timeout47_dir/run-1.stderr"; : > "$timeout47_dir/run-1.last.md"; printf 143 > "$timeout47_dir/run-1.rc"
printf 'codex' > "$timeout47_dir/run-1.engine"; printf 'implement' > "$timeout47_dir/run-1.role"; printf 'here' > "$timeout47_dir/run-1.pr"; : > "$timeout47_dir/run-1.argv"
timeout47_out="$("$F" report 47 2>&1)"
if printf '%s\n' "$timeout47_out" | grep -q '^--- 超时时的状态 ---$' && printf '%s\n' "$timeout47_out" | grep -q '^已落 commit 列表：$' && printf '%s\n' "$timeout47_out" | grep -q '^工作树改动文件：$' && printf '%s\n' "$timeout47_out" | grep -q '^最后 10 条事件：$' && printf '%s\n' "$timeout47_out" | grep -q '^long-running-command$'; then ok "rc=143 后 report 自动合成超时现场"; else bad "report 超时现场" "$timeout47_out"; fi
cp "$timeout47_dir/run-1.jsonl" "$T/timeout47.jsonl.saved"; : > "$timeout47_dir/run-1.jsonl"
timeout47_empty="$("$F" report 47 1 2>&1)"; timeout47_empty_rc=$?
if [ "$timeout47_empty_rc" -eq 0 ] && printf '%s\n' "$timeout47_empty" | grep -q '^--- 超时时的状态 ---$' && printf '%s\n' "$timeout47_empty" | grep -q '事件尾不可用' && printf '%s\n' "$timeout47_empty" | grep -q '命令状态不可用'; then ok "rc=143 空日志仍独立合成现场"; else bad "report 空日志超时现场" "rc=$timeout47_empty_rc $timeout47_empty"; fi
mv "$timeout47_dir/meta.json" "$timeout47_dir/meta.json.saved"; rm -f "$timeout47_dir/run-1.jsonl"
timeout47_nometa="$("$F" report 47 1 2>&1)"; timeout47_nometa_rc=$?
if [ "$timeout47_nometa_rc" -eq 0 ] && printf '%s\n' "$timeout47_nometa" | grep -q '^--- 超时时的状态 ---$' && printf '%s\n' "$timeout47_nometa" | grep -q '工作树不可用' && printf '%s\n' "$timeout47_nometa" | grep -q '事件日志不可用'; then ok "rc=143 缺 meta / 日志仍合成可用部分"; else bad "report 缺 meta 超时现场" "rc=$timeout47_nometa_rc $timeout47_nometa"; fi
mv "$timeout47_dir/meta.json.saved" "$timeout47_dir/meta.json"; cp "$T/timeout47.jsonl.saved" "$timeout47_dir/run-1.jsonl"
expect_grep "超时现场报告测试清理" "已删登记" "$F" cleanup 47 --force
expect_grep "显式续已有线程自动取角色" "线程=implement" "$F" run 1 --thread implement --prompt "$T/brief.md" --title "续" --timeout 30
expect_rc "mechanical 实现轮（假 codex）" 4 "$F" run 1 --thread closeout-mech --role mechanical --prompt "$T/brief.md" --title "机械实现" --timeout 30
expect_rc "closeout 默认续最后一条 run 的线程" 4 "$F" run 1 --closeout --prompt "$T/brief.md" --title "收尾" --timeout 30
close_req="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/1/run-*.request.json | head -1)"
[ "$(cat "${close_req%.request.json}.thread")" = closeout-mech ] && ok "closeout 续到最后 run 的线程" || bad "closeout 续错线程"
expect_grep "here 登记 closeout 角色筛选测试" "PR「here」" "$F" here 5
expect_rc "closeout 筛选测试 mechanical 轮" 4 "$F" run 5 --role mechanical --prompt "$T/brief.md" --title m --timeout 30
expect_rc "closeout 筛选测试 accept 轮" 4 "$F" run 5 --role accept --prompt "$T/brief.md" --title a --timeout 30
expect_rc "最后一轮 accept 时 closeout 仍续 mechanical" 4 "$F" run 5 --closeout --prompt "$T/brief.md" --title c --timeout 30
close5="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/5/run-*.request.json | head -1)"
[ "$(cat "${close5%.request.json}.thread")" = mechanical ] && ok "closeout 只选目标 PR 的实现角色" || bad "closeout 错续 accept"
expect_grep "同名线程换角色被拒" "角色" "$F" run 1 --thread implement --role mechanical --prompt "$T/brief.md" --title x --timeout 30
expect_grep "--new-thread 已取消" "已取消" "$F" run 1 --role implement --new-thread --prompt "$T/brief.md" --title x --timeout 30
expect_grep "同名线程换引擎被拒" "引擎" "$F" run 1 --role implement --engine pi --prompt "$T/brief.md" --title x --timeout 30
expect_grep "bootstrap 第一个 PR" "ready: 2  PR「a」" "$F" bootstrap 2 --slug a --no-install
expect_grep "bootstrap 第二个 PR（--pr b）" "ready: 2  PR「b」" "$F" bootstrap 2 --slug b --pr b --no-install
expect_grep "threads 列出两个 PR" "PR「b」" "$F" threads 2
expect_grep "多 PR 不带 --pr 被拒" "有多个 PR" "$F" run 2 --role implement --prompt "$T/brief.md" --title x --timeout 30
expect_rc   "run 2 --pr b" 4 "$F" run 2 --role implement --pr b --prompt "$T/brief.md" --title "b 轮" --timeout 30
req2="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/2/run-*.request.json 2>/dev/null | head -1)"
[ -n "$req2" ] && [ "$(cat "${req2%.request.json}.pr")" = "b" ] && ok "run-N.pr 记下针对的 PR" || bad "run-N.pr"
[ -n "$req2" ] && [ "$(cat "${req2%.request.json}.thread")" = "implement@b" ] && ok "非默认 PR 自动使用 角色@PR 线程名" || bad "非默认 PR 自动线程名"
expect_grep "review --out 不能落在被审 worktree" "不能落在被审的 worktree" "$F" review 2 --pr b --title x --timeout 30 --out "$T/proj/app/.claude/worktrees/foreman-2-b/R.md"
expect_rc   "review 2 --pr b（假 codex）" 4 "$F" review 2 --pr b --title "审 b" --timeout 30
rreq="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/2/review-*.request.json 2>/dev/null | head -1)"
[ -n "$rreq" ] && python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["sandbox"]=="read-only" and r.get("ephemeral") is True' "$rreq" && ok "review 请求：只读 + ephemeral" || bad "review 请求"
expect_grep "report 指定 run 轮次并组合 --pr" "run 摘要" "$F" report 2 1 --pr b
expect_grep "report 指定 review 轮次并组合 --pr" "run 摘要" "$F" report 2 review1 --pr b
d2="$(dirname "$req2")"; start_fixture_hold "$d2/hold-implement@b"; report_pid=$fixture_pid
printf 'b' > "$d2/run-97.pr"; printf 'implement@b' > "$d2/run-97.thread"; printf '%s' "$report_pid" > "$d2/run-97.pid"; : > "$d2/run-97.argv"
printf '{"_fleet":"thread","threadId":"t","workDir":"%s"}\n' "$T/proj/app/.claude/worktrees/foreman-2-b" > "$d2/run-97.jsonl"; : > "$d2/run-97.stderr"
expect_grep "report 最新运行轮正文为空时提示上一轮" "run #97 进行中；上一轮交付" "$F" report 2 --pr b
kill "$report_pid"; wait "$report_pid" 2>/dev/null || true; rm -f "$d2"/run-97.*
check_ok_out="$("$F" check 2 --pr b true 2>&1)"; check_ok_rc=$?
if [ "$check_ok_rc" -eq 0 ] && printf '%s\n' "$check_ok_out" | grep -q "ALL PASS" && ! printf '%s\n' "$check_ok_out" | grep -q "unbound variable"; then
  ok "check 命令通过且 RETURN 后无 unbound"
else
  bad "check 命令通过且 RETURN 后无 unbound —— rc=${check_ok_rc}，输出: $(printf '%s\n' "$check_ok_out" | tail -1)"
fi
expect_rc   "check 命令失败返回 1" 1 "$F" check 2 --pr b false
expect_grep "diff 指明 PR" "PR「b」" "$F" diff 2 --pr b
echo body > "$T/body.md"
expect_grep "pr 只打印命令且带 --head" "\-\-head" "$F" pr 2 --pr b --title t --body-file "$T/body.md"
expect_grep "cleanup 一个 PR，票保留" "剩余 PR: a" "$F" cleanup 2 --pr b --force
expect_grep "bootstrap 稳定线程测试默认 PR" "ready: 6" "$F" bootstrap 6 --slug stable-a --no-install
expect_grep "bootstrap 稳定线程测试第二 PR" "ready: 6" "$F" bootstrap 6 --slug stable-b --pr b --no-install
expect_rc "第二 PR 首轮自动线程" 4 "$F" run 6 --role implement --pr b --prompt "$T/brief.md" --title b1 --timeout 30
stable_dir="$(dirname "$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/6/run-*.request.json | head -1)")"; stable_before="$(cat "$stable_dir/run-1.thread")"
expect_grep "清理首个 PR" "剩余 PR: b" "$F" cleanup 6 --pr stable-a --force
expect_rc "清理首 PR 后第二 PR 续跑" 4 "$F" run 6 --role implement --pr b --prompt "$T/brief.md" --title b2 --timeout 30
[ "$stable_before" = "$(cat "$stable_dir/run-2.thread")" ] && ok "清理默认 PR 后自动线程名保持稳定" || bad "自动线程名漂移"
expect_grep "登记脏检出 here cleanup 测试" "PR「here」" "$F" here 31
printf 'dirty\ncontent must stay\n' > "$T/proj/app/here-dirty.tmp"; here_dirty_sha="$(git hash-object "$T/proj/app/here-dirty.tmp")"
expect_grep "脏检出 here cleanup 只删登记" "已删登记" "$F" cleanup 31 --force
[ "$here_dirty_sha" = "$(git hash-object "$T/proj/app/here-dirty.tmp" 2>/dev/null)" ] && ok "here cleanup 保留脏文件完整内容" || bad "here cleanup 改写了脏文件"
here31_meta="$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/31/meta.json' -print -quit)"
python3 -c 'import json,sys; assert "here" not in (json.load(open(sys.argv[1])).get("prs") or {})' "$here31_meta" && ok "here cleanup 从 meta 删除登记" || bad "here cleanup 遗留 meta 登记"
rm -f "$T/proj/app/here-dirty.tmp"
expect_grep "cleanup 占用测试 PR A" "ready: 40" "$F" bootstrap 40 --slug cleanup-active-a --pr a --no-install
expect_grep "cleanup 占用测试 PR B" "ready: 40" "$F" bootstrap 40 --slug cleanup-active-b --pr b --no-install
cleanup40_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/40/meta.json' -print -quit)")"
start_fixture_hold "$cleanup40_dir/hold-shared-pr"; cleanup40_pid=$fixture_pid
make_hold_fixture "$cleanup40_dir" shared-pr 301 "$cleanup40_pid" a implement
make_hold_fixture "$cleanup40_dir" shared-pr 302 "$cleanup40_pid" b implement
rm -f "$cleanup40_dir/hold-shared-pr/queue/run-301.request.json"; printf '{"run":"run-301"}' > "$cleanup40_dir/hold-shared-pr/active.json"
cleanup40_a="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["prs"]["a"]["worktree"])' "$cleanup40_dir/meta.json")"
cleanup40_b="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["prs"]["b"]["worktree"])' "$cleanup40_dir/meta.json")"
cleanup_a_out="$("$F" cleanup 40 --pr a --force 2>&1)"; cleanup_a_rc=$?
if [ "$cleanup_a_rc" -ne 0 ] && printf '%s' "$cleanup_a_out" | grep -q 'run-301: RUNNING' && [ -d "$cleanup40_a" ] && kill -0 "$cleanup40_pid" 2>/dev/null; then ok "cleanup 目标 PR 有 RUNNING 轮时拒绝且保留状态"; else bad "cleanup RUNNING 拒绝" "rc=$cleanup_a_rc"; fi
cleanup_b_out="$("$F" cleanup 40 --pr b --force 2>&1)"; cleanup_b_rc=$?
if [ "$cleanup_b_rc" -ne 0 ] && printf '%s' "$cleanup_b_out" | grep -q 'run-302: QUEUED' && [ -f "$cleanup40_dir/hold-shared-pr/queue/run-302.request.json" ] && kill -0 "$cleanup40_pid" 2>/dev/null; then ok "cleanup 目标 PR 有 QUEUED 轮时拒绝且不取消"; else bad "cleanup QUEUED 拒绝" "rc=$cleanup_b_rc"; fi
printf 0 > "$cleanup40_dir/run-301.rc"; rm -f "$cleanup40_dir/run-301.pid" "$cleanup40_dir/hold-shared-pr/active.json"
rm -f "$T/cleanup-lock.ready" "$T/cleanup-lock.release"; FOREMAN_SELFTEST_LOCK_READY="$T/cleanup-lock.ready" FOREMAN_SELFTEST_LOCK_RELEASE="$T/cleanup-lock.release" "$F" cleanup 40 --pr a --force > "$T/cleanup40-a.out" 2>&1 & cleanup40_cli=$!
for _ in $(seq 1 100); do [ -f "$T/cleanup-lock.ready" ] && break; sleep 0.02; done
"$F" run 40 --role implement --pr a --prompt "$T/brief.md" --title blocked-by-cleanup --timeout 30 > "$T/cleanup40-run.out" 2>&1 & cleanup40_run_cli=$!
sleep 1; run_was_blocked=0; kill -0 "$cleanup40_run_cli" 2>/dev/null && run_was_blocked=1
: > "$T/cleanup-lock.release"; wait "$cleanup40_cli"; cleanup40_rc=$?; wait "$cleanup40_run_cli"; cleanup40_run_rc=$?
if [ "$cleanup40_rc" -eq 0 ] && [ "$run_was_blocked" -eq 1 ] && [ "$cleanup40_run_rc" -ne 0 ] && grep -q '没有名为 a 的 PR' "$T/cleanup40-run.out"; then ok "cleanup 全程持锁，run 阻塞后因 PR 已删被拒"; else bad "cleanup 全程持锁"; fi
if [ ! -d "$cleanup40_a" ] && [ -d "$cleanup40_b" ] && kill -0 "$cleanup40_pid" 2>/dev/null && [ -f "$cleanup40_dir/hold-shared-pr/queue/run-302.request.json" ] && python3 -c 'import json,sys; assert "a" not in json.load(open(sys.argv[1]))["prs"]' "$cleanup40_dir/meta.json"; then ok "cleanup 目标 PR 无轮次时成功且保留另一 PR 队列与 hold"; else bad "cleanup 误动另一 PR hold"; fi
expect_grep "release 明确取消 PR B 排队轮" "已丢弃 run #302" "$F" release 40 --thread shared-pr
expect_rc "最后一个存活 hold 属其它 PR 时 cleanup 仍成功" 0 "$F" cleanup 40 --pr b --force
rm -rf "$cleanup40_dir/hold-shared-pr"; rm -f "$cleanup40_dir"/run-301.* "$cleanup40_dir"/run-302.*
git clone -q --bare "$T/bare" "$T/discard-private.git"; git clone -q "$T/discard-private.git" "$T/proj/discard-app"
expect_grep "私有远程 bootstrap 丢弃分支测试" "ready: 30" bash -c "cd '$T/proj/discard-app' && '$F' bootstrap 30 --slug discard-private --no-install"
wt3="$T/proj/discard-app/.claude/worktrees/foreman-30"; echo discard > "$wt3/x"; git -C "$wt3" add x; git -C "$wt3" -c user.email=t@t -c user.name=t commit -q -m discard
discard_branch="$(git -C "$wt3" branch --show-current)"; mv "$T/discard-private.git" "$T/discard-private.offline"
expect_grep "cleanup --discard-unpushed 不 fetch 且打印已清理" "已清理" bash -c "cd '$T/proj/discard-app' && '$F' cleanup 30 --force --discard-unpushed"
if git -C "$T/proj/discard-app" show-ref --verify --quiet "refs/heads/$discard_branch"; then bad "discard 后本地分支仍存在"; else ok "discard 后本地分支已 -D"; fi
mv "$T/discard-private.offline" "$T/discard-private.git"
expect_grep "bootstrap 已合入 base 测试" "ready: 4" "$F" bootstrap 4 --slug merged --no-install
wt4="$T/proj/app/.claude/worktrees/foreman-4"; echo merged > "$wt4/y"; git -C "$wt4" add y; git -C "$wt4" -c user.email=t@t -c user.name=t commit -q -m merged
git -C "$T/proj/app" -c user.email=t@t -c user.name=t merge --no-ff "$(git -C "$wt4" branch --show-current)" -m merged >/dev/null; git -C "$T/proj/app" push -q origin main
expect_grep "已合入 base 的未推送分支允许 cleanup" "已清理" "$F" cleanup 4 --force
echo "== 调研线程 / --writable =="
mkdir -p "$T/deliver"
expect_rc   "run --role research --writable（假 codex）" 4 "$F" run 2 --pr a --role research --writable "$T/deliver" --prompt "$T/brief.md" --title "调研" --timeout 30
req3="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/2/run-*.request.json 2>/dev/null | head -1)"
[ -n "$req3" ] && python3 - "$req3" "$T/deliver" <<'PY' && ok "调研请求：可写根含交付目录、沙箱 workspace-write" || bad "调研请求：可写根 / 沙箱"
import json,sys,os
r=json.load(open(sys.argv[1])); ov=dict(r["config_overrides"]); roots=json.loads(ov["sandbox_workspace_write.writable_roots"])
assert r["sandbox"]=="workspace-write", r["sandbox"]
assert any(os.path.realpath(x)==os.path.realpath(sys.argv[2]) for x in roots), roots
PY
expect_grep "threads 记下 research 线程" "research" "$F" threads 2
mkdir -p "$T/evidence"
expect_rc   "run --role accept --writable（假 codex）" 4 "$F" run 2 --pr a --role accept --writable "$T/evidence" --prompt "$T/brief.md" --title "验收" --timeout 30
expect_grep "threads 记下 accept 线程" "accept" "$F" threads 2
python3 - "$FOREMAN_HOME/config.toml" <<'PY'
import sys; p=sys.argv[1]; s=open(p).read(); assert "[roles.accept]\n" in s; open(p,'w').write(s.replace("[roles.accept]\n","[roles.accept]\nfull_access = true\n",1))
PY
expect_rc   "accept 角色配置 full_access 后续跑（假 codex）" 4 "$F" run 2 --pr a --role accept --writable "$T/evidence" --prompt "$T/brief.md" --title "验收-完全权限" --timeout 30
req_fa="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/2/run-*.request.json 2>/dev/null | head -1)"
[ -n "$req_fa" ] && python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["sandbox"]=="danger-full-access" and r["approval_policy"]=="never", (r["sandbox"], r["approval_policy"])' "$req_fa" && grep -q 'roles.accept' "${req_fa%.request.json}.full-access" && ok "角色配置 full_access：codex 无沙箱无审批并留痕" || bad "角色配置 full_access 未生效或未留痕"
expect_rc   "--full-access 经常驻执行体跑完整轮（假 codex app-server）" 0 env FOREMAN_FAKE_TURN=1 FOREMAN_DOCTOR_FAKE=1 FOREMAN_DOCTOR_ARGV_LOG="$T/fullturn.argv" "$F" run 2 --pr a --role implement --thread fullturn --full-access "用户明确要求完全权限" --prompt "$T/brief.md" --title "完全权限-跑完" --timeout 30
fullturn_dir="$(dirname "$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/2/hold-fullturn/hold.json 2>/dev/null | head -1)")"
python3 - "$fullturn_dir/hold.json" "$(dirname "$fullturn_dir")" <<'PY' && ok "hold.json 带 user_explicitly_approved_full_access 与 full_access_reason，轮次不是 not_started / rc 3" || bad "完全权限轮次没跑起来或 hold.json 缺字段"
import glob, json, sys
h = json.load(open(sys.argv[1]))
assert h["sandbox"] == "danger-full-access" and h.get("user_explicitly_approved_full_access") is True and h.get("full_access_reason"), h
newest = max(glob.glob(sys.argv[2] + "/run-*.jsonl"), key=lambda f: int(f.rsplit("run-", 1)[1].split(".")[0]))
sums = [json.loads(l) for l in open(newest) if '"turn_summary"' in l]
assert sums and sums[-1].get("status") != "not_started" and sums[-1].get("rc") != 3, sums
PY
expect_rc   "释放 --full-access 常驻执行体" 0 "$F" release 2 --thread fullturn
expect_rc   "未配 full_access 的角色不受影响（假 codex）" 4 "$F" run 2 --pr a --role research --writable "$T/deliver" --prompt "$T/brief.md" --title "调研-对照" --timeout 30
req_nofa="$(ls -t "$FOREMAN_HOME"/projects/proj/issues/*/2/run-*.request.json 2>/dev/null | head -1)"
[ -n "$req_nofa" ] && python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["sandbox"]=="workspace-write", r["sandbox"]' "$req_nofa" && [ ! -e "${req_nofa%.request.json}.full-access" ] && ok "未配 full_access 的角色仍是 workspace-write" || bad "full_access 串到了别的角色"
python3 - "$FOREMAN_HOME/config.toml" <<'PY'
import sys; p=sys.argv[1]; s=open(p).read(); open(p,'w').write(s.replace("[roles.accept]\nfull_access = true\n","[roles.accept]\nfull_access = \"maybe\"\n",1))
PY
expect_grep "full_access 非布尔值被拒" "full_access 只能是 true 或 false" "$F" run 2 --pr a --role accept --writable "$T/evidence" --prompt "$T/brief.md" --title "验收-坏值" --timeout 30
python3 - "$FOREMAN_HOME/config.toml" <<'PY'
import sys; p=sys.argv[1]; s=open(p).read(); open(p,'w').write(s.replace("[roles.accept]\nfull_access = \"maybe\"\n","[roles.accept]\n",1))
PY
expect_grep "DEAD TOCTOU 测试登记" "PR「here」" "$F" here 41
toctou_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/41/meta.json' -print -quit)")"; start_fixture_hold "$toctou_dir/hold-toctou"; toctou_pid=$fixture_pid
make_hold_fixture "$toctou_dir" toctou 12 "$toctou_pid" here implement; rm -f "$toctou_dir/hold-toctou/queue/run-12.request.json" "$toctou_dir/hold-toctou/active.json"
mkfifo "$toctou_dir/hold-toctou/active.json"; "$F" status 41 > "$T/toctou-status.out" 2>&1 & toctou_status_pid=$!
sleep 1; printf 0 > "$toctou_dir/run-12.rc"; printf '{"run":"run-13"}' > "$toctou_dir/hold-toctou/active.json"; wait "$toctou_status_pid"
toctou_line="$(grep 'run#12' "$T/toctou-status.out" | head -1)"; case " $toctou_line " in *" DONE "*) ok "active 读取期间落 rc 不误判 DEAD" ;; *) bad "DEAD TOCTOU 重读完成标记" "$toctou_line" ;; esac
kill "$toctou_pid" 2>/dev/null; wait "$toctou_pid" 2>/dev/null || true; rm -rf "$toctou_dir/hold-toctou"; rm -f "$toctou_dir"/run-12.*
expect_grep "DEAD TOCTOU 测试清理" "已删登记" "$F" cleanup 41 --force
expect_grep "旧执行体 active 推断测试登记" "PR「here」" "$F" here 46
active46_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/46/meta.json' -print -quit)")"; start_fixture_hold "$active46_dir/hold-legacy-active"; active46_pid=$fixture_pid
make_hold_fixture "$active46_dir" legacy-active 10 "$active46_pid" here implement; rm -f "$active46_dir/hold-legacy-active/queue/run-10.request.json"; printf 0 > "$active46_dir/run-10.rc"
make_hold_fixture "$active46_dir" legacy-active 11 "$active46_pid" here implement; rm -f "$active46_dir/hold-legacy-active/queue/run-11.request.json"
make_hold_fixture "$active46_dir" legacy-active 12 "$active46_pid" here implement; rm -f "$active46_dir/hold-legacy-active/active.json"
active46="$(FOREMAN_SELFTEST=1 "$F" __hold_active_run "$active46_dir" "$active46_dir/hold-legacy-active" 2>/dev/null)"
[ "$active46" = run-11 ] && ok "无 active 时排除历史 rc 与未来 queue，选当前活动轮" || bad "旧执行体 active 推断" "$active46"
kill "$active46_pid" 2>/dev/null; wait "$active46_pid" 2>/dev/null || true; rm -rf "$active46_dir/hold-legacy-active"; rm -f "$active46_dir"/run-10.* "$active46_dir"/run-11.* "$active46_dir"/run-12.*
expect_grep "旧执行体 active 推断测试清理" "已删登记" "$F" cleanup 46 --force
# 等待登记覆盖指定轮次；登记建立在 wait 完成目标枚举之后。
wait_for_target() {
  for _ in $(seq 1 100); do
    python3 "$SKILL_DIR/scripts/watch.py" covered "$FOREMAN_HOME" proj "$(basename "$T")--bare" "$1" run "$2" && return 0
    sleep .1
  done
  return 1
}
expect_grep "wait 摘要隔离测试登记" "PR「here」" "$F" here 42
wait42_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/42/meta.json' -print -quit)")"
start_fixture_hold "$wait42_dir/hold-done-no-log"; wait42_done_pid=$fixture_pid; start_fixture_hold "$wait42_dir/hold-still-running"; wait42_running_pid=$fixture_pid
make_hold_fixture "$wait42_dir" done-no-log 21 "$wait42_done_pid" here implement; rm -f "$wait42_dir/hold-done-no-log/queue/run-21.request.json"; printf '{"run":"run-21"}' > "$wait42_dir/hold-done-no-log/active.json"
make_hold_fixture "$wait42_dir" still-running 22 "$wait42_running_pid" here implement; rm -f "$wait42_dir/hold-still-running/queue/run-22.request.json"; printf '{"run":"run-22"}' > "$wait42_dir/hold-still-running/active.json"
( { wait_for_target 42 21 || { kill "$wait42_done_pid" 2>/dev/null; exit 1; }; }; printf 1 > "$wait42_dir/run-21.rc" && kill "$wait42_done_pid" 2>/dev/null ) & wait42_signal=$!
wait42_out="$("$F" wait 42 --timeout 5 --interval 1 2>&1)"; wait42_rc=$?
wait "$wait42_signal" || bad "wait 42 登记超时"
if [ "$wait42_rc" -eq 2 ] && printf '%s\n' "$wait42_out" | grep -q '^== 42 run#21 ' && printf '%s\n' "$wait42_out" | grep -q '^== 42 run#22 ' && printf '%s\n' "$wait42_out" | grep -q '无日志，跳过摘要'; then ok "wait 缺日志摘要不覆盖 rc=2 且全表保留"; else bad "wait 摘要 die 隔离" "rc=${wait42_rc}，尾行: $(printf '%s\n' "$wait42_out" | tail -1)"; fi
if [ "$wait42_rc" -eq 2 ] && printf '%s\n' "$wait42_out" | grep -q '^⚠ 42 run#21 结束 rc=1 模型侧失败 用时 ' && printf '%s\n' "$wait42_out" | grep -q '^== ⛔/⚠ 异常结束 ==$' && printf '%s\n' "$wait42_out" | grep -q '^== ✅ 正常完成 ==$' && printf '%s\n' "$wait42_out" | grep -q '^== 仍在跑 ==$' && printf '%s\n' "$wait42_out" | grep -q '^==> 正常完成 0 / 异常结束 1 / 仍在跑 1 / 提问 0$'; then ok "wait 超时区分 rc 非零异常结束与仍在跑"; else bad "wait 超时分组汇总" "$wait42_out"; fi
kill "$wait42_running_pid" 2>/dev/null; wait "$wait42_done_pid" 2>/dev/null || true; wait "$wait42_running_pid" 2>/dev/null || true
rm -rf "$wait42_dir/hold-done-no-log" "$wait42_dir/hold-still-running"; rm -f "$wait42_dir"/run-21.* "$wait42_dir"/run-22.*
expect_grep "wait 摘要隔离测试清理" "已删登记" "$F" cleanup 42 --force
expect_grep "wait 取消尾轮测试登记" "PR「here」" "$F" here 43
wait43_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/43/meta.json' -print -quit)")"; start_fixture_hold "$wait43_dir/hold-cancel-tail"; wait43_pid=$fixture_pid
make_hold_fixture "$wait43_dir" cancel-tail 1 "$wait43_pid" here implement; rm -f "$wait43_dir/hold-cancel-tail/queue/run-1.request.json"; printf '{"run":"run-1"}' > "$wait43_dir/hold-cancel-tail/active.json"
make_hold_fixture "$wait43_dir" cancel-tail 2 "$wait43_pid" here implement; rm -f "$wait43_dir/hold-cancel-tail/queue/run-2.request.json" "$wait43_dir/run-2.pid"; printf 130 > "$wait43_dir/run-2.rc"; printf '已取消尾轮' > "$wait43_dir/run-2.cancelled"
wait43_out="$("$F" wait 43 --timeout 1 --interval 1 --no-report 2>&1)"; wait43_rc=$?
if [ "$wait43_rc" -eq 2 ] && printf '%s\n' "$wait43_out" | grep -q '^== 43 run#1 .*RUNNING' && printf '%s\n' "$wait43_out" | grep -q '^== 43 run#2 CANCELLED'; then ok "wait 显示取消尾轮且继续等活动旧轮"; else bad "wait 被 CANCELLED 尾轮提前收敛" "rc=$wait43_rc"; fi
kill "$wait43_pid" 2>/dev/null; wait "$wait43_pid" 2>/dev/null || true; rm -rf "$wait43_dir/hold-cancel-tail"; rm -f "$wait43_dir"/run-1.* "$wait43_dir"/run-2.*
expect_grep "wait 取消尾轮测试清理" "已删登记" "$F" cleanup 43 --force
expect_grep "wait 超时事件尾测试登记" "PR「here」" "$F" here 49
wait49_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/49/meta.json' -print -quit)")"; start_fixture_hold "$wait49_dir/hold-implement"; wait49_pid=$fixture_pid
printf 'implement' > "$wait49_dir/run-1.thread"; printf 'implement' > "$wait49_dir/run-1.role"; printf 'codex' > "$wait49_dir/run-1.engine"; printf 'here' > "$wait49_dir/run-1.pr"
printf '%s' "$wait49_pid" > "$wait49_dir/run-1.pid"; printf '%s' "$(date +%s)" > "$wait49_dir/run-1.started"; printf 30 > "$wait49_dir/run-1.timeout"; : > "$wait49_dir/run-1.argv"
printf '%s\n' '{"_fleet":"thread","threadId":"wait-tail"}' '{"method":"item/completed","params":{"item":{"id":"msg-tail","type":"agentMessage","text":"timeout-tail-marker"}}}' > "$wait49_dir/run-1.jsonl"
wait49_out="$("$F" wait 49 --timeout 1 --interval 1 --progress 0 --no-report 2>&1)"; wait49_rc=$?
if [ "$wait49_rc" -eq 2 ] && printf '%s\n' "$wait49_out" | grep -q 'wait 超时事件尾' && printf '%s\n' "$wait49_out" | grep -q 'timeout-tail-marker'; then ok "wait 超时 rc=2 附事件尾"; else bad "wait 超时事件尾" "rc=$wait49_rc $wait49_out"; fi
kill "$wait49_pid" 2>/dev/null; wait "$wait49_pid" 2>/dev/null || true; rm -f "$wait49_dir"/run-1.*
expect_grep "wait 正常结束测试登记" "PR「here」" "$F" here 50
wait50_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/50/meta.json' -print -quit)")"; start_fixture_hold "$wait50_dir/hold-implement"; wait50_pid=$fixture_pid
printf 'implement' > "$wait50_dir/run-1.thread"; printf 'implement' > "$wait50_dir/run-1.role"; printf 'codex' > "$wait50_dir/run-1.engine"; printf 'here' > "$wait50_dir/run-1.pr"
printf '%s' "$wait50_pid" > "$wait50_dir/run-1.pid"; printf '%s' "$(date +%s)" > "$wait50_dir/run-1.started"; printf 30 > "$wait50_dir/run-1.timeout"; : > "$wait50_dir/run-1.argv"; printf '%s\n' '{"_fleet":"thread","threadId":"wait-done"}' > "$wait50_dir/run-1.jsonl"
( { wait_for_target 50 1 || { kill "$wait50_pid" 2>/dev/null; exit 1; }; }; printf 0 > "$wait50_dir/run-1.rc" && kill "$wait50_pid" 2>/dev/null ) & wait50_signal=$!
wait50_out="$("$F" wait 50 --timeout 10 --interval 1 --progress 0 --no-report 2>&1)"; wait50_rc=$?
wait "$wait50_signal" || bad "wait 50 登记超时"
if [ "$wait50_rc" -eq 0 ] && printf '%s\n' "$wait50_out" | grep -q '结束 rc=0'; then ok "wait 正常结束 rc=0 不受影响"; else bad "wait 正常结束" "rc=$wait50_rc $wait50_out"; fi
if [ "$wait50_rc" -eq 0 ] && [ "$(printf '%s\n' "$wait50_out" | grep -c '^✅ 50 run#1 结束 rc=0 用时 ')" -eq 1 ]; then ok "wait DONE 专用行只输出一次且不受 --progress 0 影响"; else bad "wait DONE 专用行" "$wait50_out"; fi
wait "$wait50_pid" 2>/dev/null || true; rm -f "$wait50_dir"/run-1.*
expect_grep "wait 多线程集中输出测试登记" "PR「here」" "$F" here 51
wait51_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/51/meta.json' -print -quit)")"; start_fixture_hold "$wait51_dir/hold-a-fast"; wait51_pid=$fixture_pid
make_hold_fixture "$wait51_dir" a-fast 1 "$wait51_pid" here implement; rm -f "$wait51_dir/hold-a-fast/queue/run-1.request.json"; printf '{"run":"run-1"}' > "$wait51_dir/hold-a-fast/active.json"
start_fixture_hold "$wait51_dir/hold-z-slow"; wait51_slow_pid=$fixture_pid
make_hold_fixture "$wait51_dir" z-slow 2 "$wait51_slow_pid" here implement; rm -f "$wait51_dir/hold-z-slow/queue/run-2.request.json"; printf '{"run":"run-2"}' > "$wait51_dir/hold-z-slow/active.json"
printf 60 > "$wait51_dir/run-1.timeout"; printf 60 > "$wait51_dir/run-2.timeout"
python3 - "$wait51_dir/run-1.jsonl" "$wait51_dir/run-2.jsonl" <<'PY2'
import json,sys,time
stamp=int(time.time()*1000)
with open(sys.argv[1],"w") as f: f.write(json.dumps({"_fleet":"thread","threadId":"fast","_at":stamp})+"\n")
with open(sys.argv[2],"w") as f:
    f.write(json.dumps({"_fleet":"thread","threadId":"slow","_at":stamp})+"\n")
    row=json.dumps({"method":"selftest/noop","params":{},"_at":stamp})+"\n"
    f.write(row*120000)
PY2
# 两份初始进展快照都已建立后再注入同一批事件，避免慢机器把其中一条算进基线。
wait51_timed="$( ( "$F" wait 51 --timeout 3 --interval 1 --progress 1 --no-report 2>&1 || true ) | python3 -c '
import json,sys,time
for line in sys.stdin:
    print(f"{time.monotonic():.6f}\t{line.rstrip()}",flush=True)
    if line.startswith("==> 等待 "):
        stamp=int(time.time()*1000)
        for path,text in zip(sys.argv[1:],("fast-progress","slow-progress")):
            with open(path,"a") as f: f.write(json.dumps({"method":"item/completed","params":{"item":{"id":text,"type":"agentMessage","text":text}},"_at":stamp})+"\n")
' "$wait51_dir/run-1.jsonl" "$wait51_dir/run-2.jsonl" )"
if printf '%s\n' "$wait51_timed" | python3 -c 'import sys
rows=[line.rstrip().split("\t",1) for line in sys.stdin if "进展 51 run#" in line]
assert len(rows)>=2, rows
pair=rows[:2]; assert "run#1" in pair[0][1] and "run#2" in pair[1][1], pair
assert float(pair[1][0])-float(pair[0][0]) < .2, pair'; then ok "wait 同周期先解析全部线程再集中输出"; else bad "wait 多线程进展未集中" "$wait51_timed"; fi
kill "$wait51_slow_pid" "$wait51_pid" 2>/dev/null; wait "$wait51_pid" 2>/dev/null || true; rm -rf "$wait51_dir/hold-a-fast" "$wait51_dir/hold-z-slow"; rm -f "$wait51_dir"/run-1.* "$wait51_dir"/run-2.*
expect_grep "wait 多线程集中输出测试清理" "已删登记" "$F" cleanup 51 --force
expect_grep "旧轮 closeout 测试登记" "PR「here」" "$F" here 44
old44_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/44/meta.json' -print -quit)")"; make_hold_fixture "$old44_dir" implement 1 999999 here implement
rm -f "$old44_dir/run-1.pr" "$old44_dir/hold-implement/queue/run-1.request.json"
expect_rc "旧轮缺 .pr 时 closeout 续 implement" 4 "$F" run 44 --closeout --prompt "$T/brief.md" --title old-closeout --timeout 30
old44_latest="$(ls -t "$old44_dir"/run-*.request.json | head -1)"; [ "$(cat "${old44_latest%.request.json}.thread")" = implement ] && ok "旧轮 closeout 线程归属回退 default PR" || bad "旧轮 closeout 未续 implement"
rm -rf "$old44_dir/hold-implement"; rm -f "$old44_dir"/run-*; expect_grep "旧轮 closeout 测试清理" "已删登记" "$F" cleanup 44 --force
expect_grep "旧轮 cleanup 测试登记" "PR「here」" "$F" here 45
old45_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/45/meta.json' -print -quit)")"; start_fixture_hold "$old45_dir/hold-implement"; old45_pid=$fixture_pid
make_hold_fixture "$old45_dir" implement 1 "$old45_pid" here implement; rm -f "$old45_dir/run-1.pr"
expect_grep "旧轮缺 .pr 时 cleanup 按 default PR 拒绝排队轮" "run-1: QUEUED" "$F" cleanup 45 --force
expect_grep "旧轮 cleanup 前显式 release" "已丢弃 run #1" "$F" release 45 --thread implement
expect_grep "旧轮 release 后 cleanup 成功" "已删登记" "$F" cleanup 45 --force
if [ -f "$old45_dir/run-1.cancelled" ] && ! kill -0 "$old45_pid" 2>/dev/null; then ok "旧轮 cleanup 按 default PR 识别 hold"; else bad "旧轮 cleanup 漏释放 hold"; fi
if [ -n "$req3" ]; then
  d2="$(dirname "$req3")"; start_fixture_hold "$d2/hold-implement"; sp=$fixture_pid
  printf 'a' > "$d2/run-99.pr"; printf 'implement' > "$d2/run-99.thread"; printf '%s' "$sp" > "$d2/run-99.pid"; : > "$d2/run-99.argv"
  expect_grep "同一 PR 另一条线程在跑时 run 被拒" "只准一条线程" "$F" run 2 --pr a --role accept --prompt "$T/brief.md" --title x --timeout 30
  expect_grep "同一 PR 另一条线程在跑时 review 被拒" "只准一条线程" "$F" review 2 --pr a --title x --timeout 30
  start_fixture_hold "$d2/hold-stale"; stale_pid=$fixture_pid
  make_hold_fixture "$d2" stale 197 "$stale_pid" a implement; rm -f "$d2/hold-stale/queue/run-197.request.json"
  stale_line="$("$F" status 2 | grep 'run#197' | head -1)"
  case " $stale_line " in *" RUNNING "*) ok "bridge 存活且 active 缺失的交接窗口仍为 RUNNING" ;; *) bad "交接窗口被误判 DEAD" "$stale_line" ;; esac
  make_hold_fixture "$d2" stale 198 "$stale_pid" a implement; rm -f "$d2/hold-stale/queue/run-198.request.json"
  printf '{"run":"run-199"}' > "$d2/hold-stale/active.json"
  stale_line="$("$F" status 2 | grep 'run#198' | head -1)"
  case " $stale_line " in *" DEAD "*) ok "active 指向更大轮次时旧轮精确判 DEAD" ;; *) bad "旧轮未判 DEAD" "$stale_line" ;; esac
  make_hold_fixture "$d2" stale 200 "$stale_pid" a implement; rm -f "$d2/hold-stale/queue/run-200.request.json"
  printf '{"run":"run-199"}' > "$d2/hold-stale/active.json"
  stale_line="$("$F" status 2 | grep 'run#200' | head -1)"
  case " $stale_line " in *" RUNNING "*) ok "active 指向更小轮次时当前轮仍为 RUNNING" ;; *) bad "较小 active 误杀当前轮" "$stale_line" ;; esac
  kill "$stale_pid"
  rm -rf "$d2/hold-stale" "$d2"/run-197.* "$d2"/run-198.* "$d2"/run-200.*
  rm -f "$d2"/run-99.*
  nn=1; while [ -f "$d2/run-$nn.argv" ] || [ -f "$d2/run-$nn.jsonl" ]; do nn=$((nn+1)); done
  printf 'implement' > "$d2/run-$nn.thread"; printf '%s' "$sp" > "$d2/run-$nn.pid"; : > "$d2/run-$nn.argv"
  mkdir -p "$d2/hold-implement/queue"; : > "$d2/hold-implement/queue/run-$nn.request.json"
  old_started=$(( $(date +%s) - 65 )); printf '%s' "$old_started" > "$d2/run-$nn.started"
  expect_grep "wait 把 QUEUED 轮次当在跑" "等待 1 个会话" "$F" wait 2 --timeout 1 --no-report
  queued_elapsed="$($F status 2 | awk -v n="run#$nn" '$2==n {print $7}')"
  rm -f "$d2/hold-implement/queue/run-$nn.request.json"; printf '{"run":"run-%s"}' "$nn" > "$d2/hold-implement/active.json"
  running_elapsed="$($F status 2 | awk -v n="run#$nn" '$2==n {print $7}')"
  elapsed_seconds() { case "$1" in *m*s) printf '%s' "$1" | awk -F'm|s' '{print $1*60+$2}' ;; *) return 1 ;; esac; }
  qsec="$(elapsed_seconds "$queued_elapsed")"; rsec="$(elapsed_seconds "$running_elapsed")"
  if [ "$rsec" -ge "$qsec" ] && [ "$(cat "$d2/run-$nn.started")" = "$old_started" ]; then ok "QUEUED→RUNNING 主用时沿用派发时间不归零"; else bad "QUEUED→RUNNING 用时归零"; fi
  rm -f "$d2/hold-implement/active.json"
  start_fixture_hold "$d2/hold-parallel"; parallel_pid=$fixture_pid
  printf 'a' > "$d2/run-96.pr"; printf 'parallel' > "$d2/run-96.thread"; printf '%s' "$parallel_pid" > "$d2/run-96.pid"; : > "$d2/run-96.argv"
  expect_grep "wait 等票下全部线程" "等待 2 个会话" "$F" wait 2 --timeout 1 --no-report
  kill "$parallel_pid"; rm -f "$d2"/run-96.*
  printf '%s' "$sp" > "$d2/review-96.pid"; : > "$d2/review-96.argv"
  expect_grep "wait 收入无 thread 文件的运行中 review" "等待 2 个会话" "$F" wait 2 --timeout 1 --no-report
  rm -f "$d2"/review-96.*
  rm -f "$d2/hold-implement/active.json"; printf '{"questions":[{"id":"q1","text":"用哪张任务？"}]}' > "$d2/run-$nn.questions.json"
  expect_rc "wait 遇到提问返回 3" 3 "$F" wait 2 --timeout 30 --no-report
  expect_grep "wait 遇到提问首行给票、线程和摘要" "WAITING：票 2 / 线程 implement / 用哪张任务" "$F" wait 2 --timeout 30 --no-report
  rm -f "$d2/run-$nn.questions.json"
  d1="$(dirname "$req")"; start_fixture_hold "$d1/hold-implement"; wait_other_pid=$fixture_pid
  printf 'implement' > "$d1/run-95.thread"; printf '%s' "$wait_other_pid" > "$d1/run-95.pid"; : > "$d1/run-95.argv"; printf '{"questions":[{"text":"无关票问题"}]}' > "$d1/run-95.questions.json"
  expect_rc "wait 指定票不受无关票 WAITING 影响" 2 "$F" wait 2 --timeout 1 --no-report
  wait_all_out="$($F wait --timeout 1 --no-report 2>&1)"; wait_all_rc=$?
  if [ "$wait_all_rc" = 3 ] && printf '%s' "$wait_all_out" | grep -q '^== 1 ' && printf '%s' "$wait_all_out" | grep -q '^== 2 '; then ok "wait 全票 WAITING 返回前照常打印全表"; else bad "wait 全票 WAITING 全表"; fi
  kill "$wait_other_pid"; rm -f "$d1"/run-95.*
  rm -rf "$d2/run-$nn".*
  kill "$sp" 2>/dev/null; rm -f "$d2"/run-99.*
  wtb="$(ls -t "$d2"/run-*.wt-before 2>/dev/null | head -1)"
  if [ -n "$wtb" ]; then
    nn="$(basename "$wtb" .wt-before)"; nn="${nn#run-}"; wt2="$T/proj/app/.claude/worktrees/foreman-2"
    echo dirty > "$wt2/dirty.txt"
    expect_grep "只看不改的角色改了 worktree 被标出" "工作树有改动，需人工判" "$F" report 2 "$nn"
    : > "$d2/run-97.jsonl"; printf '{"_fleet":"thread","threadId":"t"}\n' > "$d2/run-97.jsonl"; : > "$d2/run-97.stderr"; : > "$d2/run-97.last.md"
    start_fixture_hold "$d2/hold-accept"; accept_pid=$fixture_pid
    printf 'accept' > "$d2/run-97.thread"; printf 'accept' > "$d2/run-97.role"; printf 'a' > "$d2/run-97.pr"; printf '%s' "$accept_pid" > "$d2/run-97.pid"; : > "$d2/run-97.argv"; cp "$wtb" "$d2/run-97.wt-before"
    (wait_for_target 2 97 && printf 0 > "$d2/run-97.rc" && rm -f "$d2/run-97.pid") & wait97_signal=$!
    expect_grep "wait 摘要经过工作树 porcelain 探针" "工作树有改动，需人工判" "$F" wait 2 --timeout 10 --interval 1
    wait "$wait97_signal" || bad "wait 97 登记超时"
    kill "$accept_pid"; wait "$accept_pid" 2>/dev/null || true; rm -f "$d2"/run-97.*
    rm -f "$wt2/dirty.txt"
  else bad "只看不改的角色起跑前没记 wt-before"; fi
fi
echo "== 引导通道 =="
if [ -n "$req" ]; then
  sd="$(dirname "$req")"
  start_fixture_hold "$sd/hold-implement"; steer_pid=$fixture_pid
  mkdir -p "$sd/hold-implement/queue"
  printf '%s' "$steer_pid" > "$sd/hold-implement/bridge.pid"
  printf '%s' "$steer_pid" > "$sd/hold-implement/steer.pid"
  cp "$req" "$sd/run-70.request.json"
  cp "${req%.request.json}.prompt.md" "$sd/run-70.prompt.md"
  printf 'implement' > "$sd/run-70.thread"; printf '%s' "$steer_pid" > "$sd/run-70.pid"; : > "$sd/run-70.argv"
  "$F" steer 1 "direct-steer-token" >"$T/steer-direct.out" 2>&1 & steer_cli=$!
  for _ in $(seq 1 100); do
    pending="$(find "$sd/hold-implement/steer" -maxdepth 1 -name '*.json' 2>/dev/null | head -1)"
    [ -z "$pending" ] || break
    sleep 0.1
  done
  if [ -n "$pending" ] && python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["text"] == "direct-steer-token"' "$pending"; then
    ok "RUNNING 时 steer 文件落到 hold-implement/steer"
  else bad "RUNNING 时 steer 文件落盘"; fi
  # 给伪造进程补真实格式的回执，让 CLI 正常完成，而非杀掉等待器。
  mkdir -p "$sd/hold-implement/steer/sent"
  [ -z "$pending" ] || python3 - "$pending" <<'PY2'
import json, pathlib, sys
p=pathlib.Path(sys.argv[1]); (p.parent/"sent"/p.name).write_text(json.dumps({"_fleet":"steer", "turnId":"test-turn"})); p.unlink()
PY2
  wait "$steer_cli"; steer_rc=$?
  [ "$steer_rc" = 0 ] && grep -q '已注入 turn test-turn' "$T/steer-direct.out" && ok "steer 成功回执" || bad "steer 成功回执"
  cp "$req" "$sd/run-71.request.json"; cp "${req%.request.json}.prompt.md" "$sd/run-71.prompt.md"
  printf 'implement' > "$sd/run-71.thread"; printf '%s' "$steer_pid" > "$sd/run-71.pid"; : > "$sd/run-71.argv"
  cp "$sd/run-71.request.json" "$sd/hold-implement/queue/run-71.request.json"
  python3 - "$sd/meta.json" <<'PY2'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m["threads"]["implement"]["runs"].append("run-71"); json.dump(m,open(p,"w"))
PY2
  "$F" steer 1 --from-queue 71 >"$T/steer-queue.out" 2>&1 & steer_cli=$!
  pending=""
  for _ in $(seq 1 100); do
    pending="$(find "$sd/hold-implement/steer" -maxdepth 1 -name '*.json' 2>/dev/null | head -1)"
    [ -z "$pending" ] || break
    sleep 0.1
  done
  if [ -n "$pending" ] && [ ! -f "$sd/hold-implement/queue/run-71.request.json" ] && python3 - "$sd" "$pending" <<'PY2'
import json,pathlib,sys
p=pathlib.Path(sys.argv[1]); event=json.load(open(sys.argv[2]))
assert event["fromRun"] == 71 and event["text"] == "task\n", event["text"]
assert not list(p.glob("run-71.*"))
assert "run-71" not in json.load(open(p/"meta.json"))["threads"]["implement"]["runs"]
PY2
  then ok "QUEUED 转引导后 queue 为空、正文完整且账本清理"; else bad "QUEUED 转引导与账本清理"; fi
  [ -z "$pending" ] || python3 - "$pending" <<'PY2'
import json,pathlib,sys
p=pathlib.Path(sys.argv[1]); (p.parent/"sent"/p.name).write_text(json.dumps({"_fleet":"steer", "turnId":"test-turn"})); p.unlink()
PY2
  wait "$steer_cli"
  expect_grep "已拿起轮次拒绝转换" "本来就是你要的效果" "$F" steer 1 --from-queue 70
  rm -f "$sd"/run-70.* "$sd/hold-implement/bridge.pid"
  kill "$steer_pid"; wait "$steer_pid" 2>/dev/null || true
fi
expect_grep "list 能跑" "线程" "$F" list
expect_grep "list here 空分支测试登记" "PR「here」" "$F" here 48
list48_meta="$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/48/meta.json' -print -quit)"
list48_dir="$(dirname "$list48_meta")"
python3 - "$list48_meta" <<'PY2'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m["prs"]["here"]["branch"]=""; m["prs"]["here"]["base"]=""; json.dump(m,open(p,"w"))
PY2
for list48_n in 1 2 3 4 5; do printf '%s\n' '{"_fleet":"thread","threadId":"list-test"}' '{"method":"turn/completed","params":{"turn":{"status":"completed"}}}' > "$list48_dir/run-$list48_n.jsonl"; done
list48_out="$("$F" list)"
list48_row="$(printf '%s\n' "$list48_out" | grep '^48 ' | head -1)"
if printf '%s\n' "$list48_row" | grep -Eq '^48 +— +— +— +aaaaa ' && ! printf '%s\n' "$list48_row" | grep -q '?'; then ok "list 的 here 空分支 / 基线显示 —，引擎列逐轮保留"; else bad "list here 分支 / 引擎列" "$list48_out"; fi
python3 - "$list48_meta" <<'PY2'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m["branch"]="old-branch"; m["base"]="old-base"; m["worktree"]="/old/worktree"
m["prs"]["here"].update({"branch":"new-branch","base":"new-base"}); json.dump(m,open(p,"w"))
PY2
list48_mixed="$("$F" list)"; list48_mixed_row="$(printf '%s\n' "$list48_mixed" | grep '^48 ' | head -1)"
if printf '%s\n' "$list48_mixed_row" | grep -Eq '^48 +new-branch +new-base ' && printf '%s\n' "$list48_mixed" | grep -Eq '^  48 +分支 new-branch +' && ! printf '%s\n' "$list48_mixed" | grep -q 'old-branch'; then ok "list 两张表以新版选中 PR 覆盖旧顶层字段"; else bad "list 新旧账本优先级" "$list48_mixed"; fi
echo "== worktree 回收与跨项目索引 =="
source "$SKILL_DIR/tests/gc_selftest.sh"
gc_caller_dir="$PWD"; gc_selftest; cd "$gc_caller_dir" || exit 1
echo "== 守卫 =="
python3 - "$FOREMAN_HOME/config.toml" <<'PY'
import sys,re; p=sys.argv[1]; s=open(p).read(); s=re.sub(r'(?m)^thread_name = .*$', 'thread_name = "x {ids}"', s); open(p,'w').write(s)
PY
expect_grep "线程名模板缺 {title} 被拒" "thread_name" "$F" run 1 --role implement --prompt "$T/brief.md" --title x --timeout 30
python3 - "$FOREMAN_HOME/config.toml" <<'PY'
import sys,re; p=sys.argv[1]; s=open(p).read(); s=re.sub(r'(?m)^thread_name = .*$', 'thread_name = "foreman {ids}: {title}"', s); open(p,'w').write(s)
PY
ptoml="$FOREMAN_HOME/projects/proj/foreman.toml"
python3 -c 'import sys,re; p=sys.argv[1]; s=open(p).read(); s=s.replace("[engines]\n","[engines]\nconcurrency = 0\n",1) if "concurrency" not in s else re.sub(r"(?m)^concurrency = .*$","concurrency = 0",s); open(p,"w").write(s)' "$ptoml"
expect_grep "新线程首轮并发取消" "并发已达上限" "$F" run 1 --thread cancelled-model --role implement --model retained --model-consent "同意" --prompt "$T/brief.md" --title x --timeout 30
expect_grep "项目并发上限 0 → 拒绝派发" "并发已达上限" "$F" run 1 --role implement --prompt "$T/brief.md" --title x --timeout 30
expect_grep "并发拒绝的轮次仍在 status 中可见" 'run#.*CANCELLED.*未开跑' "$F" status 1
expect_rc "并发拒绝后的 wait 返回失败" 1 "$F" wait 1 --timeout 2 --interval 1 --no-report
python3 -c 'import sys,re; p=sys.argv[1]; s=open(p).read(); s=re.sub(r"(?m)^concurrency = .*$","concurrency = 20",s); open(p,"w").write(s)' "$ptoml"
expect_grep "首轮取消后仍沿用绑定模型" "model=retained" "$F" run 1 --thread cancelled-model --prompt "$T/brief.md" --title x --timeout 30
printf '\n[broken\n' >> "$ptoml"
expect_grep "项目 toml 语法错误被拦" "语法错误" "$F" status
python3 -c 'import sys; p=sys.argv[1]; s=open(p).read().replace("\n[broken\n",""); open(p,"w").write(s)' "$ptoml"
mkdir -p "$T/other/proj/r"; echo "# rules" > "$T/other/proj/AGENTS.md"; git -C "$T/other/proj/r" init -q -b main; git -C "$T/other/proj/r" -c user.email=t@t -c user.name=t commit -q --allow-empty -m init
expect_grep "同名项目目录撞车被拒" "撞车" bash -c "cd '$T/other/proj/r' && '$F' here 9"
expect_grep "list --json 同名项目目录撞车被拒" "撞车" bash -c "cd '$T/other/proj/r' && '$F' list --json"
echo "== 摘要器探针 =="
cat > "$T/probe.jsonl" <<EOF2
{"_fleet":"thread","threadId":"t1","model":"m","reasoningEffort":"low","cwd":"/workspace/proj","workDir":"/workspace/proj/app"}
{"method":"item/completed","params":{"item":{"type":"fileChange","status":"completed","changes":[{"kind":"update","path":"/workspace/proj/app/a.ts"},{"kind":"add","path":"/workspace/proj/other/b.ts"}]}}}
{"_fleet":"thread_busy","hint":"桌面端占着","error":"already has an active writer"}
EOF2
: > "$T/probe.stderr"; echo done > "$T/probe.last.md"
expect_grep "工作目录之外的改动被标出" "工作目录之外" python3 "$SKILL_DIR/scripts/summarize.py" "$T/probe.jsonl" "$T/probe.stderr" "$T/probe.last.md"
expect_grep "THREAD_BUSY 横幅" "THREAD_BUSY" python3 "$SKILL_DIR/scripts/summarize.py" "$T/probe.jsonl" "$T/probe.stderr" "$T/probe.last.md"
cp "$T/probe.jsonl" "$T/probe2.jsonl"; : > "$T/probe2.stderr"; echo done > "$T/probe2.last.md"
python3 -c 'import json,sys; json.dump({"work_dir": sys.argv[2], "config_overrides": [["sandbox_workspace_write.writable_roots", json.dumps([sys.argv[2], sys.argv[3]])]]}, open(sys.argv[1],"w"))' "$T/probe2.request.json" "/workspace/proj/app" "/workspace/proj/other"
expect_no_grep "--writable 目录不算越界（交付目录）" "工作目录之外" python3 "$SKILL_DIR/scripts/summarize.py" "$T/probe2.jsonl" "$T/probe2.stderr" "$T/probe2.last.md"
sed "s#/workspace/proj/other/b.ts#$T/system-temp.txt#" "$T/probe.jsonl" > "$T/probe-tmp.jsonl"
expect_no_grep "系统临时目录不计工作目录之外" "工作目录之外" python3 "$SKILL_DIR/scripts/summarize.py" "$T/probe-tmp.jsonl" "$T/probe.stderr" "$T/probe.last.md"
expect_no_grep "accept 交付目录 fileChange 从模型改动列表排除" '/workspace/proj/other/b.ts' python3 "$SKILL_DIR/scripts/summarize.py" --role accept "$T/probe2.jsonl" "$T/probe2.stderr" "$T/probe2.last.md"
expect_no_grep "fileChange 只列事实、不判只看不改角色作废" '改了这轮作废' python3 "$SKILL_DIR/scripts/summarize.py" --role review "$T/probe.jsonl" "$T/probe.stderr" "$T/probe.last.md"
python3 -B "$SKILL_DIR/tests/tail_details.py" && ok "tail 主动详情与分页预算" || bad "tail 主动详情与分页预算"
# 独立票夹具：验证公开 CLI 的线程/轮次定位，不启动执行器。
tail_dir="$(dirname "$steer_dir")/tail-inspect"
mkdir -p "$tail_dir"
printf '%s\n' '{"threads":{"worker":{"runs":["run-1"]},"reviewer":{"runs":["review-1"]}}}' > "$tail_dir/meta.json"
expect_rc "tail 空票不触发空数组错误" 0 "$F" tail tail-inspect
printf '%s\n' '{"method":"item/completed","params":{"item":{"type":"agentMessage","text":"worker-history"}}}' > "$tail_dir/run-1.jsonl"
printf '%s\n' '{"method":"item/completed","params":{"item":{"type":"agentMessage","text":"latest-other-thread"}}}' > "$tail_dir/run-2.jsonl"
printf '%s\n' '{"method":"item/completed","params":{"item":{"type":"agentMessage","text":"review-history"}}}' > "$tail_dir/review-1.jsonl"
expect_grep "tail 按线程定位历史轮次" "worker-history" "$F" tail tail-inspect --thread worker --verbose
expect_no_grep "tail 不串到其它线程" "latest-other-thread" "$F" tail tail-inspect --thread worker --verbose
expect_grep "tail 按复审轮次定位" "review-history" "$F" tail tail-inspect --run review1 --verbose
expect_grep "tail 默认仍取最新 run" "latest-other-thread" "$F" tail tail-inspect
expect_grep "tail 显式 run 前缀" "worker-history" "$F" tail tail-inspect --run run-1
expect_grep "tail 线程选择复审轮次" "review-history" "$F" tail tail-inspect --thread reviewer --verbose
expect_grep "tail 拒绝互斥选择" "不能同时使用" "$F" tail tail-inspect --thread worker --run 1
expect_grep "tail 拒绝缺失线程" "不存在或没有轮次" "$F" tail tail-inspect --thread missing
expect_grep "tail 拒绝零条数" "条数必须为正整数" "$F" tail tail-inspect 0
expect_grep "tail 拒绝缺少值" "缺少值" "$F" tail tail-inspect --skip
rm -r "$tail_dir"
echo "== wait 进展摘要 =="
progress_log="$T/progress.jsonl"; progress_state="$T/progress.state.json"
printf 1000 > "$T/progress.started"; printf 3600 > "$T/progress.timeout"
printf '%s\n' '{"_fleet":"thread","threadId":"progress-test","_at":1000000}' > "$progress_log"
python3 "$SKILL_DIR/scripts/summarize.py" --progress "$progress_log" "$progress_state" "票 p run#1" RUNNING 300 1000 >/dev/null
printf '%s\n' '{"method":"item/completed","params":{"item":{"id":"file-1","type":"fileChange","changes":[{"kind":"update","path":"a.sh"}]}},"_at":1100000}' >> "$progress_log"
progress_early="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$progress_log" "$progress_state" "票 p run#1" RUNNING 300 1200)"
progress_due="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$progress_log" "$progress_state" "票 p run#1" RUNNING 300 1301)"
if [ -z "$progress_early" ] && printf '%s\n' "$progress_due" | grep -q '新增事件 1.*最后：✎'; then ok "wait 周期到且有新事件才输出进展行"; else bad "wait 有新事件进展周期" "$progress_early / $progress_due"; fi
progress_quiet="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$progress_log" "$progress_state" "票 p run#1" RUNNING 300 1602)"
[ -z "$progress_quiet" ] && ok "wait 周期到但无新事件不输出" || bad "wait 无事件仍输出" "$progress_quiet"

idle_log="$T/idle.jsonl"; idle_state="$T/idle.state.json"; printf 1000 > "$T/idle.started"; printf 3600 > "$T/idle.timeout"
printf '%s\n' '{"_fleet":"thread","threadId":"idle-test","_at":1000000}' > "$idle_log"
python3 "$SKILL_DIR/scripts/summarize.py" --progress "$idle_log" "$idle_state" "票 idle run#1" RUNNING 300 1000 >/dev/null
idle_out="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$idle_log" "$idle_state" "票 idle run#1" RUNNING 300 1601; python3 "$SKILL_DIR/scripts/summarize.py" --progress "$idle_log" "$idle_state" "票 idle run#1" RUNNING 300 1700)"
[ "$(printf '%s\n' "$idle_out" | grep -c '分钟无新事件')" -eq 1 ] && ok "wait 无事件 10 分钟只提示一次" || bad "wait 无事件重复提示" "$idle_out"

long_log="$T/long-command.jsonl"; long_state="$T/long-command.state.json"; printf 1000 > "$T/long-command.started"; printf 3600 > "$T/long-command.timeout"
printf '%s\n' '{"method":"item/started","params":{"item":{"id":"cmd-long","type":"commandExecution","command":"slow-test"}},"_at":1000000}' > "$long_log"
python3 "$SKILL_DIR/scripts/summarize.py" --progress "$long_log" "$long_state" "票 long run#1" RUNNING 300 1000 >/dev/null
long_out="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$long_log" "$long_state" "票 long run#1" RUNNING 300 1601; python3 "$SKILL_DIR/scripts/summarize.py" --progress "$long_log" "$long_state" "票 long run#1" RUNNING 300 1700)"
[ "$(printf '%s\n' "$long_out" | grep -c '命令已跑.*slow-test')" -eq 1 ] && ok "wait 长命令 10 分钟只提示一次" || bad "wait 长命令重复提示" "$long_out"

off_log="$T/progress-off.jsonl"; off_state="$T/progress-off.state.json"; printf 1000 > "$T/progress-off.started"; printf 3600 > "$T/progress-off.timeout"
printf '%s\n' '{"_fleet":"thread","threadId":"off-test","_at":1000000}' > "$off_log"
python3 "$SKILL_DIR/scripts/summarize.py" --progress "$off_log" "$off_state" "票 off run#1" RUNNING 0 1000 >/dev/null
printf '%s\n' '{"method":"item/completed","params":{"item":{"id":"msg-off","type":"agentMessage","text":"new"}},"_at":1100000}' >> "$off_log"
off_out="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$off_log" "$off_state" "票 off run#1" RUNNING 0 1301)"
[ -z "$off_out" ] && ok "wait --progress 0 关闭周期进展" || bad "wait --progress 0 仍输出进展" "$off_out"

terminal_log="$T/terminal.jsonl"; printf 1000 > "$T/terminal.started"; printf 3600 > "$T/terminal.timeout"
printf '%s\n' '{"method":"item/started","params":{"item":{"id":"cmd-terminal","type":"commandExecution","command":"still-marked-running"}},"_at":1000000}' > "$terminal_log"
python3 "$SKILL_DIR/scripts/summarize.py" --progress "$terminal_log" "$T/terminal-done.state" "票 done run#1" RUNNING 300 1000 >/dev/null
python3 "$SKILL_DIR/scripts/summarize.py" --progress "$terminal_log" "$T/terminal-live.state" "票 live run#2" RUNNING 300 1000 >/dev/null
terminal_done="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$terminal_log" "$T/terminal-done.state" "票 done run#1" DONE 300 1700)"
terminal_live="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$terminal_log" "$T/terminal-live.state" "票 live run#2" RUNNING 300 1700)"
if ! printf '%s\n' "$terminal_done" | grep -Eq '无新事件|命令已跑' && printf '%s\n' "$terminal_live" | grep -q '命令已跑' && python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["active_commands"] == {}' "$T/terminal-done.state"; then ok "多线程中先 DONE 的线程清除运行中异常状态"; else bad "终态线程仍报运行中异常" "$terminal_done / $terminal_live"; fi

budget_log="$T/budget.jsonl"; budget_state="$T/budget.state"; printf 1000 > "$T/budget.started"; printf 1800 > "$T/budget.timeout"; : > "$budget_log"
python3 "$SKILL_DIR/scripts/summarize.py" --progress "$budget_log" "$budget_state" "票 budget run#1" QUEUED 300 1000 >/dev/null
budget_queued="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$budget_log" "$budget_state" "票 budget run#1" WAITING 300 1301)"
printf '%s\n' '{"method":"item/started","params":{"item":{"id":"cmd-budget","type":"commandExecution","command":"work"}},"_at":2200000}' > "$budget_log"
budget_running="$(python3 "$SKILL_DIR/scripts/summarize.py" --progress "$budget_log" "$budget_state" "票 budget run#1" RUNNING 300 2500)"
if printf '%s\n' "$budget_queued" | grep -q '排队中，未开始计执行预算' && printf '%s\n' "$budget_running" | grep -q '用时 25m00s.*距 run --timeout 25m00s'; then ok "排队时间不扣 run 执行预算"; else bad "run 执行预算起点" "$budget_queued / $budget_running"; fi
printf '%s\n' '{"method":"warning","params":{"message":"warning: Skill descriptions were shortened to fit the context"}}' '{"method":"warning","params":{"message":"keep this warning"}}' > "$T/warnings.jsonl"
: > "$T/warnings.stderr"; echo done > "$T/warnings.last.md"
warning_out="$(python3 "$SKILL_DIR/scripts/summarize.py" "$T/warnings.jsonl" "$T/warnings.stderr" "$T/warnings.last.md" 2>&1)"; warning_rc=$?
if [ "$warning_rc" -eq 0 ] && printf '%s\n' "$warning_out" | grep -q 'keep this warning' && ! printf '%s\n' "$warning_out" | grep -q 'Skill descriptions were shortened'; then ok "report 只过滤 skill descriptions 良性告警"; else bad "report 良性告警过滤" "rc=$warning_rc"; fi
python3 - "$T/steer-summary.jsonl" <<'PY2'
import json,sys
with open(sys.argv[1],"w") as f:
    for e in ({"_fleet":"steer","at":1789135200000,"fromRun":7,"text":"引导正文"},
              {"_fleet":"steer_requeued","at":1789135200000,"fromRun":None,"run":9,"text":"结束后转排队"}):
        f.write(json.dumps(e,ensure_ascii=False)+"\n")
PY2
expect_grep "report 展示引导来源与正文" "fromRun=7.*引导正文" python3 "$SKILL_DIR/scripts/summarize.py" "$T/steer-summary.jsonl"
expect_grep "report 展示 steer_requeued" "steer_requeued" python3 "$SKILL_DIR/scripts/summarize.py" "$T/steer-summary.jsonl"
cat > "$T/command-dedup.jsonl" <<'EOF2'
{"_fleet":"thread","threadId":"t1"}
{"method":"item/completed","params":{"item":{"type":"commandExecution","command":"retry-me","exitCode":1,"status":"failed","aggregatedOutput":"first"}}}
{"method":"item/completed","params":{"item":{"type":"commandExecution","command":"retry-me","exitCode":0,"status":"completed","aggregatedOutput":"ok"}}}
{"method":"item/completed","params":{"item":{"type":"commandExecution","command":"still-bad","exitCode":2,"status":"failed","aggregatedOutput":"last"}}}
{"method":"item/completed","params":{"item":{"type":"commandExecution","command":"same-cwd-command","cwd":"/a","exitCode":1,"status":"failed"}}}
{"method":"item/completed","params":{"item":{"type":"commandExecution","command":"same-cwd-command","cwd":"/b","exitCode":0,"status":"completed"}}}
EOF2
python3 - "$T/command-dedup.jsonl" <<'PY2'
import json,sys
p=sys.argv[1]; prefix="x"*600
with open(p,"a") as f:
  for cmd,code,status in ((prefix+"A",1,"failed"),(prefix+"B",0,"completed")):
    f.write(json.dumps({"method":"item/completed","params":{"item":{"type":"commandExecution","command":cmd,"cwd":"/c","exitCode":code,"status":status}}})+"\n")
PY2
command_out="$(python3 "$SKILL_DIR/scripts/summarize.py" "$T/command-dedup.jsonl")"
if printf '%s' "$command_out" | grep -q '最后仍失败的命令' && printf '%s' "$command_out" | grep -q 'still-bad' && ! printf '%s' "$command_out" | grep -q 'retry-me'; then ok "report 命令失败按命令去重且末次成功消除失败"; else bad "report 命令失败去重"; fi
if printf '%s' "$command_out" | grep -q '最后仍失败的命令 3 条' && printf '%s' "$command_out" | grep -q '迭代中命令失败 4 次'; then ok "摘要去重键区分 cwd 与 500 字后缀并保留失败次数"; else bad "摘要完整命令 cwd 去重键"; fi
echo "== 引导竞态与执行体 =="
python3 - "$SKILL_DIR/scripts/codex_appserver.py" "$T" <<'PY2' && ok "执行体引导：成功、WAITING、结束竞态、失败保留、旧正文、空号与 FIFO" || bad "执行体引导竞态"
import atexit, importlib.util, json, os, pathlib, subprocess, tempfile, time, types, sys
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
class Server:
    def __init__(self, error=None): self.events=[]; self.calls=[]; self.error=error
    def log_event(self,e): self.events.append(e)
    def request(self,method,params,timeout):
        self.calls.append((method,params))
        if self.error: raise b.ProtocolError(self.error)
        return {"turnId":"turn-A"}
    def respond(self,*args,**kwargs): pass

def fixture(active=True, error=None):
    d=pathlib.Path(tempfile.mkdtemp(dir=sys.argv[2])); hd=d/"hold-implement"; hd.mkdir(); (hd/"queue").mkdir()
    b.write_json(d/"meta.json",{"threads":{"implement":{"engine":"codex","runs":["run-1"]}}})
    b.write_json(hd/"hold.json",{})
    source=d/"original.md"; source.write_text("原任务书\n\n保留尾行\n")
    req={"prompt":"# 本轮位置\n\n- cwd：x\n- 工作目录：x\n\n---\n\n"+source.read_text(),
         "prompt_source":str(source),"cwd":str(d),"timeout":60,"out_jsonl":str(d/"run-1.jsonl")}
    b.write_json(d/"run-1.request.json",req)
    (d/"run-1.prompt.md").write_text(req["prompt"]); (d/"run-1.thread").write_text("implement")
    (d/"run-1.role").write_text("mechanical"); (d/"run-1.engine").write_text("codex")
    (d/"run-1.argv").write_bytes(b"python3\0")
    proc=subprocess.Popen([os.environ["REAL_PYTHON"], str(pathlib.Path(sys.argv[2])/"codex_appserver.py"), "serve", str(hd)])
    atexit.register(lambda: (proc.terminate(), proc.wait()))
    for _ in range(100):
        if (hd/"bridge.pid").exists(): break
        time.sleep(.02)
    assert b.hold_process(hd, proc.pid)
    r=b.Runner({"question_timeout":1,"questions_path":str(d/"questions.json"),"answer_path":str(d/"answer.json")})
    r.turn_id="turn-A"; r.thread_id="thread-A"
    srv=Server(error); r.server=srv
    holder=b.Holder(str(hd)); holder.current=r if active else None
    if active: b.write_json(hd/"active.json",{"turnId":"turn-A"})
    return d, hd, holder, srv, r

# Success: assert actual protocol shape and durable acknowledgement.
d,hd,h,srv,r=fixture(); path=pathlib.Path(b.submit_steer(d,"implement","原文\n", "", None)); h.consume_steers(srv)
assert srv.calls == [("turn/steer",{"threadId":"thread-A","expectedTurnId":"turn-A","input":[{"type":"text","text":"原文\n"}]})]
assert json.loads((hd/"steer/sent"/path.name).read_text())["text"] == "原文\n"
assert not path.exists() and not list((hd/"queue").iterdir())
# WAITING: question polling still consumes steering and answers independently.
d,hd,h,srv,r=fixture(); b.submit_steer(d,"implement","提问期间纠偏", "", None)
def consume():
    h.consume_steers(srv); b.write_json(d/"answer.json",{"all":"回答"})
r.consume_steers=consume; r.handle_questions(1,{"questions":[{"id":"q","question":"问题"}]})
assert any(e.get("_fleet")=="steer" for e in srv.events)
assert any(e.get("_fleet")=="answer" and e["answered"] for e in srv.events)
# Mismatch, completed before processing, idle, and next-turn race all requeue exactly once.
for mode in ("mismatch","completed","idle","next-turn"):
    d,hd,h,srv,r=fixture(active=mode!="idle", error="turn/steer 出错: expected active turn id `turn-A` but found `turn-B`" if mode=="mismatch" else None)
    path=pathlib.Path(b.submit_steer(d,"implement",mode+"\n", "", None))
    if mode=="completed": r.turn_status="completed"
    if mode=="next-turn": r.turn_id="turn-B"
    h.consume_steers(srv); h.consume_steers(srv)
    ack=json.loads((hd/"steer/sent"/path.name).read_text()); assert ack["_fleet"]=="steer_requeued"
    assert len(list((hd/"queue").glob("*.request.json")))==1
    n=ack["run"]; req=json.loads((d/f"run-{n}.request.json").read_text())
    assert req["title"]=="引导转排队" and req["prompt"].endswith(mode+"\n")
    assert b.original_prompt(d,n,b.template_for(d,n))==mode+"\n"
    assert json.loads((d/"meta.json").read_text())["threads"]["implement"]["runs"]==["run-1",f"run-{n}"]
    for suffix in ("argv","prompt.md","request.json","role","thread","timeout","started","pid","jsonl"):
        assert (d/f"run-{n}.{suffix}").is_file(), suffix
    assert len(srv.calls)==(1 if mode=="mismatch" else 0)
# A non-race error is not silently converted or dropped.
d,hd,h,srv,r=fixture(error="turn/steer 出错: permission denied")
path=pathlib.Path(b.submit_steer(d,"implement","失败保留", "", None)); h.consume_steers(srv)
ack=json.loads((hd/"steer/failed"/path.name).read_text()); assert ack["error"]==srv.error and ack["text"]=="失败保留"
assert not list((hd/"queue").iterdir())
# Old prompt fallback strips the whole generated position block, not just its title.
t=b.template_for(d,1); del t["request"]["prompt_source"]
assert b.original_prompt(d,1,t)=="原任务书\n\n保留尾行\n"
# Removing a middle queued run leaves later numbers visible; FIFO is numeric.
for n in (7,9,10):
    req=json.loads((d/"run-1.request.json").read_text()); b.write_json(d/f"run-{n}.request.json",req)
    (d/f"run-{n}.thread").write_text("implement"); (d/f"run-{n}.argv").write_bytes(b"python3\0")
    b.write_json(hd/"queue"/f"run-{n}.request.json",req)
(d/"run-7.model-consent").write_text("同意沿用 alternate-model")
req=json.loads((d/"run-7.request.json").read_text()); req["model"]="alternate-model"
b.write_json(d/"run-7.request.json",req)
path=pathlib.Path(b.submit_steer(d,"implement","","",7))
assert not list(d.glob("run-7.*")) and max(b.run_numbers(d))==10
assert [pathlib.Path(p).name for p in h._queued()]==["run-9.request.json","run-10.request.json"]
h.current=None
h.consume_steers(srv)
ack=json.loads((hd/"steer/sent"/path.name).read_text()); n=ack["run"]
assert ack["_fleet"]=="steer_requeued" and ack["fromRun"]==7
assert json.loads((hd/"queue"/f"run-{n}.request.json").read_text())["model"]=="alternate-model"
assert (d/f"run-{n}.model-consent").read_text()=="同意沿用 alternate-model"
print("8 种引导/竞态路径及旧正文、账本、FIFO、模型同意保留断言通过")
PY2
cancel_dir="$(dirname "$req")"
start_fixture_hold "$cancel_dir/hold-cancel-first"; cancel_first_pid=$fixture_pid; make_hold_fixture "$cancel_dir" cancel-first 91 "$cancel_first_pid" here implement
: > "$cancel_dir/run-91.check.pending"
"$F" __auto_check "$cancel_dir" run 91 "$T" > "$T/cancel-check.out" 2>&1 & cancel_check_pid=$!
rm -f "$T/cancel-lock.ready" "$T/cancel-lock.release" "$T/cancel-claim.result"
FOREMAN_SELFTEST_LOCK_READY="$T/cancel-lock.ready" FOREMAN_SELFTEST_LOCK_RELEASE="$T/cancel-lock.release" "$F" release 1 --thread cancel-first > "$T/cancel-first.out" 2>&1 & cancel_cli=$!
for _ in $(seq 1 100); do [ -f "$T/cancel-lock.ready" ] && break; sleep 0.02; done
cancel_blocked_at="$(date +%s)"
python3 - "$SKILL_DIR/scripts/codex_appserver.py" "$cancel_dir" "$T/cancel-claim.result" <<'PY2' & cancel_claim_cli=$!
import importlib.util,pathlib,sys
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
d=pathlib.Path(sys.argv[2]); hd=d/"hold-cancel-first"; q=hd/"queue/run-91.request.json"
result=b.Holder(str(hd))._claim(str(q)); pathlib.Path(sys.argv[3]).write_text(str(result is None))
PY2
sleep 1; cancel_was_blocked=0; kill -0 "$cancel_claim_cli" 2>/dev/null && cancel_was_blocked=1
: > "$T/cancel-lock.release"; wait "$cancel_claim_cli"; wait "$cancel_cli"; cancel_elapsed=$(( $(date +%s) - cancel_blocked_at ))
if [ "$cancel_was_blocked" -eq 1 ] && [ "$cancel_elapsed" -ge 1 ] && [ "$(cat "$T/cancel-claim.result")" = True ] && [ -f "$cancel_dir/run-91.cancelled" ] && [ ! -f "$cancel_dir/hold-cancel-first/active.json" ]; then ok "取消先持锁：_claim 真阻塞后返回 None"; else bad "取消先到并发锁协议"; fi
wait "$cancel_check_pid"; cancel_check_rc=$?
if [ "$cancel_check_rc" = 0 ] && grep -q '^SKIPPED: 执行体 rc=130$' "$cancel_dir/run-91.check.status" &&
   [ ! -f "$cancel_dir/run-91.check.pending" ]; then ok "release 正常取消排队轮时自动检查 SKIPPED"
else bad "release 取消轮的自动检查"; fi
rm -rf "$cancel_dir/hold-cancel-first"; rm -f "$cancel_dir"/run-91.*

start_fixture_hold "$cancel_dir/hold-claim-first"; claim_first_pid=$fixture_pid; make_hold_fixture "$cancel_dir" claim-first 92 "$claim_first_pid" here implement
rm -f "$T/claim-lock.ready" "$T/claim-lock.release" "$T/claim-first.result"
python3 - "$SKILL_DIR/scripts/codex_appserver.py" "$cancel_dir" "$T/claim-lock.ready" "$T/claim-lock.release" "$T/claim-first.result" <<'PY2' & claim_cli=$!
import contextlib,importlib.util,pathlib,sys,time
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
d=pathlib.Path(sys.argv[2]); hd=d/"hold-claim-first"; q=hd/"queue/run-92.request.json"
real_lock=b.runs_lock
@contextlib.contextmanager
def held_lock(path):
    with real_lock(path):
        pathlib.Path(sys.argv[3]).write_text("ready")
        while not pathlib.Path(sys.argv[4]).exists(): time.sleep(.02)
        yield
b.runs_lock=held_lock
result=b.Holder(str(hd))._claim(str(q)); pathlib.Path(sys.argv[5]).write_text(str(result is not None))
PY2
for _ in $(seq 1 100); do [ -f "$T/claim-lock.ready" ] && break; sleep 0.02; done
claim_blocked_at="$(date +%s)"; "$F" release 1 --thread claim-first > "$T/claim-first.out" 2>&1 & claim_release_cli=$!
sleep 1; release_was_blocked=0; kill -0 "$claim_release_cli" 2>/dev/null && release_was_blocked=1
: > "$T/claim-lock.release"; wait "$claim_cli"; wait "$claim_release_cli"; claim_elapsed=$(( $(date +%s) - claim_blocked_at ))
if [ "$release_was_blocked" -eq 1 ] && [ "$claim_elapsed" -ge 1 ] && [ "$(cat "$T/claim-first.result")" = True ] && [ ! -f "$cancel_dir/run-92.cancelled" ]; then ok "领取先持锁：cleanup 真阻塞且不写 cancelled"; else bad "领取先到并发锁协议"; fi
rm -rf "$cancel_dir/hold-claim-first"; rm -f "$cancel_dir"/run-92.*
make_hold_fixture "$cancel_dir" cancelled-visible 93 999999 here implement; printf '预先取消' > "$cancel_dir/run-93.cancelled"
python3 - "$SKILL_DIR/scripts/codex_appserver.py" "$cancel_dir" <<'PY2' && ok "队列与 cancelled 并存时 _claim 删队列且不写 active" || bad "_claim 未优先尊重 cancelled"
import importlib.util,pathlib,sys
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
d=pathlib.Path(sys.argv[2]); hd=d/"hold-cancelled-visible"; q=hd/"queue/run-93.request.json"
assert b.Holder(str(hd))._claim(str(q)) is None and not q.exists() and not (hd/"active.json").exists()
PY2
rm -rf "$cancel_dir/hold-cancelled-visible"; rm -f "$cancel_dir"/run-93.*
python3 - "$SKILL_DIR/scripts/codex_appserver.py" "$T" <<'PY2' && ok "app-server 实际 argv 默认开启、支持关闭且进程级抑制警告" || bad "app-server 提问功能位 argv"
import importlib.util,pathlib,sys
from unittest.mock import patch
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
for value in (None,"false"):
    overrides=[] if value is None else [("features.default_mode_request_user_input",value)]
    with patch.object(b.subprocess,"Popen") as popen, patch.object(b.threading.Thread,"start"), patch.object(b,"request_input_feature",return_value={"present":True,"stage":"under development","value":"false"}):
        server=b.AppServer("fake-codex",sys.argv[2],sys.argv[2],overrides,str(pathlib.Path(sys.argv[2])/"ask-argv.jsonl"),str(pathlib.Path(sys.argv[2])/"ask-argv.stderr"))
        try:
            args=popen.call_args.args[0]
            settings=[args[i+1] for i,a in enumerate(args) if a=="-c"]
            assert settings.count("features.default_mode_request_user_input="+(value or "true"))==1, settings
            assert len([s for s in settings if s.startswith("features.default_mode_request_user_input=")])==1
            assert "suppress_unstable_features_warning=true" in settings
        finally:
            server._log.close(); server._stderr.close()
print("默认 true / 显式 false 两种启动 argv 断言通过")
PY2
python3 - "$SKILL_DIR/scripts/codex_appserver.py" "$T" <<'PY2' && ok "功能探测缓存、缺失/失败降级及 doctor 展示" || bad "功能探测与降级"
import importlib.util,json,pathlib,subprocess,sys
from unittest.mock import patch
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
for output, rc, present in (("default_mode_request_user_input    under development    false\n",0,True),("another_flag stable true\n",0,False),("",1,False)):
    b.request_input_feature.cache_clear()
    with patch.object(b.subprocess,"run",return_value=subprocess.CompletedProcess([],rc,output,"warning: Skill descriptions were shortened")) as run:
        feature=b.request_input_feature("codex",sys.argv[2],sys.argv[2])
        assert b.request_input_feature("codex",sys.argv[2],sys.argv[2])==feature and run.call_count==1
        assert run.call_args.kwargs["capture_output"] is True
        assert feature["present"]==present
        shown=b.feature_report(feature,"false")
        assert b.REQUEST_INPUT_FEATURE in shown
        assert ("执行体会否按进程带上=是" if present else "执行体会否按进程带上=否") in shown
        if present: assert "阶段=under development" in shown and "当前生效值（CLI配置）=false" in shown
b.request_input_feature.cache_clear()
with patch.object(b.subprocess,"run",side_effect=subprocess.TimeoutExpired("codex",15)):
    assert not b.request_input_feature("codex",sys.argv[2],sys.argv[2])["present"]
log=pathlib.Path(sys.argv[2])/"feature-missing.jsonl"
with patch.object(b.subprocess,"Popen") as popen, patch.object(b.threading.Thread,"start"), patch.object(b,"request_input_feature",return_value={"present":False,"stage":"未列出","value":"未知","reason":"not_listed"}):
    server=b.AppServer("codex",sys.argv[2],sys.argv[2],[(b.REQUEST_INPUT_KEY,"true")],str(log),str(log)+".stderr")
    try:
        assert not any(b.REQUEST_INPUT_KEY in arg for arg in popen.call_args.args[0])
        events=[json.loads(line) for line in log.read_text().splitlines()]
        assert len(events)==1 and events[0]["_fleet"]=="feature_missing" and events[0]["feature"]==b.REQUEST_INPUT_FEATURE
    finally: server._log.close(); server._stderr.close()
print("存在 / 缺失 / 命令失败 / 超时，缓存及缺失事件断言通过")
PY2
echo "== 自动 check =="
auto="$T/auto-check"; mkdir -p "$auto"
printf 'true\n' > "$auto/run-1.check.commands"; : > "$auto/run-1.check.pending"; printf 0 > "$auto/run-1.rc"
"$F" __auto_check "$auto" run 1 "$T/proj/app"
[ "$(cat "$auto/run-1.check.rc")" = 0 ] && grep -q '### true -> exit 0' "$auto/run-1.check.log" && ok "自动 check PASS 写 log / rc" || bad "自动 check PASS 产物"
[ "$(FOREMAN_SELFTEST=1 "$F" __call_state "$auto/run-1")" = DONE ] && ok "check PASS 后 call_state=DONE" || bad "check PASS 终态"
printf 'false\n' > "$auto/run-2.check.commands"; : > "$auto/run-2.check.pending"; printf 0 > "$auto/run-2.rc"
"$F" __auto_check "$auto" run 2 "$T/proj/app"
[ "$(cat "$auto/run-2.check.rc")" = 1 ] && [ "$(cat "$auto/run-2.check.failed-command")" = false ] && ok "自动 check FAIL 记录失败命令" || bad "自动 check FAIL 产物"
expect_grep "report check FAIL 带人工判断与输出尾" "check：FAIL" env FOREMAN_SELFTEST=1 "$F" __check_report "$auto/run-2"
printf 'true\n' > "$auto/run-3.check.commands"; : > "$auto/run-3.check.pending"; printf 4 > "$auto/run-3.rc"
"$F" __auto_check "$auto" run 3 "$T/proj/app"
grep -q 'SKIPPED: 执行体 rc=4' "$auto/run-3.check.status" && [ ! -f "$auto/run-3.check.log" ] && ok "执行体 rc 非零跳过 check" || bad "非零 rc 仍跑 check"
: > "$auto/run-4.check.pending"; printf 0 > "$auto/run-4.rc"; printf '%s' "$$" > "$auto/run-4.check.pid"
[ "$(FOREMAN_SELFTEST=1 "$F" __call_state "$auto/run-4")" = CHECKING ] && ok "call_state 暴露 CHECKING" || bad "CHECKING 状态"
FOREMAN_SELFTEST=1 "$F" __prepare_auto_check "$auto/run-5" implement 1
grep -q -- '--no-check' "$auto/run-5.check.status" && ok "run --no-check 标记跳过" || bad "--no-check"
FOREMAN_SELFTEST=1 "$F" __prepare_auto_check "$auto/run-6" research 0
grep -q '只读角色' "$auto/run-6.check.status" && ok "只读角色跳过 check" || bad "只读角色 check"
FOREMAN_SELFTEST=1 "$F" __prepare_auto_check "$auto/run-7" implement 0
grep -q 'UNCONFIGURED' "$auto/run-7.check.status" && ok "无 verify / package scripts 显示未配置" || bad "check 未配置"

printf "printf checked > '%s'\n" "$auto/empty.checked" > "$auto/run-8.check.commands"; : > "$auto/run-8.check.pending"; : > "$auto/run-8.rc"
FOREMAN_SELFTEST=1 "$F" __start_auto_check "$auto" run 8 "$T/proj/app"
for _ in $(seq 1 100); do [ -f "$auto/run-8.check.empty-rc-seen" ] && break; sleep .02; done
if [ -f "$auto/run-8.check.empty-rc-seen" ] && [ ! -f "$auto/run-8.check.rc" ] && [ ! -f "$auto/run-8.check.status" ]; then ok "worker 观察空 rc 后继续等待"; else bad "空 rc 未被 worker 观察或被当成终态"; fi
printf 0 > "$auto/run-8.rc"
for _ in $(seq 1 100); do [ -f "$auto/run-8.check.rc" ] && break; sleep .05; done
[ "$(cat "$auto/run-8.check.rc" 2>/dev/null)" = 0 ] && [ -f "$auto/empty.checked" ] && ok "rc 写完整后 detached check 执行" || bad "完整 rc 未触发 check"

printf 'sleep 30\n' > "$auto/run-9.check.commands"; : > "$auto/run-9.check.pending"; printf 0 > "$auto/run-9.rc"
FOREMAN_SELFTEST=1 "$F" __start_auto_check "$auto" run 9 "$T/proj/app"
for _ in $(seq 1 100); do [ -f "$auto/run-9.check.started" ] && break; sleep .02; done
run9_pid="$(cat "$auto/run-9.check.pid")"; kill -KILL "-$run9_pid" 2>/dev/null || kill -KILL "$run9_pid" 2>/dev/null || true
for _ in $(seq 1 100); do kill -0 "$run9_pid" 2>/dev/null || break; sleep .02; done
if [ "$(FOREMAN_SELFTEST=1 "$F" __call_state "$auto/run-9")" = DONE ] && [ "$(FOREMAN_SELFTEST=1 "$F" __check_result "$auto/run-9")" = 'FAIL（worker 消失）' ]; then ok "worker 消失不永久 CHECKING"; else bad "worker 消失状态"; fi

printf 'sleep 30\n' > "$auto/run-13.check.commands"; : > "$auto/run-13.check.pending"; mkdir -p "$auto/hold-dispatch/queue"; printf queued > "$auto/hold-dispatch/queue/run-13.request.json"
FOREMAN_SELFTEST=1 "$F" __start_auto_check "$auto" run 13 "$T/proj/app"
for _ in $(seq 1 100); do [ -f "$auto/run-13.check.pid" ] && break; sleep .02; done
run13_pid="$(cat "$auto/run-13.check.pid")"
( exec 9>"$auto/.runs.lock"; python3 -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)' 9>&9; FOREMAN_SELFTEST=1 "$F" __cleanup_failed_dispatch "$auto/run-13" )
for _ in $(seq 1 100); do kill -0 "$run13_pid" 2>/dev/null || break; sleep .05; done
if ! kill -0 "$run13_pid" 2>/dev/null && [ ! -f "$auto/run-13.check.pending" ] && [ ! -f "$auto/hold-dispatch/queue/run-13.request.json" ] && [ -f "$auto/run-13.cancelled" ] && grep -q '^FAILED: 派发失败$' "$auto/run-13.check.status"; then ok "派发失败撤回未领取队列并写终态"; else bad "派发失败清理残留"; fi
printf queued > "$auto/hold-dispatch/queue/run-14.request.json"; printf 999999 > "$auto/run-14.pid"
( exec 9>"$auto/.runs.lock"; python3 -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)' 9>&9; FOREMAN_SELFTEST=1 "$F" __cleanup_failed_dispatch "$auto/run-14" )
if [ -f "$auto/hold-dispatch/queue/run-14.request.json" ] && [ ! -f "$auto/run-14.cancelled" ]; then ok "派发失败清理不撤回已交接请求"; else bad "已交接请求被误清"; fi

python3 -B - "$F" "$SKILL_DIR/scripts/check_state.py" "$auto/parity" <<'PY2'
import importlib.util,os,pathlib,subprocess,sys
shell,module_path,base=sys.argv[1:]; spec=importlib.util.spec_from_file_location("check_state",module_path); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
cases=[({},"TERMINAL"),({"pending":""},"PENDING_RUN"),({"pending":"","rc":""},"PENDING_RUN"),
       ({"pending":"","rc":" 0 ","pid":str(os.getpid())},"CHECKING"),
       ({"pending":"","rc":"0"},"WORKER_GONE"),({"pending":"","rc":"0","pid":"bad"},"WORKER_GONE"),
       ({"pending":"","rc":"0","pid":"99999999"},"WORKER_GONE"),
       ({"pending":"","rc":"0","pid":str(os.getpid()),"status":"FAILED unexpected"},"CHECKING"),
       ({"pending":"","status":"FAILED: boom"},"TERMINAL"),({"pending":"","rc":" 4 "},"TERMINAL"),
       ({"pending":"","check_rc":"1","rc":"0","pid":str(os.getpid())},"TERMINAL"),
       ({"pending":"","status":"SKIPPED"},"TERMINAL"),({"pending":"","status":"SKIPPED: why"},"TERMINAL"),
       ({"pending":"","status":"UNCONFIGURED"},"TERMINAL"),({"pending":"","status":"UNCONFIGURED: why"},"TERMINAL")]
base=pathlib.Path(base); base.mkdir()
for i,(files,want) in enumerate(cases):
    stem=base/f"case-{i}"
    for suffix,value in files.items(): pathlib.Path(str(stem)+(".check.pending" if suffix=="pending" else ".check.rc" if suffix=="check_rc" else f".check.{suffix}" if suffix in ("pid","status") else f".{suffix}")).write_text(value)
    py=m.check_state(stem)
    sh=subprocess.check_output([shell,"__check_state",str(stem)],env={**os.environ,"FOREMAN_SELFTEST":"1"},text=True)
    assert py==sh==want,(i,py,sh,want)
PY2
[ "$?" -eq 0 ] && ok "shell/Python check_state 表驱动 parity" || bad "check_state parity"

printf "sleep 1; date +%%s > '%s'\n" "$auto/check-ended" > "$auto/run-10.check.commands"; : > "$auto/run-10.check.pending"
( exec 9>"$auto/.runs.lock"; python3 -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)' 9>&9
  FOREMAN_SELFTEST=1 "$F" __start_auto_check "$auto" run 10 "$T/proj/app" )
if python3 - "$auto/.runs.lock" <<'PY2'
import fcntl,sys
with open(sys.argv[1], "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
PY2
then ok "detached check 不继承 runs lock"; else bad "check worker 泄漏 fd 9"; fi
mkdir -p "$auto/hold-check/queue"; printf '{"thread_id":"root","idle_seconds":5}' > "$auto/hold-check/hold.json"
python3 -B - "$SKILL_DIR/scripts/codex_appserver.py" "$auto" <<'PY2'
import importlib.util,json,pathlib,sys,time
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
root=pathlib.Path(sys.argv[2]); hold=root/"hold-check"
for n in (10, 12):
    req={"out_rc":str(root/f"run-{n}.rc"), "out_jsonl":str(root/f"run-{n}.jsonl"),
         "out_stderr":str(root/f"run-{n}.stderr"), "timeout":5}
    (hold/"queue"/f"run-{n}.request.json").write_text(json.dumps(req))
class Proc:
    def poll(self): return None
class Server:
    proc=Proc()
    def set_log(self, path): pass
    def next_message(self, timeout): return {}
    def dispatch(self, msg): pass
    def close(self): pass
    def log_event(self, event):
        if event.get("_fleet") == "hold_turn_done" and event.get("run") == "run-12.jsonl":
            (hold/"release").touch()
class Runner:
    def __init__(self, cfg):
        self.cfg=cfg; self.thread_id="root"; self.boot_info={}; self.server=None
        self.turn_id=None; self.turn_status=None; self.interrupt_requested=False
    def boot(self): self.server=Server(); return self.server
    def turn(self):
        stem=pathlib.Path(self.cfg["out_jsonl"]).stem
        if stem == "run-10":
            (root/"first-started").write_text(str(time.monotonic()))
        if stem == "run-12":
            assert (root/"check-ended").exists(), "second turn started before check ended"
            (root/"next-started").write_text(str(int(time.time())))
        return 0
    def finish(self, rc): pass
    def handle_server_request(self, msg): pass
    def handle_notification(self, msg): pass
    def _classify_failure(self, exc): return 3
b.Runner=Runner
started=time.monotonic(); assert b.Holder(str(hold)).serve() == 0
assert float((root/"first-started").read_text()) - started < 2
PY2
[ -f "$auto/run-10.check.rc" ] && [ "$(cat "$auto/check-ended")" -le "$(cat "$auto/next-started")" ] && ok "Holder 双队列等 check 终态才领取下一轮" || bad "Holder/check 双队列互斥"

printf "while [ ! -f '%s' ]; do sleep .02; done; : > '%s'\n" "$auto/release-check-gate" "$auto/release-check-ended" > "$auto/run-15.check.commands"; : > "$auto/run-15.check.pending"
FOREMAN_SELFTEST=1 "$F" __start_auto_check "$auto" run 15 "$T/proj/app"
mkdir -p "$auto/hold-release-check/queue"; printf '{"thread_id":"root","idle_seconds":5}' > "$auto/hold-release-check/hold.json"
python3 -B - "$SKILL_DIR/scripts/codex_appserver.py" "$auto" <<'PY2' &
import importlib.util,json,pathlib,sys
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
root=pathlib.Path(sys.argv[2]); hold=root/"hold-release-check"; n=15
(hold/"queue"/f"run-{n}.request.json").write_text(json.dumps({"out_rc":str(root/f"run-{n}.rc"),"out_jsonl":str(root/f"run-{n}.jsonl"),"out_stderr":str(root/f"run-{n}.stderr"),"timeout":5}))
class Proc:
    def poll(self): return None
class Server:
    proc=Proc()
    def set_log(self,path): pass
    def next_message(self,timeout): return {}
    def dispatch(self,msg): pass
    def close(self): pass
    def log_event(self,event): pass
class Runner:
    def __init__(self,cfg): self.cfg=cfg; self.thread_id="root"; self.boot_info={}; self.server=None; self.turn_id=None; self.turn_status=None; self.interrupt_requested=False
    def boot(self): self.server=Server(); return self.server
    def turn(self): return 0
    def finish(self,rc): pass
    def handle_server_request(self,msg): pass
    def handle_notification(self,msg): pass
    def _classify_failure(self,exc): return 3
b.Runner=Runner; assert b.Holder(str(hold)).serve()==0
PY2
release_holder_pid=$!
for _ in $(seq 1 100); do [ -f "$auto/run-15.check.started" ] && break; sleep .02; done
: > "$auto/hold-release-check/release"
for _ in $(seq 1 100); do [ -f "$auto/hold-release-check/hold.rc" ] && break; sleep .02; done
release_fast=0; [ -f "$auto/hold-release-check/hold.rc" ] && [ ! -f "$auto/run-15.check.rc" ] && [ ! -f "$auto/release-check-ended" ] && release_fast=1
wait "$release_holder_pid" 2>/dev/null; release_holder_rc=$?
: > "$auto/release-check-gate"
for _ in $(seq 1 150); do [ -f "$auto/run-15.check.rc" ] && break; sleep .02; done
if [ "$release_fast" -eq 1 ] && [ "$release_holder_rc" -eq 0 ] && [ "$(cat "$auto/run-15.check.rc" 2>/dev/null)" = 0 ] && [ -f "$auto/release-check-ended" ]; then ok "release 先退出 Holder、再放行 detached check"; else bad "Holder release/check 屏障收尾"; fi

printf "while [ ! -f '%s' ]; do sleep .02; done; : > '%s'\n" "$auto/prior-check-gate" "$auto/prior-check-ended" > "$auto/run-16.check.commands"; : > "$auto/run-16.check.pending"; printf 0 > "$auto/run-16.rc"; printf restart > "$auto/run-16.thread"; printf restart > "$auto/run-17.thread"
FOREMAN_SELFTEST=1 "$F" __start_auto_check "$auto" run 16 "$T/proj/app"
for _ in $(seq 1 100); do [ -f "$auto/run-16.check.started" ] && break; sleep .02; done
[ -f "$auto/run-16.check.started" ] && [ ! -f "$auto/prior-check-ended" ] || bad "Holder 重启前 check 屏障未建立"
mkdir -p "$auto/hold-restart/queue"; printf '{"thread_id":"root","idle_seconds":5}' > "$auto/hold-restart/hold.json"
python3 -B - "$SKILL_DIR/scripts/codex_appserver.py" "$auto" <<'PY2' &
import importlib.util,json,pathlib,sys
spec=importlib.util.spec_from_file_location("bridge",sys.argv[1]); b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
root=pathlib.Path(sys.argv[2]); hold=root/"hold-restart"; n=17
(hold/"queue"/f"run-{n}.request.json").write_text(json.dumps({"out_rc":str(root/f"run-{n}.rc"),"out_jsonl":str(root/f"run-{n}.jsonl"),"out_stderr":str(root/f"run-{n}.stderr"),"timeout":5}))
class Proc:
    def poll(self): return None
class Server:
    proc=Proc()
    def set_log(self,path): pass
    def next_message(self,timeout): return {}
    def dispatch(self,msg): pass
    def close(self): pass
    def log_event(self,event):
        if event.get("_fleet")=="hold_started": (root/"restart-holder-started").touch()
        if event.get("_fleet")=="hold_turn_done": (hold/"release").touch()
class Runner:
    def __init__(self,cfg): self.cfg=cfg; self.thread_id="root"; self.boot_info={}; self.server=None; self.turn_id=None; self.turn_status=None; self.interrupt_requested=False
    def boot(self): self.server=Server(); return self.server
    def turn(self): assert (root/"prior-check-ended").exists(); (root/"restart-claimed").touch(); return 0
    def finish(self,rc): pass
    def handle_server_request(self,msg): pass
    def handle_notification(self,msg): pass
    def _classify_failure(self,exc): return 3
b.Runner=Runner; assert b.Holder(str(hold)).serve()==0
PY2
restart_holder_pid=$!
for _ in $(seq 1 100); do [ -f "$auto/restart-holder-started" ] && break; sleep .02; done
restart_waited=0; [ -f "$auto/restart-holder-started" ] && [ ! -f "$auto/restart-claimed" ] && [ ! -f "$auto/prior-check-ended" ] && restart_waited=1
: > "$auto/prior-check-gate"
wait "$restart_holder_pid"; restart_holder_rc=$?
if [ "$restart_waited" -eq 1 ] && [ "$restart_holder_rc" -eq 0 ] && [ -f "$auto/restart-claimed" ] && [ -f "$auto/prior-check-ended" ]; then ok "Holder 重启在屏障前等待上一轮 check"; else bad "Holder 重启越过 check 屏障"; fi

printf 'false\n' > "$auto/run-11.check.commands"; : > "$auto/run-11.check.pending"; printf 0 > "$auto/run-11.rc"; "$F" __auto_check "$auto" run 11 "$T/proj/app"
printf 'true\n' > "$auto/run-11.check.commands"; : > "$auto/run-11.check.pending"; rm -f "$auto/run-11.check.rc" "$auto/run-11.check.status"; "$F" __auto_check "$auto" run 11 "$T/proj/app"
[ ! -f "$auto/run-11.check.failed-command" ] && ok "成功重跑清理旧 failed-command" || bad "failed-command 残留"

printf 'here' > "$steer_dir/run-94.pr"; printf 'implement' > "$steer_dir/run-94.thread"; printf 0 > "$steer_dir/run-94.rc"; : > "$steer_dir/run-94.check.pending"; printf '%s' "$$" > "$steer_dir/run-94.check.pid"
before94="$(find "$steer_dir" -maxdepth 1 -name 'run-*' | sort)"; run94_out="$("$F" run 1 --thread implement --prompt "$T/brief.md" --title blocked-by-check 2>&1)"; run94_rc=$?; after94="$(find "$steer_dir" -maxdepth 1 -name 'run-*' | sort)"
if [ "$run94_rc" -ne 0 ] && printf '%s' "$run94_out" | grep -q CHECKING && [ "$before94" = "$after94" ]; then ok "同线程 CHECKING 守卫拒绝且不落新轮"; else bad "CHECKING 守卫或残留" "$run94_out"; fi
rm -f "$steer_dir"/run-94.*

printf '%s\n' '{"_fleet":"thread","threadId":"root"}' '{"method":"turn/completed","params":{"threadId":"root","turn":{"id":"turn","status":"completed"}}}' '{"_fleet":"turn_summary","threadId":"root","turnId":"turn","status":"completed"}' > "$steer_dir/run-93.jsonl"
: > "$steer_dir/run-93.stderr"; printf '## STATUS\nDONE\n' > "$steer_dir/run-93.last.md"; printf 0 > "$steer_dir/run-93.rc"; printf 1 > "$steer_dir/run-93.check.rc"; printf false > "$steer_dir/run-93.check.failed-command"; printf 'failed output\n' > "$steer_dir/run-93.check.log"; printf implement > "$steer_dir/run-93.role"
report_check_out="$("$F" report 1 93 2>&1)"
if printf '%s\n' "$report_check_out" | grep -q '需要人工/编排者判断' && printf '%s\n' "$report_check_out" | grep -q '失败命令: false'; then ok "report 完整 check FAIL 横幅"; else bad "report check FAIL 横幅" "$report_check_out"; fi
rm -f "$steer_dir"/run-93.*

printf '%s\n' '{"_fleet":"thread","threadId":"root"}' '{"method":"turn/completed","params":{"threadId":"root","turn":{"id":"turn","status":"completed"}}}' '{"_fleet":"turn_summary","threadId":"root","turnId":"turn","status":"completed","rc":6,"subtype":"no_report","terminal_reason":"最后一条消息缺 `## STATUS`"}' > "$steer_dir/run-92.jsonl"
: > "$steer_dir/run-92.stderr"; printf '完成\n' > "$steer_dir/run-92.last.md"; printf 6 > "$steer_dir/run-92.rc"; printf implement > "$steer_dir/run-92.role"; printf here > "$steer_dir/run-92.pr"; : > "$steer_dir/run-92.argv"
no_report_report="$($F report 1 92 2>&1)"; no_report_status="$($F status 1 2>&1)"
if printf '%s\n' "$no_report_report" | grep -q 'rc=6 / subtype=no_report'; then ok "report 顶部横幅反映缺交付报告"; else bad "report 缺交付报告横幅" "$no_report_report"; fi
if printf '%s\n' "$no_report_status" | grep -q 'run#92.*rc=6'; then ok "status 显示 no_report 的 rc=6"; else bad "status no_report rc" "$no_report_status"; fi
rm -f "$steer_dir"/run-92.*

printf '%s\n' '{"_fleet":"thread","threadId":"root"}' '{"_fleet":"turn_summary","threadId":"root","turnId":"turn","status":"completed"}' > "$steer_dir/run-95.jsonl"
: > "$steer_dir/run-95.check.pending"; printf 0 > "$steer_dir/run-95.rc"; printf 'FAILED: fixture' > "$steer_dir/run-95.check.status"
list_failed="$($F list 2>&1)"; rm -f "$steer_dir/run-95.check.status"; printf '%s' "$$" > "$steer_dir/run-95.check.pid"
list_checking="$($F list 2>&1)"; printf 999999 > "$steer_dir/run-95.check.pid"; list_gone="$($F list 2>&1)"
printf 0 > "$steer_dir/run-95.check.rc"; list_pass="$($F list 2>&1)"
rm -f "$steer_dir/run-95.check.rc" "$steer_dir/run-95.check.pending"; printf 'SKIPPED: fixture' > "$steer_dir/run-95.check.status"; list_skipped="$($F list 2>&1)"
printf 'UNCONFIGURED: fixture' > "$steer_dir/run-95.check.status"; list_unconfigured="$($F list 2>&1)"
list_failed_value="$(printf '%s\n' "$list_failed" | grep '^1[[:space:]]' | head -1)"; list_checking_value="$(printf '%s\n' "$list_checking" | grep '^1[[:space:]]' | head -1)"; list_gone_value="$(printf '%s\n' "$list_gone" | grep '^1[[:space:]]' | head -1)"
list_pass_value="$(printf '%s\n' "$list_pass" | grep '^1[[:space:]]' | head -1)"; list_skipped_value="$(printf '%s\n' "$list_skipped" | grep '^1[[:space:]]' | head -1)"; list_unconfigured_value="$(printf '%s\n' "$list_unconfigured" | grep '^1[[:space:]]' | head -1)"
if printf '%s' "$list_failed_value" | grep -q '  FAIL  ' && printf '%s' "$list_checking_value" | grep -q '  中  ' && printf '%s' "$list_gone_value" | grep -q 'FAIL（worker 消失）'; then ok "list 复用统一 check 判定"; else bad "list check 六态口径" "$list_failed_value / $list_checking_value / $list_gone_value"; fi
if printf '%s' "$list_pass_value" | grep -q '  PASS  ' && printf '%s' "$list_skipped_value" | grep -q '  跳过  ' && printf '%s' "$list_unconfigured_value" | grep -q '  未配置  '; then ok "list 补齐 PASS/跳过/未配置"; else bad "list check 终态口径" "$list_pass_value / $list_skipped_value / $list_unconfigured_value"; fi
rm -f "$steer_dir"/run-95.*

manual_before="$(find "$steer_dir" -name 'check-*.log' | wc -l | tr -d ' ')"; FOREMAN_SELFTEST=1 FOREMAN_CHECK_LOG_STAMP=fixed "$F" check 1 true >/dev/null; FOREMAN_SELFTEST=1 FOREMAN_CHECK_LOG_STAMP=fixed "$F" check 1 true >/dev/null
manual_after="$(find "$steer_dir" -name 'check-*.log' | wc -l | tr -d ' ')"
[ "$manual_after" -eq $((manual_before+2)) ] && ok "手动 check 同秒日志名唯一" || bad "手动 check 日志覆盖"

echo "== claude 引擎 =="
claude_replay_out="$(python3 -B "$SKILL_DIR/tests/claude_replay.py" --selftest 2>&1)"; claude_replay_rc=$?
# 每条用例只看自己的 PASS / FAIL 行：claude_replay.py 里每个用例都在独立的 case() 里失败互不牵连
# （issue #27），这里不能再拿整体 claude_replay_rc 当前置条件，否则任何一条用例失败就会把其余
# 二十多条一起标红。必须同时要求「有自己的 PASS 行」且「没有自己的 FAIL 行」，只看 PASS 会被
# 「先 PASS 后 FAIL」的输出骗过去。
for claude_case in snapshot_date_normalization success report_marker_missing report_marker_present mcp_private_cleanup first_line_paths deny eof no_session bad_json bad_json_raw_drain unknown question_timeout signal signal_ignore_hard_deadline startup_signal startup_pre_popen_signal mcp_missing invalid_decision invalid_decision_deny forbidden closeout non_closeout_graphql command_segments_quoted_redirection deny_rules_no_false_positive deny_rules_shared_source success_stderr_warning success_full_bypass_argv resume_mismatch_no_ledger_write full_access_strict_boolean review_tools_only full_access; do
  if printf '%s\n' "$claude_replay_out" | grep -q "claude replay: ${claude_case} PASS" \
     && ! printf '%s\n' "$claude_replay_out" | grep -q "claude replay: ${claude_case} FAIL"; then
    ok "Claude 回放：${claude_case}"
  else
    bad "Claude 回放：${claude_case}" "$(printf '%s\n' "$claude_replay_out" | grep "claude replay: ${claude_case} FAIL" | head -1 | cut -c1-160)"
  fi
done
expect_rc "Claude 回放整体退出码 0" 0 test "$claude_replay_rc" -eq 0

echo "== claude 摘要器 =="
python3 -B "$SKILL_DIR/tests/claude_events_replay.py" --selftest && ok "claude 事件夹具与旧引擎黄金输出" || bad "claude 事件夹具与旧引擎黄金输出"

expect_rc "Claude --model haiku 经用户同意可建线程" 0 env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=success "$F" run 1 --role implement --thread claude-haiku --engine claude --model haiku --model-consent "同意这轮用 haiku" --effort low --prompt "$T/brief.md" --title haiku --timeout 30 --no-check
claude_req="$(find "$steer_dir" -maxdepth 1 -name 'run-*.request.json' -print | sort -V | tail -1)"
python3 - "$claude_req" <<'PY2' && ok "Claude 首轮写 session 且 argv 使用真实模板" || bad "Claude 首轮 argv / session"
import json,pathlib,sys
p=pathlib.Path(sys.argv[1]); stem=str(p)[:-len('.request.json')]
m=json.load(open(p.parent/'meta.json')); assert m['threads']['claude-haiku']['ref']=='session-replay-001'
a=pathlib.Path(stem+'.argv').read_bytes().split(b'\0'); assert b'claude_replay.py' in a[0] and b'--permission-mode' in a and b'auto' in a
PY2
expect_grep "Claude 位置块写轮数与美元预算" 'Claude 预算：工具调用轮数上限 80、预算 \$5' cat "${claude_req%.request.json}.prompt.md"
cat > "$T/mixed-title.md" <<'TITLE'
# 续：用真 agy 1.5.22 验证 `--model opus / sonnet` 简写，检查中英混排的派发标题在第六十个字符之后截断。
TITLE
if FOREMAN_SELFTEST=1 PYTHONIOENCODING=ascii "$F" __prompt_title "$T/mixed-title.md" > "$T/title.utf8" &&
   python3 - "$T/mixed-title.md" "$T/title.utf8" <<'PY2'
import pathlib, sys
heading = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").strip()[2:]
assert pathlib.Path(sys.argv[2]).read_bytes() == heading[:60].encode("utf-8")
PY2
then ok "PYTHONIOENCODING=ascii 时仍输出完整 UTF-8 标题"; else bad "ASCII 环境下的 UTF-8 标题"; fi
expect_rc "Claude resume 轮次成功" 0 env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=success "$F" run 1 --thread claude-haiku --prompt "$T/mixed-title.md" --timeout 30 --no-check
claude_resume_req="$(find "$steer_dir" -maxdepth 1 -name 'run-*.request.json' -print | sort -V | tail -1)"
python3 - "$claude_resume_req" "$T/mixed-title.md" <<'PY2' && ok "续跑未指定 --title：混排标题保留前 60 个字符，请求是合法 UTF-8 JSON" || bad "混排任务书标题截断"
import json, pathlib, sys
request = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
title = pathlib.Path(sys.argv[2]).read_text(encoding="utf-8").strip()[2:]
assert len(title) > 60
assert request["thread_title"].split(": ", 1)[1] == title[:60]
PY2
python3 - "$claude_resume_req" <<'PY2' && ok "Claude resume argv 带同一 session" || bad "Claude resume argv"
import pathlib,sys
p=pathlib.Path(sys.argv[1]); a=pathlib.Path(str(p)[:-len('.request.json')]+'.argv').read_bytes().split(b'\0')
i=a.index(b'--resume'); assert a[i+1]==b'session-replay-001'
PY2

python3 -B "$SKILL_DIR/tests/watch_selftest.py" && ok "watch 首扫、交接、换代、跨项目、连续提问和权限回放" || bad "watch 标记回放"

# 先挂再派，覆盖从未出现过的轮号；多等一个周期验证不重复。
expect_rc "watch 独立测试票登记" 0 "$F" here watch-run
"$F" watch --issue watch-run,watch-test --timeout 15 > "$T/watch.out" &
watch_pid=$!
for _ in $(seq 1 100); do grep -q '^watch 项目=proj' "$T/watch.out" && break; sleep .1; done
expect_no_grep "watch 覆盖的 detach 不提醒" "无人等待" env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=success "$F" run watch-run --role implement --thread watch-claude --engine claude --prompt "$T/brief.md" --title watch --timeout 30 --detach --no-check
watch_dir="$FOREMAN_HOME/projects/proj/issues/another/watch-test"
mkdir -p "$watch_dir"
printf 4 > "$watch_dir/review-1.rc"
printf 130 > "$watch_dir/run-2.rc"; touch "$watch_dir/run-2.cancelled" "$watch_dir/run-3.lost"
wait "$watch_pid"
if [ "$(grep -c '线程=watch-claude run#1 DONE rc=0' "$T/watch.out")" = 1 ] &&
   [ "$(grep -c 'proj/another .*review#1 DONE rc=4 .*foreman report watch-test review1' "$T/watch.out")" = 1 ] &&
   grep -q 'run#2 CANCELLED' "$T/watch.out" && grep -q 'run#3 DEAD' "$T/watch.out"; then
  ok "watch 跨仓纳入新轮次且每个终态只报一次"
else bad "watch 终态" "$(cat "$T/watch.out")"; fi
grep -q '^watch 到期 事件=4' "$T/watch.out" && [ ! -e "$FOREMAN_HOME/listeners/watch-$watch_pid.json" ] &&
  ok "watch 到期总结并注销" || bad "watch 到期或注销"
printf '{"pid":%s,"project":"proj","issues":[],"targets":null,"ttl":90}' "$$" > "$FOREMAN_HOME/listeners/stale.json"
env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=question_answered "$F" run 1 --role implement --thread claude-question --engine claude --prompt "$T/brief.md" --title question --question-timeout 10 --detach --no-check >"$T/uncovered.out" 2>"$T/uncovered.err"
if [ "$?" -eq 0 ] && grep -q '无人等待.*foreman watch' "$T/uncovered.err" &&
   ! grep -q '无人等待' "$T/uncovered.out" && tail -1 "$T/uncovered.out" | grep -q '^==> run #[0-9]* 已在后台启动'; then
  ok "残留登记不抑制 run --detach 的 stderr 提醒，stdout 末行不变"
else bad "run --detach 提醒或成功末行"; fi
rm -f "$FOREMAN_HOME/listeners/stale.json"
question_req="$(find "$steer_dir" -maxdepth 1 -name 'run-*.request.json' -print | sort -V | tail -1)"
question_stem="${question_req%.request.json}"
for _ in $(seq 1 100); do [ -f "$question_stem.questions.json" ] && break; sleep 0.05; done
once_out="$("$F" watch --all-projects --issue 1 --once --timeout 4)"
if grep -q '线程=claude-question .* WAITING .*foreman questions 1' <<< "$once_out" && [ "$(wc -l <<< "$once_out")" -eq 2 ]; then
  ok "watch --once 立即报告已有 WAITING 后退出"
else bad "watch --once WAITING" "$once_out"; fi
questions_out="$("$F" questions 1 2>&1)"
question_qid="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["questions"][0]["id"])' "$question_stem.questions.json" 2>/dev/null)"
if [ -n "$question_qid" ] && printf '%s\n' "$questions_out" | grep -q "$question_qid"; then ok "Claude 提问可由 foreman questions 列出 qid"; else bad "Claude questions 未列出问题或 qid" "$questions_out"; fi
expect_rc "Claude 提问经 foreman answer 写回答" 0 "$F" answer 1 --qid "$question_qid" "蓝色"
for _ in $(seq 1 100); do [ -f "$question_stem.rc" ] && break; sleep 0.05; done
python3 - "$question_stem" <<'PY2' && ok "Claude 提问回答消费、MCP 回包与事件顺序" || bad "Claude 提问回答回路"
import json,pathlib,sys
s=pathlib.Path(sys.argv[1]); events=[json.loads(x) for x in pathlib.Path(str(s)+'.jsonl').read_text().splitlines() if x]
states=[e['_foreman']['state'] for e in events if e.get('_foreman',{}).get('type')=='question']
answer=next(e for e in events if e.get('type')=='foreman_replay_answer')['answers']['选择颜色？']
meta=json.load(open(str(s)+'.claude.json'))
assert states==['asked','answered'] and answer=='蓝色'
assert pathlib.Path(str(s)+'.questions.answered.json').is_file() and not pathlib.Path(str(s)+'.questions.json').exists()
assert not pathlib.Path(str(s)+'.mcp.json').exists() and isinstance(meta['mcp_servers'],list) and 'mcp_config' not in meta
assert pathlib.Path(str(s)+'.rc').read_text().strip()=='0'
PY2

cat >> "$FOREMAN_HOME/config.toml" <<'EOF'

[roles.noclaude]
engine = "codex"
model = "gpt-5.6-terra"
effort = "low"
EOF
cp "$FOREMAN_HOME/roles/mechanical.md" "$FOREMAN_HOME/roles/noclaude.md"
expect_grep "角色缺 claude 档位拒绝" "没有 claude 档位" env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" "$F" run 1 --thread no-claude-tier --role noclaude --engine claude --prompt "$T/brief.md" --title missing
python3 - "$FOREMAN_HOME/config.toml" <<'PY2'
import pathlib,re,sys
p=pathlib.Path(sys.argv[1]); s=p.read_text(); s=re.sub(r'(\[engines\.claude\][^\[]*?concurrency\s*=\s*)3',r'\g<1>0',s,count=1); p.write_text(s)
PY2
expect_grep "Claude 独立池满拒绝" "claude 线程在跑" env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" "$F" run 1 --role implement --thread claude-pool-full --engine claude --prompt "$T/brief.md" --title pool --detach --no-check
python3 - "$FOREMAN_HOME/config.toml" <<'PY2'
import pathlib,re,sys
p=pathlib.Path(sys.argv[1]); s=p.read_text(); s=re.sub(r'(\[engines\.claude\][^\[]*?concurrency\s*=\s*)0',r'\g<1>3',s,count=1); p.write_text(s)
PY2

expect_rc "Claude 复审使用只读工具集" 0 env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=success "$F" review 1 --engine claude --model sonnet --model-consent "同意这轮复审用 sonnet" --effort low --timeout 30 --out "$T/review-archive/sub/R1.md"
claude_review_req="$(find "$steer_dir" -maxdepth 1 -name 'review-*.request.json' -print | sort -V | tail -1)"
python3 - "$claude_review_req" <<'PY2' && ok "Claude 复审 argv / MCP / 标记契约" || bad "Claude 复审契约"
import json,pathlib,sys
p=pathlib.Path(sys.argv[1]); stem=str(p)[:-len('.request.json')]; req=json.load(open(p))
argv=pathlib.Path(stem+'.argv').read_bytes().split(b'\0'); settings=json.load(open(stem+'.settings.json')); meta=json.load(open(stem+'.claude.json'))
events=[json.loads(line) for line in pathlib.Path(stem+'.jsonl').read_text().splitlines() if line]
assert req['review_readonly']=='tools_only' and req['inherit_user_mcp'] is False and req['question_timeout']==0
assert b'--no-session-persistence' in argv and b'--tools' in argv and b'Read,Glob,Grep' in argv
assert meta['mcp_servers']==['foreman'] and all(x in settings['permissions']['deny'] for x in ('Bash(*)','Write(*)','Edit(*)','MultiEdit(*)'))
assert events[0]['_foreman']['review_readonly']=='tools_only'
PY2
expect_grep "Claude 复审报告展示用户同意原话" "本轮模型的用户同意原话: 同意这轮复审用 sonnet" "$F" report 1 "$(basename "${claude_review_req%.request.json}" | tr -d '-')"
if [ -s "$T/review-archive/sub/R1.md" ] && cmp -s "$T/review-archive/sub/R1.md" "${claude_review_req%.request.json}.last.md"; then ok "review --out 由脚本把报告拷到指定文件"; else bad "review --out 拷贝" "$T/review-archive/sub/R1.md 不存在或与 last.md 不一致"; fi
expect_grep "report 点明复审报告原文路径" "原文存在: ${claude_review_req%.request.json}.last.md" "$F" report 1 "$(basename "${claude_review_req%.request.json}" | tr -d '-')"
expect_grep "report 点明 --out 拷贝位置" "已按 --out 拷到: .*/review-archive/sub/R1.md$" "$F" report 1 "$(basename "${claude_review_req%.request.json}" | tr -d '-')"
expect_grep "Claude 复审拒绝 --full-access" "未知参数" "$F" review 1 --engine claude --full-access x
expect_grep "Claude steer 只排下一轮" "claude 引擎：steer 已排队，下一轮 run 生效（当前轮不中断）" "$F" steer 1 --thread claude-haiku "只使用追加说明"
expect_grep "status 标出 Claude 待生效 steer" "claude.*NEXT" "$F" status 1
expect_grep "Claude 非法派发不消费 steer" "--max-turns 必须是正整数" env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" "$F" run 1 --thread claude-haiku --prompt "$T/brief.md" --title steer-invalid --max-turns 0 --no-check
expect_grep "Claude 非法派发后仍显示 NEXT" "claude.*NEXT" "$F" status 1
expect_rc "Claude 下一轮消费 steer" 0 env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=success "$F" run 1 --thread claude-haiku --prompt "$T/brief.md" --title steer-next --timeout 30 --no-check
claude_steer_req="$(find "$steer_dir" -maxdepth 1 -name 'run-*.request.json' -print | sort -V | tail -1)"
python3 - "${claude_steer_req%.request.json}.prompt.md" <<'PY2' && ok "Claude steer 位于位置块后、任务书前" || bad "Claude steer 与位置块顺序错误"
import pathlib, sys
text = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
assert text.startswith("# 本轮位置")
position_end = text.index("\n\n---\n\n")
steer = text.index("## 编排者追加说明")
body = text.index("\ntask\n")
assert position_end < steer < body and "只使用追加说明" in text[steer:body]
PY2
cat > "$T/doctor-claude-user.json" <<'EOF'
{"mcpServers":{"secret-server":{"type":"http","command":"sentinel-command","url":"https://sentinel-token.example","headers":{"Authorization":"sentinel-token"},"env":{"API_TOKEN":"sentinel-token"}}}}
EOF
FOREMAN_SELFTEST=1 FOREMAN_CLAUDE_USER_CONFIG="$T/doctor-claude-user.json" python3 "$SKILL_DIR/scripts/claude_code.py" doctor-config --output-dir "$T/doctor-config" --work-dir "$T/proj/app" >/dev/null
if ! grep -q 'sentinel-token' "$T/doctor-config/mcp.json" && grep -q '<redacted>' "$T/doctor-config/mcp.json"; then ok "doctor MCP 配置不落真实凭证"; else bad "doctor MCP 配置泄漏哨兵凭证"; fi
rm -rf "$T/doctor-config"
mkdir -p "$T/non-git"
doctor_out="$(cd "$T/non-git" && TMPDIR="$T" FOREMAN_SELFTEST=1 FOREMAN_CLAUDE_USER_CONFIG="$T/doctor-claude-user.json" "$F" doctor 2>&1)" || true
if printf '%s\n' "$doctor_out" | grep -q -- '--- claude ---'; then ok "doctor 非 git 目录仍输出 claude 节"; else bad "doctor 非 git 目录缺 claude 节"; fi
if ! find "$T" -maxdepth 1 -type d -name 'foreman-doctor-claude.*' | grep -q .; then ok "doctor Claude 临时配置已清理"; else bad "doctor Claude 临时配置残留"; fi

# 快照夹具在基线生成，保存完整归一化 JSON；失败直接打印逐字段 unified diff。
snapshot_mode=(--compare "$SKILL_DIR/tests/fixtures/codex-snapshot/dispatch.json")
[ "${FOREMAN_UPDATE_CODEX_SNAPSHOT:-}" = 1 ] && snapshot_mode=(--write "$SKILL_DIR/tests/fixtures/codex-snapshot/dispatch.json")
snapshot_out="$(python3 -B "$SKILL_DIR/tests/claude_replay.py" --codex-snapshot --d1 "$steer_dir" --d2 "$d2" --tmp-root "$T" --skill-dir "$SKILL_DIR" "${snapshot_mode[@]}" 2>&1)"; snapshot_rc=$?
if [ "$snapshot_rc" -eq 0 ]; then ok "Codex 分发完整快照：run / resume / writable / full-access / mechanical / review / hold argv 不变"
else bad "Codex 分发快照漂移（下方为逐字段 diff）"; printf '%s\n' "$snapshot_out"; fi
snapshot_mutation_out="$(python3 -B "$SKILL_DIR/tests/claude_replay.py" --codex-snapshot --d1 "$steer_dir" --d2 "$d2" --tmp-root "$T" --skill-dir "$SKILL_DIR" --compare "$SKILL_DIR/tests/fixtures/codex-snapshot/dispatch.json" --mutate-codex-argv 2>&1)"; snapshot_mutation_rc=$?
if [ "$snapshot_mutation_rc" -eq 1 ] && printf '%s\n' "$snapshot_mutation_out" | grep -q -- '--deliberate-snapshot-mutation'; then ok "Codex 分发快照能检出 argv 参数漂移"
else bad "Codex 分发快照未检出故意参数漂移" "$snapshot_mutation_out"; fi
expect_rc "Claude steer 只消费一次" 0 env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=success "$F" run 1 --thread claude-haiku --prompt "$T/brief.md" --title steer-once --timeout 30 --no-check
claude_steer_next="$(find "$steer_dir" -maxdepth 1 -name 'run-*.request.json' -print | sort -V | tail -1)"
if ! grep -q '^## 编排者追加说明$' "${claude_steer_next%.request.json}.prompt.md"; then ok "Claude steer 下下轮不重复"; else bad "Claude steer 被重复消费"; fi
mkdir -p "$T/nogit-cleanup"
(cd "$T/nogit-cleanup" && "$F" init >/dev/null && "$F" here 91 >/dev/null)
nogit91_dir="$FOREMAN_HOME/projects/nogit-cleanup/issues/_nogit/91"
start_fixture_hold "$nogit91_dir/hold-implement"; nogit91_pid=$fixture_pid
make_hold_fixture "$nogit91_dir" implement 1 "$nogit91_pid" here implement
rm -f "$nogit91_dir/hold-implement/queue/run-1.request.json"
printf 0 > "$nogit91_dir/run-1.rc"
printf '{"run":"run-1"}' > "$nogit91_dir/hold-implement/active.json"
nogit91_out="$(cd "$T/nogit-cleanup" && "$F" cleanup 91 --force 2>&1)"; nogit91_rc=$?
if [ "$nogit91_rc" -eq 0 ] && [ ! -e "$nogit91_dir" ] && ! kill -0 "$nogit91_pid" 2>/dev/null; then ok "非 git 票 cleanup --force 释放执行体并删除账本"; else bad "非 git 票 cleanup --force" "rc=$nogit91_rc $nogit91_out"; fi
wait "$nogit91_pid" 2>/dev/null || true

# 其他用户的进程复用 PID：用真实 pid 1（root）做夹具，不 mock、不发信号。
(cd "$T/nogit-cleanup" && "$F" here 92 >/dev/null)
other92_dir="$FOREMAN_HOME/projects/nogit-cleanup/issues/_nogit/92"
make_hold_fixture "$other92_dir" implement 1 1 here implement
other92_hold_rc=0; python3 "$SKILL_DIR/scripts/codex_appserver.py" hold-process "$other92_dir/hold-implement" >/dev/null 2>&1 || other92_hold_rc=$?
if [ "$other92_hold_rc" -eq 1 ]; then ok "其他用户进程复用 PID 判为确定不是本执行体"; else bad "pid 1 夹具 hold-process 应返回 1" "rc=$other92_hold_rc"; fi
other92_line="$(cd "$T/nogit-cleanup" && "$F" status 92 2>&1 | grep 'run#1' | head -1)"
case " $other92_line " in *" DEAD "*) ok "其他用户进程复用 PID 的排队轮显示 DEAD" ;; *) bad "pid 1 夹具排队轮应为 DEAD" "$other92_line" ;; esac
other92_out="$(cd "$T/nogit-cleanup" && "$F" cleanup 92 --force 2>&1)"; other92_rc=$?
if [ "$other92_rc" -eq 0 ] && [ ! -e "$other92_dir" ]; then ok "其他用户进程复用 PID 时 cleanup 只清账本、不发信号"; else bad "pid 1 夹具 cleanup" "rc=$other92_rc $other92_out"; fi

# wait 开始前已是 DEAD 的轮次（带不带 .lost）都不纳入，只提示；wait 期间失联才返回 1。
(cd "$T/nogit-cleanup" && "$F" here 93 >/dev/null)
dead93_dir="$FOREMAN_HOME/projects/nogit-cleanup/issues/_nogit/93"
mkdir -p "$dead93_dir"; printf 'implement' > "$dead93_dir/run-1.thread"; : > "$dead93_dir/run-1.argv"
(cd "$T/nogit-cleanup" && "$F" wait 93 --timeout 1 --no-report >/dev/null 2>&1); dead93_rc=$?
if [ "$dead93_rc" -eq 0 ]; then ok "wait 不把无 .lost 的历史 DEAD 轮当失败"; else bad "历史 DEAD 轮 wait 应返回 0" "rc=$dead93_rc"; fi
printf '常驻执行体失联' > "$dead93_dir/run-1.lost"
dead93_out="$(cd "$T/nogit-cleanup" && "$F" wait 93 --timeout 1 --no-report 2>&1)"; dead93_rc=$?
if [ "$dead93_rc" -eq 0 ] && grep -q '另有 1 个失联（DEAD）轮次在 wait 开始前已结束，未纳入：93 run#1' <<< "$dead93_out"; then ok "wait 对开始前已带 .lost 的 DEAD 轮返回 0 并提示"; else bad "开始前带 .lost 的 DEAD 轮 wait 应返回 0 并提示" "rc=$dead93_rc $dead93_out"; fi
(cd "$T/nogit-cleanup" && "$F" cleanup 93 --force >/dev/null 2>&1) || true

# wait 期间执行体失联：只 kill 自测自己起的夹具进程，wait 应返回 1。
(cd "$T/nogit-cleanup" && "$F" here 94 >/dev/null)
live94_dir="$FOREMAN_HOME/projects/nogit-cleanup/issues/_nogit/94"
start_fixture_hold "$live94_dir/hold-implement"; live94_pid=$fixture_pid
make_hold_fixture "$live94_dir" implement 1 "$live94_pid" here implement
live94_state="$(cd "$T/nogit-cleanup" && "$F" status 94 2>&1 | grep 'run#1' | head -1)"
(cd "$T/nogit-cleanup" && "$F" wait 94 --timeout 20 --interval 1 --no-report >"$T/live94.out" 2>&1; echo $? > "$T/live94.rc") &
live94_wait=$!
for _ in $(seq 1 100); do grep -q '等待 1 个会话' "$T/live94.out" && break; sleep .1; done
listener_probe=(python3 "$SKILL_DIR/scripts/watch.py" covered "$FOREMAN_HOME" nogit-cleanup _nogit 94 run)
if "${listener_probe[@]}" 1 && ! "${listener_probe[@]}" 2; then
  ok "wait 登记仅覆盖快照内的轮次"
else bad "wait 登记范围"; fi
sleep 2; kill "$live94_pid" 2>/dev/null; wait "$live94_pid" 2>/dev/null || true
wait "$live94_wait" 2>/dev/null || true
if "${listener_probe[@]}" 1; then bad "wait 结束仍有登记"; else ok "wait 结束后不再覆盖"; fi
live94_rc="$(cat "$T/live94.rc" 2>/dev/null)"
if [ "$live94_rc" = 1 ] && grep -q 'DEAD' "$T/live94.out"; then ok "wait 期间执行体失联返回 1"; else bad "wait 期间执行体失联应返回 1" "rc=$live94_rc state=$live94_state $(cat "$T/live94.out" 2>/dev/null)"; fi
(cd "$T/nogit-cleanup" && "$F" cleanup 94 --force >/dev/null 2>&1) || true

# ps 不可用（假 ps 输出垃圾并退出 1）时，读不到 argv 的进程仍按不能确定处理。
mkdir -p "$T/noeps-bin" "$T/noeps-hold"
printf '#!/bin/sh\necho garbage\nexit 1\n' > "$T/noeps-bin/ps"; chmod +x "$T/noeps-bin/ps"
printf '1' > "$T/noeps-hold/bridge.pid"
cat > "$T/noeps-probe.py" <<'PY2'
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import codex_appserver as b
with patch.object(b, "process_argv", side_effect=PermissionError("fixture")), patch.object(b.os, "kill") as send:
    rc = b.main(sys.argv[2:])
    send.assert_not_called()
    sys.exit(rc)
PY2
noeps_hold_rc=0; PATH="$T/noeps-bin:$PATH" "$REAL_PYTHON" "$T/noeps-probe.py" "$SKILL_DIR/scripts" hold-process "$T/noeps-hold" >/dev/null 2>&1 || noeps_hold_rc=$?
noeps_ver_rc=0; PATH="$T/noeps-bin:$PATH" "$REAL_PYTHON" "$T/noeps-probe.py" "$SKILL_DIR/scripts" hold-verified "$T/noeps-hold" >/dev/null 2>&1 || noeps_ver_rc=$?
if [ "$noeps_hold_rc" -eq 0 ] && [ "$noeps_ver_rc" -eq 2 ]; then ok "ps 不可用且读不到 argv 时按存活处理（hold-process 0，hold-verified 2）"; else bad "ps 不可用时的判活" "hold=$noeps_hold_rc verified=$noeps_ver_rc"; fi

echo "== 角色与指定模型 =="
expect_rejection() {
  local name="$1" message="$2" out rc
  shift 2
  out="$("$@" 2>&1)"; rc=$?
  if [ "$rc" -eq 1 ] && printf '%s\n' "$out" | grep -Fq -- "$message"; then
    ok "$name"
  else
    bad "$name" "rc=$rc $out"
  fi
}
expect_rc "角色与指定模型测试登记" 0 "$F" here role-model
model_dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/role-model/meta.json' -print -quit)")"
model_run=("$F" run role-model --prompt "$T/brief.md" --title model-guard --timeout 30 --no-check)
role_error='必须用 --role <角色>；续已有线程用 --thread <名>'
expect_rejection "首轮缺 --role 拒绝" "$role_error" "${model_run[@]}"
expect_rejection "新 --thread 缺 --role 拒绝" "$role_error" "${model_run[@]}" --thread new-worker
expect_rejection "run 未经同意改模型被拒" "指定模型是 gpt-6.3-astra" "${model_run[@]}" --role implement --model alternate-model
expect_rejection "空白原话不能放行模型偏离" '带 --model-consent "<原话>"' "${model_run[@]}" --role implement --model alternate-model --model-consent " "
expect_rejection "pi 角色模型为空时显式改模型须同意" "指定模型是 （未配置）" "${model_run[@]}" --role pi-no-model --engine pi --model alternate-model
expect_rejection "review 未经同意改模型被拒" "指定模型是 gpt-6.3-astra" "$F" review role-model --model alternate-model
expect_rejection "run 的 --model-consent 缺值时不吞下一个选项" "--model-consent 必须带用户原话" "${model_run[@]}" --role implement --model alternate-model --model-consent --detach
expect_rejection "review 的 --model-consent 缺值时不吞下一个选项" "--model-consent 必须带用户原话" "$F" review role-model --model alternate-model --model-consent --detach
cp "$T/brief.md" "$model_dir/run-1.prompt.md"
expect_rc "run 指定同一模型无需同意" 4 "${model_run[@]}" --role implement --model gpt-6.3-astra --prompt "$model_dir/run-1.prompt.md"
python3 -B - "$SKILL_DIR/scripts" "$model_dir" <<'PY2' && ok "仅预置任务书仍建立首轮绑定" || bad "孤立任务书误判老线程"
import sys
sys.path.insert(0, sys.argv[1])
from thread_model import read_binding
assert read_binding(sys.argv[2], "implement")["run"] == 1
PY2
expect_rejection "已有 implement 也不能隐式省略角色" "$role_error" "${model_run[@]}"
expect_rc "为其他场景建 mechanical 线程" 4 "${model_run[@]}" --role mechanical --thread worker
expect_rc "续已有线程可省略角色" 4 "${model_run[@]}" --thread worker --effort high
python3 - "$model_dir/run-3.request.json" <<'PY2' && ok "续线程沿用 mechanical 模型且 --effort 可调" || bad "续线程角色 / 模型 / 推理档"
import json,pathlib,sys
req=pathlib.Path(sys.argv[1]); values=json.loads(req.read_text())
assert req.with_suffix("").with_suffix(".role").read_text()=="mechanical"
assert values["model"]=="gpt-6.1-terra" and values["effort"]=="high"
PY2
expect_rc "closeout 无需 --role" 4 "${model_run[@]}" --closeout
if [ "$(cat "$model_dir/run-4.thread")" = worker ] && [ "$(cat "$model_dir/run-4.role")" = closeout ]; then
  ok "closeout 续同一 mechanical 线程"
else
  bad "closeout 线程 / 角色记录"
fi
"${model_run[@]}" --role implement --thread alternate --model alternate-model --model-consent x > "$T/model-consent.out" 2> "$T/model-consent.stderr"; model_rc=$?
if [ "$model_rc" -eq 4 ] && [ "$(cat "$model_dir/run-5.model-consent")" = x ] &&
    grep -Fq '本轮模型的用户同意原话: x' "$T/model-consent.stderr" &&
    python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["model"]=="alternate-model"' "$model_dir/run-5.request.json"; then
  ok "run 经同意派发其他模型并记录原话"
else
  bad "run 模型同意留痕" "rc=$model_rc"
fi
expect_grep "run 报告展示用户同意原话" "本轮模型的用户同意原话: x" "$F" report role-model 5

python3 -B "$SKILL_DIR/tests/thread_model_selftest.py" "$F" "$T" "$model_dir" &&
  ok "四引擎模型绑定、收尾、配置变更、老线程、原子发布与损坏拒绝" || bad "线程模型绑定"

source "$SKILL_DIR/tests/antigravity_selftest.sh"
antigravity_selftest

echo
echo "通过 $pass 项，失败 ${#fails[@]} 项${fails[@]:+：}"; for f in "${fails[@]:-}"; do [ -n "$f" ] && echo "  - $f"; done
[ "$KEEP" -eq 1 ] && echo "保留临时目录: $T" || rm -rf "$T"
[ "${#fails[@]}" -eq 0 ]
