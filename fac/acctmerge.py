# -*- coding: utf-8 -*-
"""同一个账户由两个平台(几份文件)各反馈一份:原件都留着,流水合成一份,同一笔只算一次。

规则在 flowcore/tx_merge(和 Case Intel 同一套),这里管的是:
- 确定是同一个账户才合并:账号写全了且一致,或资料里写明这张卡对应这个账号(accounts._unify_own 已换成同一个账号);
- 账号、卡号不全的(打了码、只有尾号、没写):每份文件先各算一个账户,可能是同一账户的列出来,你确认了才合并;
  确认的结果记在归档库根目录的「同一账户.json」,以后不再问;
- 合成的一笔:空着的格子用另一份补上;写得不一致的两边都写明;拿不准是不是同一笔的两笔都留着,标出来。

合并过的记录带 _merge = {filled, clashes, others, rows: [各份原来的记录(src 是文件名)]};
拿不准的两笔都带 _maybe = {file, row, second}(second:这一对里的第二笔,算「可能重复多少」时只数它)。
"""
import json
import os
from decimal import Decimal

from .util import long_path

FILE = '同一账户.json'
CSV_NAME = '同一账户.csv'
CSV_HEAD = ['人员文件夹', '账号甲', '来源文件甲', '账号乙', '来源文件乙', '结论', '依据']
OTHER_CSV = '交易_另一份.csv'
YES, NO = '同一账户', '不是同一账户'
CLASH_TAG, MAYBE_TAG = '两份不一致', '可能是同一笔'


def _norm(a):
    from .flowcore.acct_norm import norm_acct
    from .own_account import plain
    return norm_acct(plain(a))


# ---------- 你确认过的 ----------

def load(lib):
    """[{'folder', 'a': 账号, 'fa': 文件, 'b', 'fb', 'same': bool, 'why'}]"""
    try:
        with open(long_path(os.path.join(lib, FILE)), encoding='utf-8') as fp:
            got = json.load(fp)
        return [{'folder': str(x['folder']), 'a': str(x['a']), 'fa': str(x['fa']), 'b': str(x['b']), 'fb': str(x['fb']),
                 'same': bool(x['same']), 'why': str(x.get('why') or '')} for x in got['pairs']]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _ident(x):
    """一条确认说的是哪两个(文件名不看扩展名:csv、xls 整理后会变成 xlsx;甲乙先后不论)。"""
    return x['folder'], frozenset({_side(x['a'], x['fa']), _side(x['b'], x['fb'])})


def _side(no, file):
    """号码写全的,在哪份文件里都是这一个;不全的只认这一份文件里的。"""
    from .flowcore import tx_merge as TM
    from .own_account import plain
    n = TM.full_number(plain(no))
    return (n, '') if n else (_norm(no), _stem(file))


def _stem(f):
    return os.path.splitext(f)[0]


def save(lib, answers):
    """answers:和 load 的结果同样的几条;说的是同两个账户的,换成新的回答。"""
    new = {_ident(x): x for x in answers}
    keep = [x for x in load(lib) if _ident(x) not in new]
    answers = [x for x in answers if x['same'] is not None]          # None:撤回,以后重新问
    path = os.path.join(lib, FILE)
    tmp = path + '.tmp'
    with open(long_path(tmp), 'w', encoding='utf-8') as fp:
        json.dump({'format': 1, 'pairs': keep + [{k: x[k] for k in ('folder', 'a', 'fa', 'b', 'fb', 'same', 'why')} for x in answers]},
                  fp, ensure_ascii=False, indent=1)
    os.replace(long_path(tmp), long_path(path))


def for_person(person_dir):
    if not person_dir:
        return []
    from . import layout
    lib = os.path.dirname(os.path.normpath(person_dir))
    if layout.in_place(person_dir):                      # 就地整理、整个文件夹就是一个人的
        lib = person_dir
    names = {os.path.basename(os.path.normpath(person_dir)), layout.label(person_dir)}
    return [x for x in load(lib) if x['folder'] in names]


