# -*- coding: utf-8 -*-
"""用已知的内容补全流水里空着的格子:有的流水只写了账号没写户名,同一个账号在别处却写得齐全。

按清洗后的账号(去掉「_156」这类币种后缀)对,只补空的,不改已有的;原工作表不动。
依据分四级,从上往下找,前一级有就不看后一级:
  1. 这个账号的开户登记;                     2. 别的流水里它作为本方账号时写的户名;
  3. 归档库里别人《账户汇总》里的本方账号;     4. 别的流水里同一个对方账号写的户名。
同一级里有两个不同的值就不补(「张*」和「张三」算一致,用写得全的)。打码的、不足 8 位的账号不用来对。
不按户名反推账号:一个人可能有几个账号。
"""
import json
import os
import re

NOTE = '补全说明'
OPEN, OWN, LIB, CP = 1, 2, 3, 4
_SRC = {OPEN: '开户登记', OWN: '该账号自己的流水', LIB: '归档库里的账户汇总', CP: '其他流水里的同一账号'}
_BLANK = {'', '-', '--', '/', '\\', '无', '空', '暂无', '未知', '不详', 'null', 'none', 'nan', 'n/a'}
_MAX_VALUES = 6                     # 同一账号写法超过这么多种的(平台、内部户),反正补不了,不再往下记


def blank(v):
    return str(v if v is not None else '').strip().lower() in _BLANK


def group_of(h):
    from .flowcore import quick_tools as QT
    return QT.group_of(str(h).replace('帐', '账'))


def key_of(acct):
    from .flowcore import statement_parser as SP
    n = SP._norm_acct(str(acct or ''))
    return n if '*' not in n and len(re.sub(r'\D', '', n)) >= 8 else ''


def clean_acct(v):
    """「6222…_156_1」→ ('6222…', 'CNY');没有币种后缀 → (原样, '')。"""
    from .flowcore.acct_norm import split_suffix
    s = str(v if v is not None else '')
    base, cur = split_suffix(s)
    return (base, cur) if cur else (s, '')


def _name_ok(v):
    v = str(v or '').strip()
    return not blank(v) and 2 <= len(v) <= 80 and bool(re.search(r'[一-龥A-Za-z]', v))


def _merge(vals):
    """几个写法说的是不是同一个:是就返回写得最全的,不是返回 ''。"""
    vals = sorted({re.sub(r'\s+', '', v): v for v in vals}.items(), key=lambda x: (x[0].count('*'), x[0]))
    if not vals:
        return ''
    best = vals[0][0]
    for v, _raw in vals[1:]:
        if '*' not in v or len(v) != len(best) or any(a != b for a, b in zip(v, best) if a != '*' and b != '*'):
            return ''
    return vals[0][1]


class Facts:
    """账号 → 户名 / 开户行。data: {'name'|'bank': {账号: {级别: [写法…]}}}"""

    def __init__(self, data=None):
        self.data = data or {'name': {}, 'bank': {}}
        self._hit = {}

    def add(self, field, acct, value, level):
        k = key_of(acct)
        if not k or not _name_ok(value):
            return
        vals = self.data[field].setdefault(k, {}).setdefault(str(level), [])
        value = str(value).strip()
        if value not in vals and len(vals) < _MAX_VALUES:
            vals.append(value)
            self._hit.pop((field, k), None)

    def add_opening(self, records):
        for r in records or []:
            for k in ('account_no', 'card_no'):
                self.add('name', r.get(k), r.get('open_name'), OPEN)
                self.add('bank', r.get(k), r.get('bank_name'), OPEN)

    def add_flow(self, meta, records):
        self.add_opening(meta.get('opening_records'))
        for o in meta.get('own_accounts') or []:
            if not o.get('sub_of'):
                for k in ('account', 'card'):
                    self.add('name', o.get(k), o.get('name'), OWN)
                    self.add('bank', o.get(k), o.get('bank'), OWN)
        seen = set()
        for r in records:
            a, n = r.get('counterpart_account'), r.get('counterpart')
            b = (r.get('raw') or {}).get('cp_bank')
            if a and (a, n, b) not in seen:
                seen.add((a, n, b))
                self.add('name', a, n, CP)
                self.add('bank', a, b, CP)

    def add_accounts(self, pairs):
        """pairs: [(银行, 账号, 卡号, 户名)](别人的《账户汇总》)。"""
        for bank, a, c, name in pairs:
            for k in (a, c):
                self.add('name', k, name, LIB)
                self.add('bank', k, bank, LIB)

    def merge(self, other):
        for field, accts in (other.data if isinstance(other, Facts) else other or {}).items():
            for k, levels in accts.items():
                mine = self.data[field].setdefault(k, {})
                for lv, vals in levels.items():
                    have = mine.setdefault(lv, [])
                    have.extend(v for v in vals if v not in have)
        self._hit.clear()

    def find(self, field, acct):
        """→ (值, 依据);说不准返回 ('', '')。"""
        k = key_of(acct)
        if not k:
            return '', ''
        if (field, k) not in self._hit:
            got = ('', '')
            levels = self.data[field].get(k) or {}
            for lv in sorted(levels):
                v = _merge(levels[lv])
                if levels[lv]:
                    got = (v, _SRC[int(lv)]) if v and '*' not in v else ('', '')
                    break
            self._hit[(field, k)] = got
        return self._hit[(field, k)]

    def save(self, path):
        with open(path, 'w', encoding='utf-8') as fp:
            json.dump(self.data, fp, ensure_ascii=False)

    @classmethod
    def load(cls, path):
        """path 为空或读不了:空的。同一个进程里整理很多份流水,只读一次。"""
        global _loaded
        if not path:
            return cls()
        try:
            tag = (path, os.path.getmtime(path))
            if _loaded[0] != tag:
                with open(path, encoding='utf-8') as fp:
                    _loaded = (tag, cls(json.load(fp)))
            return _loaded[1]
        except (OSError, ValueError):
            return cls()


