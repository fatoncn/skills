"""python3 -m unittest discover -s tests   (macOS, needs git; works only in its own temp folder)"""
import contextlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import time
import unittest
import sys
sys.dont_write_bytecode = True
from unittest.mock import patch

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE / 'scripts'), str(HERE / 'references')]
import daily_cleanup as m  # noqa: E402
import worktree_check as wc  # noqa: E402

CONFIG = dict(worktree_roots=['~/code'], data_dir='~/code/data', docker=True, low_space_gib=80,
              task_skip=['worktrees', 'cleanup-logs'], garbage_extra=[r'^app/src/generated/?$'],
              generated_extra=[r'app/src/generated/'], empty_ignored_dirs=['app-data'])


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.now = time.time() + 5 * 86400
        self.notices, self.trashes = [], []
        self.log = (self.home / 'log.jsonl').open('a+')
        self.addCleanup(self.log.close)
        self.c = m.Cleaner(home=self.home, now=self.now, config=CONFIG, log=self.log,
                           trash=self.trashes.append, notify=self.notices.append,
                           free_bytes=lambda: 500 * 2**30)
        for name in ('.claude/projects', '.codex/sessions', '.foreman/projects', 'code/data'):
            (self.home / name).mkdir(parents=True)

    def git(self, p, *args):
        return m.command(['/usr/bin/git', '-C', p] + list(args)).strip()

    def repo(self):
        origin = self.home / 'origin.git'
        m.command(['/usr/bin/git', 'init', '--bare', origin])
        repo = self.home / 'code/repo'
        m.command(['/usr/bin/git', 'clone', origin, repo])
        self.git(repo, 'config', 'user.name', 'Test')
        self.git(repo, 'config', 'user.email', 'test@example.invalid')
        self.git(repo, 'checkout', '-b', 'main')
        (repo / 'file').write_text('base')
        (repo / '.gitignore').write_text('.env.local\nnode_modules/\napp-data/\n')
        self.git(repo, 'add', '.')
        self.git(repo, 'commit', '-m', 'base')
        # Seed the local cached remote ref without fetch/push, even in fixtures.
        self.git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
        work = self.home / 'code/data/work'
        self.git(repo, 'worktree', 'add', '-b', 'ticket', work, 'main')
        item = self.c.worktrees(repo)[0]
        self.c.activity()
        return repo, work, item

    def test_merged_idle_worktree_candidate(self):
        repo, p, item = self.repo()
        self.assertIsNone(self.c.reason('worktree', item))

    def test_main_checkout_with_separate_git_dir_never_candidate(self):
        repo = self.home / 'code/separate-main'
        m.command(['/usr/bin/git', 'init', '--separate-git-dir', self.home / 'metadata', repo])
        self.assertTrue((repo / '.git').is_file())
        self.assertEqual(self.c.worktrees(repo), [])

    def test_new_worktree_equal_main_skipped(self):
        repo, p, item = self.repo()
        self.c.now = time.time()
        self.assertEqual(self.c.reason('worktree', item), 'recent_git_activity')

    def test_unpushed_commit_skipped(self):
        repo, p, item = self.repo()
        (p / 'file').write_text('new')
        self.git(p, 'commit', '-am', 'unpublished')
        item['HEAD'] = self.git(p, 'rev-parse', 'HEAD')
        self.assertEqual(self.c.reason('worktree', item), 'unpushed_commits')

    def test_tracked_change_skipped(self):
        repo, p, item = self.repo()
        (p / 'file').write_text('dirty')
        self.assertEqual(self.c.reason('worktree', item), 'tracked_changes')

    def test_ignored_env_local_skipped(self):
        repo, p, item = self.repo()
        (p / '.env.local').touch()
        self.assertEqual(self.c.reason('worktree', item), 'ignored_files:.env.local')

    def test_recent_foreman_ticket_skipped(self):
        repo, p, item = self.repo()
        meta = self.home / '.foreman/projects/test/issues/group/ticket/meta.json'
        meta.parent.mkdir(parents=True)
        meta.write_text(json.dumps({'prs': {'one': {'worktree': str(p)}}}))
        os.utime(meta, (self.now, self.now))
        self.c.activity()
        self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')

    def test_recent_session_cwd_skipped(self):
        repo, p, item = self.repo()
        f = self.home / '.codex/sessions/session.jsonl'
        f.write_text(json.dumps({'timestamp': self.now, 'payload': {'cwd': str(p / 'child')}}) + '\n')
        os.utime(f, (self.now, self.now))
        self.c.activity()
        self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')

    def test_session_without_timestamp_uses_mtime(self):
        repo, p, item = self.repo()
        f = self.home / '.claude/projects/session.jsonl'
        f.write_text(json.dumps({'cwd': str(p)}) + '\n')
        os.utime(f, (self.now, self.now))
        self.c.activity()
        self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')

    def test_nested_repository_skipped(self):
        repo, p, item = self.repo()
        nested = p / 'node_modules/nested'
        nested.mkdir(parents=True)
        m.command(['/usr/bin/git', 'init', nested])
        self.assertEqual(self.c.reason('worktree', item), 'nested_repository')

    def test_ignored_app_data_requires_no_regular_files(self):
        repo, p, item = self.repo()
        d = p / 'app-data/empty'
        d.mkdir(parents=True)
        self.assertIsNone(self.c.reason('worktree', item))
        (d / 'important').touch()
        self.assertEqual(self.c.reason('worktree', item), 'ignored_files:app-data/')

    def test_git_nonzero_fail_closed(self):
        repo, p, item = self.repo()
        self.c.run = lambda args: (_ for _ in ()).throw(m.CheckFailed('git_failed'))
        self.assertIsNotNone(self.c.reason('worktree', item))

    def test_prune_matching_sets_prunes(self):
        repo, p, item = self.repo()
        calls = []
        def run(args):
            calls.append(args)
            return 'Removing worktrees/work: gitdir file points to non-existent location' if '--dry-run' in args else ''
        self.c.run = run
        self.c.prune(repo, item['common'], {str(p)})
        self.assertEqual(calls[-1][-2:], ['worktree', 'prune'])

    def test_prune_real_local_registry_after_injected_trash(self):
        repo, p, item = self.repo()
        p.rename(self.home / 'trashed-worktree-fixture')
        # Default git prune respects its own expiry; make metadata old enough.
        gd = item['common'] / 'worktrees' / 'work'
        for entry in gd.rglob('*'):
            os.utime(entry, (self.now - 400 * 86400, self.now - 400 * 86400))
        self.c.prune(repo, item['common'], {str(p)})
        self.assertEqual(self.c.events[-1]['status'], 'succeeded')
        self.assertNotIn(str(p), self.git(repo, 'worktree', 'list', '--porcelain'))
        self.assertTrue(self.git(repo, 'rev-parse', '--verify', 'refs/heads/ticket'))

    def test_prune_mismatching_sets_does_not_prune(self):
        repo, p, item = self.repo()
        calls = []
        self.c.run = lambda args: calls.append(args) or ''
        self.c.prune(repo, item['common'], {str(p)})
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.c.events[-1]['level'], 'warning')

    def pytest_dir(self, pid):
        p = self.home / 'pytest-123'
        p.mkdir()
        (p / '.lock').write_text(str(pid))
        return {'path': p}

    def test_dead_pytest_pid_candidate(self):
        self.assertIsNone(self.c.reason('pytest_tmpdir', self.pytest_dir(999999)))

    def test_live_pytest_pid_skipped(self):
        self.c.pids = {123}
        self.assertEqual(self.c.reason('pytest_tmpdir', self.pytest_dir(123)), 'live_pid')

    def basetemp(self):
        p = self.home / 'code/data/task/tickets-123/ticket/full-tmp'
        p.mkdir(parents=True)
        (p / 'app_p30').mkdir()
        (p / 'app_p3current').symlink_to('app_p30')
        os.utime(p, (self.now - 90000, self.now - 90000))
        return {'path': p}

    def test_old_valid_basetemp_candidate_digit_split(self):
        self.assertIsNone(self.c.reason('basetemp', self.basetemp()))

    def test_task_name_containing_pytest_does_not_hide_nested_basetemp(self):
        item = self.basetemp()
        task = self.home / 'code/data/task'
        renamed = task.with_name('pytest-investigation')
        task.rename(renamed)
        target = renamed / item['path'].relative_to(task)
        self.c.run = lambda args: str(self.home / 'temp') if args[0] == '/usr/bin/getconf' else m.command(args)
        self.c.scan()
        self.assertIn(target, [i['path'] for c, i in self.c.candidates if c == 'basetemp'])

    def test_invalid_zero_pytest_pid_skipped(self):
        self.assertEqual(self.c.reason('pytest_tmpdir', self.pytest_dir(0)), 'invalid_lock')

    def test_unknown_basetemp_child_skipped(self):
        item = self.basetemp()
        (item['path'] / 'important.txt').touch()
        os.utime(item['path'], (self.now - 90000, self.now - 90000))
        self.assertEqual(self.c.reason('basetemp', item), 'unknown_child:important.txt')

    def test_recent_basetemp_skipped(self):
        item = self.basetemp()
        os.utime(item['path'], (self.now, self.now))
        self.assertEqual(self.c.reason('basetemp', item), 'recent_mtime')

    def test_basetemp_command_absolute_or_relative_skipped(self):
        item = self.basetemp()
        for cmd in ['pytest --basetemp=' + str(item['path']), 'pytest --basetemp ./full-tmp']:
            self.c.commands = [cmd]
            self.assertEqual(self.c.reason('basetemp', item), 'basetemp_command_reference')

    def test_basetemp_names_positive_negative(self):
        for n in ('full-tmp', 'tmp', 'pytest-full', 'pytest-temp', 'r1-unit-tmp', 'sync-main-pytest-repeat', 'BASEtemp'):
            self.assertIsNotNone(m.NAME.search(n), n)
        for n in ('template', 'attempt'):
            self.assertIsNone(m.NAME.search(n), n)

    def test_basetemp_node_only_dash_tmp(self):
        item = self.basetemp()
        (item['path'] / 'prefix-abc123-analytics').mkdir()
        os.utime(item['path'], (self.now - 90000, self.now - 90000))
        self.assertIsNone(self.c.reason('basetemp', item))
        new = item['path'].with_name('tmp')
        item['path'].rename(new)
        self.assertIn('unknown_child', self.c.reason('basetemp', {'path': new}))

    def derived(self):
        p = self.home / 'Library/Developer/Xcode/DerivedData/App-abcdefgh'
        p.mkdir(parents=True)
        (p / 'info.plist').touch()
        for x in (p, p / 'info.plist'):
            os.utime(x, (self.now - 15 * 86400, self.now - 15 * 86400))
        return {'path': p}

    def test_old_derived_data_candidate(self):
        self.assertIsNone(self.c.reason('derived_data', self.derived()))

    def test_recent_derived_data_skipped(self):
        item = self.derived()
        os.utime(item['path'] / 'info.plist', (self.now, self.now))
        self.assertEqual(self.c.reason('derived_data', item), 'recent_mtime')

    def aged(self, p, days, name='sub/deep/file'):
        """Folder p holding one nested file, everything in it last modified that many days ago"""
        (p / name).parent.mkdir(parents=True)
        (p / name).touch()
        for x in [p] + list(p.rglob('*')):
            os.utime(x, (self.now - days * 86400,) * 2)
        return {'path': p}

    def opened(self, p):
        self.c.refs = [(123, 'helper', '7r', str(p / 'sub/deep/file'))]

    def module_cache(self, days=15):
        return self.aged(self.home / 'Library/Developer/Xcode/DerivedData/ModuleCache.noindex', days)

    def test_idle_module_cache_found_by_scan(self):
        item = self.module_cache()
        self.c.scan()
        self.assertIn(('derived_data', item), self.c.candidates)

    def test_module_cache_skipped_while_anything_builds(self):
        item = self.module_cache()
        for command in ('/Applications/Xcode.app/Contents/MacOS/Xcode', '/Applications/Xcode beta.app/Contents/MacOS/Xcode -x',
                        'xcodebuild -scheme App', '/usr/bin/xcodebuild build', '/toolchain/usr/bin/swift-frontend -c a.swift',
                        '/toolchain/usr/bin/swift-build', '/toolchain/usr/bin/swift-test --parallel',
                        '/x/SourceKitService.xpc/Contents/MacOS/SourceKitService', 'clang -c a.c',
                        '/toolchain/usr/bin/clang -x c -', '/usr/bin/clang++ -c a.cc'):
            with self.subTest(command=command):
                self.c.commands = [command]
                self.assertEqual(self.c.reason('derived_data', item), 'xcode_or_swift_running')
        # Tools shipped inside Xcode.app run all day without building anything
        self.c.commands = ['/Applications/Xcode.app/Contents/Developer/usr/bin/git status', '/usr/bin/clang-format a.c']
        self.assertIsNone(self.c.reason('derived_data', item))

    def test_module_cache_open_file_skipped(self):
        item = self.module_cache()
        self.opened(item['path'])
        self.assertEqual(self.c.reason('derived_data', item), 'process_reference')

    def test_module_cache_recent_file_at_any_depth_skipped(self):
        item = self.module_cache(13)
        self.assertEqual(self.c.reason('derived_data', item), 'recent_mtime')
        for x in [item['path']] + list(item['path'].rglob('*')):
            os.utime(x, (self.now - 15 * 86400,) * 2)
        self.assertIsNone(self.c.reason('derived_data', item))
        os.utime(item['path'] / 'sub/deep/file', (self.now, self.now))
        self.assertEqual(self.c.reason('derived_data', item), 'recent_mtime')

    def test_module_cache_unreadable_folder_or_symlink_skipped(self):
        item = self.module_cache()
        deep = item['path'] / 'sub/deep'
        deep.chmod(0)
        self.addCleanup(lambda: deep.exists() and deep.chmod(0o700))
        self.assertEqual(self.c.reason('derived_data', item), 'directory_unreadable')
        deep.chmod(0o700)
        moved = item['path'].rename(self.home / 'elsewhere')
        item['path'].symlink_to(moved)
        self.assertEqual(self.c.reason('derived_data', item), 'missing_or_symlink')

    def test_module_cache_behind_symlinked_parent_skipped(self):
        item = self.module_cache()
        parent = item['path'].parent
        def relink():
            parent.rename(self.home / 'elsewhere')
            parent.symlink_to(self.home / 'elsewhere')
        # Swapped between the scan and the check before the move
        run = self.c.run
        self.c.run = self.positive
        self.c.scan = lambda: (self.c.inspect('derived_data', item), relink())
        self.c.execute()
        self.assertEqual(self.c.counts['derived_data']['candidate'], 1)
        self.assertEqual(self.c.reasons['derived_data'], {'missing_or_symlink': 1})
        self.assertFalse(self.trashes)
        # Already a symlink when the scan starts
        del self.c.scan
        self.c.run, self.c.candidates = run, []
        self.c.scan()
        self.assertEqual(self.c.candidates, [])
        self.assertEqual(self.c.reasons['derived_data'], {'missing_or_symlink': 2})

    def test_symlink_loops_do_not_stop_the_scan(self):
        good = self.sparkle()
        loops = [self.home / 'Library/Developer/Xcode/DerivedData/ModuleCache.noindex',
                 self.home / 'Library/Application Support/LarkShell/update/update.noindex',
                 self.home / 'Library/Caches/com.example.loop/org.sparkle-project.Sparkle/Installation']
        for p in loops:
            p.parent.mkdir(parents=True)
            p.symlink_to(p)
        self.c.scan()
        self.assertEqual(self.c.candidates, [('app_updater', good)])
        self.assertEqual(self.c.reasons['derived_data'], {'missing_or_symlink': 1})
        self.assertEqual(self.c.reasons['app_updater'], {'missing_or_symlink': 2})
        # A path that cannot be resolved, which Python 3.9 reports as RuntimeError
        with patch.object(Path, 'resolve', side_effect=RuntimeError('Symlink loop')):
            self.assertEqual(self.c.reason('app_updater', good), 'missing_or_symlink')

    def sparkle(self, days=8, app='com.example.app'):
        return self.aged(self.home / 'Library/Caches' / app / 'org.sparkle-project.Sparkle/Installation', days)

    def lark(self, days=8, name='update.noindex'):
        return self.aged(self.home / 'Library/Application Support/LarkShell/update' / name, days)

    def test_idle_app_updates_found_by_scan(self):
        items = [self.sparkle(), self.lark(), self.lark(name='update_downloading')]
        (self.home / 'Library/Caches/plain-file').touch()
        self.c.scan()
        self.assertEqual([i for c, i in self.c.candidates if c == 'app_updater'], items)
        self.assertFalse([e for e in self.c.events if e['component'] == 'app_updater' and e['level'] != 'info'])

    def test_app_updates_recent_open_empty_or_symlinked_skipped(self):
        for make in (self.sparkle, self.lark):
            with self.subTest(make=make.__name__):
                item = make(6)
                p = item['path']
                self.assertEqual(self.c.reason('app_updater', item), 'recent_mtime')
                self.c.cfg['app_updater_idle_days'] = 5
                self.assertIsNone(self.c.reason('app_updater', item))
                self.opened(p)
                self.assertEqual(self.c.reason('app_updater', item), 'process_reference')
                self.c.refs = []
                self.c.cfg['app_updater_idle_days'] = 7
                moved = p.rename(self.home / (make.__name__ + '-moved'))
                p.symlink_to(moved)
                self.assertEqual(self.c.reason('app_updater', item), 'missing_or_symlink')
                p.unlink()
                p.mkdir()
                self.assertEqual(self.c.reason('app_updater', item), 'empty_directory')

    def test_watchman_counts_as_in_use_for_the_new_rules(self):
        for c, item in (('derived_data', self.module_cache()), ('app_updater', self.sparkle()), ('app_updater', self.lark())):
            with self.subTest(path=item['path']):
                self.assertIsNone(self.c.reason(c, item))
                self.c.refs = [(123, 'watchman', '7r', str(item['path'] / 'sub'))]
                self.assertEqual(self.c.reason(c, item), 'process_reference')
                self.assertFalse(self.c.busy(item['path']))  # still ignored for worktrees
                self.c.refs = []

    def test_sparkle_helper_blocks_only_its_own_app(self):
        item, other = self.sparkle(), self.sparkle(app='com.example.other')
        suffixed = self.sparkle(app='com.example.app.sparkle')
        host = self.home / 'My App.app'
        (host / 'Contents').mkdir(parents=True)
        (host / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.example.app'}))
        framework = str(host) + '/Contents/Frameworks/Sparkle.framework/Versions/B/'
        launcher = str(self.home / 'Library/Caches/com.example.app/org.sparkle-project.Sparkle/Launcher/x')
        for command in (framework + 'Autoupdate com.example.app /home someone',
                        framework + 'Updater.app/Contents/MacOS/Updater %s 0' % host,
                        launcher + '/Updater.app/Contents/MacOS/Updater /Applications/Gone.app 0'):
            with self.subTest(command=command):
                self.c.commands = [command]
                self.assertEqual(self.c.reason('app_updater', item), 'updater_running')
                self.assertEqual(self.c.reason('app_updater', suffixed), 'updater_running')
                self.assertIsNone(self.c.reason('app_updater', other))
        self.c.commands = ['/Applications/Gone.app/Contents/Frameworks/Sparkle.framework/Versions/B/Autoupdate']
        self.assertEqual(self.c.reason('app_updater', other), 'updater_unidentified')

    def test_lark_update_task_or_running_updater_skipped(self):
        items = [self.lark(), self.lark(name='update_downloading')]
        update = items[0]['path'].parent
        for item in items:
            self.c.commands = [str(update / 'darwin-updater') + ' --install']
            self.assertEqual(self.c.reason('app_updater', item), 'process_reference')
            self.c.commands = []
            (update / 'update.task').touch()
            self.assertEqual(self.c.reason('app_updater', item), 'update_pending')
            (update / 'update.task').unlink()
            self.assertIsNone(self.c.reason('app_updater', item))

    def test_app_updater_can_be_turned_off(self):
        self.sparkle()
        self.c.cfg['app_updater'] = False
        self.c.scan()
        self.assertFalse(self.c.candidates)
        self.assertEqual(self.c.reasons['app_updater'], {'disabled': 1})

    def test_app_updater_config_defaults_and_validation(self):
        cfg = m.make_config({}, self.home)
        self.assertEqual((cfg['app_updater'], cfg['app_updater_idle_days']), (True, 7))
        for bad in ({'app_updater': 1}, {'app_updater_idle_days': 0}, {'app_updater_idle_days': True}):
            with self.subTest(bad=bad), self.assertRaises(m.ConfigError):
                m.make_config(bad, self.home)

    def test_new_rules_check_again_before_trash(self):
        cases = (('derived_data', self.module_cache(), '/usr/bin/clang -c a.c', 'xcode_or_swift_running'),
                 ('app_updater', self.sparkle(), '/A.app/Contents/Frameworks/Sparkle.framework/Autoupdate com.example.app',
                  'updater_running'))
        self.c.scan = lambda: [self.c.inspect(c, item) for c, item, command, reason in cases]
        calls = [0]
        def run(args):
            raw = self.positive(args)
            if args[0] == '/bin/ps':
                calls[0] += 1
                if calls[0] > 1:
                    raw += ''.join('99999%d %s\n' % (i, case[2]) for i, case in enumerate(cases))
            return raw
        self.c.run = run
        self.c.execute()
        self.assertFalse(self.trashes)
        for c, item, command, reason in cases:
            self.assertEqual(self.c.counts[c]['candidate'], 1)
            summary = [e for e in self.c.events if (e['component'], e['operation'], e['status']) == (c, 'run', 'succeeded')]
            self.assertEqual(summary[0]['skip_reasons'], {reason: 1})

    def test_idle_app_update_goes_to_trash(self):
        item = self.sparkle()
        self.c.run = self.positive
        self.c.scan = lambda: self.c.inspect('app_updater', item)
        self.c.trash = lambda p: p.rename(self.home / 'trashed-fixture')
        self.c.execute()
        self.assertFalse(item['path'].exists())
        self.assertEqual(self.c.counts['app_updater']['trashed'], 1)

    def positive(self, args):
        if args[0] == '/usr/sbin/lsof':
            return 'p%d\ncPython\nf3\nn%s\n' % (os.getpid(), self.log.name)
        if args[0] == '/bin/ps':
            return '%d python\n' % os.getpid()
        if args[0] == '/usr/bin/du':
            return '12\tpath\n'
        raise AssertionError(args)

    def setup_execute(self):
        item = self.derived()
        self.c.run = self.positive
        self.c.scan = lambda: self.c.inspect('derived_data', item)
        return item

    def test_multiple_worktrees_refresh_activity_once_before_trash(self):
        repo, first, item = self.repo()
        second = first.with_name('second-work')
        self.git(repo, 'worktree', 'add', '-b', 'second-ticket', second, 'main')
        items = self.c.worktrees(repo)
        self.c.run = lambda args: self.positive(args) if args[0] != '/usr/bin/git' else m.command(args)
        self.c.scan = lambda: [self.c.inspect('worktree', item) for item in items]
        self.c.trash = lambda p: p.rename(p.with_name(p.name + '-trashed'))
        with patch.object(self.c, 'activity', wraps=self.c.activity) as activity, \
             patch.object(self.c, 'snapshot', wraps=self.c.snapshot) as snapshot, \
             patch.object(self.c, 'reason', wraps=self.c.reason) as reason, \
             patch.object(self.c, 'prune'):
            self.c.execute()
        self.assertEqual(len(items), 2)
        activity.assert_called_once_with()
        self.assertEqual(snapshot.call_count, 3)
        self.assertEqual(reason.call_count, 4)
        self.assertEqual(self.c.counts['worktree']['trashed'], 2)
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())

    def test_activity_refresh_failure_abandons_all_worktrees_only(self):
        repo, first, item = self.repo()
        second = first.with_name('second-work')
        self.git(repo, 'worktree', 'add', '-b', 'second-ticket', second, 'main')
        items = self.c.worktrees(repo)
        other = self.derived()
        self.c.run = lambda args: self.positive(args) if args[0] != '/usr/bin/git' else m.command(args)
        def scan():
            for item in items:
                self.c.inspect('worktree', item)
            self.c.inspect('derived_data', other)
        self.c.scan = scan
        self.c.trash = lambda p: p.rename(p.with_name(p.name + '-trashed'))
        with patch.object(self.c, 'activity', side_effect=m.CheckFailed('unreadable_session')) as activity, \
             patch.object(self.c, 'prune') as prune:
            self.c.execute()
        activity.assert_called_once_with()
        prune.assert_not_called()
        self.assertEqual(self.c.counts['worktree']['candidate'], 0)
        self.assertEqual(self.c.counts['worktree']['skipped'], 3)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(self.c.counts['derived_data']['trashed'], 1)
        self.assertFalse(any(c == 'worktree' for c, item in self.c.candidates))

    def test_pytest_pid_started_after_discovery_skipped_before_trash(self):
        item = self.pytest_dir(43678)
        calls = [0]
        def run(args):
            raw = self.positive(args)
            if args[0] == '/bin/ps':
                calls[0] += 1
                if calls[0] > 1:
                    raw += '43678 pytest-new-process\n'
            return raw
        self.c.run = run
        self.c.scan = lambda: self.c.inspect('pytest_tmpdir', item)
        self.c.execute()
        self.assertEqual(calls[0], 2)
        self.assertFalse(self.trashes)
        self.assertTrue(any(e.get('reason') == 'live_pid' for e in self.c.events))

    def test_empty_du_output_skips_item_without_unexpected_exception(self):
        self.setup_execute()
        def run(args):
            return '' if args[0] == '/usr/bin/du' else self.positive(args)
        self.c.run = run
        self.c.execute()
        self.assertFalse(self.trashes)
        self.assertTrue(any(e['operation']=='recheck' and e['status']=='skipped' for e in self.c.events))

    def test_malformed_foreman_schema_fails_closed(self):
        meta = self.home / '.foreman/projects/test/issues/group/ticket/meta.json'
        meta.parent.mkdir(parents=True)
        meta.write_text('{"prs": [1]}')
        os.utime(meta, (self.now, self.now))
        with self.assertRaises(m.CheckFailed):
            self.c.activity()


    def test_dry_run_no_trash_no_prune(self):
        self.setup_execute()
        with patch.object(self.c, 'prune', side_effect=AssertionError):
            self.c.execute(True)
        self.assertFalse(self.trashes)
        self.assertEqual(self.c.counts['derived_data']['candidate'], 1)

    def test_lsof_and_ps_nonzero_no_candidates(self):
        for executable in ('/usr/sbin/lsof', '/bin/ps'):
            with self.subTest(executable=executable):
                self.c.candidates = []
                def run(args):
                    if args[0] == executable:
                        raise m.CheckFailed('nonzero')
                    return self.positive(args)
                self.c.run = run
                self.c.execute()
                self.assertFalse(self.c.candidates)
                self.assertFalse(self.trashes)

    def test_positive_control_failure_moves_nothing(self):
        self.c.run = lambda args: ''
        self.c.execute()
        self.assertFalse(self.trashes)
        self.assertTrue(self.notices)
        self.assertEqual(self.c.events[-1]['level'], 'error')

    def test_all_trash_failures_error_and_notification(self):
        self.setup_execute()
        def fail(p):
            raise m.CheckFailed('trash_failed')
        self.c.trash = fail
        self.c.execute()
        self.assertTrue(any(e.get('reason') == 'no_candidates_moved' for e in self.c.events))
        self.assertTrue(self.notices)

    def test_successful_injected_trash_and_summary(self):
        item = self.setup_execute()
        self.c.trash = lambda p: p.rename(self.home / 'trashed-fixture')
        self.c.execute()
        self.assertFalse(item['path'].exists())
        self.assertEqual(self.c.counts['derived_data']['trashed'], 1)
        self.assertTrue(any('清空废纸篓后才释放' in n for n in self.notices))


    def test_process_recheck_blocks_new_open_file(self):
        item = self.setup_execute()
        calls = [0]
        def run(args):
            raw = self.positive(args)
            if args[0] == '/usr/sbin/lsof':
                calls[0] += 1
                if calls[0] > 1:
                    raw += 'p123\ncadb\nf4\nn%s/file\n' % item['path']
            return raw
        self.c.run = run
        self.c.execute()
        self.assertFalse(self.trashes)


    def recent_session_file(self, text):
        f = self.home / '.codex/sessions/round2.jsonl'
        f.write_text(text)
        os.utime(f, (self.now, self.now))
        return f

    def test_round2_partial_json_preserves_all_cwds_as_active(self):
        paths = [self.home / 'one', self.home / 'two']
        self.recent_session_file('{"cwd":' + json.dumps(str(paths[0])) + ',"nested":{"cwd":' + json.dumps(str(paths[1])) + ',')
        self.c.activity()
        self.assertEqual(set(self.c.sessions), set(paths))

    def test_round2_unknown_timestamp_is_active(self):
        p = self.home / 'active'
        self.recent_session_file('\n'.join(json.dumps({'timestamp':stamp,'cwd':str(p)}) for stamp in ('not-a-supported-date', '1999-01-01T00:00:00Z'))+'\n')
        self.c.activity()
        self.assertIn(p, self.c.sessions)

    def test_round2_old_session_file_not_opened_even_with_new_timestamp(self):
        f = self.recent_session_file(json.dumps({'timestamp':self.now,'cwd':str(self.home/'old')})+'\n')
        os.utime(f,(self.now-49*3600,self.now-49*3600))
        original = Path.open
        def guarded(path, *args, **kwargs):
            if path == f:
                raise AssertionError('old jsonl must not be opened')
            return original(path,*args,**kwargs)
        with patch.object(Path,'open',guarded):
            self.c.activity()
        self.assertFalse(self.c.sessions)

    def test_round2_invalid_foreman_meta_with_visible_paths_only_marks_ticket_active(self):
        p = self.home / 'registered'
        meta=self.home/'.foreman/projects/test/issues/group/ticket/meta.json'
        meta.parent.mkdir(parents=True)
        meta.write_text('{"prs":{"ticket":{"worktree":'+json.dumps(str(p))+',')
        self.c.activity()
        self.assertIn(p,self.c.foreman)
        self.assertTrue(any(e.get('reason')=='invalid_meta_paths_active' for e in self.c.events))

    def test_round2_discovery_unreadable_subtree_warns_and_continues(self):
        root=self.home/'code'
        good=root/'good'
        (good/'.git').mkdir(parents=True)
        real_walk=os.walk
        def walk(path,**kwargs):
            if Path(path)==root:
                kwargs['onerror'](PermissionError(13,'denied',str(root/'blocked')))
            return real_walk(path,**kwargs)
        with patch.object(m.os,'walk',walk):
            self.assertIn(good,self.c.discover_repos())
        event=next(e for e in self.c.events if e['operation']=='discover')
        self.assertEqual(event['level'],'warning')
        self.assertEqual(event['path'],str(root/'blocked'))
        with patch.object(m.os,'walk',side_effect=lambda path,**kw: kw['onerror'](PermissionError(13,'denied',str(path)))):
            with self.assertRaises(m.CheckFailed):
                self.c.walk(root)

    def test_round2_basetemp_discovery_unreadable_subtree_keeps_other_candidates(self):
        item=self.basetemp()
        root=self.home/'code/data'
        real_walk=os.walk
        def walk(path,**kwargs):
            if Path(path)==root:
                kwargs['onerror'](PermissionError(13,'denied',str(root/'blocked')))
            return real_walk(path,**kwargs)
        self.c.snapshot=lambda:None
        self.c.run=lambda args: str(self.home/'temp') if args[0]=='/usr/bin/getconf' else m.command(args)
        with patch.object(m.os,'walk',walk):
            self.c.scan()
        self.assertIn(item['path'],[i['path'] for c,i in self.c.candidates if c=='basetemp'])
        self.assertTrue(any(e['component']=='basetemp' and e['level']=='warning' for e in self.c.events))

    def test_round2_only_exact_origin_trunk_refs_count_as_merged(self):
        repo,p,item=self.repo()
        self.git(repo,'update-ref','refs/remotes/origin/feat/x/main','HEAD')
        self.git(repo,'update-ref','-d','refs/remotes/origin/main')
        self.assertEqual(self.c.reason('worktree',item),'not_merged')

    def test_round2_recheck_skip_without_trash_attempt_does_not_notify_error(self):
        item=self.setup_execute()
        original=self.c.scan
        def scan():
            original()
            os.utime(item['path']/'info.plist',(self.now,self.now))
        self.c.scan=scan
        self.c.execute()
        self.assertFalse(self.trashes)
        self.assertFalse(self.notices)
        self.assertFalse(any(e['level']=='error' for e in self.c.events))

    def test_round2_pytest_prefix_limit_excludes_numeric_suffix(self):
        item=self.basetemp()
        prefix='test_'+'a'*25
        (item['path']/(prefix+'0')).mkdir()
        os.utime(item['path'],(self.now-90000,self.now-90000))
        self.assertIsNone(self.c.reason('basetemp',item))
        (item['path']/(prefix+'b0')).mkdir()
        os.utime(item['path'],(self.now-90000,self.now-90000))
        self.assertIn('unknown_child',self.c.reason('basetemp',item))

    def test_round2_generated_root_expo_platform_and_claude_allowed(self):
        repo,p,item=self.repo()
        (item['common']/'info/exclude').write_text('expo-env.d.ts\nios/\nandroid/\n.claude/\ndata/\n')
        (p/'expo-env.d.ts').touch()
        for n in ('ios','android','.claude'):
            (p/n).mkdir()
            (p/n/'generated').touch()
        self.assertIsNone(self.c.reason('worktree',item))
        (p/'data/creator-review-tmp').mkdir(parents=True)
        (p/'data/creator-review-tmp/retained').touch()
        self.assertTrue(self.c.reason('worktree',item).startswith('ignored_files:data/'))
        for n in ('expo-env.d.ts','mobile/expo-env.d.ts','ios/','android/','mobile/ios/','mobile/android/','.claude/'):
            self.assertIsNotNone(m.GENERATED.fullmatch(n),n)
        self.assertIsNone(m.GENERATED.fullmatch('some-project/data/'))

    def test_round2_repository_failure_logs_reason_and_uv_cache_is_excluded(self):
        root=self.home/'code'
        good=root/'good'
        (good/'.git').mkdir(parents=True)
        for cache in ('uv-cache','.uv-cache'):
            (root/cache/'sdists-v9/fake/.git').mkdir(parents=True)
        self.assertEqual(self.c.discover_repos(),[good])
        self.c.activity=lambda:None
        self.c.discover_repos=lambda:[good]
        def run(args):
            if args[0]=='/usr/bin/getconf': return str(self.home/'temp')
            raise m.CheckFailed('command_failed:/usr/bin/git:rev-parse')
        self.c.run=run
        self.c.scan()
        event=next(e for e in self.c.events if e.get('reason')=='repository_check_failed')
        self.assertEqual(event['detail'],'command_failed:/usr/bin/git:rev-parse')

    def test_round2_git_failure_message_identifies_subcommand(self):
        import subprocess
        result=subprocess.CompletedProcess([],128,'','')
        with patch.object(m.subprocess,'run',return_value=result):
            with self.assertRaisesRegex(m.CheckFailed,'command_failed:/usr/bin/git:rev-parse'):
                m.command(['/usr/bin/git','-C',self.home,'rev-parse','HEAD'])

    # Round 3: generated files, build caches, stale prune, low-space alert.

    def test_round3_generated_dirs_claude_and_empty_dirs_do_not_block(self):
        repo, p, item = self.repo()
        # As in the real repos, app/ and .husky/ hold tracked files, so git lists the generated subdirs.
        for f in ('app/src/index.ts', 'app/scripts/run.sh', '.husky/pre-commit'):
            (p / f).parent.mkdir(parents=True, exist_ok=True)
            (p / f).write_text('tracked')
        self.git(p, 'add', '.')
        self.git(p, 'commit', '-m', 'tracked app files')
        self.git(repo, 'update-ref', 'refs/remotes/origin/main', self.git(p, 'rev-parse', 'HEAD'))
        item['HEAD'] = self.git(p, 'rev-parse', 'HEAD')
        for f in ('app/src/generated/client.js', '.husky/_/h', 'app/.claude/settings.json', 'app/scripts/.claude/x'):
            (p / f).parent.mkdir(parents=True, exist_ok=True)
            (p / f).touch()
        (p / 'dashboards/some-dashboard/data').mkdir(parents=True)
        self.assertIsNone(self.c.reason('worktree', item))
        for n in ('.claude/.cc-writes/', 'app/scripts/.claude/.cc-writes/', 'apps/chrome-extension/.wxt/',
                  'apps/web/.content-collections/', 'workers/external/.test-dist/'):
            self.assertIsNotNone(m.GENERATED.fullmatch(n), n)
        for n in ('app/.data/', 'data/creator-review-tmp/', '.env.local'):
            self.assertIsNone(m.GENERATED.fullmatch(n), n)
        (p / 'notes.md').touch()
        self.assertEqual(self.c.reason('worktree', item), 'untracked_files')

    def test_round3_old_lines_in_recently_touched_session_do_not_mark_active(self):
        import datetime
        repo, p, item = self.repo()
        iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
        f = self.home / '.claude/projects/long-session.jsonl'
        f.write_text(json.dumps({'timestamp': iso(self.now - 20 * 86400), 'cwd': str(p)}) + '\n'
                     + json.dumps({'timestamp': iso(self.now - 60), 'cwd': str(self.home)}) + '\n')
        os.utime(f, (self.now, self.now))
        self.c.activity()
        self.assertIsNone(self.c.reason('worktree', item))
        with f.open('a') as fh:
            fh.write(json.dumps({'timestamp': iso(self.now - 3600), 'cwd': str(p / 'app')}) + '\n')
        os.utime(f, (self.now, self.now))
        self.c.activity()
        self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')
        # A recent top-level timestamp after an older nested one still counts as recent.
        g = self.home / '.claude/projects/nested.jsonl'
        q = p.with_name('second-work')
        self.git(repo, 'worktree', 'add', '-b', 'second-ticket', q, 'main')
        g.write_text('{"message":{"timestamp":"%s"},"cwd":"%s","timestamp":"%s"}\n' % (iso(self.now - 20 * 86400), q, iso(self.now - 60)))
        os.utime(g, (self.now, self.now))
        self.c.activity()
        self.assertTrue(any(m.inside(s, q) for s in self.c.sessions))
        self.assertIsNone(m.Cleaner.line_time('yesterday'))
        self.assertAlmostEqual(m.Cleaner.line_time('2026-12-17T10:00:00+08:00'), m.Cleaner.line_time('2026-12-17T02:00:00Z'))

    def test_round3_reflog_rewrite_mtime_ignored_last_entry_time_used(self):
        repo, p, item = self.repo()
        logs = item['common'] / 'worktrees/work/logs/HEAD'
        os.utime(logs, (self.now, self.now))  # gc / reflog expire rewrote the file today
        self.assertIsNone(self.c.reason('worktree', item))
        with logs.open('a') as fh:
            fh.write('%s %s Test <t@e> %d +0000\tcheckout: moving\n' % ('0' * 40, '1' * 40, int(self.now - 3600)))
        self.assertEqual(self.c.reason('worktree', item), 'recent_git_activity')
        logs.write_text('garbage\n')
        self.assertEqual(self.c.reason('worktree', item), 'recent_git_activity')

    def cache_fixture(self, rel='app/.next', ignore=True):
        repo, p, item = self.repo()
        (p / 'file').write_text('dirty')  # keeps the worktree itself from being a candidate
        if ignore:
            (item['common'] / 'info/exclude').write_text(rel + '/\n')
        cache = p / rel
        (cache / 'cache').mkdir(parents=True)
        (cache / 'BUILD_ID').write_text('x')
        self.c.now = time.time() + 10 * 86400
        self.c.activity()
        self.c.dep_usage()
        return p, item, dict(path=cache, worktree=p)

    def test_round3_idle_build_cache_candidate_in_kept_worktree(self):
        p, item, cache = self.cache_fixture()
        self.assertEqual(self.c.reason('worktree', item), 'tracked_changes')
        self.assertIsNone(self.c.reason('build_cache', cache))
        self.c.inspect_build_caches(item)
        self.assertIn(('build_cache', cache), [(c, dict(path=i['path'], worktree=i['worktree'])) for c, i in self.c.candidates])

    def test_round3_recent_build_cache_skipped(self):
        p, item, cache = self.cache_fixture()
        os.utime(cache['path'] / 'cache', (self.c.now, self.c.now))
        self.assertEqual(self.c.reason('build_cache', cache), 'recent_mtime')

    def test_round3_build_cache_recent_worktree_activity_skipped(self):
        p, item, cache = self.cache_fixture()
        self.c.now = time.time() + 3 * 86400
        self.assertEqual(self.c.reason('build_cache', cache), 'recent_git_activity')

    def test_round3_untracked_build_dir_not_ignored_skipped(self):
        p, item, cache = self.cache_fixture('ios/build', ignore=False)
        self.assertEqual(self.c.reason('build_cache', cache), 'not_ignored')

    def test_round3_build_cache_busy_worktree_skipped(self):
        p, item, cache = self.cache_fixture()
        self.c.refs = [(123, 'node', 'cwd', str(p / 'app'))]
        self.assertEqual(self.c.reason('build_cache', cache), 'process_reference')

    def deps_fixture(self):
        repo, p, item = self.repo()
        (p / 'file').write_text('dirty')
        (item['common'] / 'info/exclude').write_text('node_modules\nPods\n')
        for rel in ('node_modules/a', 'packages/x/node_modules/b', 'mobile/ios/Pods/c'):
            (p / rel).mkdir(parents=True)
        self.c.now = time.time() + 10 * 86400
        self.c.activity()
        self.c.dep_usage()
        return p, item

    def dep_candidates(self, item):
        self.c.candidates = []
        self.c.inspect_build_caches(item)
        return sorted(str(i['path'].relative_to(item['path'])) for c, i in self.c.candidates)

    def test_round5_idle_dependencies_are_candidates_at_any_depth(self):
        p, item = self.deps_fixture()
        self.assertEqual(self.dep_candidates(item), ['mobile/ios/Pods', 'node_modules', 'packages/x/node_modules'])

    def test_round5_one_recent_dependency_keeps_all(self):
        p, item = self.deps_fixture()
        os.utime(p / 'packages/x/node_modules/b', (self.c.now, self.c.now))
        self.assertEqual(self.dep_candidates(item), [])
        self.assertEqual(self.c.reasons['build_cache']['recent_mtime'], 3)

    def test_round5_recent_uncommitted_edit_keeps_dependencies(self):
        p, item = self.deps_fixture()
        os.utime(p / 'file', (self.c.now, self.c.now))
        self.assertEqual(self.dep_candidates(item), [])
        self.assertEqual(self.c.reasons['build_cache']['recent_file_change'], 3)

    def test_round5_watchman_cookie_is_not_an_edit(self):
        p, item = self.deps_fixture()
        (p / '.watchman-cookie-host-1-2').write_text('')
        os.utime(p / '.watchman-cookie-host-1-2', (self.c.now, self.c.now))
        self.assertEqual(len(self.dep_candidates(item)), 3)

    def test_round5_borrowed_dependencies_kept(self):
        p, item = self.deps_fixture()
        other = self.c.home / 'code/other'
        other.mkdir(parents=True)
        (other / 'node_modules').symlink_to(p / 'node_modules')
        self.c.dep_usage()
        self.assertEqual(self.dep_candidates(item), [])
        self.assertEqual(self.c.reasons['build_cache']['dependencies_borrowed'], 3)

    def test_round5_worktree_whose_dependencies_are_borrowed_is_kept(self):
        repo, p, item = self.repo()
        self.assertIsNone(self.c.reason('worktree', item))
        (p / 'node_modules').mkdir()
        other = self.c.home / 'code/other'
        other.mkdir(parents=True)
        (other / 'node_modules').symlink_to(p / 'node_modules')
        self.c.dep_usage()
        self.assertEqual(self.c.reason('worktree', item), 'dependencies_borrowed')

    def test_round5_unknown_links_fail_closed(self):
        p, item = self.deps_fixture()
        self.c.dep_links = None
        self.assertEqual(self.dep_candidates(item), [])

    def test_round5_launch_agent_worktree_kept(self):
        import plistlib
        p, item = self.deps_fixture()
        agents = self.c.home / 'Library/LaunchAgents'
        agents.mkdir(parents=True, exist_ok=True)
        (agents / 'x.plist').write_bytes(plistlib.dumps(dict(WorkingDirectory=str(p)), fmt=plistlib.FMT_BINARY))
        self.c.dep_usage()
        self.assertEqual(self.dep_candidates(item), [])
        self.assertEqual(self.c.reasons['build_cache']['launch_agent_reference'], 3)

    def test_round5_tracked_or_unignored_dependencies_kept(self):
        p, item = self.deps_fixture()
        (p / 'node_modules/a/f').write_text('x')
        self.c.git(p, 'add', '-f', 'node_modules/a/f')
        self.assertEqual(self.dep_candidates(item), [])
        self.c.git(p, 'rm', '--cached', '-q', 'node_modules/a/f')
        (item['common'] / 'info/exclude').write_text('')
        self.assertNotIn('mobile/ios/Pods', self.dep_candidates(item))
        self.assertEqual(self.c.reasons['build_cache']['not_ignored'], 2)  # git also calls a folder holding a tracked file not ignored

    def test_round5_real_run_trashes_only_dependencies(self):
        import shutil
        p, item = self.deps_fixture()
        moved = []
        self.c.trash = lambda q: (moved.append(str(q.relative_to(p))), shutil.rmtree(q))
        with patch.object(self.c, 'scan', lambda: self.c.inspect_build_caches(item)), patch.object(self.c, 'docker_cleanup'), patch.object(self.c, 'snapshot'):
            self.c.execute(True)
            self.assertEqual(moved, [])
            self.c.candidates = []
            self.c.execute()
        self.assertEqual(sorted(moved), ['mobile/ios/Pods', 'node_modules', 'packages/x/node_modules'])
        self.assertEqual((p / 'file').read_text(), 'dirty')

    def test_round3_prune_includes_stale_entries_whose_dirs_are_gone(self):
        import shutil
        repo, p, item = self.repo()
        stale = p.with_name('stale-work')
        self.git(repo, 'worktree', 'add', '-b', 'stale', stale, 'main')
        shutil.rmtree(stale)
        p.rename(self.home / 'trashed-worktree-fixture')
        for entry in (item['common'] / 'worktrees').rglob('*'):
            os.utime(entry, (self.now - 400 * 86400, self.now - 400 * 86400))
        self.c.prune(repo, item['common'], {str(p)})
        event = self.c.events[-1]
        self.assertEqual(event['status'], 'succeeded')
        self.assertEqual(event['stale'], [str(stale)])
        listing = self.git(repo, 'worktree', 'list', '--porcelain')
        self.assertNotIn(str(p), listing)
        self.assertNotIn(str(stale), listing)

    def test_round3_prune_stale_entry_on_external_volume_still_blocks(self):
        repo, p, item = self.repo()
        ext = item['common'] / 'worktrees/ext'
        ext.mkdir()
        (ext / 'gitdir').write_text('/Volumes/external-disk/wt/.git\n')
        calls = []
        def run(args):
            calls.append(args)
            if '--dry-run' in args:
                return ('Removing worktrees/work: gitdir file points to non-existent location\n'
                        'Removing worktrees/ext: gitdir file points to non-existent location')
            return ''
        self.c.run = run
        self.c.prune(repo, item['common'], {str(p)})
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.c.events[-1]['level'], 'warning')

    def space_fixture(self, free_gib, sizes):
        for n in ('worktrees', 'task-a'):
            (self.home / 'code/data' / n).mkdir(parents=True, exist_ok=True)
        temp = self.home / 'tmp-root'
        temp.mkdir(exist_ok=True)
        self.c.state_dir = self.home
        self.c.free_bytes = lambda: free_gib * 2**30
        self.c.measure = lambda p: sizes.get(Path(p).name, 0)
        self.c.run = lambda args: str(temp) if args[0] == '/usr/bin/getconf' else ''

    def test_round3_space_report_silent_above_threshold(self):
        self.space_fixture(120, {'worktrees': 400 * 1048576})
        self.c.space_report()
        self.assertFalse(self.notices)

    def test_round3_space_report_lists_biggest_and_growth(self):
        self.space_fixture(50, {'worktrees': 400 * 1048576, 'task-a': 10 * 1048576, 'tmp-root': 20 * 1048576})
        self.c.space_report()
        self.assertIn('磁盘只剩 50 GiB', self.notices[-1])
        self.assertIn('worktrees 400 GiB', self.notices[-1])
        self.assertIn('临时目录 20 GiB', self.notices[-1])
        self.assertTrue((self.home / 'space-snapshot.json').exists())
        self.space_fixture(40, {'worktrees': 450 * 1048576, 'task-a': 10 * 1048576, 'tmp-root': 20 * 1048576})
        self.c.space_report()
        self.assertIn('worktrees 450 GiB，比上次+50', self.notices[-1])
        self.assertEqual(self.c.events[-1]['level'], 'warning')

    # Round 4: idle task folders and Docker in Colima.
    def task(self, rel, files=('notes.md', 'data.bin')):
        p = self.home / 'code/data' / rel
        p.mkdir(parents=True, exist_ok=True)
        for f in files:
            (p / f).parent.mkdir(parents=True, exist_ok=True)
            (p / f).write_text('x')
        return p

    def age(self, p, days):
        t = self.now - days * 86400
        for d, dirs, files in os.walk(p):
            for n in dirs + files:
                os.utime(Path(d) / n, (t, t), follow_symlinks=False)
        os.utime(p, (t, t))

    def stamp(self, days_ago=0):
        import datetime
        return datetime.datetime.fromtimestamp(self.now - days_ago * 86400, datetime.timezone.utc).isoformat()

    def session(self, rel, lines):
        f = self.home / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(''.join(json.dumps(x) + '\n' for x in lines))
        os.utime(f, (self.now, self.now))

    def test_round4_idle_task_dir_candidate_and_recent_file_keeps_it(self):
        p = self.task('old-task')
        self.age(p, 40)
        self.c.task_usage()
        self.assertIsNone(self.c.reason('task_dir', dict(path=p)))
        (p / 'new.txt').write_text('fresh')
        self.assertEqual(self.c.reason('task_dir', dict(path=p)), 'recent_mtime')

    def test_round4_scan_carves_idle_subfolders_out_of_active_task(self):
        top = self.task('batch', files=('README.md',))
        old = self.task('batch/old-ticket', files=())
        (old / 'big.bin').write_bytes(b'x' * 300 * 1024)
        small = self.task('batch/small', files=('a.bin',))
        live = self.task('batch/live', files=('now.txt',))
        run = self.task('batch/live/old-run', files=())
        (run / 'big.bin').write_bytes(b'x' * 300 * 1024)
        for p in (old, small, run):
            self.age(p, 40)
        for rel in ('worktrees/w', 'cleanup-logs/logs', '.hidden/x', 'idle-whole'):
            self.age(self.task(rel), 40)
        self.age(self.home / 'code/data/idle-whole', 40)
        self.c.cfg['task_min_kib'] = 100
        self.c.scan_task_dirs()
        found = {str(i['path'].relative_to(self.home / 'code/data')) for c, i in self.c.candidates}
        self.assertEqual(found, {'batch/old-ticket', 'batch/live/old-run', 'idle-whole'})
        self.assertTrue(top.exists() and live.exists())

    def test_round4_tool_call_marks_task_used_but_tool_output_does_not(self):
        used, listed = self.task('used-task'), self.task('listed-task')
        self.age(used, 40)
        self.age(listed, 40)
        self.session('.claude/projects/p/s.jsonl', [
            {'type': 'assistant', 'timestamp': self.stamp(), 'cwd': str(self.home),
             'message': {'content': [{'type': 'tool_use', 'name': 'Bash',
                                      'input': {'command': 'duckdb ../code/data/used-task/data.bin'}}]}},
            {'type': 'user', 'timestamp': self.stamp(),
             'message': {'content': [{'type': 'tool_result', 'content': '~/code/data/listed-task/notes.md'}]}}])
        self.c.task_usage()
        self.assertEqual(self.c.reason('task_dir', dict(path=used)), 'used_by_agent')
        self.assertIsNone(self.c.reason('task_dir', dict(path=listed)))

    def test_round4_codex_call_from_inside_task_dir_marks_used_old_calls_do_not(self):
        inside, old = self.task('codex-task'), self.task('old-call-task')
        self.age(inside, 40)
        self.age(old, 40)
        self.session('.codex/sessions/2026/12/21/r.jsonl', [
            {'timestamp': self.stamp(40), 'type': 'response_item',
             'payload': {'type': 'function_call', 'arguments': '{"cmd": "cat ~/code/data/old-call-task/x"}'}},
            {'timestamp': self.stamp(), 'type': 'turn_context', 'payload': {'cwd': str(inside / 'sub')}},
            {'timestamp': self.stamp(), 'type': 'response_item',
             'payload': {'type': 'custom_tool_call', 'input': 'exec("ls -la")'}}])
        self.c.task_usage()
        self.assertEqual(self.c.reason('task_dir', dict(path=inside)), 'used_by_agent')
        self.assertIsNone(self.c.reason('task_dir', dict(path=old)))

    def test_round4_antigravity_mention_marks_used(self):
        p = self.task('ag-task')
        self.age(p, 40)
        db = self.home / '.gemini/antigravity/conversations/c.db'
        db.parent.mkdir(parents=True)
        db.write_bytes(b'\x00\x12/Volumes/x/code/data/ag-task/report.md\x00')
        os.utime(db, (self.now, self.now))
        self.c.task_usage()
        self.assertEqual(self.c.reason('task_dir', dict(path=p)), 'used_by_agent')

    def test_round4_git_work_trees_and_nested_clones_skipped(self):
        wt = self.task('wt-task')
        (wt / '.git').write_text('gitdir: /elsewhere')
        child = self.task('wt-task/node_modules', files=('a.js',))
        holder = self.task('clone-holder')
        (holder / 'ext/lib/.git').mkdir(parents=True)
        for p in (wt, holder):
            self.age(p, 40)
        self.c.task_usage()
        self.assertEqual(self.c.reason('task_dir', dict(path=wt)), 'inside_git_worktree')
        self.assertEqual(self.c.reason('task_dir', dict(path=child)), 'inside_git_worktree')
        self.assertEqual(self.c.reason('task_dir', dict(path=holder)), 'contains_git')
        self.c.scan_task_dirs()
        self.assertEqual([str(i['path']) for c, i in self.c.candidates], [])

    def task_execute(self, p):
        self.c.run = self.positive
        self.c.scan = lambda: (self.c.task_usage(), self.c.inspect('task_dir', dict(path=p)))
        self.c.trash = lambda q: q.rename(self.home / 'trashed')

    def test_round4_notes_archived_before_trash_dependency_notes_skipped(self):
        p = self.task('done-task', files=('README.md', 'sub/notes.md', 'node_modules/pkg/README.md', 'data.bin'))
        self.age(p, 40)
        self.task_execute(p)
        self.c.execute()
        archive = self.home / 'code/data-notes-archive/done-task'
        self.assertTrue((archive / 'README.md').is_file())
        self.assertTrue((archive / 'sub/notes.md').is_file())
        self.assertFalse((archive / 'node_modules').exists())
        self.assertFalse(p.exists())
        self.assertEqual(self.c.counts['task_dir']['trashed'], 1)

    def test_round4_archive_conflict_keeps_folder(self):
        p = self.task('conflict-task', files=('README.md',))
        self.age(p, 40)
        other = self.home / 'code/data-notes-archive/conflict-task/README.md'
        other.parent.mkdir(parents=True)
        other.write_text('a different note')
        self.task_execute(p)
        self.c.execute()
        self.assertTrue(p.exists())
        self.assertEqual(other.read_text(), 'a different note')
        self.assertTrue(any(e['operation'] == 'archive' and e['status'] == 'failed' for e in self.c.events))

    def test_round4_dry_run_task_dir_not_archived_or_trashed(self):
        p = self.task('pending-task', files=('README.md', 'b.md'))
        self.age(p, 40)
        self.task_execute(p)
        self.c.execute(True)
        self.assertTrue(p.exists())
        self.assertFalse((self.home / 'code/data-notes-archive').exists())
        self.assertEqual(self.c.counts['task_dir']['notes_planned'], 2)

    def docker_fixture(self, calls, fail=None):
        sock = self.home / '.colima/default/docker.sock'
        sock.parent.mkdir(parents=True, exist_ok=True)
        sock.touch()
        old = time.strftime('%Y-%m-%d %H:%M:%S +0000 UTC', time.gmtime(self.now - 10 * 86400))
        new = time.strftime('%Y-%m-%d %H:%M:%S +0000 UTC', time.gmtime(self.now - 86400))
        def run(args):
            args = [str(a) for a in args]
            calls.append(args)
            if fail and fail in args:
                raise m.CheckFailed('command_failed')
            if args[0] == self.c.cfg['docker_bin']:
                self.assertEqual(args[1:3], ['-H', 'unix://' + str(sock)])
                rest = args[3:]
                if rest[0] == 'info':
                    return '29.5.2\n'
                if rest[0] == 'ps':
                    return 'c1\n'
                if rest[0] == 'inspect':
                    return 'sha256:' + 'b' * 64 + '\n'
                if rest[:2] == ['image', 'ls']:
                    return '\n'.join(['sha256:%s\t%s' % ('a' * 64, old), 'sha256:%s\t%s' % ('b' * 64, old),
                                      'sha256:%s\t%s' % ('c' * 64, new)])
                if rest[:2] == ['buildx', 'du']:
                    return 'ID RECLAIMABLE SIZE LAST ACCESSED\nx1 true 1.5GB* 6 weeks ago\nx2 false 2GB 3 weeks ago\nx3 true 500MB 2 weeks ago\n'
                if 'prune' in rest:
                    return 'Total reclaimed space: 2.5GB\n'
            if args[0] == self.c.cfg['colima_bin']:
                return '/mnt/lima-colima: 1 GiB trimmed\n' if 'fstrim' in args else ''
            if args[0] == '/usr/bin/du':
                return '%d\tdisk\n' % (2000 if not any('fstrim' in c for c in calls) else 1000)
            raise AssertionError(args)
        self.c.run = run

    def test_round4_docker_skipped_when_vm_not_running(self):
        self.c.run = lambda args: (_ for _ in ()).throw(AssertionError(args))
        self.c.docker_cleanup(False)
        self.assertEqual(self.c.events[-1]['reason'], 'vm_not_running')
        calls = []
        self.docker_fixture(calls, fail='info')
        self.c.docker_cleanup(False)
        self.assertEqual(self.c.events[-1]['reason'], 'vm_not_running')
        self.assertEqual(len(calls), 1)

    def test_round4_docker_dry_run_only_reads_and_plans_unused_old_untagged_images(self):
        calls = []
        self.docker_fixture(calls)
        self.c.docker_cleanup(True)
        self.assertFalse([c for c in calls if 'prune' in c or 'fstrim' in c])
        self.assertIn([self.c.cfg['colima_bin'], 'ssh', '--', 'true'], calls)
        plan = self.c.events[-1]
        self.assertEqual((plan['operation'], plan['status']), ('plan', 'dry_run'))
        self.assertEqual(plan['images'], ['a' * 12])
        self.assertEqual(plan['build_cache_listed_bytes'], 2000000000)

    def test_round4_docker_real_run_exact_commands_then_fstrim(self):
        calls = []
        self.docker_fixture(calls)
        self.c.docker_cleanup(False)
        sock = ['-H', 'unix://' + str(self.home / '.colima/default/docker.sock')]
        self.assertIn([self.c.cfg['docker_bin']] + sock + ['builder', 'prune', '-f', '--filter', 'until=168h'], calls)
        self.assertIn([self.c.cfg['docker_bin']] + sock + ['image', 'prune', '-f', '--filter', 'until=168h'], calls)
        for c in calls:
            if c[0] == self.c.cfg['docker_bin']:
                self.assertIn(c[3:5], (['info', '--format'], ['ps', '-a'], ['inspect', '--format'], ['image', 'ls'],
                                       ['buildx', 'du'], ['builder', 'prune'], ['image', 'prune']), c)
                if 'prune' in c:
                    self.assertFalse({'-a', '--all', '--volumes'} & set(c), c)
        self.assertIn([self.c.cfg['colima_bin'], 'ssh', '--', 'sudo', 'fstrim', '-v', '/mnt/lima-colima'], calls)
        self.assertEqual(self.c.counts['docker']['host_disk_freed_kib'], 1000)

    def test_round4_docker_plan_failure_prunes_nothing(self):
        calls = []
        self.docker_fixture(calls, fail='buildx')
        self.c.docker_cleanup(False)
        self.assertFalse([c for c in calls if 'prune' in c or 'fstrim' in c])
        self.assertEqual((self.c.events[-1]['operation'], self.c.events[-1]['level']), ('plan', 'warning'))

    def test_round4_docker_follows_run_mode(self):
        self.setup_execute()
        with patch.object(self.c, 'docker_cleanup') as docker:
            self.c.execute()
            self.c.execute(True)
        self.assertEqual([c.args for c in docker.call_args_list], [(False,), (True,)])

    # Config, command line, and what a machine without this or that tool needs

    def test_defaults_scan_no_task_folders_and_no_docker(self):
        c = m.Cleaner(home=self.home, now=self.now, log=self.log, trash=self.trashes.append, notify=self.notices.append)
        self.age(self.task('old-task'), 40)
        self.age(self.task('full-tmp'), 40)
        c.run = lambda args: str(self.home / 'temp') if args[0] == '/usr/bin/getconf' else self.fail(args)
        c.scan()
        c.docker_cleanup(False)
        self.assertEqual(c.candidates, [])
        self.assertEqual({(e['component'], e['reason']) for e in c.events if e.get('reason') == 'disabled'},
                         {('basetemp', 'disabled'), ('task_dir', 'disabled'), ('docker', 'disabled')})

    def test_config_overrides_and_paths(self):
        f = self.home / 'config.json'
        f.write_text(json.dumps(dict(data_dir='~/work/tasks', low_space_gib=0, dep_dirs=[])))
        cfg = m.load_config(f, self.home)
        self.assertEqual(cfg['data_dir'], str(self.home / 'work/tasks'))
        self.assertEqual(cfg['notes_archive_dir'], str(self.home / 'work/tasks-notes-archive'))
        self.assertEqual(cfg['worktree_roots'], [str(self.home / 'code')])
        self.assertEqual((cfg['low_space_gib'], cfg['dep_dirs'], cfg['docker']), (0, [], False))
        self.assertEqual(m.make_config(cfg, self.home), cfg)

    def test_config_unknown_key_or_non_object_rejected(self):
        f = self.home / 'config.json'
        for text in ('{"worktree_rots": []}', '[]', 'null', '"x"', '3', '{broken', ''):
            with self.subTest(text=text), self.assertRaises(m.ConfigError):
                f.write_text(text)
                m.load_config(f, self.home)
        with self.assertRaises(m.ConfigError):
            m.load_config(self.home / 'missing.json', self.home)

    def test_config_bad_values_rejected(self):
        for bad in (dict(worktree_roots='~/code'), dict(worktree_roots=['code']), dict(worktree_roots=None), dict(docker=1),
                    dict(cache_idle_days='7'), dict(cache_idle_days=0), dict(task_idle_days=-1), dict(worktree_idle_hours=True),
                    dict(garbage_extra=['(']), dict(garbage_extra=['']), dict(ignored_extra=['.*']), dict(log_dir=''),
                    dict(build_caches=['../x']), dict(build_caches=['/x']), dict(dep_dirs=['a/b']),
                    dict(data_dir='~'), dict(data_dir='/'), dict(data_dir='//'), dict(data_dir=str(self.home.parent)),
                    dict(data_dir='~/data', notes_archive_dir='~/data/archive'), dict(data_dir='~/data', notes_archive_dir='~/Data')):
            with self.subTest(bad=bad), self.assertRaises(m.ConfigError):
                m.make_config(bad, self.home)

    def cli(self, *args, **settings):
        """main() in the fixture home, with real lsof and ps, and a scan that finds nothing"""
        f = self.home / 'config.json'
        f.write_text(json.dumps(dict(dict(log_dir=str(self.home / 'logs'), low_space_gib=0), **settings)))
        out, notices = io.StringIO(), []
        with patch.dict(os.environ, HOME=str(self.home)), patch.object(m.Cleaner, 'scan'), \
             patch.object(m.Cleaner, 'notification', lambda c, text: notices.append(text)), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = m.main(['--config', str(f)] + list(args))
        return code, out.getvalue(), notices

    def test_cli_dry_run_is_the_default_and_leaves_log_dir_alone(self):
        for args in ((), ('--dry-run',)):
            with self.subTest(args=args):
                code, out, _ = self.cli(*args)
                self.assertEqual(code, 0)
                log = Path(json.loads(out)['log'])
                self.addCleanup(log.unlink)
                events = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertTrue(all(e['dry_run'] for e in events if e['operation'] == 'run' and e['status'] == 'succeeded'))
                self.assertEqual(len([e for e in events if e['status'] == 'succeeded']), len(m.COMPONENTS))
                self.assertFalse((self.home / 'logs').exists())

    def test_cli_run_writes_log_and_lock_and_gives_way_to_another_run(self):
        code, out, _ = self.cli('--run')
        self.assertEqual(code, 0)
        log = Path(json.loads(out)['log'])
        self.assertEqual(log.parent, self.home / 'logs')
        self.assertTrue((self.home / 'logs/cleanup.lock').exists())
        with (self.home / 'logs/cleanup.lock').open('a') as lock:
            m.fcntl.flock(lock, m.fcntl.LOCK_EX)
            before = log.read_text()
            self.assertEqual(self.cli('--run')[:2], (0, ''))
            self.assertEqual(log.read_text(), before)
            code, out, _ = self.cli()
            self.assertEqual(code, 0)  # a dry run does not need the lock
            Path(json.loads(out)['log']).unlink()

    def test_cli_bad_config_stops_before_anything(self):
        code, out, notices = self.cli('--run', typo=1)
        self.assertEqual((code, out, len(notices)), (2, '', 1))
        self.assertFalse((self.home / 'logs').exists())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            m.main(['--run', '--dry-run'])

    def test_works_through_a_symlink(self):
        link = self.home / 'elsewhere/cleanup.py'
        link.parent.mkdir()
        link.symlink_to(HERE / 'references/daily_cleanup.py')
        import subprocess
        p = subprocess.run([sys.executable, '-B', str(link), '--help'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((p.returncode, p.stderr), (0, b''))

    def test_empty_ignored_dir_with_symlink_blocks(self):
        repo, p, item = self.repo()
        (p / 'app-data/deep').mkdir(parents=True)
        self.assertIsNone(self.c.reason('worktree', item))
        (p / 'app-data/deep/link').symlink_to(self.home)
        self.assertEqual(self.c.reason('worktree', item), 'ignored_files:app-data/')

    def test_ignored_and_basetemp_extra_patterns(self):
        repo, p, item = self.repo()
        (item['common'] / 'info/exclude').write_text('local.db\n')
        (p / 'local.db').touch()
        self.assertEqual(self.c.reason('worktree', item), 'ignored_files:local.db')
        self.c.cfg['ignored_extra'] = [r'^local\.db$']
        self.assertIsNone(self.c.reason('worktree', item))
        temp = self.basetemp()
        (temp['path'] / 'job-42').mkdir()
        os.utime(temp['path'], (self.now - 90000, self.now - 90000))
        self.assertEqual(self.c.reason('basetemp', temp), 'unknown_child:job-42')
        self.c.cfg['basetemp_extra_patterns'] = [r'job-\d+']
        self.assertIsNone(self.c.reason('basetemp', temp))

    def test_launch_agent_keeps_the_whole_worktree(self):
        import plistlib
        repo, p, item = self.repo()
        agents = self.home / 'Library/LaunchAgents'
        agents.mkdir(parents=True)
        (agents / 'x.plist').write_bytes(plistlib.dumps(dict(ProgramArguments=[str(p / 'run.sh')])))
        self.c.dep_usage()
        self.assertEqual(self.c.reason('worktree', item), 'launch_agent_reference')

    def test_missing_worktree_root_is_reported_broken_one_stops_worktrees(self):
        self.c.roots.append(self.home / 'gone')
        self.c.discover_repos()
        self.assertEqual([e['path'] for e in self.c.events if e.get('reason') == 'root_missing'], [str(self.home / 'gone')])
        (self.home / 'gone').symlink_to(self.home / 'nowhere')
        for call in (self.c.discover_repos, self.c.dep_usage):
            with self.assertRaises(m.CheckFailed):
                call()

    def test_managed_worktree_is_left_alone_but_what_it_borrows_is_kept(self):
        repo, p, item = self.repo()
        managed = self.home / 'orca/workspaces/repo/feature'
        self.git(repo, 'worktree', 'add', '-b', 'managed', managed, 'main')
        (managed / 'node_modules').mkdir()
        (managed / 'app/.next').mkdir(parents=True)
        self.c.now = time.time() + 10 * 86400
        self.c.run = lambda args: str(self.home / 'temp') if args[0] == '/usr/bin/getconf' else m.command(args)

        def scan():
            self.c.candidates, self.c.events = [], []
            self.c.scan()
            return ([i['path'] for c, i in self.c.candidates],
                    {e['path']: e.get('reason') for e in self.c.events if e['operation'] == 'inspect'})
        found, seen = scan()
        self.assertEqual(found, [p])
        self.assertEqual({k: v for k, v in seen.items() if k.startswith(str(managed))}, {str(managed): 'managed_worktree'})
        (managed / 'node_modules').rmdir()
        (p / 'node_modules').mkdir()
        (managed / 'node_modules').symlink_to(p / 'node_modules')
        found, seen = scan()
        self.assertEqual((found, seen[str(p)]), ([], 'dependencies_borrowed'))
        self.c.managed_roots = []
        self.assertIsNone(self.c.reason('worktree', dict(item, path=managed)))

    def test_managed_roots_config(self):
        self.assertEqual(m.make_config({}, self.home)['managed_worktree_roots'], [str(self.home / 'orca/workspaces')])
        self.assertEqual(m.make_config(dict(managed_worktree_roots=[]), self.home)['managed_worktree_roots'], [])
        with self.assertRaises(m.ConfigError):
            m.make_config(dict(managed_worktree_roots=['orca']), self.home)

    def test_unreadable_folder_in_a_code_root_stops_worktree_and_cache_cleanup(self):
        p, item = self.deps_fixture()
        closed = self.home / 'code/other/closed'
        closed.mkdir(parents=True)
        self.c.run = lambda args: str(self.home / 'temp') if args[0] == '/usr/bin/getconf' else m.command(args)
        self.c.scan()
        self.assertEqual({c for c, i in self.c.candidates}, {'build_cache'})
        self.c.candidates = []
        closed.chmod(0)
        self.addCleanup(closed.chmod, 0o700)
        with self.assertRaisesRegex(m.CheckFailed, 'directory_unreadable'):
            self.c.dep_usage()
        self.c.scan()
        self.assertEqual([i for c, i in self.c.candidates if c in ('worktree', 'build_cache')], [])

    def test_folder_deleted_while_walking_is_not_an_error(self):
        root = self.home / 'code'
        (root / 'a').mkdir(parents=True, exist_ok=True)
        for d, dirs, files in self.c.walk(root):
            if Path(d) == root:
                (root / 'a').rmdir()
        with self.assertRaises(m.CheckFailed):
            list(self.c.walk(root / 'a'))

    def test_plain_build_cache_has_the_same_protection_as_dependencies(self):
        p, item, cache = self.cache_fixture('ios/build')
        self.assertIsNone(self.c.reason('build_cache', cache))
        links, self.c.dep_links = self.c.dep_links, None
        self.assertEqual(self.c.reason('build_cache', cache), 'dependency_links_unknown')
        self.c.dep_links = [(self.home / 'code/other/node_modules', p / 'node_modules')]
        self.assertEqual(self.c.reason('build_cache', cache), 'dependencies_borrowed')
        self.c.dep_links, self.c.launch_jobs = links, str(p / 'run.sh')
        self.assertEqual(self.c.reason('build_cache', cache), 'launch_agent_reference')
        self.c.launch_jobs = ''
        run = self.c.run
        self.c.run = lambda args: 'ios/build/x' if 'ls-files' in args else run(args)
        self.assertEqual(self.c.reason('build_cache', cache), 'tracked_files')

    def test_folder_taken_out_of_dep_dirs_is_not_removed_as_build_cache(self):
        self.assertIn('app/.next', m.make_config({}, self.home)['build_caches'])
        cfg = m.make_config(dict(CONFIG, dep_dirs=[]), self.home)
        self.assertEqual([c for c in cfg['build_caches'] if c.endswith('.next')], [])
        self.assertIn('ios/build', cfg['build_caches'])
        self.assertEqual(m.make_config(cfg, self.home), cfg)
        self.assertEqual(m.make_config(dict(dep_dirs=[], build_caches=['.next']), self.home)['build_caches'], ['.next'])
        p, item, cache = self.cache_fixture()
        c = m.Cleaner(home=self.home, now=self.c.now, log=self.log, config=dict(CONFIG, dep_dirs=[]))
        c.activity()
        c.dep_usage()
        c.inspect_build_caches(item)
        self.assertEqual(c.candidates, [])
        # Asked for by name it goes, unless another checkout borrows it
        c = m.Cleaner(home=self.home, now=self.c.now, log=self.log, config=dict(CONFIG, dep_dirs=[], build_caches=['app/.next']))
        c.activity()
        c.dep_usage()
        self.assertIsNone(c.reason('build_cache', cache))
        (self.home / 'code/other').mkdir()
        (self.home / 'code/other/.next').symlink_to(cache['path'])
        c.dep_usage()
        self.assertEqual(c.reason('build_cache', cache), 'dependencies_borrowed')

    def test_basetemp_leaves_skipped_and_hidden_task_folders_alone(self):
        self.c.cfg['task_skip'] = ['worktrees', 'keep', 'keep-tmp']
        for rel in ('keep/full-tmp', 'keep-tmp', '.hidden/full-tmp', '.x-tmp', 'task/full-tmp', 'task/keep/full-tmp', 'task/worktrees/full-tmp'):
            p = self.home / 'code/data' / rel
            (p / 'test_a0').mkdir(parents=True)
            self.age(p, 2)
        self.c.run = lambda args: str(self.home / 'temp') if args[0] == '/usr/bin/getconf' else m.command(args)
        self.c.scan()
        found = {str(i['path'].relative_to(self.home / 'code/data')) for c, i in self.c.candidates if c == 'basetemp'}
        self.assertEqual(found, {'task/full-tmp', 'task/keep/full-tmp'})

    def test_task_folders_inside_a_repository_are_kept(self):
        p = self.task('old-task')
        self.age(p, 40)
        self.c.task_usage()
        self.assertIsNone(self.c.reason('task_dir', dict(path=p)))
        for top in (self.home / 'code/data', self.home / 'code', self.home):
            for names in (('.git',), ('HEAD', 'objects', 'refs')):
                with self.subTest(top=top, names=names):
                    for n in names:
                        (top / n).mkdir()
                    self.assertEqual(self.c.reason('task_dir', dict(path=p)), 'inside_git_worktree')
                    self.c.scan_task_dirs()
                    self.assertEqual(self.c.candidates, [])
                    self.assertEqual((self.c.events[-1]['reason'], self.c.events[-1]['level']), ('inside_git_worktree', 'warning'))
                    for n in names:
                        (top / n).rmdir()

    def scan_kinds(self):
        self.c.run = lambda args: str(self.home / 'temp') if args[0] == '/usr/bin/getconf' else m.command(args)
        self.c.candidates, self.c.events = [], []
        self.c.scan()
        return ({c for c, i in self.c.candidates if c in ('worktree', 'task_dir')},
                {e['component']: (e['level'], e['detail']) for e in self.c.events if e['operation'] == 'scan' and 'detail' in e})

    def test_one_session_store_is_enough_and_none_stops_with_a_warning(self):
        repo, p, item = self.repo()
        self.age(self.task('old-task'), 40)
        stores = [self.home / '.claude/projects', self.home / '.codex/sessions', self.home / wc.AGY_SESSIONS]
        for only in stores:
            with self.subTest(only=only.name):
                for s in stores:
                    if s.exists():
                        s.rmdir()
                only.mkdir(parents=True, exist_ok=True)
                self.assertEqual(self.scan_kinds(), ({'worktree', 'task_dir'}, {}))
        only.rmdir()
        why = ('warning', 'no_session_directory')
        self.assertEqual(self.scan_kinds(), (set(), dict(worktree=why, build_cache=why, task_dir=why)))
        for call in (self.c.activity, self.c.task_usage):
            self.assertRaisesRegex(m.CheckFailed, 'no_session_directory', call)

    def test_unusable_session_store_stops_even_when_others_work(self):
        self.repo()
        self.age(self.task('old-task'), 40)
        why = ('warning', 'session_directory_unavailable')
        stopped = (set(), dict(worktree=why, build_cache=why, task_dir=why))
        for store in ('.claude/projects', '.codex/sessions', wc.AGY_SESSIONS):
            s = self.home / store
            s.mkdir(parents=True, exist_ok=True)
            with self.subTest(store=store):
                self.assertEqual(self.scan_kinds()[1], {})
                (s / 'closed').mkdir()
                (s / 'closed').chmod(0)
                self.assertEqual(self.scan_kinds(), stopped)
                (s / 'closed').rmdir()
                s.chmod(0)
                self.assertEqual(self.scan_kinds(), stopped)
                s.rmdir()
                s.symlink_to(self.home / 'nowhere')
                self.assertEqual(self.scan_kinds(), stopped)
                s.unlink()
                s.write_text('a file')
                self.assertEqual(self.scan_kinds(), stopped)
                s.unlink()
                s.mkdir()
        archived = self.home / '.codex/archived_sessions'
        archived.symlink_to(self.home / 'nowhere')
        self.assertEqual(self.scan_kinds(), ({'worktree'}, dict(task_dir=why)))

    def test_unreadable_session_file_stops(self):
        f = self.recent_session_file('{}')
        f.chmod(0)
        self.assertRaisesRegex(m.CheckFailed, 'session_directory_unavailable', self.c.activity)

    def test_config_regex_that_matches_everything_rejected(self):
        for key in m.REGEXES:
            for bad in ('.+', '.', r'^\S+$', '[^/].*'):
                if bad == '.' and key in ('generated_extra', 'basetemp_extra_patterns'):
                    continue  # there it must match the whole name, so it is harmless
                with self.subTest(key=key, bad=bad), self.assertRaises(m.ConfigError):
                    m.make_config({key: [bad]}, self.home)
        good = dict(garbage_extra=[r'^gen/'], ignored_extra=[r'\.db$'], generated_extra=[r'src/gen/.*'], basetemp_extra_patterns=[r'job-\d+'])
        self.assertEqual({k: v for k, v in m.make_config(good, self.home).items() if k in good}, good)

    def test_cli_empty_config_path_and_shortened_options_rejected(self):
        err = io.StringIO()
        with patch.object(m, 'Cleaner', side_effect=AssertionError), contextlib.redirect_stderr(err):
            for path in ('', '  '):
                self.assertEqual(m.main(['--config', path]), 2)
            for args in (['--conf', 'x.json'], ['--ru'], ['--dry']):
                with self.assertRaises(SystemExit):
                    m.main(args)
        self.assertIn('path is empty', err.getvalue())

    def test_run_leaves_no_bytecode_behind(self):
        import shutil
        import subprocess
        for n in ('references/daily_cleanup.py', 'scripts/worktree_check.py'):
            (self.home / 'skill' / n).parent.mkdir(parents=True)
            shutil.copy(HERE / n, self.home / 'skill' / n)
        link = self.home / 'cleanup.py'
        link.symlink_to(self.home / 'skill/references/daily_cleanup.py')
        env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
        subprocess.run([sys.executable, str(link), '--help'], check=True, stdout=subprocess.DEVNULL, env=env)
        self.assertEqual(list((self.home / 'skill').rglob('__pycache__')), [])

    def test_missing_foreman_is_skipped(self):
        root = self.home / '.foreman/projects'
        root.rmdir()
        self.recent_session_file(json.dumps({'cwd': str(self.home / 'active')}) + '\n')
        self.c.activity()
        self.assertEqual((self.c.sessions, self.c.foreman), ([self.home / 'active'], []))

    def test_broken_foreman_still_fails_closed(self):
        root = self.home / '.foreman/projects'
        root.rmdir()
        root.symlink_to(self.home / 'nowhere')
        with self.assertRaisesRegex(m.CheckFailed, 'foreman_directory_unavailable'):
            self.c.activity()
        root.unlink()
        root.write_text('not a folder')
        with self.assertRaisesRegex(m.CheckFailed, 'foreman_directory_unavailable'):
            self.c.activity()
        root.unlink()
        meta = root / 'p/issues/g/t/meta.json'
        meta.parent.mkdir(parents=True)
        meta.write_text('{broken')
        with self.assertRaisesRegex(m.CheckFailed, 'foreman_parse_no_paths'):
            self.c.activity()
        meta.unlink()
        (root / 'p/closed').mkdir()
        (root / 'p/closed').chmod(0)
        self.addCleanup((root / 'p/closed').chmod, 0o700)
        with self.assertRaisesRegex(m.CheckFailed, 'directory_unreadable'):
            self.c.activity()

    def agy(self, lines, name='transcript_full.jsonl', session='a'):
        f = self.home / 'Library/Application Support/orca/agy-sessions' / session / 'brain/b/.system_generated/logs' / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(''.join(x if isinstance(x, str) else json.dumps(x) + '\n' for x in lines))
        os.utime(f, (self.now, self.now))
        return f

    def call(self, days_ago=0, **args):
        return dict(created_at=self.stamp(days_ago), type='x', content='ls printed ' + str(self.home / 'code/data/work'),
                    tool_calls=[dict(name='run_command', args=args)])

    def test_agy_session_protects_a_worktree_for_48_hours(self):
        repo, p, item = self.repo()
        self.agy([self.call(3, Path=str(p / 'file')), self.call(CommandLine='ls', Cwd=str(p))])
        self.c.activity()
        self.assertIsNone(self.c.reason('worktree', item))  # old call, plus mentions outside the two fields
        for args in (dict(Path=str(p / 'file')), dict(CommandLine='cd %s && git status' % p),
                     dict(CommandLine='FOO=1 tool --dir=%s/x' % p), dict(CommandLine='cd "%s"; ls' % p),
                     dict(CommandLine='cat ~/code/data/work/file'), dict(CommandLine='ls $HOME/code/data/work')):
            with self.subTest(args=args):
                self.agy([self.call(**args)])
                self.c.activity()
                self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')

    def test_agy_undated_or_broken_line_counts_as_recent(self):
        repo, p, item = self.repo()
        undated = self.call(Path=str(p))
        del undated['created_at']
        for line in (undated, dict(undated, created_at='yesterday'), dict(undated, created_at=5),
                     '{"tool_calls":[{"args":{"CommandLine":"cd \\"%s\\"\\nls' % p, '{"content":"%s\\nmore' % p):
            with self.subTest(line=line):
                self.agy([line])
                self.c.activity()
                self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')

    def test_agy_short_transcript_only_without_the_full_one(self):
        repo, p, item = self.repo()
        quoted = self.call(Path=json.dumps(str(p / 'file')))  # as the short version writes it
        short = self.agy([quoted], 'transcript.jsonl')
        self.c.activity()
        self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')
        self.agy([self.call(CommandLine='ls')])
        self.c.activity()
        self.assertIsNone(self.c.reason('worktree', item))
        os.utime(self.agy([quoted]), (self.now - 49 * 3600,) * 2)  # file untouched for 49 hours
        self.c.activity()
        self.assertIsNone(self.c.reason('worktree', item))
        full = short.with_name('transcript_full.jsonl')
        full.unlink()
        full.symlink_to(short)  # never read through a link; the short one is still there
        self.c.activity()
        self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')

    def test_agy_path_with_spaces_or_chinese_protects_worktree_and_task(self):
        repo, _, _ = self.repo()
        for n, name in enumerate(('my work (v2), a=b', '工作 树', "it's")):
            p = self.home / 'code/data/worktrees' / name
            self.git(repo, 'worktree', 'add', '-b', 'b%d' % n, p, 'main')
            item = next(i for i in self.c.worktrees(repo) if i['path'].name == name)
            task = self.task('任务 %d (旧), x' % n)
            self.age(task, 40)
            home = str(self.home)
            for transcript in ('transcript_full.jsonl', 'transcript.jsonl'):
                for form in (str, lambda s: s.replace(home, '~'), lambda s: s.replace(home, '$HOME'), lambda s: s.replace(home, '${HOME}')):
                    with self.subTest(name=name, transcript=transcript, form=form(home)):
                        self.agy([]).unlink()
                        self.agy([], 'transcript.jsonl').unlink()
                        wrap = json.dumps if transcript == 'transcript.jsonl' else str
                        self.c.activity()
                        self.assertIsNone(self.c.reason('worktree', item))
                        self.c.task_usage()
                        self.assertIsNone(self.c.reason('task_dir', dict(path=task)))
                        self.agy([self.call(Path=wrap(form(str(p / 'src/a b.py')))),
                                  self.call(20, Path=wrap(form(str(task / 'readme.md'))))], transcript)
                        self.c.activity()
                        self.assertEqual(self.c.reason('worktree', item), 'recent_session_or_foreman')
                        self.c.task_usage()
                        self.assertEqual(self.c.reason('task_dir', dict(path=task)), 'used_by_agent')

    def test_agy_relative_path_with_spaces_protects_task(self):
        task = self.task('任务 A')
        self.age(task, 40)
        self.agy([self.call(20, Path='data/任务 A/readme.md')])
        self.c.task_usage()
        self.assertEqual(self.c.reason('task_dir', dict(path=task)), 'used_by_agent')

    def test_agy_unreadable_store_fails_closed(self):
        logs = self.agy([]).parent
        logs.chmod(0)
        self.addCleanup(logs.chmod, 0o700)
        with self.assertRaisesRegex(m.CheckFailed, 'session_directory_unavailable'):
            self.c.activity()

    def test_agy_session_protects_a_task_folder_for_30_days(self):
        used, old, listed = self.task('used-task'), self.task('old-task'), self.task('listed-task')
        spaced = self.task('two words')
        for p in (used, old, listed, spaced):
            self.age(p, 40)
        self.agy([self.call(20, CommandLine='cat ../data/used-task/notes.md'), self.call(31, Path=str(old / 'notes.md')),
                  self.call(20, CommandLine="cat '%s/notes.md'" % spaced),
                  dict(self.call(1, CommandLine='ls'), content=str(listed))])
        self.c.task_usage()
        self.assertEqual(self.c.reason('task_dir', dict(path=used)), 'used_by_agent')
        self.assertEqual(self.c.reason('task_dir', dict(path=spaced)), 'used_by_agent')
        self.assertIsNone(self.c.reason('task_dir', dict(path=old)))
        self.assertIsNone(self.c.reason('task_dir', dict(path=listed)))

    def test_task_references_follow_the_name_of_data_dir(self):
        c = m.Cleaner(home=self.home, now=self.now, config=dict(data_dir='~/agent-tasks'), log=self.log)
        for n in ('one', 'two'):
            (self.home / 'agent-tasks' / n).mkdir(parents=True)
            self.age(self.home / 'agent-tasks' / n, 40)
        self.agy([self.call(CommandLine='ls agent-tasks/one'), self.call(CommandLine='ls data/two')])
        c.task_usage()
        self.assertEqual(c.reason('task_dir', dict(path=self.home / 'agent-tasks/one')), 'used_by_agent')
        self.assertIsNone(c.reason('task_dir', dict(path=self.home / 'agent-tasks/two')))

    def test_text_paths_with_spaces_escapes_and_odd_characters(self):
        home = str(self.home)
        found = wc.text_paths('cp "/a/my repo/x" /b/my\\ repo/y; z --p=~/w \0 /c/\ud800 ' + '/d' * 3000, home)
        self.assertTrue({'/a/my repo/x', '/b/my repo/y', home + '/w'} <= found)

    def test_low_space_notice_mentions_spotlight_and_counts_code_roots(self):
        (self.home / 'other').mkdir()
        self.c.roots.append(self.home / 'other')
        self.space_fixture(50, {'other': 90 * 1048576, 'code': 500 * 1048576})
        self.c.space_report()
        self.assertIn('Spotlight', self.notices[-1])
        self.assertIn('other 90 GiB', self.notices[-1])
        self.assertNotIn('code 500', self.notices[-1])  # it holds data_dir, whose folders are listed one by one


    # Folders that were deleted or moved

    def scan_reasons(self):
        self.c.events, self.c.candidates = [], []
        self.c.run = lambda args: str(self.home / 'temp') if args[0] == '/usr/bin/getconf' else m.command(args)
        self.c.scan()
        return {e['component']: (e['level'], e['reason'], e.get('path')) for e in self.c.events
                if e['operation'] == 'scan' and e['component'] in ('basetemp', 'task_dir')}

    def test_deleted_data_dir_is_skipped_quietly(self):
        data = self.home / 'code/data'
        data.rmdir()
        why = ('warning', 'data_dir_missing', str(data))
        self.assertEqual(self.scan_reasons(), dict(basetemp=why, task_dir=why))
        self.assertEqual([e for e in self.c.events if e['operation'] == 'discover'], [])
        self.assertEqual(self.notices, [])

    def test_data_dir_that_is_there_but_unusable_fails_closed(self):
        data = self.home / 'code/data'
        why = ('warning', 'directory_check_failed', None)
        data.rmdir()
        data.symlink_to(self.home / 'nowhere')
        c = m.Cleaner(home=self.home, now=self.now, config=CONFIG, log=self.log, notify=self.notices.append)
        self.c = c  # built while the link is broken, as in a real run
        self.assertEqual(self.scan_reasons(), dict(basetemp=why, task_dir=why))
        data.unlink()
        data.write_text('a file')
        self.assertEqual(self.scan_reasons(), dict(basetemp=why, task_dir=why))
        data.unlink()
        data.mkdir()
        data.chmod(0)
        self.addCleanup(data.chmod, 0o700)
        self.assertEqual(self.scan_reasons(), dict(basetemp=why, task_dir=why))

    def roots_fixture(self, *names):
        self.c.state_dir = self.home / 'state'
        self.c.state_dir.mkdir(exist_ok=True)
        self.c.roots = [self.home / n for n in names]
        return self.c.state_dir / 'missing-roots.json'

    def test_missing_code_roots_notify_once_per_set(self):
        state = self.roots_fixture('gone-b', 'gone-a')
        for _ in range(3):
            self.c.roots_report()
        self.assertEqual(len(self.notices), 1)
        self.assertIn('daily_cleanup.py --repair --run', self.notices[0])
        self.assertEqual(json.loads(state.read_text()), [str(self.home / 'gone-a'), str(self.home / 'gone-b')])
        self.c.roots.reverse()  # the same set in another order
        self.c.roots_report()
        self.assertEqual(len(self.notices), 1)
        self.c.roots.append(self.home / 'gone-c')
        self.c.roots_report()
        self.assertEqual(len(self.notices), 2)

    def test_one_remaining_code_root_is_silent_and_resets_the_notice(self):
        state = self.roots_fixture('gone', 'code')
        state.write_text(json.dumps([str(self.home / 'gone')]))
        self.c.roots_report()
        self.assertEqual((self.notices, state.exists()), ([], False))
        self.c.roots = [self.home / 'gone']
        self.c.roots_report()
        self.assertEqual(len(self.notices), 1)

    def test_missing_code_roots_no_notice_without_roots_state_or_a_saved_state(self):
        self.roots_fixture()
        self.c.roots_report()
        self.roots_fixture('gone').mkdir()  # cannot be written, so it would come back every day
        with self.assertRaises(OSError):
            self.c.roots_report()
        self.c.state_dir = None
        self.c.roots_report()
        self.assertEqual(self.notices, [])

    def test_missing_code_roots_only_reported_by_a_real_run(self):
        state = self.roots_fixture('gone')
        with patch.object(self.c, 'snapshot'), patch.object(self.c, 'scan'), patch.object(self.c, 'docker_cleanup'):
            self.assertEqual(self.c.execute(True), 0)
            self.assertEqual((self.notices, state.exists()), ([], False))
            for _ in range(2):
                self.assertEqual(self.c.execute(False), 0)
        self.assertEqual((len(self.notices), state.exists()), (1, True))

    def test_log_dir_in_a_code_or_task_folder_that_is_gone(self):
        usual = self.home / 'Library/Logs/disk-daily-cleanup'
        gone = dict(worktree_roots=['~/gone'], log_dir='~/gone/data/logs')
        for _ in range(2):
            code, out, notices = self.cli('--run', **gone)
            self.assertEqual((code, Path(json.loads(out)['log']).parent), (0, usual))
            self.assertFalse((self.home / 'gone').exists())
            self.assertEqual(len(notices), 0 if _ else 1)
        self.assertTrue((usual / 'missing-roots.json').exists())
        (self.home / 'gone').mkdir()  # back again: the usual place, and the next loss is reported again
        code, out, notices = self.cli('--run', **gone)
        self.assertEqual((Path(json.loads(out)['log']).parent, notices), (self.home / 'gone/data/logs', []))
        self.assertFalse((usual / 'missing-roots.json').exists())
        code, out, notices = self.cli('--run', worktree_roots=['~/code'], data_dir='~/code/tasks', log_dir='~/code/tasks/logs')
        self.assertEqual((Path(json.loads(out)['log']).parent, notices), (usual, []))
        self.assertFalse((self.home / 'code/tasks').exists())

    def test_failed_command_keeps_its_output(self):
        with self.assertRaises(m.CheckFailed) as failed:
            m.command(['/bin/sh', '-c', 'echo out; echo why >&2; exit 3'])
        self.assertEqual((str(failed.exception), failed.exception.output), ('command_failed:/bin/sh', 'why'))


class RepairTests(unittest.TestCase):
    """Default config, --repair and run.sh, in a temporary home. No command reaches the real launchctl or osascript."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.config = self.home / '.config/mac-ai-disk-cleanup/config.json'
        self.runner = self.config.with_name('run.sh')
        self.link = self.config.with_name('daily_cleanup.py')
        self.agents = self.home / 'Library/LaunchAgents'
        self.script = self.skill('skills')
        self.calls, self.fail = [], {'bootout': 1}
        for p in (patch.dict(os.environ, HOME=str(self.home)), patch.object(m, '__file__', str(self.script)),
                  patch.object(m, 'command', self.command), patch.object(m.time, 'sleep')):
            p.start()
            self.addCleanup(p.stop)

    def command(self, args, timeout=90):
        args = [str(a) for a in args]
        self.calls.append(args)
        self.assertIn(args[0], ('/usr/bin/plutil', '/bin/launchctl'))
        if self.fail.get(args[1], 0) > 0:
            self.fail[args[1]] -= 1
            error = m.CheckFailed('command_failed:' + args[0])
            error.output = 'why it failed'
            raise error
        if args[0] == '/usr/bin/plutil':
            subprocess.run(args, check=True, stdout=subprocess.DEVNULL)  # only reads the temporary file
        return ''

    def skill(self, folder):
        """A stand-in for the cleanup script that says where it is and what it was given"""
        p = self.home / folder / 'mac-ai-disk-cleanup/references/daily_cleanup.py'
        p.parent.mkdir(parents=True)
        p.write_text('import sys\nprint(__file__, *sys.argv[1:])\n')
        return p

    def checkout(self, rel, session='.claude/projects'):
        """A main checkout that an agent session worked in"""
        p = self.home / rel
        (p / '.git').mkdir(parents=True)
        self.cwd(p / 'src', session)
        return p

    def cwd(self, path, session='.claude/projects', days_ago=0):
        folder = self.home / session
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / ('%d.jsonl' % len(list(folder.iterdir())))
        f.write_text(json.dumps({'cwd': str(path)}, ensure_ascii=False) + '\n')
        os.utime(f, (time.time() - days_ago * 86400,) * 2)

    def write_config(self, path=None, **settings):
        path = path or self.config
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings))

    def job(self, name, label, *args, **more):
        self.agents.mkdir(parents=True, exist_ok=True)
        (self.agents / name).write_bytes(plistlib.dumps(dict(more, Label=label, ProgramArguments=list(args))))
        return self.agents / name

    def tree(self):
        return {str(p): (os.lstat(p).st_mtime_ns, os.lstat(p).st_mode, None if p.is_dir() else os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.home.rglob('*') if p.exists() or p.is_symlink()}

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = m.main(['--repair'] + list(args))
        self.err = err.getvalue()
        return code, json.loads(out.getvalue()) if out.getvalue() else None

    def plist(self, name='local.mac-ai-disk-cleanup.plist'):
        return plistlib.loads((self.agents / name).read_bytes())

    def test_default_config_is_found(self):
        self.assertEqual(m.load_default_config(), m.make_config(home=self.home))
        self.write_config(worktree_roots=['~/work'])
        self.assertEqual(m.load_default_config()['worktree_roots'], [str(self.home / 'work')])
        with patch.object(m, 'run_logged', return_value=0) as run:
            self.assertEqual(m.main([]), 0)
        self.addCleanup(os.unlink, run.call_args[0][2].name)
        self.assertEqual(run.call_args[0][0]['worktree_roots'], [str(self.home / 'work')])

    def test_unusable_default_config_stops(self):
        def broken():
            with patch.object(m.Cleaner, 'notification') as notice, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(m.main([]), 2)
                notice.assert_not_called()
                self.assertEqual(m.main(['--run']), 2)
                notice.assert_called_once()
        self.write_config()
        self.config.write_text('{broken')
        broken()
        self.config.chmod(0)
        broken()
        self.config.unlink()
        self.config.symlink_to(self.home / 'nowhere')
        broken()
        self.config.unlink()
        self.config.parent.rmdir()
        self.config.parent.write_text('a file')
        broken()

    def test_docker_and_colima_are_looked_up_unless_configured(self):
        tools = self.home / 'tools'
        tools.mkdir()
        for name in ('docker', 'colima'):
            (tools / name).write_text('')
            (tools / name).chmod(0o755)
        with patch.dict(os.environ, PATH=str(tools)):
            cfg = m.make_config(dict(colima_bin='/x/colima'), self.home)
            self.assertEqual((cfg['docker_bin'], cfg['colima_bin']), (str(tools / 'docker'), '/x/colima'))
            with self.assertRaises(m.ConfigError):
                m.make_config(dict(docker_bin='docker'), self.home)
        with patch.dict(os.environ, PATH=':relative'), patch.object(m.shutil, 'which', return_value=None) as which:
            cfg = m.make_config(home=self.home)
            self.assertEqual([c[1]['path'] for c in which.call_args_list], ['/opt/homebrew/bin:/usr/local/bin'] * 2)
        self.assertEqual((cfg['docker_bin'], cfg['colima_bin']), ('/opt/homebrew/bin/docker', '/opt/homebrew/bin/colima'))

    def test_preview_changes_nothing(self):
        self.checkout('new/repo')
        self.write_config(worktree_roots=['~/gone'], data_dir='~/tasks')
        self.job('x.plist', 'x', '/old/disk-daily-cleanup.py', '--run')
        before = self.tree()
        for args in ((), ('--dry-run',)):
            code, plan = self.cli(*args)
            self.assertEqual((code, plan['applied'], plan['action'], plan['label']), (0, False, 'update_config', 'x'))
            self.assertEqual((plan['worktree_roots_before'], plan['worktree_roots_after']), (['~/gone'], ['~/new']))
            self.assertEqual(plan['missing_data_dir'], str(self.home / 'tasks'))
            self.assertEqual((plan['config_path'], plan['runner_path'], plan['plist_path']),
                             (str(self.config), str(self.runner), str(self.agents / 'x.plist')))
        self.assertEqual((self.tree(), self.calls), (before, []))

    def test_new_mac_without_sessions(self):
        self.assertEqual(self.cli()[1]['worktree_roots_after'], ['~/code'])
        (self.home / 'projects').mkdir()
        self.assertEqual(self.cli()[1]['worktree_roots_after'], ['~/projects'])
        (self.home / 'Developer').mkdir()
        self.assertEqual(self.cli()[1]['worktree_roots_after'], ['~/Developer'])
        self.assertFalse(self.config.parent.exists())

    def test_new_mac_install(self):
        self.checkout('work/app')
        code, plan = self.cli('--run')
        self.assertEqual((code, plan['applied'], plan['action'], plan['warnings']), (0, True, 'create_config', []))
        self.assertEqual(json.loads(self.config.read_text()), dict(worktree_roots=['~/work']))
        self.assertEqual([p.stat().st_mode & 0o777 for p in (self.config.parent, self.config, self.runner)], [0o700, 0o600, 0o700])
        self.assertEqual(os.readlink(self.link), str(self.script))
        logs = self.home / 'Library/Logs/disk-daily-cleanup'
        self.assertTrue(logs.is_dir())
        self.assertEqual(self.plist(), dict(
            Label='local.mac-ai-disk-cleanup', RunAtLoad=False,
            ProgramArguments=['/bin/sh', str(self.runner), '--run', '--config', str(self.config)],
            EnvironmentVariables=dict(HOME=str(self.home), PATH='/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin'),
            StartCalendarInterval=dict(Hour=4, Minute=0),
            StandardOutPath=str(logs / 'launchd.stdout.log'), StandardErrorPath=str(logs / 'launchd.stderr.log')))
        domain = 'gui/%d' % os.getuid()
        self.assertEqual([c[:2] for c in self.calls[:1]], [['/usr/bin/plutil', '-lint']])
        self.assertEqual(self.calls[1:], [['/bin/launchctl', 'bootout', domain + '/local.mac-ai-disk-cleanup'],
                                          ['/bin/launchctl', 'bootstrap', domain, plan['plist_path']]])
        before = self.tree()
        code, plan = self.cli('--run')  # again: the same job, and the config is left alone
        self.assertEqual((code, plan['action'], len(list(self.agents.iterdir()))), (0, 'keep_config', 1))
        self.assertEqual(before[str(self.config)], self.tree()[str(self.config)])

    def test_discovered_roots(self):
        self.checkout('code/a')
        self.checkout('code/deep/b', '.codex/sessions')  # already covered by ~/code
        self.checkout('work/team/c', '.codex/archived_sessions')
        self.checkout('single')
        self.checkout('orca/workspaces/x/main')
        self.checkout('Library/tool/repo')
        self.checkout('.hidden/tool/repo')
        self.checkout('.Trash/old/repo')
        linked = self.home / 'linked/feature'
        linked.mkdir(parents=True)
        (linked / '.git').write_text('gitdir: /x')
        self.cwd(linked)
        (self.home / 'stale/repo/.git').mkdir(parents=True)
        self.cwd(self.home / 'stale/repo', days_ago=40)
        agy = self.home / wc.AGY_SESSIONS / 'a/.system_generated/logs/transcript_full.jsonl'
        agy.parent.mkdir(parents=True)
        (self.home / 'agy/repo/.git').mkdir(parents=True)
        agy.write_text(json.dumps(dict(tool_calls=[dict(args=dict(Path=str(self.home / 'agy/repo/f')))])) + '\n')
        for odd in (self.home, '/', self.home.parent, '/x\0y', str(self.home) + '/' + 'n' * 3000, self.home / 'code/gone'):
            self.cwd(odd)
        (self.home / '.git').mkdir()  # dotfiles kept in git
        self.assertEqual(self.cli()[1]['discovered_roots'], ['~/agy', '~/code', '~/single', '~/work/team'])

    def test_unreadable_sessions_stop_the_repair(self):
        self.checkout('code/a')
        (self.home / '.codex').mkdir()
        (self.home / '.codex/sessions').symlink_to(self.home / 'nowhere')
        self.assertEqual(self.cli('--run'), (1, None))
        self.assertFalse(self.config.exists())

    def test_moved_roots_are_replaced_and_everything_else_is_kept(self):
        self.checkout('new/repo')
        self.checkout('kept/repo')
        self.write_config(low_space_gib=80, worktree_roots=['~/kept', '~/gone'], data_dir='~/tasks', docker=False)
        code, plan = self.cli('--run')
        self.assertEqual((code, plan['missing_data_dir']), (0, str(self.home / 'tasks')))
        self.assertEqual(json.loads(self.config.read_text()),
                         dict(low_space_gib=80, worktree_roots=['~/kept', '~/new'], data_dir='~/tasks', docker=False))
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertFalse((self.home / 'tasks').exists())

    def test_roots_that_all_exist_are_left_alone(self):
        self.checkout('new/repo')
        (self.home / 'code').mkdir()
        self.write_config(worktree_roots=['~/code'])
        plan = self.cli()[1]
        self.assertEqual((plan['action'], plan['worktree_roots_after'], plan['discovered_roots']), ('keep_config', ['~/code'], ['~/new']))

    def test_no_replacement_found(self):
        self.write_config(worktree_roots=['~/gone'])
        before = self.config.read_bytes()
        code, plan = self.cli('--run')
        self.assertEqual((code, plan['worktree_roots_after'], len(plan['warnings'])), (0, ['~/gone'], 1))
        self.assertEqual(self.config.read_bytes(), before)
        (self.home / 'code').mkdir()
        self.write_config(worktree_roots=['~/gone', '~/code'])
        plan = self.cli()[1]
        self.assertEqual((plan['worktree_roots_after'], len(plan['warnings'])), (['~/code'], 1))

    def test_root_on_a_disconnected_disk_is_kept(self):
        self.checkout('new/repo')
        away = '/Volumes/no-such-disk-for-this-test/code'
        self.write_config(worktree_roots=[away, '~/gone'])
        plan = self.cli()[1]
        self.assertEqual((plan['worktree_roots_after'], len(plan['warnings'])), ([away, '~/new'], 2))

    def test_existing_job_is_reused(self):
        path = self.job('com.example.old.plist', 'com.example.nightly', '/usr/bin/python3', '/old/disk-daily-cleanup.py', '--run',
                        StartCalendarInterval=dict(Hour=2, Minute=30))
        self.job('other.plist', 'com.example.other', '/bin/true')
        (self.agents / 'broken.plist').write_text('nonsense')
        code, plan = self.cli('--run')
        self.assertEqual((code, plan['plist_path'], len(plan['warnings'])), (0, str(path), 1))
        new = self.plist(path.name)
        self.assertEqual((new['Label'], new['StartCalendarInterval']), ('com.example.nightly', dict(Hour=2, Minute=30)))
        self.assertEqual(new['ProgramArguments'], ['/bin/sh', str(self.runner), '--run', '--config', str(self.config)])
        self.assertEqual(len(list(self.agents.iterdir())), 3)

    def test_config_of_the_existing_job_is_used(self):
        old = self.home / '.config/disk-daily-cleanup/config.json'
        (self.home / 'mine').mkdir()
        self.write_config(old, worktree_roots=['~/mine'], managed_worktree_roots=['~/managed'])
        self.job('a.plist', 'a', '/x/disk-daily-cleanup.py', '--config', str(old), '--run')
        code, plan = self.cli('--run')
        self.assertEqual((code, plan['config_path'], plan['action']), (0, str(old), 'keep_config'))
        self.assertEqual(self.plist('a.plist')['ProgramArguments'][2:], ['--run', '--config', str(old)])
        self.assertFalse(self.config.exists())
        old.unlink()
        plan = self.cli()[1]
        self.assertEqual((plan['config_path'], plan['action'], len(plan['warnings'])), (str(self.config), 'create_config', 1))

    def test_config_option(self):
        other = self.home / 'settings/mine.json'
        code, plan = self.cli('--run', '--config', '~/settings/mine.json')
        self.assertEqual((code, plan['config_path'], other.stat().st_mode & 0o777), (0, str(other), 0o600))
        self.assertEqual(self.plist()['ProgramArguments'][2:], ['--run', '--config', str(other)])
        self.cli('--run', '--config', str(self.config))
        self.assertEqual(self.plist()['ProgramArguments'][2:], ['--run', '--config', str(self.config)])
        self.assertEqual(self.cli('--config', ' ')[0], 2)
        other.write_text('{"typo": 1}')
        before = self.tree()
        self.assertEqual(self.cli('--run', '--config', str(other)), (2, None))
        self.assertEqual(self.tree(), before)

    def test_label_option(self):
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
            m.main(['--label', 'x'])
        self.assertEqual(stop.exception.code, 2)
        self.job('a.plist', 'a', '/x/disk-daily-cleanup.py')
        self.job('b.plist', 'b', '/x/mac-ai-disk-cleanup/run.sh')
        self.job('other.plist', 'com.example.other', '/bin/true')
        before = self.tree()
        self.assertEqual(self.cli('--run'), (2, None))
        self.assertIn('--label', self.err)
        for bad in ('com.example.other', '../x', ''):
            self.assertEqual(self.cli('--run', '--label', bad), (2, None))
        self.assertEqual((self.tree(), self.calls), (before, []))
        code, plan = self.cli('--run', '--label', 'b')
        self.assertEqual((code, plan['plist_path'], len(plan['warnings'])), (0, str(self.agents / 'b.plist'), 1))
        self.assertEqual(self.cli('--label', 'new'), (2, None))
        self.assertIn('a, b', self.err)
        for f in ('a.plist', 'b.plist'):
            (self.agents / f).unlink()
        self.assertEqual(self.cli('--label', 'com.example.other'), (2, None))
        self.assertIn('another job', self.err)
        self.assertEqual(self.cli('--label', 'new')[1]['plist_path'], str(self.agents / 'new.plist'))

    def test_failed_lint_or_bootstrap(self):
        path = self.job('a.plist', 'a', '/x/disk-daily-cleanup.py')
        before = path.read_bytes()
        self.checkout('new/repo')
        self.write_config(worktree_roots=['~/gone'])
        self.runner.write_text('old')
        self.fail, tree = {'-lint': 1}, self.tree()
        self.assertEqual(self.cli('--run'), (1, None))
        self.assertIn('-lint', self.err)
        self.assertIn('why it failed', self.err)
        self.assertEqual((self.tree(), len(self.calls)), (tree, 1))
        self.fail = {'bootstrap': 2}  # the old job needs a moment to go away
        self.assertEqual(self.cli('--run')[0], 0)
        path.write_bytes(before)
        for failures, end in ((5, 'in place and loaded'), (10, 'in place but not loaded')):
            self.fail, self.calls = {'bootstrap': failures}, []
            self.assertEqual(self.cli('--run'), (1, None))
            self.assertRegex(self.err, 'launchctl bootstrap .*why it failed.*' + end)
            self.assertEqual((path.read_bytes(), len([c for c in self.calls if 'bootstrap' in c])), (before, min(failures + 1, 10)))
        path.unlink()  # nothing to go back to
        self.fail = {'bootstrap': 5}
        self.assertEqual(self.cli('--run'), (1, None))
        self.assertTrue((self.agents / 'local.mac-ai-disk-cleanup.plist').exists())

    def test_pinned_copy_of_the_script_is_not_replaced(self):
        self.config.parent.mkdir(parents=True)
        self.link.write_text('mine')
        code, plan = self.cli('--run')
        self.assertEqual((code, self.link.read_text(), len(plan['warnings'])), (0, 'mine', 1))

    def run_sh(self, *args):
        """The generated run.sh in a real /bin/sh, with a stand-in for osascript that writes down its arguments"""
        fake = self.home / 'osascript'
        fake.write_text('#!/bin/sh\nfor a; do last=$a; done\necho "$last" >> "$HOME/notices"\n')
        fake.chmod(0o755)
        text = self.runner.read_text()
        self.assertEqual(text.count('/usr/bin/osascript'), 1)
        test = self.home / 'run-test.sh'
        test.write_text(text.replace('/usr/bin/osascript', '"$HOME/osascript"'))
        p = subprocess.run(['/bin/sh', str(test)] + list(args), env=dict(HOME=str(self.home), PATH='/usr/bin:/bin'),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        notices = self.home / 'notices'
        return p.returncode, p.stdout.strip(), p.stderr, notices.read_text().splitlines() if notices.exists() else []

    def test_runner_follows_a_moved_skill(self):
        self.cli('--run')
        link = str(self.link)
        for _ in range(2):
            self.assertEqual(self.run_sh('--run', 'a b')[:3], (0, str(self.script) + ' --run a b', ''))
            self.assertEqual(os.readlink(link), str(self.script))
        self.script.unlink()
        moved = self.skill('.claude/skills')
        self.assertEqual(self.run_sh('--run')[:3], (0, str(moved) + ' --run', ''))
        self.assertEqual(os.readlink(link), str(moved))
        elsewhere = self.skill('elsewhere')  # only the link knows this place, and it must survive being used
        moved.unlink()
        self.link.unlink()
        self.link.symlink_to(elsewhere)
        for _ in range(2):
            self.assertEqual(self.run_sh('--run')[:2], (0, link + ' --run'))
            self.assertEqual(os.readlink(link), str(elsewhere))

    def test_runner_falls_back_to_the_place_it_was_made_from(self):
        script = self.skill("odd 'place $HOME")
        with patch.object(m, '__file__', str(script)):
            self.cli('--run')
        self.script.unlink()
        self.link.unlink()
        self.assertEqual(self.run_sh()[:3], (0, str(script), ''))
        self.assertEqual(os.readlink(self.link), str(script))

    def test_runner_notifies_once_when_the_skill_is_gone(self):
        self.cli('--run')
        self.script.unlink()
        told = self.config.with_name('.missing-skill-notified')
        for _ in range(3):
            code, out, err, notices = self.run_sh('--run')
            self.assertEqual((code, out, err.count('\n'), len(notices)), (1, '', 1, 1))
        self.assertTrue(told.exists())
        self.skill('.agents/skills')
        self.assertEqual(self.run_sh()[0], 0)
        self.assertFalse(told.exists())
        shutil.rmtree(self.home / '.agents')
        self.assertEqual(len(self.run_sh()[3]), 2)

    def test_job_stops_when_its_config_is_gone(self):
        self.cli('--run')
        args = self.plist()['ProgramArguments'][2:]
        self.config.unlink()
        with patch.object(m.Cleaner, 'notification') as notice, patch.object(m, 'run_logged') as run, \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(args), 2)
        notice.assert_called_once()
        run.assert_not_called()

    def test_log_dir_that_moved_away_with_its_folder(self):
        self.checkout('new/repo')
        usual = self.home / 'Library/Logs/disk-daily-cleanup'
        for settings in (dict(worktree_roots=['~/gone'], log_dir='~/gone/data/logs', data_dir='~/gone/data'),
                         dict(worktree_roots=['~/new'], log_dir='~/new/tasks/logs', data_dir='~/new/tasks')):
            with self.subTest(settings=settings):
                self.write_config(**settings)
                plan = self.cli()[1]
                self.assertEqual((plan['action'], plan['log_dir_after']), ('update_config', str(usual)))
                self.assertTrue(any('log_dir was in' in w for w in plan['warnings']))
                self.assertEqual(json.loads(self.config.read_text()), settings)
                self.assertEqual(self.cli('--run')[0], 0)
                self.assertEqual(json.loads(self.config.read_text()),
                                 dict(settings, worktree_roots=['~/new'], log_dir='~/Library/Logs/disk-daily-cleanup'))
                self.assertEqual(self.plist()['StandardOutPath'], str(usual / 'launchd.stdout.log'))
                self.assertFalse((self.home / 'gone').exists() or (self.home / 'new/tasks').exists())

    def test_log_dir_inside_a_code_folder_is_warned_about(self):
        (self.home / 'code').mkdir()
        self.write_config(worktree_roots=['~/code'], log_dir='~/code/logs')
        plan = self.cli()[1]
        self.assertEqual((plan['action'], plan['log_dir_after']), ('keep_config', str(self.home / 'code/logs')))
        self.assertEqual(['log_dir is inside' in w for w in plan['warnings']], [True])

    def test_replaced_roots_are_named_in_a_warning(self):
        self.checkout('unrelated/repo')
        self.write_config(worktree_roots=['~/gone'])
        warnings = self.cli()[1]['warnings']
        self.assertEqual(len(warnings), 1)
        self.assertIn('~/gone; added folders found in agent sessions: ~/unrelated.', warnings[0])

    def test_two_config_files_or_a_lost_one_are_warned_about(self):
        (self.home / 'code').mkdir()
        old = self.home / '.config/disk-daily-cleanup/config.json'
        self.write_config(old)
        self.write_config()
        self.job('a.plist', 'a', '/x/disk-daily-cleanup.py', '--config', str(old))
        for args, used in (((), old), (('--config', str(self.config)), self.config)):
            plan = self.cli(*args)[1]
            self.assertEqual((plan['config_path'], len(plan['warnings'])), (str(used), 1))
            self.assertIn('Used here: %s' % used, plan['warnings'][0])
        old.unlink()
        plan = self.cli()[1]
        self.assertEqual((plan['config_path'], plan['action'], len(plan['warnings'])), (str(self.config), 'keep_config', 1))
        self.assertIn('is gone: %s' % old, plan['warnings'][0])

    def test_job_that_only_mentions_the_cleanup_is_left_alone(self):
        logs = str(self.home / 'Library/Logs/disk-daily-cleanup')
        path = self.job('du.plist', 'com.example.du', '/usr/bin/du', '-sk', logs)
        self.job('x.plist', 'com.example.x', '/bin/sh', '/x/my-mac-ai-disk-cleanup/run.sh')
        before = path.read_bytes()
        code, plan = self.cli('--run')
        self.assertEqual((code, plan['label'], path.read_bytes()), (0, 'local.mac-ai-disk-cleanup', before))
        self.assertEqual(sum('left alone' in w for w in plan['warnings']), 2)

    def test_jobs_that_run_the_cleanup_are_recognised(self):
        for arg in ('/x/scripts/disk-daily-cleanup.py', '/x/daily_cleanup.py', '/x/mac-ai-disk-cleanup/run.sh', '/x/disk-daily-cleanup/run.sh'):
            with self.subTest(arg=arg):
                self.job('a.plist', 'a', '/bin/sh', arg, '--run')
                self.assertEqual(self.cli()[1]['label'], 'a')

    def test_runner_follows_the_installed_skill_while_the_old_copy_is_still_there(self):
        self.cli('--run')
        new = self.skill('new-place')
        installed = self.home / '.agents/skills/mac-ai-disk-cleanup'
        installed.parent.mkdir(parents=True)
        installed.symlink_to(new.parent.parent)
        found = installed / 'references/daily_cleanup.py'
        self.assertEqual(self.run_sh('--run')[:3], (0, str(found) + ' --run', ''))
        self.assertEqual((os.readlink(self.link), self.script.exists()), (str(found), True))
        self.link.unlink()
        shutil.copy(new, self.link)  # a fixed version wins over all of them and is not replaced
        self.config.with_name('.missing-skill-notified').touch()
        self.assertEqual(self.run_sh('--run', 'a b')[:3], (0, str(self.link) + ' --run a b', ''))
        self.assertFalse(self.link.is_symlink() or self.config.with_name('.missing-skill-notified').exists())

    def test_old_lines_of_a_recent_session_are_ignored(self):
        for name in ('old', 'mixed', 'undated'):
            (self.home / name / 'repo/.git').mkdir(parents=True)
        stamp = lambda days: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - days * 86400))
        f = self.home / '.claude/projects/long.jsonl'
        f.parent.mkdir(parents=True)
        f.write_text(''.join(json.dumps(dict(cwd=str(self.home / name / 'repo'), timestamp=when)) + '\n' for name, when in (
            ('old', stamp(400)), ('mixed', stamp(400)), ('mixed', stamp(1)), ('undated', 'yesterday'))))
        self.assertEqual(self.cli()[1]['discovered_roots'], ['~/mixed', '~/undated'])

    def test_archived_codex_sessions_alone_are_enough(self):
        self.checkout('code/a', '.codex/archived_sessions')
        self.assertEqual(self.cli()[1]['discovered_roots'], ['~/code'])
        archived = self.home / '.codex/archived_sessions'
        archived.chmod(0)
        self.addCleanup(archived.chmod, 0o700)
        self.assertEqual(self.cli(), (1, None))
        self.assertIn('session_directory_unavailable', self.err)

    def test_broken_symlinks_are_not_written_through(self):
        outside = self.home / 'outside'
        self.config.parent.mkdir(parents=True)
        self.agents.mkdir(parents=True)
        for link in (self.config, self.agents / 'local.mac-ai-disk-cleanup.plist'):
            with self.subTest(link=link.name):
                link.symlink_to(outside)
                before = self.tree()
                self.assertEqual(self.cli('--run'), (2, None))
                self.assertEqual((self.tree(), self.calls), (before, []))
                link.unlink()
        self.runner.symlink_to(outside)
        self.assertEqual(self.cli('--run')[0], 0)
        self.assertFalse(outside.exists() or self.runner.is_symlink())
        parent = self.home / 'settings'
        parent.symlink_to(outside)
        self.assertEqual(self.cli('--run', '--config', str(parent / 'mine.json')), (1, None))
        self.assertFalse(outside.exists())


if __name__ == '__main__':
    unittest.main()
