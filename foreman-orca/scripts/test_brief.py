#!/usr/bin/env python3
"""brief.py 的测试：内容全是编的，git 仓库现建现删。"""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import brief  # noqa: E402

NOW = datetime(2026, 6, 10, 18, 0)
CODE = datetime(2026, 6, 10, 12, 0)
GOOD = {
    '调研': '06-09 | ✅ | 看了现有写法，照着扩展',
    '实现': '06-10 12:00 | ✅ | 甲模型写的',
    '机械检查': '06-10 12:20 | ✅ | 当前版本的 CI 全过',
    '看改动': '06-10 12:30 | ✅ | 只动了说好的两个文件',
    '小验收': '➖ | ➖ | 没有可见面，是个命令行工具',
    '复审': '06-10 13:00 | ✅ | 乙模型一轮，没有意见',
    '减法复审': '➖ | ➖ | 只有一轮',
    '大验收': '➖ | ➖ | 不属于四种情况',
}
FLOW = '流程：完整　复审：1 轮　返工：0 轮'


def table(**change):
    rows = dict(GOOD, **change)
    return '| 环节 | 完成时间 | 结果 | 交代 |\n|---|---|---|---|\n' + ''.join(
        '| %s | %s |\n' % kv for kv in rows.items() if kv[1] is not None)


def draft(flow=FLOW, code='06-10 12:00', **change):
    return '## Foreman 简报\n\n%s\n\n最后一次改代码：%s\n\n%s' % (flow, code, table(**change))


def run(text, code=CODE, suffix='', now=NOW):
    return brief.check(text, code, suffix, now)


# 规则原句 → brief.py 里对应的检查。原句不在了，说明规则改过：先核对那条检查，两边一致后再更新这里的原句
SOURCES = {
    'orchestrate.md': {
        '调研（按需）→ 实现（做完自己推并开 draft PR）→ **你验收这一轮**（越界核查 → 机械检查 → 看改动）→ 小验收（有可见面时）→ 复审 ↔ 返工（第 2 轮复审起默认并跑减法复审）→ 额外审查（项目规则或用户要求时才做）→ 大验收（四种情况才做）→ 收口':
            'ROWS 的行名和先后',
        '需求或方案变了、或者要加新行为的': '「减法复审没做」提醒里扣掉的轮数（extra）',
        '第 2 轮复审起，默认同时派一个减法复审': '「减法复审没做」提醒，从第 2 轮算起',
        '这是默认，不是硬性：派不派、哪一轮派，由你': '「减法复审没做」提醒，2 轮只是留意',
        '复审之后代码只要又改过，就**必再派一轮审增量**': '复审早于最后一次改代码，算要补',
        '机械检查：每次重做，对着最终版本': '机械检查早于最后一次改代码，算要补',
        '看改动：每次看这一轮的增量': '看改动早于最后一次改代码，算要补',
        '额外审查：做过的，对增量再跑': '额外审查早于最后一次改代码，算要补',
        '小验收、大验收：按第 7 节「返工后的复测」判': '小验收、大验收早于最后一次改代码，只算留意',
        '验收通过后的返工不重跑整套冒烟': '小验收、大验收早于最后一次改代码，只算留意',
        '它引出的这一轮复审不计入第 ⑤ 条的轮次': '「减法复审没做」提醒里扣掉的轮数（extra）',
        '最后一张表里有 ❌ 的不报可合': '「某某没做」提醒，算要补',
        '走极简流程的在第一行写明依据': 'check_flow：走极简没写依据就拦',
        '### 额外审查（可选，默认不做）': '缺行检查里放过「额外审查」',
    },
    'templates.md': {
        '减法复审没做的，复审 2 轮算「留意」，3 轮以上算「要补」；改需求引出的那一轮不算': '「减法复审没做」提醒的级别',
        '格式不对不输出；内容不拦': '哪些拦、哪些只提醒',
        '结果四选一：✅ 做了、⚠️ 没做全（只做了一部分）、➖ 不做（按规则或用户的话不需要）、❌ 未做（该做没做）': 'MARKS 四个符号、报错里的含义',
        '这几行，完成时间早于「最后一次改代码」就是没覆盖最终版本': 'TIMED 和早于最后一次改代码的提醒',
        '写成 `MM-DD HH:MM`，只知道哪天的写 `MM-DD`': 'parse_time 和完成时间的检查',
        '**完成时间写这个环节最后一次做完的时间**': '完成时间在将来就拦',
        '不凭印象写；你自己做的（看改动、自己重跑的检查）做完当场记下时间。没做的填 ➖': '完成时间可以填 ➖',
        '**能不能报可合只看最后一张表**': '完成时间、缺行和提醒只看最后一张表',
        '「要补」是流程缺了一步': 'MUST 这一级',
        '「留意」是可能没问题的': 'MAYBE 这一级',
        '首行的复审轮数是派过的总轮数，返工轮数是发回实现者改了几轮': 'check_flow 和首行轮数对不上的提醒',
        '由脚本从提交记录里取，同步 base 的合并不算': 'code_time 跳过合并提交',
        '每改一次加一张表': 'form --add 和改需求标题的检查',
        '项目自己要求的环节可以加行': '不认识的行不拦',
    },
}
REFERENCES = Path(brief.__file__).resolve().parent.parent / 'references'


