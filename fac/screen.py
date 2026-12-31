# -*- coding: utf-8 -*-
"""流水表的列顺序、列宽、行高和自动换行:不左右滑动就能看到要紧的列。规则在 flow_layout,这里动手改工作表。
内容和列名都不变。自动换行默认开;在「设置 → 常用」里关掉(一笔一行),或命令行加 --no-wrap。
开关用环境变量传给整理流水的子进程。"""
import math
import os

from .flowcore import flow_layout as FL

ENV = 'FAC_WRAP'
LINE, ONE = 15, 19
_OURS = {20, 36, 52, 68, ONE, *(LINE * k + 4 for k in range(1, 21))}      # 软件设过的行高;别的是用户自己拉的


def wrap_on():
    return os.environ.get(ENV) != '0'


def set_wrap(on):
    os.environ[ENV] = '1' if on else '0'


def aligned(wrap):
    from openpyxl.styles import Alignment
    return Alignment(wrap_text=wrap, vertical='top')


def arrange(ws):
    """整理页的列按 flow_layout 的顺序重排。排过的不动;用户自己加了条件格式、合并单元格的不动。"""
    from openpyxl.styles import PatternFill
    from openpyxl.utils import get_column_letter as L, range_boundaries
    from .fillin import group_of
    head = [str(c.value or '') for c in ws[1]]
    if ws.merged_cells.ranges or _own_rules(ws):
        return

    def col(j):
        return [v for (v,) in ws.iter_rows(min_row=2, min_col=j + 1, max_col=j + 1, values_only=True)]
    order, front = FL.tidy_order(head, col, group_of)         # 新的第 i 列 = 原来的第 order[i] 列
    for i, j in enumerate(order):                             # 表头底色:前排深,后排浅
        if ws.cell(1, j + 1).has_style:
            ws.cell(1, j + 1).fill = PatternFill('solid', fgColor='C5D9F1' if i < front else 'DCE6F1')
    if order == list(range(len(head))):
        return
    _split_dims(ws)
    dims = [(ws.column_dimensions[L(j + 1)].width, ws.column_dimensions[L(j + 1)].hidden) for j in range(len(head))]
    changed = [(i + 1, j + 1) for i, j in enumerate(order) if i != j]
    cells = ws._cells
    for r in range(1, ws.max_row + 1):
        got = [(i, cells.pop((r, j), None)) for i, j in changed]
        for i, c in got:
            if c is not None:
                c.column = i
                cells[(r, i)] = c
                if c.hyperlink:
                    c.hyperlink.ref = c.coordinate
    for i, j in changed:
        ws.column_dimensions[L(i)].width, ws.column_dimensions[L(i)].hidden = dims[j - 1]
    if ws.auto_filter.ref:                                   # 用户设的筛选跟着列走
        a = range_boundaries(ws.auto_filter.ref)[0]
        for fc in ws.auto_filter.filterColumn:
            if fc.colId + a - 1 in order:
                fc.colId = order.index(fc.colId + a - 1) - a + 1


def _own_rules(ws):
    """用户自己加了条件格式、数据验证的:挪列会对不上,不挪。软件加的(收付颜色、大额)随后会重做。"""
    for rng in ws.conditional_formatting:
        for rule in rng.rules:
            f = ''.join(rule.formula or ())
            if '="收"' not in f and '="付"' not in f and '"大额"' not in f:
                return True
    return bool(ws.data_validations.dataValidation)


def _measure(ws, j, last):
    """一列内容的宽度 → (数字最宽, 文字最宽)。"""
    _w = FL.width_of
    num = txt = 0
    for (v,) in ws.iter_rows(min_row=2, max_row=last, min_col=j, max_col=j, values_only=True):
        if v is None or v == '':
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            num = max(num, len(f'{v:,.2f}'))
        else:
            txt = max(txt, _w(str(v)))
    return num, txt


def _auto515(g, h, num, txt):
    """V5.15.0 的算法,只用来认出哪些列宽是用户自己拉的。"""
    body = max(num + 2, txt + 2)
    if g in FL.EXACT:
        return min(max(body, 11), 24)
    cap = {'户名': 10, '类型': 9, '对方户名': 26, '摘要附言': 34, '柜员终端': 9, '凭证流水': 11}.get(g) or FL.CAP.get(g, 12)
    return max(min(max(body, math.ceil(FL.width_of(h) / 2) + 3, 6), cap), num + 2 if num else 0)


