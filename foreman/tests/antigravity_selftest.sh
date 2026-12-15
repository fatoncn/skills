# 由 selftest.sh 调用（接在 claude 段之后，复用票 1 / 项目 proj）。全程只用假 agy（tests/antigravity_replay.py），
# 一律带 FOREMAN_SELFTEST=1 + 一个匹配不到任何进程的 FOREMAN_AGY_PROCESS_PATTERN，结果不取决于用户此刻是否开着真 agy。
antigravity_selftest() {
  local FOREMAN_AGY_ACP_SLOTS=""
  local saved_pwd="$PWD" cfg="$FOREMAN_HOME/config.toml" agy_env out rc conv_run conv_resume pid
  cd "$T/proj/app" || return
  cp "$cfg" "$T/config.before-antigravity.toml"
  agy_env=(env FOREMAN_AGY_BIN="$SKILL_DIR/tests/antigravity_replay.py" FOREMAN_SELFTEST=1 FOREMAN_AGY_PROCESS_PATTERN=NO-SUCH-AGY-PROCESS-TOKEN AGY_REPLAY_ARGV="$T/agy.argv")
  local run_agy=("${agy_env[@]}" "$F" run 1 --role implement --engine antigravity --prompt "$T/brief.md" --no-check --timeout 60)
  agy_expect_reject() {
    local name="$1" pat="$2" r_out r_rc; shift 2
    r_out="$("$@" 2>&1)"; r_rc=$?
    if [ "$r_rc" -ne 0 ] && printf '%s' "$r_out" | grep -q -- "$pat"; then ok "$name"
    else bad "$name" "rc=${r_rc}，未命中「${pat}」；尾行: $(printf '%s' "$r_out" | tail -1 | cut -c1-120)"; fi
  }

  echo "== antigravity 引擎（beta）=="
  if python3 -B "$SKILL_DIR/tests/antigravity_acp_replay.py" > "$T/agy-acp.out" 2>&1; then
    ok "antigravity ACP 协议、配置与交付回放"
  else
    bad "antigravity ACP 回放" "$(tail -20 "$T/agy-acp.out")"
  fi
  python3 -B "$SKILL_DIR/tests/antigravity_replay.py" --selftest > "$T/agy-replay.out" 2>&1; rc=$?
  [ "$rc" -eq 0 ] && ok "antigravity 回放整体退出码 0" || bad "antigravity 回放整体退出码" "rc=${rc}"
  while IFS= read -r line; do ok "${line%% PASS}"; done < <(grep ' PASS$' "$T/agy-replay.out")
  grep ' FAIL' "$T/agy-replay.out" | while IFS= read -r line; do bad "$line"; done

  # ---- 范围外 / 无同意 / 保留拒绝：非零退出且明确 die ----
  agy_expect_reject "antigravity 没有用户同意原话就拒绝" "必须有用户同意原话" "${run_agy[@]}" --thread agy-noconsent --title noconsent
  python3 - "$cfg" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace("[roles.implement]\n", "[roles.implement]\nfull_access = true\n", 1))
PY2
  agy_expect_reject "[roles.implement].full_access = true 不能满足 antigravity 的同意" "必须有用户同意原话" "${run_agy[@]}" --thread agy-rolefull --title rolefull
  cp "$T/config.before-antigravity.toml" "$cfg"
  agy_expect_reject "antigravity 配 --thinking 被拒" "不接 --thinking" "${run_agy[@]}" --thread agy-think --thinking high --full-access "测试同意" --title think
  agy_expect_reject "antigravity 配 --max-turns 被拒" "不接 --thinking / --max-turns" "${run_agy[@]}" --thread agy-mt --max-turns 5 --full-access "测试同意" --title mt
  agy_expect_reject "antigravity 配 --max-budget-usd 被拒" "--max-budget-usd" "${run_agy[@]}" --thread agy-mb --max-budget-usd 2 --full-access "测试同意" --title mb
  agy_expect_reject "antigravity 配 --question-timeout 被拒" "--question-timeout" "${run_agy[@]}" --thread agy-qt --question-timeout 5 --full-access "测试同意" --title qt
  agy_expect_reject "未配 [roles.mechanical.antigravity] model 时报错提示配置或 --model-consent" "没有 antigravity 档位.*--model-consent" "${agy_env[@]}" "$F" run 1 --role mechanical --engine antigravity --thread agy-nomodel --prompt "$T/brief.md" --full-access "测试同意" --no-check
  agy_expect_reject "review 未配 [roles.review.antigravity] model 时报错提示配置或 --model-consent" "没有 antigravity 档位.*--model-consent" "${agy_env[@]}" "$F" review 1 --engine antigravity
  agy_expect_reject "review 配 antigravity 缺少本机 full_access_consent 时被拒" "full_access_consent" "${agy_env[@]}" "$F" review 1 --engine antigravity --model gemini-4-neon-high --model-consent "测试同意"
  # full_access_consent 校验：非字符串 / 空白 / 不区分大小写的 true / false 字面量均被拒；项目级显式 false 关闭授权不回退全局
  local bad_val bad_label proj_cfg="$FOREMAN_HOME/projects/proj/foreman.toml"
  for bad_val in '1|整数' 'true|布尔true' 'false|布尔false' '"   "|空白' '"true"|字符串true' '"TRUE"|大写TRUE' '"false"|字符串false' '"False"|混合False'; do
    bad_label="${bad_val#*|}"
    python3 - "$cfg" "${bad_val%%|*}" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace("[engines.antigravity]\n", f"[engines.antigravity]\nfull_access_consent = {sys.argv[2]}\n", 1))