@unittest.skipUnless(REFERENCES.is_dir(), '找不到 ../references/，没法核对规则原句')
class Sources(unittest.TestCase):
    def test_rules_still_say_so(self):
        for name, rules in SOURCES.items():
            text = (REFERENCES / name).read_text(encoding='utf-8')
            for quote, where in rules.items():
                with self.subTest(quote):
                    if quote not in text:
                        self.fail('\n规则改了：%s 里找不到「%s」。\n核对 brief.py 的这条检查：%s。\n两边一致后，再更新 SOURCES 里的原句。'
                                  % (name, quote, where))

    def test_timed_rows(self):
        text = (REFERENCES / 'templates.md').read_text(encoding='utf-8')
        timed = re.search(r'^- (\S+)这几行，完成时间早于', text, re.M)
        self.assertEqual(set(timed.group(1).split('、')) if timed else None, brief.TIMED, '规则改了：核对 brief.py 的 TIMED，两边一致后再改这条测试')


class Case(unittest.TestCase):
    def ok(self, text, *facts, **kw):
        """一次出成品，提醒正好是这几条（级别：事实），都印在最后一张表和隐藏标记之间；成品再跑一遍不变。"""
        out, problems, got, _ = run(text, **kw)
        self.assertEqual(problems, [])
        self.assertEqual(['%s：%s' % x for x in got], list(facts))
        printed = ''.join('> 脚本提醒（%s）：%s\n' % x for x in got)
        self.assertIn('|\n\n' + printed + ('\n' if facts else '') + '<!-- foreman-brief', out)
        self.assertEqual(out.count('脚本提醒'), len(facts))
        self.assertEqual(run(out, **kw)[:3], (out, [], got))
        return out

    def bad(self, text, *words, count=1, **kw):
        problems = run(text, **kw)[1]
        self.assertEqual(len(problems), count, problems)
        for w in words:
            self.assertIn(w, '\n'.join(problems))


