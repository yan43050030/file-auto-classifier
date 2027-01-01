# -*- coding: utf-8 -*-
"""给整理好的流水加 Excel 原生数据透视表(可拖动字段)。

- 「透视数据」:由认出的流水生成的规整明细 —— 日期、年月、本方户名 / 账户、收付、金额、收入、支出、
  净额、对方户名 / 账号、摘要、交易类型、资金性质(理财等往返标出)。
- 「透视表」:Excel / WPS 里真正的数据透视表,打开即是"按对手:收入笔数 / 金额、支出笔数 / 金额、
  差额(收-支)、合计笔数",可以把「年月」「本方账户」「对方账号」「摘要」等字段随意拖到行、列、筛选。
  「对手」和「对手透视」页同一口径:没有对方户名的按账号或摘要分开列,不混成一行。

透视表带完整的数据缓存,同时设成"打开时刷新";用 openpyxl 的透视表对象写出,
不需要 Excel / COM,任何电脑都能生成。
"""

from collections import OrderedDict, defaultdict
from decimal import Decimal

DATA_SHEET = '透视数据'
PIVOT_SHEET = '透视表'

# (列名, 类型) —— 's' 文本(可拖到行 / 列 / 筛选),'n' 数值(拖到值)
FIELDS = [('交易日期', 's'), ('年月', 's'), ('年', 's'), ('本方户名', 's'), ('本方账户', 's'),
          ('收付', 's'), ('金额', 'n'), ('收入', 'n'), ('支出', 'n'), ('净额(收-支)', 'n'),
          ('对手', 's'), ('对方户名', 's'), ('对方账号', 's'), ('摘要', 's'), ('交易类型', 's'), ('资金性质', 's'),
          ('对手类型', 's'), ('时段', 's'), ('金额档', 's'), ('提示', 's')]

# 透视表上方的筛选
PAGES = ('资金性质', '本方账户', '对手类型', '时段', '金额档')
TOP = len(PAGES) + 2                # 透视表表头所在的行

PT_NAME = '对手资金透视表'        # 透视表名;旧版叫「资金透视」「对手资金透视」,遇到就换成新版
OLD_PT = ('对手资金透视', '资金透视')
VIEW_SHEET = PIVOT_SHEET + '-概览'


def cp_label(r):
    """对手:有户名用户名(同名多个账号合在一起,账号可再拖到行里展开);没户名有账号用账号;
    都没有按摘要分开(理财、结息、取现……),和「对手透视」页一个口径。"""
    name = (r.get('counterpart') or '').strip()
    if name:
        return name
    acct = (r.get('counterpart_account') or '').strip()
    if acct:
        return f'（无户名）{acct}'
    memo = (r.get('remark') or r.get('tx_type') or '').strip()
    return f'（无对方户名）{memo}' if memo else '（无对方户名）'


def cp_sheet_rows(res):
    """「对手透视」页有几行对手(按户名 + 账号分;没户名的按摘要分)。"""
    from .flowcore import statement_parser as SP
    keys = set()
    for r in res.records:
        name = (r.get('counterpart') or '').strip()
        acct = (r.get('counterpart_account') or '').strip()
        keys.add((name, SP._norm_acct(acct)) if (name or acct)
                 else ('', '', (r.get('remark') or r.get('tx_type') or '').strip()))
    return len(keys)


_EXTRA_KEYS = {'branch', 'cp_bank', 'currency'}      # 识别时补进 raw 的英文键,不是原表的列


def raw_columns(res):
    """原表的全部列(按原表顺序;某行这一列是空的不影响顺序)。"""
    order: list = []
    seen = set()
    for r in res.records:
        prev = None
        for k in (r.get('raw') or {}):
            if k in _EXTRA_KEYS or str(k).startswith('Unnamed'):
                continue
            if k not in seen:
                seen.add(k)
                order.insert(order.index(prev) + 1 if prev in seen and prev in order else len(order), k)
            prev = k
    return order


