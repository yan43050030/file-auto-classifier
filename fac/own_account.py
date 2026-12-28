# -*- coding: utf-8 -*-
"""「整理后流水」里的「本方户名」「本方账号」「本方卡号」三列。

整理页原来只搬原表的列:「查询卡号」「查询账号」算查询信息被去掉,写在表头上面、另一张「账户信息」表、
文件名里的账号卡号也带不过来,整理后就看不出是哪张卡的流水。这里按下面的顺序找,找到就补在前面:
  1. 原表里本方的账号 / 卡号列(包括查询卡号、查询账号);
  2. 表头上面写的;
  3. 同一个文件里的账户信息表、这个人的开户信息:账号和卡号互相补齐;
  4. 文件名里写的卡号 / 账号;
  5. 都没有,而这个人在这家银行只有一个账户:填那个账户,并在「账号来源」列写明是推断的。
原表已经有、整理页也留着的不重复加。户名按账号从上面这些地方对。
"""
import os
import re

NAME, ACCT, CARD, FROM = '本方户名', '本方账号', '本方卡号', '账号来源'
_CARD = re.compile(r'^(?:6[02]\d{14,17}|9558\d{15}|[45]\d{15})$')
_OWN_HEAD = re.compile(r'账号|账户|卡号|帐号|帐户|介质')
_NOT_OWN = re.compile(r'对方|对手|收款|付款|交易对|商户|余额|名|类|状态|性质|行|机构|网点|流水|序|日期|时间|币|种|子账|证')
_IN_NAME = re.compile(r'(?:账号|帐号|卡号|账户|帐户)[::_\s-]*(\d{8,30})(?!\d)')


def _norm(v):
    from .flowcore import statement_parser as SP
    from .flowcore.acct_norm import split_suffix
    return SP._norm_acct(split_suffix(str(v or ''))[0])


def is_card(n):
    return bool(_CARD.match(n or ''))


def _luhn(n):
    ds = [int(c) for c in reversed(n)]
    return sum(ds[0::2] + [sum(divmod(2 * d, 10)) for d in ds[1::2]]) % 10 == 0


def _like_id(n):
    """18 位、中间是出生日期的样子:多半是写错一位的身份证号,不当卡号。"""
    return bool(re.match(r'^\d{6}(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{4}$', n))


def number_in_name(name, avoid=()):
    """文件名里写的本方卡号 / 账号;没有、或有几个不同的返回 ''。"""
    from .idcard import find_ids, tidy_name_ids
    stem = tidy_name_ids(os.path.splitext(os.path.basename(name or ''))[0])[0]
    for i in find_ids(stem):
        stem = stem.replace(i, ' ')
    stem = re.sub(r'(?:对方|对手)\D{0,4}\d+', ' ', stem)
    got = {m.group(1) for m in _IN_NAME.finditer(stem)}
    got |= {x for x in re.findall(r'(?<!\d)\d{16,19}(?!\d)', stem) if is_card(x) and _luhn(x) and not _like_id(x)}
    got -= set(avoid)
    return got.pop() if len(got) == 1 else ''


def pairs_from_accounts(accounts):
    """账户汇总的账户列表 → [(银行, 账号, 卡号, 户名)]。"""
    return [(a.get('bank') or '', a.get('account') or '', a.get('card') or '', a.get('name') or '') for a in accounts or []
            if a.get('account') or a.get('card')]


def pairs_from_summary(flow_dir):
    """从已经写好的《账户汇总_….xlsx》读:[(银行, 账号, 卡号, 户名)]。没有就是空的。"""
    from openpyxl import load_workbook
    from .accounts import SUMMARY_PREFIX
    from .util import long_path
    out = []
    try:
        names = [f for f in os.listdir(long_path(flow_dir)) if f.startswith(SUMMARY_PREFIX) and f.endswith('.xlsx')]
    except OSError:
        return out
    for f in names:
        try:
            wb = load_workbook(long_path(os.path.join(flow_dir, f)), read_only=True)
            rows = wb['账户汇总'].iter_rows(values_only=True)
            head = [str(h or '') for h in next(rows)]
            jb, ja, jc, jn = (head.index(x) for x in ('银行', '账号', '卡号', '户名'))
            for r in rows:
                if not r or not isinstance(r[0], (int, float)):      # 序号列是数字的才是账户行
                    if out:
                        break
                    continue
                a, c = str(r[ja] or ''), str(r[jc] or '')
                if a or c:
                    out.append((str(r[jb] or ''), a, c, str(r[jn] or '')))
            wb.close()
        except Exception:
            continue
    return out


