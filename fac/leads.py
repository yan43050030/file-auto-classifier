# -*- coding: utf-8 -*-
"""补充调取线索:看现有流水、资料还缺哪些,写成归档库根目录的《补充调取线索.xlsx》。

三类:
  1. 可能还没调取的账户:本人名下、只在开户信息里出现;转账时对方写的是本人姓名、但这个账号没有流水;
     理财、银联这些资料里写着的本人账号。
  2. 余额接不上:前一天最后的余额和后一天最前的余额对不上,中间可能少了交易(或这几天没调到)。
  3. 各账户流水的起止时间:这个人别的账户还有流水的时段,它没有。
都是按表里写的推出来的,只是提醒去核对,不等于一定有遗漏。
"""
import os
import re
from collections import OrderedDict
from decimal import Decimal

from . import flow_tags as FT
from .util import long_path

OUT = '补充调取线索.xlsx'
ACC_HEAD = ['人员 / 企业', '账号 / 卡号', '开户行', '从哪里看出来的', '往来笔数', '转入本人这边', '从本人这边转出', '首次', '末次', '说明']
GAP_HEAD = ['人员 / 企业', '银行', '账号 / 卡号', '前一天', '前一天最后余额', '后一天', '后一天最前余额', '相差', '说明']
SPAN_HEAD = ['人员 / 企业', '银行', '账号 / 卡号', '流水起', '流水止', '笔数', '这个人最早的流水', '这个人最晚的流水', '说明']
_MAX_GAPS = 30


def _dec(v):
    try:
        return Decimal(str(v).replace(',', '')) if v not in (None, '') else None
    except ArithmeticError:
        return None


def gaps(recs):
    """一个账户的流水(同一币种)→ [(前一天, 余额, 后一天, 余额)] 接不上的;余额列不可靠的返回 None。
    同一天里的先后常常说不准,所以按天比:后一天任何一笔交易前的余额,都不等于前一天任何一笔后的余额,才算接不上。"""
    days = OrderedDict()
    for x in recs:
        b = _dec(x.get('balance'))
        if b is None:
            return None
        after, before = days.setdefault(x['date'][:10], (OrderedDict(), OrderedDict()))
        after[b] = None
        before[b - x['amount']] = None
    out, days = [], sorted(days.items())
    for (d1, (after, _b)), (d2, (_a, before)) in zip(days, days[1:]):
        if not set(after) & set(before):
            # 当天的收尾余额:不是当天别的交易起点的那个
            end = [b for b in after if b not in days_before(days, d1)] or list(after)
            start = [b for b in before if b not in dict(days)[d2][0]] or list(before)
            out.append((d1, end[-1] if len(end) == 1 else None, d2, start[0] if len(start) == 1 else None))
    if len(days) > 5 and len(out) > max(2, 0.2 * (len(days) - 1)):
        return None                     # 对不上的太多:余额列本身不可靠
    return out


def days_before(days, d):
    return dict(days)[d][1]