def table(res, bank='', own_info=None):
    """透视数据的 (字段, 行):前面是整理好的字段,后面是「原表行号」和原表全部列(原样,文字)。"""
    raw_cols = raw_columns(res)
    mine = {f for f, _ in FIELDS} | {'原表行号'}
    fields = list(FIELDS) + [('原表行号', 's')]
    used = set(mine)
    from .own_account import fen_columns
    fen = set(fen_columns(res, raw_cols))
    for i, h in enumerate(raw_cols):           # 和整理好的字段重名的加「(原表)」;透视表字段名不能重复
        n = f'{h}(原表)' if str(h) in mine else str(h) or '(无表头)'
        if i in fen:                           # 原样的分,写明免得和「金额」混着加
            n = f'{h}(原表,单位是分)'
        k = 1
        while n in used:
            k += 1
            n = f'{h}(原表{k})'
        used.add(n)
        fields.append((n, 's'))
    rows = rows_from_records(res, bank, raw_cols, own_info)
    return fields, rows


def skipped_note(res):
    """原表里没进透视数据的行:原因、几行、行号(前几个)。"""
    from .flowcore import statement_parser as SP
    parts = []
    for k, rows in (getattr(res, 'skipped', None) or {}).items():
        if not rows:
            continue
        nos = '、'.join(str(x) for x in rows[:8]) + ('…' if len(rows) > 8 else '')
        parts.append(f'{SP.SKIP_REASONS.get(k, k)} {len(rows)} 行(行号 {nos})')
    return ';'.join(parts)


def _row_key(v):
    """行号排序用:一个工作簿有几张流水表时,后面的表行号是「表名!行号」这样的字符串。"""
    sheet, _, n = str(v if v is not None else '').rpartition('!')
    return sheet, int(n) if n.isdigit() else 0, n


def tagged(res, recs, own_info=None):
    """识别结果 → 分好类的流水(flow_tags),和 recs 一一对应。own_info:这个人已知的 (账号卡号, 户名)。"""
    from . import flow_tags as FT
    nums, names = own_info or ((), ())
    own = res.meta.get('own_accounts') or []
    return FT.annotate([FT.of_record(r) for r in recs],
                       list(nums) + [o.get(k) for o in own for k in ('account', 'card')],
                       list(names) + [o.get('name') for o in own])


def rows_from_records(res, bank='', raw_cols=(), own_info=None):
    """SP.ParseResult → 透视数据的行(按时间排好)。raw_cols 给了就在后面接上原表行号和原表这些列。"""
    from . import flow_tags as FT
    from .flowcore import fund_kinds as FK
    own = {o['account']: o for o in res.meta.get('own_accounts') or []}
    out = []
    recs = sorted(res.records, key=lambda r: (r['tx_date'], r.get('tx_time') or '', _row_key(r.get('row_no'))))
    for r, tag in zip(recs, tagged(res, recs, own_info)):
        amt = Decimal(str(r['amount']))
        oa = r.get('own_account') or ''
        o = own.get(oa) or {}
        acct = ' '.join(filter(None, [o.get('bank') or bank, o.get('card') or r.get('own_card') or oa]))
        cp = (r.get('counterpart') or '').strip()
        memo = (r.get('remark') or '').strip()
        kind = FK.round_trip(' '.join(filter(None, [memo, r.get('channel'), r.get('tx_type'), cp])),
                             r.get('counterpart_account') or '', int(amt * 100))
        d = r['tx_date'][:10]
        raw = r.get('raw') or {}
        out.append([d, d[:7], d[:4], o.get('name') or r.get('own_name') or '', acct or '(未写账号)',
                    '收' if amt > 0 else '付', float(abs(amt)), float(amt) if amt > 0 else None,
                    float(-amt) if amt < 0 else None, float(amt),
                    FT.cp_name(tag) if tag['real'] else cp_label(r), cp or '（无对方户名）', (r.get('counterpart_account') or '').strip(),
                    memo, (r.get('tx_type') or '').strip(), FK.NAMES[kind] + '往返' if kind else '一般收支',
                    tag['cptype'], tag['period'], tag['band'], '、'.join(tag['tags']) or '(无)']
                   + ([str(r.get('row_no', ''))] + [_clean_text(raw.get(h, '')) for h in raw_cols] if raw_cols else []))
    return out


_WIDTH = {'交易日期': 12, '年月': 9, '年': 6, '本方户名': 12, '本方账户': 28, '收付': 6, '金额': 15,
          '收入': 15, '支出': 15, '净额(收-支)': 15, '对方户名': 24, '对方账号': 22, '摘要': 32,
          '交易类型': 12, '资金性质': 16, '对手类型': 11, '时段': 14, '金额档': 13, '提示': 20}