class Finder:
    """一份流水文件的本方账号 / 卡号。res:识别结果(own_from_header 补过);pairs:这个人已知的账户。"""

    def __init__(self, name, bank='', pairs=()):
        self.name, self.bank = name, bank
        self.pairs = [(b, a, c) for b, a, c, _n in pairs]
        self.link, self.names = {}, {}
        for _b, a, c, n in pairs:
            self._pair(a, c, n)

    def _pair(self, a, c, name=''):
        na, nc = _norm(a), _norm(c)
        for k in (na, nc):
            if k and name:
                self.names.setdefault(k, set()).add(str(name).strip())
        if na and nc and na != nc:
            # 一个账号下几张卡的,只凭账号说不准是哪张
            self.link.setdefault(na, set()).add((a, c))
            self.link.setdefault(nc, set()).add((a, c))

    def holder(self, acct, card):
        """这个号码登记的户名;对不上或有几个不同的返回 ''。"""
        got = self.names.get(_norm(acct)) or self.names.get(_norm(card)) or ()
        return next(iter(got)) if len(got) == 1 else ''

    def fill(self, acct, card):
        """(账号, 卡号) 缺一个的按已知的账户补;只有一个号码时分清是账号还是卡号。"""
        if acct and card and _norm(acct) == _norm(card):
            acct = '' if is_card(_norm(card)) else acct
            card = card if not acct else ''
        if acct and not card and is_card(_norm(acct)):
            acct, card = '', acct
        if bool(acct) != bool(card):
            hit = self.link.get(_norm(acct or card)) or ()
            other = {_norm(c if acct else a): (c if acct else a) for a, c in hit}
            if len(other) == 1:
                (v,) = other.values()
                acct, card = (acct, v) if acct else (v, card)
        return acct, card

    def columns(self, headers, data, res=None, book_res=None):
        """→ (每行的本方账号, 每行的本方卡号, 来源说明)。找不到的是空串。"""
        meta = (res.meta if res is not None else {}) or {}
        for m in (meta, (book_res.meta if book_res is not None else {}) or {}):
            for r in m.get('opening_records') or []:
                self._pair(r.get('account_no') or '', r.get('card_no') or '', r.get('open_name') or '')
            for o in m.get('own_accounts') or []:
                if not o.get('sub_of'):
                    self._pair(o.get('account') or '', o.get('card') or '', o.get('name') or '')
        ja, jc = self._own_cols(headers, data, meta.get('mapping') or {})
        if ja or jc:
            seen, accts, cards = {}, [], []

            def pick(r, cols):
                return next((str(r[j]).strip() for j in cols if j < len(r) and len(_norm(r[j]).strip('*')) >= 6), '')
            for r in data:
                k = (pick(r, ja), pick(r, jc))
                if k not in seen:
                    seen[k] = self.fill(_plain(k[0]), _plain(k[1])) if any(k) else ('', '')
                accts.append(seen[k][0])
                cards.append(seen[k][1])
            if any(accts) or any(cards):
                return accts, cards, ''
        a, c, why = self._single(meta, book_res)
        return [a] * len(data), [c] * len(data), why

    def _own_cols(self, headers, data, mapping):
        """本方账号列、卡号列的位置(识别程序认出的在前,其余按表头字样)。"""
        accts, cards = [], []
        for h, f in mapping.items():
            if f in ('own_account', 'own_card') and h in headers:
                (cards if f == 'own_card' or ('卡' in h and '账' not in h) else accts).append(headers.index(h))
        for j, h in enumerate(headers):
            t = re.sub(r'\s', '', str(h))
            if j in accts or j in cards or mapping.get(h) or not _OWN_HEAD.search(t) or _NOT_OWN.search(t):
                continue
            vals = [str(r[j]).strip() for r in data[:200] if j < len(r) and str(r[j]).strip()]
            if vals and sum(len(re.sub(r'\D', '', v)) >= 8 for v in vals) >= 0.8 * len(vals):
                (cards if '卡' in t and '账' not in t else accts).append(j)
        return accts, cards

    def _single(self, meta, book_res):
        """整张表就一个账户、表里没有列的。"""
        own = [o for o in meta.get('own_accounts') or [] if not o.get('sub_of')]
        if len(own) == 1:
            return (*self.fill(own[0].get('account') or '', own[0].get('card') or ''), own[0].get('from') or '')
        if own:
            return '', '', ''
        if any(m.get('opening_records') for m in (meta, book_res.meta if book_res is not None else {})):
            return '', '', ''                 # 同一个文件里写了几个账户,说不准是哪个
        same = {(_norm(a), _norm(c)): (a, c) for b, a, c in self.pairs if self.bank and b == self.bank}
        if len(same) == 1:
            (p,) = same.values()
            return (*self.fill(*p), f'推断:这个人在{self.bank}只查到这一个账户,请核对')
        return '', '', ''