PY2
    agy_expect_reject "full_access_consent=${bad_label} 在 run 时被拒" "必须有用户同意原话" "${run_agy[@]}" --thread "agy-badc" --title badc
    agy_expect_reject "full_access_consent=${bad_label} 在 review 时被拒" "full_access_consent" "${agy_env[@]}" "$F" review 1 --engine antigravity --model gemini-4-neon-high --model-consent "测试同意"
    cp "$T/config.before-antigravity.toml" "$cfg"
  done
  cp "$proj_cfg" "$T/proj-foreman.before-antigravity.toml"
  python3 - "$cfg" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace("[engines.antigravity]\n", '[engines.antigravity]\nfull_access_consent = "全局有效原话"\n', 1))
PY2
  for bad_val in 'false|项目级布尔false' '"false"|项目级字符串false'; do
    bad_label="${bad_val#*|}"
    cp "$T/proj-foreman.before-antigravity.toml" "$proj_cfg"
    printf '\n[engines.antigravity]\nfull_access_consent = %s\n' "${bad_val%%|*}" >> "$proj_cfg"
    agy_expect_reject "${bad_label} 关闭授权不回退全局（run）" "必须有用户同意原话" "${run_agy[@]}" --thread "agy-proj-off" --title proj-off
    agy_expect_reject "${bad_label} 关闭授权不回退全局（review）" "full_access_consent" "${agy_env[@]}" "$F" review 1 --engine antigravity --model gemini-4-neon-high --model-consent "测试同意"
  done
  cp "$T/proj-foreman.before-antigravity.toml" "$proj_cfg"
  cp "$T/config.before-antigravity.toml" "$cfg"
  python3 - "$cfg" <<'PY2'
import pathlib, re, sys
p = pathlib.Path(sys.argv[1]); text = p.read_text()
new = re.sub(r'(\[roles\.implement\]\n(?:#.*\n)*engine = )"codex"', r'\1"antigravity"', text, count=1)
new = re.sub(r'(\[roles\.review\]\n(?:#.*\n)*engine = )"codex"', r'\1"antigravity"', new, count=1)
assert new != text; p.write_text(new)
PY2
  agy_expect_reject "antigravity 不会从角色配置里被隐式选中（run）" "必须显式 --engine antigravity" "${agy_env[@]}" "$F" run 1 --role implement --thread agy-implicit --prompt "$T/brief.md" --full-access "测试同意" --no-check
  agy_expect_reject "antigravity 不会从角色配置里被隐式选中（review）" "必须显式 --engine antigravity" "${agy_env[@]}" "$F" review 1
  cp "$T/config.before-antigravity.toml" "$cfg"
  expect_grep "--help 复审行注明 antigravity 改文件不限目录只读靠 prompt" "antigravity 改文件不限目录，只读靠 prompt" "$F" --help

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
assert req["model"] == "gemini-4-neon-high" and req["user_explicitly_approved_full_access"] is True and not req.get("effort")
position = open(str(stem) + ".prompt.md").read().split("\n---")[0]
assert all(text in position for text in ("--dangerously-skip-permissions", "所有需要确认的动作自动放行", "实测命令能联网", "能读沙箱外的配置", "改文件不受目录限制", "边界完全靠本轮说明", "不要读取或输出任何凭证或密钥的值"))
assert "角色边界（implement" in position and "只改本轮 worktree 里的文件" in position
assert "git revert" in position and "reset --hard" in position and "不改写 git 历史" in position  # 派发契约：不改写历史
assert req["slot_prefix"].endswith("/antigravity.slot") and req["launch_lock_path"].endswith("/antigravity.launch.lock")
assert req["concurrency"] == 1 and req["conversation_id"] is None and req["writable_roots"] == []
PY2
  expect_grep "status 显示 antigravity 轮次与 !FULL" "agy-ok!FULL" "$F" status 1
  expect_grep "status 末尾列出 antigravity 并发池" "antigravity: 0 / 上限 1" "$F" status 1
  expect_grep "report 横幅展示同意原话" "用户同意原话: 测试用同意原话" "$F" report 1
  agy_expect_reject "antigravity 线程拒绝 --closeout" "线程不做收尾" "${agy_env[@]}" "$F" run 1 --closeout --thread agy-ok --prompt "$T/brief.md" --full-access "测试同意" --no-check
  agy_expect_reject "对 antigravity 线程 steer 被拒" "不支持 steer" "$F" steer 1 --thread agy-ok "补充"
  agy_expect_reject "对 antigravity 线程 steer --from-queue 被拒" "不支持 steer" "$F" steer 1 --thread agy-ok --from-queue 1

  # ---- 放开其余四个角色、含空格 --writable 与 foreman review --engine antigravity ----
  python3 - "$cfg" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); text = p.read_text()
text = text.replace("[engines.antigravity]\n", '[engines.antigravity]\nfull_access_consent = "全角色自测本机同意"\n', 1)
for r in ("mechanical", "review", "research", "accept"):
    text += f'\n[roles.{r}.antigravity]\nmodel = "gemini-4-neon-high"\n'