def csv_rows(lib, inside=()):
    """你确认过的,加上整份都在另一份里、自动合的(inside,带 folder)。"""
    got = load(lib)
    have = {_ident(x) for x in got}
    return [[x['folder'], x['a'], x['fa'], x['b'], x['fb'], YES if x['same'] else NO, x['why']]
            for x in got + [x for x in inside if _ident(x) not in have]]


# ---------- 哪些账户放在一起比 ----------

class _Unit:
    """一份文件里的一个账户。"""

    def __init__(self, fi, fname, own, fx):
        self.fi, self.file, self.own, self.fx, self.at = fi, fname, own, fx, []
        self.card = self.name = self.bank = ''

    def info(self):
        return {'account': self.own, 'card': self.card, 'name': self.name, 'bank': self.bank, 'currency': self.fx, 'sub': ''}


def _units(parsed, who=''):
    from .accounts import _bank_of
    out = {}
    for fi, p in enumerate(parsed):
        if not p.res:
            continue
        own = {o.get('account') or '': o for o in p.res.meta.get('own_accounts') or []}
        for ri, r in enumerate(p.res.records):
            if r.get('amount') is None:
                continue
            a = r.get('own_account') or ''
            u = out.get((fi, a, r.get('_fx') or ''))
            if u is None:
                u = out[(fi, a, r.get('_fx') or '')] = _Unit(fi, p.filename, a, r.get('_fx') or '')
                o = own.get(a) or {}
                u.card, u.name = o.get('card') or r.get('own_card') or '', o.get('name') or who
                u.bank = _bank_of(o.get('bank') or '') or _bank_of(p.filename)
            u.at.append(ri)
    return list(out.values())


def _rows(parsed, u):
    recs = parsed[u.fi].res.records
    return [dict(recs[i], src=u.file, _at=(u.fi, i)) for i in u.at]


def _full(u):
    from .flowcore import tx_merge as TM
    from .own_account import plain
    return TM.full_number(plain(u.own))


def _answer(decided, u, v):
    key = frozenset({_side(u.own, u.file), _side(v.own, v.file)})
    return next((x['same'] for x in decided if _ident(x)[1] == key), None)