def _light_style(ws, n, fields=FIELDS):
    """明细页只设表头、列宽、金额格式(逐格加边框太慢,几万行的流水要几十秒)。
    原表的列表头用浅灰底,和整理好的字段分开。"""
    from openpyxl.styles import Alignment, Font, PatternFill
    head = PatternFill('solid', fgColor='DCE6F1')
    raw_head = PatternFill('solid', fgColor='EDEDED')
    for j, (name, typ) in enumerate(fields, 1):
        c = ws.cell(1, j)
        c.font = Font(bold=True)
        c.fill = head if j <= len(FIELDS) else raw_head
        c.alignment = Alignment(horizontal='center')
        ws.column_dimensions[_col(j)].width = _WIDTH.get(name, 12)
        if typ == 'n':
            for (cell,) in ws.iter_rows(min_row=2, max_row=n + 1, min_col=j, max_col=j):
                cell.number_format = '#,##0.00'
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:{_col(len(fields))}{n + 1}'


def _col(n):
    s = ''
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def add_pivot(wb, rows, title_suffix='', cp_rows=0, fields=FIELDS, skipped=''):
    """在工作簿里加「透视数据」和「透视表」两页。rows 为 rows_from_records 的结果。
    返回 (数据页名, 透视页名);没有数据时返回 None。"""
    if not rows:
        return None
    from openpyxl.pivot.cache import CacheDefinition, CacheField, CacheSource, SharedItems, WorksheetSource
    from openpyxl.pivot.fields import Index, Missing, Number, Text
    from openpyxl.pivot.record import Record, RecordList
    from openpyxl.pivot.table import (DataField, FieldItem, Location, PivotField, PivotTableStyle,
                                      PageField, RowColField, TableDefinition)
    from openpyxl.styles import Font

    def free(want):
        t, k = want[:31], 1
        while t in wb.sheetnames:
            k += 1
            t = f'{want[:28]}{k}'
        return t
    dname, pname = free(DATA_SHEET + title_suffix), free(PIVOT_SHEET + title_suffix)

    # ---- 透视数据 ----
    ds = wb.create_sheet(dname)
    ds.append([f for f, _ in fields])
    for r in rows:
        ds.append(r)
    _light_style(ds, len(rows), fields)
    ref = f'A1:{_col(len(fields))}{len(rows) + 1}'

    # ---- 缓存:文本字段列出全部取值,数值字段记最小最大(收入 / 支出 空着的记空) ----
    idx = {}
    cfields = []
    n_fixed = len(FIELDS)
    for j, (name, typ) in enumerate(fields):
        col = [r[j] for r in rows]
        if j >= n_fixed:                 # 原表的列:不列取值,记录里直接写文字(快,几万行也不慢)
            si = SharedItems(containsBlank=True if any(v == '' for v in col) else None)
        elif typ == 's':
            uniq = list(OrderedDict.fromkeys(str(v) for v in col))
            idx[j] = {v: i for i, v in enumerate(uniq)}
            si = SharedItems(_fields=[Text(v=v) for v in uniq], count=len(uniq))
        else:
            nums = [v for v in col if v is not None] or [0.0]
            blank = any(v is None for v in col)
            si = SharedItems(containsSemiMixedTypes=blank, containsString=False, containsNumber=True,
                             containsBlank=blank or None,
                             containsInteger=all(float(v).is_integer() for v in nums),
                             minValue=min(nums), maxValue=max(nums))
        cfields.append(CacheField(name=name, numFmtId=0, sharedItems=si))

    # 记录直接拼成 XML(openpyxl 逐个对象写,5 万行 × 几十列要一两分钟),保存后由 clean_package 放进去
    wb._fac_records = getattr(wb, '_fac_records', []) + [_records_xml(rows, fields, idx, n_fixed)]
    records = RecordList(r=[])
    cache = CacheDefinition(refreshOnLoad=True, createdVersion=6, refreshedVersion=6,
                            minRefreshableVersion=3, recordCount=len(rows),
                            cacheSource=CacheSource(type='worksheet',
                                                    worksheetSource=WorksheetSource(ref=ref, sheet=dname)),
                            cacheFields=cfields)
    cache.records = records

    # ---- 透视表:行 = 对手(按往来金额从大到小),值 = 收入笔数 / 金额、支出笔数 / 金额、差额、合计笔数 ----
    names = [f for f, _ in fields]
    f_row, f_pages = names.index('对手'), [names.index(n) for n in PAGES]   # 资金性质选「一般收支」= 账户汇总口径
    f_amt, f_in, f_out, f_net = (names.index(k) for k in ('金额', '收入', '支出', '净额(收-支)'))
    # (名称, 字段, 汇总方式, 数字格式 id, 本地算法)
    VALS = [('收入笔数', f_in, 'count', 3), ('收入金额', f_in, 'sum', 4),
            ('支出笔数', f_out, 'count', 3), ('支出金额', f_out, 'sum', 4),
            ('差额(收-支)', f_net, 'sum', 4), ('合计笔数', f_amt, 'count', 3)]
    tot = defaultdict(float)
    for r in rows:
        tot[str(r[f_row])] += r[f_amt]
    row_order = sorted(idx[f_row], key=lambda v: (-tot[v], v))
    pfs = []
    for j, (name, typ) in enumerate(fields):
        if j == f_row:
            items = [FieldItem(x=idx[j][v]) for v in row_order] + [FieldItem(t='default')]
            pfs.append(PivotField(axis='axisRow', showAll=False, items=items))
        elif j in f_pages:
            items = [FieldItem(x=idx[j][v]) for v in sorted(idx[j])] + [FieldItem(t='default')]
            pfs.append(PivotField(axis='axisPage', showAll=False, items=items))
        elif j in (f_amt, f_in, f_out, f_net):
            pfs.append(PivotField(dataField=True, showAll=False))
        else:
            pfs.append(PivotField(showAll=False))
    n_rows, n_vals = len(row_order), len(VALS)
    loc = Location(ref=f'A{TOP}:{_col(1 + n_vals)}{TOP + n_rows + 1}',
                   firstHeaderRow=0, firstDataRow=1, firstDataCol=1, rowPageCount=len(PAGES), colPageCount=1)
    pt = TableDefinition(
        name=PT_NAME, cacheId=len(getattr(wb, '_pivots', [])) + 1, dataCaption='值',
        grandTotalCaption='总计',
        applyNumberFormats=False, applyBorderFormats=False, applyFontFormats=False,
        applyPatternFormats=False, applyAlignmentFormats=False, applyWidthHeightFormats=True,
        updatedVersion=6, minRefreshableVersion=3, createdVersion=6,
        # 不让 Excel 刷新时自动调列宽:会按整列内容调,D1 的说明文字把 D 列撑得特别宽
        useAutoFormatting=False,
        itemPrintTitles=True, indent=0, outline=True, outlineData=True, multipleFieldFilters=False,
        rowHeaderCaption='对手',
        location=loc, pivotFields=pfs,
        pageFields=[PageField(fld=f, hier=-1) for f in f_pages],
        rowFields=[RowColField(x=f_row)],
        colFields=[RowColField(x=-2)],
        dataFields=[DataField(name=n, fld=f, subtotal=sub, baseField=0, baseItem=0, numFmtId=fmt)
                    for n, f, sub, fmt in VALS],
        pivotTableStyleInfo=PivotTableStyle(name='PivotStyleMedium9', showRowHeaders=True,
                                            showColHeaders=True, showRowStripes=False,
                                            showColStripes=False, showLastColumn=True))
    pt.cache = cache

    ps = wb.create_sheet(pname)
    for i, n in enumerate(PAGES, 1):
        ps.cell(i, 1, n)
        ps.cell(i, 2, '(全部)')
    note = ('数据透视表:筛选「资金性质」选「一般收支」= 不含理财等往返(与账户汇总口径一致);'
            '「对手类型」分个人、单位、支付平台、本人账户……;'
            '可把右侧字段(年月、提示、对方账号、摘要……)拖到行、列、筛选;'
            '数据在「' + dname + '」页。没显示字段列表时,点一下表格里任意单元格。')
    if cp_rows and cp_rows != n_rows:
        note += (f'本表 {n_rows} 个对手按户名合并;「对手透视」页 {cp_rows} 行是按户名 + 账号分开列的,'
                 '同一户名有几个账号就占几行。要按账号看,把「对方账号」拖到行里「对手」下面。')
    if len(fields) > len(FIELDS):
        note += (f'「{dname}」页是完整明细:前 {len(FIELDS)} 列是整理好的字段,后面是原表行号和原表全部 '
                 f'{len(fields) - len(FIELDS) - 1} 列(原样);双击透视表里的数字,弹出的明细也带这些列。')
    if skipped:
        note += '原表中没算作交易、不在透视里的行:' + skipped + '。这些行在原工作表里可以看到。'
    ps['D1'] = note
    ps['D1'].font = Font(color='808080')
    # 先把透视结果写进单元格(不开 Excel 也能看;Excel 打开时会按缓存刷新)
    ps.cell(TOP, 1, '对手')
    for k, (n, *_rest) in enumerate(VALS):
        ps.cell(TOP, 2 + k, n)
    agg = defaultdict(lambda: [0.0] * n_vals)

    def put(acc, r):
        for k, (_n, f, sub, _fmt) in enumerate(VALS):
            v = r[f]
            if v is not None:
                acc[k] += 1 if sub == 'count' else v
    total = [0.0] * n_vals
    for r in rows:
        put(agg[str(r[f_row])], r)
        put(total, r)

    def line(i, label, vals):
        ps.cell(i, 1, label)
        for k, (_n, _f, sub, _fmt) in enumerate(VALS):
            v = vals[k]
            if not v and label != '总计' and _f != f_net:
                continue                                  # 没有的留空,和 Excel 刷新后一样
            if sub == 'count':
                c = ps.cell(i, 2 + k, int(v))
                c.number_format = '#,##0'
            else:
                c = ps.cell(i, 2 + k, round(v, 2))
                c.number_format = '#,##0.00'
    for i, rv in enumerate(row_order):
        line(TOP + 1 + i, rv, agg[rv])
    line(TOP + 1 + n_rows, '总计', total)
    ps.column_dimensions['A'].width = 36
    for k in range(n_vals):
        ps.column_dimensions[_col(2 + k)].width = 10 if VALS[k][2] == 'count' else 16
    ps.add_pivot(pt)
    return dname, pname


