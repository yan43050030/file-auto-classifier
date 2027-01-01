# -*- coding: utf-8 -*-
"""给每笔流水分类:时段、金额档、对手类型、提示。整理页、透视表、账户汇总、流水总表用的是同一套。

「提示」只是帮人先看哪几笔,不下结论。大额的门槛和可疑交易粗筛用同一个设置(默认 5 万元)。
"""
import re
from collections import OrderedDict
from decimal import Decimal
from functools import lru_cache

from .own_account import _norm as norm

PERIODS = ('深夜(23-6点)', '上午(6-12点)', '下午(12-18点)', '晚上(18-23点)', '未写时间')
BANDS = ((1000, '1千以下'), (10000, '1千-1万'), (50000, '1万-5万'), (100000, '5万-10万'),
         (500000, '10万-50万'), (1000000, '50万-100万'))
BAND_TOP = '100万以上'
SELF, PERSON, ORG, PAY, BANK, OTHER, NUM, NONE = (
    '本人账户', '个人', '单位', '支付平台', '银行内部', '其他户名', '只有账号', '未写对方')
SHOP = '商户'                     # 经支付平台、扫码付款的店铺
GROUP = '组内互转'
ROUND = '往返'                    # 理财往返、证券往返、定期往返

_PAY = re.compile(r'财付通|支付宝|微信|零钱|备付金|网联|银联|拉卡拉|快钱|易宝|云闪付|翼支付|京东支付|美团支付|抖音支付|余额宝')
_BANK = re.compile(r'结息|利息|手续费|工本费|年费|短信费|待清算|待结算|过渡|暂收|暂付|内部户|应付|应收|批量|业务清算')
_MASKED = re.compile(r'^[\u4e00-\u9fa5]{1,2}[xX*＊某]{1,30}[\u4e00-\u9fa5]{0,2}$')      # 打了码的姓名:张*、李xx、王*明
_SHOP = re.compile(r'店|咖啡|餐|饮|火锅|烧烤|果品|票务|互联网票|医院|[三一二]院$|商厦|商场|驿站|快递|物流|广场|影城|公寓|园$|坊$|馆$')
_NIGHT_MIN = Decimal(1000)
_ROUND_UNIT = Decimal(10000)


def _dec(v):
    return v if isinstance(v, Decimal) else Decimal(str(v or 0))


_BLANK = re.compile(r'\s+')


def plain_name(s):
    return _BLANK.sub('', s) if s else ''


def period(t):
    """「HH:MM:SS」→ 时段。整点零分零秒的 0 点多半是没写时间。"""
    m = re.match(r'^(\d{1,2}):(\d\d)(?::(\d\d))?', str(t or '').strip())
    if not m or (int(m[1]), int(m[2]), int(m[3] or 0)) == (0, 0, 0):
        return PERIODS[4]
    h = int(m[1])
    return PERIODS[0] if h >= 23 or h < 6 else PERIODS[1] if h < 12 else PERIODS[2] if h < 18 else PERIODS[3]


def band(a):
    return next((t for top, t in BANDS if a < top), BAND_TOP)


def cp_type(name, acct, text, own=(), holders=()):
    n = plain_name(name)
    if (acct and norm(acct) in own) or (n and n in holders):
        return SELF
    if n:
        return _type_of_name(n)
    if _PAY.search(text):
        return PAY
    if _BANK.search(text):
        return BANK
    return NUM if acct else NONE


@lru_cache(maxsize=100_000)
def _type_of_name(n):
    from .flowcore import names as NM
    n = re.sub(r'^\d-', '', n)                  # 有的银行在商户名前面带「3-」
    if _PAY.search(n):
        return PAY
    if NM.is_person_name(n) or _MASKED.match(n) and n[0] in NM._SURNAMES_1:
        return PERSON
    if _SHOP.search(n) or re.search(r'财政|工资', n) and '银行' not in n:
        return ORG
    if _BANK.search(n) or re.search(r'银行.{0,12}(?:支行|分行|营业部|中心)?$|信用社$', n):
        return BANK
    return ORG if NM.is_org(n) else OTHER


