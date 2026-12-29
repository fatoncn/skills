#!/usr/bin/python3
"""Conservative, local-only daily cleanup for a Mac used with AI coding agents. Read daily-cleanup.md first.

usage: daily_cleanup.py [--config FILE.json] [--run | --dry-run]
       daily_cleanup.py --repair [--label LABEL] [--config FILE.json] [--run]
Without --run nothing is moved: it only reports what it would do, in a log in the temporary folder. Deletions go
through the macOS Trash, which is never emptied. The one exception is Docker (off by default): prune deletes for good.

--repair sets up the daily job, on a new Mac or after folders moved. Without --run it only prints what it would change.

Needs worktree_check.py, in ../scripts or next to this file. A symlink to this file works; settings belong in a JSON
file, ~/.config/mac-ai-disk-cleanup/config.json unless --config names another, so this file stays unchanged.
"""
import argparse
import collections
import datetime
import fcntl
import filecmp
import json
import os
from pathlib import Path
import plistlib
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True  # run through a symlink, this would leave __pycache__ in the skill's repository
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'scripts')]
from worktree_check import AGY_SESSIONS, CheckFailed, absent, agy_inputs, present, session_root  # noqa: E402

# Defaults. The config file overrides them by the same names; daily-cleanup.md explains each one.
CONFIG = dict(
    # Every folder that holds checkouts, so borrowed node_modules are noticed
    worktree_roots=['~/code'],
    # Worktrees in here belong to a tool that removes them itself. They are left alone, but what they borrow is noticed.
    managed_worktree_roots=['~/orca/workspaces'],
    worktree_idle_hours=48,
    cache_idle_days=7,
    derived_data_idle_days=14,
    # Update packages that desktop apps unpacked and left behind
    app_updater=True,
    app_updater_idle_days=7,
    base_branches=['main', 'master', 'staging', 'dev', 'development'],
    # Gitignored build output inside a kept worktree, removed when the worktree is idle
    build_caches=['app/.next', '.next', 'mobile/.expo', '.expo', 'mobile/android/app/build', 'android/app/build',
                  'mobile/ios/build', 'ios/build'],
    # Reinstallable or rebuildable folders at any depth of a kept, idle worktree. All of a worktree's go or none do.
    dep_dirs=['node_modules', 'Pods', '.next'],
    # Regexes on paths relative to the worktree. Every match stops protecting files.
    garbage_extra=[],  # untracked, searched
    ignored_extra=[],  # gitignored, searched
    generated_extra=[],  # gitignored, must match the whole path (folders end in /)
    empty_ignored_dirs=[],  # names of gitignored folders that only block while they hold a file or symlink
    basetemp_extra_patterns=[],  # more child folder names allowed in a *-tmp folder, must match the whole name
    # Folder of agent task folders. None turns off basetemp and task_dir.
    data_dir=None,
    notes_archive_dir=None,  # default: <data_dir>-notes-archive
    task_idle_days=30,
    task_min_kib=100 * 1024,
    task_skip=['worktrees'],
    # Docker in Colima. Prune deletes for good, there is no Trash.
    docker=False,
    docker_bin='/opt/homebrew/bin/docker',  # this and colima_bin: only when not found on PATH or in /usr/local/bin
    docker_socket='~/.colima/default/docker.sock',
    docker_keep_hours=168,
    colima_bin='/opt/homebrew/bin/colima',
    colima_disk='~/.colima/_lima/_disks/colima/datadisk',
    colima_trim_mount='/mnt/lima-colima',
    low_space_gib=50,
    space_extra_roots=[],
    log_dir='~/Library/Logs/disk-daily-cleanup',
)
PATHS = ('worktree_roots', 'managed_worktree_roots', 'space_extra_roots', 'data_dir', 'notes_archive_dir', 'docker_bin',
         'docker_socket', 'colima_bin', 'colima_disk', 'log_dir')
NAMES = ('dep_dirs', 'task_skip', 'empty_ignored_dirs')
REGEXES = ('garbage_extra', 'ignored_extra', 'generated_extra', 'basetemp_extra_patterns')
# Files a regex must not all match: one that does would stop protecting everything
SENTINELS = ('.env', 'README.md', 'src/main.py')
ZERO_OK = ('task_min_kib', 'low_space_gib')

DEFAULT_CONFIG = '~/.config/mac-ai-disk-cleanup/config.json'
MODULE = 'disk-daily-cleanup'
COMPONENTS = ('worktree', 'pytest_tmpdir', 'basetemp', 'derived_data', 'app_updater', 'build_cache', 'task_dir', 'docker')
NAME = re.compile(r'(^|[-_.])(tmp|temp|basetemp)([-_.]|$)|pytest', re.I)
# Untracked entries that never block worktree cleanup: caches, agent settings and files that installs recreate.
GARBAGE = re.compile(r'\.watchman-cookie|(^|/)\.venv/?$|__pycache__|\.pytest_cache|\.DS_Store|\.log$|/debug-run|(^|/)\.claude/?$|node_modules'
                     r'|^\.husky/_/?$')
IGNORED = re.compile(r'(^|/)(node_modules|\.venv|venv|__pycache__|\.pytest_cache|\.ruff_cache|\.mypy_cache|dist|build|out|\.next|\.turbo|\.expo|\.expo-shared|coverage|htmlcov|\.cache|\.parcel-cache|\.vercel|\.wrangler|\.svelte-kit|storybook-static|playwright-report|test-results|\.tox|\.nox|\.eggs|[^/]*\.egg-info|ios/Pods|android/\.gradle|android/app/build|\.gradle|\.dart_tool)(/|$)|\.DS_Store$|\.pyc$|\.log$|\.tsbuildinfo$|\.watchman-cookie|\.coverage$')
GENERATED = re.compile(r'^(\.husky/_/.*|(app/)?next-env\.d\.ts|(mobile/)?expo-env\.d\.ts|(mobile/)?(ios|android)/'
                       r'|(.*/)?\.claude/.*|(.*/)?\.(wxt|content-collections|test-dist)/)$')
BASETEMP_CHILD = r'node-compile-cache|tsx-\d+|.+-[A-Za-z0-9_-]{6}(-analytics)?'
NOTES_SKIP = {'node_modules', '.venv', 'venv', 'site-packages', '.git', '.pnpm', 'Pods', '.next', '.expo', '__pycache__'}
MODULE_CACHE = 'ModuleCache.noindex'  # shared by every project in DerivedData, so any build may be using it
XCODE_BUILD = re.compile(r'(^|/)(xcodebuild|Xcode|swift-frontend|swift-build|swift-test|SourceKitService|clang(\+\+)?)(\s|$)')
SPARKLE = 'org.sparkle-project.Sparkle'
SPARKLE_HELPER = re.compile(r'^/.*(Sparkle\.framework|org\.sparkle-project\.Sparkle)/(.*/)?(Autoupdate|Updater)(\s|$)')
SPARKLE_CACHE = re.compile(r'/([^/]+)/org\.sparkle-project\.Sparkle/')  # a helper copied into the app's cache folder
SPARKLE_HOST = re.compile(r'^(/.+?\.app)/Contents/Frameworks/Sparkle\.framework/')
LARK_UPDATE = 'Library/Application Support/LarkShell/update'
CALL_TYPES = ('function_call', 'custom_tool_call', 'local_shell_call')

# For --repair
CWD = re.compile(r'"cwd"\s*:\s*("(?:\\.|[^"\\])*")')
JOB_NAMES = ('disk-daily-cleanup', 'mac-ai-disk-cleanup')
JOB_SCRIPTS = ('daily_cleanup.py', 'disk-daily-cleanup.py')
JOB_PATH = '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin'
SCRIPT_PLACES = [d + '/mac-ai-disk-cleanup/references/daily_cleanup.py'
                 for d in ('.agents/skills', '.claude/skills', '.codex/skills', 'skills')]
RUNNER = '''#!/bin/sh
# Written by daily_cleanup.py --repair, which overwrites changes. Finds the cleanup script again after the skill moved.
dir="$HOME/.config/mac-ai-disk-cleanup"
link="$dir/daily_cleanup.py"
told="$dir/.missing-skill-notified"
if [ -f "$link" ] && [ ! -L "$link" ]; then  # a copy put here to stay on one version
    rm -f "$told"
    exec /usr/bin/python3 "$link" "$@"
fi
# The link comes after the usual places, or it would hold on to an old copy after the skill moved
for found in @PLACES@; do
    [ -f "$found" ] || continue
    # Linking the link to itself would destroy it
    [ "$found" = "$link" ] || ln -sfn "$found" "$link" 2>/dev/null || true
    rm -f "$told"
    exec /usr/bin/python3 "$found" "$@"
done
echo "mac-ai-disk-cleanup: daily_cleanup.py not found, nothing was cleaned" >&2
if [ ! -e "$told" ] && (: > "$told") 2>/dev/null; then
    /usr/bin/osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title "磁盘每日清理"' -e 'end run' \\
        '找不到清理脚本，每日清理已暂停。重新安装 mac-ai-disk-cleanup 后会自动恢复；不再需要可忽略，不会重复提醒' >/dev/null 2>&1
fi
exit 1
'''


class ConfigError(Exception):
    pass


