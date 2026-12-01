# 由 selftest.sh 调用（接在 claude 段之后，复用票 1 / 项目 proj）。全程只用假 agy（tests/antigravity_replay.py），
# 一律带 FOREMAN_SELFTEST=1 + 一个匹配不到任何进程的 FOREMAN_AGY_PROCESS_PATTERN，结果不取决于用户此刻是否开着真 agy。
antigravity_selftest() {
  local saved_pwd="$PWD" cfg="$FOREMAN_HOME/config.toml" agy_env out rc conv_run conv_resume pid
  cd "$T/proj/app" || return
  cp "$cfg" "$T/config.before-antigravity.toml"
  agy_env=(env FOREMAN_AGY_BIN="$SKILL_DIR/tests/antigravity_replay.py" FOREMAN_SELFTEST=1 FOREMAN_AGY_PROCESS_PATTERN=NO-SUCH-AGY-PROCESS-TOKEN AGY_REPLAY_ARGV="$T/agy.argv")
  local run_agy=("${agy_env[@]}" "$F" run 1 --role implement --engine antigravity --prompt "$T/brief.md" --no-check --timeout 60)

  echo "== antigravity 引擎（beta）=="
  python3 -B "$SKILL_DIR/tests/antigravity_replay.py" --selftest > "$T/agy-replay.out" 2>&1; rc=$?
  [ "$rc" -eq 0 ] && ok "antigravity 回放整体退出码 0" || bad "antigravity 回放整体退出码" "rc=${rc}"
  while IFS= read -r line; do ok "${line%% PASS}"; done < <(grep ' PASS$' "$T/agy-replay.out")
  grep ' FAIL' "$T/agy-replay.out" | while IFS= read -r line; do bad "$line"; done

  # ---- 范围外 / 无同意：一律明确 die ----
  expect_grep "antigravity 没有用户同意原话就拒绝" "必须有用户同意原话" "${run_agy[@]}" --thread agy-noconsent --title noconsent
  python3 - "$cfg" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace("[roles.implement]\n", "[roles.implement]\nfull_access = true\n", 1))
PY2
  expect_grep "[roles.implement].full_access = true 不能满足 antigravity 的同意" "必须有用户同意原话" "${run_agy[@]}" --thread agy-rolefull --title rolefull
  cp "$T/config.before-antigravity.toml" "$cfg"
  expect_grep "antigravity 配 --effort 被拒" "不接 --effort" "${run_agy[@]}" --thread agy-effort --effort high --full-access "测试同意" --title effort
  expect_grep "antigravity 配 --question-timeout 被拒" "--question-timeout" "${run_agy[@]}" --thread agy-qt --question-timeout 5 --full-access "测试同意" --title qt
  expect_grep "antigravity 配非 implement 角色被拒" "只接 implement" "${agy_env[@]}" "$F" run 1 --role mechanical --engine antigravity --thread agy-mech --prompt "$T/brief.md" --full-access "测试同意" --no-check
  expect_grep "review 配 antigravity 被拒" "只接实现角色" "$F" review 1 --engine antigravity
  python3 - "$cfg" <<'PY2'
import pathlib, re, sys
p = pathlib.Path(sys.argv[1]); text = p.read_text()
new = re.sub(r'(\[roles\.implement\]\n(?:#.*\n)*engine = )"codex"', r'\1"antigravity"', text, count=1)
assert new != text; p.write_text(new)
PY2
  expect_grep "antigravity 不会从角色配置里被隐式选中" "必须显式 --engine antigravity" "${agy_env[@]}" "$F" run 1 --role implement --thread agy-implicit --prompt "$T/brief.md" --full-access "测试同意" --no-check
  cp "$T/config.before-antigravity.toml" "$cfg"

  # ---- 经 foreman.sh 的完整一轮 ----
  "${agy_env[@]}" AGY_REPLAY_SCENARIO=interrupted "$F" run 1 --role implement --engine antigravity --thread agy-ok --prompt "$T/brief.md" \
    --full-access "测试用同意原话" --title agy --no-check --timeout 60 > "$T/agy-run1.out" 2>&1; rc=$?
  [ "$rc" -eq 1 ] && ok "antigravity 经 foreman.sh 跑一轮（agy 报 interrupted → rc 1）" || bad "antigravity 一轮" "rc=${rc}"
  conv_run="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["threads"]["agy-ok"].get("ref",""))' "$steer_dir/meta.json")"
  python3 - "$steer_dir" <<'PY2' && ok "antigravity 轮次留痕：引擎 / 线程 id / 完全权限原话 / 请求键" || bad "antigravity 轮次留痕"
