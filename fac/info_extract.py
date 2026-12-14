# -*- coding: utf-8 -*-
"""涉案信息摘录:从归档库各人的开户信息里摘出姓名、证件号、各银行预留的手机号、住址、工作单位、账号卡号,
写成《涉案信息摘录.xlsx》(放在归档库根目录):

- 按人汇总:每人一行,手机号 / 住址 / 工作单位去重,注明来自哪几家银行
- 逐条明细:每家银行登记的每条开户信息一行,附来源文件和行号,方便核对各家登记的是否一致
- 号码反查:同一个手机号 / 地址 / 工作单位出现在几个人名下的,列出来(发现关系人)

只读开户信息:账户汇总表「文件情况」里记作「交易流水」的文件不读(流水大、又没有这些字段)。
"""

import os
import re

from .accounts import (FLOW_SUB, SUMMARY_PREFIX, UNCLS, _SKIP_DIRS, _is_tidied_path, _read, plan_folder)
from .util import long_path

OUT_NAME = '涉案信息摘录.xlsx'
SHEET_EXTS = ('.xlsx', '.xls', '.xlsm', '.csv', '.txt', '.htm', '.html', '.et')
_MAX = 30 * 1024 * 1024


def _phones(s):
    out = []
    for tok in re.split(r'[、,，;；/\s]+', str(s or '')):
        d = re.sub(r'[^\d-]', '', tok).strip('-')
        digits = d.replace('-', '')
        if len(digits) < 7 or set(digits) == {'0'}:
            continue
        if len(digits) == 13 and digits.startswith('86') and digits[2] == '1':
            digits = digits[2:]
        if len(digits) == 11 and digits[0] == '1':
            d = digits                                  # 手机号去掉分隔符,不同写法算同一个
        if d not in out:
            out.append(d)
    return out


def _clean(s):
    s = re.sub(r'\s+', '', str(s or ''))
    return '' if s in ('-', '--', '无', '/', 'null', 'NULL', 'None', 'nan') else s


def _flow_names(flow_dir):
    """账户汇总表「文件情况」里记作「交易流水」的文件名(这些不用读)。"""
    try:
        names = [f for f in os.listdir(long_path(flow_dir)) if f.startswith(SUMMARY_PREFIX) and f.endswith('.xlsx')]
    except OSError:
        return set()
    if not names:
        return set()
    from openpyxl import load_workbook
    try:
        wb = load_workbook(long_path(os.path.join(flow_dir, names[0])), read_only=True)
        got = {str(r[0]) for r in wb['文件情况'].iter_rows(min_row=2, values_only=True)
               if r and r[0] and r[1] == '交易流水'}
        wb.close()
        return got
    except Exception:
        return set()


def _tables(folder):
    """一个人员文件夹(或未分类)里要看的表格:跳过生成文件、整理过的流水、汇总表里记作流水的。"""
    skip = set()
    for r, dirs, files in os.walk(long_path(folder)):
        if os.path.basename(r) == FLOW_SUB:
            skip |= {os.path.join(r, n) for n in _flow_names(r)}
    out = []
    for r, dirs, files in os.walk(long_path(folder)):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith('.'))
        for f in sorted(files):
            p = os.path.join(r, f)
            if f.startswith(('~$', '.', SUMMARY_PREFIX)) or not f.lower().endswith(SHEET_EXTS) or p in skip:
                continue
            try:
                if os.path.getsize(p) > _MAX:
                    continue
            except OSError:
                continue
            if _is_tidied_path(p):
                continue
            out.append(p)
    return out


