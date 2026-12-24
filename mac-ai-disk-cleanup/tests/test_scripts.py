"""python3 -m unittest discover -s tests   (macOS, needs git; works only in its own temp folder)"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE / 'scripts'), str(HERE / 'references')]
import daily_cleanup  # noqa: E402
import disk_usage  # noqa: E402
import worktree_check as wc  # noqa: E402

OLD = time.time() - 30 * 86400


class NoUsage(wc.Usage):
    def __init__(self, open_paths=(), agent_cwds=(), roots=()):
        self.open_paths, self.agent_cwds = list(open_paths), set(agent_cwds)
        self.commands, self.jobs, self.links = [], '', self.dependency_links(roots)


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(os.path.realpath(t.name))


class DiskUsage(Base):
    def test_clones_and_hard_links_are_counted_once(self):
        a, b = self.tmp / 'a', self.tmp / 'b'
        a.mkdir(), b.mkdir()
        (a / 'f').write_bytes(os.urandom(2 ** 22))
        subprocess.run(['cp', '-c', a / 'f', b / 'f'], check=True)
        (a / 'h').write_bytes(os.urandom(2 ** 20))
        os.link(a / 'h', b / 'h')
        os.sync()
        rows = disk_usage.measure([str(a), str(b)])
        self.assertLess(disk_usage.combine(rows[:1])['freed'], 2 ** 18)  # the other copy still holds the blocks
        both = disk_usage.combine(rows)
        self.assertAlmostEqual(both['freed'], 2 ** 22 + 2 ** 20, delta=2 ** 18)
        self.assertGreater(both['apparent'], 2 ** 23)


class Worktrees(Base):
    def git(self, cwd, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
        for k in ('AUTHOR', 'COMMITTER'):
            env.update({'GIT_%s_NAME' % k: 't', 'GIT_%s_EMAIL' % k: 't@example.com', 'GIT_%s_DATE' % k: '%d +0000' % OLD})
        subprocess.run(['git', '-C', str(cwd)] + list(args), check=True, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'code'
        self.repo, self.wt = self.root / 'repo', self.root / 'wt'
        self.repo.mkdir(parents=True)
        self.git(self.tmp, 'init', '--bare', '-b', 'main', 'origin.git')
        self.git(self.repo, 'init', '-b', 'main')
        (self.repo / '.gitignore').write_text('node_modules\n.env\ngen/\n')
        (self.repo / 'code.txt').write_text('x')
        self.git(self.repo, 'add', '.')
        self.git(self.repo, 'commit', '-m', 'one')
        self.git(self.repo, 'remote', 'add', 'origin', str(self.tmp / 'origin.git'))
        self.git(self.repo, 'push', 'origin', 'main')
        self.git(self.repo, 'worktree', 'add', '-b', 'feat', str(self.wt))
        deps = self.wt / 'node_modules'
        deps.mkdir()
        (deps / 'x').write_text('x')
        self.age(deps)
        # a new worktree's git folder was born just now, and only setattrlist could change that
        real_stat = os.stat
        self.born = OLD

        def stat(path, *a, **k):
            st = real_stat(path, *a, **k)
            if '/.git/worktrees/' in str(path):
                return type('S', (), dict(st_mtime=OLD, st_birthtime=self.born))
            return st
        wc.os.stat = stat
        self.addCleanup(setattr, wc.os, 'stat', real_stat)

    def age(self, path):
        for d, dirs, names in os.walk(path, topdown=False):
            for n in names + dirs:
                os.utime(os.path.join(d, n), (OLD, OLD), follow_symlinks=False)
        os.utime(path, (OLD, OLD))

    def row(self, usage=None, **k):
        rows = wc.check([self.root], usage=usage or NoUsage(roots=[self.root]), **k)
        self.assertEqual([r['path'] for r in rows], [str(self.wt)])  # never the main checkout
        return rows[0]['verdict'], [r.split(':')[0] for r in rows[0]['reasons']]

    def test_idle_merged_clean_goes(self):
        self.assertEqual(self.row(), ('remove', []))

    def test_unpushed_work_keeps_the_code_but_not_the_dependencies(self):
        self.git(self.wt, 'commit', '--allow-empty', '-m', 'two')
        self.assertEqual(self.row(), ('deps-only', ['unpushed', 'unmerged']))

    def test_ignored_local_file_is_protected(self):
        (self.wt / '.env').write_text('x')
        self.assertEqual(self.row(), ('deps-only', ['ignored_files']))

    def test_generated_folder_needs_the_option(self):
        (self.wt / 'gen').mkdir()
        (self.wt / 'gen/x').write_text('x')
        self.assertEqual(self.row(), ('deps-only', ['ignored_files']))
        self.assertEqual(self.row(regenerable=['^gen/']), ('remove', []))

    def test_fresh_edit_keeps_everything(self):
        (self.wt / 'code.txt').write_text('edited')
        self.assertEqual(self.row(), ('keep', ['uncommitted', 'recent_edit']))

    def test_new_worktree_is_recent(self):
        self.born = time.time()
        self.assertEqual(self.row(), ('keep', ['recent_git']))

    def test_expired_reflog_is_not_an_error(self):
        (self.repo / '.git/worktrees/wt/logs/HEAD').write_text('')
        self.assertEqual(self.row(), ('remove', []))

    def test_open_file_and_agent_folder_keep_it(self):
        self.assertEqual(self.row(NoUsage([str(self.wt / 'code.txt')])), ('keep', ['in_use']))
        self.assertEqual(self.row(NoUsage(agent_cwds=[str(self.wt)])), ('keep', ['agent_active']))

    def test_borrowed_dependencies_stay(self):
        (self.root / 'other').mkdir()
        (self.root / 'other/node_modules').symlink_to(self.wt / 'node_modules')
        self.assertEqual(self.row(), ('keep', ['dependencies_borrowed']))

    def job(self, moved, **k):
        def trash(p):
            moved.append(str(p))
            os.rename(str(p), str(self.tmp / ('trashed%d' % len(moved))))
        return daily_cleanup.Cleanup(dict(worktree_roots=[str(self.root)], stale_children={str(self.tmp / 'stale'): 14},
                                          log_dir=str(self.tmp / 'logs'), low_space_gib=0),
                                     trash=trash, usage=lambda: NoUsage(roots=[self.root]), **k)

    def test_daily_job(self):
        for n in ('old', 'new', 'repo'):
            (self.tmp / 'stale' / n).mkdir(parents=True)
            (self.tmp / 'stale' / n / 'f').write_text('x')
        (self.tmp / 'stale/repo/.git').mkdir()
        self.age(self.tmp / 'stale/old'), self.age(self.tmp / 'stale/repo')
        moved = []
        self.assertEqual(self.job(moved).execute(), 0)
        self.assertEqual(moved, [])  # dry run is the default
        self.assertEqual(self.job(moved, dry_run=False).execute(), 0)
        self.assertEqual(moved, [str(self.wt), str(self.tmp / 'stale/old')])

    def test_daily_job_moves_only_dependencies_of_unfinished_work(self):
        self.git(self.wt, 'commit', '--allow-empty', '-m', 'two')
        moved = []
        self.job(moved, dry_run=False).execute()
        self.assertEqual(moved, [str(self.wt / 'node_modules')])

    def test_daily_job_moves_nothing_when_usage_is_unknown(self):
        moved = []
        job = self.job(moved, dry_run=False)

        def broken():
            raise wc.CheckFailed('lsof')
        job.new_usage = broken
        daily_cleanup.notify, saved = lambda m: None, daily_cleanup.notify
        self.addCleanup(setattr, daily_cleanup, 'notify', saved)
        self.assertEqual(job.execute(), 1)
        self.assertEqual(moved, [])


class LiveUsage(Base):
    def test_sees_an_open_file_and_recent_agent_lines_only(self):
        log = self.tmp / '.claude/projects/p/s.jsonl'
        log.parent.mkdir(parents=True)
        now = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime())
        log.write_text('{"cwd":"/x/old","timestamp":"2020-01-01T00:00:00.000Z"}\n{"cwd":"/x/new","timestamp":"%s"}\n' % now)
        held = self.tmp / 'held'
        held.mkdir()
        p = subprocess.Popen(['sleep', '60'], cwd=str(held))
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        u = wc.Usage([self.tmp], home=self.tmp)
        self.assertTrue(u.busy(str(held)))
        self.assertEqual(u.agent_cwds, {'/x/new'})


if __name__ == '__main__':
    unittest.main()
