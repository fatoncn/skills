# 由 selftest.sh 调用。使用真实的派发入口、常驻 bridge 和本地协议替身。
dispatch_selftest() {
  local FOREMAN_HOME="$T/dispatch-home" FOREMAN_CODEX_BIN="$T/codex-ok" dir out rc kind
  local args=()
  export FOREMAN_CODEX_BIN FOREMAN_HOME
  "$F" setup --codex-home shared >/dev/null && "$F" setup --confirm >/dev/null && "$F" init >/dev/null || { bad "派发测试初始化"; return; }
  cat > "$FOREMAN_CODEX_BIN" <<'PY'
#!/usr/bin/env python3
import json
import sys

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
    expect_rc "$kind 派发中断后 wait 立即异常返回" 1 "$F" wait dispatch-test --timeout 2 --interval 1 --no-report
  done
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
  out="$("$F" status lost-test)"
  if grep -q 'run#3.*DEAD' <<< "$out" && ! grep -q '^HOLD .*lost-test' <<< "$out" &&
     grep -q '本机 codex 线程在跑: 0 /' <<< "$out"; then
    ok "执行体失联后排队轮次显示 DEAD"
  else bad "执行体失联后排队轮次状态" "$out"; fi
  expect_rc "执行体失联后 wait 立即异常返回" 1 "$F" wait lost-test --timeout 2 --interval 1 --no-report
  "$F" run lost-test --thread implement --prompt "$T/brief.md" --no-check --title takeover --detach >/dev/null
  rc=$?
  for _ in $(seq 1 200); do [ -s "$dir/run-4.rc" ] && break; sleep .05; done
  if [ "$rc" = 0 ] && [ "$(cat "$dir/run-4.rc" 2>/dev/null)" = 0 ] && [ "$(cat "$dir/run-3.rc" 2>/dev/null)" = 0 ] &&
     [ "$(cat "$dir/run-3.pid")" = "$(cat "$hd/bridge.pid")" ] && [ "$(cat "$hd/bridge.pid")" != "$unrelated_pid" ]; then
    ok "bridge.pid 被复用时新执行体接续旧队列并跑完新轮次"
  else bad "bridge.pid 被复用后的接手与完结"; fi
  "$F" release lost-test >/dev/null
  local n=5
  for kind in release cleanup; do
    make_hold_fixture "$dir" implement "$n" "$unrelated_pid" here implement
    if [ "$kind" = release ]; then "$F" release lost-test >/dev/null
    else "$F" cleanup lost-test --force >/dev/null; fi
    rc=$?
    if [ "$rc" = 0 ] && kill -0 "$unrelated_pid" && [ ! -f "$hd/bridge.pid" ] && [ ! -f "$hd/queue/run-$n.request.json" ] &&
       [ -f "$dir/run-$n.cancelled" ]; then ok "$kind 清失效账本且无关进程仍存活"
    else bad "$kind 清理复用 PID"; fi
    n=$((n+1))
  done
  kill "$unrelated_pid"; wait "$unrelated_pid" 2>/dev/null || true
}