def unite(parsed, decided=(), who='', links=(), auto_out=None):
    """号码不全的(打了码、只有尾号):每份文件里的先各算一个账户,哪怕写法、户主、银行都一样;你确认过是同一账户的才合到一起,
    用写得全的那个号码。整份流水都在另一份里的(每一笔每个字段都一样)是同一份的副本,直接算一次,记进 auto_out。
    还分开的几份写法一样时,本方账号后面写明来自哪份(own_account.with_file),导出时用 plain 去掉。

    返回还没问过的 [{'a', 'fa', 'b', 'fb', 'name', 'bank', 'matched', 'unmatched', 'why', 'weak'}],weak = 时间没有重叠、比不出来。
    只换 parsed 里的记录,各文件自己的识别结果不动。"""
    from .flowcore import tx_merge as TM
    units = _units(parsed, who)
    if len({u.fi for u in units}) < 2 or all(_full(u) for u in units):
        return []
    boss = {id(u): u for u in units}

    def top(u):
        while boss[id(u)] is not u:
            u = boss[id(u)]
        return u
    cache = {}

    def rows(u):
        if id(u) not in cache:
            cache[id(u)] = _rows(parsed, u)
        return cache[id(u)]
    ask, weak = [], []
    for i, u in enumerate(units):
        for v in units[i + 1:]:
            if u.fi == v.fi or u.fx != v.fx or (_full(u) and _full(v)):
                continue
            got = _answer(decided, u, v)
            if got:
                boss[id(top(u))] = top(v)
            if got is not None:
                continue
            same_no = bool(u.own) and _norm(u.own) == _norm(v.own)
            if same_no and not (u.bank and v.bank and u.bank != v.bank) and min(len(u.at), len(v.at)) >= 3 and \
                    (TM.contains(rows(u), rows(v))[0] or TM.contains(rows(v), rows(u))[0]):
                boss[id(top(u))] = top(v)
                if auto_out is not None:
                    auto_out.append({'a': u.own, 'fa': u.file, 'b': v.own, 'fb': v.file, 'same': True, 'why': INSIDE})
                continue
            r = TM.same_account(u.info(), v.info(), rows(u), rows(v), links)
            x = {'a': u.own, 'fa': u.file, 'b': v.own, 'fb': v.file, 'name': u.name or v.name, 'bank': u.bank or v.bank,
                 'matched': r['matched'], 'unmatched': r['unmatched'], 'why': r['why'], 'weak': False}
            if r['auto']:
                boss[id(top(u))] = top(v)
            elif r['likely']:
                ask.append((x, u, v))
            elif same_no and u.bank and u.bank == v.bank and '没有重叠' in r['why']:
                weak.append((dict(x, weak=True, why='写法、户主、银行都相同，但两份流水的时间没有重叠，比不出来，请你判断'), u, v))
    ask = _once(ask, weak, top)
    teams = {}
    for u in units:
        teams.setdefault(id(top(u)), []).append(u)
    groups = []
    for team in teams.values():
        if len({_full(u) for u in team} - {''}) > 1:     # 一个不全的号码对上了两个写全的:说不准,都不合
            groups += [[u] for u in team]
        else:
            groups.append(team)
    best = [max(team, key=lambda u: (bool(_full(u)), sum(c.isdigit() for c in u.own), len(u.own), u.file)) for team in groups]
    names, todo = {}, {}
    for team, b in zip(groups, best):
        no = b.own or (b.card if len(team) > 1 else '')
        if not _full(b) and (no or len(team) > 1):       # 每一组一个名字;写法一样的几组,后面写明来自哪份
            names.setdefault((_norm(no), b.fx), []).append((team, b, no))
    final = {id(b): b.own for b in best}
    from .own_account import with_file
    for lst in names.values():
        for team, b, no in lst:
            final[id(b)] = with_file(no, min(u.file for u in team)) if len(lst) > 1 or not no else no
    for team, b in zip(groups, best):
        for u in team:
            if u.own != final[id(b)]:
                todo.setdefault(u.fi, {})[(u.own, u.fx)] = (b, final[id(b)])
    import copy
    for fi, to in todo.items():
        p = parsed[fi]
        p.res = copy.copy(p.res)
        recs = []
        for r in p.res.records:
            b, no = to.get((r.get('own_account') or '', r.get('_fx') or ''), (None, ''))
            recs.append(dict(r, own_account=no, own_card=r.get('own_card') or b.card) if b else r)
        p.res.records = recs
        by = {a: v for (a, _fx), v in to.items()}
        old = p.res.meta.get('own_accounts') or []
        new = []
        for o in old:
            b, no = by.get(o.get('account') or '', (None, ''))
            new.append(dict(o, account=no, name=o.get('name') or b.name, bank=o.get('bank') or b.bank) if b else o)
        have = {o.get('account') for o in new}
        new += [{'account': no, 'card': b.card, 'name': b.name, 'bank': b.bank} for b, no in by.values() if no not in have]
        p.res.meta = dict(p.res.meta, own_accounts=new)
    return ask


INSIDE = '整份都在另一份里，逐笔逐字段相同'


def _once(ask, weak, top):
    """同两个账户只问一次(写全的号码有几份文件的,留对上笔数最多的);比不出来的,能连起来就行,不把每两份都问一遍。"""
    best = {}
    for x, u, v in ask:
        k = frozenset({_side(x['a'], x['fa']), _side(x['b'], x['fb'])})
        if k not in best or x['matched'] > best[k][0]['matched']:
            best[k] = (x, u, v)
    link = {}

    def root(k):
        while link.get(k, k) != k:
            k = link[k]
        return k
    out = []
    for x, u, v in list(best.values()) + weak:
        a, b = root(id(top(u))), root(id(top(v)))
        if a == b and x['weak']:
            continue
        link[a] = b
        out.append(x)
    return out


# ---------- 合并 ----------