def of_record(r, cols=None):
    """识别结果的一条 → 这里用的样子。cols:notes.columns 的结果,没给就只按列名认备注类的列。"""
    from . import notes
    text = ' '.join(t for t in (r.get('remark'), r.get('tx_type'), r.get('channel')) if t)
    return {'date': r.get('tx_date') or '', 'time': r.get('tx_time') or '', 'amount': _dec(r.get('amount')),
            'own': r.get('own_account') or r.get('own_card') or '', 'counterpart': r.get('counterpart') or '',
            'cp_account': r.get('counterpart_account') or '', 'remark': text, 'fx': r.get('_fx') or '',
            'balance': r.get('balance_after'),
            # 支付平台的才要把几列备注凑全,去里面找实际对手
            'segs': notes.text(r, _BY_NAME if cols is None else cols, kinds=True, sep='；')
            if _maybe_real(r.get('counterpart') or '', ' '.join(str(v) for v in (r.get('remark'), *(r.get('raw') or {}).values()) if v)) else ''}


_BY_NAME = {}                     # 列名是不是备注类(只看列名,和文件无关)


@lru_cache(maxsize=100_000)
def _platform(name):
    from .flowcore import real_cp as RC
    return RC.is_platform(name)


def _maybe_real(name, text):
    return _platform(name) or '码' in text or '商户消费' in text or '商家消费' in text or '面对面收款' in text or '当面付' in text


def real_of(x, holders=()):
    """对方是支付平台、清算机构(或扫码付给店铺)的,从摘要附言里找实际对手 → (名字, 类型, 给人看的写法)。
    规则和 Case Intel 同一份(flowcore.real_cp)。对方就是原来写的那个 → ('', '', '');看不出是谁的,名字是空的、写法照实说。"""
    from .flowcore import real_cp as RC
    name, text = (x.get('counterpart') or '').strip(), x.get('segs') or x.get('remark') or ''
    if not _maybe_real(name, text):
        return '', '', ''
    r = RC.who(name, text)
    if not r.via and not (r.name and x['amount'] < 0):
        return '', '', ''
    if r.name and plain_name(r.name) in holders:             # 自己的零钱、钱包
        return '', SELF, r.label
    return r.name, {'person': PERSON, 'shop': SHOP}.get(r.kind, PAY), r.label


def annotate(recs, own=(), holders=(), rules=None):
    """recs:[{date, time, amount, own, counterpart, cp_account, remark}];每条补上
    period、band、cptype、round(哪类往返)、cash(存现 / 取现)、tags([提示])、
    real(实际对手,给人看)、real_name、real_type。counterpart、cptype 仍是原表写的那个。
    own:本人名下的账号卡号;holders:本人户名。"""
    from .flowcore import fund_kinds as FK
    from .flowcore import cash_kind
    from . import suspicious
    big = Decimal((rules or suspicious.rules())['big'])
    own = {norm(n) for n in own if n}
    holders = {plain_name(n) for n in holders if n}
    days = {}
    for x in recs:
        amt, a = x['amount'], abs(x['amount'])
        text = x.get('remark') or ''
        x['period'], x['band'] = period(x['time']), band(a)
        x['cptype'] = cp_type(x['counterpart'], x['cp_account'], text, own, holders)
        kind = FK.round_trip(f'{text} {x["counterpart"]}'.strip(), x['cp_account'], int(amt * 100))
        x['round'] = FK.NAMES[kind] + ROUND if kind else ''
        x['cash'] = ''
        if cash_kind.side(amt < 0, text, x['cp_account'], x['counterpart']) or \
                plain_name(x['counterpart']) in holders and cash_kind.side(amt < 0, text, x['cp_account']):
            x['cash'] = '存现' if amt > 0 else '取现'
        x['real_name'], x['real_type'], x['real'] = real_of(x, holders)
        tags = x['tags'] = []
        if x['round']:
            tags.append(x['round'])
            continue
        if x['cptype'] == SELF:
            tags.append('本人互转')
        elif a >= big:
            tags.append('大额')
        if x['cash']:
            tags.append(x['cash'])
        if x['cptype'] in (SELF, BANK):
            continue
        if a >= _ROUND_UNIT and a % _ROUND_UNIT == 0:
            tags.append('整万')
        if x['period'] == PERIODS[0] and a >= _NIGHT_MIN:
            tags.append('深夜')
        days.setdefault((x['own'], x.get('fx') or '', x['date'][:10]), []).append(x)
    for lst in days.values():
        i = sum((x['amount'] for x in lst if x['amount'] > 0), Decimal(0))
        o = -sum((x['amount'] for x in lst if x['amount'] < 0), Decimal(0))
        # 一天里大笔进来又差不多全数出去
        if min(i, o) >= big and min(i, o) >= max(i, o) * Decimal('0.8'):
            for x in lst:
                if abs(x['amount']) * 10 >= min(i, o):
                    x['tags'].append('当天大额进出')
    return recs


