# -*- coding: utf-8 -*-
"""「流水查看」页的数据:读一个人「银行流水」里的全部流水(用识别缓存),跨文件去重后逐笔列出,
附账户汇总和粗筛提示(和账户汇总表的「可疑交易」页同一套规则)。只读,不改动任何文件。"""

import os
from decimal import Decimal

from . import accounts as A
from . import acctmerge as AM


SEEN = '对方在资料里出现过'


class _P:
    """一份流水文件的识别结果。"""
    __slots__ = ('filename', 'res', 'path')

    def __init__(self, filename, view, path):
        self.filename, self.res, self.path = filename, view, path


def person_name(person_dir):
    from .layout import holder_name, in_place
    base = os.path.basename(os.path.normpath(person_dir))
    if os.path.isabs(person_dir) and (in_place(person_dir) or in_place(os.path.dirname(os.path.normpath(person_dir)))):
        return holder_name(person_dir) or base
    return base.split('_')[0] if '_' in base else base


def people_with_flows(lib):
    """归档库里有银行流水的人员 / 企业文件夹名。"""
    from .layout import folders
    return folders(lib)


def load_person(person_dir, cancel=None, step=None):
    """→ {'name', 'records': [...], 'accounts': [...], 'suspicious': [...], 'sus_counts': {...},
          'files': [...], 'total': {...}}。records 已跨文件去重,按日期时间排好。"""
    from .flowcore import quick_tools as QT
    from .layout import flow_dir as _fd, holder_name, in_place
    flow_dir = _fd(person_dir)
    who = person_name(person_dir)
    paths = A.flow_files(flow_dir) if os.path.isdir(flow_dir) else []
    if not paths:
        return {'name': who, 'records': [], 'accounts': [], 'suspicious': [], 'sus_counts': {},
                'files': [], 'total': {}, 'facts': {}}
    mine = in_place(os.path.dirname(os.path.normpath(person_dir))) or in_place(person_dir)
    r = A.summarize(paths, who_name=holder_name(person_dir) if mine else who, step=step, cancel=cancel, person_dir=person_dir, tables=False)
    path_of = {os.path.basename(p): p for p in r['flow_paths']}
    views = [_P(p.filename, p.res, path_of.get(p.filename, '')) for p in r['merged'] if p.res]       # 已经合并过的
    names = {}
    for a in r['accounts']:
        for n in (a.get('account'), a.get('card')):
            if n:
                names[n] = a.get('bank') or ''
    from .fillin import view
    recs = []
    for p in views:
        p.res = view(p.res, r['facts'])[0]
        try:
            bank = QT._bank(p) or ''
        except Exception:
            bank = ''
        for x in p.res.records:
            amt = x.get('amount')
            if amt is None:
                continue
            amt = Decimal(amt)
            own = x.get('own_account') or x.get('own_card') or ''
            recs.append({
                'date': x.get('tx_date') or '', 'time': x.get('tx_time') or '',
                'bank': names.get(own) or bank, 'own': own,
                'dir': '收入' if amt > 0 else ('支出' if amt < 0 else ''),
                'amount': amt, 'balance': x.get('balance_after'),
                'counterpart': x.get('counterpart') or '', 'cp_account': x.get('counterpart_account') or '',
                'remark': ' '.join(t for t in (x.get('remark'), x.get('tx_type'), x.get('channel')) if t),
                'currency': (x.get('raw') or {}).get('currency', '') if isinstance(x.get('raw'), dict) else '',
                'file': p.filename, 'path': p.path, 'row': x.get('row_no') or '', '_src': x})
    note_cols = {}
    for d in recs:
        d['memo'] = memo(d['_src'], note_cols)
    recs.sort(key=lambda d: (d['date'], d['time']))
    sus_keys = {}
    for s in r.get('suspicious') or []:
        sus_keys[(s['file'], s['row'])] = s
    for d in recs:
        s = sus_keys.get((d['file'], d['row']))
        d['flag'] = s['kind'] if s else ''
        d['why'] = s['why'] if s else ''
    from . import flow_tags as FT
    for d in recs:
        d['fx'] = d['_src'].get('_fx') or ''
    FT.annotate(recs, [a.get(k) for a in r['accounts'] for k in ('account', 'card')], [who] + [a.get('name') for a in r['accounts']])
    AM.mark(recs)
    return {'name': who, 'records': recs, 'accounts': r['accounts'], 'likely': r['likely'], 'decided': r['decided'], 'inside': r['inside'], 'maybe_dups': r['maybe_dups'], 'suspicious': r.get('suspicious') or [],
            'sus_counts': r.get('suspicious_counts') or {}, 'files': r['files'], 'total': r['total'],
            'fuzzy_dups': r.get('fuzzy_dups') or [], 'facts': r['facts']}


