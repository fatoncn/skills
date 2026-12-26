#!/usr/bin/env python3
"""Which git worktrees can be cleaned up, and how far. Read-only: it never deletes and never writes to a repository.

usage: worktree_check.py [--days N] [--size] [--json] [--regenerable REGEX]... ROOT...
  ROOT       folders to search for repositories (a repository itself works too)
  --days N   how long a worktree must be idle (default 7)
  --size     also measure real sizes (slower)
  --regenerable REGEX   an ignored path your project recreates (generated code, say); look at what sets it before
             adding one, since every match stops protecting files

Give every folder that holds checkouts: a borrowed node_modules is only noticed when the borrower is under a ROOT.

Verdicts:
  remove     nothing would be lost: clean, pushed, merged, idle, not in use
  deps-only  idle, but holds work (unmerged, unpushed, uncommitted...): only its reinstallable folders may go
  keep       in use, recently active, or something could not be checked

Every blocking reason is listed, not only the first one, so a rule that blocks too much shows up.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DEP_DIRS = ('node_modules', 'Pods', '.next')
# Ignored files that an install, build or test recreates. Any other ignored file may be the only copy (.env, local data).
REGENERABLE = re.compile(
    r'(^|/)(node_modules|\.venv|venv|__pycache__|\.[a-z]+_cache|dist|build|out|\.next|\.turbo|\.expo|coverage|\.cache|'
    r'\.parcel-cache|\.svelte-kit|Pods|\.gradle|DerivedData|[^/]*\.egg-info)(/|$)|(^|/)\.DS_Store$|\.pyc$|\.tsbuildinfo$|'
    r'(^|/)next-env\.d\.ts$|(^|/)\.husky/_(/|$)|(^|/)\.claude/\.cc-writes/|\.watchman-cookie')
NOISE = re.compile(r'(^|/)\.DS_Store$|\.watchman-cookie')
BASES = ('main', 'master', 'develop', 'development', 'dev', 'staging')
IGNORED_PROCESSES = ('watchman',)  # watches every checkout; holding a folder open doesn't mean someone works there
AGY_SESSIONS = 'Library/Application Support/orca/agy-sessions'
KEEP = {'in_use', 'agent_active', 'recent_git', 'recent_edit', 'locked', 'main_or_nested', 'check_failed', 'launch_agent'}


class CheckFailed(Exception):
    pass


def run(args, timeout=120):
    # GIT_OPTIONAL_LOCKS=0: `git status` would otherwise write the index
    try:
        p = subprocess.run([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                           env=dict(os.environ, GIT_OPTIONAL_LOCKS='0'))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CheckFailed(type(e).__name__)
    if p.returncode:
        raise CheckFailed('%s exited %d' % (args[0], p.returncode))
    return p.stdout.decode(errors='replace')


def git(path, *args):
    return run(['git', '-C', path] + list(args)).strip('\n')


def inside(path, parent):
    path, parent = str(path), str(parent).rstrip('/')
    return path == parent or path.startswith(parent + '/')


def real(path):
    return Path(os.path.realpath(os.path.expanduser(str(path))))


def absent(path):
    """True only when nothing at all is there. A broken symlink or an unreadable parent is not absence."""
    try:
        os.lstat(str(path))
    except FileNotFoundError:
        return True
    return False


def walk_error(e):
    """onerror for os.walk, which otherwise skips what it cannot read. A folder deleted meanwhile holds nothing."""
    if not isinstance(e, FileNotFoundError):
        raise CheckFailed('directory_unreadable: %s' % e.filename)


def session_root(root):
    """False when a tool keeps no sessions here, because it is not installed. Anything there but unusable raises."""
    try:
        if absent(root):
            return False
        os.scandir(str(root)).close()
    except OSError as e:
        raise CheckFailed('session_directory_unavailable') from e
    return True


def present(roots):
    """The roots that exist, resolved. A missing one is skipped; one that is there but unusable raises CheckFailed."""
    found = []
    for root in roots:
        root = os.path.expanduser(str(root))
        try:
            if absent(root):
                continue
            os.scandir(root).close()
        except OSError as e:
            raise CheckFailed('root unavailable: %s (%s)' % (root, type(e).__name__))
        found.append(real(root))
    return found


def unescape(raw):
    """Undo JSON string escapes in text that is not valid JSON as a whole"""
    def one(m):
        try:
            return json.loads('"%s"' % m.group())
        except ValueError:
            return m.group()
    return re.sub(r'(?:\\u[0-9a-fA-F]{4})+|\\.', one, raw)


def text_paths(text, home):
    """Absolute and ~/ paths named in a command line, resolved. May return extra ones; those only protect more."""
    text = text.encode('utf-8', 'replace').decode().replace('\0', ' ')
    text = text.replace('${HOME}', '~').replace('$HOME', '~')
    names = {m.group(2) for m in re.finditer(r'(["\'])(~?/.*?)(?=\1)', text)}  # quoted, may hold spaces
    names |= {re.sub(r'\\(.)', r'\1', n)
              for n in re.findall(r'~?/(?:\\.|[^\s"\'\\`<>|;&(){}*?:,=\[\]])*', text)}
    return {os.path.realpath(str(home) + n[1:] if n.startswith('~') else n) for n in names}


def whole_path(value, home):
    """The one path a Path argument holds, resolved, spaces and punctuation included; None when it is relative"""
    value = value.encode('utf-8', 'replace').decode().replace('\0', ' ')
    for name in ('${HOME}', '$HOME', '~'):
        if value == name or value.startswith(name + '/'):
            value = str(home) + value[len(name):]
            break
    return os.path.realpath(value) if value.startswith('/') else None


def unquote(value):
    """A Path argument as the short transcript writes it: a JSON string inside the JSON string, possibly cut off"""
    if not value.startswith('"'):
        return value
    try:
        inner = json.loads(value)
        return inner if isinstance(inner, str) else value
    except ValueError:
        return unescape(value[1:-1] if value.endswith('"') and len(value) > 1 else value[1:])


def agy_inputs(home, cut):
    """What the tool calls of Orca's Antigravity sessions named since cut, as (value, is_path, resolved absolute paths).
    A Path argument is one path; a CommandLine is text to search. Messages and tool output are not used: one `ls` names
    every folder. A line that cannot be read or dated counts as recent, a broken one is searched whole."""
    top = Path(home) / AGY_SESSIONS

    def fail(e):
        raise e
    try:
        if not session_root(top):
            return
        for d, dirs, names in os.walk(str(top), onerror=fail):
            if not d.endswith('/.system_generated/logs'):
                continue
            dirs[:] = []
            logs = [os.path.join(d, n) for n in ('transcript_full.jsonl', 'transcript.jsonl') if n in names]
            log = next((f for f in logs if not os.path.islink(f)), None)
            if log is None or os.stat(log).st_mtime < cut:
                continue
            with open(log, errors='replace') as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                        when = row.get('created_at')
                        when = stamp(when) if isinstance(when, str) else None
                        if when is not None and when < cut:
                            continue
                        values = [(k, c['args'].get(k)) for c in row.get('tool_calls') or [] for k in ('Path', 'CommandLine')]
                    except (ValueError, TypeError, KeyError, AttributeError):
                        text = unescape(line)
                        yield text, False, text_paths(text, home)
                        continue
                    for k, v in values:
                        if not isinstance(v, str):
                            continue
                        if k == 'Path':
                            v = unquote(v)
                            path = whole_path(v, home)
                            yield v, True, {path} if path else set()
                        else:
                            v = unescape(v) if v.startswith('"') else v  # the short transcript quotes values twice
                            yield v, False, text_paths(v, home)
    except OSError as e:
        raise CheckFailed('session_directory_unavailable') from e


class Usage:
    """What is in use right now. Collect once, then ask about any path. Raises CheckFailed when it can't tell."""

    def __init__(self, roots, hours=48, home=None):
        self.home = Path(home or Path.home())
        with ThreadPoolExecutor(2) as pool:
            cwds, links = pool.submit(self.agents, hours), pool.submit(self.dependency_links, roots)
            self.agent_cwds, self.links = cwds.result(), links.result()
        self.jobs = self.launch_agents()
        self.open_paths, self.commands = self.processes()  # last, so it is the freshest

    @staticmethod
    def processes():
        paths, pid, name, pids = [], None, '', set()
        try:
            out = subprocess.run(['lsof', '-nP', '-w', '-Fpcn'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=180).stdout.decode(errors='replace')
        except (OSError, subprocess.TimeoutExpired) as e:
            raise CheckFailed('lsof: ' + type(e).__name__)
        for line in out.splitlines():
            kind, value = line[:1], line[1:]
            if kind == 'p':
                pid = value
                pids.add(value)
            elif kind == 'c':
                name = value
            elif kind == 'n' and value.startswith('/') and name not in IGNORED_PROCESSES and pid != str(os.getpid()):
                paths.append(value)
        if str(os.getpid()) not in pids:  # positive control: an lsof that misses us misses others too
            raise CheckFailed('lsof does not list this process')
        return paths, [c for c in run(['ps', '-axww', '-o', 'command=']).splitlines() if 'worktree_check' not in c]

    def agents(self, hours):
        """Folders Claude Code, Codex and Orca's Antigravity sessions worked in during the last hours, by the time on the line: a long-lived
        session file is written today but still names folders it left weeks ago."""
        cut, found = time.time() - hours * 3600, set()
        for root in (self.home / '.claude/projects', self.home / '.codex/sessions'):
            for d, _, names in os.walk(root, onerror=walk_error) if session_root(root) else ():
                for n in names:
                    f = os.path.join(d, n)
                    if not n.endswith('.jsonl') or os.stat(f).st_mtime < cut:
                        continue
                    with open(f, errors='replace') as stream:
                        for line in stream:
                            if '"cwd"' not in line:
                                continue
                            times = [stamp(t) for t in re.findall(r'"timestamp"\s*:\s*"([^"]+)"', line)]
                            if times and None not in times and max(times) < cut:
                                continue
                            found.update(re.findall(r'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"', line))
        for _, _, paths in agy_inputs(self.home, cut):
            found.update(paths)
        return {str(real(c)) for c in found}

    @staticmethod
    def dependency_links(roots):
        """Dependency folders that are symlinks: some checkouts borrow another one's node_modules"""
        def under(top):
            links = []
            for d, dirs, _ in os.walk(top, onerror=walk_error):
                links += [(os.path.join(d, x), os.path.realpath(os.path.join(d, x))) for x in dirs
                          if x in DEP_DIRS and os.path.islink(os.path.join(d, x))]
                dirs[:] = [x for x in dirs if x not in DEP_DIRS + ('.git', '.venv')]
            return links

        links, tops = [], []
        for root in present(roots):
            for e in os.scandir(root):
                if e.is_symlink() and e.name in DEP_DIRS:
                    links.append((e.path, os.path.realpath(e.path)))
                elif e.is_dir(follow_symlinks=False) and e.name not in DEP_DIRS + ('.git', '.venv'):
                    tops.append(e.path)
        with ThreadPoolExecutor(8) as pool:
            return sum(pool.map(under, tops), links)

    def launch_agents(self):
        folder = self.home / 'Library/LaunchAgents'
        return '\n'.join(run(['plutil', '-p', f]) for f in sorted(folder.glob('*.plist'))) if folder.is_dir() else ''

    def busy(self, path):
        return any(inside(p, path) for p in self.open_paths) or any(str(path) in c for c in self.commands)

    def agent(self, path):
        return any(inside(c, path) for c in self.agent_cwds)

    def borrowed(self, path):
        return any(inside(target, path) and not inside(link, path) for link, target in self.links)


def stamp(value):
    try:
        t = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return t.timestamp() if t.tzinfo else None
    except ValueError:
        return None


def find_worktrees(roots):
    """Linked worktrees of every repository under the roots; main checkouts are never listed"""
    seen, found = set(), {}
    for root in present(roots):
        for d, dirs, names in os.walk(root):
            if '.git' not in dirs and '.git' not in names:
                dirs[:] = [x for x in dirs if x not in DEP_DIRS + ('.venv', '__pycache__')]
                continue
            dirs[:] = [x for x in dirs if x in ('.claude', '.worktrees', 'worktrees')]  # agents nest worktrees here
            try:
                common = git(d, 'rev-parse', '--path-format=absolute', '--git-common-dir')
                if common in seen:
                    continue
                seen.add(common)
                blocks = git(d, 'worktree', 'list', '--porcelain', '-z').split('\0\0')
            except CheckFailed:
                continue
            for block in blocks[1:]:  # git lists the main checkout first
                fields = dict(f.split(' ', 1) if ' ' in f else (f, '') for f in block.split('\0') if f)
                p = fields.get('worktree')
                if p and os.path.isfile(os.path.join(p, '.git')):
                    found[str(real(p))] = dict(repo=d, branch=fields.get('branch', '(detached)').replace('refs/heads/', ''))
    return found


def dep_dirs(path):
    found = []
    for d, dirs, _ in os.walk(path):
        found += [os.path.join(d, x) for x in dirs if x in DEP_DIRS and not os.path.islink(os.path.join(d, x))]
        dirs[:] = [x for x in dirs if x not in DEP_DIRS + ('.git', '.venv')]
    return found


def newest(paths):
    best = 0
    for p in paths:
        try:
            best = max(best, os.lstat(p).st_mtime)
        except FileNotFoundError:
            pass
    return best


def reasons(path, usage, days=7, regenerable=()):
    """Every reason not to remove the worktree"""
    out, cut = [], time.time() - days * 86400
    split = lambda s: [x for x in s.split('\0') if x]
    try:
        gitdir = git(path, 'rev-parse', '--absolute-git-dir')
        if os.path.exists(os.path.join(gitdir, 'locked')):
            out.append('locked')
        tracked = git(path, 'status', '--porcelain', '--untracked-files=no')
        if tracked:
            out.append('uncommitted')
        untracked = [n for n in split(git(path, 'ls-files', '-o', '--exclude-standard', '-z')) if not NOISE.search(n)]
        if untracked:
            out.append('untracked')
        ignored = [n for n in split(git(path, 'ls-files', '-o', '-i', '--exclude-standard', '--directory', '-z'))
                   if not REGENERABLE.search(n) and not any(re.search(x, n) for x in regenerable)]
        if ignored:
            out.append('ignored_files: ' + ', '.join(ignored[:3]))
        if git(path, 'rev-list', '--count', 'HEAD', '--not', '--remotes') != '0':
            out.append('unpushed')
        refs = git(path, 'for-each-ref', '--format=%(refname)', 'refs/remotes').splitlines()
        bases = [r for r in refs if r.split('/', 3)[-1] in BASES]
        if not any(git(path, 'rev-list', '--count', 'HEAD', '^' + r) == '0' for r in bases):
            out.append('unmerged')
        # The last entry's own time: gc rewrites every reflog, so the file's mtime can be today for all of them
        log = Path(gitdir, 'logs/HEAD').read_text(errors='replace').strip().splitlines()
        if log:
            last = int(log[-1].split('\t')[0].split()[-2])
        else:  # reflog expired: the last commit, or the last time HEAD itself was moved
            last = max(int(git(path, 'log', '-1', '--format=%ct')), os.stat(os.path.join(gitdir, 'HEAD')).st_mtime)
        if last >= cut or os.stat(gitdir).st_birthtime >= cut:
            out.append('recent_git')
        changed = split(git(path, 'ls-files', '-m', '-z')) + untracked
        if newest(os.path.join(path, n) for n in changed) >= cut:
            out.append('recent_edit')
        if any('.git' in dirs + names for d, dirs, names in walk_source(path) if d != str(path)):
            out.append('main_or_nested')
    except (CheckFailed, OSError, ValueError, IndexError) as e:
        out.append('check_failed: ' + str(e))
    if usage.busy(path):
        out.append('in_use')
    if usage.agent(path):
        out.append('agent_active')
    if usage.borrowed(path):
        out.append('dependencies_borrowed')
    if str(path) in usage.jobs:
        out.append('launch_agent')
    return out


def walk_source(path):
    for d, dirs, names in os.walk(path, onerror=walk_error):
        yield d, list(dirs), names
        dirs[:] = [x for x in dirs if x not in DEP_DIRS + ('.git', '.venv')]


def removable_deps(path, why, days=7):
    """Reinstallable folders of a worktree that stays: all of them or none, half an install is worse than either"""
    if any(r.split(':')[0] in KEEP or r == 'dependencies_borrowed' for r in why):
        return []
    deps, cut = dep_dirs(path), time.time() - days * 86400
    if newest(q for d in deps for q in [d] + [e.path for e in os.scandir(d)]) >= cut:
        return []
    try:
        for d in deps:
            rel = os.path.relpath(d, path)
            git(path, 'check-ignore', '-q', rel)
            if git(path, 'ls-files', '--', rel):
                return []
    except CheckFailed:
        return []
    return deps


def check(roots, days=7, usage=None, regenerable=()):
    roots = present(roots)
    usage = usage or Usage(roots)

    def one(item):
        path, info = item
        why = reasons(path, usage, days, regenerable)
        deps = removable_deps(path, why, days) if why else []
        return dict(path=path, verdict='remove' if not why else 'deps-only' if deps else 'keep', reasons=why, deps=deps, **info)

    with ThreadPoolExecutor(6) as pool:  # the time goes to git and the disk, not to Python
        return list(pool.map(one, sorted(find_worktrees(roots).items())))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('roots', nargs='+')
    ap.add_argument('--days', type=int, default=7)
    ap.add_argument('--size', action='store_true')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--regenerable', action='append', default=[], metavar='REGEX')
    a = ap.parse_args()
    for root in a.roots:
        if not os.path.lexists(os.path.expanduser(root)):
            print('skipped, does not exist: %s' % root, file=sys.stderr)
    try:
        rows = check(a.roots, a.days, regenerable=a.regenerable)
    except CheckFailed as e:
        sys.exit('cannot tell what is in use, so nothing is safe to remove: %s' % e)
    totals = {}
    if a.size:
        from disk_usage import combine, measure
        targets = {p: r['verdict'] for r in rows for p in ([r['path']] if r['verdict'] == 'remove' else r['deps'])}
        measured = measure(list(targets)) if targets else []
        for v in ('remove', 'deps-only'):
            totals[v] = combine([m for m in measured if targets[m[0]] == v])
    if a.json:
        print(json.dumps(dict(worktrees=rows, sizes=totals), indent=1))
        return
    for v in ('remove', 'deps-only', 'keep'):
        some = [r for r in rows if r['verdict'] == v]
        size = '  frees %.1f GiB (du would say %.1f)' % (totals[v]['freed'] / 2**30, totals[v]['apparent'] / 2**30) if v in totals else ''
        print('\n%s: %d%s' % (v, len(some), size))
        for r in some:
            print('  %s  [%s]  %s' % (r['path'], r['branch'], '; '.join(r['reasons'])))


if __name__ == '__main__':
    main()
