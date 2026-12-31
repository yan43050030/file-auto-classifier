# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""整理流水表的列顺序和列宽(纯函数,Case Intel 和文件分类工具用同一份)。

用户 2026-12-31 定:不左右滑动就能看到人员、卡号、时间、收付、金额、对手户名和账号、摘要备注、提示说明;
现金标志、交易类型、对方开户行这些往后放。列宽看内容不看表头,表头长的折行。只动位置和宽窄,列名、内容不变。"""
import math
import unicodedata

SIDE, TIPS, FILLED, FROM = '收付标志(统一)', '提示说明', '补全说明', '账号来源'
FRONT = ('户名', '账号', '时间', '收付', '金额', '对方户名', '对方账号', '摘要附言', '提示')
MONEY = ('金额', '余额')
EXACT = MONEY + ('时间',)               # 窄了会显示成 ####,或折成两行不好看:按内容给足
HEAD_LINES = 3                          # 表头最多折三行
MIN = 5
WRAP = ('对方户名', '摘要附言')          # 只有这两类(含提示说明)折行:后排的次要内容、每行都一样的本方户名不该把行撑高
MAX_LINES = 6
CAP = {'户名': 14, '账号': 26, '类型': 12, '对方户名': 22, '对方账号': 26, '对方银行': 26, '摘要附言': 28,
       '网点地点': 26, '商户': 24, '柜员终端': 14, '凭证流水': 24, '对方其他': 20, '其他': 20}
_LOCAL = {'', '-', '人民币', '人民币元', 'cny', 'rmb', '156', '01', '1', '001'}


def width_of(s):
    return sum(2 if unicodedata.east_asian_width(c) in 'WFA' else 1 for c in str(s))


def group_for(header, group_of):
    """列宽、折行用的分组:软件加的「补全说明」和摘要一样对待。"""
    return '摘要附言' if header in (TIPS, FILLED) else group_of(header)


def _is_side(h):
    return any(k in h for k in ('借贷', '收付', '收支', '进出')) and '金额' not in h


def tidy_order(headers, col, group_of):
    """headers:表头;col(j):第 j 列每行的内容(空的给 '');group_of:表头 → 分组名。
    返回 (新顺序的下标, 前排有几列)。排过的再排一遍不变。"""
    n = len(headers)
    kind = [group_of(h) if h else '' for h in headers]
    cache = {}

    def has(j):
        if j not in cache:
            cache[j] = [str(v).strip() not in ('', '-') if v is not None else False for v in col(j)]
        return cache[j]

    def covered(main, rest):
        """rest 里有内容的行,main 里也都有。"""
        rows = len(has(main[0]))
        return all(any(has(m)[i] for m in main) or not any(has(r)[i] for r in rest) for i in range(rows))

    def pick(group, first_card):
        mine = [j for j in range(n) if kind[j] == group and headers[j] != FROM]
        cards = [j for j in mine if '卡' in headers[j] and '账' not in headers[j]]
        accts = [j for j in mine if '卡' not in headers[j]]
        both = [j for j in mine if j not in cards and j not in accts]          # 「卡号/账号」写在一列的
        main, rest = (cards, accts) if first_card else (accts, cards)
        if main and rest and any(any(has(j)) for j in main) and covered(main + both, rest):
            return main + both
        return main + both + rest

    front = {k: [] for k in FRONT}
    front['户名'] = [j for j in range(n) if kind[j] == '户名']
    front['账号'] = pick('账号', True)
    front['对方账号'] = pick('对方账号', False)
    times = [j for j in range(n) if kind[j] == '时间']
    main = [j for j in times if not any(k in headers[j] for k in ('记账', '入账'))]
    front['时间'] = main or times
    side = [j for j in range(n) if headers[j] == SIDE]
    front['收付'] = side or [j for j in range(n) if kind[j] == '类型' and _is_side(headers[j])]
    front['金额'] = [j for j in range(n) if kind[j] == '金额' and '手续费' not in headers[j]]
    front['对方户名'] = [j for j in range(n) if kind[j] == '对方户名']
    tips = [j for t in (TIPS, FILLED) for j in range(n) if headers[j] == t]
    front['摘要附言'] = [j for j in range(n) if kind[j] == '摘要附言' and j not in tips]
    front['提示'] = tips
    money = [j for j in range(n) if '币种' in headers[j]]
    if any(str(v or '').strip().lower() not in _LOCAL for j in money for v in col(j)):
        front['金额'] = front['金额'] + money              # 有外币:币种跟着金额
    first = [j for k in FRONT for j in front[k]]
    rest = [j for j in range(n) if j not in first]
    rank = ['余额', '账号', '类型', '时间', '金额', '对方账号', '对方银行', '网点地点', '商户', '柜员终端', '凭证流水', '对方其他']
    rest.sort(key=lambda j: (rank.index(kind[j]) if kind[j] in rank else len(rank), headers[j] == FROM))
    return first + rest, len(first)


def fit_width(header, group, num, txt, wrap=True):
    """num / txt:这一列数字、文字内容最宽多少(汉字算 2)。返回列宽。"""
    body = max(num, txt) + 2
    w = max(body, MIN, math.ceil(width_of(header) / HEAD_LINES) + 2)
    if group in EXACT:
        return min(max(w, 10), 24)
    cap = CAP.get(group, 12)
    return max(min(w, cap if wrap or group not in WRAP else cap + 6), num + 2 if num else 0)


def lines(v, width):
    """这段文字在这个列宽里要折成几行。"""
    room = max(1, width - 1)
    return sum(max(1, math.ceil(width_of(p) / room)) for p in str(v).split('\n')) or 1


def head_height(headers, widths):
    n = max([lines(h, w) for h, w in zip(headers, widths) if h] or [1])
    return 15 * n + 6