p.write_text(text)
PY2
  mkdir -p "$T/agy space dir/deliver" "$T/agy-evidence" "$T/agy-mech-deliver" "$T/agy-review-ref"
  local rname rthr rwr wr_args
  for rname in mechanical research accept review; do
    rthr="agy-role-${rname}"
    if [ "$rname" = "research" ]; then rwr="$T/agy space dir/deliver"
    elif [ "$rname" = "accept" ]; then rwr="$T/agy-evidence"
    elif [ "$rname" = "mechanical" ]; then rwr="$T/agy-mech-deliver"
    else rwr="$T/agy-review-ref"; fi
    wr_args=(--writable "$rwr")
    "${agy_env[@]}" "$F" run 1 --role "$rname" --engine antigravity --thread "$rthr" --prompt "$T/brief.md" \
      "${wr_args[@]}" --title "agy-${rname}" --no-check --timeout 60 > "$T/agy-role-${rname}.out" 2>&1; rc=$?
    if [ "$rc" -eq 6 ] && python3 - "$steer_dir" "$T/agy.argv" "$rname" "$rthr" "$rwr" <<'PY2'
import json, pathlib, sys
d, argv_path, role, thr, wr = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
meta = json.load(open(d / "meta.json"))["threads"][thr]
assert meta["engine"] == "antigravity" and meta["role"] == role
n = max(int(p.name[4:-len(".request.json")]) for p in d.glob("run-*.request.json"))
stem = d / f"run-{n}"
req = json.load(open(str(stem) + ".request.json"))
assert req["role"] == role and req["model"] == "gemini-4-neon-high" and req["user_explicitly_approved_full_access"] is True
first_ev = json.loads(open(str(stem) + ".jsonl").readline())["_foreman"]
assert first_ev["role"] == role
assert req["writable_roots"] == [wr] and first_ev["writable_roots"] == [wr], (req["writable_roots"], first_ev["writable_roots"])
position = open(str(stem) + ".prompt.md").read().split("\n---")[0]
argv = [a.decode("utf-8", errors="replace") for a in argv_path.read_bytes().split(b"\0")[:-1]]
assert "--dangerously-skip-permissions" in argv
sent_prompt = argv[argv.index("-p") + 1]
for text in (position, sent_prompt):
    assert "不改写 git 历史" in text and "git revert" in text
    assert f"角色边界（{role}" in text, text
    if role == "review":
        assert "只读，不修改、不创建、不删除任何文件，不 commit；结论写在最后一条消息里" in text
        assert "改文件工具不受目录限制，只读完全靠你自觉遵守" in text
        assert f"供参考的材料目录（只读）：`{wr}`" in text
        assert "可写" not in text and "例外" not in text, text
    elif role in ("research", "accept"):
        assert "只往 `--writable` 登记的目录写交付物，不改 worktree 里的文件，不 commit" in text
        assert f"交付目录（额外可写）：`{wr}`" in text
    else:
        assert "只改本轮 worktree 里的文件；`--writable` 登记的目录只用来写交付物" in text
        assert f"交付目录（额外可写）：`{wr}`" in text
PY2
    then ok "antigravity 角色 ${rname} 可派发，请求 / 位置块 / prompt 边界句与 --writable 正确"
    else bad "antigravity 角色 ${rname} 派发" "rc=${rc} $(tail -2 "$T/agy-role-${rname}.out")"; fi
  done

  # foreman review --engine antigravity 成功路径（rc=0）+ --detach --out：独立干净票测全程无 DEAD、首次见 DONE 时 --out 已就绪、再 wait 返回 0
  "$F" here agy-rev-wait >/dev/null 2>&1
  local agy_wait_dir; agy_wait_dir="$(dirname "$steer_dir")/agy-rev-wait"
  local rev_out_file="$T/agy-review-out/report.md" rev_n rev_seen_done=0 rev_saw_dead=0 rev_st rev_wait_rc
  "${agy_env[@]}" AGY_REPLAY_SCENARIO=review_success "$F" review agy-rev-wait --engine antigravity --effort xhigh --detach --out "$rev_out_file" --title "agy复审成功" --timeout 60 > "$T/agy-review.out" 2>&1; rc=$?
  rev_n="$(ls "$agy_wait_dir" | sed -n 's/^review-\([0-9]*\)\.engine$/\1/p' | sort -n | tail -1)"
  for i in $(seq 1 200); do
    rev_st="$("$F" status agy-rev-wait 2>&1 | grep -E "^agy-rev-wait +review#${rev_n} " || true)"
    if printf '%s' "$rev_st" | grep -q ' DEAD '; then rev_saw_dead=1; fi
    if printf '%s' "$rev_st" | grep -q ' DONE '; then rev_seen_done=1; break; fi
    sleep 0.05
  done
  "$F" wait agy-rev-wait --timeout 10 --no-report >/dev/null 2>&1; rev_wait_rc=$?
  if [ "$rc" -eq 0 ] && [ "$rev_saw_dead" -eq 0 ] && [ "$rev_seen_done" -eq 1 ] && [ "$rev_wait_rc" -eq 0 ] && \
     [ -f "$rev_out_file" ] && cmp -s "$rev_out_file" "$agy_wait_dir/review-$rev_n.last.md" && \
     [ "$(cat "$agy_wait_dir/review-$rev_n.rc" 2>/dev/null)" = 0 ] && \
     python3 - "$agy_wait_dir" "$T/agy.argv" "$rev_n" "$rev_out_file" <<'PY2'
