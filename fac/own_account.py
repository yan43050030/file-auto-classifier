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
from functools import lru_cache

NAME, ACCT, CARD, FROM = '本方户名', '本方账号', '本方卡号', '账号来源'
_CARD = re.compile(r'^(?:6[02]\d{14,17}|9558\d{15}|[45]\d{15})$')
_OWN_HEAD = re.compile(r'账号|账户|卡号|帐号|帐户|介质')
_NOT_OWN = re.compile(r'对方|对手|收款|付款|交易对|商户|余额|名|类|状态|性质|行|机构|网点|流水|序|日期|时间|币|种|子账|证')
_IN_NAME = re.compile(r'(?:账号|帐号|卡号|账户|帐户)[::_\s-]*(\d{8,30})(?!\d)')


def _norm(v):
    return _norm_str(str(v or ''))


@lru_cache(maxsize=200_000)            # 几十万笔里反复是那些号码
def _norm_str(v):
    from .flowcore import statement_parser as SP
    from .flowcore.acct_norm import split_suffix
    tag = _FILE_TAG.search(v)
    if tag:                                              # 号码不全、写法一样的几份分开算
        return SP._norm_acct(v[:tag.start()]) + '@' + tag.group(1)
    return SP._norm_acct(split_suffix(v)[0])


_FILE_TAG = re.compile(r'〔来自(.+)〕$')


def with_file(no, file):
    return f'{no or ""}〔来自{file}〕'


def plain(no):
    """去掉 with_file 加的来源,还原成流水里写的号码。"""
    return _FILE_TAG.sub('', str(no or ''))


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


def summary_accounts(flow_dir):
    """已经写好的《账户汇总_…》里的账户:[{列名: 值}]。没有就是空的。"""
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
            got = []
            for r in rows:
                if not r or not isinstance(r[0], (int, float)):      # 序号列是数字的才是账户行
                    if got:
                        break
                    continue
                got.append({h: '' if v is None else str(v) for h, v in zip(head, r)})
            out += got
            wb.close()
        except Exception:
            continue
    return out


def pairs_from_summary(flow_dir):
    """《账户汇总》里的账户 → [(银行, 账号, 卡号, 户名)]。"""
    return [(a.get('银行', ''), a.get('账号', ''), a.get('卡号', ''), a.get('户名', '')) for a in summary_accounts(flow_dir)
            if a.get('账号') or a.get('卡号')]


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


_MONEY = ('amount', 'amount_in', 'amount_out', 'balance_after')


def fen_columns(res, headers):
    """原表按「分」记的金额、余额列(财付通):{列的位置: 换成元以后的表头}。看识别结果和原表是不是都差 100 倍。"""
    out = {}
    for h, f in ((res.meta.get('mapping') or {}) if res is not None else {}).items():
        if f not in _MONEY or h not in headers:
            continue
        same = other = 0
        for r in res.records:
            raw = _dec((r.get('raw') or {}).get(h))
            got = r.get('balance_after') if f == 'balance_after' else r.get('amount')
            if not raw or got is None:
                continue
            if abs(raw) == abs(_dec(got) or 0) * 100:
                same += 1
            else:
                other += 1
        if same and not other:
            out[headers.index(h)] = re.sub(r'\s*[（(][^（()）]*分[)）]\s*$', '', str(h)) + '(元)'
    return out


def _dec(v):
    from decimal import Decimal, InvalidOperation
    try:
        d = Decimal(str(v).replace(',', '').strip())
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _to_yuan(v):
    d = _dec(v) if v not in (None, '') else None
    return v if d is None else d / 100