def _split_dims(ws):
    """读进来的表,宽度相同的相邻列合记成一段:拆成一列一条,否则单独改其中一列会重叠,Excel 打开报错。"""
    from openpyxl.utils import get_column_letter as L
    for k, d in list(ws.column_dimensions.items()):
        a, b = d.min, d.max
        if a and b and b > a:
            d.min = d.max = a
            for j in range(a + 1, min(b, ws.max_column) + 1):
                x = ws.column_dimensions[L(j)]
                x.width, x.hidden = d.width, d.hidden


def _kinds(ws, groups=None):
    """每列的分组 → {列号: 分组},备注类一共几列。没有表头、或不认识但内容像文字说明的,也按备注类排版(折行看全)。"""
    from . import notes
    from .fillin import group_of
    kind = {}
    for c in ws[1]:
        j, h = c.column, str(c.value or '')
        g = (groups or {}).get(h) or (FL.group_for(h, group_of) if h else '其他')
        if g == '其他' and not groups and notes.maybe(h):
            col = (v for (v,) in ws.iter_rows(min_row=2, min_col=j, max_col=j, values_only=True))
            g = '摘要附言' if notes.wordy(col, notes.enough(h)) else g
        elif not h:
            continue
        kind[j] = g
    memos = sum(1 for j, g in kind.items() if g == '摘要附言' and ws.cell(1, j).value not in (FL.TIPS, FL.FILLED))
    return kind, max(memos, 1)


def by_hand(ws):
    """用户自己拉过的列宽 → {列名: 宽}。和软件算出来的(旧版、新版的算法)差得多的就是。升级前先记下,升级后不动。"""
    from openpyxl.utils import get_column_letter as L
    _w = FL.width_of
    _split_dims(ws)
    kind, memos = _kinds(ws)
    out = {}
    for c in ws[1]:
        if c.value in (None, '') or L(c.column) not in ws.column_dimensions:
            continue
        h, now = str(c.value), ws.column_dimensions[L(c.column)].width
        g = kind[c.column]
        num, txt = _measure(ws, c.column, min(ws.max_row, 2001))
        base = max(num, txt, _w(h))
        ours = [min(max(base + 2, 8), 30), min(max(base + 2, 8), 46), min(max(base + 4, 12), 46), 13, 24, _auto515(g, h, num, txt),
                *(FL.fit_width(h, k, num, txt, w, m) for w in (True, False) for m in (1, memos) for k in (g, '其他'))]
        if g in FL.EXACT:
            full = _measure(ws, c.column, ws.max_row)
            ours += [_auto515(g, h, *full), FL.fit_width(h, g, *full)]
        if now and min(abs(now - w) for w in ours) > 1.5:
            out[h] = now
    return out


def fit(ws, groups=None, keep=None):
    """整理后流水、对手透视这类表头在第一行的页:重定列宽,按开关换行或不换行。keep:用户自己拉过的列宽,不改。"""
    from openpyxl.utils import get_column_letter as L
    _split_dims(ws)
    wrap = wrap_on()
    last = ws.max_row
    (kind, memos), width = _kinds(ws, groups), {}
    for c in ws[1]:
        j, h = c.column, str(c.value or '')
        if j not in kind:
            continue
        g = kind[j]
        w = (keep or {}).get(h) or FL.fit_width(h, g, *_measure(ws, j, last if g in FL.EXACT else min(last, 2001)), wrap, memos)
        width[j] = w
        ws.column_dimensions[L(j)].width = w
    ids = {i for i, a in enumerate(ws.parent._alignments) if a.wrap_text}
    ws.row_dimensions[1].height = FL.head_height([str(ws.cell(1, j).value or '') for j in width], width.values())
    text = [j for j in width if kind[j] not in FL.EXACT]
    if not text:
        return
    fold = {j for j in text if kind[j] in FL.WRAP}
    lo, hi = min(text), max(text)
    on, plain = aligned(True), aligned(False)
    use = set(text)
    heights = ws.row_dimensions
    for row in ws.iter_rows(min_row=2, max_row=last, min_col=lo, max_col=hi):
        n = 1
        for c in row:
            j = c.column
            if j not in use or not isinstance(c.value, str) or not c.value:
                continue
            was = getattr(c._style, 'alignmentId', 0) in ids
            k = FL.lines(c.value, width[j]) if wrap and j in fold and len(c.value) * 2 > width[j] - 1 else 1
            if k > 1:
                if not was:
                    c.alignment = on
                n = max(n, k)
            elif was:
                c.alignment = plain
        r = row[0].row
        old = heights[r].height if r in heights else None
        if old is None and n > 1 or old is not None and round(old) in _OURS:
            heights[r].height = LINE * min(n, FL.MAX_LINES) + 4 if n > 1 else ONE
