# -*- coding: utf-8 -*-
"""账户汇总的「可疑交易」页:粗筛,只列出值得先看一眼的交易。

三类(规则与 Case Intel 资金审查同一套词表 / 节日日期,门槛取资金审查的默认值):
  1. 大额存取现:单笔 5 万元以上的存现、取现;
  2. 和不常往来的个人之间的大额转账:对方是个人(不是单位、不是本人),单笔 5 万元以上,
     且这个人在此人全部流水里只出现过几次;
  3. 节日前后给个人的转账:春节、中秋前 15 天内 2000 元以上;情人节、5·20、七夕等
     表白类日子 2000 元以上,或 520、1314 这类金额,或 200 元(微信红包上限)。

理财 / 基金 / 证券 / 定期的买进赎回、本人账户之间互转都不算。
只是提示,不下结论;深入分析(亲属关系、资金链路、存取现配对……)在 Case Intel 的资金审查里做。
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal

BIG = Decimal(50000)              # 大额起点(Case Intel 资金审查 big_amount 默认值)
FESTIVAL_MIN = Decimal(2000)      # 节日前后给个人转账起点
RARE_MAX = 3                      # 对方在全部流水里出现不超过几笔算"不常往来"
RED_PACKET = 20000                # 200 元(分):微信单个红包上限
MAX_PER_KIND = 500                # 每类最多列多少笔(按金额从大到小)

KINDS = ('大额存取现', '和不常往来个人的大额转账', '节日前后给个人的转账')

_SPACE = re.compile(r'\s+')


def _name(s):
    return _SPACE.sub('', s or '')


def screen(parsed, own_numbers, holder_names):
    """parsed:已跨文件去重的识别结果;own_numbers:此人名下账号 / 卡号;holder_names:此人户名。
    返回 (rows, counts),rows 按类型、金额从大到小排好。"""
    from .flowcore import festivals as FE
    from .flowcore import fund_kinds as FK
    from .flowcore import names as NM
    from .flowcore import quick_tools as QT
    from .flowcore import statement_parser as SP

    own = {SP._norm_acct(n) for n in own_numbers if n}
    holders = {_name(n) for n in holder_names if n}

    recs = []
    for p in parsed:
        if not p.res:
            continue
        for r in p.res.records:
            recs.append((p.filename, r))

    def cp_key(r):
        acct = SP._norm_acct(r.get('counterpart_account') or '')
        return _name(r.get('counterpart')) or acct

    seen = Counter(cp_key(r) for _f, r in recs if cp_key(r))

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
                'remark': ' '.join(x for x in (r.get('remark'), r.get('tx_type')) if x),
                'why': why, 'file': fname, 'row': r.get('row_no') or ''})

        if QT._CASH.search(text):
            if a >= BIG:
                add('大额存取现', f'单笔{"存现" if is_in else "取现"} {a:,.2f} 元')
            continue
        person = bool(cp) and cp not in holders and NM.is_person_name(cp)
        if not person:
            continue
        if a >= BIG and seen.get(cp_key(r), 0) <= RARE_MAX:
            n = seen.get(cp_key(r), 0)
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
        if eve and a >= FESTIVAL_MIN:
            why = f'{eve},{"收到" if is_in else "转给"}个人 {a:,.2f} 元'
        elif love and (a >= FESTIVAL_MIN or cents in FE.LOVE_AMOUNTS or cents == RED_PACKET):
            why = f'{love}当天,{"收到" if is_in else "转给"}个人 {a:,.2f} 元'
        if why:
            add('节日前后给个人的转账', why + (f'(金额 {tag})' if tag else ''))

    rows, counts = [], {}
    for k in KINDS:
        lst = sorted(out[k], key=lambda x: (-x['amount'], x['date']))
        counts[k] = len(lst)
        rows.extend(lst[:MAX_PER_KIND])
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
               + ','.join(f'{k} {counts[k]} 笔' for k in KINDS) + '。'])
    ws['A1'].font = Font(bold=True, size=12)
    ws.append(['只是提示,不下结论。规则:单笔 5 万元以上的存取现;对方是个人(不是单位、不是本人)、'
               '单笔 5 万元以上且全部流水里只往来 3 笔以内;春节 / 中秋前 15 天内给个人(或收个人)2000 元以上,'
               '情人节 / 5·20 / 七夕等 2000 元以上或 520、1314、200 这类金额。'
               '理财证券定期的买进赎回、本人账户之间互转不算。'])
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
        if counts[k] > MAX_PER_KIND:
            ws.append([f'{k}共 {counts[k]} 笔,这里只列金额最大的 {MAX_PER_KIND} 笔。'])
    return ws