import json, os, pathlib, sys
d, argv_path, n, out_file = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
stem = d / f"review-{n}"
assert (stem.with_suffix(".engine")).read_text() == "antigravity"
assert (stem.with_suffix(".role")).read_text() == "review"
assert (stem.with_suffix(".full-access")).read_text() == "全角色自测本机同意"
req = json.load(open(str(stem) + ".request.json"))
assert req["role"] == "review" and req["conversation_id"] is None and req["model"] == "gemini-4-neon-xhigh" and req["effort"] == "xhigh"
assert req["user_explicitly_approved_full_access"] is True and req["full_access_reason"] == "全角色自测本机同意"
assert os.path.realpath(req["out_path"]) == os.path.realpath(out_file) and req["report_marker"] == "## 总体印象"
meta = json.load(open(d / "meta.json"))["threads"][f"review-{n}"]
assert meta["engine"] == "antigravity" and meta["role"] == "review" and meta["kind"] == "review" and meta.get("ephemeral")
prompt_md = open(str(stem) + ".prompt.md").read()
argv = [a.decode("utf-8", errors="replace") for a in argv_path.read_bytes().split(b"\0")[:-1]]
assert "--conversation" not in argv and argv[argv.index("--model") + 1] == "gemini-4-neon-xhigh", argv
assert "--dangerously-skip-permissions" in argv
sent_prompt = argv[argv.index("-p") + 1]
for text in (prompt_md, sent_prompt):
    assert "角色边界（review" in text
    assert "只读，不修改、不创建、不删除任何文件，不 commit；结论写在最后一条消息里" in text
    assert "改文件工具不受目录限制，只读完全靠你自觉遵守" in text
    assert "没有只读沙箱" in text and "不改写 git 历史" in text and "git revert" in text
    assert "可写" not in text and "例外" not in text, text
PY2
  then ok "foreman review --engine antigravity 成功（rc=0，全程无 DEAD，首次见 DONE 时 --out 已就绪，wait=0，无可写/例外措辞）"
  else bad "foreman review --engine antigravity" "rc=${rc} dead=${rev_saw_dead} done=${rev_seen_done} wait=${rev_wait_rc} rev_rc=$(cat "$agy_wait_dir/review-$rev_n.rc" 2>/dev/null)"; fi
  "$F" cleanup agy-rev-wait --force >/dev/null 2>&1 || true

  # --out 指向符号链接：保留符号链接本身、更新指向文件并保留权限
  mkdir -p "$T/agy-sym-archive"
  printf 'old-archive' > "$T/agy-sym-archive/target.md"; chmod 644 "$T/agy-sym-archive/target.md"
  ln -s "$T/agy-sym-archive/target.md" "$T/agy-sym-link.md"
  "${agy_env[@]}" AGY_REPLAY_SCENARIO=review_success "$F" review 1 --engine antigravity --model sonnet --model-consent "复审用 Sonnet" --out "$T/agy-sym-link.md" --title "agy复审符号链接" --timeout 60 > "$T/agy-review-sym.out" 2>&1; rc=$?
  rev_n="$(ls "$steer_dir" | sed -n 's/^review-\([0-9]*\)\.engine$/\1/p' | sort -n | tail -1)"
  if [ "$rc" -eq 0 ] && [ -L "$T/agy-sym-link.md" ] && cmp -s "$T/agy-sym-archive/target.md" "$steer_dir/review-$rev_n.last.md" && \
     python3 -c 'import os,stat,sys; assert stat.S_IMODE(os.stat(sys.argv[1]).st_mode)==0o644' "$T/agy-sym-archive/target.md"; then
    ok "antigravity review --out 指向符号链接时保留链接本身、更新目标文件且不收窄权限"
  else bad "antigravity review --out 符号链接" "rc=${rc} islink=$([ -L "$T/agy-sym-link.md" ] && echo yes || echo no)"; fi

  if [ "$rc" -eq 0 ] && grep -Fq 'model=claude-sonnet-5-5-high' "$T/agy-review-sym.out" &&
     [ "$(cat "$steer_dir/review-$rev_n.model-consent")" = "复审用 Sonnet" ] &&
     python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["model"] == "claude-sonnet-5-5-high"' "$steer_dir/review-$rev_n.request.json"; then
    ok "review --model sonnet → claude-sonnet-5-5-high，记录用户原话"
  else bad "review 的 Sonnet 简写或同意记录" "rc=$rc"; fi
  expect_grep "status 展示 review 的完整模型名" "review#$rev_n .*model=claude-sonnet-5-5-high" "$F" status 1
  expect_grep "report 展示 review 的完整模型名" "model=claude-sonnet-5-5-high" "$F" report 1 "review$rev_n"

  # --out 目标目录不可写：rc=1、subtype=out_copy_failed、旧目标文件保持不动、report 展示失败原因
  mkdir -p "$T/agy-ro"
  printf 'old-keep-report' > "$T/agy-ro/keep.md"; chmod 555 "$T/agy-ro"
  "${agy_env[@]}" AGY_REPLAY_SCENARIO=review_success "$F" review 1 --engine antigravity --out "$T/agy-ro/keep.md" --title "agy复审写失败" --timeout 60 > "$T/agy-review-ro.out" 2>&1; rc=$?
  chmod 755 "$T/agy-ro"
  rev_n="$(ls "$steer_dir" | sed -n 's/^review-\([0-9]*\)\.engine$/\1/p' | sort -n | tail -1)"
  local ro_report; ro_report="$("$F" report 1 "review$rev_n" 2>&1 || true)"
  if [ "$rc" -eq 1 ] && [ "$(cat "$T/agy-ro/keep.md")" = "old-keep-report" ] && \
     printf '%s' "$ro_report" | grep -q 'out_copy_failed' && printf '%s' "$ro_report" | grep -q '需要人工/编排者判断' && \
     python3 - "$steer_dir/review-$rev_n.jsonl" <<'PY2'
