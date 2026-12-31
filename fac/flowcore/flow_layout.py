# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""整理流水表的列顺序和列宽(纯函数,Case Intel 和文件分类工具用同一份)。

用户 2026-12-31 定:不左右滑动就能看到人员、卡号、时间、收付、金额、对手户名和账号、摘要备注、提示说明;
现金标志、交易类型、对方开户行这些往后放。列宽看内容不看表头,表头长的折行。只动位置和宽窄,列名、内容不变。"""
import math
import re
import unicodedata

SIDE, TIPS, FILLED, FROM = '收付标志(统一)', '提示说明', '补全说明', '账号来源'
FRONT = ('户名', '账号', '时间', '收付', '金额', '余额', '对方户名', '对方账号', '摘要附言', '提示')
MONEY = ('金额', '余额')
EXACT = MONEY + ('时间',)               # 窄了会显示成 ####,或折成两行不好看:按内容给足
HEAD_LINES = 3                          # 表头最多折三行
MIN = 5
WRAP = ('对方户名', '摘要附言')          # 只有这两类(含提示说明)折行:后排的次要内容、每行都一样的本方户名不该把行撑高
MAX_LINES = 20                          # 备注再长也要看得全:20 行约 300 磅,Excel 上限 409
CAP = {'户名': 14, '账号': 26, '类型': 12, '对方户名': 22, '对方账号': 26, '对方银行': 26, '摘要附言': 28,
       '网点地点': 26, '商户': 24, '柜员终端': 14, '凭证流水': 24, '对方其他': 20, '其他': 20}
_LOCAL = {'', '-', '人民币', '人民币元', 'cny', 'rmb', '156', '01', '1', '001'}

# 备注类的列名(用户 2026-12-31:「备注,摘要,留言,补充备注,扩充备注等信息一定不能漏」)。
# 强词:有这个词就是,「收款人备注」「付款人留言」「金额备注」也是;弱词:还要不是在说明别的东西(「交易类型说明」「商品编号」不是)
_MEMO = ('备注', '附言', '留言', '摘要', '用途', '注释', '批注', '附注', '事由', '寄语', '祝福',
         'memo', 'remark', 'narrative', 'comment', 'postscript', 'description')
_MEMO_WEAK = ('说明', '描述', '补充', '扩充', '扩展', '附加', '详情', '原因', '场景', '商品', '其他信息', '预留信息', '备用',
              '交易内容', '交易信息', '业务内容', '款项性质', '订单标题', '订单名称')
_NOT_MEMO = ('户名', '账号', '卡号', '账户', '日期', '时间', '金额', '余额', '币种', '类型', '种类', '标志', '借贷', '收支', '网点', '机构',
             '银行', '开户行', '地址', '地点', '渠道', '状态', '结果', '流水号', '序号', '代码', '编码', '编号', '单号', '证件')
_OURS = ('合并说明', '两份不一致', FROM, TIPS, FILLED)


def is_memo(header):
    """这一列是不是备注类(摘要、附言、备注、留言、用途……)。两个软件都用这一个判断。"""
    h = re.sub(r'[\s_()（）【】\[\]:：/\\\-]+', '', str(header or '')).lower()
    if not h or h in _OURS:
        return False
    return any(w in h for w in _MEMO) or (any(w in h for w in _MEMO_WEAK) and not any(w in h for w in _NOT_MEMO))


def memo_width(n):
    """备注类有 n 列时,每列最宽多少:超过三列就收窄,靠换行看全。"""
    return CAP['摘要附言'] if n <= 3 else max(18, 84 // n)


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
    front['余额'] = [j for j in range(n) if kind[j] == '余额']
    front['对方户名'] = [j for j in range(n) if kind[j] == '对方户名']
    tips = [j for t in (TIPS, FILLED) for j in range(n) if headers[j] == t]
    front['摘要附言'] = [j for j in range(n) if kind[j] == '摘要附言' and j not in tips]
    front['提示'] = tips
    money = [j for j in range(n) if '币种' in headers[j]]
    if any(str(v or '').strip().lower() not in _LOCAL for j in money for v in col(j)):
        front['余额'] = front['余额'] + money              # 有外币:币种跟在金额、余额后面
    first = [j for k in FRONT for j in front[k]]
    rest = [j for j in range(n) if j not in first]
    def unknown_text(j):
        """没有表头,或不认识这个列名,但里面是各种各样的中文:可能就是备注,排在前排后面第一段。"""
        if kind[j] != '其他' and headers[j]:
            return False
        vals = {str(v).strip() for v in col(j) if re.search(r'[\u4e00-\u9fff]', str(v or ''))}
        return len(vals) >= (1 if not headers[j] or re.fullmatch(r'第\d+列', headers[j]) else 3)

    loose = {j for j in rest if unknown_text(j)}
    rank = ['账号', '类型', '时间', '金额', '对方账号', '对方银行', '网点地点', '商户', '柜员终端', '凭证流水', '对方其他']
    rest.sort(key=lambda j: (j not in loose, rank.index(kind[j]) if kind[j] in rank else len(rank), headers[j] == FROM))
    return first + rest, len(first)


def fit_width(header, group, num, txt, wrap=True, memos=1):
    """num / txt:这一列数字、文字内容最宽多少(汉字算 2)；memos:备注类一共几列。返回列宽。"""
    body = max(num, txt) + 2
    w = max(body, MIN, math.ceil(width_of(header) / HEAD_LINES) + 2)
    if group in EXACT:
        return min(max(w, 10), 24)
    cap = memo_width(memos) if group == '摘要附言' else CAP.get(group, 12)
    return max(min(w, cap if wrap or group not in WRAP else cap + 6), num + 2 if num else 0)


def lines(v, width):
    """这段文字在这个列宽里要折成几行。"""
    room = max(1, width - 1)
    return sum(max(1, math.ceil(width_of(p) / room)) for p in str(v).split('\n')) or 1


def head_height(headers, widths):
    n = max([lines(h, w) for h, w in zip(headers, widths) if h] or [1])
    return 15 * n + 6