def collect(root, log=print, progress=None, cancel=None):
    """返回逐条记录 list[dict]:person(文件夹名)、name、id、bank、branch、account、card、phones、address、
    work、job、open_date、status、file(相对路径)、row。"""
    from .flowcore import statement_parser as SP
    kind, items = plan_folder(root)
    folders = [p for p, sub, _f in items if sub]
    unc = os.path.join(root, UNCLS)
    if kind == 'library' and os.path.isdir(long_path(unc)):
        folders.append(unc)
    if kind != 'library':
        folders = [root]
    jobs = [(d, f) for d in folders for f in _tables(d)]
    recs = []
    for k, (d, path) in enumerate(jobs):
        if cancel is not None and cancel.is_set():
            break
        if progress:
            progress(f'摘录:{os.path.basename(path)}', k, len(jobs))
        b = _read(path)
        if not b:
            continue
        try:
            rows = SP.parse_opening_file(b, os.path.basename(path))
        except Exception:
            rows = []
        person = '' if d == unc else os.path.basename(d) if kind == 'library' else ''
        for r in rows:
            name, pid = _clean(r.get('open_name')), _clean(r.get('open_id')).upper()
            rec = {'person': person, 'name': name, 'id': pid,
                   'bank': _clean(r.get('bank_name')), 'branch': _clean(r.get('branch')),
                   'account': _clean(r.get('account_no')), 'card': _clean(r.get('card_no')),
                   'phones': _phones(r.get('open_phone')), 'address': str(r.get('open_address') or '').strip(),
                   'work': _clean(r.get('open_work_unit')), 'job': _clean(r.get('open_occupation')),
                   'open_date': _clean(r.get('open_date')), 'status': _clean(r.get('account_status')),
                   'file': os.path.relpath(path, root), 'row': r.get('_row') or ''}
            if rec['address'] in ('-', '--', '无', '/'):
                rec['address'] = ''
            if not (name or pid or rec['phones'] or rec['address']):
                continue
            recs.append(rec)
    if progress:
        progress('摘录完成', len(jobs), len(jobs))
    log(f'涉案信息摘录:看了 {len(jobs)} 份表格,摘出 {len(recs)} 条开户信息。')
    return recs


def _who(rec):
    """按人归并的键:人员文件夹;未分类里的按证号,没证号按户名。"""
    if rec['person']:
        return rec['person']
    return f'(未分类){rec["name"]}_{rec["id"]}' if rec['id'] else f'(未分类){rec["name"]}'


def _bank_short(b):
    b = re.sub(r'(股份有限公司|有限责任公司|有限公司)', '', b or '')
    m = re.match(r'(中国[^\s]{2,6}?银行|[^\s]{2,10}?银行|[^\s]{2,10}?信用社|[^\s]{2,10}?合作社)', b)
    return m.group(1) if m else (b[:10] or '?')


def summarize(recs):
    """→ (people rows, reverse rows)。"""
    people = {}
    for r in recs:
        p = people.setdefault(_who(r), {'names': [], 'ids': [], 'banks': [], 'accts': [],
                                        'phones': {}, 'address': {}, 'work': {}, 'job': {}, 'n': 0})
        p['n'] += 1
        bank = _bank_short(r['bank'])
        for key, val in (('names', r['name']), ('ids', r['id']), ('banks', bank)):
            if val and val not in p[key]:
                p[key].append(val)
        for a in (r['account'], r['card']):
            if a and a not in p['accts']:
                p['accts'].append(a)
        for key, vals in (('phones', r['phones']), ('address', [r['address']] if r['address'] else []),
                          ('work', [r['work']] if r['work'] else []), ('job', [r['job']] if r['job'] else [])):
            for v in vals:
                lst = p[key].setdefault(v, [])
                if bank not in lst:
                    lst.append(bank)

    def fmt(d):
        # 登记的银行多的排前面
        return '\n'.join(f'{v}({"、".join(b)})' for v, b in sorted(d.items(), key=lambda kv: -len(kv[1])))
    rows = []
    for who, p in sorted(people.items(), key=lambda kv: (kv[0].startswith('(未分类)'), kv[0])):
        rows.append([who, '、'.join(p['names']), '、'.join(p['ids']), fmt(p['phones']), fmt(p['address']),
                     fmt(p['work']), fmt(p['job']), len(p['banks']), '、'.join(p['banks']), len(p['accts']), p['n']])
    rev = []
    for key, label in (('phones', '手机号 / 电话'), ('address', '地址'), ('work', '工作单位')):
        idx = {}
        for who, p in people.items():
            for v, banks in p[key].items():
                k = re.sub(r'[\s-]', '', v)
                idx.setdefault(k, {'v': v, 'who': {}})['who'].setdefault(who, banks)
        for k, x in sorted(idx.items()):
            if len(x['who']) >= 2:
                rev.append([label, x['v'], len(x['who']),
                            '\n'.join(f'{w}({"、".join(b)})' for w, b in x['who'].items())])
    rev.sort(key=lambda r: (r[0], -r[2]))
    return rows, rev