# ---------- 概览:按月收支、主要对手、金额最大的交易,打开就能看 ----------

def add_overview(wb, res, own_info=None):
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Alignment, Font, PatternFill
    from . import flow_tags as FT
    from .flowcore import quick_tools as QT
    src = sorted(res.records, key=lambda r: (r['tx_date'], r.get('tx_time') or '', _row_key(r.get('row_no'))))
    recs = tagged(res, src, own_info)
    if not recs:
        return None
    from . import notes
    cols = notes.columns(src)
    for x, r in zip(recs, src):
        x['_r'] = r
    if VIEW_SHEET in wb.sheetnames:
        wb.remove(wb[VIEW_SHEET])
    at = next((i for i, n in enumerate(wb.sheetnames) if n.startswith((DATA_SHEET, PIVOT_SHEET))), len(wb.sheetnames))
    ws = wb.create_sheet(VIEW_SHEET, at)
    head_fill, bold, gray = PatternFill('solid', fgColor='DCE6F1'), Font(bold=True), Font(color='808080')

    def block(title, head, rows, money):
        ws.append([title])
        ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
        ws.append(head)
        hr = ws.max_row
        for c in ws[hr]:
            c.font, c.fill, c.alignment = bold, head_fill, Alignment(horizontal='center')
        for r in rows:
            ws.append([QT._num(v) if j in money and v is not None else v for j, v in enumerate(r)])
            for j in money:
                ws.cell(ws.max_row, j + 1).number_format = '#,##0.00'
        ws.append([])
        return hr
    days = [x['date'][:10] for x in recs]
    out = [x for x in recs if FT.outside(x)]
    inc = sum((x['amount'] for x in out if x['amount'] > 0), Decimal(0))
    exp = -sum((x['amount'] for x in out if x['amount'] < 0), Decimal(0))
    fx = {x['fx'] for x in recs}
    ws.append([f'{min(days)} 至 {max(days)},共 {len(recs):,} 笔'
               + (f';收入 {inc:,.2f},支出 {exp:,.2f},净额 {inc - exp:,.2f}' if len(fx) == 1 else ';有几种币种,金额分开列')])
    ws['A1'].font = bold
    ws.append(['收入、支出不含理财证券定期的买进赎回和本人账户互转,这部分在「不算收支」两列。「提示」只是帮着先看哪几笔,不下结论。'])
    ws['A2'].font = gray
    ws.append([])
    months = FT.by_month(recs)
    hr = block('按月收支', FT.MONTH_HEAD, months, FT.MONTH_MONEY)
    if len(fx) == 1 and 2 <= len(months) <= 60:
        ch = BarChart()
        ch.type, ch.title, ch.height, ch.width = 'col', '每月收入、支出', 8, 22
        for j, rgb in ((4, '2E8B57'), (6, 'C0504D')):
            ch.add_data(Reference(ws, min_col=j, min_row=hr, max_row=hr + len(months)), titles_from_data=True)
            ch.series[-1].graphicalProperties.solidFill = rgb
        ch.set_categories(Reference(ws, min_col=2, min_row=hr + 1, max_row=hr + len(months)))
        ch.x_axis.delete = ch.y_axis.delete = False
        ch.y_axis.numFmt = '#,##0'
        ch.legend.position = 'b'
        ws.add_chart(ch, f'O{hr}')
    cps = FT.by_counterpart(recs)
    block(f'主要对手(往来金额前 {min(20, len(cps))} 名,共 {len(cps)} 个)', FT.CP_HEAD, cps[:20], FT.CP_MONEY)
    top = sorted(out, key=lambda x: -abs(x['amount']))[:30]
    block(f'金额最大的 {len(top)} 笔(不含理财往返、本人互转)', ['日期', '时间', '收付', '金额', '余额', '对方户名', '对方类型', '对方账号', '摘要', '提示'],
          [[x['date'][:10], x['time'], '收' if x['amount'] > 0 else '付', abs(x['amount']),
            QT.as_decimal(str(x['balance'])) if x['balance'] not in (None, '') else None, x['counterpart'], x['cptype'], x['cp_account'],
            _clean_text(notes.text(x['_r'], cols, kinds=True)), '、'.join(x['tags'])] for x in top], (3, 4))
    for j, w in enumerate((24, 11, 11, 16, 14, 18, 16, 20, 18, 16, 30, 26, 14), 1):
        ws.column_dimensions[_col(j)].width = w
    return VIEW_SHEET


