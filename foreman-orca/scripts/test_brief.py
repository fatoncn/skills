#!/usr/bin/env python3
"""brief.py 的测试：内容全是编的，git 仓库现建现删。"""
import contextlib
import io
import os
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


class Case(unittest.TestCase):
    def ok(self, text, **kw):
        out, problems, notes = run(text, **kw)
        self.assertEqual(problems, [])
        again = run(out, **kw)
        self.assertEqual((again[0], again[1]), (out, []), '成品再跑一遍结果要一样')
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
        self.bad(draft('流程：完整　返工：0 轮'), '没有写「复审：N 轮」')
        self.bad(draft('流程：标准　复审：1 轮　返工：0 轮'), '流程写的是「标准」')
        self.bad(draft('流程：极简　复审：1 轮　返工：0 轮'), '没写依据')
        self.bad(draft('流程：极简（依据：…）　复审：1 轮　返工：0 轮'), '没写依据')
        self.bad(draft('流程：完整（依据：碰了权限）　复审：1 轮　返工：0 轮'), '「完整」后面')
        self.bad(draft('流程：完整　复审：1 轮　返工：改了 2 轮'), '没按格式写')
        self.bad(draft('随便一句'), '没有「流程：」')

    def test_rows(self):
        self.bad(draft(调研=None, 减法复审=None), '缺「调研」', '缺「减法复审」', count=2)
        self.bad(draft() + '| 复审 | 06-10 13:00 | ✅ | 又一轮 |\n', '不止一次')
        self.bad(draft(看改动='06-10 12:30 | ✅ | 改了 a | b 两处'), '有 5 列', '\\|')
        self.ok(draft(看改动='06-10 12:30 | ✅ | 改了 `a \\| b` 两处'))
        self.bad(draft(看改动='06-10 12:30 | 通过 | 看过'), '只填一个符号')
        self.bad(draft().replace('| 完成时间 |', '| 时间 |'), '表头')

    def test_row_order(self):
        extra = '| 灰度观察 | ➖ | ➖ | 无 |\n'
        review = '| 额外审查 | 06-10 14:00 | ✅ | 一轮，没有要改的 |\n'
        head, _, rest = draft().partition('| 调研')
        out = self.ok(head + extra + '| 调研' + rest + review)
        names = [x.split(' | ')[0][2:] for x in out.splitlines() if x.startswith('| ')][1:]
        self.assertEqual(names, brief.ROWS + ['灰度观察'])
        self.bad(head + extra + '| 调研' + rest.replace('不属于四种情况', '同上'), '不敢代排')

    def test_own_rows_only_checked_for_format(self):
        self.ok(draft(灰度观察='➖ | ➖ | 不需要'))
        self.bad(draft(灰度观察='昨晚 | ✅ | 看过'), '「灰度观察」行', '没写成')
        self.bad(draft(灰度观察='➖ | ❌ | 还没看'), '还是 ❌')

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
        self.assertEqual(len(run(old + draft() + tail)[2]), 2)