class Format(Case):
    def test_good(self):
        out = self.ok(draft())
        self.assertTrue(out.startswith('## Foreman 简报\n\n' + FLOW + '\n\n最后一次改代码：06-10 12:00\n\n| 环节'))
        self.assertRegex(out, r'\|\n\n<!-- foreman-brief \S+ -->\n$')

    def test_small_differences_are_normalised(self):
        text = draft('流程:极简(依据:只改说明)  复审： １轮 返工：2', 机械检查='6-10  12：20 | ✅ | 过了',
                     复审='06-10 13:00 | ⚠ | 只看了一半，另一半是生成的文件', 大验收='- | ➖️ | 不属于四种情况')
        out = self.ok(text.replace('| 看改动 |', '|  **看改动**|').replace('\n', '\r\n'))
        for want in ('流程：极简（依据：只改说明）　复审：1 轮　返工：2 轮\n', '| 机械检查 | 06-10 12:20 |', '| ⚠️ |', '\n| 看改动 |',
                     '| 大验收 | ➖ | ➖ |'):
            self.assertIn(want, out)

    def test_flow_line(self):
        self.ok(draft('流程：完整　复审：1 轮　返工：3 轮（第 3 轮只做减法（删两处））'))
        for flow in ('流程：完整　返工：0 轮', '流程：标准　复审：1 轮　返工：0 轮', '流程：极简　复审：1 轮　返工：0 轮',
                     '流程：极简（依据：…）　复审：1 轮　返工：0 轮', '流程：完整（依据：碰了权限）　复审：1 轮　返工：0 轮',
                     '流程：完整　复审：1 轮　返工：改了 2 轮'):
            self.bad(draft(flow), '写的是「%s」' % flow, '照这个写')
        self.bad(draft('随便一句'), '没有「流程：」')

    def test_rows(self):
        self.bad(draft(调研=None, 减法复审=None), '缺「调研」', '缺「减法复审」', count=2)
        self.bad(draft() + '| 复审 | 06-10 13:00 | ✅ | 又一轮 |\n', '不止一次')
        self.bad(draft(看改动='06-10 12:30 | ✅ | 改了 a | b 两处'), '有 5 列', '\\|')
        self.ok(draft(看改动='06-10 12:30 | ✅ | 改了 `a \\| b` 两处'))
        self.bad(draft(看改动='06-10 12:30 | 通过 | 看过'), '只填一个符号')
        self.bad(draft().replace('| 环节 | 完成时间 |', '| 环节 |'), '表头')
        self.bad(draft().replace('| 环节 | 完成时间 |', '| 环节 | 开始时间 |'), '表头')

    def test_row_order(self):
        extra = '| 灰度观察 | ➖ | ➖ | 无 |\n'
        review = '| 额外审查 | 06-10 14:00 | ✅ | 一轮，没有要改的 |\n'
        head, _, rest = draft().partition('| 调研')
        out = self.ok(head + extra + '| 调研' + rest + review)
        names = [x.split(' | ')[0][2:] for x in out.splitlines() if x.startswith('| ')][1:]
        self.assertEqual(names, brief.ROWS + ['灰度观察'])

    def test_own_rows(self):
        self.ok(draft(灰度观察='➖ | ➖ | 不需要'))
        self.bad(draft(灰度观察='昨晚 | ✅ | 看过'), '「灰度观察」行', '没按格式写')

    def test_own_row_name_keeps_spaces(self):
        out = self.ok(draft(**{'API v2 兼容性': '➖ | ➖ | 没碰接口'}).replace('| 看改动 |', '| 看 改动 |'))
        self.assertIn('\n| API v2 兼容性 |', out)
        self.assertIn('\n| 看改动 |', out)

    def test_unfilled_form(self):
        text = brief.join('## Foreman 简报', brief.FLOW_FORM, brief.blank(brief.ROWS, brief.HINTS))
        problems = run(text)[1]
        self.assertEqual(sum('还没填' in p for p in problems), 9)
        self.assertIn('删掉这一行', '\n'.join(problems))

    def test_missing_brief(self):
        self.bad('只有正文', '没有「## Foreman 简报」')
        self.bad('## Foreman 简报\n\n以后补', '没有以「环节」开头的表')

    def test_surroundings(self):
        old = '示例：\n\n## Foreman 简报\n\n旧的\n\n## 改动\n\n- 一处\n\n'
        tail = '要知道的：晚上才生效。\n\n## 备注\n\n| 环节 | 别的表 |\n|---|---|\n\n署名一行'
        out = self.ok(old + draft() + tail)
        self.assertNotIn('旧的', out)
        self.assertRegex(out, r'<!-- foreman-brief \S+ -->\n\n要知道的')
        self.assertTrue(out.endswith(tail + '\n'))
        self.assertEqual(out.count('<!-- foreman-brief'), 1)
        self.assertEqual(len(run(old + draft() + tail)[3]), 1)


class Times(Case):
    def test_three_forms_for_every_row(self):
        for name in brief.ROWS:
            for when in ('06-10 12:30', '06-10', '➖'):
                self.ok(draft(**{name: when + ' | ⚠️ | 只做了一半'}))
            for when in ('06-10 13:0x', '06-10 下午', '06-31', '见页面', ''):
                self.bad(draft(**{name: when + ' | ⚠️ | 只做了一半'}), name, '没按格式写')
        self.bad(draft(看改动='06-10 18:01 | ✅ | 看过'), '在将来')
        self.bad(draft(看改动='06-11 | ⚠️ | 只看了一半'), '在将来')

    def test_note_must_be_written(self):
        self.bad(draft(看改动='06-10 12:30 | ✅ | '), '交代是空的')
        self.bad(draft(看改动='06-10 12:30 | ✅ | <含越界核查>'), '交代是空的')