def _row_no(r):
    return r.get('row_no') or ''


def combine(parsed, fuzzy_out=None, maybe_out=None, decided=()):
    """同一账户在几份文件里的流水合成一份。留作主的那笔放在它自己的文件里,别的文件里同一笔的去掉。
    返回 {文件名: (去掉的笔数, 原笔数)}。

    fuzzy_out:不是一字不差、合成一笔的,逐笔写明;maybe_out:拿不准的一对对。"""
    from .accounts import _bal_s, _rec_key
    from .own_account import _norm as _key
    from .flowcore import tx_merge as TM
    groups = {}
    for u in _units(parsed):
        if u.own:
            groups.setdefault((_key(u.own), u.fx), []).append(u)
    drop, repl = set(), {}
    for units in groups.values():
        if len(units) < 2:
            continue
        _merge([_rows(parsed, u) for u in units], drop, repl, maybe_out, TM)
    part = {}                                            # 号码不全的:确认过的上面已经合了,没确认的只提示
    for units in groups.values():
        for u in units:
            if not _full(u):
                part.setdefault((_norm(u.own), u.fx), []).append(u)
    for units in part.values():
        if len(units) > 1:
            _unsure(parsed, units, decided, drop, repl, maybe_out, TM)
    if fuzzy_out is not None:
        for (fi, ri), rec in sorted(repl.items()):
            m = rec.get('_merge')
            for v in m['rows'] if m else ():
                if v['_at'] == (fi, ri) or (_rec_key(v) == _rec_key(parsed[fi].res.records[ri]) and not m['filled'] and not m['clashes']):
                    continue
                k = next(x for x in m['rows'] if x['_at'] == (fi, ri))
                fuzzy_out.append({'kept_file': k['src'], 'kept_row': _row_no(k), 'file': v['src'], 'row': _row_no(v),
                                  'account': rec.get('own_account') or '', 'date': rec['tx_date'],
                                  'time': f"{k.get('tx_time') or '-'} / {v.get('tx_time') or '-'}", 'amount': rec['amount'],
                                  'counterpart': rec.get('counterpart') or '', 'cp_account': rec.get('counterpart_account') or '',
                                  'balance': f'{_bal_s(k)} / {_bal_s(v)}', 'filled': note(rec), 'clash': clash(rec)})
    out = {}
    for fi, p in enumerate(parsed):
        if not p.res:
            continue
        n = len(p.res.records)
        new = [repl.get((fi, i), r) for i, r in enumerate(p.res.records) if (fi, i) not in drop]
        if len(new) < n:
            out[p.filename] = (n - len(new), n)
        p.res.records = new
    return out


_OWN_KEYS = ('versions', 'filled', 'clashes', 'others', 'src', '_at')


def _merge(files, drop, repl, maybe_out, TM):
    got = TM.merge_files(files)
    recs = got['records']
    for r in recs:
        if len(r['versions']) < 2:
            continue
        for v in r['versions']:
            if v['_at'] != r['_at']:
                drop.add(v['_at'])
        new = {k: v for k, v in r.items() if k not in _OWN_KEYS}
        new['_merge'] = {'filled': r['filled'], 'clashes': r['clashes'], 'others': r['others'], 'rows': r['versions']}
        repl[r['_at']] = new
    _flag([(recs[i], recs[j]) for i, j in got['maybe']], repl, maybe_out)


def _flag(pairs, repl, maybe_out):
    for x, y in pairs:
        x, y = sorted((x, y), key=lambda r: r['_at'])
        for a, b, second in ((x, y, False), (y, x, True)):
            old = repl.get(a['_at']) or {k: v for k, v in a.items() if k not in _OWN_KEYS}
            repl[a['_at']] = dict(old, _maybe={'file': b['src'], 'row': _row_no(b), 'second': second or bool((old.get('_maybe') or {}).get('second'))})
        if maybe_out is not None:
            maybe_out.append({'account': x.get('own_account') or '', 'fx': x.get('_fx') or '', 'date': x['tx_date'], 'amount': x['amount'],
                              'file_a': x['src'], 'row_a': _row_no(x), 'time_a': x.get('tx_time') or '', 'cp_a': x.get('counterpart') or '',
                              'remark_a': x.get('remark') or '',
                              'file_b': y['src'], 'row_b': _row_no(y), 'time_b': y.get('tx_time') or '', 'cp_b': y.get('counterpart') or '',
                              'remark_b': y.get('remark') or ''})