class Rules(Case):
    def test_todo(self):
        self.bad(draft(小验收='➖ | ❌ | 还没跑'), '还是 ❌', '原话')

    def test_time_must_cover_final_version(self):
        for name in brief.TIMED:
            self.bad(draft(**{name: '06-10 11:59 | ✅ | 做了'}), name, '早于最后一次改代码')
            self.ok(draft(**{name: '06-10 11:59 | ⚠️ | 之后只同步了主干，按同步不算那条不重做'}))
            self.bad(draft(**{name: '06-10 | ✅ | 做了'}), '到分钟')
            self.bad(draft(**{name: '➖ | ✅ | 做了'}), '到分钟')
            self.ok(draft(**{name: '06-10 12:00 | ✅ | 同一分钟'}))
        self.ok(draft(调研='06-01 | ✅ | 看过', 减法复审='06-10 11:00 | ✅ | 删了一处'))

    def test_future_and_nonsense_time(self):
        self.bad(draft(看改动='06-10 18:01 | ✅ | 看过'), '在将来')
        self.bad(draft(看改动='06-11 09:00 | ⚠️ | 只看了一半'), '在将来')
        self.bad(draft(看改动='06-31 09:00 | ✅ | 看过'), '没写成')
        self.bad(draft(看改动='06-10 13:0x | ✅ | 看过'), '没写成')
        self.bad(draft(实现='06-10 下午 | ✅ | 甲模型'), '可以只写日期')

    def test_new_year(self):
        rows = {k: '➖ | ➖ | 用户说这次免了' for k in GOOD}
        kw = dict(code=datetime(2026, 12, 31, 23, 0), now=datetime(2027, 1, 2, 9, 0))
        self.ok(draft(FLOW, **dict(rows, 复审='12-31 23:30 | ✅ | 一轮')), **kw)
        self.ok(draft(FLOW, **dict(rows, 复审='01-01 00:10 | ✅ | 一轮')), **kw)
        self.bad(draft(FLOW, **dict(rows, 复审='12-31 22:30 | ✅ | 一轮')), '早于', **kw)
        self.bad(draft(FLOW, **dict(rows, 复审='01-03 08:00 | ✅ | 一轮')), '在将来', **kw)
        kw['code'] = datetime(2027, 1, 1, 8, 0)
        self.bad(draft(FLOW, **dict(rows, 复审='12-31 23:30 | ✅ | 一轮')), '早于', **kw)

    def test_reasons(self):
        for note in ('没做', '不需要。', '无', 'N/A', '➖', '没做，不需要'):
            self.bad(draft(小验收='➖ | ➖ | ' + note), '不是理由')
        self.bad(draft(小验收='➖ | ➖ | '), '交代是空的')
        self.bad(draft(看改动='06-10 12:30 | ✅ | '), '交代是空的')
        for note in ('只改文档', '没有页面', '没做：只改了一个数字', '同上', '用户原话「不用验」'):
            self.ok(draft(小验收='➖ | ➖ | ' + note))

    def test_review_rounds(self):
        self.bad(draft('流程：完整　复审：0 轮　返工：0 轮'), '复审 0 轮', '✅')
        self.ok(draft('流程：完整　复审：0 轮　返工：0 轮', 复审='➖ | ➖ | 只改错字，按规则可以不派'))
        self.bad(draft(复审='➖ | ➖ | 只改错字'), '却都没做过')
        self.ok(draft(复审='06-10 11:00 | ⚠️ | 两行增量没再派，走极简自己看的'))
        # 轮数只认首行，不从交代里猜
        self.ok(draft(复审='06-10 13:00 | ✅ | 一轮；另连跑 500 轮没有出错'))

    def test_trim(self):
        two = '流程：完整　复审：2 轮　返工：1 轮'
        for note in ('没做', '两轮收敛', '没到第三轮', '第 2 轮就通过了', '没到轮次', '共 2 轮复审未达第 3 轮触发条件', '没派：第二轮没有新意见',
                     '复审第 2 轮即收敛，未达第 3 轮触发条件，按规则免做。', '仅返工 1 轮，未达第 3 轮减法复审触发线'):
            self.bad(draft(two, 减法复审='➖ | ➖ | ' + note), '没说为什么不会做重')
            self.bad(draft(two, 减法复审='➖ | ⚠️ | ' + note), '没说为什么不会做重')
        for note in ('这张本身就是删代码', '两轮收敛，生产代码只加了八行', '第二轮是改需求引出的，不计轮次', '没派：没有新增状态', '用户说不用派'):
            self.ok(draft(two, 减法复审='➖ | ➖ | ' + note))
        self.ok(draft(two, 减法复审='06-10 12:40 | ✅ | 删了一处'))
        self.ok(draft(减法复审='➖ | ➖ | 没到轮次'))
        self.bad(draft(two, 减法复审='➖ | ➖ | '), '交代是空的')

    def test_all_problems_at_once(self):
        self.bad(draft('流程：标准　返工：0 轮', 调研=None, 小验收='➖ | ❌ | 没跑', 复审='06-10 11:00 | ✅ | 一轮'), count=5)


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
        self.ok(self.two({'减法复审': '06-10 09:00 | ✅ | 删了一处'}, flow=two, 减法复审='➖ | ➖ | 没到轮次'))
        # 改需求引出的那一轮不计：两张表各一轮不用派，再多一轮就要
        self.ok(self.two({}, flow=two, 减法复审='➖ | ➖ | 没到轮次'))
        self.bad(self.two({}, flow=two.replace('2 轮', '3 轮'), 减法复审='➖ | ➖ | 没到轮次'), '没说为什么不会做重')
        self.ok(self.two({}, 复审='➖ | ➖ | 只改了颜色，用户说不用再审'))
        self.bad(self.two({}, flow='流程：完整　复审：0 轮　返工：0 轮', 复审='➖ | ➖ | 用户说不审'), '第 1 张表「复审」行')

    def test_title(self):
        self.bad(self.two({}, title='\n说明一句\n\n'), '改需求：原来 → 改成')
        self.bad(draft() + self.TITLE, '标题下面没有')
        out = self.ok(self.two({}, title='\n上一张表的附注\n' + self.TITLE))
        self.assertIn('上一张表的附注\n\n### 06-10', out)


class CodeLine(Case):
    def test_script_wins_over_draft(self):
        out, problems, notes = run(draft(code='06-10 09:00（记错了）'))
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
        self.assertEqual((code, out), (1, ''))
        self.assertIn('不通过，3 处', err)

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