def plan_tables(flow_bytes, name, tables, bank='', parsed=None, pairs=(), facts=None):
    """每张表 → (表名, 上方的行, 表头, 数据, 每行要补的, 识别结果);不是流水的表(账户信息、查封措施、共有权……)
    识别结果是 None。补的格子先不填进数据,升级旧文件时要按原来的样子对行。"""
    from . import fillin as FI
    from . import flow_tags as FT
    from .flowcore import statement_parser as SP
    facts = facts or FI.Facts()
    out = []
    for sname, above, headers, data in tables:
        fills, res = [{} for _r in data], None
        try:
            res = parsed if len(tables) == 1 and parsed is not None else \
                SP.parse_statement(flow_bytes, name, {'sheet': sname})
            if not res.records:
                out.append((sname, above, headers, data, fills, None))
                continue
            fill_own(res, name, parsed)
            f = Finder(name, bank, pairs)
            accts, cards, why = f.columns(headers, data, res, parsed)
            was = data
            data, fills, notes, extra = FI.plan(headers, data, res.meta.get('mapping') or {}, facts, accts, cards)
            holder_why = {}

            def holder(a, c):
                v = f.holder(a, c)
                if not v:
                    v, w = next((x for x in (facts.find('name', n) for n in (a, c) if n) if x[0]), ('', ''))
                    holder_why[(a, c)] = w
                return v
            headers, data = add_columns(headers, data, accts, cards, why, holder=holder)
            if NAME in headers:
                for i, k in enumerate(zip(accts, cards)):
                    if holder_why.get(k):
                        notes[i] = f'{notes[i]}、{NAME}({holder_why[k]})' if notes[i] else f'补:{NAME}({holder_why[k]})'
            if any(notes):
                extra.append((FI.NOTE, notes))
            side, tips = FT.side_and_tips(FI.view(res, facts)[0], headers, above, was, [n for p in pairs for n in p[1:3]],
                                          [p[3] for p in pairs])
            extra += [(t, v) for t, v in ((FT.SIDE, side), (FT.TIPS, tips)) if any(v) and t not in headers]
            headers = list(headers) + [t for t, _v in extra]
            data = [r + [v[i] for _t, v in extra] for i, r in enumerate(data)]
            for j, title in fen_columns(res, headers).items():
                headers[j] = title
                for r in data:
                    if j < len(r):
                        r[j] = str(_to_yuan(r[j]))
        except Exception:                 # 补不出来不影响整理
            pass
        out.append((sname, above, headers, data, fills, res))
    return out


def tables_hook(flow_bytes, name, bank='', parsed=None, pairs=(), facts=None, state=None):
    """给 quick_tools.tidy_one(on_tables=…) 用:只留流水表,加上本方账号、卡号,补全空着的格子。
    state:记下各表的识别结果,之后 finish_book 用。"""
    def on_tables(tables):
        got = plan_tables(flow_bytes, name, tables, bank, parsed, pairs, facts)
        flows = [t for t in got if t[5] is not None] or got[:1]
        if state is not None:
            state['tables'] = [(t[0], t[5]) for t in flows]
        out = []
        for sname, above, headers, data, fills, _res in flows:
            for r, x in zip(data, fills):
                for j, v in x.items():
                    r[j] = v
            out.append((sname, above, headers, data))
        return out
    return on_tables


_CP_KIND = {'进出相抵（转入−转出）': '金额', '首次': '时间', '末次': '时间', '往来次数': '类型', '转入次数': '类型', '转出次数': '类型'}


def finish_book(wb, tables, facts, widths=None):
    """整理页标出补的格子;对方户名补过、账号清洗过的,「对手透视」按补全后的重做。"""
    from . import fillin as FI
    from . import screen
    for ws in wb.worksheets:                  # 以前整理过的,左边两列也冻结着:只留表头行
        if ws.title.startswith((TIDY, CPS)) and ws.freeze_panes:
            ws.freeze_panes = 'A' + ws.freeze_panes.lstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ')
        if ws.title.startswith(TIDY):
            screen.arrange(ws)
    for sname, res in tables or []:
        suffix = '' if len(tables) == 1 else f'-{sname}'
        for t in (TIDY, f'{TIDY}{suffix}'[:31]):
            if t in wb.sheetnames:
                FI.paint(wb[t])
                _color(wb[t])
                break
        if res is not None:
            _redo_counterparts(wb, (f'{CPS}{suffix}'[:31], f'{CPS}-{sname}'[:31]), res, facts)
    for ws in wb.worksheets:
        if ws.title.startswith(TIDY):
            screen.fit(ws, keep=(widths or {}).get(ws.title))
        elif ws.title.startswith(CPS):
            screen.fit(ws, _CP_KIND)


def _color(ws):
    from . import fillin as FI
    from . import flow_tags as FT
    head = {str(c.value): c.column for c in ws[1] if c.value}
    if FT.SIDE in head:
        FT.color(ws, head[FT.SIDE], [j for h, j in head.items() if FI.group_of(h) == '金额'], head.get(FT.TIPS))


