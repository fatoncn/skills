# 由 selftest.sh 调用。使用真实的派发入口、常驻 bridge 和本地协议替身。
dispatch_selftest() {
  local FOREMAN_HOME="$T/dispatch-home" FOREMAN_CODEX_BIN="$T/codex-ok" dir out rc kind
  local args=()
  export FOREMAN_CODEX_BIN FOREMAN_HOME
  "$F" setup --codex-home shared >/dev/null && "$F" setup --confirm >/dev/null && "$F" init >/dev/null || { bad "派发测试初始化"; return; }
  cat > "$FOREMAN_CODEX_BIN" <<'PY'
#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path

if sys.argv[1] != "app-server":
    sys.exit(0)

def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)

for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    method = request["method"]
    result = {}
    if method in ("thread/start", "thread/resume"):
        gate = os.environ.get("DISPATCH_BUSY_GATE")
        if gate:
            while not Path(gate).exists():
                time.sleep(.05)
            send(id=request["id"], error={"code": -1, "message": "already has an active writer"})
            continue
        result = {"thread": {"id": "dispatch-thread"}}
    if method == "turn/start":
        result = {"turn": {"id": "dispatch-turn"}}
    send(id=request["id"], result=result)
    if method == "turn/start":
        turn = {"threadId": "dispatch-thread", "turnId": "dispatch-turn"}
        send(method="item/completed", params={**turn, "item": {
            "type": "agentMessage", "phase": "final_answer", "text": "## STATUS\nDONE\n## 总体印象"}})
        send(method="turn/completed", params={**turn, "turn": {"id": "dispatch-turn", "status": "completed"}})
PY
  chmod +x "$FOREMAN_CODEX_BIN"
  "$F" here dispatch-test >/dev/null || { bad "派发测试登记"; return; }
  dir="$(dirname "$(find "$FOREMAN_HOME/projects/proj/issues" -path '*/dispatch-test/meta.json' -print -quit)")"
  for kind in run review; do
    args=()
    [ "$kind" != run ] || args=(--role implement --prompt "$T/brief.md" --no-check)
    "$F" "$kind" dispatch-test ${args[@]+"${args[@]}"} --engine codex --title pipe --detach 2>&1 | head -1
    rc=${PIPESTATUS[0]}
    for _ in $(seq 1 200); do [ -s "$dir/$kind-1.rc" ] && break; sleep .05; done
    if [ "$rc" = 0 ] && [ "$(cat "$dir/$kind-1.rc" 2>/dev/null)" = 0 ] && grep -q 'turn/completed' "$dir/$kind-1.jsonl"; then
      ok "$kind --detach 接 head -1 后执行体接手并完成"
    else bad "$kind --detach 接 head -1 后执行体接手并完成" "派发 rc=$rc"; fi
  done
  "$F" release dispatch-test >/dev/null
  for kind in run review; do
    args=()
    [ "$kind" != run ] || args=(--role implement --prompt "$T/brief.md")
    # 读到首行时 TERM 派发者，此时它还未发布 pid，上一轮已经 DONE。
    python3 - "$F" "$kind" dispatch-test ${args[@]+"${args[@]}"} --title interrupt --detach <<'PY'
