# -*- coding: utf-8 -*-
"""归档库里「手动放入的材料」文件夹:整理时的临时存放处,不是一个人。正常整理完就没了;有文件占用、中途断了会留下。
留下的不当人员,里面的材料归到认得出的那个人,认不出的算未分类;下次整理接着归档。"""
import os

from .library import Library, is_loose, parse_folder
from .util import long_path


def dirs(root):
    try:
        names = sorted(os.listdir(long_path(root)))
    except OSError:
        return []
    return [os.path.join(root, n) for n in names if is_loose(n) and os.path.isdir(long_path(os.path.join(root, n)))]


def files(root, top=False):
    """里面还剩的文件。top:只要直接放在里面的,不含子文件夹(子文件夹是你自己分的,不拆)。"""
    from . import keep
    out = []
    for d in dirs(root):
        for r, ds, fs in os.walk(long_path(d)):
            ds[:] = [] if top else sorted(x for x in ds if x != keep.DIR and not x.startswith(('.', keep.BACKUP_PREFIX)))
            rel = os.path.relpath(r, long_path(d))
            base = d if rel == '.' else os.path.join(d, rel)
            out += [os.path.join(base, f) for f in sorted(fs)
                    if not f.startswith(('~$', '.')) and f not in ('Thumbs.db', 'desktop.ini') and not f.endswith('.tmp')]
    return out


class Whose:
    """一份留下的文件是谁的 → 人员文件夹名,认不出、或里面有几个人的返回 ''。"""

    def __init__(self, root):
        self.lib, self.got = Library(root), {}

    def __call__(self, path):
        if path not in self.got:
            self.got[path] = self._find(path)
        return self.got[path]

    def _find(self, path):
        from . import subject
        s = subject.from_name(path)
        who = {(s['name'], s['code'])} if s and (s['name'] or s['code']) else set()
        if not who and path.lower().endswith(('.xlsx', '.xls', '.xlsm', '.csv')):
            got = subject.from_table(path)
            who = {(n, c) for _f, n, c in got} if got and got != subject.UNKNOWN else set()
        if len(who) != 1:
            return ''
        name, code = next(iter(who))
        have = [f for f in sorted(self.lib.existing) if (parse_folder(f)[1] == code.upper() if code else parse_folder(f)[0] == name)]
        if len(have) == 1:
            return have[0]
        return subject.folder_of(name, code) if name and code and not have else ''


def clean(root):
    """去掉空的「手动放入的材料」,返回里面还剩的文件。"""
    for d in dirs(root):
        for r, _ds, _fs in sorted(os.walk(long_path(d)), key=lambda x: -len(x[0])):
            try:
                if not os.listdir(r):
                    os.rmdir(r)
            except OSError:
                pass
    return files(root)