def memo(x, known=None):
    """看的摘要:摘要 + 原表的附言、备注、用途(识别时只取一列当摘要) + 交易类型、渠道,重复的不写两遍。
    known:列名 → 是不是这类列,几十万笔时不用每次判断。只用来看,判断类型和数据包仍用原来的 remark。"""
    from .fillin import group_of
    known = {} if known is None else known
    parts = [x.get('remark')]
    rows = [x.get('raw')] + list(((x.get('_merge') or {}).get('others') or {}).values())
    for raw in rows:
        for h, v in (raw.items() if isinstance(raw, dict) else ()):
            if h not in known:
                known[h] = group_of(h) == '摘要附言' and h not in ('提示说明', '补全说明')
            if known[h]:
                parts.append(v)
    out = []
    for t in parts + [x.get('tx_type'), x.get('channel')]:
        t = str(t or '').strip()
        if t and t not in ('-', '--', 'nan', 'None') and not any(t in o for o in out):
            out.append(t)
    return ' '.join(out)


def load_group(lib, group, index=None, load=None):
    """几个人、几张卡放在一起(flow_book 的组合),样子和 load_person 一样。"""
    from collections import Counter
    from . import flow_book as FB
    members, lost = FB.load_members(lib, group['members'], load)
    got = FB.merge(members, index)
    return {'name': group['name'], 'records': got['records'], 'accounts': got['accounts'], 'suspicious': [],
            'sus_counts': dict(Counter(x['flag'] for x in got['records'] if x['flag'])), 'files': [], 'total': {}, 'facts': {},
            'group': True, 'lost': lost, 'merged': got}


def filter_records(recs, own='', date_from='', date_to='', direction='', text='', flag='', cptype='', period='', tag='',
                   outside=False):
    """按账户、日期、收付、关键字(对方 / 账号 / 摘要 / 金额)、粗筛类型、对方类型、时段、提示筛选;outside:不看互转和理财往返。"""
    from . import flow_tags as FT
    t = (text or '').strip().lower()
    out = []
    for d in recs:
        if own and d['own'] != own:
            continue
        if date_from and d['date'][:10] < date_from:
            continue
        if date_to and d['date'][:10] > date_to:
            continue
        if direction and d['dir'] != direction:
            continue
        if flag and d['flag'] != flag:
            continue
        if cptype and d['cptype'] != cptype or period and d['period'] != period:
            continue
        if outside and not FT.outside(d):
            continue
        if tag == SEEN and not d.get('seen') or tag and tag != SEEN and tag not in d['tags']:
            continue
        if t and t not in ' '.join((d['counterpart'], d['cp_account'], d['remark'], d.get('memo') or '', f"{abs(d['amount']):.2f}",
                                    d['file'])).lower():
            continue
        out.append(d)
    return out


def totals(recs):
    inc = sum((d['amount'] for d in recs if d['amount'] > 0), Decimal(0))
    out = -sum((d['amount'] for d in recs if d['amount'] < 0), Decimal(0))
    return {'n': len(recs), 'n_in': sum(1 for d in recs if d['amount'] > 0),
            'n_out': sum(1 for d in recs if d['amount'] < 0), 'in': inc, 'out': out, 'net': inc - out}