def _unsure(parsed, units, decided, drop, repl, maybe_out, TM):
    """号码不全、写法一样、还没确认是不是同一账户的几份:像同一笔的标出来,各自照算。"""
    left = [[r for r in _rows(parsed, u) if r['_at'] not in drop] for u in units]
    used = set()
    for i, u in enumerate(units):
        for j in range(i + 1, len(units)):
            v = units[j]
            if u.own == v.own or (u.bank and v.bank and u.bank != v.bank) or _answer(decided, u, v) is False:
                continue
            a, b = ([r for r in left[k] if r['_at'] not in used] for k in (i, j))
            same, maybe = TM.match(a, b)
            pairs = [(a[x], b[y]) for x, y in same + maybe]
            used |= {r['_at'] for p in pairs for r in p}
            _flag(pairs, repl, maybe_out)


# ---------- 给表和界面用 ----------

def note(r):
    """「对方户名、摘要备注来自「某文件」」;没有合并、没补东西的是空。"""
    by = {}
    for x in (r.get('_merge') or {}).get('filled') or ():
        by.setdefault(x['src'], []).append(x['field'])
    return ';'.join(f'{"、".join(dict.fromkeys(fs))}来自「{s}」' for s, fs in by.items())


def clash(r):
    return ';'.join(f'{c["field"]}:' + ','.join(f'「{v["src"]}」写 {v["value"]}' for v in c['values'])
                    for c in (r.get('_merge') or {}).get('clashes') or ())


def maybe_note(r):
    m = r.get('_maybe')
    return f'可能和「{m["file"]}」第 {m["row"]} 行是同一笔' if m else ''


def tags(r):
    return ([CLASH_TAG] if (r.get('_merge') or {}).get('clashes') else []) + ([MAYBE_TAG] if r.get('_maybe') else [])


def mark(recs):
    """流水查看、流水总表用的记录(_src 是识别结果):补上提示、合并说明、两份不一致。"""
    for d in recs:
        src = d.get('_src') or {}
        d['tags'] = d['tags'] + [t for t in tags(src) if t not in d['tags']]
        d['merged'] = ';'.join(x for x in (note(src), maybe_note(src)) if x)
        d['clash'] = clash(src)
        d['files'] = files_of(src, d.get('file') or '')
    return recs


def files_of(r, default=''):
    """这一笔来自哪几份文件(主的在前)。"""
    rows = (r.get('_merge') or {}).get('rows') or ()
    names = list(dict.fromkeys([default] + [v['src'] for v in rows]))
    return '、'.join(n for n in names if n)


def other_columns(r, src):
    """没合并的一笔:原表里对不上标准字段的列。"""
    from .flowcore import tx_merge as TM
    got = TM.merge([dict(r, src=src)])['others'] if isinstance(r.get('raw'), dict) else {}
    return got


def maybe_total(recs, amount=lambda r: r['amount'], fx=lambda r: r.get('_fx') or ''):
    """→ {币种: [笔数, 收入, 支出]}:合计里可能重复算的有多少(每对只算一笔)。"""
    out = {}
    for r in recs:
        if not ((r.get('_src') or r).get('_maybe') or {}).get('second'):
            continue
        t = out.setdefault(fx(r) or '人民币', [0, Decimal(0), Decimal(0)])
        a = Decimal(str(amount(r)))
        t[0] += 1
        t[1 if a > 0 else 2] += abs(a)
    return out


def maybe_text(tot):
    return ';'.join(f'{"" if k == "人民币" else k + " "}其中 {n} 笔可能重复:收入 {i:,.2f}、支出 {o:,.2f}' for k, (n, i, o) in tot.items())
