#!/usr/bin/env python3
"""Foreman 简报：出空表、查格式、输出成品。格式不对才拦；内容不拦，只把事实印在表下面。只读，只用标准库；git 只跑读命令。

  brief.py form  --repo <worktree> --base origin/<base> [--head HEAD]     打印空表
  brief.py form  --add '<原来 → 改成>' <简报文件> [--repo … --base …]     接一节改需求的新表
  brief.py check <文件或 -> --repo <worktree> --base origin/<base>        格式对就把成品打到 stdout

最后一次改代码从 git 取。之后只改了说明、测试或只解了合并冲突的，加
  --code-commit <sha> --after '<之后改了什么>'；没有 git 或没有 PR 的，用 --code-time 'MM-DD HH:MM' 代替。
退出码：0 出了成品，提醒在 stderr 和成品里；1 格式不对，stderr 列出全部问题；2 用法或 git 出错。
"""
# 检查都跟着规则走：改了 references/ 下 orchestrate.md 或 templates.md 里下面注释点到的规则，要同时改这里；
# test_brief.py 的 Sources 会核对规则原句还在不在。
import argparse
import os
import re
import subprocess
import sys
import unicodedata
from collections import namedtuple
from datetime import datetime, timedelta
from pathlib import Path

COLS = ['环节', '完成时间', '结果', '交代']
EXTRA = '额外审查'
# 规则 orchestrate.md 第 6 节开头「一个写码事项的顺序」：行名和先后
HINTS = {  # 行名和顺序以这里为准；尖括号里的提示没换掉的，按没填算
    '调研': '', '实现': '谁做的', '机械检查': '看的是当前版本的 CI，还是自己重跑的', '看改动': '含越界核查',
    '小验收': '过 N 项：…。没验成 M 项：…', '复审': '谁审的、几轮；medium 以上怎么处置的，含机器人的意见',
    '减法复审': '没派填 ➖，写为什么；派了的：说能做轻的做了没有',
    EXTRA: '几轮；修了什么，其余为什么不算问题。没有要求的，删掉这一行',
    '大验收': '在真机或浏览器上走过整条流程才算 ✅；不属于四种情况填 ➖',
}
ROWS = list(HINTS)
# 规则 templates.md「Foreman 简报」：「机械检查、看改动、小验收、复审、额外审查、大验收这几行」
TIMED = {'机械检查', '看改动', '小验收', '复审', EXTRA, '大验收'}  # 要盖住最终版本的环节
# 规则 templates.md「Foreman 简报」：「要补」是流程缺了一步，「留意」是可能没问题的
MUST, MAYBE = '要补', '留意'  # 提醒分两级：流程缺了一步的，可能没问题的
ADVICE = {MUST: '补做后再跑一遍；不补的，报可合时告诉用户', MAYBE: '没问题就原样留着，不用改内容来消掉它'}
# 规则 templates.md「Foreman 简报」：结果一栏四选一
MARKS = DONE, PART, SKIP, TODO = '✅', '⚠️', '➖', '❌'
FLOW_FORM = '流程：<完整 | 极简（依据：…）>　复审：<N> 轮　返工：<N> 轮'

HEAD = re.compile(r'##\s+Foreman\s*简报\s*$')
NOTE = '> 脚本提醒'
MADE = re.compile(r'\s*<!--\s*foreman-brief\b.*-->\s*$|' + NOTE)  # 脚本自己印的行，重跑时先去掉
CODE = re.compile(r'\s*最后一次改代码\s*[:：]\s*(.*?)\s*$')
FLOW = re.compile(r'\s*流程\s*[:：]\s*(.+?)\s*$')
COUNTS = re.compile(r'(?P<kind>.+?)[\s,，;；]*复审\s*[:：]\s*(?P<n>\d+)\s*轮?[\s,，;；]*'
                    r'返工\s*[:：]\s*(?P<m>\d+)\s*轮?\s*(?:[(（](?P<note>.*)[)）])?')
LIGHT = re.compile(r'极简\s*[(（]\s*(?:依据\s*[:：]\s*)?(.*?)\s*[)）]')
CHANGE = re.compile(r'###\s*(.+?)\s*改需求\s*[:：]\s*(.*?)\s*$')
TIME = re.compile(r'(?:\d{4}[-/])?(\d{1,2})[-/](\d{1,2})(?:\s+(\d{1,2}):(\d\d))?')
Table = namedtuple('Table', 'before header rows')   # before：上一张表之后、这张表之前的文字行
Brief = namedtuple('Brief', 'skipped body tables tail')  # body：标题到最后一张表的原文；tail：再往后的内容，原样保留