def write(root, recs, out_path=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from .flowcore import quick_tools as QT
    out_path = out_path or os.path.join(root, OUT_NAME)
    rows, rev = summarize(recs)
    wb = Workbook()
    ws = wb.active
    ws.title = '按人汇总'
    ws.append(['人员 / 企业', '户名', '证件号', '手机号 / 电话(登记的银行)', '地址(登记的银行)',
               '工作单位(登记的银行)', '职业(登记的银行)', '银行数', '银行', '账号卡号数', '开户信息条数'])
    for r in rows:
        ws.append(r)
    QT._style(ws, text_cols={3}, wrap_cols={4, 5, 6, 7, 9}, max_width=60)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical='top', wrap_text=c.column in (4, 5, 6, 7, 9))
    ws.freeze_panes = 'B2'

    wd = wb.create_sheet('逐条明细')
    wd.append(['人员 / 企业', '户名', '证件号', '银行', '开户网点', '账号', '卡号', '手机号 / 电话', '地址',
               '工作单位', '职业', '开户日期', '账户状态', '来源文件', '行号'])
    for r in sorted(recs, key=lambda r: (_who(r).startswith('(未分类)'), _who(r), r['bank'], r['open_date'])):
        wd.append([_who(r), r['name'], r['id'], r['bank'], r['branch'], r['account'], r['card'],
                   '、'.join(r['phones']), r['address'], r['work'], r['job'], r['open_date'], r['status'],
                   r['file'], r['row']])
    QT._style(wd, text_cols={3, 6, 7, 8}, wrap_cols={9}, max_width=50)
    wd.freeze_panes = 'C2'
    if rows:
        wd.auto_filter.ref = wd.dimensions

    wr = wb.create_sheet('号码反查')
    wr.append(['类型', '号码 / 地址 / 单位', '出现在几个人名下', '人员(登记的银行)'])
    for r in rev:
        wr.append(r)
    if not rev:
        wr.append(['', '没有发现同一个手机号、地址或工作单位登记在不同人名下', '', ''])
    QT._style(wr, text_cols={2}, wrap_cols={4}, max_width=60)
    for row in wr.iter_rows(min_row=2):
        row[3].alignment = Alignment(vertical='top', wrap_text=True)
    wr.append([])
    wr.append(['说明:工作单位相同是常见的(同事),手机号、住址相同更值得注意;以开户时银行登记为准,可能已经过时。'])
    wr.cell(wr.max_row, 1).font = Font(color='666666')
    tmp = out_path + '.tmp'
    wb.save(long_path(tmp))
    os.replace(long_path(tmp), long_path(out_path))
    return out_path, len(rows), len(rev)


def run(root, log=print, progress=None, cancel=None):
    """摘录并写表。返回 {'out', 'people', 'records', 'reverse', 'kind': 'extract'}。"""
    recs = collect(root, log, progress, cancel)
    if cancel is not None and cancel.is_set():
        return {'kind': 'extract', 'out': '', 'people': 0, 'records': 0, 'reverse': 0, 'cancelled': True}
    if not recs:
        log('没有读到开户信息(户名、证件号、手机号、地址),没有生成摘录表。')
        return {'kind': 'extract', 'out': '', 'people': 0, 'records': 0, 'reverse': 0}
    out, n, nrev = write(root, recs)
    log(f'已生成:{out}({n} 人,{len(recs)} 条开户信息,号码反查 {nrev} 条)')
    return {'kind': 'extract', 'out': out, 'people': n, 'records': len(recs), 'reverse': nrev}