class Facts(Case):
    """内容不拦，只把事实印出来。"""

    def test_final_version(self):
        for name in brief.TIMED:
            level = '留意：' if name in ('小验收', '大验收') else '要补：'
            unsure = '留意：' + name + '没写到分钟，核不了是否覆盖最终版本'
            self.ok(draft(**{name: '06-10 11:59 | ✅ | 做了'}), level + name + '完成于 06-10 11:59，早于最后一次改代码 06-10 12:00')
            self.ok(draft(**{name: '06-09 | ✅ | 做了'}), level + name + '完成于 06-09，早于最后一次改代码 06-10 12:00')
            self.ok(draft(**{name: '06-10 | ✅ | 做了'}), unsure)
            self.ok(draft(**{name: '➖ | ✅ | 做了'}), unsure)
            self.ok(draft(**{name: '06-10 12:00 | ✅ | 同一分钟'}))
            self.ok(draft(**{name: '06-10 11:59 | ⚠️ | 之后只同步了主干'}))
        self.ok(draft(看改动='06-10 | ✅ | 改完第二天看的'), code=datetime(2026, 6, 9, 23, 0))
        self.ok(draft(调研='06-01 | ✅ | 看过', 减法复审='06-10 11:00 | ✅ | 删了一处'))

    def test_new_year(self):
        rows = {k: '➖ | ➖ | 用户说这次免了' for k in GOOD}
        kw = dict(code=datetime(2026, 12, 31, 23, 0), now=datetime(2027, 1, 2, 9, 0))
        self.ok(draft(FLOW, **dict(rows, 复审='12-31 23:30 | ✅ | 一轮')), **kw)
        self.ok(draft(FLOW, **dict(rows, 复审='01-01 | ✅ | 一轮')), **kw)
        self.ok(draft(FLOW, **dict(rows, 复审='12-31 22:30 | ✅ | 一轮')), '要补：复审完成于 12-31 22:30，早于最后一次改代码 12-31 23:00', **kw)
        self.bad(draft(FLOW, **dict(rows, 复审='01-03 08:00 | ✅ | 一轮')), '在将来', **kw)
        kw['code'] = datetime(2027, 1, 1, 8, 0)
        self.ok(draft(FLOW, **dict(rows, 复审='12-31 23:30 | ✅ | 一轮')), '要补：复审完成于 12-31 23:30，早于最后一次改代码 01-01 08:00', **kw)

    def test_review_rounds(self):
        none = '流程：完整　复审：0 轮　返工：0 轮'
        self.ok(draft(none), '要补：首行写复审 0 轮，表里的复审填了 ✅')
        self.ok(draft(none, 复审='➖ | ➖ | 只改错字'))
        self.ok(draft(复审='➖ | ➖ | 只改错字'), '要补：首行写复审 1 轮，各张表的复审都没填 ✅ 或 ⚠️')
        self.ok(draft(复审='06-10 13:00 | ✅ | 一轮；另连跑 500 轮没有出错'))  # 轮数只认首行

    def test_trim(self):
        two = '流程：完整　复审：2 轮　返工：1 轮'
        for note in ('没做', '无', '两轮收敛', '漏了', '只加了八行，没有新增状态'):  # 理由写什么都一样印
            self.ok(draft(two, 减法复审='➖ | ➖ | ' + note), '留意：复审 2 轮，减法复审没做')
        self.ok(draft(two, 减法复审='06-10 12:40 | ✅ | 删了一处'))
        self.ok(draft(减法复审='➖ | ➖ | 没做'))

    def test_only_own_reminders_are_dropped(self):
        mine = '> 脚本提醒的看改动已补，见附录。\n\n> 脚本提醒（要补）：这句是引用，也要留着\n'
        done = self.ok(draft(小验收='➖ | ❌ | 没跑'), '要补：小验收没做') + '\n' + mine
        out, problems, facts, _ = run(done.replace('| ❌ | 没跑', '| ➖ | 用户说不验'))
        self.assertEqual((problems, facts), ([], []))
        self.assertNotIn('小验收没做', out)
        self.assertTrue(out.endswith('-->\n\n' + mine))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'done.md'
            path.write_text(done, encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()) as added:
                self.assertEqual(brief.main(['form', '--add', '红 → 蓝', str(path)], NOW), 0)
        self.assertNotIn('小验收没做', added.getvalue())
        self.assertTrue(added.getvalue().endswith('\n\n' + mine))

    def test_trim_sent_but_unfinished(self):
        out = self.ok(draft('流程：完整　复审：3 轮　返工：2 轮', 减法复审='➖ | ❌ | 派了，没跑成'), '要补：减法复审没做', '要补：复审 3 轮，减法复审没做')
        self.assertNotIn('没派', out)

    def test_honest_gaps_pass_first_time(self):
        """如实写漏了的，一次就出成品。"""
        three = '流程：完整　复审：3 轮　返工：2 轮'
        self.ok(draft(three, 减法复审='➖ | ❌ | 漏了，第 2 轮就该派'), '要补：减法复审没做', '要补：复审 3 轮，减法复审没做')
        self.ok(draft(看改动='06-10 11:20 | ✅ | 最后那次改动忘了看'), '要补：看改动完成于 06-10 11:20，早于最后一次改代码 06-10 12:00')
        self.ok(draft(复审='06-10 | ✅ | 一轮，只记得是今天'), '留意：复审没写到分钟，核不了是否覆盖最终版本')
        self.ok(draft(小验收='➖ | ❌ | 漏了，没跑'), '要补：小验收没做')
        self.ok(draft(调研='➖ | ➖ | 没做', 机械检查='➖ | ✅ | 跑过，忘了记时间', 复审='➖ | ❌ | 没派'),
                '要补：复审没做', '要补：首行写复审 1 轮，各张表的复审都没填 ✅ 或 ⚠️', '留意：机械检查没写到分钟，核不了是否覆盖最终版本')

    def test_all_format_problems_at_once(self):
        self.bad(draft('流程：标准　返工：0 轮', 调研=None, 小验收='➖ | 没跑 | 没跑', 复审='昨晚 | ✅ | 一轮'), count=4)


