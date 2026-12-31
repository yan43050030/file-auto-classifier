# -*- coding: utf-8 -*-
"""人员 / 家庭之间往来(按归档库里各人「银行流水」目录的全部流水统计)。

甲方、乙方各选一个人或几个人(一家几口),按名下全部银行卡统计互相转了多少:
  例:张三一家(张三、妻子、儿子)共转给李四一家 100 万元,李四一家转回 120 万元 ——
  分别是谁的哪张卡转到谁的哪张卡、哪个月多少,逐笔列出依据流水,
  每笔附上付款前这张卡的钱从哪来(来源)、收款后这张卡把钱转到哪去(去向)。

与 Case Intel「人员往来」同一套口径:
- 认对方:对方账号是另一方名下的卡(流水里的本方账号 / 卡号、开户信息里的账号)
  > 对方户名是另一方的人(文件夹姓名、开户户名)> 手工补的户名 / 账号;
- 两边的流水都在时,同一笔转账在付款方、收款方流水里各有一条:金额相同、
  日期相差 3 天内的配成一笔,只算一次;只见一边的注明;
- 手续费不算;金额按分计算,原样两位小数,不取整。
"""

import datetime
import os
import re
from collections import defaultdict

from . import notes
from .util import long_path

PREFIX = '人员往来_'
_FEE_MAX_CENTS = 100_00
_TRACE_DAYS = 7          # 来源 / 去向:付款前、收款后几天内
_TRACE_N = 3             # 来源 / 去向:列几笔


def _norm_name(s):
    return re.sub(r'\s+', '', s or '').replace('（', '(').replace('）', ')')


def _yuan(cents):
    sign = '-' if cents < 0 else ''
    c = abs(int(cents))
    return f'{sign}{c // 100}.{c % 100:02d}'


def _fmt(cents):
    y = _yuan(cents)
    neg = y.startswith('-')
    i, d = (y[1:] if neg else y).split('.')
    return f"{'-' if neg else ''}{int(i):,}.{d}"


def _dt(r):
    t = (r.get('tx_time') or '00:00:00')[:8]
    for f in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.datetime.strptime(f"{r['tx_date'][:10]} {t}".strip()[:19], f)
        except ValueError:
            continue
    return datetime.datetime.strptime(r['tx_date'][:10], '%Y-%m-%d')


# ---------- 读一个人的全部流水 ----------

class Person:
    def __init__(self, folder, name):
        self.folder = folder
        self.name = name
        self.names = {_norm_name(name)} if name else set()
        self.nums = {}            # 归一账号 → 账户标签
        self.txs = []             # 交易 dict
        self.files = 0


def load_person(person_dir, log=None):
    """读 <人员>/银行流水 下全部流水(去掉整理页、跨文件去重)和开户信息。"""
    from . import accounts as A
    from .flowcore import quick_tools as QT
    from .flowcore import statement_parser as SP
    from .library import parse_folder
    from .own_account import plain
    folder = os.path.basename(os.path.normpath(person_dir))
    name = parse_folder(folder)[0] or folder
    p = Person(folder, name)
    from .layout import flow_dir as _fd
    flow_dir = _fd(person_dir)
    parsed, opened = [], []
    for path in A.flow_files(flow_dir):
        b = A._read(path)
        if b is None:
            continue
        from . import parse_cache
        fname = os.path.basename(path)
        x = parse_cache.parse_flow(fname, b)
        if x.res:
            A.own_from_header(x)
            parsed.append(x)
            if x.res.meta.get('opening_records'):
                opened.append(x.res.meta['opening_records'])
        else:
            opened.append(parse_cache.parse_opening(fname, b))
    A._unify_own(parsed, opened)
    from . import acctmerge as AM
    decided = AM.for_person(person_dir)
    AM.unite(parsed, decided, name, A._card_accounts(parsed, opened).items())
    AM.combine(parsed, decided=decided)
    p.files = len(parsed)
    for recs in opened:
        for o in recs:
            label = ' '.join(filter(None, [A._bank_of(o.get('bank_name')),
                                           o.get('card_no') or o.get('account_no') or '']))
            for k in ('account_no', 'card_no'):
                n = SP._norm_acct(o.get(k) or '')
                if len(n.strip('*')) >= 6:
                    p.nums.setdefault(n, label)
            if o.get('open_name'):
                p.names.add(_norm_name(o['open_name']))
    for x in parsed:
        own = {o['account']: o for o in x.res.meta.get('own_accounts') or []}
        bank_file = A._bank_of(x.filename)
        cols = notes.columns(x.res.records)
        for r in x.res.records:
            oa = r.get('own_account') or ''
            o = own.get(oa) or {}
            card = o.get('card') or r.get('own_card') or ''
            bank = A._bank_of(o.get('bank') or '') or bank_file or QT._bank(x)
            label = ' '.join(filter(None, [bank, card or oa])) or f'(文件 {x.filename})'
            nums = {SP._norm_acct(n) for n in (plain(oa), card) if n}
            nums = {n for n in nums if len(n.strip('*')) >= 6}
            for n in nums:
                p.nums[n] = label
            if o.get('name'):
                p.names.add(_norm_name(o['name']))
            p.txs.append({
                'who': folder, 'name': name, 'acct': label, 'nums': nums, 'dt': _dt(r),
                'cents': int(round(r['amount'] * 100)), 'balance': r.get('balance_after'),
                'cp_name': (r.get('counterpart') or '').strip(),
                'cp_acct': (r.get('counterpart_account') or '').strip(),
                'memo': ' '.join(dict.fromkeys(filter(None, [r.get('remark'), r.get('tx_type'),
                                                              r.get('channel')])))[:120],
                'note': notes.text(r, cols, kinds=True),
                'file': x.filename, 'row': r.get('row_no'),
            })
    p.txs.sort(key=lambda t: t['dt'])
    if log:
        log(f'  {folder}: {p.files} 份流水,{len(p.txs)} 笔,{len(p.nums)} 个账号')
    return p