def seen(index, folder, x):
    """资料对照(profile.Index.look):经支付平台付给个人的,按实际对手去对。"""
    if x.get('inner') or x['cptype'] == BANK:
        return ''
    if x.get('real'):
        return index.look(folder, {'counterpart': x['real_name']}) if x['real_type'] == PERSON and x['real_name'] else ''
    return '' if x['cptype'] == PAY else index.look(folder, x)


def outside(x):
    """算不算对外的收支:理财等往返、本人账户互转、组内互转不算。"""
    return not (x['round'] or x['cptype'] == SELF or x.get('inner'))


def cp_name(x):
    """合计时算在谁头上:经支付平台的算实际对手;看不出的写「经……,商户不明」,不把平台当成一个大对手。"""
    from .pivot import cp_label
    if x.get('real'):
        return x.get('real_name') or x['real']
    return cp_label({'counterpart': x['counterpart'], 'counterpart_account': x['cp_account'], 'remark': x.get('remark')})


MONTH_HEAD = ['币种', '月份', '收入笔数', '收入', '支出笔数', '支出', '净额(收-支)', '月末余额合计',
              '大额笔数', '存现', '取现', '不算收支的转入', '不算收支的转出']
MONTH_MONEY = (3, 5, 6, 7, 9, 10, 11, 12)


def by_month(recs):
    """按月收支。recs 要按时间排好。月末余额:每个账户到这个月为止最后一笔的余额相加,没有余额列的账户不计。"""
    zero = Decimal(0)
    out, last = OrderedDict(), {}
    for x in recs:
        fx = x.get('fx') or ''
        k = (fx, x['date'][:7])
        if k not in out:
            out[k] = {'in': [0, zero], 'out': [0, zero], 'big': 0, 'cash': [zero, zero], 'skip': [zero, zero], 'bal': None}
        m, amt = out[k], x['amount']
        j = 0 if amt > 0 else 1
        if outside(x):
            c = m['in' if amt > 0 else 'out']
            c[0] += 1
            c[1] += abs(amt)
            m['big'] += '大额' in x['tags']
            if x['cash']:
                m['cash'][j] += abs(amt)
        else:
            m['skip'][j] += abs(amt)
        if x.get('balance') not in (None, ''):
            try:
                last.setdefault(fx, {})[norm(x['own'])] = _dec(x['balance'])
            except ArithmeticError:
                pass
        if last.get(fx):
            m['bal'] = sum(last[fx].values(), zero)
    rows = []
    for (fx, mon), m in sorted(out.items()):
        rows.append([fx or '人民币', mon, m['in'][0], m['in'][1], m['out'][0], m['out'][1], m['in'][1] - m['out'][1],
                     m['bal'], m['big'] or None, m['cash'][0] or None, m['cash'][1] or None,
                     m['skip'][0] or None, m['skip'][1] or None])
    return rows


CP_HEAD = ['对手', '类型', '收入笔数', '收入', '支出笔数', '支出', '差额(收-支)', '合计笔数', '首次', '末次',
           '对方账号', '涉及的本方账户', '币种']
CP_MONEY = (3, 5, 6)


def by_counterpart(recs, own_label=None):
    """对手合计(按往来金额从大到小)。同名不同账号的合在一起,账号都列出;同名不一定是同一个人。"""
    zero = Decimal(0)
    # 只写了账号的,账号在别处写过户名就算那个户名
    names = {}
    for x in recs:
        if x['cp_account'] and plain_name(x['counterpart']):
            names.setdefault(norm(x['cp_account']), set()).add(x['counterpart'].strip())
    out = {}
    for x in recs:
        if not outside(x):
            continue
        label = cp_name(x)
        typ = x['real_type'] if x.get('real') else x['cptype']
        if x['cp_account'] and not plain_name(x['counterpart']):
            got = names.get(norm(x['cp_account'])) or ()
            label = next(iter(got)) if len(got) == 1 else label
        k = (x.get('fx') or '', plain_name(label))
        c = out.setdefault(k, {'name': label, 'type': typ, 'in': [0, zero], 'out': [0, zero], 'first': x['date'],
                               'last': x['date'], 'accts': OrderedDict(), 'own': OrderedDict()})
        if c['type'] in (NUM, NONE):
            c['type'] = typ
        v = c['in' if x['amount'] > 0 else 'out']
        v[0] += 1
        v[1] += abs(x['amount'])
        c['first'], c['last'] = min(c['first'], x['date']), max(c['last'], x['date'])
        if x['cp_account'] and not x.get('real'):          # 平台的收款账号不是实际对手的
            c['accts'].setdefault(norm(x['cp_account']), x['cp_account'])
        c['own'].setdefault(own_label(x) if own_label else x['own'], None)
    rows = []
    for (fx, _k), c in out.items():
        a, o = list(c['accts'].values()), [t for t in c['own'] if t]
        rows.append([c['name'], c['type'], c['in'][0] or None, c['in'][1] or None, c['out'][0] or None, c['out'][1] or None,
                     c['in'][1] - c['out'][1], c['in'][0] + c['out'][0], c['first'][:10], c['last'][:10],
                     _some(a), _some(o), fx or '人民币'])
    rows.sort(key=lambda r: (r[12] != '人民币', -((r[3] or 0) + (r[5] or 0)), r[0]))
    return rows