class Changes(Case):
    TITLE = '\n### 06-10 11:30 改需求：蓝色 → 绿色\n\n'

    def two(self, first, title=TITLE, flow=FLOW, **change):
        return draft(flow, '06-10 10:00（旧的一句）', **first) + title + '最后一次改代码：<MM-DD HH:MM>\n\n' + table(**change)

    def test_only_last_table_counts(self):
        out = self.ok(self.two({'看改动': '昨天 | ❌ | ', '减法复审': None}))
        self.assertIn('最后一次改代码：06-10 10:00（旧的一句）', out)
        self.assertIn('最后一次改代码：06-10 12:00\n', out)
        self.assertIn('\n\n### 06-10 11:30 改需求：蓝色 → 绿色\n\n', out)
        self.bad(self.two({'看改动': '昨天 | 过 | 看了'}), '第 1 张表「看改动」行')
        self.bad(self.two({'看改动': '✅ | 看了'}), '第 1 张表「看改动」行', '有 3 列')

    def test_across_tables(self):
        two = '流程：完整　复审：2 轮　返工：1 轮'
        self.ok(self.two({'减法复审': '06-10 09:00 | ✅ | 删了一处'}, flow=two.replace('2 轮', '3 轮'), 减法复审='➖ | ➖ | 上一张做过'))
        # 改需求引出的那一轮不计：两张表各一轮不用派，再多一轮就要
        self.ok(self.two({}, flow=two, 减法复审='➖ | ➖ | 没到轮次'))
        self.ok(self.two({}, flow=two.replace('2 轮', '3 轮')), '留意：复审 3 轮（其中改需求引出的 1 轮不算），减法复审没做')
        self.ok(self.two({}, flow=two.replace('2 轮', '4 轮')), '要补：复审 4 轮（其中改需求引出的 1 轮不算），减法复审没做')
        self.ok(self.two({}, 复审='➖ | ➖ | 只改了颜色，用户说不用再审'))
        self.ok(self.two({}, flow='流程：完整　复审：0 轮　返工：0 轮', 复审='➖ | ➖ | 用户说不审'), '要补：首行写复审 0 轮，表里的复审填了 ✅')

    def test_change_before_first_review(self):
        # 改需求时还没复审过：后面的两轮都算，不扣
        two = '流程：完整　复审：2 轮　返工：1 轮'
        first = {'复审': '➖ | ➖ | 还没走到就改了需求'}
        self.ok(self.two(first, flow=two), '留意：复审 2 轮，减法复审没做')

    def test_title(self):
        self.bad(self.two({}, title='\n说明一句\n\n'), '改需求：原来 → 改成')
        self.bad(draft() + self.TITLE, '标题下面没有')
        out = self.ok(self.two({}, title='\n上一张表的附注\n' + self.TITLE))
        self.assertIn('上一张表的附注\n\n### 06-10', out)