# ---------- 两方 ----------

class Side:
    def __init__(self, key):
        self.key = key
        self.people = []
        self.nums = {}            # 归一账号 → (folder 或 None, 显示名)
        self.names = {}           # 归一户名 → (folder 或 None, 显示名)
        self.extra = []

    def label(self):
        return '、'.join([p.name for p in self.people] + self.extra) or '(未选)'


def _split_extra(items):
    from .flowcore import statement_parser as SP
    nums, names = [], []
    for x in items or []:
        for part in re.split(r'[,，;；、\s]+', str(x)):
            part = part.strip()
            if not part:
                continue
            n = SP._norm_acct(part)
            (nums if len(n) >= 6 and n.replace('*', '').isdigit() else names).append(part)
    return nums, names


def _is_fee(t):
    from .flowcore.fundwords import _KW_FEE
    return t['cents'] < 0 and -t['cents'] <= _FEE_MAX_CENTS and any(k in t['memo'] for k in _KW_FEE)


def run(lib_dir, a_folders, b_folders, a_extra=None, b_extra=None, date_from='', date_to='',
        log=None, cancel=None):
    """甲方、乙方之间的往来。a_folders / b_folders:归档库里的人员文件夹名;
    a_extra / b_extra:案内没有的人的户名或账号。返回汇总 dict(见 to_xlsx)。"""
    from .flowcore import statement_parser as SP
    a_folders, b_folders = list(a_folders or []), list(b_folders or [])
    if set(a_folders) & set(b_folders):
        raise ValueError('同一个人不能同时在两方')
    from .layout import dir_of
    sides = {'A': Side('A'), 'B': Side('B')}
    for key, folders, extra in (('A', a_folders, a_extra), ('B', b_folders, b_extra)):
        s = sides[key]
        for f in folders:
            if cancel is not None and cancel.is_set():
                raise InterruptedError
            p = load_person(dir_of(lib_dir, f), log)
            s.people.append(p)
            for n, label in p.nums.items():
                s.nums[n] = (p.folder, p.name)
            for nm in p.names:
                s.names.setdefault(nm, (p.folder, p.name))
        nums, names = _split_extra(extra)
        for n in nums:
            s.nums.setdefault(SP._norm_acct(n), (None, n))
            s.extra.append(n)
        for n in names:
            s.names.setdefault(_norm_name(n), (None, n))
            s.extra.append(n)
    if not (sides['A'].people or sides['A'].extra) or not (sides['B'].people or sides['B'].extra):
        raise ValueError('两方都要至少选一个人(或填户名 / 账号)')
    other = {'A': 'B', 'B': 'A'}
    by_folder = {p.folder: p for s in sides.values() for p in s.people}

    def in_range(t):
        d = t['dt'].strftime('%Y-%m-%d')
        return (not date_from or d >= date_from) and (not date_to or d <= date_to)

    legs = []
    for x, s in sides.items():
        o = sides[other[x]]
        for p in s.people:
            for t in p.txs:
                if not in_range(t) or _is_fee(t):
                    continue
                n = SP._norm_acct(t['cp_acct'])
                hit, basis = None, ''
                if n and n in o.nums:
                    hit = o.nums[n]
                    basis = (f"对方账号 {t['cp_acct']} 属于{hit[1]}" if hit[0]
                             else f"对方账号 {t['cp_acct']}(手工补充)")
                else:
                    nm = _norm_name(t['cp_name'])
                    if nm and nm in o.names:
                        hit = o.names[nm]
                        basis = f"对方户名「{t['cp_name']}」" + ('' if hit[0] else '(手工补充)')
                if hit:
                    legs.append({'t': t, 'side': x, 'who': p.folder, 'name': p.name,
                                 'cp_who': hit[0], 'cp_name': hit[1], 'basis': basis, 'used': False})

    transfers = []
    for d in ('A2B', 'B2A'):
        frm, to = d[0], d[2]
        payer = sorted([g for g in legs if g['side'] == frm and g['t']['cents'] < 0], key=lambda g: g['t']['dt'])
        payee = sorted([g for g in legs if g['side'] == to and g['t']['cents'] > 0], key=lambda g: g['t']['dt'])
        for q in payee:
            best = None
            for pp in payer:
                if pp['used'] or -pp['t']['cents'] != q['t']['cents']:
                    continue
                gap = abs((q['t']['dt'] - pp['t']['dt']).total_seconds())
                if gap > 3 * 86400:
                    continue
                ok_acct = SP._norm_acct(pp['t']['cp_acct']) in q['t']['nums'] or \
                    SP._norm_acct(q['t']['cp_acct']) in pp['t']['nums']
                ok_person = pp['cp_who'] is not None and pp['cp_who'] == q['who'] and \
                    (q['cp_who'] is None or q['cp_who'] == pp['who'])
                if not (ok_acct or ok_person):
                    continue
                score = (0 if ok_acct else 1, gap)
                if best is None or score < best[0]:
                    best = (score, pp)
            if best:
                best[1]['used'] = q['used'] = True
                transfers.append(_transfer(d, best[1], q, by_folder))
        for pp in payer:
            if not pp['used']:
                transfers.append(_transfer(d, pp, None, by_folder))
        for q in payee:
            if not q['used']:
                transfers.append(_transfer(d, None, q, by_folder))
    transfers.sort(key=lambda t: (t['date'], t['time']))
    return _aggregate(sides, transfers)


