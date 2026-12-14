# -*- coding: utf-8 -*-
"""「整理已有文件夹」:先体检,再按勾选一键处理。

体检只看目录、文件名和压缩包里的工作表名,不重读流水,几十个人的归档库几秒钟出结果:
- 是不是本软件的归档库(有「归档记录.jsonl」;或下面各人有「银行流水」的旧版归档库);
  不是 → 'material':当作材料归档(原件先备份),由界面转给「开始归档」;
- 归档库里还没做完的事:
  sync      你手动挪动 / 改名 / 删除的文件,归档记录还没跟上
  pending   跳过 / 没整理成的大流水(待整理清单)
  untidied  流水还没清洗(手工放进来的、以前版本没清洗的)
  pivot     透视表是旧版(没有收支笔数、差额、原表全部列)
  stale     账户汇总表过期(银行流水文件夹里的文件和汇总表对不上)
  unc_tidy  「未分类」里的表格还没清洗
  claim     「未分类」里的表格可以按开户信息 / 卡号认领(界面先列清单再移动)
  pw        密码本放在归档库里
"""

import os

from .accounts import (FLOW_SUB, SUMMARY_PREFIX, UNCLS, _is_tidied_path, flow_files, load_pending,
                       plan_folder)
from .library import LEDGER_NAME, Library
from .util import long_path

KEYS = ('regroup', 'sync', 'pending', 'untidied', 'pivot', 'stale', 'unc_tidy', 'claim')
DEFAULT_ON = {'regroup', 'sync', 'pending', 'untidied', 'pivot', 'stale', 'unc_tidy'}     # 认领要先看清单,默认不勾


def _ledger_root(path):
    path = os.path.normpath(path)
    for d in (path, os.path.dirname(path), os.path.dirname(os.path.dirname(path))):
        if d and os.path.isfile(long_path(os.path.join(d, LEDGER_NAME))):
            return d
    return ''


def _summary_files(flow_dir):
    """账户汇总表里「文件情况」页列着的文件名;没有汇总表返回 None。"""
    try:
        names = [f for f in os.listdir(long_path(flow_dir))
                 if f.startswith(SUMMARY_PREFIX) and f.endswith('.xlsx')]
    except OSError:
        return None
    if not names:
        return None
    from openpyxl import load_workbook
    try:
        wb = load_workbook(long_path(os.path.join(flow_dir, names[0])), read_only=True)
        rows = wb['文件情况'].iter_rows(min_row=2, values_only=True)
        got = {}
        for r in rows:
            if r and r[0]:
                got[str(r[0])] = str(r[1] or '')
        wb.close()
        return got
    except Exception:
        return {}


def _sync_counts(root):
    """归档记录里有、原位置找不到的文件数(你挪动 / 改名 / 删除了)。手动放进来的不算:同步也只登记不移动。"""
    lib = Library(root)
    state = lib.current_files()
    return sum(1 for st in state.values()
               if not st['gone'] and not os.path.isfile(long_path(os.path.join(root, st['path']))))