def _stale(ws, res):
    """以前做的「对手透视」和现在认出的对不上(以前单位是分、收支方向认反了……)。"""
    from .flowcore import quick_tools as QT
    last = [c.value for c in ws[ws.max_row]][:9]
    now = QT.counterparty_pivot(res)[-1][:9]
    return [_dec(v) or 0 for v in last[3:9]] != [_dec(v) or 0 for v in now[3:9]]


def _redo_counterparts(wb, titles, res, facts):
    from openpyxl.styles import Alignment, Font
    from . import fillin as FI
    from .flowcore import quick_tools as QT
    title = next((t for t in titles if t in wb.sheetnames), None)
    got, changed = FI.view(res, facts)
    if not title or not (changed or _stale(wb[title], got)):
        return
    at = wb.sheetnames.index(title)
    wb.remove(wb[title])
    ws = wb.create_sheet(title, at)
    ws.append(QT.PIVOT_HEAD)
    for r in QT.counterparty_pivot(got):
        ws.append(r)
    QT._style(ws, money_cols={5, 7, 8}, text_cols={2}, wrap_cols={12}, max_width=40)
    for row in ws.iter_rows(min_row=2):
        for j in (3, 5, 8):
            row[j].alignment = Alignment(horizontal='center', vertical='top')
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)


# ---------- 以前整理过的文件:在原来的整理页里插进这两列 ----------

TIDY, CPS = '整理后流水', '对手透视'
MARK = 'FAC本方账号'                          # 写在工作簿自定义属性里:这份已经补过
_VER = '6'                                    # 1:本方户名、账号、卡号;2:清洗账号后缀、补全、只整理流水表;3:收付、提示;4:微信从分换成元、对手透视跟着重做;5:要紧的列在前、收红付绿;6:经支付平台的按实际对手


def _ver():
    """标记:版本 + 是否自动换行(改了开关,以前整理的要重做)。末尾的「?」:还有写了账号没写户名的,以后知道了再补。"""
    from . import screen
    return _VER + ('w' if screen.wrap_on() else '')


def mark(wb, unknown=False):
    from openpyxl.packaging.custom import StringProperty
    if MARK in wb.custom_doc_props.names:
        del wb.custom_doc_props[MARK]
    wb.custom_doc_props.append(StringProperty(name=MARK, value=_ver() + ('?' if unknown else '')))


def _mark_of(book):
    """不整本读入,只看补过的标记。book 是字节或文件路径。"""
    import io
    import zipfile
    try:
        with zipfile.ZipFile(book if isinstance(book, str) else io.BytesIO(book)) as z:
            x = z.read('docProps/custom.xml').decode('utf-8', 'ignore')
        m = re.search(MARK + r'".*?<(?:\w+:)?lpwstr[^>]*>([^<]*)<', x, re.S)
        return m.group(1) if m else ''
    except Exception:
        return ''


def is_current(book):
    return _mark_of(book).rstrip('?') == _ver()


def has_unknown(res, facts=None):
    """有没有写了对方账号、没写户名的;给了 facts 就只算现在补得上的。"""
    from . import fillin as FI
    seen = {r.get('counterpart_account') for r in res.records if FI.blank(r.get('counterpart'))} if res else set()
    return any(facts.find('name', a)[0] if facts is not None else FI.key_of(a) for a in seen)


def can_fill_more(book, res, facts):
    return _mark_of(book).endswith('?') and has_unknown(res, facts)


def _cell_key(v):
    if isinstance(v, bool) or v is None:
        return ''
    if isinstance(v, (int, float)) or type(v).__name__ == 'Decimal':
        return f'{v:.2f}'
    from .fillin import clean_acct
    return clean_acct(str(v).strip())[0]