import json, sys
last = json.loads(open(sys.argv[1], encoding="utf-8").read().splitlines()[-1])["_foreman"]
assert last["rc"] == 1 and last["subtype"] == "out_copy_failed", last
PY2
  then ok "antigravity review --out 写失败判 rc=1 / out_copy_failed，旧目标文件不变，report 展示失败"
  else bad "antigravity review --out 写失败" "rc=${rc} keep=$(cat "$T/agy-ro/keep.md")"; fi

  # 专用 foreman review 入口缺报告标记负例：rc=6 且 request 带 report_marker（不传 --out 时无 out_path）
  "${agy_env[@]}" AGY_REPLAY_SCENARIO=success "$F" review 1 --engine antigravity --title "agy复审缺标记" --timeout 60 > "$T/agy-review-nomark.out" 2>&1; rc=$?
  rev_n="$(ls "$steer_dir" | sed -n 's/^review-\([0-9]*\)\.engine$/\1/p' | sort -n | tail -1)"
  if [ "$rc" -eq 6 ] && python3 - "$steer_dir/review-$rev_n.request.json" <<'PY2'
import json, sys
req = json.load(open(sys.argv[1]))
assert req["report_marker"] == "## 总体印象" and "out_path" not in req, req
PY2
  then ok "foreman review --engine antigravity 缺报告标记判 rc=6，请求带 report_marker 且无 out_path"
  else bad "foreman review 缺报告标记负例" "rc=${rc}"; fi

  # 回归：claude 路径下 --out 指向符号链接保持基线行为（保留符号链接、更新目标文件）
  mkdir -p "$T/claude-sym-archive"
  printf 'old-claude' > "$T/claude-sym-archive/target.md"; chmod 644 "$T/claude-sym-archive/target.md"
  ln -s "$T/claude-sym-archive/target.md" "$T/claude-sym-link.md"
  env FOREMAN_SELFTEST=1 CLAUDE_BIN="$SKILL_DIR/tests/claude_replay.py" CLAUDE_REPLAY_SCENARIO=success \
    "$F" review 1 --engine claude --model opus --model-consent "同意复审回归" --effort low --timeout 30 --out "$T/claude-sym-link.md" > "$T/claude-review-sym.out" 2>&1; rc=$?
  rev_n="$(ls "$steer_dir" | sed -n 's/^review-\([0-9]*\)\.engine$/\1/p' | sort -n | tail -1)"
  if [ "$rc" -eq 0 ] && [ -L "$T/claude-sym-link.md" ] && cmp -s "$T/claude-sym-archive/target.md" "$steer_dir/review-$rev_n.last.md" && \
     python3 -c 'import os,stat,sys; assert stat.S_IMODE(os.stat(sys.argv[1]).st_mode)==0o644' "$T/claude-sym-archive/target.md"; then
    ok "回归：claude review --out 指向符号链接保持基线行为（保留链接与权限）"
  else bad "claude review --out 符号链接回归" "rc=${rc} islink=$([ -L "$T/claude-sym-link.md" ] && echo yes || echo no)"; fi

  if [ "$rc" -eq 0 ] && python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["model"] == "opus"' "$steer_dir/review-$rev_n.request.json"; then
    ok "Claude 引擎的 --model opus 保留原值"
  else bad "Claude 引擎的 opus 未按原值派发" "rc=$rc"; fi

  # release 能停掉正在跑的 antigravity 复审轮次（--thread review-N，停下后 rc=143）
  rm -f "$T/agy-rev-rel.pids"
  "${agy_env[@]}" AGY_REPLAY_SCENARIO=hang AGY_REPLAY_PIDS="$T/agy-rev-rel.pids" "$F" review 1 --engine antigravity --title "agy复审停" --timeout 120 --detach > "$T/agy-rev-rel.out" 2>&1
  for i in $(seq 1 100); do [ -f "$T/agy-rev-rel.pids" ] && [ "$(wc -w < "$T/agy-rev-rel.pids")" -ge 2 ] && break; sleep 0.1; done
  local rev_rel_n rev_rel_agy rev_rel_child rev_rel_out; read -r rev_rel_agy rev_rel_child < "$T/agy-rev-rel.pids"
  rev_rel_n="$(ls "$steer_dir" | sed -n 's/^review-\([0-9]*\)\.engine$/\1/p' | sort -n | tail -1)"
  rev_rel_out="$("$F" release 1 --thread "review-$rev_rel_n" 2>&1)"
  if printf '%s' "$rev_rel_out" | grep -q "已停止 antigravity 轮次" && [ "$(cat "$steer_dir/review-$rev_rel_n.rc" 2>/dev/null)" = 143 ] && \
     ! kill -0 "$rev_rel_agy" 2>/dev/null && ! kill -0 "$rev_rel_child" 2>/dev/null; then
    ok "release --thread review-N 停 antigravity 复审轮次（rc=143，无残留进程）"
  else bad "release 停 antigravity 复审轮次" "rc=$(cat "$steer_dir/review-$rev_rel_n.rc" 2>/dev/null) out=$(printf '%s' "$rev_rel_out" | tail -1)"; fi
  cp "$T/config.before-antigravity.toml" "$cfg"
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

  # ---- 推理档：--effort / 角色配置 effort 换模型名的档位后缀 ----
  local files_eff; files_eff="$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort | tr '\n' ' ')"
  expect_grep "antigravity --effort 档位非法被拒" "只接受 low / medium / high / xhigh" "${run_agy[@]}" --thread agy-eff0 --effort max --full-access "测试同意" --title eff0
  expect_grep "antigravity --effort 配无后缀的模型被拒" "不带档位后缀" "${run_agy[@]}" --thread agy-eff1 --model gemini-4-neon --model-consent "测试" --effort high --full-access "测试同意" --title eff1
  agy_expect_reject "Opus 简写拒绝 xhigh" "claude-opus-5-5' 不支持档位 'xhigh'，可用档位：low medium high" "${run_agy[@]}" --thread agy-alias-reject --model opus --model-consent "测试" --effort xhigh
  agy_expect_reject "Sonnet 完整名拒绝 --effort xhigh" "claude-sonnet-5-5' 不支持档位 'xhigh'" "${run_agy[@]}" --thread agy-alias-reject --model claude-sonnet-5-5-medium --model-consent "测试" --effort xhigh
  agy_expect_reject "直接指定 Opus 完整名也校验最终档位" "可用档位：low medium high" "${run_agy[@]}" --thread agy-alias-reject --model claude-opus-5-5-xhigh --model-consent "测试"
  agy_expect_reject "指定 Opus 换族须同意" "指定模型族是 gemini-4-neon；用别的模型族须经用户同意" "${run_agy[@]}" --thread agy-alias-reject --model opus
  agy_expect_reject "未配角色模型时简写须同意" "指定模型族是 （未配置）；用别的模型族须经用户同意" "${run_agy[@]}" --thread agy-alias-reject --role research --model sonnet
  [ "$files_eff" = "$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort | tr '\n' ' ')" ] && ok "档位报错发生在 begin_dispatch 之前：不分配轮号" || bad "档位报错后票上留下了轮次"
  "${agy_env[@]}" "$F" run 1 --role implement --engine antigravity --thread agy-eff2 --prompt "$T/brief.md" --effort xhigh --full-access "测试同意" --title eff2 --no-check --timeout 60 > "$T/agy-eff2.out" 2>&1
  if python3 - "$T/agy.argv" "$steer_dir" <<'PY2'