_loaded = (None, None)


def view(res, facts):
    """识别结果补全后的样子(给透视表、流水查看用;原来的结果不动)。补过的记录带 _filled = {字段: 依据}。"""
    from .accounts import _ParsedView
    from .own_account import plain
    out, changed = [], False
    for r in res.records:
        acct, cur = clean_acct(r.get('counterpart_account'))
        new = {}
        if cur == 'CNY':
            new['counterpart_account'] = acct
        if blank(r.get('counterpart')) and acct:
            v, why = facts.find('name', acct)
            if v:
                new['counterpart'], new['_filled'] = v, {'counterpart': why}
        changed = changed or bool(new)
        out.append({**r, **new} if new else r)
    meta = res.meta
    own = meta.get('own_accounts') or []
    named = [dict(o, name=facts.find('name', plain(o.get('account')))[0] or facts.find('name', o.get('card'))[0])
             if blank(o.get('name')) and not o.get('sub_of') else o for o in own]
    if named != own:
        meta, changed = dict(meta, own_accounts=named), True
    got = _ParsedView(meta, out, res.skipped)
    return got, changed


# 户名列、账号列、开户行列(识别程序给的字段名)
_SETS = (('own_name', ('own_account', 'own_card'), None, '本方'),
         ('counterpart', ('counterpart_account', 'counterpart_card'), 'cp_bank', '对方'),
         ('payer_name', ('payer_account',), None, '付款方'), ('payee_name', ('payee_account',), None, '收款方'))


def plan(headers, data, mapping, facts, accts=(), cards=()):
    """一张流水表 → (清洗过账号后缀的数据, 每行要补的 {列号: 值}, 每行的说明, 要加的列 [(标题, 每行的值)])。"""
    from .flowcore import quick_tools as QT
    col = {}
    for h, f in mapping.items():
        if h in headers and not QT.is_admin(h):
            col.setdefault(f, headers.index(h))
    n = len(headers)
    data = [list(r) + [''] * (n - len(r)) for r in data]
    num_cols = {j for f, j in col.items() if f.endswith(('_account', '_card'))}
    num_cols |= {j for j, h in enumerate(headers) if group_of(h) in ('账号', '对方账号') and not QT.is_admin(h)}
    extra = []
    for j in sorted(num_cols):
        curs = []
        for r in data:
            v, cur = clean_acct(r[j])
            curs.append('' if cur == 'CNY' else cur)
            if cur:
                r[j] = v
        title = ('对方' if group_of(headers[j]) == '对方账号' else '') + '账号币种'
        if any(curs) and title not in headers and title not in [t for t, _v in extra]:
            extra.append((title, curs))
    fills, notes = [{} for _r in data], [[] for _r in data]
    for fname, faccts, fbank, who in _SETS:
        js = [col[f] for f in faccts if f in col]
        own = fname == 'own_name'
        if not js and not own:
            continue
        for i, r in enumerate(data):
            nums = [r[j] for j in js]
            if own and i < len(accts):
                nums += [accts[i], cards[i]]
                for f, v in (('own_account', accts[i]), ('own_card', cards[i])):
                    j = col.get(f)
                    if j is not None and v and blank(r[j]):
                        fills[i][j] = v
                        notes[i].append(f'{headers[j]}(账号卡号对应关系)')
            for f, what in ((fname, 'name'), (fbank, 'bank')):
                j = col.get(f) if f else None
                if j is None or not blank(r[j]):
                    continue
                v, why = next((x for x in (facts.find(what, a) for a in nums if a) if x[0]), ('', ''))
                if v:
                    fills[i][j] = v
                    notes[i].append(f'{headers[j]}({why})')
        # 表里根本没有对方户名这一列
        if not own and fname not in col and fname == 'counterpart' and 'merchant' not in col:
            got = [next((x for x in (facts.find('name', r[j]) for j in js) if x[0]), ('', '')) for r in data]
            if any(v for v, _w in got):
                extra.append((f'{who}户名', [v for v, _w in got]))
                for i, (v, why) in enumerate(got):
                    if v:
                        notes[i].append(f'{who}户名({why})')
    return data, fills, ['补:' + '、'.join(x) if x else '' for x in notes], extra


def paint(ws, headers_noted=None):
    """整理页:「补全说明」里提到的格子标浅黄底色。"""
    from openpyxl.styles import PatternFill
    head = {str(c.value): c.column for c in ws[1] if c.value}
    if NOTE not in head:
        return
    fill = PatternFill('solid', fgColor='FFF2CC')
    for r in range(2, ws.max_row + 1):
        for part in re.split(r'、(?=[^()]*\()', str(ws.cell(r, head[NOTE]).value or '')[2:]):
            j = head.get(re.sub(r'\([^()]*\)$', '', part))
            if j:
                ws.cell(r, j).fill = fill