def _cp_label(t):
    return t['cp_acct'] or '(流水没写对方账号)'


def _trace(person, acct, when, inflow):
    """来源:付款前 N 天内这张卡收到的钱;去向:收款后 N 天内这张卡转出的钱。各列最大的几笔。"""
    if person is None:
        return ''
    lo, hi = (when - datetime.timedelta(days=_TRACE_DAYS), when) if inflow else \
        (when, when + datetime.timedelta(days=_TRACE_DAYS))
    xs = [t for t in person.txs if t['acct'] == acct and lo <= t['dt'] <= hi
          and (t['cents'] > 0 if inflow else t['cents'] < 0)]
    xs.sort(key=lambda t: -abs(t['cents']))
    return ';'.join(f"{t['dt']:%m-%d} {t['cp_name'] or t['memo'] or '(无对方)'} {_fmt(abs(t['cents']))}"
                    for t in xs[:_TRACE_N])


def _transfer(d, p, q, by_folder):
    lead = p or q
    t = lead['t']
    cents = abs(t['cents'])
    memo = ' / '.join(dict.fromkeys(x['t']['note'] for x in (p, q) if x and x['t']['note']))
    from_who = p['who'] if p else q['cp_who']
    to_who = q['who'] if q else p['cp_who']
    from_acct = p['t']['acct'] if p else _cp_label(q['t'])
    to_acct = q['t']['acct'] if q else _cp_label(p['t'])
    return {
        'dir': d, 'cents': cents, 'amount': _yuan(cents),
        'date': t['dt'].strftime('%Y-%m-%d'), 'time': t['dt'].strftime('%H:%M') if (t['dt'].hour or t['dt'].minute) else '',
        'from': p['name'] if p else q['cp_name'], 'from_account': from_acct,
        'to': q['name'] if q else p['cp_name'], 'to_account': to_acct,
        'memo': memo,
        'source': '两边流水都有,已配成一笔' if p and q else ('只见付款方流水' if p else '只见收款方流水'),
        'basis': lead['basis'],
        'payer_tx': p['t'] if p else None, 'payee_tx': q['t'] if q else None,
        # 追来源 / 去向:付款卡此前收到的钱、收款卡此后转走的钱(那张卡的流水在时)
        'trace_in': _trace(by_folder.get(from_who), from_acct, t['dt'], True) if p else '',
        'trace_out': _trace(by_folder.get(to_who), to_acct, t['dt'], False) if q else '',
    }