def add_to_book(wb, flow_bytes, name, bank='', parsed=None, pairs=(), facts=None):
    """wb:以前整理过的工作簿。整理页按内容逐行对上,再插进新的列、补上空着的格子、去掉账号后面的币种后缀;
    别的列、颜色、批注、排序都不动,对不上的行(手工加的、改过的)留空。
    账户信息、查封措施这类不是流水的表,以前生成的整理页去掉(原工作表都在)。"""
    from collections import defaultdict, deque
    from openpyxl import Workbook
    from . import fillin as FI
    from . import flow_tags as FT
    from . import screen
    from .flowcore import quick_tools as QT
    live = (FI.NOTE, FT.SIDE, FT.TIPS)           # 每次重算的列
    widths = {ws.title: screen.by_hand(ws) for ws in wb.worksheets if ws.title.startswith(TIDY)}
    old = QT._tables(flow_bytes, name)
    new = plan_tables(flow_bytes, name, old, bank, parsed, pairs, facts)
    flows = [t for t in new if t[5] is not None]
    for (sname, _a, h0, _d0), (_s, _a2, h1, d1, fills, res) in zip(old, new):
        title = TIDY if len(old) == 1 else f'{TIDY}-{sname}'[:31]
        if title not in wb.sheetnames:
            title = TIDY if len(flows) == 1 and res is not None else title
        if title not in wb.sheetnames:
            continue
        if res is None and flows:
            wb.remove(wb[title])
            continue
        ws = wb[title]
        for j, new_title in (fen_columns(res, h0) if res is not None else {}).items():
            for c in ws[1]:                     # 以前没换算的:整列从分换成元,表头写明单位
                if c.value == h0[j]:
                    c.value = new_title
                    for (x,) in ws.iter_rows(min_row=2, min_col=c.column, max_col=c.column):
                        v = _to_yuan(x.value)
                        x.value = float(v) if v is not x.value else v
        head = [str(c.value or '') for c in ws[1]]
        extra = [h for h in h1[len(h0):]]
        tmp = Workbook().active
        QT._write_tidy(tmp, h1 + ['#'], [list(r) + [str(i)] for i, r in enumerate(d1)], 'delete', False)
        rows = tmp.iter_rows(values_only=True)
        full = [str(x) for x in next(rows)]
        both = [h for h in full if h not in extra and h != '#' and h in head]
        # 上次补过的格子:原表是空的,对行时不看
        filled = {h1[j] for x in fills for j in x} if FI.NOTE in head else set()
        both = [h for h in both if h not in filled]
        src, dst = [full.index(h) for h in both], [head.index(h) for h in both]
        waiting, k = defaultdict(deque), full.index('#')
        for r in rows:
            waiting[tuple(_cell_key(r[j]) for j in src)].append((r, fills[int(r[k])]))
        got = []
        for r in ws.iter_rows(min_row=2, values_only=True):
            q = waiting.get(tuple(_cell_key(r[j]) for j in dst))
            got.append(q.popleft() if q else None)
        for i, g in enumerate(got, 2):
            for j in range(1, len(head) + 1):
                c = ws.cell(i, j)
                if isinstance(c.value, str) and FI.group_of(head[j - 1]) in ('账号', '对方账号'):
                    c.value = FI.clean_acct(c.value)[0]
            for j, v in (g[1] if g else {}).items():
                if h1[j] in head and FI.blank(ws.cell(i, head.index(h1[j]) + 1).value):
                    ws.cell(i, head.index(h1[j]) + 1).value = v
        for h in [h for h in extra if h in full]:
            j, vals = full.index(h), None
            vals = [[g[0][j]] if g else None for g in got]
            if h in head:                       # 上次就有的列:只更新说明,补空着的
                for i, v in enumerate(vals, 2):
                    c = ws.cell(i, head.index(h) + 1)
                    if v and (h in live or (v[0] and FI.blank(c.value))):
                        c.value = v[0]
                continue
            before = [x for x in full[:j] if x in head]
            pos = head.index(before[-1]) + 2 if before else 1
            _insert_cols(ws, pos, [h], vals)
            head.insert(pos - 1, h)
    finish_book(wb, [(t[0], t[5]) for t in flows], facts or FI.Facts(), widths)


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


def _drop_number_names(res):
    """按卡号查询的反馈,「查询对象名称」写的就是卡号:不是户名,当没写。"""
    num = re.compile(r'[\d*\s_-]{8,}')
    for o in res.meta.get('own_accounts') or []:
        if num.fullmatch(o.get('name') or ''):
            o['name'] = ''
    for r in res.records:
        if num.fullmatch(r.get('own_name') or ''):
            r['own_name'] = ''


def fill_own(res, name, book_res=None):
    """表里没有本方账号列的:用表头上面写的、同一文件账户信息表里唯一的账户、文件名里的卡号账号,
    补进识别结果。这样账户汇总、透视表、数据包和整理页说的是同一个账户。"""
    from .accounts import _bank_of
    from .flowcore import statement_parser as SP
    if res:
        _drop_number_names(res)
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