import json, pathlib, sys
argv = open(sys.argv[1], "rb").read().split(b"\0")[:-1]
assert argv[argv.index(b"--model") + 1] == b"gemini-4-neon-xhigh" and b"--effort" not in argv, argv  # 换后缀，不传 --effort（会与 --model 冲突）
d = pathlib.Path(sys.argv[2]); n = max(int(p.name[4:-len(".request.json")]) for p in d.glob("run-*.request.json"))
req = json.load(open(d / f"run-{n}.request.json")); assert req["model"] == "gemini-4-neon-xhigh" and req["effort"] == "xhigh"
PY2
  then ok "antigravity --effort xhigh：模型名 gemini-4-neon-high → gemini-4-neon-xhigh，无需 --model-consent"; else bad "antigravity --effort 映射" "$(tail -2 "$T/agy-eff2.out")"; fi
  python3 - "$cfg" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace('model = "gemini-4-neon-high"\n', 'model = "gemini-4-neon-high"\neffort = "low"\n', 1))
PY2
  "${agy_env[@]}" "$F" run 1 --role implement --engine antigravity --thread agy-eff3 --prompt "$T/brief.md" --full-access "测试同意" --title eff3 --no-check --timeout 60 > "$T/agy-eff3.out" 2>&1
  python3 - "$T/agy.argv" <<'PY2' && ok "角色配置 [roles.implement.antigravity] effort 生效（-low）" || bad "角色配置 effort"