def inspect(path, pw_path='', log=None):
    """体检。返回 {'kind', 'root', 'people', 'items': [{key, n, title, detail, on}], 'files': {...}}。
    kind:'library' 本软件的归档库(或其中某个人)/ 'material' 当作材料归档 / 'missing' 不存在。"""
    path = os.path.normpath(path or '')
    if not path or not os.path.isdir(long_path(path)):
        return {'kind': 'missing', 'root': path, 'people': 0, 'items': [], 'files': {}}
    root = _ledger_root(path)
    if root and root != path:
        # 选的是归档库里的某个人(或他的「银行流水」):只看这个人
        kind, items = plan_folder(path)
        persons = [it[0] for it in items if it[1]]
    else:
        kind, items = plan_folder(path)
        if kind != 'library' and not root:
            return {'kind': 'material', 'root': path, 'people': 0, 'items': [], 'files': {}}
        root = path
        persons = [it[0] for it in items if it[1]]
    files = {k: [] for k in KEYS}
    stale = []
    pend = {os.path.normcase(e['path']): e for e in load_pending(root)}
    from . import pivot as PV
    for pdir in persons:
        fd = os.path.join(pdir, FLOW_SUB)
        listed = _summary_files(fd)
        flows = flow_files(fd)
        names = {os.path.basename(f) for f in flows}
        if flows and (listed is None or set(listed) != names):
            stale.append(pdir)
        for f in flows:
            nc = os.path.normcase(f)
            if nc in pend:
                files['pending'].append(f)
            elif _is_tidied_path(f):
                if not PV.pivot_is_current(long_path(f)):
                    files['pivot'].append(f)
            else:
                # 汇总表里记着是流水的,或汇总表里还没有的(新放进来的,可能是流水);开户信息、认不出的不算
                if (listed or {}).get(os.path.basename(f), '交易流水') == '交易流水':
                    files['untidied'].append(f)
    unc = os.path.join(root, UNCLS)
    if (not persons or root == path) and os.path.isdir(long_path(unc)):
        from .claim import _uncls_files
        tables = _uncls_files(root)
        for f in tables:
            nc = os.path.normcase(f)
            if nc in pend:
                files['pending'].append(f)
            elif not _is_tidied_path(f) and _maybe_flow(f, len(tables)):
                files['unc_tidy'].append(f)
        files['claim'] = tables
    files['stale'] = stale
    from . import regroup
    only_p = [os.path.join(root, _person_of(root, path))] if root != path else None
    files['regroup'] = regroup.plan(root, only_p)
    if root == path:
        missing = _sync_counts(root)
    else:
        missing = 0
    files['sync'] = missing

    def people_of(lst):
        return len({_person_of(root, f) for f in lst})
    out = []

    def add(key, n, title, detail):
        if n:
            out.append({'key': key, 'n': n, 'title': title, 'detail': detail, 'on': key in DEFAULT_ON})
    rg = files['regroup']
    units = sorted({m['unit'] for m in rg if m['unit']})
    add('regroup', len(rg), '人员文件夹按压缩包 / 单位分了子文件夹,改成按资料类型分',
        f'{people_of([m["src"] for m in rg])} 个人员 / 企业的文件放在'
        + ('「' + '」「'.join(units[:4]) + '」' + (' 等' if len(units) > 4 else '') + '子文件夹里' if units
           else '人员文件夹里,没分类')
        + '(之前选了「按单位建子文件夹」)。改成默认放法:放进 银行流水 / 其他数据 / 疑似空值,'
        '文件名前加【单位】;只挪位置,内容不动,归档记录跟着更新。挪完银行流水会接着清洗')
    add('sync', missing, '同步归档记录',
        f'记录里有、原位置找不到的 {missing} 个(你挪动 / 改名 / 删除了):找回新位置,找不到的记为已删除。'
        '只更新记录,不移动任何文件')
    if files['pending']:
        big = sorted((pend.get(os.path.normcase(f), {}) for f in files['pending']),
                     key=lambda e: -(e.get('rows') or 0))
        tip = '、'.join(f'{os.path.basename(e.get("file", ""))}({(e.get("rows") or 0):,} 笔)' for e in big[:3])
        add('pending', len(files['pending']), '继续整理跳过的大流水',
            f'{tip}{" 等" if len(big) > 3 else ""};整理时显示预计用时,仍可再跳过')
    add('untidied', len(files['untidied']), '流水还没清洗',
        f'{people_of(files["untidied"])} 个人的银行流水里有;手工放进来的、以前版本没清洗的。'
        '加整理页、对手透视、透视表,原件留底在「流水原件」')
    add('pivot', len(files['pivot']), '透视表升级到新版',
        '以前版本做的透视表:换成带收入 / 支出笔数、差额、原表全部列的新版;流水和整理页不动')
    add('stale', len(stale), '账户汇总表过期',
        '银行流水文件夹里的文件和汇总表对不上(有新增、改名或删除):重新生成'
        + ('(' + '、'.join(os.path.basename(p) for p in stale[:4]) + (' 等' if len(stale) > 4 else '') + ')'
           if stale else ''))
    add('unc_tidy', len(files['unc_tidy']), '「未分类」里的表格还没清洗',
        '是流水的加整理页和透视表(不知道是谁,不写账户汇总表);不是流水的不动')
    add('claim', len(files['claim']), '认领「未分类」',
        f'「未分类」里有 {len(files["claim"])} 份表格:按开户信息的户名 / 证件号 / 卡号认出是谁,'
        '放到那个人的「银行流水」 —— 会先列清单给你确认')
    if pw_path:
        from .pipeline import pw_book_risk
        risk = pw_book_risk(pw_path, root)
        if risk:
            out.append({'key': 'pw', 'n': 1, 'title': '密码本放在归档库里', 'detail': risk, 'on': False,
                        'info': True})
    return {'kind': 'library', 'root': root, 'only_person': root != path, 'people': len(persons),
            'items': out, 'files': files}


