# 由 selftest.sh 调用。使用真实的派发入口、常驻 bridge 和本地协议替身。
dispatch_selftest() {
  local FOREMAN_CODEX_BIN="$T/codex-ok" dir out rc kind
  export FOREMAN_CODEX_BIN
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
    local args=()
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
  "$F" cleanup dispatch-test --force >/dev/null
}
