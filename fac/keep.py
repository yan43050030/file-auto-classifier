# -*- coding: utf-8 -*-
"""「软件记录」文件夹:软件自己用、平时不用看的东西都收在这里,归档库最外层只留要看的表和人员文件夹。

里面有:日志、归档记录、几个 json、文件名对照表、反馈核对表.csv、原文件备份。
以前的版本直接放在最外层:读的时候两处都认,写之前先把旧的挪进来(settle 一次全收好)。
"""
import os
import shutil

from .util import long_path, unique_path

DIR = '软件记录'
LOGS = '日志'
LEDGER = '归档记录.jsonl'
LOG_PREFIX = '分类日志_'
BACKUP_PREFIX = '原文件备份_'
NAMES = (LEDGER, '待整理流水.json', '流水组合.json', '同一账户.json', '就地整理.json', '文件名对照表.xlsx', '文件名对照表.csv',
         '反馈核对表.csv')


def _is(p):
    return os.path.isfile(long_path(p))


def find(root, name):
    """这个文件现在在哪(还没有的,给出应该放的位置)。"""
    new, old = os.path.join(root, DIR, name), os.path.join(root, name)
    return old if not _is(new) and _is(old) else new


def has(root, name):
    return _is(find(root, name))


def has_ledger(root):
    return has(root, LEDGER)


def folder(root, sub=''):
    d = os.path.join(root, DIR, sub) if sub else os.path.join(root, DIR)
    os.makedirs(long_path(d), exist_ok=True)
    return d


def dest(root, name):
    """要写这个文件:旧位置上的先挪进来,返回新位置。挪不动(正打开着)就仍写在旧位置,不会丢记录。"""
    new, old = os.path.join(folder(root), name), os.path.join(root, name)
    if _is(old):
        try:
            if not _is(new):
                shutil.move(long_path(old), long_path(new))
            elif name == LEDGER:
                _join(new, old)
            else:                              # 又用旧版软件跑过:两份都留着,以这里的为准
                shutil.move(long_path(old), long_path(unique_path(os.path.dirname(new), name)))
        except OSError:
            return new if _is(new) else old
    return new


def _join(new, old):
    """升级后又用旧版软件归档过,最外层多出一份归档记录:这里没有的行接到后面。"""
    with open(long_path(new), encoding='utf-8') as fp:
        text = fp.read()
    have = set(text.splitlines())
    with open(long_path(old), encoding='utf-8') as fp:
        more = [x for x in fp.read().splitlines() if x.strip() and x not in have]
    if more:
        with open(long_path(new), 'a', encoding='utf-8') as fp:
            fp.write(('' if not text or text.endswith('\n') else '\n') + '\n'.join(more) + '\n')
    os.remove(long_path(old))


def log_path(root, name):
    return os.path.join(folder(root, LOGS), name)


def logs(root):
    """全部日志(新旧位置都看)。"""
    out = []
    for d in (os.path.join(root, DIR, LOGS), root):
        try:
            out += [os.path.join(d, f) for f in os.listdir(long_path(d)) if f.startswith(LOG_PREFIX) and f.endswith('.txt')]
        except OSError:
            pass
    return out


def backups(root, prefix=BACKUP_PREFIX):
    """原文件备份文件夹(新旧位置都看),新的在前。"""
    out = []
    for d in (os.path.join(root, DIR), root):
        try:
            out += [os.path.join(d, n) for n in os.listdir(long_path(d))
                    if n.startswith(prefix) and os.path.isdir(long_path(os.path.join(d, n)))]
        except OSError:
            pass
    return sorted(out, key=os.path.basename, reverse=True)


def settle(root, log=None):
    """旧版留在最外层的收进「软件记录」,旧版生成的表名字加上标记。返回收了几项。"""
    n = _collect(root, log)
    from .marks import settle as rename_tables
    try:
        rename_tables(root, log)
    except OSError:
        pass
    return n


def _collect(root, log=None):
    """把最外层旧版留下的日志、备份、记录收进「软件记录」。返回收了几项。"""
    try:
        names = os.listdir(long_path(root))
    except OSError:
        return 0
    n, left = 0, []
    for name in names:
        p = os.path.join(root, name)
        isdir = os.path.isdir(long_path(p))
        try:
            if name in NAMES and not isdir:
                dest(root, name)
            elif name.startswith(LOG_PREFIX) and name.endswith('.txt') and not isdir:
                shutil.move(long_path(p), long_path(unique_path(folder(root, LOGS), name)))
            elif name.startswith(BACKUP_PREFIX) and isdir:
                os.rename(long_path(p), long_path(unique_path(folder(root), name)))      # 不用 move:中途失败会变成复制一半
            else:
                continue
        except OSError:
            pass
        if os.path.exists(long_path(p)):
            left.append(name)
        else:
            n += 1
    if log and n:
        log(f'日志、备份、归档记录这些不用看的 {n} 项已收进「{DIR}」文件夹。')
    if log and left:
        log(f'  [提示] 有 {len(left)} 项没收进「{DIR}」(是不是正打开着?),不影响使用:' + '、'.join(left[:3]))
    return n