def _maybe_flow(path, n_tables):
    """「未分类」里的表格是不是流水(开户信息、说明表不算,免得每次体检都报「没清洗」)。
    只读小文件;大文件、或表格太多时不细看,按流水算。"""
    if n_tables > 300:
        return True
    try:
        if os.path.getsize(long_path(path)) > 8 * 1024 * 1024:
            return True
        from .accounts import _read
        from .flowcore import quick_tools as QT
        b = _read(path)
        if b is None:
            return False
        p = QT.parse_all([(os.path.basename(path), b)])[0]
        return bool(p.res and p.res.records)
    except Exception:
        return False


def _person_of(root, f):
    rel = os.path.relpath(f, root)
    return rel.split(os.sep)[0]


def run(scan, keys, summary=True, log=print, progress=None, cancel=None, monitor=None, workers=None):
    """按勾选处理(认领由界面另行先列清单;命令行另调 claim.run)。返回和 run_on_folder 相似的结果。"""
    from . import accounts as A
    root = scan['root']
    keys = set(keys)
    files = scan['files']
    res = {'kind': 'checkup', 'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [], 'cancelled': False,
           'skipped': [], 'synced': None, 'people': 0}
    if 'regroup' in keys and files.get('regroup'):
        from . import regroup
        regroup.apply(root, files['regroup'], log)
        # 挪完重新体检:流水换了位置,接着清洗、重做汇总表
        again = inspect(scan.get('input') or root)
        files = again['files']
        keys |= {'untidied', 'stale'}
    if 'sync' in keys and not scan.get('only_person'):
        st = Library(root, log).sync(cancel)
        res['synced'] = st
        log(f'同步归档记录:挪动 / 改名 {st["moved"]} 个,已删除 {st["gone"]} 个,手动放进来的 {st["unregistered"]} 个。')
    only = set()
    for k in ('pending', 'untidied', 'pivot', 'unc_tidy'):
        if k in keys:
            only |= set(files.get(k) or [])
    stale = set(files.get('stale') or []) if 'stale' in keys else set()
    if not only and not stale:
        return res
    unc = os.path.join(root, UNCLS)
    persons = {}
    for f in only:
        top = os.path.join(root, _person_of(root, f))
        persons[top] = '' if top == unc else FLOW_SUB
    for p in stale:
        persons.setdefault(p, FLOW_SUB)
    # 有流水要整理的人顺带重做汇总表(csv / xls 转成 xlsx 后汇总表里的文件名要跟着改)
    items = [(p, sub, bool(sub)) for p, sub in sorted(persons.items())]
    no_summary = {unc} | ({p for p, sub in persons.items() if sub} if not summary else set())
    res['people'] = sum(1 for p in persons if p != unc)
    log(f'一键处理:{len(only)} 份流水要整理,{len(stale)} 个人的账户汇总表要重做,涉及 {res["people"]} 个人员/企业'
        + ('和「未分类」' if unc in persons else '') + '。')
    try:
        got = A.clean_many(items, summary=True, tidy=bool(only), log=log, progress=progress, cancel=cancel,
                           workers=workers, monitor=monitor, only=only, no_summary=no_summary)
    except A.Cancelled:
        res['cancelled'] = True
        log('已取消。已处理的保留,没做完的没有改动。')
        return res
    res['pending'] = A.record_pending(root, items, got)
    for g in got.values():
        res['tidied'] += g['tidied']
        res['skipped'].extend(fp for fp, *_ in g['skipped'])
        if g['out']:
            res['summaries'].append(g['out'])
        if g['error']:
            res['failed'].append(g['error'])
    log(f'完成:整理流水 {res["tidied"]} 份,账户汇总表 {len(res["summaries"])} 份'
        + (f';{res["pending"]} 份大流水留在待整理清单' if res.get('pending') else '') + '。')
    return res