def _plain(v):
    """去掉账号后面的币种后缀(…_156)。"""
    from .flowcore.acct_norm import split_suffix
    return split_suffix(v)[0] if v else ''


def add_columns(headers, data, accts, cards, why, holder=None):
    """把两列(需要时加「账号来源」)接到表上;整理页里留着的列已经有同样号码的不再加。返回 (表头, 数据)。"""
    from .flowcore import quick_tools as QT
    keep = QT.tidy_plan(headers, data)['keep']
    kept = [c['index'] for c in keep if c['group'] == '账号']
    new = []
    if holder and not any(c['group'] == '户名' for c in keep):
        known = {k: holder(*k) for k in set(zip(accts, cards))}
        if any(known.values()):
            new.append((NAME, [known[k] for k in zip(accts, cards)]))
    for title, vals in ((ACCT, accts), (CARD, cards)):
        if title in headers or not any(vals):
            continue
        if any(all(not v or (j < len(r) and _norm(r[j]) == _norm(v)) for r, v in zip(data, vals)) for j in kept):
            continue
        new.append((title, vals))
    if not any(accts) and not any(cards):
        why = '没找到:文件里、文件名里都没写本方账号'
    if why and FROM not in headers:
        new.append((FROM, [why] * len(data)))
    n = len(headers)
    out = [list(r) + [''] * (n - len(r)) + [vals[i] for _t, vals in new] for i, r in enumerate(data)]
    return list(headers) + [t for t, _v in new], out


def tables_hook(flow_bytes, name, bank='', parsed=None, pairs=()):
    """给 quick_tools.tidy_one(on_tables=…) 用:每张流水表加上本方账号、卡号。"""
    def on_tables(tables):
        from .flowcore import statement_parser as SP
        out = []
        for sname, above, headers, data in tables:
            try:
                res = parsed if len(tables) == 1 and parsed is not None else \
                    SP.parse_statement(flow_bytes, name, {'sheet': sname})
                if res.records:               # 账户信息这类不是流水的表不加
                    fill_own(res, name, parsed)
                    f = Finder(name, bank, pairs)
                    headers, data = add_columns(headers, data, *f.columns(headers, data, res, parsed), holder=f.holder)
            except Exception:                 # 补不出来不影响整理
                pass
            out.append((sname, above, headers, data))
        return out
    return on_tables


# ---------- 以前整理过的文件:在原来的整理页里插进这两列 ----------

TIDY = '整理后流水'
MARK = 'FAC本方账号'                          # 写在工作簿自定义属性里:这份已经补过


def mark(wb):
    from openpyxl.packaging.custom import StringProperty
    if MARK not in wb.custom_doc_props.names:
        wb.custom_doc_props.append(StringProperty(name=MARK, value='1'))


def is_current(book):
    """不整本读入,只看有没有补过的标记。book 是字节或文件路径。"""
    import io
    import zipfile
    try:
        with zipfile.ZipFile(book if isinstance(book, str) else io.BytesIO(book)) as z:
            return MARK in z.read('docProps/custom.xml').decode('utf-8', 'ignore')
    except Exception:
        return False


def _cell_key(v):
    if isinstance(v, bool) or v is None:
        return ''
    if isinstance(v, (int, float)) or type(v).__name__ == 'Decimal':
        return f'{v:.2f}'
    return str(v).strip()


def add_to_book(wb, flow_bytes, name, bank='', parsed=None, pairs=()):
    """wb:以前整理过的工作簿。整理页按内容逐行对上,再插进本方账号、卡号;别的列、颜色、批注、排序都不动。
    对不上的行(手工加的、改过的)留空。"""
    from collections import defaultdict, deque
    from openpyxl import Workbook
    from .flowcore import quick_tools as QT
    old = QT._tables(flow_bytes, name)
    new = tables_hook(flow_bytes, name, bank, parsed, pairs)(old)
    for (sname, _a, h0, _d0), (_s, _a2, h1, d1) in zip(old, new):
        title = TIDY if len(old) == 1 else f'{TIDY}-{sname}'[:31]
        extra = [h for h in h1[len(h0):]]
        if title not in wb.sheetnames or not extra:
            continue
        ws = wb[title]
        head = [str(c.value or '') for c in ws[1]]
        if any(h in head for h in (NAME, ACCT, CARD, FROM)):
            continue
        tmp = Workbook().active
        QT._write_tidy(tmp, h1, d1, 'delete', False)
        rows = tmp.iter_rows(values_only=True)
        full = [str(x) for x in next(rows)]
        at = [full.index(h) for h in extra if h in full]
        both = [h for h in full if h not in extra and h in head]
        src, dst = [full.index(h) for h in both], [head.index(h) for h in both]
        waiting = defaultdict(deque)
        for r in rows:
            waiting[tuple(_cell_key(r[j]) for j in src)].append([r[j] for j in at])
        got = []
        for r in ws.iter_rows(min_row=2, values_only=True):
            q = waiting.get(tuple(_cell_key(r[j]) for j in dst))
            got.append(q.popleft() if q else None)
        if at:
            _insert_cols(ws, min(min(at), len(head)) + 1, [full[j] for j in at], got)


