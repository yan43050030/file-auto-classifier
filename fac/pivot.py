# -*- coding: utf-8 -*-
"""给整理好的流水加 Excel 原生数据透视表(可拖动字段)。

- 「透视数据」:由认出的流水生成的规整明细 —— 日期、年月、本方户名 / 账户、收付、金额、收入、支出、
  净额、对方户名 / 账号、摘要、交易类型、资金性质(理财等往返标出)。
- 「透视表」:Excel / WPS 里真正的数据透视表,打开即是"按对方户名 × 收付 求和金额",
  可以把「年月」「本方账户」「摘要」「资金性质」等字段随意拖到行、列、筛选。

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
          ('对方户名', 's'), ('对方账号', 's'), ('摘要', 's'), ('交易类型', 's'), ('资金性质', 's')]


def rows_from_records(res, bank=''):
    """SP.ParseResult → 透视数据的行(按时间排好)。"""
    from .flowcore import fund_kinds as FK
    own = {o['account']: o for o in res.meta.get('own_accounts') or []}
    out = []
    for r in sorted(res.records, key=lambda r: (r['tx_date'], r.get('tx_time') or '', r['row_no'])):
        amt = Decimal(str(r['amount']))
        oa = r.get('own_account') or ''
        o = own.get(oa) or {}
        acct = ' '.join(filter(None, [o.get('bank') or bank, o.get('card') or r.get('own_card') or oa]))
        cp = (r.get('counterpart') or '').strip()
        memo = (r.get('remark') or '').strip()
        kind = FK.round_trip(' '.join(filter(None, [memo, r.get('channel'), r.get('tx_type'), cp])),
                             r.get('counterpart_account') or '', int(amt * 100))
        d = r['tx_date'][:10]
        out.append([d, d[:7], d[:4], o.get('name') or r.get('own_name') or '', acct or '(未写账号)',
                    '收' if amt > 0 else '付', float(abs(amt)), float(amt) if amt > 0 else 0.0,
                    float(-amt) if amt < 0 else 0.0, float(amt),
                    cp or '(无对方户名)', (r.get('counterpart_account') or '').strip(),
                    memo, (r.get('tx_type') or '').strip(), FK.NAMES[kind] + '往返' if kind else '一般收支'])
    return out


_WIDTH = {'交易日期': 12, '年月': 9, '年': 6, '本方户名': 12, '本方账户': 28, '收付': 6, '金额': 15,
          '收入': 15, '支出': 15, '净额(收-支)': 15, '对方户名': 28, '对方账号': 24, '摘要': 24,
          '交易类型': 12, '资金性质': 16}


def _light_style(ws, n):
    """明细页只设表头、列宽、金额格式(逐格加边框太慢,几万行的流水要几十秒)。"""
    from openpyxl.styles import Alignment, Font, PatternFill
    head = PatternFill('solid', fgColor='DCE6F1')
    for j, (name, typ) in enumerate(FIELDS, 1):
        c = ws.cell(1, j)
        c.font = Font(bold=True)
        c.fill = head
        c.alignment = Alignment(horizontal='center')
        ws.column_dimensions[_col(j)].width = _WIDTH.get(name, 12)
        if typ == 'n':
            for (cell,) in ws.iter_rows(min_row=2, max_row=n + 1, min_col=j, max_col=j):
                cell.number_format = '#,##0.00'
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:{_col(len(FIELDS))}{n + 1}'


def _col(n):
    s = ''
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def add_pivot(wb, rows, title_suffix=''):
    """在工作簿里加「透视数据」和「透视表」两页。rows 为 rows_from_records 的结果。
    返回 (数据页名, 透视页名);没有数据时返回 None。"""
    if not rows:
        return None
    from openpyxl.pivot.cache import CacheDefinition, CacheField, CacheSource, SharedItems, WorksheetSource
    from openpyxl.pivot.fields import Index, Number, Text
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
    ds.append([f for f, _ in FIELDS])
    for r in rows:
        ds.append(r)
    _light_style(ds, len(rows))
    ref = f'A1:{_col(len(FIELDS))}{len(rows) + 1}'

    # ---- 缓存:文本字段列出全部取值,数值字段记最小最大 ----
    idx = {}
    fields = []
    for j, (name, typ) in enumerate(FIELDS):
        col = [r[j] for r in rows]
        if typ == 's':
            uniq = list(OrderedDict.fromkeys(str(v) for v in col))
            idx[j] = {v: i for i, v in enumerate(uniq)}
            si = SharedItems(_fields=[Text(v=v) for v in uniq], count=len(uniq))
        else:
            si = SharedItems(containsSemiMixedTypes=False, containsString=False, containsNumber=True,
                             containsInteger=all(float(v).is_integer() for v in col),
                             minValue=min(col), maxValue=max(col))
        fields.append(CacheField(name=name, numFmtId=0, sharedItems=si))
    records = RecordList(r=[Record(_fields=[Index(v=idx[j][str(v)]) if FIELDS[j][1] == 's' else Number(v=v)
                                            for j, v in enumerate(r)]) for r in rows])
    cache = CacheDefinition(refreshOnLoad=True, createdVersion=6, refreshedVersion=6,
                            minRefreshableVersion=3, recordCount=len(rows),
                            cacheSource=CacheSource(type='worksheet',
                                                    worksheetSource=WorksheetSource(ref=ref, sheet=dname)),
                            cacheFields=fields)
    cache.records = records

    # ---- 透视表:行 = 对方户名(按往来金额从大到小),列 = 收付,值 = 金额求和 ----
    names = [f for f, _ in FIELDS]
    f_row, f_col, f_val = names.index('对方户名'), names.index('收付'), names.index('金额')
    f_page = names.index('资金性质')        # 放在筛选区:一点「一般收支」就和账户汇总的口径一样
    tot = defaultdict(float)
    for r in rows:
        tot[str(r[f_row])] += r[f_val]
    row_order = sorted(idx[f_row], key=lambda v: (-tot[v], v))
    col_order = sorted(idx[f_col])                               # 付、收
    pfs = []
    for j, (name, typ) in enumerate(FIELDS):
        if j == f_row:
            items = [FieldItem(x=idx[j][v]) for v in row_order] + [FieldItem(t='default')]
            pfs.append(PivotField(axis='axisRow', showAll=False, items=items))
        elif j == f_col:
            items = [FieldItem(x=idx[j][v]) for v in col_order] + [FieldItem(t='default')]
            pfs.append(PivotField(axis='axisCol', showAll=False, items=items))
        elif j == f_page:
            items = [FieldItem(x=idx[j][v]) for v in sorted(idx[j])] + [FieldItem(t='default')]
            pfs.append(PivotField(axis='axisPage', showAll=False, items=items))
        elif j == f_val:
            pfs.append(PivotField(dataField=True, showAll=False))
        else:
            pfs.append(PivotField(showAll=False))
    n_rows, n_cols = len(row_order), len(col_order)
    loc = Location(ref=f'A3:{_col(1 + n_cols + 1)}{3 + 1 + n_rows + 1}',
                   firstHeaderRow=1, firstDataRow=2, firstDataCol=1, rowPageCount=1, colPageCount=1)
    pt = TableDefinition(
        name='资金透视', cacheId=len(getattr(wb, '_pivots', [])) + 1, dataCaption='值',
        grandTotalCaption='总计',
        applyNumberFormats=False, applyBorderFormats=False, applyFontFormats=False,
        applyPatternFormats=False, applyAlignmentFormats=False, applyWidthHeightFormats=True,
        updatedVersion=6, minRefreshableVersion=3, createdVersion=6, useAutoFormatting=True,
        itemPrintTitles=True, indent=0, outline=True, outlineData=True, multipleFieldFilters=False,
        rowHeaderCaption='对方户名', colHeaderCaption='收付',
        location=loc, pivotFields=pfs,
        pageFields=[PageField(fld=f_page, hier=-1)],
        rowFields=[RowColField(x=f_row)],
        colFields=[RowColField(x=f_col)],
        dataFields=[DataField(name='求和项:金额', fld=f_val, subtotal='sum', baseField=0, baseItem=0,
                              numFmtId=4)],
        pivotTableStyleInfo=PivotTableStyle(name='PivotStyleMedium9', showRowHeaders=True,
                                            showColHeaders=True, showRowStripes=False,
                                            showColStripes=False, showLastColumn=True))
    pt.cache = cache

    ps = wb.create_sheet(pname)
    ps['A1'] = '资金性质'
    ps['B1'] = '(全部)'
    ps['D1'] = ('数据透视表:筛选「资金性质」选「一般收支」= 不含理财等往返(与账户汇总口径一致);'
                '可把右侧字段(年月、本方账户、摘要……)拖到行、列、筛选;'
                '数据在「' + dname + '」页。没显示字段列表时,点一下表格里任意单元格。')
    ps['D1'].font = Font(color='808080')
    # 先把透视结果写进单元格(不开 Excel 也能看;Excel 打开时会按缓存刷新)
    ps.cell(3, 1, '求和项:金额')
    ps.cell(3, 2, '收付')
    ps.cell(4, 1, '对方户名')
    for k, v in enumerate(col_order):
        ps.cell(4, 2 + k, v)
    ps.cell(4, 2 + n_cols, '总计')
    sums = defaultdict(float)
    for r in rows:
        sums[(str(r[f_row]), str(r[f_col]))] += r[f_val]
    for i, rv in enumerate(row_order):
        ps.cell(5 + i, 1, rv)
        line = 0.0
        for k, cv in enumerate(col_order):
            v = round(sums.get((rv, cv), 0.0), 2)
            if v:
                ps.cell(5 + i, 2 + k, v).number_format = '#,##0.00'
            line += v
        ps.cell(5 + i, 2 + n_cols, round(line, 2)).number_format = '#,##0.00'
    g = 5 + n_rows
    ps.cell(g, 1, '总计')
    for k, cv in enumerate(col_order):
        ps.cell(g, 2 + k, round(sum(sums.get((rv, cv), 0.0) for rv in row_order), 2)).number_format = '#,##0.00'
    ps.cell(g, 2 + n_cols, round(sum(r[f_val] for r in rows), 2)).number_format = '#,##0.00'
    ps.column_dimensions['A'].width = 36
    for k in range(n_cols + 1):
        ps.column_dimensions[_col(2 + k)].width = 18
    ps.add_pivot(pt)
    return dname, pname


# ---------- 写出后整理 XML,与 Excel / LibreOffice 自己写的透视表一致 ----------
import re as _re

_PT_DROP = _re.compile(r' (?:r:id|mdxSubqueries)="[^"]*"')
_ITEM_DEFAULTS = _re.compile(r' t="data" sd="1"| sd="1"')
_CF_DROP = _re.compile(r' (?:uniqueList|sqlType|hierarchy|level|databaseField)="[^"]*"')


def clean_package(data):
    """openpyxl 写透视表时会多带几个属性(如透视表定义上的 r:id,不在 Excel 的规范里),
    这里去掉,写成和 Excel / LibreOffice 一样的精简形式,免得 Excel 打开时提示修复。"""
    import io
    import zipfile
    src = zipfile.ZipFile(io.BytesIO(data))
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
            dst.writestr(info, body)
    return buf.getvalue()


def has_pivot(wb):
    return any(n.startswith(PIVOT_SHEET) for n in wb.sheetnames)


def hook(flow_bytes, fname, bank='', parsed=None):
    """给 quick_tools.tidy_one(on_book=…) 用:在整理结果保存之前把透视表加进同一个工作簿。
    返回 (钩子, 状态);状态['added'] 为 True 表示加上了(之后要过一遍 clean_package)。"""
    state = {'added': False, 'error': ''}

    def on_book(wb):
        try:
            from .flowcore import statement_parser as SP
            res = parsed if parsed is not None else SP.parse_statement(flow_bytes, fname)
            rows = rows_from_records(res, bank)
            if rows and not has_pivot(wb):
                add_pivot(wb, rows)
                state['added'] = True
        except Exception as e:          # 透视表做不出来不影响整理
            state['error'] = str(e)[:200]
    return on_book, state


def add_pivot_to_bytes(book_bytes, flow_bytes, fname, bank=''):
    """book_bytes:要加透视表的工作簿(整理后的流水文件);flow_bytes:用来认流水的内容
    (不含本工具加的工作表)。返回新的工作簿字节;认不出流水或已有透视表返回 None。"""
    import io
    from openpyxl import load_workbook
    from .flowcore import statement_parser as SP
    try:
        res = SP.parse_statement(flow_bytes, fname)
    except Exception:
        return None
    rows = rows_from_records(res, bank)
    if not rows:
        return None
    wb = load_workbook(io.BytesIO(book_bytes))
    if has_pivot(wb):
        return None
    active = wb.active.title
    add_pivot(wb, rows)
    wb.active = wb.sheetnames.index(active)
    buf = io.BytesIO()
    wb.save(buf)
    return clean_package(buf.getvalue())
