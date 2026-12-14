# -*- coding: utf-8 -*-
"""认领「未分类」:读未分类里的开户信息和银行流水,按户名 / 证件号 / 账号卡号认出是谁,
放进那个人的文件夹(和归档时一样的「银行流水」子目录)。

- 开户信息:取户名、证件号码,同一人(证号相同;没证号时户名相同)归到一个文件夹;
- 银行流水:本方账号 / 卡号对得上某人的开户信息(未分类里的或归档库里已有的)→ 放到那个人;
  对不上账号的,流水里写了证件号按证号,只写了户名的按户名(户名在归档库里唯一才并入);
- 一份文件里有几个人的(开户信息列了好几个人、流水里几个账户分属不同的人)不动,列出原因;
- 先出清单(plan),确认后再移动(apply):归档记录跟到新位置,整理过的流水原件一起挪走。
"""

import os
import re
import shutil

from .accounts import FLOW_SUB, ORIG_DIR, UNCLS, _SKIP_DIRS, SUMMARY_PREFIX, _read, _strip_generated
from .library import LEDGER_NAME, Library, parse_folder
from .util import long_path, unique_path

SHEET_EXTS = ('.xlsx', '.xls', '.xlsm', '.csv', '.txt', '.htm', '.html')


def _acct(s):
    from .flowcore import statement_parser as SP
    n = SP._norm_acct(str(s or ''))
    return n if len(n) >= 6 and '*' not in n else ''


def _person_key(name, pid):
    return ('id', pid.upper()) if pid else ('name', name)


def _good_name(n):
    n = (n or '').strip()
    return n if n and 2 <= len(n) <= 40 and not re.search(r'\d{4,}', n) else ''


def _good_id(s):
    s = re.sub(r'\s', '', str(s or '')).upper()
    return s if re.fullmatch(r'\d{17}[\dX]|\d{15}|[0-9A-Z]{18}', s) else ''


def _uncls_files(root):
    unc = os.path.join(root, UNCLS)
    out = []
    for r, dirs, files in os.walk(long_path(unc)):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith('.'))
        for f in sorted(files):
            if f.startswith(('~$', '.', SUMMARY_PREFIX)) or not f.lower().endswith(SHEET_EXTS):
                continue
            out.append(os.path.join(r, f))
    return out


def _library_accounts(root, log):
    """归档库里已有的人:账号 / 卡号 → 人员文件夹(从各人的账户汇总表里读,不重读流水)。"""
    from openpyxl import load_workbook
    acc = {}
    for n in sorted(os.listdir(long_path(root))):
        d = os.path.join(root, n, FLOW_SUB)
        if n == UNCLS or n.startswith('.') or not os.path.isdir(long_path(d)):
            continue
        for f in os.listdir(long_path(d)):
            if not (f.startswith(SUMMARY_PREFIX) and f.endswith('.xlsx')):
                continue
            try:
                wb = load_workbook(long_path(os.path.join(d, f)), read_only=True)
                rows = wb['账户汇总'].iter_rows(values_only=True)
                head = list(next(rows))
                cols = [head.index(k) for k in ('账号', '卡号') if k in head]
                for r in rows:
                    for j in cols:
                        a = _acct(r[j] if j < len(r) else '')
                        if a:
                            acc.setdefault(a, set()).add(n)
                wb.close()
            except Exception as e:
                log(f'  [提示] 读不了 {n} 的账户汇总表:{e}')
    return acc