def _insert_cols(ws, pos, titles, rows):
    """在第 pos 列前插进几列:样式跟旁边的列,列宽、隐藏、筛选范围跟着右移。"""
    from copy import copy
    from openpyxl.utils import get_column_letter as L, range_boundaries
    k = len(titles)
    dims = {}
    for j in range(1, ws.max_column + 1):
        d = ws.column_dimensions.get(L(j))
        if d is not None:
            for x in range(d.min or j, (d.max or j) + 1):        # 相同宽度的相邻列存成一段
                dims[x] = (d.width, d.hidden)
    flt, frz = ws.auto_filter.ref, ws.freeze_panes
    ws.insert_cols(pos, k)
    for x in list(ws.column_dimensions):
        del ws.column_dimensions[x]
    for x, (w, hid) in dims.items():
        d = ws.column_dimensions[L(x + k if x >= pos else x)]
        d.width, d.hidden = w, hid
    for i, t in enumerate(titles):
        ws.column_dimensions[L(pos + i)].width = 24
        near = pos + k if ws.cell(1, pos + k).value is not None else max(1, pos - 1)
        for r in range(1, ws.max_row + 1):
            c, m = ws.cell(r, pos + i), ws.cell(r, near)
            if m.has_style:
                c._style = copy(m._style)
            if r > 1:
                c.number_format = '@'
        ws.cell(1, pos + i).value = t
        for r, vals in enumerate(rows, 2):
            if vals:
                ws.cell(r, pos + i).value = vals[i]
    if flt:
        a, b, c, d = range_boundaries(flt)
        ws.auto_filter.ref = f'{L(a)}{b}:{L(c + k)}{d}'
        for fc in ws.auto_filter.filterColumn:
            if fc.colId >= pos - a:
                fc.colId += k
    if frz and not frz.startswith('A'):
        a, b, _c, _d = range_boundaries(frz)
        if a >= pos:
            ws.freeze_panes = f'{L(a + k)}{b}'


def fill_own(res, name, book_res=None):
    """表里没有本方账号列的:用表头上面写的、同一文件账户信息表里唯一的账户、文件名里的卡号账号,
    补进识别结果。这样账户汇总、透视表、数据包和整理页说的是同一个账户。"""
    from .accounts import _bank_of
    from .flowcore import statement_parser as SP
    if not res or any(r.get('own_account') or r.get('own_card') for r in res.records):
        return
    kv = {k: (v.get('value') if isinstance(v, dict) else v)
          for k, v in (res.meta.get('opening_header') or {}).items()}
    acct, card, why = (kv.get('account_no') or '').strip(), (kv.get('card_no') or '').strip(), ''
    if len(SP._norm_acct(acct or card).strip('*')) < 6:
        acct = card = ''
        recs = [r for m in (res.meta, book_res.meta if book_res is not None else {})
                for r in m.get('opening_records') or [] if r.get('account_no') or r.get('card_no')]
        if len({(_norm(r.get('account_no')), _norm(r.get('card_no'))) for r in recs}) == 1:
            kv = recs[0]
            acct, card = (kv.get('account_no') or '').strip(), (kv.get('card_no') or '').strip()
        elif not recs:
            acct, why = number_in_name(name), '文件名'
    num = acct or card
    if len(SP._norm_acct(num).strip('*')) < 6:
        return
    card = card if SP._norm_acct(card) != SP._norm_acct(num) else ''
    for r in res.records:
        r['own_account'] = num
        if card:
            r['own_card'] = card
    res.meta['own_accounts'] = [{'account': num, 'card': card, 'name': (kv.get('open_name') or '').strip(),
                                 'bank': _bank_of(kv.get('bank_name')) or (kv.get('bank_name') or ''),
                                 'rows': len(res.records), 'id': '', 'from': why}]