class Usage(Exception):
    """用法或 git 出错，退出 2。"""


def flat(s):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', s)).strip()


def bare(s):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', s))


# ---------- 时间 ----------

def parse_time(s, now):
    """返回 (规整后的写法, datetime, 有没有到分钟)；认不出返回 None。年份取离现在最近的过去，留一个月认出写到将来的。"""
    m = TIME.fullmatch(flat(s))
    if not m:
        return None
    mon, day, hour, minute = (int(x) if x else 0 for x in m.groups())
    for year in (now.year, now.year - 1):
        try:
            t = datetime(year, mon, day, hour, minute)
        except ValueError:
            continue
        if t - now <= timedelta(days=31):
            exact = m.group(3) is not None
            return t.strftime('%m-%d %H:%M' if exact else '%m-%d'), t, exact
    return None


# ---------- git ----------

def git(repo, *args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1')
    try:
        p = subprocess.run(['git', '-C', repo] + list(args), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        raise Usage('跑不了 git：%s' % e)
    if p.returncode:
        raise Usage('git %s 失败：%s' % (' '.join(args), p.stderr.decode('utf-8', 'replace').strip()))
    return p.stdout.decode('utf-8', 'replace').rstrip('\n')


def commits(repo, *args):
    out = git(repo, 'log', '--no-show-signature', '--no-color', '--first-parent', '--format=%H%x09%ct%x09%s', *args)
    rows = [line.split('\t', 2) for line in out.split('\n') if line]
    return [(sha, datetime.fromtimestamp(int(ct)).replace(second=0), subject) for sha, ct, subject in rows]


def show(items):
    return ''.join('\n  %s %s %s' % (sha[:9], t.strftime('%m-%d %H:%M'), subject) for sha, t, subject in items)


def code_time(a, now):
    """返回 (最后一次改代码的时间, 行尾说明, 给人看的提示)；只有 form --add 可以不给，返回 None。"""
    if a.code_time:
        if a.repo or a.base or a.code_commit or a.after:
            raise Usage('--code-time 只在没有 git 仓库或没有 PR 时用，不和 --repo / --base / --code-commit / --after 一起给')
        t = parse_time(a.code_time, now)
        if not t or not t[2] or t[1] > now:
            raise Usage('--code-time 要写成 MM-DD HH:MM，且不能在将来：%s' % a.code_time)
        return t[1], '', []
    if not (a.repo and a.base):
        if a.cmd == 'form' and a.add is not None and not (a.repo or a.base or a.code_commit or a.after):
            return None
        raise Usage('要给 --repo 和 --base，没有 git 仓库的给 --code-time')
    if a.after and not a.code_commit:
        raise Usage('--after 要和 --code-commit 一起给')
    base, head = (git(a.repo, 'rev-parse', '--verify', r + '^{commit}') for r in (a.base, a.head))
    span = base + '..' + head
    # 规则 templates.md「Foreman 简报」：最后一次改代码「从提交记录里取，同步 base 的合并不算」
    if not a.code_commit:
        found = commits(a.repo, '--no-merges', '-1', span)
        if not found:
            raise Usage('%s..%s 里没有非合并提交。核对 --base；只有合并提交的用 --code-commit 指定' % (a.base, a.head))
        notes = ['最后一次改代码取自：' + show(found)]
        merges = commits(a.repo, '--merges', found[0][0] + '..' + head)
        if merges:
            notes.append('之后还有合并提交，解冲突时改了代码的，用 --code-commit 指定那一个：' + show(merges))
        return found[0][1], '', notes
    sha = git(a.repo, 'rev-parse', '--verify', a.code_commit + '^{commit}')
    if sha not in git(a.repo, 'rev-list', span).split():
        raise Usage('--code-commit %s 不在 %s..%s 范围内' % (a.code_commit, a.base, a.head))
    later = commits(a.repo, sha + '..' + head)
    if later and not a.after:
        raise Usage('--code-commit 之后还有提交，用 --after 写明之后改了什么：' + show(later))
    after = re.sub(r'^之后\s*[:：]?\s*', '', ' '.join((a.after or '').split()))
    notes = ['核对这些提交是不是真的没改代码（--code-commit 之后的）：' + show(later)] if later else []
    return commits(a.repo, '-1', sha)[0][1], '（之后：%s）' % after if after else '', notes


# ---------- 读和写 ----------

def cells(line):
    """按没转义的 | 切开；结果符号有没有变体选择符都认。"""
    s = re.sub(r'^\||(?<!\\)\|$', '', line.strip())
    out = [c.strip() for c in re.split(r'(?<!\\)\|', s)]
    if len(out) == len(COLS):
        mark = re.sub('[\ufe0e\ufe0f]', '', out[2])
        out[2] = PART if mark == PART[0] else mark
    return out


def parse(text):
    lines = text.lstrip('\ufeff').replace('\r\n', '\n').split('\n')
    heads = [i for i, line in enumerate(lines) if HEAD.match(line)]
    if not heads:
        return None
    start = heads[-1]
    end = next((i for i in range(start + 1, len(lines)) if re.match(r'#{1,2}\s', lines[i])), len(lines))
    own = [x for x in lines[start:end] if not MADE.match(x)]
    tables, begin, rows = [], 1, None  # begin：还没归到哪张表的第一行；rows：正在读的表
    for i, line in enumerate(own):
        if not line.lstrip().startswith('|'):
            rows = None
            continue
        row = cells(line)
        if rows is None and flat(row[0]) == COLS[0]:
            rows = []
            tables.append(Table(own[begin:i], [flat(c) for c in row], rows))
        elif rows is None:
            continue
        elif not all(re.fullmatch(r':?-+:?', c) for c in row):
            rows.append(row)
        begin = i + 1
    return Brief(any(x.strip() for x in lines[:start]), '\n'.join(own[:begin]), tables,
                 '\n'.join(own[begin:] + lines[end:]).strip('\n'))


def table_text(rows):
    return '\n'.join(['| ' + ' | '.join(COLS) + ' |', '|---|---|---|---|'] + ['| ' + ' | '.join(r) + ' |' for r in rows])


def blank(names, hints):
    return table_text([[n, '', '', '<%s>' % hints[n] if hints.get(n) else ''] for n in names])


def version():
    try:
        text = (Path(__file__).resolve().parent.parent / 'SKILL.md').read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return 'unknown'
    m = re.search(r'^\s*version:\s*["\']?([\w.+-]+)', text, re.M)
    return m.group(1) if m else 'unknown'


def join(*parts):
    return '\n\n'.join(p for p in (x.strip('\n') for x in parts) if p) + '\n'


# ---------- 查格式、出提醒 ----------

def check_flow(line, bad):
    """返回 (规整后的首行, 复审轮数)；轮数读不出为 None。"""
    where, fix = '首行', '照这个写：' + FLOW_FORM
    # 规则里没写，格式由本脚本定：首行的写法
    if line is None:
        bad(where, '没有「流程：」这一行', fix)
        return '', None
    m = COUNTS.fullmatch(line)
    found = m or re.search(r'复审\s*[:：]\s*(?P<n>\d+)\s*轮', line)
    n = int(found.group('n')) if found else None
    kind = m.group('kind').strip() if m else re.split(r'[\s,，;；]*(?:复审|返工)\s*[:：]', line)[0]
    # 规则 templates.md「Foreman 简报」：首行的复审轮数是派过的总轮数，返工轮数是发回实现者改了几轮
    if n is None:
        bad(where, '没有写「复审：N 轮」', '补上复审一共几轮，没派写 0；减法复审该不该派看它。' + fix)
    elif not m:
        bad(where, '「复审」「返工」没按格式写', '后面只写数字加「轮」，返工的说明放进紧跟着的一对括号里。' + fix)
    light = LIGHT.fullmatch(kind)
    # 规则 orchestrate.md 第 7 节「报可合时把 Foreman 简报写进 PR 描述」：走极简流程的在第一行写明依据；「完整」不带说明是本脚本定的格式
    if light and bare(light.group(1)):
        kind = '极简（依据：%s）' % light.group(1)
    elif kind.startswith('极简'):
        bad(where, '走极简没写依据', '写成「极简（依据：…）」；规则：走极简流程的在第一行写明依据')
    elif re.match(r'完整\s*[(（,，]', kind):
        bad(where, '「完整」后面带了别的内容', '只写「完整」，说明挪到「实现」那一行的交代里')
    elif kind != '完整':
        bad(where, '流程写的是「%s」' % kind, '只有「完整」和「极简（依据：…）」两种，按实际走的选一个')
    if not m:
        return '', n
    note = '（%s）' % m.group('note') if m.group('note') else ''
    return '流程：%s　复审：%d 轮　返工：%d 轮%s' % (kind, n, int(m.group('m')), note), n


def check_row(where, row, now, bad):
    """查最后一张表的一行，时间就地规整；返回完成时间，没有的返回 None。"""
    name, when, mark, note = row
    if re.fullmatch(r'<[^<>]*>', note):
        note = ''
    # 规则 templates.md「Foreman 简报」：每一行都填
    if not (when or mark or note):
        return bad(where, '这一行还没填', '填上时间、结果和交代' + ('；项目规则和用户都没要求的，删掉这一行' if name == EXTRA else ''))
    if not note:
        bad(where, '交代是空的', '用一两句写清做了什么、为什么不做，或漏了什么')
    # 规则 templates.md「Foreman 简报」：结果一栏只填符号，四选一
    if mark not in MARKS:
        bad(where, '结果写的是「%s」' % mark, '只填一个符号：✅ 做了、⚠️ 没做全、➖ 不做、❌ 未做；文字放到交代里')
    if re.fullmatch('[-—–➖\ufe0f]+', when):
        row[1] = SKIP
        return None
    # 规则 templates.md「Foreman 简报」：写成 `MM-DD HH:MM`，只知道哪天的写 `MM-DD`，没做的填 ➖
    t = parse_time(when, now)
    if not t:
        return bad(where, '完成时间「%s」没按格式写' % when, '只有三种写法：MM-DD HH:MM、只知道哪天的写 MM-DD、没做的填 ➖')
    row[1] = t[0]
    # 规则 templates.md「Foreman 简报」：完成时间写这个环节最后一次做完的时间，所以不会在将来
    if t[1] > now:
        bad(where, '完成时间 %s 在将来' % t[0], '写实际做完的时间（本机时区，现在是 %s）' % now.strftime('%m-%d %H:%M'))
    return t


def check(text, code, suffix, now):
    """返回 (成品, 格式问题, 内容提醒, 提示)。code 为最后一次改代码的时间。"""
    problems, facts, notes = [], [], []

    def bad(where, what, fix):
        problems.append('[%s] %s。怎么补：%s' % (where, what, fix))

    brief = parse(text)
    # 规则 templates.md「Foreman 简报」：空表和成品都由脚本出，格式不对不输出；内容不拦
    if brief is None or not brief.tables:
        bad('整份', '没有「## Foreman 简报」' if brief is None else '「## Foreman 简报」下面没有以「环节」开头的表', '先用 brief.py form 出空表再填')
        return '', problems, facts, notes
    tables, final = brief.tables, len(brief.tables) - 1

    def at(i, row=''):
        table = '最后一张表' if i == final else '第 %d 张表' % (i + 1)
        return table + ('「%s」行' % row if row else '')

    flow_at = next((i for i, x in enumerate(tables[0].before) if FLOW.match(x)), None)
    flow, rounds = check_flow(None if flow_at is None else FLOW.match(tables[0].before.pop(flow_at)).group(1), bad)

    for i, t in enumerate(tables):  # 列数和结果符号每张表都查
        # 规则里没写，格式由本脚本定：四列
        if len(t.header) != len(COLS):
            bad(at(i), '表头是「%s」' % ' | '.join(t.header), '四列依次是 ' + ' | '.join(COLS))
        for row in t.rows:
            row[0] = flat(row[0]).strip('* ')
            row[0] = row[0].replace(' ', '') if row[0].replace(' ', '') in ROWS else row[0]
            if len(row) != len(COLS):
                if len(row) != len(t.header):
                    bad(at(i, row[0]), '有 %d 列，要四列' % len(row), '交代里有 | 的写成 \\|')
            # 规则 templates.md「Foreman 简报」：结果一栏四选一；旧表只留作记录，别的不查
            elif i != final and row[2] not in MARKS:
                bad(at(i, row[0]), '结果写的是「%s」' % row[2], '只填 ✅ ⚠️ ➖ ❌ 之一')

    def marks(name):
        return [(i, r[2]) for i, t in enumerate(tables) for r in t.rows if r[0] == name and len(r) == len(COLS)]

    last = tables[final]
    names = [r[0] for r in last.rows]
    # 规则 templates.md「Foreman 简报」：每一行都填；额外审查按 orchestrate.md 第 6 节是可选的，可以没有
    for name in ROWS:
        if name not in names and name != EXTRA:
            bad(at(final), '缺「%s」这一行' % name, '补上这一行，按实际情况填')
    # 规则里没写，格式由本脚本定：一个环节一行
    for name in sorted({n for n in names if names.count(n) > 1}):
        bad(at(final, name), '出现了不止一次', '合成一行，时间写最后一次做完的')
    # 规则 templates.md「Foreman 简报」：项目自己要求的环节可以加行，放在最后
    order = last.rows  # 交代里写「同上」的不代排，免得指错行
    if not any('同上' in r[-1] for r in order):
        order = sorted(order, key=lambda r: ROWS.index(r[0]) if r[0] in ROWS else len(ROWS))
    stamp = code.strftime('%m-%d %H:%M')
    # 规则 templates.md「Foreman 简报」：能不能报可合只看最后一张表
    for row in (r for r in order if len(r) == len(COLS)):
        t = check_row(at(final, row[0]), row, now, bad)
        # 规则 orchestrate.md 第 7 节：最后一张表里有 ❌ 的不报可合
        if row[2] == TODO:
            facts.append((MUST, row[0] + '没做'))
        if row[2] != DONE or row[0] not in TIMED:
            continue
        # 规则 templates.md「Foreman 简报」：只知道哪天的写 `MM-DD`；写了但判不了先后，所以是留意
        if not t or not t[2] and t[1].date() == code.date():
            facts.append((MAYBE, row[0] + '没写到分钟，核不了是否覆盖最终版本'))
        # 规则 templates.md「Foreman 简报」：早于「最后一次改代码」就是没覆盖最终版本；
        # 规则 orchestrate.md 第 6 节「返工」：机械检查每次重做、看改动看增量、复审再派一轮、额外审查对增量再跑，早了就是要补
        elif t[1] < code:
            # 规则 orchestrate.md 第 7 节「返工后的复测分两档」：没改到看得见的地方，验收可以不重做，所以是留意
            level = MAYBE if row[0] in ('小验收', '大验收') else MUST
            facts.append((level, '%s完成于 %s，早于最后一次改代码 %s' % (row[0], t[0], stamp)))
    if any(r[2] == TODO for r in order if len(r) == len(COLS)):
        notes.append('有 ❌，先别报可合')

    reviews = marks('复审')
    did = [i for i, m in reviews if m in (DONE, PART)]
    # 规则 orchestrate.md 第 6 节「返工」：改需求引出的这一轮复审不计入第 ⑤ 条的轮次；第一张做过复审的表不扣
    extra = max(len(did) - 1, 0)
    # 规则 orchestrate.md 第 6 节「复审」第 ⑤ 条：第 2 轮起默认派减法复审，派不派由编排者定，级别见 templates.md「Foreman 简报」：2 轮算「留意」，3 轮以上算「要补」
    if rounds and rounds - extra >= 2 and not any(m in (DONE, PART) for _, m in marks('减法复审')):
        aside = '（其中改需求引出的 %d 轮不算）' % extra if extra else ''
        facts.append((MUST if rounds - extra >= 3 else MAYBE, '复审 %d 轮%s，没派减法复审' % (rounds, aside)))
    # 规则 templates.md「Foreman 简报」：首行的复审轮数是派过的总轮数，和复审行要对得上
    if rounds == 0 and any(m == DONE for _, m in reviews):
        facts.append((MUST, '首行写复审 0 轮，表里的复审填了 ✅'))
    elif rounds and not did:
        facts.append((MUST, '首行写复审 %d 轮，各张表的复审都没填 ✅ 或 ⚠️' % rounds))
    facts.sort(key=lambda x: x[0] != MUST)

    # 最后一张表前面的文字：改需求的标题、最后一次改代码，其余原样
    earlier, title, before = [], '', list(last.before)
    # 规则 templates.md「Foreman 简报」：中途改了需求的，每改一次加一张表；标题的写法由本脚本定
    if final:
        at_title = next((i for i in reversed(range(len(before))) if CHANGE.match(before[i])), None)
        m = None if at_title is None else CHANGE.match(before[at_title])
        t = parse_time(m.group(1), now) if m else None
        if t and t[2] and bare(m.group(2)):
            title = '### %s 改需求：%s' % (t[0], m.group(2))
            earlier, before = before[:at_title], before[at_title + 1:]
        else:
            bad(at(final), '上面没有写成「### MM-DD HH:MM 改需求：原来 → 改成」的标题', '补上改需求的时间和内容，或用 form --add 出这一节')
    for x in [x for x in before if CODE.match(x)]:
        old = CODE.match(x).group(1)
        before.remove(x)
        if not suffix and re.fullmatch(re.escape(stamp) + r'\s*（.*）', old):
            suffix = old[len(stamp):].strip()
        elif old and old[0] != '<' and old != stamp + suffix:
            notes.append('草稿里最后一次改代码写的是「%s」，已换成 %s' % (old, stamp + suffix))
    if brief.skipped:
        notes.append('简报前面的 PR 描述没有输出：替换时从「## Foreman 简报」那一行换到结尾')
    # 规则 templates.md「Foreman 简报」：每改一次加一张表
    if any(CHANGE.match(x) for x in brief.tail.split('\n')):
        bad('改需求', '标题下面没有以「环节」开头的表', '用 form --add 出这一节，列全每一行')
    if brief.tail:
        notes.append('最后一张表后面还有别的内容，原样接在隐藏标记之后，没有查')

    parts = ['## Foreman 简报', flow]
    for t in tables[:final]:
        parts += ['\n'.join(t.before), table_text(t.rows)]
    parts += ['\n'.join(earlier), title, '\n'.join(before), '最后一次改代码：' + stamp + suffix, table_text(order),
              '\n'.join('%s（%s）：%s' % (NOTE, *x) for x in facts), '<!-- foreman-brief %s -->' % version(), brief.tail]
    return join(*parts), problems, facts, notes


# ---------- 命令 ----------

def form(a, now):
    got = code_time(a, now)
    line = '最后一次改代码：' + (got[0].strftime('%m-%d %H:%M') + got[1] if got else '<MM-DD HH:MM>')
    notes = got[2] if got else []
    if a.add is None:
        if a.file:
            raise Usage('form 只有带 --add 时才读简报文件')
        return join('## Foreman 简报', FLOW_FORM, line, blank(ROWS, HINTS)), notes
    change = ' '.join(a.add.split())
    if not a.file or not change:
        raise Usage("要写成 form --add '<原来 → 改成>' <已有简报文件>")
    brief = parse(read(a.file))
    if brief is None or not brief.tables:
        raise Usage('%s 里没有简报表' % a.file)
    had = [flat(r[0]) for r in brief.tables[-1].rows]
    names = [n for n in ROWS if n != EXTRA or n in had] + [n for n in had if n not in ROWS]
    title = '### %s 改需求：%s' % (now.strftime('%m-%d %H:%M'), change)
    return join(brief.body, title, line, blank(names, dict.fromkeys(names, '不用重走的填 ➖，写为什么')), brief.tail), notes


def read(path):
    try:
        data = sys.stdin.buffer.read() if path == '-' else Path(path).read_bytes()
        return data.decode('utf-8')
    except (OSError, UnicodeError) as e:
        raise Usage('读不了 %s：%s' % (path, e))


def main(argv=None, now=None):
    now = now or datetime.now()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    for name in ('form', 'check'):
        s = sub.add_parser(name)
        s.add_argument('file', nargs='?' if name == 'form' else None)
        if name == 'form':
            s.add_argument('--add', metavar='<原来 → 改成>')
        for flag in ('--repo', '--base', '--code-commit', '--after', '--code-time'):
            s.add_argument(flag)
        s.add_argument('--head', default='HEAD')
    a = p.parse_args(argv)
    problems, facts = [], []
    try:
        if a.cmd == 'form':
            out, notes = form(a, now)
        else:
            got = code_time(a, now)
            out, problems, facts, notes = check(read(a.file), got[0], got[1], now)
            notes = got[2] + ([] if problems else notes)
    except Usage as e:
        print('出错：%s' % e, file=sys.stderr)
        return 2
    for n in notes:
        print('提示：' + n, file=sys.stderr)
    if problems:
        print('格式不对，%d 处。如实填就行：没做就填 ❌ 或写漏了，不会因此出不了简报。' % len(problems), file=sys.stderr)
        for i, x in enumerate(problems, 1):
            print('%d. %s' % (i, x), file=sys.stderr)
        return 1
    for level in (MUST, MAYBE):
        found = [fact for x, fact in facts if x == level]
        if found:
            print('提醒（%s）：\n  %s\n  → %s' % (level, '\n  '.join(found), ADVICE[level]), file=sys.stderr)
    sys.stdout.write(out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