def plan(root, log=print):
    """返回 {'items': [...], 'left': [...], 'people': {...}}。
    item:{'src', 'rel', 'kind'(银行流水 / 开户信息), 'name', 'id', 'basis', 'folder', 'dest'}
    left:{'rel', 'why'} —— 看过但留在未分类的表格(认不出、或一份里有几个人)。"""
    from .flowcore import quick_tools as QT
    from .flowcore import statement_parser as SP
    files = _uncls_files(root)
    flows, opens, left = [], [], []
    for path in files:
        rel = os.path.relpath(path, root)
        b = _read(path)
        if b is None:
            left.append({'rel': rel, 'why': '读不了(文件太大或被占用)'})
            continue
        try:
            b = _strip_generated(b)
        except Exception:
            pass
        name = os.path.basename(path)
        p = QT.parse_all([(name, b)])[0]
        if p.res and p.res.records:
            own = []
            for o in p.res.meta.get('own_accounts') or []:
                own.append({'accts': {a for a in (_acct(o.get('account')), _acct(o.get('card'))) if a},
                            'name': _good_name(o.get('name')), 'id': _good_id(o.get('id'))})
            flows.append((path, rel, own))
            continue
        try:
            recs = SP.parse_opening_file(b, name)
        except Exception:
            recs = []
        people = {}
        for r in recs:
            n, i = _good_name(r.get('open_name')), _good_id(r.get('open_id'))
            if not (n or i):
                continue
            k = _person_key(n, i)
            x = people.setdefault(k, {'name': n, 'id': i, 'accts': set()})
            x['name'] = x['name'] or n
            for a in (_acct(r.get('account_no')), _acct(r.get('card_no'))):
                if a:
                    x['accts'].add(a)
        if people:
            opens.append((path, rel, people))
        else:
            left.append({'rel': rel, 'why': '不是流水,也没认出开户信息(户名 / 证件号码)'})

    # ---- 人:开户信息里的(证号相同的合并;没证号的同名合并,有证号的同名不合并)----
    persons = {}
    by_acct = {}
    for _p, _r, people in opens:
        for k, x in people.items():
            y = persons.setdefault(k, {'name': x['name'], 'id': x['id'], 'accts': set()})
            y['name'] = y['name'] or x['name']
            y['accts'] |= x['accts']
    # 没证号的人,若同名的有证号的人只有一个,并过去
    named = {}
    for k, y in persons.items():
        if y['id'] and y['name']:
            named.setdefault(y['name'], []).append(k)
    for k in [k for k, y in persons.items() if not y['id']]:
        cands = named.get(persons[k]['name'], [])
        if len(cands) == 1:
            persons[cands[0]]['accts'] |= persons.pop(k)['accts']
    alias = {}
    for k in list(persons):
        if k[0] == 'name' and k[1] in named and len(named[k[1]]) == 1:
            alias[k] = named[k[1]][0]
    for k, y in persons.items():
        for a in y['accts']:
            by_acct.setdefault(a, set()).add(k)

    lib = Library(root)
    lib_acct = _library_accounts(root, log)
    layout_cat = any(os.path.isdir(long_path(os.path.join(root, n, FLOW_SUB)))
                     for n in lib.existing)
    if not lib.existing:
        layout_cat = True
    folder_of = {}

    def folder(k):
        if k not in folder_of:
            y = persons[k]
            want = f'{y["name"]}_{y["id"]}' if y['name'] and y['id'] else (y['name'] or y['id'])
            folder_of[k] = lib.resolve(want)
        return folder_of[k]

    def ensure(name, pid):
        k = _person_key(name, pid)
        k = alias.get(k, k)
        if k not in persons:
            persons[k] = {'name': name, 'id': pid, 'accts': set()}
        return k

    items = []

    def add(path, rel, kind, fold, basis, who):
        dest_dir = os.path.join(root, fold, FLOW_SUB) if layout_cat else os.path.join(root, fold)
        items.append({'src': path, 'rel': rel, 'kind': kind, 'name': who[0], 'id': who[1],
                      'basis': basis, 'folder': fold, 'dest_dir': dest_dir})

    for path, rel, people in opens:
        ks = {alias.get(k, k) for k in people}
        if len(ks) > 1:
            names = '、'.join(sorted({persons[k]['name'] or persons[k]['id'] for k in ks}))
            left.append({'rel': rel, 'why': f'一份开户信息里有几个人({names}),没动;需要的话手动拆分'})
            continue
        k = ks.pop()
        y = persons[k]
        add(path, rel, '开户信息', folder(k),
            '开户信息的户名' + ('、证件号码' if y['id'] else ''), (y['name'], y['id']))

    for path, rel, own in flows:
        accts = {a for o in own for a in o['accts']}
        hits = {k for a in accts for k in by_acct.get(a, ())}
        if len(hits) == 1:
            k = hits.pop()
            add(path, rel, '银行流水', folder(k), '账号 / 卡号对上开户信息', (persons[k]['name'], persons[k]['id']))
            continue
        if len(hits) > 1:
            left.append({'rel': rel, 'why': '流水里的账户分属不同的人(' +
                         '、'.join(persons[k]['name'] or persons[k]['id'] for k in hits) + '),没动'})
            continue
        lf = {f for a in accts for f in lib_acct.get(a, ())}
        if len(lf) == 1:
            f = lf.pop()
            n, c = parse_folder(f)
            add(path, rel, '银行流水', f, '账号 / 卡号对上归档库里这个人已有的流水', (n or f, c))
            continue
        ids = {o['id'] for o in own if o['id']}
        names = {o['name'] for o in own if o['name']}
        if len(ids) == 1:
            pid = ids.pop()
            nm = names.pop() if len(names) == 1 else ''
            k = ensure(nm, pid)
            add(path, rel, '银行流水', folder(k), '流水里写的证件号码', (persons[k]['name'] or nm, pid))
            continue
        if len(names) == 1 and not ids:
            nm = names.pop()
            k = alias.get(('name', nm))
            if k is None and ('name', nm) in persons:
                k = ('name', nm)
            if k is not None:
                add(path, rel, '银行流水', folder(k), '流水里的户名和开户信息相同', (nm, persons[k]['id']))
                continue
            cands = lib.by_name.get(nm, [])
            if len(cands) > 1:
                left.append({'rel': rel, 'why': f'户名「{nm}」在归档库里有 {len(cands)} 个同名的,分不清,没动'})
                continue
            k = ensure(nm, '')
            add(path, rel, '银行流水', folder(k), '流水里的户名', (nm, ''))
            continue
        why = '流水里没写户名 / 证号,账号也对不上任何开户信息' if not names else \
            f'流水里有几个户名({"、".join(sorted(names))}),没动'
        left.append({'rel': rel, 'why': why})
    items.sort(key=lambda x: (x['folder'], x['kind'] != '开户信息', x['rel']))
    return {'items': items, 'left': left, 'lib': lib, 'scanned': len(files)}