def make_config(overrides=None, home=None):
    """CONFIG with overrides applied, checked, and with every path absolute. Anything doubtful is an error: a typo that
    fell back to a default could widen what gets removed."""
    home = Path(home or Path.home()).resolve()
    overrides = {} if overrides is None else overrides
    if not isinstance(overrides, dict):
        raise ConfigError('the config must be a JSON object')
    unknown = sorted(set(overrides) - set(CONFIG))
    if unknown:
        raise ConfigError('unknown config keys: ' + ', '.join(unknown))
    cfg = dict(CONFIG, **overrides)
    if 'build_caches' not in overrides and isinstance(cfg['dep_dirs'], list):
        # A folder taken out of dep_dirs must not come back through the other list
        kept = set(CONFIG['dep_dirs']) - set(map(str, cfg['dep_dirs']))
        cfg['build_caches'] = [c for c in CONFIG['build_caches'] if Path(c).name not in kept]
    # Homebrew's folder differs between Apple silicon and Intel. Relative PATH entries would depend on the current folder.
    search = [d for d in os.environ.get('PATH', '').split(':') if d.startswith('/')] + ['/opt/homebrew/bin', '/usr/local/bin']
    for name in ('docker', 'colima'):
        if name + '_bin' not in overrides:
            cfg[name + '_bin'] = shutil.which(name, path=':'.join(search)) or CONFIG[name + '_bin']

    def text(v):
        return isinstance(v, str) and bool(v.strip()) and '\0' not in v

    def absolute(key, v):
        v = str(home) + v[1:] if v == '~' or v.startswith('~/') else v
        if not v.startswith('/'):
            raise ConfigError('%s: must start with / or ~/: %s' % (key, v))
        return os.path.normpath('/' + v.lstrip('/'))

    for key, value in cfg.items():
        default = CONFIG[key]
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, int):
            ok = isinstance(value, int) and not isinstance(value, bool) and value >= (0 if key in ZERO_OK else 1)
        elif isinstance(default, list):
            ok = isinstance(value, list) and all(text(v) for v in value)
        else:
            ok = text(value) or (default is None and value is None)
        if not ok:
            raise ConfigError('%s: wrong type or value: %r' % (key, value))
        if key in PATHS and value is not None:
            cfg[key] = [absolute(key, v) for v in value] if isinstance(value, list) else absolute(key, value)
        for v in value if key in NAMES + ('build_caches',) else []:
            if v.startswith('/') or {'.', '..'} & set(v.split('/')) or (key in NAMES and '/' in v):
                raise ConfigError('%s: not a plain %s: %s' % (key, 'name' if key in NAMES else 'relative path', v))
        for v in value if key in REGEXES else []:
            try:
                regex = re.compile(v)
            except re.error as e:
                raise ConfigError('%s: bad regex %s: %s' % (key, v, e))
            match = regex.search if key in ('garbage_extra', 'ignored_extra') else regex.fullmatch
            samples = ('.env', 'keep_me') if key == 'basetemp_extra_patterns' else SENTINELS
            if regex.search('') or all(match(x) for x in samples):
                raise ConfigError('%s: this regex matches everything: %s' % (key, v))
    if cfg['data_dir']:
        cfg['notes_archive_dir'] = cfg['notes_archive_dir'] or cfg['data_dir'] + '-notes-archive'
        data, archive = Path(cfg['data_dir']).resolve(), Path(cfg['notes_archive_dir']).resolve()
        if inside(home, data) or data.exists() and any(data.samefile(p) for p in (home,) + tuple(home.parents)):
            raise ConfigError('data_dir: every folder in it can go to the Trash, so it cannot hold the home folder')
        if inside(str(archive).casefold(), str(data).casefold()):  # the disk ignores case
            raise ConfigError('notes_archive_dir: must be outside data_dir')
    return cfg