import sys
argv = open(sys.argv[1], "rb").read().split(b"\0")[:-1]
assert argv[argv.index(b"--model") + 1] == b"gemini-4-neon-low", argv
PY2
  # 角色 effort 已设为 low。简写只继承 model 后缀，且只在换族或角色未配置时传模型同意。
  agy_expect_run_model() {
    local role="$1" requested="$2" expected="$3" thread="agy-model-$3"
    shift 3
    rm -f "$T/agy.argv"
    "${run_agy[@]}" --role "$role" --thread "$thread" --model "$requested" --full-access "测试同意" "$@" > "$T/agy-model.out" 2>&1; rc=$?
    if [ "$rc" -eq 6 ] && grep -Fq "model=$expected " "$T/agy-model.out" && python3 - "$steer_dir" "$T/agy.argv" "$expected" "$thread" <<'PY2'
import json, pathlib, sys
directory, argv_file, expected, thread = sys.argv[1:]
argv = pathlib.Path(argv_file).read_bytes().split(b"\0")
assert argv[argv.index(b"--model") + 1].decode() == expected and b"--effort" not in argv
stem, = [p.with_suffix("") for p in pathlib.Path(directory).glob("run-*.thread") if p.read_text().strip() == thread]
request = json.loads(stem.with_suffix(".request.json").read_text())
assert request["thread"] == thread and request["model"] == expected
PY2
    then ok "antigravity $role --model $requested $* → ${expected}（横幅、请求、agy argv）"
    else bad "antigravity $role --model $requested → $expected" "rc=$rc $(tail -1 "$T/agy-model.out")"; fi
  }
  agy_expect_run_model implement opus claude-opus-5-5-high --model-consent "测试"
  agy_expect_run_model implement opus claude-opus-5-5-low --effort low --model-consent "测试"
  agy_expect_run_model research sonnet claude-sonnet-5-5-medium --model-consent "测试"
  agy_expect_run_model implement sonnet claude-sonnet-5-5-high --effort high --model-consent "测试"
  agy_expect_run_model implement gemini gemini-4-neon-high
  agy_expect_run_model implement gemini gemini-4-neon-medium --effort medium
  agy_expect_run_model implement gemini-4-neon-xhigh gemini-4-neon-xhigh
  agy_expect_run_model implement foo-bar-high foo-bar-high --model-consent "测试"
  cp "$T/config.before-antigravity.toml" "$cfg"

  # ---- 预检：antigravity 并发上限（[engines.antigravity] concurrency，缺省 1，最多 3）----
  sleep 60 & pid=$!
  printf '%s' "$pid" > "$steer_dir/run-97.pid"; printf 'antigravity' > "$steer_dir/run-97.engine"
  local files_before status_before; files_before="$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort | tr '\n' ' ')"; status_before="$("$F" status 1 2>&1 | grep -E '^1 +(run|review)#' | head -1 | awk '{print $2}')"
  expect_grep "整机已有 antigravity 轮次时预检拒绝" "最多 1 个 antigravity" "${run_agy[@]}" --thread agy-busy --full-access "测试同意" --title busy
  if [ "$files_before" = "$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort | tr '\n' ' ')" ] && [ "$status_before" = "$("$F" status 1 2>&1 | grep -E '^1 +(run|review)#' | head -1 | awk '{print $2}')" ]; then
    ok "并发预检被拒不分配轮号：票目录无新增 run-N 文件，status 最近一轮不变"
  else bad "并发预检被拒后票上留下了轮次"; fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; rm -f "$steer_dir"/run-97.*

  local acp_probe=(env FOREMAN_AGY_TRANSPORT=acp "${run_agy[@]}" --thread agy-gate --full-access "测试同意")
  { python3 -c 'import fcntl; fcntl.flock(8, fcntl.LOCK_EX)' 8>&8
    expect_grep "ACP status 标出查询失败原因" "无法核实.*槽位" env FOREMAN_AGY_TRANSPORT=acp "$F" status 1
    agy_expect_reject "ACP doctor 查询失败" "无法核实.*槽位" env FOREMAN_AGY_TRANSPORT=acp FOREMAN_DOCTOR_FAKE=1 FOREMAN_DOCTOR_ARGV_LOG="$T/doctor.argv" "$F" doctor
    agy_expect_reject "ACP 预检命中实际槽锁" "ACP 并发已满" "${acp_probe[@]}"
  } 8>"$FOREMAN_HOME/antigravity.slot.0"
  printf '{"state":"unverified"}' > "$FOREMAN_HOME/antigravity.slot.acp-cleanup.json"
  agy_expect_reject "ACP 预检命中异常账本" "请人工核对" "${acp_probe[@]}"
  rm -f "$FOREMAN_HOME/antigravity.slot.acp-cleanup.json"
  # N=3：两个在跑时第 3 个放行，三个在跑时第 4 个被拒且不分配轮号；超过 3 的配置明确报错
  python3 - "$cfg" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace("[engines.antigravity]\n", "[engines.antigravity]\nconcurrency = 3\n", 1))
