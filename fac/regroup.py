# -*- coding: utf-8 -*-
"""把「按单位建子文件夹」(或只加前缀、不分类)放的人员文件夹,改成默认的「按资料类型分」:

    张三_110…/建设银行反馈/交易明细.xlsx      → 张三_110…/银行流水/【建设银行反馈】交易明细.xlsx
    张三_110…/疑似空值/公安局/回函.pdf        → 张三_110…/疑似空值/【公安局】回函.pdf
    张三_110…/【税务局】纳税记录.pdf(直接放在人员文件夹里)→ 张三_110…/其他数据/【税务局】纳税记录.pdf

文件只挪位置、加【单位】前缀,内容不动;归档记录跟着更新(以后导入的相同文件照样认得出)。
"""

import os
import shutil

from .doctype import CAT_FLOW, CAT_OTHER, detect_category
from .emptyfile import BUCKET_EMPTY
from . import keep
from .library import SPECIAL_FOLDERS, Library
from .util import long_path, unique_path

KEEP = {CAT_FLOW, CAT_OTHER, BUCKET_EMPTY, '重复副本'}


def _person_dirs(root):
    out = []
    try:
        names = sorted(os.listdir(long_path(root)))
    except OSError:
        return out
    for n in names:
        p = os.path.join(root, n)
        if n in SPECIAL_FOLDERS or n.startswith(('.', '原文件备份', '案件数据包')) or not os.path.isdir(long_path(p)):
            continue
        out.append(p)
    return out


def _walk_files(d):
    for r, dirs, files in os.walk(long_path(d)):
        dirs.sort()
        for f in sorted(files):
            if not f.startswith(('~$', '.')) and f not in ('Thumbs.db', 'desktop.ini'):
                yield os.path.join(r, f)


def _named(fname, unit):
    from .unitlabel import from_folder
    label = from_folder(unit)                 # 子文件夹名多半是当初的压缩包名,认得出是哪家才写
    return fname if not label or fname.startswith('【') else f'【{label}】{fname}'


def plan(root, persons=None):
    """返回要挪的文件:[{'src', 'dest_dir', 'name', 'person', 'unit'}]。"""
    moves = []
    from .tidyup import _hand_moved
    lib = Library(root)
    hand = _hand_moved(lib)                # 只动软件自己放的;你建的子文件夹、你挪过的都不动
    ours = {os.path.normcase(os.path.normpath(st['path'])) for rid, st in lib.current_files().items() if not st['gone'] and rid not in hand}
    if not ours:
        return []
    for pdir in persons or _person_dirs(root):
        try:
            entries = sorted(os.listdir(long_path(pdir)))
        except OSError:
            continue
        for n in entries:
            p = os.path.join(pdir, n)
            if os.path.isdir(long_path(p)):
                if n == BUCKET_EMPTY:
                    # 疑似空值/单位/文件 → 疑似空值/【单位】文件
                    for sub in sorted(os.listdir(long_path(p))):
                        sp = os.path.join(p, sub)
                        if os.path.isdir(long_path(sp)):
                            for f in _walk_files(sp):
                                moves.append({'src': f, 'dest_dir': p, 'unit': sub, 'person': pdir,
                                              'name': _named(os.path.basename(f), sub)})
                    continue
                if n in KEEP:
                    continue
                for f in _walk_files(p):          # 单位子文件夹(里面再分的层级一并展平)
                    fname = os.path.basename(f)
                    cat = detect_category(f, fname, n)
                    moves.append({'src': f, 'dest_dir': os.path.join(pdir, cat), 'unit': n, 'person': pdir,
                                  'name': _named(fname, n)})
            elif not n.startswith(('~$', '.')) and n not in ('Thumbs.db', 'desktop.ini'):
                # 直接放在人员文件夹里的(只加前缀 / 不标注来源的放法)
                cat = detect_category(p, n, '')
                moves.append({'src': p, 'dest_dir': os.path.join(pdir, cat), 'unit': '', 'person': pdir,
                              'name': n})
    return [m for m in moves if os.path.normcase(os.path.relpath(m['src'], long_path(root) if m['src'].startswith('\\\\?\\') else root)) in ours]


def apply(root, moves, log=print):
    """按 plan 挪文件、更新归档记录、删掉挪空的单位子文件夹。返回 (挪了几个, 涉及的人员文件夹)。"""
    lib = Library(root) if keep.has_ledger(root) else None
    by_path = {}
    if lib is not None:
        for rid, st in lib.current_files().items():
            if not st['gone']:
                by_path[os.path.normcase(os.path.normpath(st['path']))] = rid
    done, touched = 0, []
    for m in moves:
        src = m['src']
        if not os.path.isfile(long_path(src)):
            continue
        os.makedirs(long_path(m['dest_dir']), exist_ok=True)
        dst = os.path.join(m['dest_dir'], m['name'])
        if os.path.exists(long_path(dst)):
            dst = unique_path(m['dest_dir'], m['name'])
        try:
            shutil.move(long_path(src), long_path(dst))
        except OSError as e:
            log(f'  [提示] 挪动失败 {os.path.relpath(src, root)}: {e}')
            continue
        done += 1
        rid = by_path.get(os.path.normcase(os.path.normpath(os.path.relpath(src, root))))
        if lib is not None and rid:
            lib._append({'type': 'move', 'id': rid, 'path': os.path.normpath(os.path.relpath(dst, root)),
                         'folder': os.path.basename(m['person']), 'regroup': True})
        if m['person'] not in touched:
            touched.append(m['person'])
    # 挪空的单位子文件夹删掉(银行流水 / 其他数据 / 疑似空值本身保留)
    for pdir in touched:
        for r, dirs, files in os.walk(long_path(pdir), topdown=False):
            rp = os.path.normpath(r)
            if rp == os.path.normpath(long_path(pdir)) or os.path.basename(rp) in KEEP and \
                    os.path.dirname(rp) == os.path.normpath(long_path(pdir)):
                continue
            try:
                if not os.listdir(r):
                    os.rmdir(r)
            except OSError:
                pass
    log(f'按资料类型重新放好:挪了 {done} 个文件,涉及 {len(touched)} 个人员 / 企业'
        '(放进 银行流水 / 其他数据 / 疑似空值,文件名前加【单位】;归档记录已更新)。')
    return done, touched