def read_config(path):
    if not str(path).strip():
        raise ConfigError('--config: the path is empty')
    try:
        overrides = json.loads(Path(path).expanduser().read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise ConfigError('cannot read %s: %s' % (path, e))
    if not isinstance(overrides, dict):
        raise ConfigError('the config must be a JSON object')
    return overrides


def load_config(path, home=None):
    return make_config(read_config(path), home)


def load_default_config(home=None):
    """The config file at its usual place, or the defaults when there is none. One that is there but unusable is an error."""
    home = Path(home or Path.home()).resolve()
    path = str(home) + DEFAULT_CONFIG[1:]
    try:
        missing = absent(path)
    except OSError as e:
        raise ConfigError('cannot read %s: %s' % (path, e))
    return make_config(home=home) if missing else load_config(path, home)


def inside(path, parent):
    try:
        Path(path).relative_to(parent)
        return True
    except ValueError:
        return False

def command(args, timeout=90):
    label = str(args[0])
    if label == '/usr/bin/git':
        for i, arg in enumerate(args):
            if arg in ('rev-parse', 'worktree', 'status', 'ls-files', 'rev-list', 'for-each-ref'):
                label += ':' + arg
                if arg == 'worktree' and i + 1 < len(args) and args[i + 1] in ('list', 'prune'):
                    label += ':' + args[i + 1]
                break
    try:
        p = subprocess.run([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, timeout=timeout, env=dict(os.environ, GIT_OPTIONAL_LOCKS='0'))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CheckFailed('command_unavailable:' + label) from e
    if p.returncode:
        error = CheckFailed('command_failed:' + label)
        error.output = (p.stderr or p.stdout).strip()[-300:]  # plutil explains itself on stdout
        raise error
    # Git's prune diagnostics are written to stderr even on success. Only this
    # strictly parsed command consumes both streams; other checks use stdout.
    if 'worktree' in args and 'prune' in args and '--dry-run' in args:
        return p.stdout + p.stderr
    return p.stdout

class Cleaner:
    def __init__(self, home=None, now=None, config=None, run=None, trash=None, notify=None, log=None,
                 state_dir=None, free_bytes=None, measure=None):
        self.home = Path(home or Path.home()).resolve()
        self.now = time.time() if now is None else now
        self.cfg = make_config(config, self.home)
        self.roots = [Path(p) for p in self.cfg['worktree_roots']]
        self.managed_roots = [Path(p) for p in self.cfg['managed_worktree_roots']]
        self.data = Path(self.cfg['data_dir']).resolve() if self.cfg['data_dir'] else None
        self.dep_dirs = tuple(self.cfg['dep_dirs'])
        # Borrowed folders are looked for under the default names too, even when they are not to be removed
        self.link_dirs = tuple(set(self.dep_dirs) | set(CONFIG['dep_dirs']))
        slow = (self.cfg['docker_bin'], self.cfg['colima_bin'])
        self.run = run or (lambda args: command(args, 1800 if str(args[0]) in slow else 90))
        self.trash = trash or (lambda p: self.run(['/usr/bin/trash', p]))
        self.notify = notify or self.notification
        self.logfile = log
        self.state_dir = Path(state_dir) if state_dir else None
        self.free_bytes = free_bytes or (lambda: os.statvfs(str(self.home)).f_bavail * os.statvfs(str(self.home)).f_frsize)
        self.measure = measure or (lambda p: int(command(['/usr/bin/du', '-sk', p], timeout=1800).split()[0]))
        self.events = []
        self.counts = {c: collections.Counter() for c in COMPONENTS}
        self.reasons = {c: collections.Counter() for c in COMPONENTS}
        self.candidates = []
        self.refs = []
        self.commands = []
        self.pids = set()
        self.sessions = []
        self.foreman = []
        self.repos = []
        self.task_refs = set()
        self.deps = {}
        self.dep_links = None
        self.launch_jobs = ''

    def event(self, c, operation, status, level='info', **fields):
        event = dict(timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(), module=MODULE,
                     component=c, operation=operation, status=status, level=level, **fields)
        self.events.append(event)
        if operation in ('recheck', 'scan') and status == 'skipped':
            self.counts[c]['skipped'] += 1
            self.reasons[c][fields.get('reason', 'check_failed').split(':')[0]] += 1
        if self.logfile:
            self.logfile.write(json.dumps(event, ensure_ascii=False) + '\n')
            self.logfile.flush()

    def notification(self, message):
        # Pass data as argv, never interpolate paths or messages into AppleScript source.
        script = 'on run argv\ndisplay notification (item 1 of argv) with title "磁盘每日清理"\nend run'
        try:
            self.run(['/usr/bin/osascript', '-e', script, message])
        except CheckFailed:
            self.event('worktree', 'notification', 'failed', 'warning')

    def snapshot(self):
        raw = self.run(['/usr/sbin/lsof', '-nP', '-Fpcfn'])
        refs, pid, comm, fd = [], None, None, None
        for line in raw.splitlines():
            if not line:
                continue
            key, val = line[0], line[1:]
            if key == 'p':
                if not val.isdigit():
                    raise CheckFailed('lsof_parse')
                pid, comm, fd = int(val), None, None
            elif key == 'c':
                comm = val
            elif key == 'f':
                fd = val
            elif key == 'n':
                if pid is None or comm is None or fd is None:
                    raise CheckFailed('lsof_parse')
                if val.startswith('/'):
                    refs.append((pid, comm, fd, str(Path(val).resolve())))
            elif key not in ('t',):
                raise CheckFailed('lsof_parse')
        ps = self.run(['/bin/ps', '-axo', 'pid=,command='])
        commands, pids = [], set()
        for line in ps.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2 or not parts[0].isdigit():
                raise CheckFailed('ps_parse')
            pids.add(int(parts[0]))
            commands.append(parts[1])
        if os.getpid() not in pids:
            raise CheckFailed('ps_positive_control')
        if self.logfile and not any(p == os.getpid() and n == str(Path(self.logfile.name).resolve()) for p, c, f, n in refs):
            raise CheckFailed('lsof_positive_control')
        if not self.logfile:
            raise CheckFailed('lsof_positive_control_no_log')
        self.refs, self.commands, self.pids = refs, commands, pids

    def busy(self, path, allow_watchman=True):
        """watchman keeps every checkout it watches open, so by default it does not count"""
        path = Path(path).resolve()
        aliases = {str(path)}
        if str(path).startswith('/private/var/'):
            aliases.add(str(path)[8:])
        return any(not (allow_watchman and c == 'watchman') and inside(n, path) for p, c, f, n in self.refs) or any(a in c for a in aliases for c in self.commands)

    def git(self, path, *args):
        return self.run(['/usr/bin/git', '-C', path] + list(args)).strip()

    def walk(self, root, discovery_component=None):
        def fail(e):
            if discovery_component is not None:
                self.event(discovery_component, 'discover', 'skipped', 'warning',
                           path=str(e.filename or root), reason='directory_unreadable')
                return
            if isinstance(e, FileNotFoundError) and str(e.filename) != str(root):
                return  # deleted while walking, so it holds nothing any more
            raise CheckFailed('directory_unreadable') from e
        return os.walk(root, followlinks=False, onerror=fail)

    def session_streams(self, cut, *extra):
        """Every Claude Code and Codex session file written since cut, open. A tool that is not installed is skipped,
        but one of the three main stores must be there: with none, nothing shows what is in use."""
        main = [self.home / '.claude/projects', self.home / '.codex/sessions']
        if not any([session_root(r) for r in main + [self.home / AGY_SESSIONS]]):
            raise CheckFailed('no_session_directory')
        return self.open_sessions(main + [self.home / x for x in extra], cut)

    def open_sessions(self, roots, cut):
        for root in roots:
            if not session_root(root):
                continue
            try:
                for directory, dirs, files in self.walk(root):
                    for name in files:
                        file = Path(directory) / name
                        if not name.endswith('.jsonl') or file.stat().st_mtime < cut:
                            continue
                        stream = file.open(errors='replace')
                        with stream:
                            yield stream
            except (CheckFailed, OSError) as e:
                raise CheckFailed('session_directory_unavailable') from e

    def activity(self):
        sessions, tickets = [], []
        cut = self.now - self.cfg['worktree_idle_hours'] * 3600
        for stream in self.session_streams(cut):
            for line in stream:
                if '"cwd"' not in line:
                    continue
                if self.old_line(line, cut):
                    continue
                sessions.extend(self.raw_paths(line, 'cwd'))
        for _, _, paths in agy_inputs(self.home, cut):
            sessions.extend(Path(p) for p in paths)
        root = self.home / '.foreman/projects'
        if absent(root):  # not everyone uses Foreman; anything else that is wrong with it still fails closed
            self.sessions, self.foreman = sessions, tickets
            return
        if not root.is_dir():
            raise CheckFailed('foreman_directory_unavailable')
        for meta in root.glob('*/issues/*/*/meta.json'):
            latest = meta.parent.stat().st_mtime
            for d, dirs, files in self.walk(meta.parent):
                for name in dirs + files:
                    latest = max(latest, (Path(d) / name).lstat().st_mtime)
            raw = meta.read_text()
            try:
                data = json.loads(raw)
                if not isinstance(data, dict) or not isinstance(data.get('prs', {}), dict):
                    raise CheckFailed('foreman_parse')
                values = list(data.get('prs', {}).values())
                if any(not isinstance(v, dict) or (v.get('worktree') is not None and not isinstance(v['worktree'], str)) for v in values):
                    raise CheckFailed('foreman_parse')
            except (ValueError, CheckFailed):
                paths = self.raw_paths(raw)
                if not paths:
                    raise CheckFailed('foreman_parse_no_paths')
                tickets.extend(paths)
                self.event('worktree', 'foreman_parse', 'fallback', 'warning',
                           path=str(meta), reason='invalid_meta_paths_active')
                continue
            if latest >= cut:
                for value in values:
                    if value.get('worktree'):
                        tickets.append(Path(value['worktree']).expanduser().resolve())
        # Walk also verifies that unreadable Foreman subdirectories fail closed.
        for _ in self.walk(root):
            pass
        self.sessions, self.foreman = sessions, tickets

    @staticmethod
    def last_reflog_time(gitdir):
        """Time of the last HEAD reflog entry. Not the file mtime: gc / reflog expire in the main
        repo rewrites every worktree's logs/HEAD at once. None when unreadable (caller treats as recent)."""
        try:
            lines = (Path(gitdir) / 'logs/HEAD').read_bytes().rstrip(b'\n').split(b'\n')
            return int(lines[-1].split(b'\t', 1)[0].split()[-2])
        except (OSError, ValueError, IndexError):
            return None

    @staticmethod
    def line_time(value):
        """ISO-8601 time from a session line; None when unreadable (the caller then treats it as recent)."""
        m = re.fullmatch(r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)?', value)
        if not m:
            return None
        tz = '+00:00' if m.group(2) in (None, 'Z') else m.group(2)
        try:
            return datetime.datetime.fromisoformat(m.group(1) + tz).timestamp()
        except ValueError:
            return None

    def old_line(self, line, cut):
        """Long-lived sessions keep old cwds in a file touched today; a line with
        a readable timestamp older than that no longer marks its cwd as in use.
        Use the newest timestamp on the line (nested messages may carry older
        ones); any unreadable timestamp keeps the line counting as recent."""
        times = [self.line_time(s) for s in re.findall(r'"timestamp"\s*:\s*"([^"]+)"', line)]
        return bool(times) and None not in times and max(times) < cut

    @staticmethod
    def raw_paths(raw, key=None):
        # Decode complete JSON string values even if the surrounding line is partial.
        quoted = r'"(?:\\.|[^"\\])*"'
        pattern = (r'"' + re.escape(key) + r'"\s*:\s*(' + quoted + r')') if key else '(' + quoted + ')'
        paths = []
        for match in re.finditer(pattern, raw):
            try:
                value = json.loads(match.group(1))
            except ValueError:
                continue
            if isinstance(value, str) and (value.startswith('/') or value.startswith('~/')):
                paths.append(Path(value).expanduser().resolve())
        return paths

    def discover_repos(self):
        repos = []
        for root in self.roots:
            if absent(root):
                self.event('worktree', 'discover', 'skipped', 'warning', path=str(root), reason='root_missing')
        for root in present(self.roots):
            for d, dirs, files in self.walk(root, 'worktree'):
                if '.git' in dirs or '.git' in files:
                    repos.append(Path(d))
                    dirs[:] = []
                else:
                    dirs[:] = [x for x in dirs if x not in ('node_modules', '.Trash', '.venv', '__pycache__', 'uv-cache', '.uv-cache') and not (Path(d) / x).is_symlink()]
        self.repos = repos
        return repos

    def worktrees(self, repo):
        if self.git(repo, 'rev-parse', '--is-bare-repository') != 'false':
            return []
        raw = self.git(repo, 'worktree', 'list', '--porcelain', '-z')
        result = []
        common = Path(self.git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        if not common.is_absolute():
            raise CheckFailed('git_common_dir_parse')
        for number, block in enumerate(raw.split('\0\0')):
            fields = block.split('\0')
            data = dict(f.split(' ', 1) if ' ' in f else (f, '') for f in fields if f)
            if 'worktree' not in data:
                continue
            # Git lists the main checkout first, even with --separate-git-dir
            # or a submodule's .git file. A .git file alone is not proof of linked status.
            if number == 0:
                continue
            path = Path(data['worktree'])
            if not path.is_absolute() or ('bare' not in data and not re.fullmatch(r'[0-9a-f]{40,64}', data.get('HEAD', ''))):
                raise CheckFailed('git_worktree_parse')
            if path == common.parent or not (path / '.git').is_file():
                continue
            result.append(dict(path=path, repo=repo, common=common, branch=data.get('branch', '(detached)'), HEAD=data.get('HEAD', '')))
        return result

    def garbage(self, name):
        return bool(GARBAGE.search(name)) or any(re.search(x, name) for x in self.cfg['garbage_extra'])

    def managed(self, path):
        path = str(Path(path).resolve()).casefold()  # the disk ignores case
        return any(inside(path, str(root.resolve()).casefold()) for root in self.managed_roots)

    def worktree_reason(self, item):
        p = item['path']
        if self.managed(p):
            return 'managed_worktree'
        if not p.is_dir() or p.is_symlink():
            return 'missing_or_symlink'
        gd = Path(self.git(p, 'rev-parse', '--absolute-git-dir'))
        if (gd / 'locked').exists():
            return 'locked'
        if self.git(p, 'rev-parse', 'HEAD') != item['HEAD']:
            return 'head_changed'
        if self.git(p, 'status', '--porcelain', '--untracked-files=no'):
            return 'tracked_changes'
        untracked = self.git(p, 'ls-files', '--others', '--exclude-standard', '--directory', '--no-empty-directory', '-z')
        if any(not self.garbage(n) for n in untracked.split('\0') if n):
            return 'untracked_files'
        ignored = self.git(p, 'ls-files', '-o', '-i', '--exclude-standard', '--directory', '-z')
        unsafe = []
        for n in ignored.split('\0'):
            if not n:
                continue
            if Path(n).name in self.cfg['empty_ignored_dirs']:
                if not n.endswith('/') or any(files or any((Path(d) / x).is_symlink() for x in dirs)
                                              for d, dirs, files in self.walk(p / n)):
                    unsafe.append(n)
            elif not (IGNORED.search(n) or GENERATED.fullmatch(n)
                      or any(re.search(x, n) for x in self.cfg['ignored_extra'])
                      or any(re.fullmatch(x, n) for x in self.cfg['generated_extra'])):
                unsafe.append(n)
        if unsafe:
            return 'ignored_files:' + ','.join(unsafe)
        if self.git(p, 'rev-list', '--count', 'HEAD', '--not', '--remotes') != '0':
            return 'unpushed_commits'
        refs = self.git(p, 'for-each-ref', '--format=%(refname)', 'refs/remotes/origin').splitlines()
        refs = [r for r in refs if r in {'refs/remotes/origin/' + name for name in self.cfg['base_branches']}]
        # rev-list avoids merge-base's ambiguous nonzero (not ancestor vs command failure).
        if not refs or not any(self.git(p, 'rev-list', '--count', 'HEAD', '^' + r) == '0' for r in refs):
            return 'not_merged'
        if any(inside(s, p) for s in self.sessions) or any(inside(s, p) or inside(p, s) for s in self.foreman):
            return 'recent_session_or_foreman'
        birth = getattr(gd.stat(), 'st_birthtime', None)
        last = self.last_reflog_time(gd)
        cut = self.now - self.cfg['worktree_idle_hours'] * 3600
        if birth is None or birth >= cut or last is None or last >= cut:
            return 'recent_git_activity'
        for d, dirs, files in self.walk(p):
            if Path(d) != p and ('.git' in dirs or '.git' in files or {'HEAD', 'objects', 'refs'}.issubset(set(dirs + files))):
                return 'nested_repository'
        if self.busy(p):
            return 'process_reference'
        if str(p) in self.launch_jobs:
            return 'launch_agent_reference'
        return 'dependencies_borrowed' if self.borrowed(p) else None

    def borrowed(self, wt):
        # scan() fills dep_links first and gives up on worktrees when that fails
        return any(inside(target, wt) and not inside(link, wt) for link, target in self.dep_links or [])

    def pytest_reason(self, item):
        p = item['path']
        if p.is_symlink() or not p.is_dir() or (p / '.lock').is_symlink() or not (p / '.lock').is_file():
            return 'missing_lock_or_directory'
        pid = (p / '.lock').read_text().strip()
        if not pid.isdigit() or int(pid) <= 0:
            return 'invalid_lock'
        if int(pid) in self.pids:
            return 'live_pid'
        return 'process_reference' if self.busy(p) else None

    @staticmethod
    def in_git(p):
        """Whether p or any folder above it is a checkout or a bare repository, found by the scan or not"""
        for parent in (p,) + tuple(p.parents):
            names = {x.name for x in parent.iterdir()}
            if '.git' in names or {'HEAD', 'objects', 'refs'} <= names:
                return True
        return False

    def basetemp_reason(self, item):
        p = item['path']
        if p.is_symlink() or not p.is_dir():
            return 'missing_or_symlink'
        if p.stat().st_mtime >= self.now - 86400:
            return 'recent_mtime'
        if self.in_git(p):
            return 'inside_git_worktree'
        children = list(p.iterdir())
        if not children:
            return 'empty_directory'
        names = {x.name for x in children}
        for child in children:
            n = child.name
            valid = (n == '.lock' and child.is_file() and not child.is_symlink())
            valid |= child.is_symlink() and n.endswith('current')
            if child.is_dir() and not child.is_symlink():
                valid |= len(n.rstrip('0123456789')) <= 30 and bool(re.fullmatch(r'test_.+\d+', n))
                valid |= any(n[:i] + 'current' in names and (p / (n[:i] + 'current')).is_symlink() for i in range(len(n)) if n[i:].isdigit())
                if p.name.endswith('-tmp'):
                    valid |= any(re.fullmatch(x, n) for x in [BASETEMP_CHILD] + self.cfg['basetemp_extra_patterns'])
            if not valid:
                return 'unknown_child:' + n
        for cmd in self.commands:
            try:
                args = shlex.split(cmd)
            except ValueError:
                return 'command_parse_failed'
            for i, arg in enumerate(args):
                value = arg.split('=', 1)[1] if arg.startswith('--basetemp=') else (args[i + 1] if arg == '--basetemp' and i + 1 < len(args) else None)
                if value and ((Path(value).is_absolute() and Path(value) == p) or (not Path(value).is_absolute() and Path(value).name == p.name)):
                    return 'basetemp_command_reference'
        return 'process_reference' if self.busy(p) else None

    @staticmethod
    def real_dir(p):
        """Whether p is a folder reached without any symlink, in p itself or above it"""
        try:
            return not p.is_symlink() and p.is_dir() and p.resolve() == p
        except (OSError, RuntimeError):  # Python before 3.13 raises RuntimeError on a symlink loop
            return False

    def changed_inside(self, p, days):
        """Whether p or anything in it, at any depth, was modified in the last days"""
        cut = self.now - days * 86400
        return any(os.lstat(os.path.join(d, n)).st_mtime > cut for d, dirs, files in self.walk(p) for n in ['.'] + dirs + files)

    def derived_reason(self, item):
        p = item['path']
        if p.name == MODULE_CACHE:
            if not self.real_dir(p):
                return 'missing_or_symlink'
            if any(XCODE_BUILD.search(c) for c in self.commands):
                return 'xcode_or_swift_running'
            if self.busy(p, allow_watchman=False):
                return 'process_reference'
            return 'recent_mtime' if self.changed_inside(p, self.cfg['derived_data_idle_days']) else None
        if p.is_symlink() or not p.is_dir() or not (p / 'info.plist').is_file():
            return 'missing_info_plist'
        if any(x.lstat().st_mtime >= self.now - self.cfg['derived_data_idle_days'] * 86400 for x in [p] + list(p.iterdir())):
            return 'recent_mtime'
        return 'process_reference' if self.busy(p) else None

    def sparkle_reason(self, app):
        """Sparkle's helpers wait for the app to quit and then install what is in Installation. While waiting they may
        hold no file open there, so they are matched by the app's bundle ID, which also names its cache folder."""
        app = app.casefold()
        for command in self.commands:
            if not SPARKLE_HELPER.match(command):
                continue
            if app in command.casefold().split():
                return 'updater_running'
            cache, host = SPARKLE_CACHE.search(command), SPARKLE_HOST.match(command)
            try:
                if cache:
                    owner = cache.group(1)
                else:
                    with open(host.group(1) + '/Contents/Info.plist', 'rb') as f:
                        owner = plistlib.load(f)['CFBundleIdentifier']
                owner = owner.casefold()
            except Exception:  # plistlib raises many kinds; an unknown owner could be this app
                return 'updater_unidentified'
            # Some apps add a suffix to the ID for the cache folder
            if (app + '.').startswith(owner + '.') or (owner + '.').startswith(app + '.'):
                return 'updater_running'
        return None

    def app_updater_reason(self, item):
        p = item['path']
        if not self.real_dir(p):
            return 'missing_or_symlink'
        if not any(p.iterdir()):
            return 'empty_directory'
        if p.parent.name == SPARKLE:
            reason = self.sparkle_reason(p.parent.parent.name)
            if reason:
                return reason
            used = p
        else:
            if not absent(p.parent / 'update.task'):
                return 'update_pending'
            used = p.parent  # the updater program sits next to the packages
        if self.busy(used, allow_watchman=False):
            return 'process_reference'
        return 'recent_mtime' if self.changed_inside(p, self.cfg['app_updater_idle_days']) else None

    def scan_app_updater(self):
        if not self.cfg['app_updater']:
            self.event('app_updater', 'scan', 'skipped', reason='disabled')
            return
        caches = self.home / 'Library/Caches'
        apps = [] if absent(caches) else sorted(caches.iterdir())
        for p in [a / SPARKLE / 'Installation' for a in apps] + [self.home / LARK_UPDATE / n for n in ('update.noindex', 'update_downloading')]:
            try:
                if absent(p):
                    continue
            except NotADirectoryError:
                continue  # a plain file in Caches
            except OSError:
                self.event('app_updater', 'scan', 'skipped', 'warning', path=str(p), reason='directory_unreadable')
                continue
            self.inspect('app_updater', dict(path=p))

    def build_cache_reason(self, item):
        p, wt = item['path'], item['worktree']
        if p.is_symlink() or not p.is_dir():
            return 'missing_or_symlink'
        try:
            self.git(wt, 'check-ignore', '-q', str(p.relative_to(wt)))
        except CheckFailed:
            return 'not_ignored'
        cut = self.now - self.cfg['cache_idle_days'] * 86400
        gd = Path(self.git(wt, 'rev-parse', '--absolute-git-dir'))
        birth = getattr(gd.stat(), 'st_birthtime', None)
        last = self.last_reflog_time(gd)
        if birth is None or birth >= cut or last is None or last >= cut:
            return 'recent_git_activity'
        if any(x.lstat().st_mtime >= cut for x in [p] + list(p.iterdir())):
            return 'recent_mtime'
        if any(inside(s, wt) for s in self.sessions) or any(inside(s, wt) or inside(wt, s) for s in self.foreman):
            return 'recent_session_or_foreman'
        if self.busy(wt):
            return 'process_reference'
        if self.dep_links is None:
            return 'dependency_links_unknown'
        if self.borrowed(wt):
            return 'dependencies_borrowed'
        if str(wt) in self.launch_jobs:
            return 'launch_agent_reference'
        if self.git(wt, 'ls-files', '--', str(p.relative_to(wt))):
            return 'tracked_files'
        return self.dep_reason(wt, cut) if p.name in self.dep_dirs else None

    def dep_reason(self, wt, cut):
        deps = [d for d in self.deps.get(wt, []) if d.is_dir() and not d.is_symlink()]
        if any(x.lstat().st_mtime >= cut for d in deps for x in [d] + list(d.iterdir())):
            return 'recent_mtime'
        for n in self.git(wt, 'ls-files', '-m', '-o', '--exclude-standard', '-z').split('\0'):
            try:
                if n and not self.garbage(n) and (wt / n).lstat().st_mtime >= cut:
                    return 'recent_file_change'
            except FileNotFoundError:
                continue
        for d in deps:
            if self.git(wt, 'ls-files', '--', str(d.relative_to(wt))):
                return 'tracked_dependency_files'
        return None

    def dep_usage(self):
        """Dependency folders that are symlinks (another checkout borrows them) and what launchd jobs run."""
        links = []
        for root in dict.fromkeys(present(self.roots + self.managed_roots)):
            for d, dirs, files in self.walk(root):
                keep = []
                for name in dirs:
                    q = Path(d) / name
                    if q.is_symlink():
                        if name in self.link_dirs:
                            links.append((q, q.resolve()))
                    elif name not in self.link_dirs + ('.git', '.venv', '__pycache__'):
                        keep.append(name)
                dirs[:] = keep
        jobs = []
        agents = self.home / 'Library/LaunchAgents'
        for f in sorted(agents.glob('*.plist')) if agents.is_dir() else []:
            try:
                jobs.append(repr(plistlib.loads(f.read_bytes())))
            except Exception:
                jobs.append(f.read_text(errors='replace'))
        self.dep_links, self.launch_jobs = links, '\n'.join(jobs)

    def task_usage(self):
        """Paths under data_dir that an agent used in the last task_idle_days days: paths in Claude Code tool_use
        inputs and Codex tool-call arguments plus the cwd those calls ran in, paths in the tool calls of Orca's
        Antigravity sessions, and any path in Antigravity's own stores. Tool output doesn't count: directory
        listings mention every task folder."""
        cut = self.now - self.cfg['task_idle_days'] * 86400
        folder = self.data.name + '/'
        reference = re.compile(re.escape(folder) + r'([^\s"\'\\`<>|;:,(){}\[\]*?$]+)')
        parents = {self.cfg['data_dir'] + '/', str(self.data) + '/'}
        refs = set()

        def add_text(text):
            for match in reference.finditer(text):
                refs.add(match.group(1).rstrip('./'))

        def add_cwd(cwd):
            if isinstance(cwd, str):
                cwd = os.path.normpath(os.path.expanduser(cwd))
                refs.update(cwd[len(p):] for p in parents if cwd.startswith(p))

        for stream in self.session_streams(cut, '.codex/archived_sessions'):
            cwd = None
            for line in stream:
                # JSON may escape a name that is not ASCII
                if folder not in line and '\\u' not in line and '"turn_context"' not in line and not any(t in line for t in CALL_TYPES):
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    add_text(line)  # unreadable line: every path in it counts as used
                    continue
                if not isinstance(o, dict):
                    continue
                payload = o.get('payload') if isinstance(o.get('payload'), dict) else {}
                if o.get('type') == 'turn_context':
                    cwd = payload.get('cwd')
                    continue
                stamp = o.get('timestamp')
                when = self.line_time(stamp) if isinstance(stamp, str) else None
                if when is not None and when < cut:
                    continue
                message = o.get('message') if isinstance(o.get('message'), dict) else {}
                calls, here = [], None
                if o.get('type') == 'assistant' and isinstance(message.get('content'), list):
                    calls = [json.dumps(c.get('input'), ensure_ascii=False) for c in message['content']
                             if isinstance(c, dict) and c.get('type') == 'tool_use']
                    here = o.get('cwd')
                elif o.get('type') == 'response_item' and payload.get('type') in CALL_TYPES:
                    calls = [json.dumps([payload.get('arguments'), payload.get('input'), payload.get('action')],
                                        ensure_ascii=False)]
                    here = cwd
                for text in calls:
                    add_text(text)
                if calls:
                    add_cwd(here)
        for value, is_path, paths in agy_inputs(self.home, cut):
            if is_path:  # one path, so nothing after data_dir's name is cut at a space or a bracket
                refs.update(rest for rest in re.findall(r'(?:^|/)' + re.escape(folder) + r'(.+)', os.path.normpath(value)))
            else:
                add_text(value)
            for path in paths:
                add_cwd(path)
        antigravity = self.home / '.gemini/antigravity'
        if antigravity.is_dir():
            for directory, dirs, files in self.walk(antigravity):
                for name in files:
                    file = Path(directory) / name
                    st = file.lstat()
                    if file.is_symlink() or st.st_mtime < cut or st.st_size > 512 * 2**20:
                        continue
                    add_text(file.read_bytes().decode('utf-8', 'ignore'))
        self.task_refs = refs

    def task_used(self, rel):
        return any(r == rel or r.startswith(rel + '/') for r in self.task_refs)

    def task_dir_reason(self, item):
        p = item['path']
        data = self.data
        if p.is_symlink() or not p.is_dir():
            return 'missing_or_symlink'
        rel = p.relative_to(data)
        if not 1 <= len(rel.parts) <= 3 or rel.parts[0] in self.cfg['task_skip'] or rel.parts[0].startswith('.'):
            return 'out_of_scope'
        if self.in_git(p):
            return 'inside_git_worktree'
        cut = self.now - self.cfg['task_idle_days'] * 86400
        newest, kib = p.lstat().st_mtime, 0
        for d, dirs, files in self.walk(p):
            if '.git' in dirs or '.git' in files or {'HEAD', 'objects', 'refs'}.issubset(set(dirs + files)):
                return 'contains_git'
            for name in dirs + files:
                st = (Path(d) / name).lstat()
                newest = max(newest, st.st_mtime)
                kib += st.st_blocks // 2
        if newest >= cut:
            return 'recent_mtime'
        if len(rel.parts) > 1 and kib < self.cfg['task_min_kib']:
            return 'too_small'
        if self.task_used(str(rel)):
            return 'used_by_agent'
        return 'process_reference' if self.busy(p) else None

    def scan_task_dirs(self):
        """One walk per task folder gives newest mtime and size for the folder and its first two levels;
        task_dir_reason then re-checks each unit that looks idle."""
        data = self.data
        if not data.is_dir():
            return
        if self.in_git(data):
            self.event('task_dir', 'scan', 'skipped', 'warning', reason='inside_git_worktree')
            return
        self.task_usage()
        cut = self.now - self.cfg['task_idle_days'] * 86400
        for top in sorted(data.iterdir()):
            if top.name in self.cfg['task_skip'] or top.name.startswith('.') or top.is_symlink() or not top.is_dir():
                continue
            if (top / '.git').exists():
                continue
            stats = collections.defaultdict(lambda: [0.0, 0])
            stats[()][0] = top.lstat().st_mtime
            for d, dirs, files in self.walk(top, 'task_dir'):
                base = Path(d).relative_to(top).parts
                for name in dirs + files:
                    try:
                        st = (Path(d) / name).lstat()
                    except OSError:
                        st = None
                    parts = base + (name,)
                    for n in range(0, min(len(parts), 2) + 1):
                        if n == len(parts) and name not in dirs:
                            continue
                        s = stats[parts[:n]]
                        s[0] = max(s[0], cut + 1 if st is None else st.st_mtime)
                        s[1] += 0 if st is None else st.st_blocks // 2
            if stats[()][0] < cut:
                self.inspect('task_dir', dict(path=top))
                continue
            for key in sorted(k for k in stats if len(k) == 1):
                child = top / key[0]
                if child.is_symlink() or not child.is_dir() or (child / '.git').exists():
                    continue
                if stats[key][0] < cut:
                    if stats[key][1] >= self.cfg['task_min_kib']:
                        self.inspect('task_dir', dict(path=child))
                    continue
                for sub in sorted(k for k in stats if len(k) == 2 and k[0] == key[0]):
                    grand = top / sub[0] / sub[1]
                    if stats[sub][0] < cut and stats[sub][1] >= self.cfg['task_min_kib'] and grand.is_dir() and not grand.is_symlink():
                        self.inspect('task_dir', dict(path=grand))

    def archive_notes(self, p, copy=True):
        """Copy the folder's .md notes to notes_archive_dir/<same relative path> and verify them.
        Raises before copying anything if a different file already sits at an archive path."""
        dest_root = Path(self.cfg['notes_archive_dir']) / p.relative_to(self.data)
        plan = []
        for d, dirs, files in self.walk(p):
            dirs[:] = [x for x in dirs if x not in NOTES_SKIP and not (Path(d) / x).is_symlink()]
            for name in files:
                src = Path(d) / name
                if not name.lower().endswith('.md') or src.is_symlink() or not src.is_file():
                    continue
                dst = dest_root / src.relative_to(p)
                if dst.exists() or dst.is_symlink():
                    if dst.is_symlink() or not dst.is_file() or not filecmp.cmp(src, dst, shallow=False):
                        raise CheckFailed('notes_archive_conflict')
                plan.append((src, dst))
        if copy:
            for src, dst in plan:
                if dst.exists():
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
                    raise CheckFailed('notes_archive_verify')
        return len(plan)

    def docker(self, *args):
        return self.run([self.cfg['docker_bin'], '-H', 'unix://' + self.cfg['docker_socket']] + list(args))

    @staticmethod
    def docker_bytes(text):
        m = re.fullmatch(r'([\d.]+)\s*([kMGT]?B)', text.strip().rstrip('*'))
        if not m:
            raise CheckFailed('docker_size_parse')
        return int(float(m.group(1)) * {'B': 1, 'kB': 1e3, 'MB': 1e6, 'GB': 1e9, 'TB': 1e12}[m.group(2)])

    def docker_cleanup(self, dry_run):
        """Colima's default VM, only when already running: build cache unused for docker_keep_hours and untagged
        images older than that (both regenerable), then fstrim so the host disk file shrinks."""
        c = 'docker'
        if not self.cfg['docker']:
            self.event(c, 'scan', 'skipped', reason='disabled')
            return
        if not Path(self.cfg['docker_socket']).exists():
            self.event(c, 'scan', 'skipped', reason='vm_not_running')
            return
        try:
            self.docker('info', '--format', '{{.ServerVersion}}')
        except CheckFailed:
            self.event(c, 'scan', 'skipped', reason='vm_not_running')
            return
        keep = '%dh' % self.cfg['docker_keep_hours']
        cut = self.now - self.cfg['docker_keep_hours'] * 3600
        try:
            ids = self.docker('ps', '-a', '-q', '--no-trunc').split()
            used = set(self.docker('inspect', '--format', '{{.Image}}', *ids).split()) if ids else set()
            # Image sizes include layers shared with kept images, so only the IDs are planned; the real
            # reclaimed space comes from prune's own report.
            images = []
            for line in self.docker('image', 'ls', '-f', 'dangling=true', '--no-trunc',
                                    '--format', '{{.ID}}\t{{.CreatedAt}}').splitlines():
                image, created = line.split('\t')
                when = datetime.datetime.strptime(created[:25], '%Y-%m-%d %H:%M:%S %z').timestamp()
                if when < cut and image not in used:
                    images.append(image)
            cache = 0
            for line in self.docker('buildx', 'du', '--filter', 'until=' + keep).splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 3 and parts[1] == 'true':
                    cache += self.docker_bytes(parts[2])
            self.run([self.cfg['colima_bin'], 'ssh', '--', 'true'])
        except (CheckFailed, ValueError, IndexError) as e:
            self.event(c, 'plan', 'failed', 'warning', reason=str(e) or type(e).__name__)
            return
        self.counts[c]['images_planned'] = len(images)
        self.event(c, 'plan', 'dry_run' if dry_run else 'planned', images=[i[7:19] for i in images],
                   build_cache_listed_bytes=cache)
        if dry_run:
            return
        for name, args in (('builder_prune', ['builder', 'prune', '-f', '--filter', 'until=' + keep]),
                           ('image_prune', ['image', 'prune', '-f', '--filter', 'until=' + keep])):
            try:
                out = self.docker(*args)
                found = re.findall(r'Total(?: reclaimed space)?:\s*(\S+)', out)
                self.event(c, name, 'succeeded', reclaimed=found[-1] if found else '0B')
            except CheckFailed as e:
                self.event(c, name, 'failed', 'warning', reason=str(e))
        disk = self.cfg['colima_disk']
        try:
            before = int(self.run(['/usr/bin/du', '-sk', disk]).split()[0])
            out = self.run([self.cfg['colima_bin'], 'ssh', '--', 'sudo', 'fstrim', '-v', self.cfg['colima_trim_mount']])
            after = int(self.run(['/usr/bin/du', '-sk', disk]).split()[0])
            self.counts[c]['host_disk_freed_kib'] += before - after
            self.event(c, 'fstrim', 'succeeded', output=out.strip()[:200], host_kib_before=before, host_kib_after=after)
        except (CheckFailed, ValueError, IndexError) as e:
            self.event(c, 'fstrim', 'failed', 'warning', reason=str(e) or type(e).__name__)

    def inspect_build_caches(self, worktree):
        wt = worktree['path']
        deps = []
        for d, dirs, files in self.walk(wt):
            deps += [Path(d) / x for x in dirs if x in self.dep_dirs and not (Path(d) / x).is_symlink()]
            dirs[:] = [x for x in dirs if x not in self.link_dirs + ('.git', '.venv')]
        self.deps[wt] = deps
        paths = [wt / rel for rel in self.cfg['build_caches'] if (wt / rel).is_dir() and not (wt / rel).is_symlink()]
        for p in paths + [d for d in deps if d not in paths]:
            self.inspect('build_cache', dict(path=p, worktree=wt))

    def reason(self, c, item):
        try:
            return {'worktree': self.worktree_reason, 'pytest_tmpdir': self.pytest_reason,
                    'basetemp': self.basetemp_reason, 'derived_data': self.derived_reason,
                    'app_updater': self.app_updater_reason,
                    'build_cache': self.build_cache_reason, 'task_dir': self.task_dir_reason}[c](item)
        except (CheckFailed, OSError, ValueError) as e:
            return str(e) if isinstance(e, CheckFailed) else 'check_failed:' + type(e).__name__

    def inspect(self, c, item):
        reason = self.reason(c, item)
        fields = {k: str(v) for k, v in item.items() if k != 'common'}
        if reason:
            self.counts[c]['skipped'] += 1
            self.reasons[c][reason.split(':')[0]] += 1
            self.event(c, 'inspect', 'skipped', reason=reason, **fields)
        else:
            self.counts[c]['candidate'] += 1
            self.candidates.append((c, item))
            self.event(c, 'inspect', 'candidate', **fields)
            return True
        return False

    def abandon(self, component, reason, error):
        detail = str(error) if isinstance(error, CheckFailed) else type(error).__name__
        for c, item in self.candidates:
            if c == component:
                self.counts[c]['candidate'] -= 1
                self.event(c, 'recheck', 'skipped', path=str(item['path']), reason=reason)
        self.candidates = [(c, item) for c, item in self.candidates if c != component]
        self.event(component, 'scan', 'skipped', 'warning', reason=reason, detail=detail)

    def scan(self):
        try:
            self.activity()
            self.dep_usage()
            seen = set()
            for repo in self.discover_repos():
                try:
                    common = self.git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir')
                    if common in seen:
                        continue
                    seen.add(common)
                    for item in self.worktrees(repo):
                        if not self.inspect('worktree', item) and not self.managed(item['path']):
                            self.inspect_build_caches(item)
                except (CheckFailed, OSError, ValueError) as e:
                    detail = str(e) if isinstance(e, CheckFailed) else type(e).__name__
                    self.event('worktree', 'scan', 'skipped', repo=str(repo), reason='repository_check_failed', detail=detail)
        except (CheckFailed, OSError, ValueError, TypeError) as e:
            for c in ('worktree', 'build_cache'):
                self.abandon(c, 'activity_or_discovery_check_failed', e)
        try:
            temp = Path(self.run(['/usr/bin/getconf', 'DARWIN_USER_TEMP_DIR']).strip())
            if not temp.is_absolute():
                raise CheckFailed('invalid_temp_root')
            temp = temp.resolve()
            pytest_root = temp / ('pytest-of-' + pwd.getpwuid(os.getuid()).pw_name)
            if pytest_root.is_symlink():
                raise CheckFailed('symlink_pytest_root')
            for p in pytest_root.glob('pytest-*'):
                if re.fullmatch(r'pytest-\d+', p.name):
                    self.inspect('pytest_tmpdir', dict(path=p))
        except (CheckFailed, OSError) as e:
            self.abandon('pytest_tmpdir', 'temp_check_failed', e)
        data = None
        if not self.data:
            for c in ('basetemp', 'task_dir'):
                self.event(c, 'scan', 'skipped', reason='disabled')
        else:
            try:
                # The path as configured: self.data is resolved, which makes a broken symlink look like a deleted folder
                data = present([self.cfg['data_dir']])
                for c in ('basetemp', 'task_dir') if not data else ():
                    self.event(c, 'scan', 'skipped', 'warning', reason='data_dir_missing', path=str(self.data))
            except CheckFailed as e:
                for c in ('basetemp', 'task_dir'):
                    self.abandon(c, 'directory_check_failed', e)
        try:
            for d, dirs, files in self.walk(self.data, 'basetemp') if data else ():
                dirs[:] = [n for n in dirs if n != 'worktrees' and not (Path(d) / n).is_symlink() and n not in ('.git', 'node_modules', '.venv')]
                if Path(d) == self.data:
                    dirs[:] = [n for n in dirs if n not in self.cfg['task_skip'] and not n.startswith('.')]
                for n in list(dirs):
                    if NAME.search(n):
                        if self.inspect('basetemp', dict(path=Path(d) / n)):
                            dirs.remove(n)
        except (CheckFailed, OSError) as e:
            self.abandon('basetemp', 'directory_check_failed', e)
        try:
            for p in (self.home / 'Library/Developer/Xcode/DerivedData').iterdir():
                if p.name == MODULE_CACHE or re.fullmatch(r'.+-[A-Za-z0-9]+', p.name) and (p / 'info.plist').is_file():
                    self.inspect('derived_data', dict(path=p))
        except FileNotFoundError:
            pass
        except OSError as e:
            self.abandon('derived_data', 'directory_check_failed', e)
        try:
            self.scan_app_updater()
        except (CheckFailed, OSError) as e:
            self.abandon('app_updater', 'directory_check_failed', e)
        try:
            if data:
                self.scan_task_dirs()
        except (CheckFailed, OSError, ValueError, TypeError) as e:
            self.abandon('task_dir', 'usage_or_discovery_check_failed', e)

    def prune(self, repo, common, trashed):
        try:
            mappings = {}
            for entry in (common / 'worktrees').iterdir():
                mappings['worktrees/' + entry.name] = str(Path((entry / 'gitdir').read_text().strip()).parent)
            raw = self.run(['/usr/bin/git', '--git-dir', common, 'worktree', 'prune', '--dry-run', '-v']).strip()
            proposed = set()
            for line in raw.splitlines():
                match = re.match(r'^Removing (worktrees/\S+):', line)
                if not match or match[1] not in mappings:
                    raise CheckFailed('prune_parse_failed')
                proposed.add(mappings[match[1]])
            extra, missing = proposed - trashed, trashed - proposed
            # Registrations someone else left behind are pruned too when their directory is
            # already gone from this disk (home or temp dir); anything else, e.g. an
            # unmounted external volume, still blocks the prune.
            stale_ok = all(absent(x) and (inside(x, self.home) or x.startswith(('/private/var/folders/', '/var/folders/')))
                           for x in extra)
            if missing or not stale_ok:
                self.event('worktree', 'prune', 'skipped', 'warning', extra=sorted(extra), missing=sorted(missing))
                return
            self.run(['/usr/bin/git', '--git-dir', common, 'worktree', 'prune'])
            self.event('worktree', 'prune', 'succeeded', repo=str(repo), stale=sorted(extra))
        except (CheckFailed, OSError):
            self.event('worktree', 'prune', 'failed', 'warning', repo=str(repo))

    def roots_report(self):
        """Notify when every code folder is gone, once for the same set of folders. One that is back resets it."""
        if not self.state_dir or not self.roots:
            return
        state = self.state_dir / 'missing-roots.json'
        if not all(absent(r) for r in self.roots):
            # The usual folder too: main() uses it while log_dir is gone together with a root
            for f in (state, usual_log_dir(self.home) / state.name):
                if not absent(f):
                    f.unlink()
            return
        missing = sorted(map(str, self.roots))
        try:
            told = json.loads(state.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            told = None
        if told == missing:
            return
        # Written first: if that fails, nothing is shown, instead of the same notice every day
        state.write_text(json.dumps(missing, ensure_ascii=False), encoding='utf-8')
        self.event('worktree', 'roots_report', 'missing', 'warning', paths=missing)
        self.notify('没有找到配置里的代码目录（%s）。已经删除可以忽略，不会重复提醒；如果是搬家了，运行 daily_cleanup.py --repair --run 修复'
                    % '、'.join(Path(p).name for p in missing[:3]))

    def space_report(self):
        """Below low_space_gib free, notify with the biggest dirs and their growth since the last report."""
        free = self.free_bytes() / 2**30
        if free >= self.cfg['low_space_gib']:
            return
        data = self.data
        roots = [p for p in sorted(data.iterdir()) if p.is_dir() and not p.is_symlink()] if data and data.is_dir() else []
        temp = Path(self.run(['/usr/bin/getconf', 'DARWIN_USER_TEMP_DIR']).strip())
        roots += [temp, self.home / '.colima', self.home / 'Library/Developer', self.home / 'Library/Caches',
                  self.home / '.codex', self.home / '.claude']
        # A root around data_dir would count the folders above twice
        roots += [p for p in self.roots if not data or not inside(data, p.resolve())]
        roots += [Path(p) for p in self.cfg['space_extra_roots']]
        sizes = {}
        for p in roots:
            if p.exists() and str(p) not in sizes:
                try:
                    sizes[str(p)] = self.measure(p)
                except (CheckFailed, ValueError, IndexError):
                    continue
        prev = {}
        snapshot = self.state_dir / 'space-snapshot.json' if self.state_dir else None
        if snapshot:
            try:
                prev = json.loads(snapshot.read_text()).get('sizes', {})
            except (OSError, ValueError):
                prev = {}
            snapshot.write_text(json.dumps(dict(at=datetime.datetime.now().isoformat(timespec='seconds'), sizes=sizes)))
        def label(path):
            return '临时目录' if Path(path) == temp else Path(path).name
        top = sorted(sizes.items(), key=lambda x: -x[1])[:4]
        parts = []
        for path, kb in top:
            grow = '' if path not in prev else '，比上次%+.0f' % ((kb - prev[path]) / 1048576)
            parts.append('%s %.0f GiB%s' % (label(path), kb / 1048576, grow))
        self.event('space', 'report', 'low', 'warning', free_gib=round(free, 1),
                   top={label(p): round(kb / 1048576, 1) for p, kb in top})
        self.notify('磁盘只剩 %.0f GiB（低于 %d）。最大：%s。仍对不上账时，检查代码目录是否已从 Spotlight 索引排除'
                    % (free, self.cfg['low_space_gib'], '；'.join(parts)))

    def execute(self, dry_run=False):
        started = time.monotonic()
        for c in COMPONENTS:
            self.event(c, 'run', 'started')
        try:
            self.snapshot()
        except CheckFailed as e:
            self.event('worktree', 'process_control', 'failed', 'error', reason=str(e))
            self.notify('错误：进程检查阳性对照失败，未移动任何目录')
            return 1
        self.scan()
        uses_activity = ('worktree', 'build_cache')
        if not dry_run and any(c in uses_activity for c, item in self.candidates):
            try:
                self.activity()
            except (CheckFailed, OSError, ValueError, TypeError) as e:
                for comp in uses_activity:
                    if any(c == comp for c, item in self.candidates):
                        self.abandon(comp, 'activity_or_discovery_check_failed', e)
        groups = {}
        failures, moved, size = 0, 0, 0
        for c, item in self.candidates:
            p = item['path']
            try:
                size_output = self.run(['/usr/bin/du', '-sk', p]).split()
                if len(size_output) < 2:
                    raise CheckFailed('du_parse')
                kb = int(size_output[0])
                if kb < 0:
                    raise ValueError('negative_size')
                self.counts[c]['candidate_apparent_kib'] += kb
                if dry_run:
                    if c == 'task_dir':
                        try:
                            self.counts[c]['notes_planned'] += self.archive_notes(p, copy=False)
                        except (CheckFailed, OSError) as e:
                            self.event(c, 'archive', 'skipped', 'warning', path=str(p), reason=str(e) or type(e).__name__)
                    continue
                self.snapshot()
                reason = self.reason(c, item)
                if reason:
                    self.event(c, 'recheck', 'skipped', path=str(p), reason=reason)
                    continue
                if c == 'task_dir':
                    try:
                        notes = self.archive_notes(p)
                    except (CheckFailed, OSError) as e:
                        self.event(c, 'archive', 'failed', 'warning', path=str(p), reason=str(e) or type(e).__name__)
                        continue
                    self.event(c, 'archive', 'succeeded', path=str(p), notes=notes)
                try:
                    self.trash(p)
                    if p.exists() or p.is_symlink():
                        raise CheckFailed('trash_path_remains')
                except (CheckFailed, OSError):
                    failures += 1
                    self.counts[c]['trash_failed'] += 1
                    self.event(c, 'trash', 'failed', 'warning', path=str(p))
                    continue
                moved += 1
                size += kb
                self.counts[c]['trashed'] += 1
                self.counts[c]['trashed_apparent_kib'] += kb
                self.event(c, 'trash', 'trashed', **{k: str(v) for k, v in item.items() if k != 'common'}, apparent_kib=kb)
                if c == 'worktree':
                    key = (item['repo'], item['common'])
                    groups.setdefault(key, set()).add(str(p))
            except (CheckFailed, OSError, ValueError, IndexError):
                self.event(c, 'recheck', 'skipped', path=str(p), reason='check_failed')
        try:
            self.docker_cleanup(dry_run)
        except Exception as e:
            self.event('docker', 'run', 'failed', 'warning', reason='unexpected_' + type(e).__name__)
        if not dry_run:
            for (repo, common), paths in groups.items():
                self.prune(repo, common, paths)
            if failures > 0 and moved == 0:
                self.event('worktree', 'run', 'failed', 'error', reason='no_candidates_moved')
                self.notify('错误：trash 全部失败；失败 %d 项' % failures)
            elif moved or failures:
                self.notify('已移入废纸篓 %d 项，表面大小 %.2f GiB；清空废纸篓后才释放。失败 %d 项' % (moved, size / 1048576, failures))
            for component, operation, report in (('worktree', 'roots_report', self.roots_report),
                                                 ('space', 'report', self.space_report)):
                try:
                    report()
                except Exception as e:
                    self.event(component, operation, 'failed', 'warning', reason=type(e).__name__)
        for c in COMPONENTS:
            self.event(c, 'run', 'succeeded', duration_seconds=round(time.monotonic() - started, 3), dry_run=dry_run,
                       counts=dict(self.counts[c]), skip_reasons=dict(self.reasons[c]), size_basis='apparent_du_sk')
        return 0


def run_logged(config, dry_run, log, state_dir=None):
    cleaner = Cleaner(config=config, log=log, state_dir=state_dir)
    try:
        code = cleaner.execute(dry_run)
    except Exception as e:
        cleaner.event('worktree', 'run', 'failed', 'error', reason='unexpected_' + type(e).__name__)
        cleaner.notify('错误：每日清理意外中止，请查看结构化日志')
        return 1
    print(json.dumps(dict(counts=cleaner.counts, skip_reasons=cleaner.reasons, log=log.name), ensure_ascii=False))
    return code


def covered(path, roots):
    path = str(Path(path).resolve()).casefold()  # the disk ignores case
    return any(inside(path, str(Path(r).resolve()).casefold()) for r in roots)


def usual_log_dir(home):
    return Path(str(home) + CONFIG['log_dir'][1:])


def holding(path, cfg):
    """The worktree_roots and data_dir that path is in"""
    return [r for r in cfg['worktree_roots'] + [cfg['data_dir']] if r and covered(path, [r])]


def find_code_roots(cleaner, days=30):
    """Folders holding the main checkouts that agent sessions of the last days worked in. A checkout directly in the
    home folder is a root itself, so the whole home folder never becomes one."""
    home, cut, raw, paths = cleaner.home, cleaner.now - days * 86400, set(), set()
    # Any of them may be missing, on a new Mac all are
    for stream in cleaner.open_sessions([home / x for x in ('.claude/projects', '.codex/sessions', '.codex/archived_sessions')], cut):
        for line in stream:
            if '"cwd"' in line:
                cwds = set(CWD.findall(line)) - raw
                if cwds and not cleaner.old_line(line, cut):
                    raw |= cwds
    for value in raw:
        try:
            paths.update(cleaner.raw_paths(value))
        except (OSError, ValueError, RuntimeError):
            continue  # not a possible path
    for _, _, named in agy_inputs(home, cut):
        paths.update(map(Path, named))
    roots = set()
    for p in {q for p in paths for q in (p,) + tuple(p.parents) if q != home and inside(q, home)}:
        parts = p.relative_to(home).parts
        if parts[0].casefold() == 'library' or any(x.startswith('.') for x in parts):
            continue
        if os.path.isdir(str(p / '.git')) and not cleaner.managed(p):  # a linked worktree has a .git file
            roots.add(p if p.parent == home else p.parent)
    found = []
    for r in sorted(roots, key=lambda r: (len(r.parts), r)):
        if not covered(r, found):
            found.append(r)
    return sorted(found)


def find_job(home, label, warnings):
    """(plist path, label, current content) of the LaunchAgent to write: the one that already runs the cleanup, or a new one"""
    folder, jobs = home / 'Library/LaunchAgents', {}
    for f in sorted(folder.glob('*.plist')) if folder.is_dir() else []:
        try:
            job = plistlib.loads(f.read_bytes())
            jobs[f] = dict(job, ProgramArguments=[str(a) for a in job.get('ProgramArguments', [])])
        except Exception:
            warnings.append('cannot read this LaunchAgent, ignored: %s' % f)
    def runs_cleanup(arg):
        parts = Path(arg).parts[-2:]
        return parts[-1:] in [(n,) for n in JOB_SCRIPTS] or parts in [(n, 'run.sh') for n in JOB_NAMES]

    ours = [f for f, job in jobs.items() if any(map(runs_cleanup, job['ProgramArguments']))]
    warnings += ['this LaunchAgent mentions the cleanup but does not look like it runs it, left alone, please check: %s' % f
                 for f, job in jobs.items() if f not in ours and any(n in a for a in job['ProgramArguments'] for n in JOB_NAMES)]
    labels = [str(jobs[f].get('Label')) for f in ours]
    if label is None and len(ours) > 1:
        raise ConfigError('several LaunchAgents run the cleanup, pick one with --label: ' + ', '.join(labels))
    if label is not None and ours and label not in labels:
        raise ConfigError('the cleanup already has a LaunchAgent, a second one would run it twice. Use its --label: '
                          + ', '.join(labels))
    if label is None and ours:
        path, label = ours[0], jobs[ours[0]].get('Label')
    else:
        label = 'local.mac-ai-disk-cleanup' if label is None else label
        path = next((f for f in ours + list(jobs) if jobs[f].get('Label') == label), folder / (label + '.plist'))
    if not isinstance(label, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', label):
        raise ConfigError('not a usable LaunchAgent label: %r' % (label,))
    if path not in ours and not absent(path):
        raise ConfigError('%s belongs to another job or is a broken symlink. Remove it or use a different --label' % path)
    warnings += ['another LaunchAgent also runs the cleanup: %s' % f for f in ours if f != path]
    return path, label, jobs.get(path, {})


def write_file(path, data, mode):
    """Replace a file in one step, through a symlink if it is one"""
    if path.is_symlink():
        path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.' + path.name, dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.chmod(temp, mode)
        os.replace(temp, str(path))
    except BaseException:
        os.unlink(temp)
        raise


def step(*args, tries=1):
    """A command of --repair, whose error is for a person to read. launchctl bootout can return before the old job is
    really gone, so a bootstrap needs more than one try."""
    for left in reversed(range(tries)):
        try:
            return command(args)
        except CheckFailed as e:
            if not left:
                raise CheckFailed('%s: %s' % (' '.join(map(str, args)), getattr(e, 'output', '') or e)) from e
            time.sleep(1)


def repair(config=None, label=None, apply=False):
    """Set up or fix the config file, run.sh and the LaunchAgent. Nothing is written or started unless apply is true."""
    home, script, warnings = Path.home().resolve(), Path(__file__).resolve(), []
    plist_path, label, job = find_job(home, label, warnings)
    default = Path(str(home) + DEFAULT_CONFIG[1:])
    if config is not None and not config.strip():
        raise ConfigError('--config: the path is empty')
    # The settings the job uses now may be somewhere else. Starting over with defaults would drop what they protect.
    used = re.search(r'(?:^|\0)--config[\0=]([^\0]+)', '\0'.join(job.get('ProgramArguments', [])))
    used = os.path.expanduser(used.group(1)) if used else None
    if used and absent(used):
        warnings.append('the config file of the current LaunchAgent is gone: %s' % used)
    elif used and config is None:
        config = used
    config_path = Path(os.path.abspath(os.path.expanduser(config))) if config else default
    if os.path.realpath(str(config_path)) == os.path.realpath(str(default)):
        config_path = default
    if used and not absent(used) and not absent(default) and os.path.realpath(used) != os.path.realpath(str(default)):
        warnings.append('two config files exist, %s and %s. Used here: %s' % (used, default, config_path))

    creating = absent(config_path)
    settings = original = {} if creating else read_config(config_path)
    cfg = make_config(settings, home)
    log_before = cfg['log_dir']
    short = lambda p: '~/' + str(p.relative_to(home)) if inside(p, home) else str(p)
    found = find_code_roots(Cleaner(home=home, config=settings))
    before = [] if creating else settings.get('worktree_roots', CONFIG['worktree_roots'])
    after = before
    if creating:
        usual = [r for r in ('~/code', '~/Developer', '~/projects') if (home / r[2:]).is_dir()]
        after = [short(r) for r in found] or usual[:1] or CONFIG['worktree_roots']
    else:
        paths = dict(zip(before, cfg['worktree_roots']))
        away = [r for r, p in paths.items() if absent(p) and p.startswith('/Volumes/') and absent(Path(*Path(p).parts[:3]))]
        gone = [r for r, p in paths.items() if absent(p) and r not in away]
        kept = [r for r in before if r not in gone]
        new = [short(r) for r in found if not covered(r, [paths[k] for k in kept])]
        if away:
            warnings.append('kept, the disk is not connected: ' + ', '.join(away))
        if gone and not kept + new:
            warnings.append('no code folder found to replace the missing ones, worktree_roots left as it is: ' + ', '.join(gone))
        elif gone:
            after = kept + new
            warnings.append(
                'removed folders that no longer exist: %s; added folders found in agent sessions: %s. If a removed one moved, '
                'check that its new place is among them' % (', '.join(gone), ', '.join(new)) if new else
                'removed without a replacement; if it moved, add its new place to worktree_roots: ' + ', '.join(gone))
    if after != before:
        settings = dict(settings, worktree_roots=after)
    folders = holding(log_before, cfg)
    if any(absent(r) for r in folders):
        settings = dict(settings, log_dir=CONFIG['log_dir'])
        warnings.append('log_dir was in a folder that is gone, moved from %s to %s' % (log_before, CONFIG['log_dir']))
    cfg = make_config(settings, home)
    folders = sorted(set(folders + holding(log_before, cfg)))
    if cfg['log_dir'] == log_before and folders:
        warnings.append('log_dir is inside %s. If that moves, launchd may not start the job. Better set log_dir to a folder '
                        'outside, such as %s' % (', '.join(folders), CONFIG['log_dir']))

    folder = default.parent
    runner, link, logs = folder / 'run.sh', folder / 'daily_cleanup.py', Path(cfg['log_dir'])
    pinned = link.is_file() and not link.is_symlink()
    if pinned:
        warnings.append('%s is a copy, not a link. It stays and is what runs every day' % link)
    if apply:
        plist = plistlib.dumps(dict(
            Label=label,
            # Always named: a job that lost its config must stop, not go on with the defaults
            ProgramArguments=['/bin/sh', str(runner), '--run', '--config', str(config_path)],
            EnvironmentVariables=dict(HOME=str(home), PATH=JOB_PATH),
            StartCalendarInterval=job.get('StartCalendarInterval') or dict(Hour=4, Minute=0),
            RunAtLoad=False,
            StandardOutPath=str(logs / 'launchd.stdout.log'),
            StandardErrorPath=str(logs / 'launchd.stderr.log'),
        ))
        with tempfile.NamedTemporaryFile(suffix='.plist') as temp:  # checked before anything is changed
            temp.write(plist)
            temp.flush()
            step('/usr/bin/plutil', '-lint', temp.name)
        logs.mkdir(parents=True, exist_ok=True)
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
        if settings != original:
            if not config_path.parent.exists():
                config_path.parent.mkdir(parents=True, mode=0o700)
            write_file(config_path, (json.dumps(settings, ensure_ascii=False, indent=2) + '\n').encode(), 0o600)
        places = ['"$HOME/%s"' % p for p in SCRIPT_PLACES] + ['"$link"']
        if str(script) not in [str(home / p) for p in SCRIPT_PLACES]:
            places.append(shlex.quote(str(script)))
        if runner.is_symlink():
            runner.unlink()  # ours to write, never what it points to
        write_file(runner, RUNNER.replace('@PLACES@', ' \\\n    '.join(places)).encode(), 0o700)
        if not pinned:
            if link.is_symlink():
                link.unlink()
            link.symlink_to(script)
        previous = plist_path.read_bytes() if plist_path.exists() else None
        write_file(plist_path, plist, 0o644)
        domain = 'gui/%d' % os.getuid()
        load = ('/bin/launchctl', 'bootstrap', domain, plist_path)
        try:
            command(['/bin/launchctl', 'bootout', domain + '/' + label])
        except CheckFailed:
            pass  # it was not loaded
        try:
            step(*load, tries=5)
        except CheckFailed as e:
            if previous is None:
                raise
            write_file(plist_path, previous, 0o644)
            try:
                step(*load, tries=5)
            except CheckFailed as again:
                raise CheckFailed('%s; the previous LaunchAgent is back in place but not loaded: %s' % (e, again)) from e
            raise CheckFailed('%s; the previous LaunchAgent is back in place and loaded' % e) from e
    print(json.dumps(dict(
        action='create_config' if creating else 'update_config' if settings != original else 'keep_config', applied=apply,
        config_path=str(config_path), worktree_roots_before=before, worktree_roots_after=after,
        discovered_roots=[short(r) for r in found], log_dir_before=log_before, log_dir_after=cfg['log_dir'],
        missing_data_dir=cfg['data_dir'] if cfg['data_dir'] and absent(cfg['data_dir']) else None,
        runner_path=str(runner), plist_path=str(plist_path), label=label, warnings=warnings), ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument('--config', metavar='FILE.json',
                        help='settings that replace the defaults in CONFIG (default: %s if it exists)' % DEFAULT_CONFIG)
    parser.add_argument('--repair', action='store_true',
                        help='set up or fix the config, run.sh and the LaunchAgent; only a preview without --run')
    parser.add_argument('--label', help='with --repair: which LaunchAgent to write')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--run', action='store_true', help='really clean up')
    mode.add_argument('--dry-run', action='store_true', help='only report (the default)')
    args = parser.parse_args(argv)
    if args.label is not None and not args.repair:
        parser.error('--label only works with --repair')
    if args.repair:
        try:
            return repair(args.config, args.label, args.run)
        except (ConfigError, CheckFailed, OSError) as e:
            print('repair failed: %s' % e, file=sys.stderr)
            return 2 if isinstance(e, ConfigError) else 1
    try:
        config = load_config(args.config) if args.config is not None else load_default_config()
    except ConfigError as e:
        print('config error: %s' % e, file=sys.stderr)
        if args.run:
            Cleaner().notify('错误：每日清理的配置有误，未清理任何东西')
        return 2
    if not args.run:
        # A real open file, because snapshot() proves lsof works by finding it; away from the real log and lock
        with tempfile.NamedTemporaryFile('a', prefix='disk-daily-cleanup-dry-run-', suffix='.jsonl', delete=False,
                                         encoding='utf-8') as log:
            return run_logged(config, True, log)
    logs = Path(config['log_dir'])
    if any(absent(r) for r in holding(logs, config)):
        # Creating it would bring the folder back as an empty shell, and nobody would notice that the real one is gone
        logs = usual_log_dir(Path.home())
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / 'cleanup.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        with (logs / (datetime.date.today().isoformat() + '.jsonl')).open('a', encoding='utf-8') as log:
            return run_logged(config, False, log, logs)


if __name__ == '__main__':
    try:
        exit_code = main()
    except Exception:
        # Log creation/locking can itself fail (for example on a full disk).
        Cleaner().notify('错误：每日清理无法启动或写入日志，未完成清理')
        exit_code = 1
    sys.exit(exit_code)
