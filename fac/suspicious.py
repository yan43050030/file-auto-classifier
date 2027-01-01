# -*- coding: utf-8 -*-
"""账户汇总的「可疑交易」页:粗筛,只列出值得先看一眼的交易。

五类(规则与 Case Intel 资金审查同一套词表 / 节日日期,门槛默认取资金审查的默认值,可在「设置」里改):
  1. 大额存取现:单笔 5 万元以上的存现、取现(没有对方账号、摘要是现金类的才算存取现);
  2. 和不常往来的个人之间的大额转账:对方是个人(不是单位、不是本人),单笔 5 万元以上,
     且这个人在此人全部流水里只出现过几次(同一个人有时只写户名、有时只写账号,合在一起数);
  3. 节日前后给个人的转账:春节、中秋前 15 天内 2000 元以上;情人节、5·20、七夕等
     表白类日子 2000 元以上,或 520、1314 这类金额,或 200 元(微信红包上限);
  4. 大额消费(房产、车辆等):付给房地产、汽车销售、珠宝等单位,单笔 5 万元以上;
  5. 生日转账:本人(及登记的家属)生日前 3 天到当天收到个人 2000 元以上;本人在对方生日前 3 天到当天
     转给个人 2000 元以上(对方证件号要在流水里、且通过校验)。阳历、阴历生日都算(和 Case Intel 同一口径)。

理财 / 基金 / 证券 / 定期的买进赎回、本人账户之间互转都不算。
只是提示,不下结论;深入分析(亲属关系、资金链路、存取现配对……)在 Case Intel 的资金审查里做。
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal
from functools import lru_cache

# 默认门槛(Case Intel 资金审查的默认值);「设置 → 高级设置 → 可疑交易粗筛」可改,存在配置里
DEFAULTS = {'big': 50000,          # 大额起点(存取现、和个人转账)
            'consume': 50000,      # 大额消费起点
            'festival': 2000,      # 节日前后给个人转账起点
            'rare': 3,             # 对方在全部流水里出现不超过几笔算"不常往来"
            'birthday': 2000,      # 生日转账起点
            'birthday_before': 3,  # 生日前几天算(含当天)
            'birthday_after': 0,   # 生日后几天也算
            'max_per_kind': 500}   # 每类最多列多少笔(按金额从大到小)
_ZERO_OK = ('birthday_before', 'birthday_after')   # 这两项可以是 0
RED_PACKET = 20000                # 200 元(分):微信单个红包上限
# 兼容旧名字
BIG = Decimal(DEFAULTS['big'])
FESTIVAL_MIN = Decimal(DEFAULTS['festival'])
RARE_MAX = DEFAULTS['rare']
MAX_PER_KIND = DEFAULTS['max_per_kind']

KINDS = ('大额存取现', '和不常往来个人的大额转账', '节日前后给个人的转账', '大额消费(房产、车辆等)', '生日转账')

# 大额消费:对方 / 摘要里出现这些词,且对方是单位
_CONSUME = re.compile(
    r'房地产|地产|置业|售楼|房产|不动产|产权交易|商品房|购房|房款|首付|契税|'
    r'汽车|汽贸|车业|车行|4S|４Ｓ|二手车|机动车|购车|车款|'
    r'珠宝|黄金|金店|首饰|钻石|奢侈|名表|拍卖|游艇', re.I)
_CONSUME_TAG = (('房产', re.compile(r'房地产|地产|置业|售楼|房产|不动产|产权交易|商品房|购房|房款|首付|契税')),
                ('车辆', re.compile(r'汽车|汽贸|车业|车行|4S|４Ｓ|二手车|机动车|购车|车款', re.I)),
                ('珠宝奢侈品', re.compile(r'珠宝|黄金|金店|首饰|钻石|奢侈|名表|拍卖|游艇')))

_SPACE = re.compile(r'\s+')


def _name(s):
    return _SPACE.sub('', s or '')


def rules():
    """当前门槛:默认值 + 配置文件里改过的。"""
    out = dict(DEFAULTS)
    try:
        from . import config as conf
        got = (conf.load_config() or {}).get('sus_rules') or {}
        for k in out:
            if k in got:
                v = int(got[k])
                if v > 0 or (v == 0 and k in _ZERO_OK):
                    out[k] = v
    except Exception:
        pass
    return out


def rules_text(rl=None):
    rl = rl or rules()
    return (f'单笔 {rl["big"] / 10000:g} 万元以上的存取现(没有对方账号、摘要是现金类);对方是个人(不是单位、不是本人)、'
            f'单笔 {rl["big"] / 10000:g} 万元以上且全部流水里只往来 {rl["rare"]} 笔以内(同一人的户名、账号合在一起数);'
            f'春节 / 中秋前 15 天内给个人(或收个人){rl["festival"]:,} 元以上,情人节 / 5·20 / 七夕等 {rl["festival"]:,} 元以上'
            f'或 520、1314、200 这类金额;付给房地产、汽车销售、珠宝等单位单笔 {rl["consume"] / 10000:g} 万元以上;'
            f'本人(及登记的家属)生日{_window_text(rl)}收到个人 {rl["birthday"]:,} 元以上,或在对方生日{_window_text(rl)}'
            f'转给个人 {rl["birthday"]:,} 元以上(阳历、阴历生日都算;对方生日要流水里有对方证件号,没有就筛不了这个方向)。'
            '理财证券定期的买进赎回、本人账户之间互转不算。')


def _window_text(rl):
    b, a = rl['birthday_before'], rl['birthday_after']
    s = f'前 {b} 天到当天' if b else '当天'
    return s + (f'及之后 {a} 天' if a else '')


def birth_list(ids, label):
    """[(证号…)] → [{'who': 标签, 'birth': date, 'id15': bool}],只留通过校验的身份证号。"""
    from .idcard import birth_of
    out, seen = [], set()
    for pid in ids:
        d, is15 = birth_of(pid)
        if d and d not in seen:
            seen.add(d)
            out.append({'who': label, 'birth': d, 'id15': is15})
    return out


@lru_cache(maxsize=50_000)             # 同一天、同一个生日只算一次
def _near(LU, *a):
    return LU.near_birthday(*a)


def screen(parsed, own_numbers, holder_names, rl=None, births=None, family=None):
    """parsed:已跨文件去重的识别结果;own_numbers:此人名下账号 / 卡号;holder_names:此人户名。
    rl:门槛(默认读设置)。
    births:本人及家属的生日 [{'who': '本人张三', 'birth': date, 'id15': bool}](生日转账的收方方向;没有就不筛);
    family:已知家属 [(姓名, 证号)];None 表示没有家属登记表 —— 不排除家属,命中的标「关系未核」。
    返回 (rows, counts),rows 按类型、金额从大到小排好。"""
    from .flowcore import lunar as LU
    from .idcard import birth_of
    from .flowcore import festivals as FE
    from .flowcore import fund_kinds as FK
    from .flowcore import names as NM
    from .flowcore import cash_kind
    from .flowcore import statement_parser as SP

    rl = {**DEFAULTS, **(rl or rules())}
    big, consume_min, fest_min = Decimal(rl['big']), Decimal(rl['consume']), Decimal(rl['festival'])
    bday_min, b_before, b_after = Decimal(rl['birthday']), rl['birthday_before'], rl['birthday_after']
    births = births or []
    fam_names = {_name(n) for n, _i in (family or []) if n}
    fam_ids = {re.sub(r'\s', '', i).upper() for _n, i in (family or []) if i}
    own = {SP._norm_acct(n) for n in own_numbers if n}
    holders = {_name(n) for n in holder_names if n}

    recs = []
    for p in parsed:
        if not p.res:
            continue
        for r in p.res.records:
            recs.append((p.filename, r))

    # 对手身份:有账号按账号;只写了户名的,若这个户名只对应过一个账号,算同一个人
    name_accts = {}
    for _f, r in recs:
        acct = SP._norm_acct(r.get('counterpart_account') or '')
        nm = _name(r.get('counterpart'))
        if acct and nm:
            name_accts.setdefault(nm, set()).add(acct)

    def cp_key(r):
        acct = SP._norm_acct(r.get('counterpart_account') or '')
        if acct:
            return 'A:' + acct
        nm = _name(r.get('counterpart'))
        if not nm:
            return ''
        accts = name_accts.get(nm)
        if accts and len(accts) == 1:
            return 'A:' + next(iter(accts))
        return 'N:' + nm

    from . import notes
    cols = notes.columns(r for _f, r in recs)
    seen = Counter(k for k in (cp_key(r) for _f, r in recs) if k)
    # 户名对应几个账号的:这个人往来笔数按户名合计
    name_total = Counter()
    for _f, r in recs:
        nm = _name(r.get('counterpart'))
        if nm:
            name_total[nm] += 1

    out = {k: [] for k in KINDS}
    for fname, r in recs:
        amt = r.get('amount')
        if amt is None or amt == 0:
            continue
        a = abs(Decimal(amt))
        cents = int(a * 100)
        text = ' '.join(x for x in (r.get('remark'), r.get('channel'), r.get('tx_type')) if x)
        cp = _name(r.get('counterpart'))
        cp_acct = SP._norm_acct(r.get('counterpart_account') or '')
        if cp_acct and cp_acct in own:
            continue                                    # 本人账户之间互转
        if FK.round_trip(' '.join(x for x in (text, r.get('counterpart')) if x),
                         r.get('counterpart_account') or '', int(Decimal(amt) * 100)):
            continue                                    # 理财 / 证券 / 定期 买进赎回
        is_in = amt > 0

        def add(kind, why):
            out[kind].append({
                'kind': kind, 'date': r.get('tx_date') or '', 'time': r.get('tx_time') or '',
                'name': '', 'own': r.get('own_account') or r.get('own_card') or '',
                'dir': '收入' if is_in else '支出', 'amount': a,
                'counterpart': r.get('counterpart') or '', 'cp_account': r.get('counterpart_account') or '',
                'remark': ' '.join(x for x in (notes.text(r, cols), r.get('tx_type')) if x),
                'why': why, 'file': fname, 'row': r.get('row_no') or ''})

        # 存取现:摘要是现金类、且没有对方账号("ATM 转账给某人"这类有对方账号的照常往下查)
        person = bool(cp) and cp not in holders and NM.is_person_name(cp)
        if cash_kind.side(not is_in, text, cp_acct, '' if cp in holders else r.get('counterpart') or ''):
            if a >= big:
                add('大额存取现', f'单笔{"存现" if is_in else "取现"} {a:,.2f} 元')
            continue
        if not is_in and a >= consume_min and not person:
            hay = ' '.join(x for x in (r.get('counterpart'), text) if x)
            if _CONSUME.search(hay) and (NM.is_org(cp) or not cp or _CONSUME.search(cp)):
                tag = next((t for t, rx in _CONSUME_TAG if rx.search(hay)), '')
                add('大额消费(房产、车辆等)', f'付给{"单位" if cp else "对方"}{tag and "(" + tag + "类)"} {a:,.2f} 元')
                continue
        if not person:
            continue
        k = cp_key(r)
        n = seen.get(k, 0)
        if k.startswith('N:'):
            n = max(n, name_total.get(cp, 0))
        if a >= big and n <= rl['rare']:
            add('和不常往来个人的大额转账',
                f'{"收到" if is_in else "转给"}个人 {a:,.2f} 元;此人在全部流水里只往来 {n} 笔')
        try:
            d = date.fromisoformat((r.get('tx_date') or '')[:10])
        except ValueError:
            continue
        eve = FE.festival_eve(d)
        love = FE.love_day(d)
        tag = FE.LOVE_AMOUNTS.get(cents) or FE.LUCKY_AMOUNTS.get(cents) or ''
        why = ''
        if eve and a >= fest_min:
            why = f'{eve},{"收到" if is_in else "转给"}个人 {a:,.2f} 元'
        elif love and (a >= fest_min or cents in FE.LOVE_AMOUNTS or cents == RED_PACKET):
            why = f'{love}当天,{"收到" if is_in else "转给"}个人 {a:,.2f} 元'
        if why:
            add('节日前后给个人的转账', why + (f'(金额 {tag})' if tag else ''))

        # 生日转账:对方是家属的不算;没有家属登记表时照列,标「关系未核」
        if a < bday_min:
            continue
        cp_id = re.sub(r'\s', '', str(r.get('counterpart_id_card') or '')).upper()
        if cp in fam_names or (cp_id and cp_id in fam_ids):
            continue
        hits = []
        if is_in:
            for b in births:
                hit = _near(LU, b['birth'], d, b_before, b_after)
                if hit:
                    hits.append(f'{b["who"]}{hit[0]}{LU.gap_text(hit[1])},收到个人 {a:,.2f} 元'
                                + (';本人证号是 15 位,待核' if b.get('id15') else ''))
                    break
        elif cp_id:
            cb, is15 = birth_of(cp_id)
            hit = _near(LU, cb, d, b_before, b_after) if cb else None
            if hit:
                hits.append(f'对方{r.get("counterpart") or ""}(证件号显示 {cb.isoformat()} 出生){hit[0]}'
                            f'{LU.gap_text(hit[1])},转给个人 {a:,.2f} 元'
                            + (';对方证件号是 15 位,待核' if is15 else ''))
        if hits:
            tags = []
            if a >= big:
                tags.append('大额')
            if n <= rl['rare']:
                tags.append(f'不常往来(全部流水里只往来 {n} 笔)')
            if family is None:
                tags.append('关系未核')
            add('生日转账', hits[0] + (';' + '、'.join(tags) if tags else ''))

    rows, counts = [], {}
    for k in KINDS:
        lst = sorted(out[k], key=lambda x: (-x['amount'], x['date']))
        counts[k] = len(lst)
        rows.extend(lst[:rl['max_per_kind']])
    return rows, counts


def write_sheet(wb, rows, counts, accounts):
    """在账户汇总工作簿里加「可疑交易」页(排在第二页)。"""
    from openpyxl.styles import Alignment, Font, PatternFill
    from .flowcore import quick_tools as QT

    names = {}
    for a in accounts:
        for n in (a.get('account'), a.get('card')):
            if n:
                names[n] = a.get('name') or ''
    ws = wb.create_sheet('可疑交易', 1)
    total = sum(counts.values())
    ws.append([f'粗筛出 {total} 笔值得先看的交易:'
               + ','.join(f'{k} {counts.get(k, 0)} 笔' for k in KINDS) + '。'])
    ws['A1'].font = Font(bold=True, size=12)
    rl = rules()
    ws.append(['只是提示,不下结论。规则:' + rules_text(rl) + '门槛可在软件「设置 → 高级设置」里改。'])
    ws.append(['亲属关系、资金来源去向、存取现配对等深入分析,请导入 Case Intel 在「资金审查」里做。'])
    ws.append([])
    head = ['类型', '日期', '时间', '本方户名', '本方账户', '收/支', '金额', '对方户名', '对方账号',
            '摘要', '为什么列出', '来源文件', '原表行号']
    ws.append(head)
    hr = ws.max_row
    for c in ws[hr]:
        c.font = Font(bold=True)
        c.fill = PatternFill('solid', fgColor='FDE68A')
    if not rows:
        ws.append(['没有符合条件的交易。'])
    for x in rows:
        ws.append([x['kind'], x['date'], x['time'], names.get(x['own'], ''), x['own'], x['dir'],
                   QT._cell(f'{x["amount"]:.2f}', True), x['counterpart'], x['cp_account'],
                   x['remark'], x['why'], x['file'], x['row']])
    for col, w in zip('ABCDEFGHIJKLM', (26, 11, 9, 10, 22, 6, 14, 16, 22, 24, 46, 30, 8)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=hr + 1):
        row[6].number_format = '#,##0.00'
        row[10].alignment = Alignment(wrap_text=True, vertical='top')
        for i in (4, 8):
            row[i].number_format = '@'
    for rr in (2, 3):
        ws.cell(rr, 1).font = Font(color='808080')
    ws.freeze_panes = ws.cell(hr + 1, 1)
    if rows:
        ws.auto_filter.ref = f'A{hr}:M{ws.max_row}'
    for k in KINDS:
        if counts.get(k, 0) > rl['max_per_kind']:
            ws.append([f'{k}共 {counts[k]} 笔,这里只列金额最大的 {rl["max_per_kind"]} 笔。'])
    return ws