def _aggregate(sides, transfers):
    tot = {'A2B': [0, 0], 'B2A': [0, 0]}
    by_pp, by_acct = {}, {}
    monthly = defaultdict(lambda: {'A2B': 0, 'B2A': 0})
    for t in transfers:
        d = t['dir']
        tot[d][0] += t['cents']
        tot[d][1] += 1
        monthly[t['date'][:7]][d] += t['cents']
        x = by_pp.setdefault((d, t['from'], t['to']), {'dir': d, 'from': t['from'], 'to': t['to'],
                                                         'cents': 0, 'count': 0})
        x['cents'] += t['cents']
        x['count'] += 1
        k = (d, t['from'], t['from_account'], t['to'], t['to_account'])
        y = by_acct.setdefault(k, {'dir': d, 'from': t['from'], 'from_account': t['from_account'],
                                   'to': t['to'], 'to_account': t['to_account'], 'cents': 0, 'count': 0,
                                   'first': t['date'], 'last': t['date']})
        y['cents'] += t['cents']
        y['count'] += 1
        y['last'] = t['date']

    def fin(xs):
        return [{**{k: v for k, v in x.items() if k != 'cents'}, 'amount': _yuan(x['cents']), 'cents': x['cents']}
                for x in sorted(xs, key=lambda x: (x['dir'], -x['cents']))]
    a, b = sides['A'].label(), sides['B'].label()
    a2b, b2a = tot['A2B'][0], tot['B2A'][0]
    text = (f'{a} → {b}:{_fmt(a2b)} 元({tot["A2B"][1]} 笔);'
            f'{b} → {a}:{_fmt(b2a)} 元({tot["B2A"][1]} 笔);'
            + (f'甲方净转出 {_fmt(a2b - b2a)} 元' if a2b >= b2a else f'甲方净收回 {_fmt(b2a - a2b)} 元'))
    return {
        'a': a, 'b': b,
        'a_people': [(p.folder, p.files, len(p.txs), len(p.nums)) for p in sides['A'].people],
        'b_people': [(p.folder, p.files, len(p.txs), len(p.nums)) for p in sides['B'].people],
        'summary': {'a2b': _yuan(a2b), 'a2b_count': tot['A2B'][1], 'b2a': _yuan(b2a),
                    'b2a_count': tot['B2A'][1], 'net_a_out': _yuan(a2b - b2a), 'text': text},
        'by_person': fin(by_pp.values()), 'by_account': fin(by_acct.values()),
        'monthly': [{'month': m, 'a2b': _yuan(v['A2B']), 'b2a': _yuan(v['B2A'])} for m, v in sorted(monthly.items())],
        'transfers': transfers,
        'paired': sum(1 for t in transfers if t['payer_tx'] and t['payee_tx']),
    }


# ---------- 导出 ----------