PY2
  expect_grep "ACP doctor 标出配置和有效并发" "配置 3，ACP 有效 1" env FOREMAN_AGY_TRANSPORT=acp FOREMAN_DOCTOR_FAKE=1 FOREMAN_DOCTOR_ARGV_LOG="$T/doctor.argv" "$F" doctor
  local sleepers=() i
  sleep 60 & sleepers+=($!); printf '%s' "$!" > "$steer_dir/run-95.pid"; printf 'antigravity' > "$steer_dir/run-95.engine"
  touch "$steer_dir/run-95.jsonl" "$steer_dir/run-95.reaping"; printf '{"transport":"acp"}' > "$steer_dir/run-95.request.json"
  expect_grep "ACP 回收期间保持 RUNNING" "run#95 .*RUNNING .*正在回收" "$F" status 1
  expect_grep "ACP status 实验上限" "配置 3，ACP 有效 2" env FOREMAN_AGY_TRANSPORT=acp FOREMAN_AGY_ACP_SLOTS=2 "$F" status 1
  agy_expect_reject "ACP 在跑拒派 print" "不能混跑" "${run_agy[@]}" --thread no-print --full-access "测试同意"
  rm -f "$steer_dir/run-95.jsonl" "$steer_dir/run-95.reaping"
  files_before="$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort)"
  agy_expect_reject "ACP 配置 3 仍只允许 1 个" "最多 1 个 antigravity" env FOREMAN_AGY_TRANSPORT=acp "${run_agy[@]}" --thread agy-acp --full-access "测试同意"
  [ "$files_before" = "$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort)" ] && ok "ACP 拒派不分配轮号" || bad "ACP 拒派新增轮次"
  rm -f "$steer_dir/run-95.request.json"
  agy_expect_reject "print 在跑拒派 ACP" "不能混跑" env FOREMAN_AGY_ACP_SLOTS=3 "${acp_probe[@]}"
  sleep 60 & sleepers+=($!); printf '%s' "$!" > "$steer_dir/review-96.pid"; printf 'antigravity' > "$steer_dir/review-96.engine"
  expect_grep "status 末行显示 antigravity 上限 3（含 review 轮次）" "antigravity: 2 / 上限 3" "$F" status 1
  "${agy_env[@]}" "$F" run 1 --role implement --engine antigravity --thread agy-n3a --prompt "$T/brief.md" --full-access "测试同意" --title n3a --no-check --timeout 60 > "$T/agy-n3a.out" 2>&1
  grep -q "最多 3 个" "$T/agy-n3a.out" && bad "N=3 时两个在跑，第 3 个被拒了" || ok "N=3：已有 2 个在跑时第 3 个放行"
  sleep 60 & sleepers+=($!); printf '%s' "$!" > "$steer_dir/run-97.pid"; printf 'antigravity' > "$steer_dir/run-97.engine"
  files_before="$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort | tr '\n' ' ')"
  expect_grep "N=3：三个在跑时第 4 个被拒" "最多 3 个 antigravity" "${run_agy[@]}" --thread agy-n3b --full-access "测试同意" --title n3b
  for i in run-95 review-96 run-97; do printf '{"transport":"acp"}' > "$steer_dir/$i.request.json"; done
  agy_expect_reject "ACP 第 4 路预检拒绝" "最多 3 个 antigravity" env FOREMAN_AGY_ACP_SLOTS=3 "${acp_probe[@]}"
  for i in run-95 review-96 run-97; do rm -f "$steer_dir/$i.request.json"; done
  [ "$files_before" = "$(ls "$steer_dir" | grep -E '^run-[0-9]+\.' | sort | tr '\n' ' ')" ] && ok "N=3 被拒同样不分配轮号" || bad "N=3 被拒后票上留下了轮次"
  kill "${sleepers[@]}" 2>/dev/null; wait "${sleepers[@]}" 2>/dev/null; rm -f "$steer_dir"/run-9[567].* "$steer_dir"/review-96.*
  python3 - "$cfg" <<'PY2'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace("[engines.antigravity]\nconcurrency = 3\n", "[engines.antigravity]\nconcurrency = 4\n", 1))
PY2
  expect_grep "concurrency > 3 派发时明确报错" "只能是 1-3" "${run_agy[@]}" --thread agy-n4 --full-access "测试同意" --title n4
  expect_grep "concurrency > 3 时 status 不崩，提示非法" "只能是 1-3" "$F" status 1
  cp "$T/config.before-antigravity.toml" "$cfg"

  # ---- release 能停反重力轮次 ----
  rm -f "$T/agy-rel.pids"
  "${agy_env[@]}" AGY_REPLAY_SCENARIO=hang AGY_REPLAY_PIDS="$T/agy-rel.pids" "$F" run 1 --role implement --engine antigravity --thread agy-rel --prompt "$T/brief.md" \
    --full-access "测试同意" --title rel --no-check --timeout 120 --detach > "$T/agy-rel.out" 2>&1
  for i in $(seq 1 100); do [ -f "$T/agy-rel.pids" ] && [ "$(wc -w < "$T/agy-rel.pids")" -ge 2 ] && break; sleep 0.1; done
  local rel_n rel_agy rel_child; read -r rel_agy rel_child < "$T/agy-rel.pids"
  rel_n="$(ls "$steer_dir" | sed -n 's/^run-\([0-9]*\)\.engine$/\1/p' | sort -n | tail -1)"
  sleep 60 & pid=$!; printf '%s' "$pid" > "$steer_dir/run-98.pid"; printf 'antigravity' > "$steer_dir/run-98.engine"; printf 'agy-rel' > "$steer_dir/run-98.thread"
  local rel_t0=$SECONDS rel_out; rel_out="$("$F" release 1 --thread agy-rel 2>&1)"
  if printf '%s' "$rel_out" | grep -q "已停止 antigravity 轮次" && [ $((SECONDS - rel_t0)) -lt 10 ]; then ok "release 停反重力轮次，且 rc 文件一出现就返回（没白等满宽限期）"
  else bad "release 停反重力轮次" "耗时 $((SECONDS - rel_t0))s: $(printf '%s' "$rel_out" | tail -1)"; fi
  if [ "$(cat "$steer_dir/run-$rel_n.rc" 2>/dev/null)" = 143 ] && ! kill -0 "$rel_agy" 2>/dev/null && ! kill -0 "$rel_child" 2>/dev/null; then
    ok "release 后轮次 rc 143，假 agy 及其子进程无残留"
  else bad "release 后轮次状态" "rc=$(cat "$steer_dir/run-$rel_n.rc" 2>/dev/null) agy=$rel_agy child=$rel_child"; fi
  if kill -0 "$pid" 2>/dev/null; then ok "release 核实身份：pid 文件指向别的进程时不发信号"; else bad "release 误杀了身份不符的进程"; fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; rm -f "$steer_dir"/run-98.*

  if printf '%s\n' "$doctor_nogit_out" | grep -q -- '--- antigravity' && printf '%s\n' "$doctor_nogit_out" | grep -q 'agy fake-1.0'; then
    ok "doctor 有 antigravity 小节且走假 agy"
  else bad "doctor antigravity 小节"; fi
  cd "$saved_pwd" || return
}