def apply(root, the_plan, only=None, log=print):
    """按清单移动。only:只动这些 rel(界面里勾选的)。返回 (移动了几份, 涉及的人员文件夹列表)。"""
    lib = the_plan['lib']
    lib.apply_renames()
    state = lib.current_files()
    by_path = {os.path.normcase(os.path.normpath(st['path'])): rid for rid, st in state.items() if not st['gone']}
    moved, touched = 0, []
    for it in the_plan['items']:
        if only is not None and it['rel'] not in only:
            continue
        src = it['src']
        if not os.path.isfile(long_path(src)):
            continue
        os.makedirs(long_path(it['dest_dir']), exist_ok=True)
        dst = os.path.join(it['dest_dir'], os.path.basename(src))
        if os.path.exists(long_path(dst)):
            dst = unique_path(it['dest_dir'], os.path.basename(src))
        try:
            shutil.move(long_path(src), long_path(dst))
        except OSError as e:
            log(f'  [提示] 移动失败 {it["rel"]}: {e}')
            continue
        moved += 1
        rel_new = os.path.normpath(os.path.relpath(dst, root))
        rid = by_path.get(os.path.normcase(os.path.normpath(it['rel'])))
        if rid:
            lib._append({'type': 'move', 'id': rid, 'path': rel_new, 'folder': it['folder'],
                         'claimed': it['basis']})
        # 整理过的流水:原件留底跟着挪(未分类/流水原件/… → 这个人/银行流水/流水原件/…)
        unc = os.path.join(root, UNCLS)
        orig_rel = os.path.relpath(src, unc)
        for cand in _orig_candidates(unc, orig_rel):
            if os.path.isfile(long_path(cand)):
                od = os.path.join(it['dest_dir'], ORIG_DIR)
                os.makedirs(long_path(od), exist_ok=True)
                try:
                    shutil.move(long_path(cand), long_path(unique_path(od, os.path.basename(cand))))
                except OSError:
                    pass
        log(f'  {it["rel"]} → {rel_new}({it["basis"]})')
        pdir = os.path.join(root, it['folder'])
        if pdir not in touched:
            touched.append(pdir)
    return moved, touched


def _orig_candidates(unc, rel):
    """整理时 csv / xls 转成了 xlsx:原件留底可能是同名的 csv / xls / xlsx。"""
    base = os.path.join(unc, ORIG_DIR, rel)
    stem = os.path.splitext(base)[0]
    return [base] + [stem + e for e in ('.csv', '.xls', '.txt', '.htm', '.html') if stem + e != base]


def run(root, summary=True, tidy=True, log=print, progress=None, cancel=None, monitor=None, only=None,
        the_plan=None):
    """命令行 / 界面用:出清单 → 移动 → 给涉及的人重新清洗(账户汇总 + 流水整理)。"""
    from . import accounts
    pl = the_plan or plan(root, log)
    moved, touched = apply(root, pl, only, log)
    res = {'moved': moved, 'people': len(touched), 'left': pl['left'], 'summaries': [], 'tidied': 0,
           'no_flow': [], 'failed': [], 'cancelled': False, 'kind': 'claim', 'skipped': []}
    log(f'认领未分类:移入 {moved} 份,涉及 {len(touched)} 个人员/企业;留在未分类 {len(pl["left"])} 份表格。')
    if touched and (summary or tidy) and accounts._available():
        items = [(p, FLOW_SUB, True) for p in touched if os.path.isdir(long_path(os.path.join(p, FLOW_SUB)))]
        try:
            got = accounts.clean_many(items, summary=summary, tidy=tidy, log=log, progress=progress,
                                      cancel=cancel, monitor=monitor)
        except accounts.Cancelled:
            res['cancelled'] = True
            return res
        if tidy:
            res['pending'] = accounts.record_pending(root, items, got)
        for g in got.values():
            res['tidied'] += g['tidied']
            res['skipped'].extend(fp for fp, *_ in g['skipped'])
            if g['out']:
                res['summaries'].append(g['out'])
    return res
