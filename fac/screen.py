# -*- coding: utf-8 -*-
"""流水表的列宽、账号卡号的位置和自动换行:尽量一屏看全。
卡号留在前面、宽到能看全;每一笔都有卡号的,账号挪到「摘要」这些列的后面,没有卡号的账号仍在前面。
次要的列收窄,金额、对方、摘要留宽。内容和列名都不变。
自动换行默认关(一笔一行);在「设置 → 常用」里打开,或命令行加 --wrap。
开关用环境变量传给整理流水的子进程。"""
import math
import os

ENV = 'FAC_WRAP'
ACCT_W = 26                    # 号码要能看全;短的按内容
LINE = 15
# 每类列最宽多少;金额、余额、时间不在这里,按内容给足(窄了会显示成 ####)
CAP = {'户名': 10, '账号': ACCT_W, '类型': 9, '对方户名': 26, '对方账号': ACCT_W, '对方银行': 14, '摘要附言': 34,
       '网点地点': 14, '商户': 18, '柜员终端': 9, '凭证流水': 11, '对方其他': 12, '其他': 12}
EXACT = ('金额', '余额', '时间')


def wrap_on():
    return os.environ.get(ENV) == '1'


def set_wrap(on):
    os.environ[ENV] = '1' if on else '0'


def lines(v, width):
    from .flowcore.quick_tools import _w
    return max(1, math.ceil(_w(str(v)) / max(1, width - 1)))


def aligned(wrap):
    from openpyxl.styles import Alignment
    return Alignment(wrap_text=wrap, vertical='top')


def to_back(ws):
    """每一笔的号码在卡号列里都有的,账号列(和「账号来源」)挪到摘要这一段后面;本方、对方分开看。
    有一笔只有账号没有卡号,就都留在前面。挪过的再跑一遍不会动。"""
    from copy import copy
    from openpyxl.utils import get_column_letter as L, range_boundaries
    from .fillin import group_of
    head = [str(c.value or '') for c in ws[1]]
    kind = [group_of(h) if h else '' for h in head]
    move = [j for j, h in enumerate(head) if h == '账号来源']
    vals = {}

    def col(j):
        if j not in vals:
            vals[j] = [v not in (None, '') and str(v).strip() not in ('', '-') for (v,) in
                       ws.iter_rows(min_row=2, min_col=j + 1, max_col=j + 1, values_only=True)]
        return vals[j]
    for g in ('账号', '对方账号'):
        mine = [j for j, k in enumerate(kind) if k == g and head[j] != '账号来源']
        cards = [j for j in mine if '卡' in head[j]]
        accts = [j for j in mine if '卡' not in head[j]]
        if cards and accts and all(any(col(c)[i] for c in cards) or not any(col(a)[i] for a in accts)
                                   for i in range(ws.max_row - 1)) and any(any(col(c)) for c in cards):
            move += accts
    front = [j for j, k in enumerate(kind) if k == '摘要附言'] or [len(head) - 1]
    move = sorted(j for j in move if j < front[-1])
    if not move or ws.merged_cells.ranges or _own_rules(ws):
        return
    rest = [j for j in range(len(head)) if j not in move]
    at = rest.index(front[-1]) + 1
    order = rest[:at] + move + rest[at:]                    # 新的第 i 列 = 原来的第 order[i] 列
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
    for i, j in changed:                                     # 表头底色分前后两段,挪到后面的用浅的
        if j - 1 in move and ws.cell(1, len(head)).has_style:
            ws.cell(1, i).fill = copy(ws.cell(1, len(head)).fill)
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
    from .flowcore.quick_tools import _w
    num = txt = 0
    for (v,) in ws.iter_rows(min_row=2, max_row=last, min_col=j, max_col=j, values_only=True):
        if v is None or v == '':
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            num = max(num, len(f'{v:,.2f}'))
        else:
            txt = max(txt, _w(str(v)))
    return num, txt


def _auto(g, h, num, txt):
    from .flowcore.quick_tools import _w
    body = max(num + 2, txt + 2)
    if g in EXACT:
        return min(max(body, 11), 24)
    # 表头能分两行显示
    return max(min(max(body, math.ceil(_w(h) / 2) + 3, 6), CAP[g]), num + 2 if num else 0)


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


def by_hand(ws):
    """用户自己拉过的列宽 → {列名: 宽}。和软件算出来的(旧版、新版的算法)差得多的就是。升级前先记下,升级后不动。"""
    from openpyxl.utils import get_column_letter as L
    from .fillin import group_of
    from .flowcore.quick_tools import _w
    _split_dims(ws)
    out = {}
    for c in ws[1]:
        if c.value in (None, '') or L(c.column) not in ws.column_dimensions:
            continue
        h, now = str(c.value), ws.column_dimensions[L(c.column)].width
        g = group_of(h)
        num, txt = _measure(ws, c.column, min(ws.max_row, 2001))
        base = max(num, txt, _w(h))
        ours = [min(max(base + 2, 8), 30), min(max(base + 2, 8), 46), min(max(base + 4, 12), 46), 13, 24, _auto(g, h, num, txt)]
        if g in EXACT:
            ours.append(_auto(g, h, *_measure(ws, c.column, ws.max_row)))
        if now and min(abs(now - w) for w in ours) > 1.5:
            out[h] = now
    return out


def fit(ws, groups=None, keep=None):
    """整理后流水、对手透视这类表头在第一行的页:重定列宽,按开关换行或不换行。keep:用户自己拉过的列宽,不改。"""
    from openpyxl.utils import get_column_letter as L
    from .fillin import group_of
    _split_dims(ws)
    wrap = wrap_on()
    last = ws.max_row
    kind, width = {}, {}
    for c in ws[1]:
        if c.value in (None, ''):
            continue
        j, h = c.column, str(c.value)
        g = kind[j] = (groups or {}).get(h) or group_of(h)
        w = (keep or {}).get(h) or _auto(g, h, *_measure(ws, j, last if g in EXACT else min(last, 2001)))
        width[j] = w
        ws.column_dimensions[L(j)].width = w
    ids = {i for i, a in enumerate(ws.parent._alignments) if a.wrap_text}
    text = [j for j in width if kind[j] not in EXACT]
    if not text:
        return
    lo, hi = min(text), max(text)
    on, plain = aligned(True), aligned(False)
    use = set(text)
    for row in ws.iter_rows(min_row=2, max_row=last, min_col=lo, max_col=hi):
        n, undone = 1, False
        for c in row:
            j = c.column
            if j not in use or not isinstance(c.value, str) or not c.value:
                continue
            was = getattr(c._style, 'alignmentId', 0) in ids
            if wrap:
                if len(c.value) * 2 > width[j] - 1:
                    k = lines(c.value, width[j])
                    if k > 1:
                        c.alignment = on
                        n = max(n, k)
            elif was:
                c.alignment = plain
                undone = True
        if n > 1:
            ws.row_dimensions[row[0].row].height = min(LINE * n + 4, 400)
        elif undone:
            ws.row_dimensions[row[0].row].height = 20