def _some(lst, n=8):
    return '、'.join(lst[:n]) + (f' 等 {len(lst)} 个' if len(lst) > n else '')


# ---------- 整理页:「收付」「提示说明」两列 ----------

SIDE, TIPS = '收付标志(统一)', '提示说明'


def side_and_tips(res, headers, above, data, own=(), holders=()):
    """识别结果对回表里的每一行 → (每行的收 / 付, 每行的提示)。对不上的行留空。"""
    n = len(data)
    side, tips = [''] * n, [''] * n
    recs = [dict(of_record(r), _r=r) for r in res.records]
    meta_own = res.meta.get('own_accounts') or []
    annotate(recs, list(own) + [o.get(k) for o in meta_own for k in ('account', 'card')],
             list(holders) + [o.get('name') for o in meta_own])

    def row_no(x):
        v = x['_r'].get('row_no')
        return v if isinstance(v, int) else -1
    shift = 0                      # 分页导出重复的表头行在表里已经去掉,后面的行号跟着错开
    for x in sorted(recs, key=row_no):
        if row_no(x) < 0:
            continue
        raw = {str(k): str(v).strip() for k, v in (x['_r'].get('raw') or {}).items()}
        at = row_no(x) - len(above) - 2
        for s in range(shift, shift + 60):
            i = at - s
            if i < 0:
                break
            if i < n and _same_row(headers, data[i], raw):
                shift = s
                side[i], tips[i] = '收' if x['amount'] > 0 else '付', '、'.join(x['tags'])
                break
    # 同一笔在表里有账号、卡号两种写法的,第二次出现的行没计入,写明原因免得以为漏了
    for v in (getattr(res, 'skipped', None) or {}).get('same_account') or []:
        i = v - len(above) - 2 if isinstance(v, int) else -1
        if 0 <= i < n and not side[i]:
            tips[i] = '重复行:这笔用账号、卡号各记了一次,只算一次'
    return side, tips


def _same_row(headers, row, raw):
    seen = [(raw[h], str(v if v is not None else '').strip()) for h, v in zip(headers, row) if h in raw]
    return bool(seen) and sum(a == b for a, b in seen) >= 0.7 * len(seen)


def color(ws, side_col=None, money_cols=(), tip_col=None):
    """收入红、支出绿,重点提示浅橙底:用条件格式,几万行也不慢,排序、筛选后仍然对。重做时先去掉上次加的。"""
    from openpyxl.formatting.formatting import ConditionalFormattingList
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter as L
    keep = ConditionalFormattingList()
    for rng in ws.conditional_formatting:
        for rule in rng.rules:
            f = ''.join(rule.formula or ())
            if '="收"' not in f and '="付"' not in f and '"大额"' not in f:
                keep.add(str(rng.sqref), rule)
    ws.conditional_formatting = keep
    last = max(ws.max_row or 1, 2)
    paint_range(ws, side_col, money_cols, tip_col, last, FormulaRule, Font, PatternFill, L)


def paint_range(ws, side_col, money_cols, tip_col, last, FormulaRule, Font, PatternFill, L):
    if side_col:
        for word, rgb in (('收', 'C00000'), ('付', '00703C')):
            for j in sorted({side_col, *money_cols}):
                ws.conditional_formatting.add(f'{L(j)}2:{L(j)}{last}',
                                              FormulaRule(formula=[f'${L(side_col)}2="{word}"'], font=Font(color=rgb)))
    if tip_col:
        c = f'${L(tip_col)}2'
        ws.conditional_formatting.add(
            f'{L(tip_col)}2:{L(tip_col)}{last}',
            FormulaRule(formula=[f'OR(ISNUMBER(SEARCH("大额",{c})),ISNUMBER(SEARCH("现",{c})),ISNUMBER(SEARCH("深夜",{c})))'],
                        fill=PatternFill('solid', bgColor='FCE4D6')))