import signal, subprocess, sys
with subprocess.Popen(sys.argv[1:], stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
    assert proc.stdout.readline().startswith(b"==>")
    proc.send_signal(signal.SIGTERM)
    proc.communicate(timeout=10)
    assert proc.returncode == 143, proc.returncode
PY
    rc=$?
    out="$("$F" status dispatch-test)"
    if [ "$rc" = 0 ] && grep -q "$kind#2.*CANCELLED.*派发中断.*未开跑" <<< "$out" &&
       [ ! -f "$dir/$kind-2.pid" ] && [ ! -f "$dir/hold-implement/queue/$kind-2.request.json" ]; then
      ok "$kind 派发中断后 status 显示失败的新轮次"
    else bad "$kind 派发中断终态" "$out"; fi
    out="$("$F" wait dispatch-test --timeout 2 --interval 1 --no-report)"; rc=$?
    if [ "$rc" = 1 ] && grep -q "$kind#2 CANCELLED.*派发中断" <<< "$out" &&
       grep -q '^FAILED: 派发失败$' "$dir/$kind-2.check.status"; then
      ok "$kind 派发中断后 wait 点名失败轮，自动检查记录派发失败"
    else bad "$kind 中断后的 wait 与检查状态" "rc=$rc $out"; fi
  done
  # 只允许目标 PR 上开跑的实现轮进入两份材料。
  for n in 3 4; do
    date +%s > "$dir/run-$n.started"; printf 0 > "$dir/run-$n.rc"
    echo "应被排除的材料" > "$dir/run-$n.prompt.md"
  done
  printf other > "$dir/run-3.pr"; printf implement > "$dir/run-3.role"
  printf here > "$dir/run-4.pr"; printf research > "$dir/run-4.role"
  "$F" review dispatch-test --title materials --detach >/dev/null
  if head -1 "$dir/review-3-inputs/REVIEW_BRIEF.md" | grep -q 'run#1' &&
     head -1 "$dir/review-3-inputs/REVIEW_REPORT.md" | grep -q 'run#1' &&
     grep -qF "$(tail -1 "$T/brief.md")" "$dir/review-3-inputs/REVIEW_BRIEF.md" &&
     grep -q '## STATUS' "$dir/review-3-inputs/REVIEW_REPORT.md"; then
    ok "review 按目标 PR 选择已开跑实现轮并注明两份材料来源"
  else bad "review 选材"; fi

  python3 - "$F" "$dir" <<'PY' && ok "持锁交接时 status 和限时 wait 点名票并有界返回" || bad "交接快照超时"
import fcntl, subprocess, sys
from pathlib import Path
with (Path(sys.argv[2]) / ".runs.lock").open() as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    for cmd, rc in ((["status", "dispatch-test"], 0), (["wait", "dispatch-test", "--timeout", "1"], 2)):
        p = subprocess.run([sys.argv[1], *cmd], capture_output=True, text=True, timeout=4)
        assert p.returncode == rc and "dispatch-test  DISPATCHING" in p.stdout, (p.returncode, p.stdout)
PY

  "$F" here busy-test >/dev/null
  DISPATCH_BUSY_GATE="$T/busy-go" "$F" run busy-test --role implement --prompt "$T/brief.md" --title busy --detach >/dev/null
  local waiter
  "$F" wait busy-test --timeout 15 --interval 1 --no-report > "$T/busy-wait" & waiter=$!
  for _ in $(seq 1 100); do grep -q '等待 1 个会话' "$T/busy-wait" && break; sleep .05; done
  : > "$T/busy-go"
  wait "$waiter"; rc=$?
  if [ "$rc" = 1 ] && grep -q 'run#1 CANCELLED.*THREAD_BUSY.*未开跑' "$T/busy-wait"; then
    ok "启动失败时轮询中的 wait 保留 THREAD_BUSY 并异常返回"
  else bad "轮询中的 wait 漏报启动失败" "rc=$rc $(cat "$T/busy-wait")"; fi
  out="$("$F" wait busy-test --timeout 5 --no-report)"; rc=$?
  if [ "$rc" = 1 ] && grep -q 'run#1 CANCELLED.*THREAD_BUSY' <<< "$out" &&
     grep -q 'run#1.*CANCELLED.*THREAD_BUSY.*未开跑' <<< "$("$F" status busy-test)"; then
    ok "启动失败后 status 和事后 wait 可见未开跑原因"
  else bad "事后启动失败状态" "rc=$rc $out"; fi

  # 老版本只写 rc 和 not_started 日志。事后 wait 也须读出失败原因。
  local busy_dir="${dir%/*}/busy-test"
  rm "$busy_dir/run-1.cancelled"
  out="$("$F" wait busy-test --timeout 3 --no-report)"; rc=$?
  if [ "$rc" = 1 ] && grep -q 'run#1 CANCELLED.*THREAD_BUSY.*未开跑' <<< "$out" && [ ! -f "$busy_dir/run-1.cancelled" ]; then
    ok "旧账本 not_started 只读识别为启动失败"
  else bad "旧账本启动失败" "rc=$rc $out"; fi

  start_fixture_hold "$dir/hold-question"; local question_pid=$fixture_pid
  make_hold_fixture "$dir" question 5 "$question_pid" here implement
  rm "$dir/hold-question/queue/run-5.request.json"
  echo '{"questions":[{"text":"需要答复"}]}' > "$dir/run-5.questions.json"
  out="$("$F" wait dispatch-test busy-test --timeout 3 --no-report)"; rc=$?
  if [ "$rc" = 3 ] && grep -q '返回 rc=3' <<< "$out" &&
     grep -q 'busy-test run#1 CANCELLED.*THREAD_BUSY' <<< "$out"; then
    ok "WAITING 与失败混合时 wait 返回 3 并列出失败轮"
  else bad "wait 混合优先级" "rc=$rc $out"; fi
  kill "$question_pid"; wait "$question_pid" 2>/dev/null || true
  expect_rc "混合状态后再次 wait 仍报告失败轮" 1 "$F" wait busy-test --timeout 3 --no-report

  local engine ticket engine_dir
  local PATH="$T/dispatch-bin:$PATH"
  mkdir -p "$T/dispatch-bin"
  printf '%s\n' '#!/bin/sh' 'echo pi-completed' > "$T/dispatch-bin/pi"
  chmod +x "$T/dispatch-bin/pi"
  for engine in claude pi; do
    ticket="pipe-$engine"
    "$F" here "$ticket" >/dev/null || { bad "$engine 派发测试登记"; return; }
    engine_dir="${dir%/*}/$ticket"
    for kind in run review; do
      args=()
      [ "$kind" != run ] || args=(--role implement --prompt "$T/brief.md" --no-check)
      FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=success \
        "$F" "$kind" "$ticket" ${args[@]+"${args[@]}"} --engine "$engine" --title pipe --detach 2>&1 | head -1
      rc=${PIPESTATUS[0]}
      for _ in $(seq 1 200); do [ -s "$engine_dir/$kind-1.rc" ] && break; sleep .05; done
      if [ "$rc" = 0 ] && [ "$(cat "$engine_dir/$kind-1.rc" 2>/dev/null)" = 0 ] && [ -s "$engine_dir/$kind-1.jsonl" ]; then
        ok "$engine $kind --detach 接 head -1 后执行体接手并完成"
      else bad "$engine $kind 管道提前关闭" "派发 rc=$rc"; fi
    done
  done
  # 暂停独立 worker 的第二次 PID 发布，直接从 CLI 观察交接中的旧、新文件。
  "$F" here pid-test >/dev/null
  local pidstem="${dir%/*}/pid-test/run-1"
  cat > "$T/dispatch-bin/mv" <<'SH'
#!/bin/sh
if [ -n "${PID_HANDOFF_GATE:-}" ] && [ "$3" = "$PID_HANDOFF_STEM.pid" ] && [ -s "$3" ]; then
  cp "$2" "$PID_HANDOFF_GATE.ready"
  for i in $(seq 1 200); do [ ! -f "$PID_HANDOFF_GATE" ] || break; sleep .05; done
fi
exec /bin/mv "$@"
SH
  chmod +x "$T/dispatch-bin/mv"
  PID_HANDOFF_GATE="$T/pid-go" PID_HANDOFF_STEM="$pidstem" "$F" run pid-test --role implement --prompt "$T/brief.md" --engine pi --title pid --detach >/dev/null
  for _ in $(seq 1 150); do [ -s "$T/pid-go.ready" ] && break; sleep .05; done
  if [ -s "$T/pid-go.ready" ] && [ -s "$pidstem.pid" ] && [ "$(cat "$pidstem.pid")" != "$(cat "$T/pid-go.ready")" ] &&
     grep -q 'run#1.*RUNNING' <<< "$("$F" status pid-test)"; then
    ok "worker 原子移交 PID 时状态仍是 RUNNING"
  else bad "worker PID 交接"; fi
  : > "$T/pid-go"

  # 为上轮遗留一个可执行的队列请求，只把所有者替换成无关的活进程。
  "$F" here lost-test >/dev/null || { bad "失联测试登记"; return; }
  dir="${dir%/*}/lost-test"
  local hd="$dir/hold-implement" unrelated_pid
  start_fixture_hold "$T/another project/hold-implement"
  unrelated_pid=$fixture_pid
  mkdir -p "$hd"
  printf '%s' "$unrelated_pid" > "$hd/bridge.pid"
  if python3 "$SKILL_DIR/scripts/codex_appserver.py" hold-process "$T/another project/hold-implement" &&
     ! python3 "$SKILL_DIR/scripts/codex_appserver.py" hold-process "$hd"; then
    ok "同名线程的真实 serve 参数必须匹配完整 hold 目录"
  else bad "执行体身份混淆了两个项目"; fi
  kill "$unrelated_pid"; wait "$unrelated_pid" 2>/dev/null || true
  sleep 300 & unrelated_pid=$!
  make_hold_fixture "$dir" implement 3 "$unrelated_pid" here implement
  python3 - "$SKILL_DIR/scripts" "$hd" "$unrelated_pid" <<'PY' && ok "argv 被拒时返回无法核实且不发信号" || bad "argv 错误被当成失联"
import signal, sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import codex_appserver as bridge
with patch.object(bridge, "process_argv", side_effect=PermissionError("fixture argv denied")), patch.object(bridge.os, "kill") as send:
    assert bridge.main(["hold-process", sys.argv[2], sys.argv[3], "TERM"]) == 2
    send.assert_not_called()
PY
  : > "$hd/bridge.pid"
  out="$("$F" status lost-test 2>&1)"; rc=$?
  if [ "$rc" != 0 ] && grep -q 'run#3.*UNKNOWN' <<< "$out" && grep -q 'PID 为空' <<< "$out" &&
     ! "$F" release lost-test >/dev/null 2>&1 && ! "$F" cleanup lost-test --force >/dev/null 2>&1 &&
     ! "$F" run lost-test --thread implement --prompt "$T/brief.md" --title unknown --detach >/dev/null 2>&1 &&
     [ -e "$hd/bridge.pid" ] && [ ! -s "$hd/bridge.pid" ] && [ -f "$hd/queue/run-3.request.json" ] && [ ! -f "$dir/run-3.rc" ]; then
    ok "bridge.pid 为空时显示 UNKNOWN，派发与释放保留原队列"
  else bad "身份无法核实时清了账本" "$out"; fi
  printf '%s' "$unrelated_pid" > "$hd/bridge.pid"
  out="$("$F" status lost-test)"
  if grep -q 'run#3.*DEAD.*常驻执行体失联，未开跑' <<< "$out" && ! grep -q '^HOLD .*lost-test' <<< "$out" &&
     grep -q '本机 codex 线程在跑: 0 /' <<< "$out"; then
    ok "执行体失联后排队轮次显示 DEAD"
  else bad "执行体失联后排队轮次状态" "$out"; fi
  expect_rc "执行体失联后 wait 立即异常返回" 1 "$F" wait lost-test --timeout 2 --interval 1 --no-report
  make_hold_fixture "$dir" implement 2 "$unrelated_pid" here implement
  rm "$hd/queue/run-2.request.json"
  "$F" run lost-test --thread implement --prompt "$T/brief.md" --no-check --title takeover --detach >/dev/null
  rc=$?
  for _ in $(seq 1 200); do [ -s "$dir/run-4.rc" ] && break; sleep .05; done
  if [ "$rc" = 0 ] && [ "$(cat "$dir/run-4.rc" 2>/dev/null)" = 0 ] && [ "$(cat "$dir/run-3.rc" 2>/dev/null)" = 3 ] &&
     grep -q '常驻执行体失联，未开跑' "$dir/run-3.lost" && grep -q '常驻执行体失联，未完成' "$dir/run-2.lost" &&
     [ ! -e "$hd/queue/run-3.request.json" ] && grep -q 'turn/completed' "$dir/run-4.jsonl" && kill -0 "$unrelated_pid"; then
    ok "PID 复用时旧排队轮和已领取轮标失败，新轮跑完，无关进程仍存活"
  else bad "bridge.pid 被复用后的接手与完结"; fi
  "$F" release lost-test >/dev/null
  local n=5
  for kind in release cleanup; do
    make_hold_fixture "$dir" implement "$n" "$unrelated_pid" here implement
    if [ "$kind" = release ]; then "$F" release lost-test >/dev/null
    else "$F" cleanup lost-test --force >/dev/null; fi
    rc=$?
    if [ "$rc" = 0 ] && kill -0 "$unrelated_pid" && [ ! -f "$hd/bridge.pid" ] && [ ! -f "$hd/queue/run-$n.request.json" ] &&
       grep -q "失联，未开跑" "$dir/run-$n.lost"; then ok "$kind 清失效账本且无关进程仍存活"
    else bad "$kind 清理复用 PID"; fi
    n=$((n+1))
  done
  kill "$unrelated_pid"; wait "$unrelated_pid" 2>/dev/null || true
}