class Leads:
    def __init__(self, items=()):
        self.acc, self.gap, self.span, self.unsure = [], [], [], []
        self.docs = {}               # 人员文件夹 → {账号: (写法, 资料类型, 开户行)}
        for it in items:
            for r in it.records:
                if r.spec.group not in ('理财信托证券', '银联'):
                    continue
                for h, v in r.data.items():
                    if re.search(r'(?:银行|资金|结算|关联|入账|扣款)\S*(?:账号|卡号|账户)|^(?:银行)?卡号$|^银行账号$', str(h)) \
                            and not re.search(r'对方|收款|付款|商户|名|行|类', str(h).replace('银行', '')) \
                            and re.fullmatch(r'\d{12,25}', re.sub(r'[\s_-]', '', str(v))):
                        if not r.name or FT.plain_name(r.name) in it.person:
                            self.docs.setdefault(it.person, {}).setdefault(FT.norm(v), (str(v).strip(), r.spec.name, r.get('开户行', '开户银行', '银行名称')))

    def add(self, folder, data):
        """一个人读完(load_person 的结果)。"""
        who = FT.plain_name(data.get('name') or folder)
        flow = [a for a in data.get('accounts') or [] if a.get('status') == '有流水']
        have = {FT.norm(a.get(k)) for a in flow for k in ('account', 'card') if a.get(k)}
        rows = OrderedDict()
        for a in data.get('accounts') or []:
            pair = [FT.norm(a.get(k)) for k in ('account', 'card') if a.get(k)]
            if a.get('status') == '有流水' or not pair or set(pair) & have:
                continue
            if a.get('name') and who and FT.plain_name(a['name']) != who:
                continue
            st = a.get('account_status') or ''
            rows[pair[0]] = [folder, a.get('card') or a.get('account'), a.get('bank') or '', '开户信息', 0, Decimal(0), Decimal(0), '', '',
                             '有开户信息,没有流水' + (f';账户状态:{st}' if st else '') + (f';余额 {a["balance"]}' if a.get('balance') else '')]
            for n in pair:
                rows.setdefault(n, rows[pair[0]])
        for x in data['records']:
            n = FT.norm(x['cp_account'])
            if x['cptype'] != FT.SELF or x['round'] or len(re.sub(r'\D', '', n)) < 8 or n in have:
                continue
            if FT.plain_name(x['counterpart']) != who:
                continue
            r = rows.get(n)
            if r is None:
                src = (x.get('_src') or {}).get('raw') or {}
                r = rows[n] = [folder, x['cp_account'], src.get('cp_bank') or '', '本人互转', 0, Decimal(0), Decimal(0), '', '',
                               '转账时对方户名是本人,这个账号没有流水']
            elif '本人互转' not in r[3]:
                r[3] += '、本人互转'
            r[4] += 1
            r[5 if x['amount'] > 0 else 6] += abs(x['amount'])
            d = x['date'][:10]
            r[7], r[8] = min(r[7] or d, d), max(r[8], d)
        for n, (v, kind, bank) in (self.docs.get(folder) or {}).items():
            if n in have:
                continue
            r = rows.get(n)
            if r is None:
                rows[n] = [folder, v, bank, kind, 0, Decimal(0), Decimal(0), '', '', '资料里写着这个账号,没有流水']
            elif kind not in r[3]:
                r[3] += f'、{kind}'
        seen, mine = set(), []
        for r in rows.values():
            if id(r) not in seen:
                seen.add(id(r))
                mine.append(r)
        self.acc += sorted(mine, key=lambda r: (-(r[5] + r[6]), r[3], r[1]))

        by = OrderedDict()
        for x in sorted(data['records'], key=lambda x: (x['date'], x['time'])):
            by.setdefault((FT.norm(x['own']), x.get('fx') or ''), []).append(x)
        ends = [(lst[0]['date'][:10], lst[-1]['date'][:10]) for lst in by.values()]
        lo, hi = min((a for a, _b in ends), default=''), max((b for _a, b in ends), default='')
        for (own, _fx), lst in by.items():
            bank, no = lst[0]['bank'], lst[0]['own']
            a, b = lst[0]['date'][:10], lst[-1]['date'][:10]
            if len(by) > 1:
                late, early = _months(lo, a), _months(b, hi)
                why = '、'.join(t for t in (f'比最早的晚 {late} 个月' if late >= 3 else '', f'比最晚的早 {early} 个月' if early >= 3 else '') if t)
                if why:
                    self.span.append([folder, bank, no, a, b, len(lst), lo, hi, why + ';可能是后来开户、已经销户,也可能没调全'])
            got = gaps(lst)
            if got is None:
                if any(x.get('balance') not in (None, '') for x in lst):
                    self.unsure.append(f'{folder} {bank} {no}')
                continue
            for d1, b1, d2, b2 in got[:_MAX_GAPS]:
                self.gap.append([folder, bank, no, d1, b1, d2, b2, b2 - b1 if b1 is not None and b2 is not None else None,
                                 '中间可能少了交易' + (f'(还有 {len(got) - _MAX_GAPS} 处没列)' if len(got) > _MAX_GAPS else '')])

    def write(self, lib, log=print):
        from openpyxl import Workbook
        from .flow_book import _digest, _same, _save, _sheet
        path = os.path.join(lib, OUT)
        n = len(self.acc) + len(self.gap) + len(self.span)
        if not n:
            try:
                os.remove(long_path(path))
            except OSError:
                pass
            return '', 0
        digest = _digest(self.acc + self.gap + self.span + self.unsure)
        if _same(path, digest):
            return path, n
        wb = Workbook(write_only=True)
        _ws, put, done = _sheet(wb, '可能没调取的账户', ACC_HEAD, [30, 24, 22, 20, 9, 16, 16, 12, 12, 50],
                                '「本人互转」是按对方户名认的,同名不同人的要排除。账户状态写着销户的,也可以调取销户前的流水;银行已经答复没有交易的,不用再调。')
        for r in self.acc:
            put([v or None if j in (4, 5, 6) else v for j, v in enumerate(r)], (5, 6))
        done()
        note = '按天比余额:后一天最前的余额和前一天最后的余额接不上。'
        if self.unsure:
            note += '这些账户的余额大多对不上(或有几笔没写余额),没有逐条列:' + '、'.join(self.unsure)
        _ws, put, done = _sheet(wb, '余额接不上', GAP_HEAD, [30, 16, 24, 12, 16, 12, 16, 16, 34], note)
        for r in self.gap:
            put(r, (4, 6, 7))
        done()
        _ws, put, done = _sheet(wb, '起止时间不齐', SPAN_HEAD, [30, 16, 24, 12, 12, 8, 16, 16, 56])
        for r in self.span:
            put(r)
        done()
        try:
            _save(wb, path, digest)
        except Exception as e:  # noqa: BLE001
            log(f'[提示] 补充调取线索没更新:{e}')
            return '', 0
        return path, n


def _months(a, b):
    try:
        return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])
    except ValueError:
        return 0