# ---------- 写出后整理 XML,与 Excel / LibreOffice 自己写的透视表一致 ----------
import re as _re

_PT_DROP = _re.compile(r' (?:r:id|mdxSubqueries)="[^"]*"')
_ITEM_DEFAULTS = _re.compile(r' t="data" sd="1"| sd="1"')
_CF_DROP = _re.compile(r' (?:uniqueList|sqlType|hierarchy|level|databaseField)="[^"]*"')


_XML_BAD = _re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')


def _clean_text(v):
    return _XML_BAD.sub('', str(v))


def _records_xml(rows, fields, idx, n_fixed):
    from xml.sax.saxutils import escape
    ent = {'"': '&quot;'}

    def num(v):
        f = float(v)
        return str(int(f)) if f.is_integer() and abs(f) < 1e15 else repr(f)
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           '<pivotCacheRecords xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
           f'count="{len(rows)}">']
    typ = [t for _, t in fields]
    for r in rows:
        cells = []
        for j, v in enumerate(r):
            if j >= n_fixed:
                cells.append('<m/>' if v == '' else f'<s v="{escape(_clean_text(v), ent)}"/>')
            elif typ[j] == 's':
                cells.append(f'<x v="{idx[j][str(v)]}"/>')
            else:
                cells.append('<m/>' if v is None else f'<n v="{num(v)}"/>')
        out.append('<r>' + ''.join(cells) + '</r>')
    out.append('</pivotCacheRecords>')
    return ''.join(out).encode('utf-8')