class CodeLine(Case):
    def test_script_wins_over_draft(self):
        out, problems, facts, notes = run(draft(code='06-10 09:00（记错了）'))
        self.assertIn('最后一次改代码：06-10 12:00\n', out)
        self.assertIn('06-10 09:00（记错了）', notes[0])
        self.assertIn('06-10 12:00（之后只改了描述）\n', self.ok(draft(code='06-10 12:00（之后只改了描述）')))
        self.assertIn('06-10 12:00（之后：补测试）\n', self.ok(draft(), suffix='（之后：补测试）'))
        self.assertIn('最后一次改代码：06-10 12:00\n', self.ok(draft().replace('最后一次改代码：06-10 12:00\n', '')))


class Cli(unittest.TestCase):
    """真的建一个仓库，走完整命令行。提交时间固定在 2026-06-10（UTC）。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo, self.clock = tmp.name, 0
        self.git('init', '-q', '-b', 'main')
        self.base = self.commit('起点')
        self.git('branch', 'other')
        self.git('checkout', '-q', '-b', 'work')

    def git(self, *args):
        when = '2026-06-10T%02d:00:30 +0000' % self.clock
        env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        for who in ('AUTHOR', 'COMMITTER'):
            env.update({'GIT_%s_NAME' % who: 't', 'GIT_%s_EMAIL' % who: 't@example.invalid'})
        return subprocess.run(['git', '-C', self.repo] + list(args), env=env, check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE).stdout.decode().strip()

    def commit(self, subject):
        self.clock += 1
        self.git('commit', '-q', '--allow-empty', '-m', subject)
        return self.git('rev-parse', 'HEAD')

    def merge(self, branch):
        self.clock += 1
        self.git('merge', '-q', '--no-ff', '-m', '合并 ' + branch, branch)
        return self.git('rev-parse', 'HEAD')

    def run_cli(self, *args, now=datetime(2026, 6, 12, 18, 0)):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = brief.main(list(args), now)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def file(self, text):
        path = Path(self.repo) / 'draft.md'
        path.write_text(text, encoding='utf-8')
        return str(path)

    def at(self, sha):
        return datetime.fromtimestamp(int(self.git('log', '-1', '--format=%ct', sha))).strftime('%m-%d %H:%M')

    def span(self, *more):
        return ('--repo', self.repo, '--base', self.base) + more

    def test_picks_last_own_commit(self):
        mine = self.commit('改功能')
        self.git('checkout', '-q', 'other')
        self.commit('别人的改动')
        self.git('checkout', '-q', 'work')
        merged = self.merge('other')
        code, out, err = self.run_cli('form', *self.span())
        self.assertEqual(code, 0)
        self.assertIn('最后一次改代码：%s\n' % self.at(mine), out)
        self.assertEqual([x.split(' | ')[0][2:] for x in out.splitlines() if x.startswith('| ')][1:], brief.ROWS)
        self.assertIn(merged[:9], err)
        code, out, err = self.run_cli('form', *self.span('--code-commit', merged))
        self.assertIn('最后一次改代码：%s\n' % self.at(merged), out)

    def test_commit_without_subject(self):
        self.clock += 1
        self.git('commit', '-q', '--allow-empty', '--allow-empty-message', '-m', '')
        code, out, err = self.run_cli('form', *self.span())
        self.assertEqual(code, 0, err)
        self.assertIn('最后一次改代码：%s\n' % self.at('HEAD'), out)

    def test_odd_line_break_in_subject(self):
        self.commit('前半\u2028后半')
        code, out, err = self.run_cli('form', *self.span())
        self.assertEqual(code, 0, err)
        self.assertIn('最后一次改代码：%s\n' % self.at('HEAD'), out)

    def test_code_commit(self):
        mine = self.commit('改功能')
        later = self.commit('只改说明')
        code, out, err = self.run_cli('form', *self.span('--code-commit', mine))
        self.assertEqual((code, out), (2, ''))
        self.assertIn(later[:9], err)
        code, out, err = self.run_cli('form', *self.span('--code-commit', mine, '--after', '之后只改了说明'))
        self.assertIn('最后一次改代码：%s（之后：只改了说明）\n' % self.at(mine), out)
        self.assertIn(later[:9], err)
        self.assertEqual(self.run_cli('form', *self.span('--code-commit', self.base, '--after', 'x'))[0], 2)

    def test_usage_errors(self):
        path = self.file(draft())
        self.commit('改功能')
        for args in (('check', path), ('check', path, '--repo', self.repo), ('check', path, '--repo', self.repo, '--base', '没有这个'),
                     ('check', path, '--repo', self.repo, '--base', 'HEAD'), ('check', path, *self.span('--after', 'x')),
                     ('check', path, *self.span('--code-time', '06-10 12:00')), ('check', path, '--code-time', '06-10'),
                     ('check', path, '--code-time', '06-13 12:00'), ('check', path + '.no', '--code-time', '06-10 12:00'),
                     ('form',), ('form', '--add', 'a → b'), ('form', '--add', 'a → b', self.file('空的')), ()):
            code, out, err = self.run_cli(*args)
            self.assertEqual((code, out), (2, ''), args)
            self.assertTrue(err, args)

    def test_check(self):
        path = self.file('正文\n\n' + draft())
        code, out, err = self.run_cli('check', path, '--code-time', '06-10 12:00')
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith('## Foreman 简报'))
        self.assertEqual(self.run_cli('check', self.file(out), '--code-time', '06-10 12:00')[:2], (0, out))
        code, out, err = self.run_cli('check', path, '--code-time', '06-10 15:00')
        self.assertEqual((code, out.count('> 脚本提醒（要补）：'), err.count('早于最后一次改代码')), (0, 3, 3))
        self.assertIn('→ 补做后再跑一遍', err)
        self.assertNotIn('留意', err)
        code, out, err = self.run_cli('check', self.file(draft(小验收='➖ | ❌ | 没跑')), '--code-time', '06-10 12:00')
        self.assertEqual((code, '> 脚本提醒（要补）：小验收没做\n' in out), (0, True))
        self.assertIn('有 ❌，先别报可合', err)
        code, out, err = self.run_cli('check', self.file(draft(调研=None)), '--code-time', '06-10 12:00')
        self.assertEqual((code, out), (1, ''))
        self.assertIn('没做就填 ❌ 或写漏了', err)

    def test_add(self):
        done = self.run_cli('check', self.file(draft(灰度观察='➖ | ➖ | 没有灰度') + '\n署名'), '--code-time', '06-10 12:00')[1]
        code, out, err = self.run_cli('form', '--add', '蓝色 → 绿色', self.file(done))
        self.assertEqual(code, 0)
        kept = done[:done.index('\n<!--')]
        self.assertTrue(out.startswith(kept))
        added = out[len(kept):]
        self.assertTrue(added.startswith('\n### 06-12 18:00 改需求：蓝色 → 绿色\n\n最后一次改代码：<MM-DD HH:MM>\n'))
        self.assertIn('| 灰度观察 |', added)
        self.assertNotIn('| 额外审查 |', added)
        self.assertTrue(added.endswith('\n\n署名\n'))
        code, _, err = self.run_cli('check', self.file(out), '--code-time', '06-12 18:00')
        self.assertEqual((code, err.count('还没填')), (1, 9))

    def test_real_process(self):
        script = str(Path(brief.__file__).resolve())
        env = {k: v for k, v in os.environ.items() if not k.startswith('LC_') and k != 'LANG'}
        p = subprocess.run([sys.executable, script, 'check', '-', '--code-time', '01-01 00:00'], input='没有简报'.encode(),
                           env=dict(env, LC_ALL='C'), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((p.returncode, p.stdout), (1, b''))
        self.assertIn('没有「## Foreman 简报」', p.stderr.decode('utf-8'))


if __name__ == '__main__':
    unittest.main()
