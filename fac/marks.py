# -*- coding: utf-8 -*-
"""文件名标明是谁弄的:软件生成的表末尾带「_软件生成」,原件经软件整理过的流水带「_软件整理」,没动过的原始文件不加。
写法和 Case Intel 一致(flowcore/acct_norm)。以前没标的旧表改名接着用(settle),不留新旧两份。"""
import os
import re
import shutil

from .flowcore.acct_norm import MADE, TIDIED, drop_mark
from .util import long_path, unique_path


def _add(name, mark):
    stem, ext = os.path.splitext(drop_mark(name))
    return f'{stem}{mark}{ext}'


def made(name):
    return _add(name, MADE)


def tidied(name):
    return _add(name, TIDIED)


def is_made(name):
    return os.path.splitext(name)[0].endswith(MADE)


def split(name):
    """文件名 → (不带标记的主名, 标记, 扩展名)"""
    stem, ext = os.path.splitext(name)
    m = re.search(f'({MADE}|{TIDIED})$', stem)
    return (stem[:m.start()], m.group(1), ext) if m else (stem, '', ext)


def _is(p):
    return os.path.isfile(long_path(p))


def find(folder, name):
    """生成的表现在叫什么:带标记的优先,没有就找旧版没标的;都没有返回带标记的位置。"""
    new, old = os.path.join(folder, made(name)), os.path.join(folder, drop_mark(name))
    return old if not _is(new) and _is(old) else new


def now(path):
    """记录里的旧路径 → 现在的文件(后来加了标记的也认)。"""
    if _is(path):
        return path
    d, n = os.path.split(path)
    return next((p for p in (os.path.join(d, f(n)) for f in (tidied, made, drop_mark)) if _is(p)), path)


def stems(path):
    """找留底原件用:路径去掉扩展名,带标记和不带标记的两种写法。"""
    d, n = os.path.split(path)
    s, mark, _e = split(n)
    return [os.path.join(d, s)] + ([os.path.join(d, s + mark)] if mark else [])


def _old_tables(root):
    """旧版生成、名字还没标的表。"""
    from . import layout
    from .accounts import MADE as FLOW_TABLES, FLOW_SUB
    from .assets import OUT_NAME as ASSETS
    from .flow_book import COMMON
    from .info_extract import OUT_NAME as INFO
    from .kickdup import REPORT
    from .leads import OUT as LEADS
    from .report import MATRIX
    fixed = {drop_mark(x) for x in (ASSETS, COMMON, INFO, REPORT, LEADS, MATRIX)}
    prefix = (*FLOW_TABLES, '人员往来_')
    dirs = [root] + ([layout.flow_dir(p) for p in layout.people(root)] if layout.in_place(root) else
                     [os.path.join(root, n, FLOW_SUB) for n in sorted(os.listdir(long_path(root)))])
    for d in dict.fromkeys(dirs):
        try:
            names = os.listdir(long_path(d))
        except OSError:
            continue
        for n in names:
            if n.endswith('.xlsx') and not is_made(n) and (n.startswith(prefix) or (d == root and n in fixed)):
                yield os.path.join(d, n)


def settle(root, log=None):
    """旧版生成的表改成带标记的名字。两份都有的(升级后又用旧版跑过),旧的收进「软件记录/旧表」。返回改了几份。"""
    from . import keep
    if not keep.has_ledger(root) and not keep.has(root, '就地整理.json'):
        return 0
    n = 0
    for p in list(_old_tables(root)):
        d, name = os.path.split(p)
        new = os.path.join(d, made(name))
        try:
            if _is(new):
                if name.startswith('人员信息表'):          # 里面可能有你填的备注,重做时合进去再收
                    continue
                shutil.move(long_path(p), long_path(unique_path(keep.folder(root, '旧表'), name)))
            else:
                os.rename(long_path(p), long_path(new))
            n += 1
        except OSError:
            pass                                       # 正打开着:下次再改
    if log and n:
        log(f'软件生成的表名字后面加了「{MADE}」,和原始文件分开({n} 份)。')
    return n