import json, pathlib, sys
d = pathlib.Path(sys.argv[1]); meta = json.load(open(d / "meta.json"))["threads"]["agy-ok"]
n = max(int(p.name[4:-len(".engine")]) for p in d.glob("run-*.engine") if p.read_text() == "antigravity")
stem = d / f"run-{n}"
assert meta["engine"] == "antigravity" and meta["ref"] and meta["role"] == "implement"
assert (stem.with_suffix(".full-access")).read_text() == "测试用同意原话"
req = json.load(open(str(stem) + ".request.json"))
assert req["model"] == "gemini-4-neon-high" and req["user_explicitly_approved_full_access"] is True and req.get("effort") is None
assert "本轮完全权限无沙箱" in open(str(stem) + ".prompt.md").read().split("\n---")[0]  # 位置块 cwd 是工作树
assert req["lock_path"].endswith("/antigravity.lock") and req["conversation_id"] is None
PY2
  expect_grep "status 显示 antigravity 轮次与 !FULL" "agy-ok!FULL" "$F" status 1
  expect_grep "status 末尾列出 antigravity 并发池" "antigravity: 0 / 上限 1" "$F" status 1
  expect_grep "report 横幅展示同意原话" "用户同意原话: 测试用同意原话" "$F" report 1
  expect_grep "antigravity 线程拒绝 --closeout" "线程不做收尾" "${agy_env[@]}" "$F" run 1 --closeout --thread agy-ok --prompt "$T/brief.md" --full-access "测试同意" --no-check
  expect_grep "对 antigravity 线程 steer 被拒" "不支持 steer" "$F" steer 1 --thread agy-ok "补充"
  # 续跑：本机配置给同意原话（不带 --full-access），第二轮 argv 带 --conversation <第一轮 id>
  python3 - "$cfg" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace("[engines.antigravity]\n", '[engines.antigravity]\nfull_access_consent = "本机配置同意原话"\n', 1))
PY2
  "${agy_env[@]}" AGY_REPLAY_SCENARIO=resume "$F" run 1 --thread agy-ok --prompt "$T/brief.md" --title agy-resume --no-check --timeout 60 > "$T/agy-run2.out" 2>&1; rc=$?
  if [ "$rc" -eq 6 ] && [ -n "$conv_run" ] && python3 - "$T/agy.argv" "$conv_run" <<'PY2'
import sys
argv = open(sys.argv[1], "rb").read().split(b"\0")[:-1]
assert argv[-2:] == [b"--conversation", sys.argv[2].encode()], argv[-2:]
PY2
  then ok "antigravity 续跑（replay 响应无报告标记 → rc 6）：第二轮带 --conversation <第一轮 id>，同意取自本机配置"; else bad "antigravity 续跑" "rc=${rc} conv=${conv_run}"; fi
  expect_grep "本机配置的同意原话进 report 横幅" "用户同意原话: 本机配置同意原话" "$F" report 1
  cp "$T/config.before-antigravity.toml" "$cfg"

  # ---- 预检：整机已有 antigravity 轮次在跑 ----
  sleep 60 & pid=$!
  printf '%s' "$pid" > "$steer_dir/run-97.pid"; printf 'antigravity' > "$steer_dir/run-97.engine"
  local files_before status_before; files_before="$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort | tr '\n' ' ')"; status_before="$("$F" status 1 2>&1 | grep -E '^1 +(run|review)#' | head -1 | awk '{print $2}')"
  expect_grep "整机已有 antigravity 轮次时预检拒绝" "最多 1 个 antigravity" "${run_agy[@]}" --thread agy-busy --full-access "测试同意" --title busy
  if [ "$files_before" = "$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort | tr '\n' ' ')" ] && [ "$status_before" = "$("$F" status 1 2>&1 | grep -E '^1 +(run|review)#' | head -1 | awk '{print $2}')" ]; then
    ok "并发预检被拒不分配轮号：票目录无新增 run-N 文件，status 最近一轮不变"
  else bad "并发预检被拒后票上留下了轮次"; fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; rm -f "$steer_dir"/run-97.*

  if printf '%s\n' "$doctor_nogit_out" | grep -q -- '--- antigravity' && printf '%s\n' "$doctor_nogit_out" | grep -q 'agy fake-1.0'; then
    ok "doctor 有 antigravity 小节且走假 agy"
  else bad "doctor antigravity 小节"; fi
  cd "$saved_pwd" || return
}
