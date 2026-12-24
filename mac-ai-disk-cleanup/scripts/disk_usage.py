#!/usr/bin/env python3
"""Real disk usage on APFS, read-only.

du counts every APFS clone in full, and pnpm, `cp -c` and Finder copies are clones, so du can overstate a folder
several times over. This reports, per path and for all paths together:

  apparent   what du shows
  private    space only this file holds; a lower bound of what deleting it frees
  freed      what deleting all the given paths together frees: private space, plus shared space whose every
             clone or hard link is among them

usage: disk_usage.py [--children] [--top N] [--json] PATH...
  --children   measure each direct child of the given paths instead of the paths themselves
"""
import argparse
import ctypes
import json
import os
import stat
import struct
import sys
from multiprocessing import Pool

GIB = 2 ** 30


class AttrList(ctypes.Structure):
    _fields_ = [('bitmapcount', ctypes.c_ushort), ('reserved', ctypes.c_uint16), ('common', ctypes.c_uint32),
                ('vol', ctypes.c_uint32), ('dir', ctypes.c_uint32), ('file', ctypes.c_uint32), ('fork', ctypes.c_uint32)]


# ATTR_CMNEXT_PRIVATESIZE | CLONEID | EXT_FLAGS | CLONE_REFCNT, returned in that order after a 4-byte length
WANTED = AttrList(5, 0, 0, 0, 0, 0, 0x8 | 0x100 | 0x200 | 0x1000)
OPTIONS = 0x1 | 0x20  # FSOPT_NOFOLLOW | FSOPT_ATTR_CMN_EXTENDED
MAY_SHARE_BLOCKS = 0x1
_libc = None


def clone_info(path):
    """(private bytes, clone id, number of clones), or None when the file shares nothing or can't be read"""
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL('libc.dylib', use_errno=True)
    buf = ctypes.create_string_buffer(64)
    if _libc.getattrlist(os.fsencode(path), ctypes.byref(WANTED), buf, 64, OPTIONS) != 0:
        return None
    private, clone_id, flags, clones = struct.unpack_from('<qQQI', buf, 4)
    return (private, clone_id, clones) if flags & MAY_SHARE_BLOCKS and clones > 1 else None


def files(root):
    if not os.path.isdir(root) or os.path.islink(root):
        yield root
        return
    device = os.lstat(root).st_dev
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if same_device(os.path.join(d, x), device)]
        for n in names:
            yield os.path.join(d, n)


def same_device(path, device):
    try:
        return os.lstat(path).st_dev == device
    except OSError:
        return False


def scan(root):
    """apparent, private, and shared groups {key: [members seen, members in all, shared bytes]}"""
    apparent = private = 0
    groups, links = {}, {}
    for p in files(root):
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        size = st.st_blocks * 512
        if st.st_nlink > 1:
            key = ('link', st.st_dev, st.st_ino)
            if key in links:
                links[key][0] += 1
                continue
            links[key] = [1, st.st_nlink, size]
            apparent += size
            continue
        apparent += size
        info = clone_info(p)
        if info is None:
            private += size
            continue
        own, clone_id, clones = info
        own = min(own, size)
        private += own
        g = groups.setdefault(('clone', st.st_dev, clone_id), [0, clones, 0])
        g[0] += 1
        g[2] = max(g[2], size - own)
    groups.update(links)
    return root, apparent, private, groups


def combine(rows):
    apparent = private = 0
    groups = {}
    for _, a, p, gs in rows:
        apparent += a
        private += p
        for key, (seen, total, shared) in gs.items():
            g = groups.setdefault(key, [0, total, 0])
            g[0] += seen
            g[2] = max(g[2], shared)
    freed = private + sum(shared for seen, total, shared in groups.values() if seen >= total)
    return dict(apparent=apparent, private=private, freed=freed)


def measure(paths, jobs=None):
    """[(path, apparent, private, groups)] for every path"""
    paths = [os.path.abspath(os.path.expanduser(p)) for p in paths]
    if len(paths) < 2:
        return [scan(p) for p in paths]
    with Pool(min(jobs or max(2, (os.cpu_count() or 4) // 2), len(paths))) as pool:
        return pool.map(scan, paths, chunksize=1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('paths', nargs='+')
    ap.add_argument('--children', action='store_true')
    ap.add_argument('--top', type=int, default=30)
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()
    paths = [os.path.abspath(os.path.expanduser(p)) for p in a.paths]
    missing = [p for p in paths if not os.path.lexists(p)]
    if missing:
        sys.exit('not found: ' + ', '.join(missing))
    if a.children:
        paths = [e.path for p in paths for e in os.scandir(p) if not e.is_symlink()]
    # a path inside another would be counted twice
    paths = [p for p in dict.fromkeys(paths) if not any(p != q and p.startswith(q.rstrip('/') + '/') for q in paths)]
    rows = measure(paths)
    each = sorted(((r[0], combine([r])) for r in rows), key=lambda x: -x[1]['apparent'])
    total = combine(rows)
    if a.json:
        print(json.dumps(dict(paths=dict(each), total=total)))
        return
    print('%9s %9s %9s  (GiB)' % ('apparent', 'private', 'freed'))
    for p, m in each[:a.top] + [('TOTAL, deleted together', total)]:
        print('%9.2f %9.2f %9.2f  %s' % (m['apparent'] / GIB, m['private'] / GIB, m['freed'] / GIB, p))


if __name__ == '__main__':
    main()
