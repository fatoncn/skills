#!/usr/bin/env python3
"""Sample daily cleanup for a Mac used with AI coding agents. Read daily-cleanup.md first, then adapt CONFIG.

Copy it into one folder with ../scripts/worktree_check.py. Without --run it only logs what it would do.
It moves things to the Trash and never empties it. Whatever cannot be checked stays where it is.
"""
import argparse
import collections
import datetime
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent / 'scripts')]
from worktree_check import CheckFailed, Usage, check, real, reasons, removable_deps, run  # noqa: E402

CONFIG = dict(
    # Every folder that holds checkouts, so borrowed node_modules are noticed
    worktree_roots=['~/code'],
    worktree_idle_days=7,
    # Ignored paths your projects recreate, e.g. r'^src/generated/'. Every match stops protecting files.
    regenerable=[],
    # Folders whose direct children can be rebuilt; a child goes when nothing in it changed for that many days
    stale_children={'~/Library/Developer/Xcode/DerivedData': 14},
    # Docker prune deletes for good, there is no Trash. Turn on only after the user agreed to exactly that.
    docker=False,
    docker_keep_hours=168,
    # Gives freed blocks back to macOS, e.g. ['colima', 'ssh', '--', 'sudo', 'fstrim', '-av']
    docker_trim=[],
    low_space_gib=50,
    log_dir='~/Library/Logs/disk-daily-cleanup',
)
USAGE_MAX_AGE = 60  # seconds; before moving anything, what is in use is looked up again when older than this


def trash(path):
    run(['/usr/bin/trash', path], timeout=1800)