def to_xlsx(r, path):
    from decimal import Decimal
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from .flowcore.quick_tools import _num, _style
    D = {'A2B': '甲方→乙方', 'B2A': '乙方→甲方'}
    wb = Workbook()
    ws = wb.active
    ws.title = '汇总'
    ws.append(['甲方', r['a']])
    ws.append(['乙方', r['b']])
    ws.append(['结论', r['summary']['text']])
    ws.append(['', f"共 {len(r['transfers'])} 笔,其中 {r['paired']} 笔两边流水都有、已配成一笔(只算一次)"])
    for c in ws['A1:A3']:
        c[0].font = Font(bold=True)
    ws.append([])
    ws.append(['方向', '付款人', '收款人', '笔数', '金额'])
    h = ws.max_row
    for x in r['by_person']:
        ws.append([D[x['dir']], x['from'], x['to'], x['count'], _num(Decimal(x['amount']))])
    ws.append([])
    ws.append(['读到的流水', '人员', '流水文件', '交易笔数', '账号数'])
    for side, rows in (('甲方', r['a_people']), ('乙方', r['b_people'])):
        for folder, files, n, accts in rows:
            ws.append([side, folder, files, n, accts])
    _style(ws, header_row=h, money_cols={5}, wrap_cols={2}, max_width=70)
    ws.column_dimensions['B'].width = 70

    ws2 = wb.create_sheet('按账户')
    ws2.append(['方向', '付款人', '付款账户', '收款人', '收款账户', '笔数', '金额', '首次', '末次'])
    for x in r['by_account']:
        ws2.append([D[x['dir']], x['from'], x['from_account'], x['to'], x['to_account'], x['count'],
                    _num(Decimal(x['amount'])), x['first'], x['last']])
    _style(ws2, money_cols={7}, text_cols={3, 5})

    ws3 = wb.create_sheet('逐笔明细')
    ws3.append(['日期', '时间', '方向', '付款人', '付款账户', '收款人', '收款账户', '金额', '摘要 / 附言',
                f'付款前来源({_TRACE_DAYS}天内这张卡收到的)', f'收款后去向({_TRACE_DAYS}天内这张卡转出的)',
                '来源', '认定依据', '依据流水'])
    for t in r['transfers']:
        ref = ';'.join(f"{x['file']} 第{x['row']}行" for x in (t['payer_tx'], t['payee_tx']) if x)
        ws3.append([t['date'], t['time'], D[t['dir']], t['from'], t['from_account'], t['to'], t['to_account'],
                    _num(Decimal(t['amount'])), t['memo'], t['trace_in'], t['trace_out'], t['source'],
                    t['basis'], ref])
    _style(ws3, money_cols={8}, text_cols={5, 7}, wrap_cols={9, 10, 11, 14})

    ws4 = wb.create_sheet('按月')
    ws4.append(['月份', '甲方→乙方', '乙方→甲方'])
    for m in r['monthly']:
        ws4.append([m['month'], _num(Decimal(m['a2b'])), _num(Decimal(m['b2a']))])
    _style(ws4, money_cols={2, 3})

    ws5 = wb.create_sheet('依据流水')
    ws5.append(['流水文件', '原表行号', '户名', '本方账户', '交易时间', '收付', '金额', '余额', '对方户名',
                '对方账号', '摘要 / 交易类型'])
    seen = set()
    for t in r['transfers']:
        for x in (t['payer_tx'], t['payee_tx']):
            if not x or id(x) in seen:
                continue
            seen.add(id(x))
            ws5.append([x['file'], x['row'], x['name'], x['acct'], f"{x['dt']:%Y-%m-%d %H:%M:%S}",
                        '收' if x['cents'] > 0 else '付', _num(Decimal(abs(x['cents'])) / 100),
                        _num(x['balance']) if x['balance'] is not None else '', x['cp_name'], x['cp_acct'],
                        x['memo']])
    _style(ws5, money_cols={7, 8}, text_cols={4, 10}, wrap_cols={11}, in_out_col=6)

    ws6 = wb.create_sheet('说明')
    for line in [
        '统计口径(与 Case Intel「人员往来」一致):',
        '· 读两方每个人归档库里「银行流水」目录的全部流水和开户信息(不含「流水原件」留底和整理页;重叠调取的只算一次);',
        '· 认对方:对方账号是另一方名下的卡 > 对方户名是另一方的人 > 手工补充的户名 / 账号;',
        '· 两边流水都有的同一笔转账(金额相同、日期相差 3 天内)配成一笔只算一次;只见一边的在「来源」列注明;',
        f'· 来源 / 去向:付款前 {_TRACE_DAYS} 天内付款卡收到的最大几笔、收款后 {_TRACE_DAYS} 天内收款卡转出的最大几笔,'
        '只是线索,需结合流水核实;',
        '· 手续费不算;金额为流水原样,两位小数,不取整。',
    ]:
        ws6.append([line])
    ws6.column_dimensions['A'].width = 120
    tmp = path + '.tmp'
    wb.save(long_path(tmp))
    os.replace(long_path(tmp), long_path(path))
    return path


def out_path(lib_dir, r):
    def short(s):
        s = re.sub(r'[\\/:*?"<>|]', '_', s)
        return s if len(s) <= 20 else s[:18] + '等'
    return os.path.join(lib_dir, f"{PREFIX}{short(r['a'])}_与_{short(r['b'])}_"
                                 f"{datetime.datetime.now():%Y%m%d_%H%M}_软件生成.xlsx")


def people_in_library(lib_dir):
    """归档库里有银行流水的人员 / 企业文件夹。"""
    from .layout import folders
    return folders(lib_dir)


def resolve_side(lib_dir, items):
    """命令行 / 手填:每项是文件夹名、姓名或证号 → (文件夹列表, 其余当户名 / 账号)。"""
    from .library import parse_folder
    people = people_in_library(lib_dir)
    folders, extra = [], []
    for it in items:
        it = it.strip()
        if not it:
            continue
        hit = [f for f in people if f == it] or \
              [f for f in people if it in parse_folder(f)]
        if len(hit) == 1:
            folders.append(hit[0])
        else:
            extra.append(it)
    return folders, extra