def clean_package(data, records=None):
    """openpyxl 写透视表时会多带几个属性(如透视表定义上的 r:id,不在 Excel 的规范里),
    这里去掉,写成和 Excel / LibreOffice 一样的精简形式,免得 Excel 打开时提示修复。
    records:add_pivot 拼好的缓存记录(wb._fac_records),按顺序放进空着的 pivotCacheRecords。"""
    import io
    import zipfile
    src = zipfile.ZipFile(io.BytesIO(data))
    todo = list(records or [])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename.startswith('xl/pivotTables/pivotTable') and info.filename.endswith('.xml'):
                t = body.decode('utf-8')
                t = _PT_DROP.sub('', t)
                t = _ITEM_DEFAULTS.sub('', t)
                t = t.replace('xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ', '')
                body = t.encode('utf-8')
            elif info.filename.startswith('xl/pivotCache/pivotCacheDefinition') and info.filename.endswith('.xml'):
                body = _CF_DROP.sub('', body.decode('utf-8')).encode('utf-8')
            elif (todo and info.filename.startswith('xl/pivotCache/pivotCacheRecords')
                  and b'count="0"' in body[:400] and b'<r>' not in body):
                body = todo.pop(0)
            dst.writestr(info, body)
    return buf.getvalue()


def has_pivot(wb):
    return any(n.startswith(PIVOT_SHEET) for n in wb.sheetnames)