def notify(message):
    subprocess.run(['osascript', '-e', 'on run a', '-e', 'display notification (item 1 of a) with title "Disk cleanup"',
                    '-e', 'end run', message], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Cleanup:
    def __init__(self, config=None, dry_run=True, trash=trash, usage=None):
        self.c = dict(CONFIG, **(config or {}))
        self.dry_run, self.trash = dry_run, trash
        self.roots = [real(r) for r in self.c['worktree_roots']]
        self.new_usage = usage or (lambda: Usage(self.roots))
        self.usage, self.usage_time = None, 0
        self.counts = collections.Counter()
        self.log = Path(self.c['log_dir']).expanduser() / (datetime.date.today().isoformat() + '.jsonl')
        self.log.parent.mkdir(parents=True, exist_ok=True)

    def event(self, operation, status, level='info', **fields):
        self.counts[operation + '.' + status] += 1
        row = dict(time=datetime.datetime.now().astimezone().isoformat(timespec='seconds'), module='disk-daily-cleanup',
                   operation=operation, status=status, level=level, dry_run=self.dry_run, **fields)
        with open(self.log, 'a') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')

    def fresh_usage(self):
        if self.usage is None or time.time() - self.usage_time > USAGE_MAX_AGE:
            self.usage, self.usage_time = self.new_usage(), time.time()
        return self.usage

    def move(self, kind, path, still_ok):
        """still_ok runs right before the move: minutes can pass between the scan and this"""
        if self.dry_run:
            self.event(kind, 'candidate', path=str(path))
            return
        try:
            if not still_ok():
                self.event(kind, 'skipped', path=str(path), reasons=['changed_since_scan'])
                return
            self.trash(path)
            if os.path.lexists(str(path)):
                raise CheckFailed('still there after trash')
            self.event(kind, 'trashed', path=str(path))
        except (CheckFailed, OSError) as e:
            self.event(kind, 'failed', 'warning', path=str(path), error=str(e))

    def worktrees(self):
        days, extra = self.c['worktree_idle_days'], self.c['regenerable']
        for row in check(self.roots, days, self.fresh_usage(), extra):
            path = row['path']
            why = lambda p=path: reasons(p, self.fresh_usage(), days, extra)
            if row['verdict'] == 'remove':
                self.move('worktree', path, lambda: not why())
            elif row['verdict'] == 'deps-only':
                # Checked once for the whole set: after the first folder is gone the set no longer matches itself
                if not self.dry_run and removable_deps(path, why(), days) != row['deps']:
                    self.event('dependencies', 'skipped', path=path, reasons=['changed_since_scan'])
                    continue
                for d in row['deps']:
                    self.move('dependencies', d, lambda: not self.fresh_usage().busy(path))
            else:
                self.event('worktree', 'skipped', path=path, reasons=row['reasons'])

    def stale_reasons(self, path, days):
        out, usage, cut = [], self.fresh_usage(), time.time() - days * 86400

        def fail(e):
            raise e
        try:
            if os.lstat(path).st_mtime >= cut:
                return ['recent']
            for d, dirs, names in os.walk(path, onerror=fail):
                if '.git' in dirs + names:
                    return ['holds_repository']
                if any(os.lstat(os.path.join(d, n)).st_mtime >= cut for n in dirs + names):
                    return ['recent']
        except OSError as e:
            return ['check_failed: ' + type(e).__name__]
        if usage.busy(path) or usage.agent(path):
            out.append('in_use')
        if str(path) in usage.jobs:
            out.append('launch_agent')
        return out

    def stale_children(self):
        for parent, days in self.c['stale_children'].items():
            parent = real(parent)
            if not parent.is_dir():
                continue
            for e in sorted(os.scandir(parent), key=lambda e: e.name):
                if not e.is_dir(follow_symlinks=False):
                    continue
                why = self.stale_reasons(e.path, days)
                if why:
                    self.event('stale_folder', 'skipped', path=e.path, reasons=why)
                else:
                    self.move('stale_folder', e.path, lambda: not self.stale_reasons(e.path, days))

    def docker(self):
        """Old build cache and untagged images only. Volumes, containers and tagged images can hold the only copy."""
        if not self.c['docker']:
            return
        keep = 'until=%dh' % self.c['docker_keep_hours']
        try:
            run(['docker', 'info'])
        except CheckFailed:
            self.event('docker', 'skipped', reasons=['not_running'])  # never start a VM just to clean it
            return
        if self.dry_run:
            self.event('docker', 'candidate', listed=run(['docker', 'system', 'df']).splitlines())
            return
        steps = [['docker', 'builder', 'prune', '-f', '--filter', keep], ['docker', 'image', 'prune', '-f', '--filter', keep]]
        for step in steps + ([self.c['docker_trim']] if self.c['docker_trim'] else []):
            try:
                out = run(step, timeout=1800).strip().splitlines()
                self.event('docker', 'succeeded', command=' '.join(step), output=out[-1:])
            except CheckFailed as e:
                self.event('docker', 'failed', 'warning', command=' '.join(step), error=str(e))

    def execute(self):
        started = time.time()
        self.event('run', 'started')
        failed = False
        for step in (self.worktrees, self.stale_children, self.docker):
            try:
                step()
            except Exception as e:  # one broken step must not stop the others, and must not look like success
                failed = True
                self.event(step.__name__, 'failed', 'error', error='%s: %s' % (type(e).__name__, e))
        free = shutil.disk_usage(str(Path.home())).free / 2 ** 30
        self.event('run', 'failed' if failed else 'succeeded', 'error' if failed else 'info', free_gib=round(free, 1),
                   seconds=round(time.time() - started), counts=dict(self.counts))
        if failed:
            notify('A step failed, see %s' % self.log)
        elif free < self.c['low_space_gib']:
            notify('%.0f GiB free. Emptying the Trash is what frees the space.' % free)
        return 1 if failed else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--run', action='store_true', help='move things to the Trash instead of only logging')
    a = ap.parse_args()
    job = Cleanup(dry_run=not a.run)
    with open(job.log.parent / 'lock', 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit('another run is still going')
        code = job.execute()
    print(json.dumps(dict(job.counts), indent=1), '\nlog:', job.log)
    return code


if __name__ == '__main__':
    sys.exit(main())