def _is_current(wb):
    """已有的透视表是不是新版(按对手列收支笔数、金额、差额)。"""
    return any(getattr(pt, 'name', '') == PT_NAME and not getattr(pt, 'useAutoFormatting', None)
               for n in wb.sheetnames if n.startswith(PIVOT_SHEET) for pt in wb[n]._pivots)


def pivot_is_current(book_bytes):
    """不整本读入,只看压缩包里透视表的名字。book_bytes 也可以是文件路径。"""
    import io
    import zipfile
    try:
        z = zipfile.ZipFile(book_bytes if isinstance(book_bytes, str) else io.BytesIO(book_bytes))
        for n in z.namelist():
            if n.startswith('xl/pivotTables/') and n.endswith('.xml'):
                x = z.read(n).decode('utf-8', 'ignore')
                # 新版:按对手列收支笔数、差额;不自动调列宽(旧版会把 D 列撑得特别宽)
                if f'name="{PT_NAME}"' in x and 'useAutoFormatting="1"' not in x:
                    return True
        return False
    except Exception:
        return False


def _only_ours(book_bytes):
    """工作簿里的透视表是不是只有本工具加的那一个(用户自己另外做的要保留)。"""
    import io
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(book_bytes)) as z:
            pts = [n for n in z.namelist() if n.startswith('xl/pivotTables/') and n.endswith('.xml')]
            return len(pts) == 1 and any(f'name="{n}"'.encode() in z.read(pts[0]) for n in (PT_NAME, *OLD_PT))
    except Exception:
        return False


def _drop_old(wb):
    for n in list(wb.sheetnames):
        if n.startswith((PIVOT_SHEET, DATA_SHEET)):
            wb.remove(wb[n])


def hook(flow_bytes, fname, bank='', parsed=None, own_info=None):
    """给 quick_tools.tidy_one(on_book=…) 用:在整理结果保存之前把透视表加进同一个工作簿。
    返回 (钩子, 状态);状态['added'] 为 True 表示加上了(之后要过一遍 clean_package)。"""
    state = {'added': False, 'error': ''}

    def on_book(wb):
        try:
            from .flowcore import statement_parser as SP
            res = parsed if parsed is not None else SP.parse_statement(flow_bytes, fname)
            fields, rows = table(res, bank, own_info)
            if rows and not has_pivot(wb):
                add_pivot(wb, rows, cp_rows=cp_sheet_rows(res), fields=fields, skipped=skipped_note(res))
                add_overview(wb, res, own_info)
                state['added'] = True
                state['records'] = wb._fac_records
        except Exception as e:          # 透视表做不出来不影响整理
            state['error'] = str(e)[:200]
    return on_book, state


def add_pivot_to_bytes(book_bytes, flow_bytes, fname, bank='', res=None, before=None, own_info=None):
    """book_bytes:要加透视表的工作簿(整理后的流水文件);flow_bytes:用来认流水的内容
    (不含本工具加的工作表)。旧版透视表(只有收付求和)换成新版。
    before(wb):同时要对工作簿做的其他升级;给了就连透视表一起重做(本方账户可能也补上了)。
    返回新的工作簿字节;认不出流水或已是新版透视表返回 None。"""
    import io
    from openpyxl import load_workbook
    from .flowcore import statement_parser as SP
    try:
        res = res if res is not None else SP.parse_statement(flow_bytes, fname)
    except Exception:
        return None
    fields, rows = table(res, bank, own_info)
    if not rows:
        return None
    if before is not None and _only_ours(book_bytes):         # 反正要重做:旧透视表的缓存不用读(大流水省一半时间)
        from .accounts import without_pivots
        book_bytes = without_pivots(book_bytes)
    wb = load_workbook(io.BytesIO(book_bytes))
    active = wb.active.title
    if has_pivot(wb):
        if _is_current(wb) and before is None:
            return None
        _drop_old(wb)
    if before is not None:
        before(wb)
    add_pivot(wb, rows, cp_rows=cp_sheet_rows(res), fields=fields, skipped=skipped_note(res))
    add_overview(wb, res, own_info)
    wb.active = wb.sheetnames.index(active) if active in wb.sheetnames else 0
    buf = io.BytesIO()
    wb.save(buf)
    return clean_package(buf.getvalue(), getattr(wb, '_fac_records', None))
