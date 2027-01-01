# -*- coding: utf-8 -*-
"""备注类文字(摘要、附言、备注、留言、用途、补充备注……)凑全:识别时只取一列当摘要,给人看的地方要把几列都带上。
用户 2026-12-31 定:这类信息一定不能漏。只用来看;判断类型、数据包仍用原来的 remark 和原表各列。"""
import re

_NOT = {'提示说明', '补全说明', '合并说明', '两份不一致', '账号来源', '可能是同一笔', '收付标志(统一)'}       # 软件自己加的
_EMPTY = {'', '-', '--', 'nan', 'None', 'null'}
_CUT = re.compile(r'[\s,,;;。、/|]+')
_NOHEAD = re.compile(r'第\d+列(_\d+)?|Unnamed.*')        # 识别时给没有表头的列起的名字
_HAN = re.compile(r'[\u4e00-\u9fa5]')
# 不认识的列里,看名字就知道不是文字说明的
_PLAIN = re.compile(r'证件|电话|手机|日期|时间|代码|编号|号码|号$|标志|标识|状态|币|来源|类型|类别|种类|地址|性别|姓名|户名|名称|人$|员$'
                    r'|单位|机构|银行|行$|部门|省|市|是否|结果|序号|行号|查询|审批|_src|^(branch|cp_bank|currency)$', re.I)


def is_memo(h):
    from .fillin import group_of
    h = str(h)
    return h not in _NOT and group_of(h) == '摘要附言'


def maybe(h):
    """列名不认识(或没有),要看内容才知道是不是文字说明的。"""
    from .fillin import group_of
    from .flowcore import quick_tools as QT
    h = str(h or '')
    return h not in _NOT and (not h or group_of(h) == '其他' and not _PLAIN.search(h) and not QT.is_admin(h))


def enough(h):
    return 1 if not h or _NOHEAD.fullmatch(str(h)) else 3


def wordy(vals, need=3):
    """内容是各不相同的中文文字。"""
    got = set()
    for v in vals:
        if v is not None and len(_HAN.findall(str(v))) >= 2:
            got.add(str(v).strip())
            if len(got) >= need:
                return True
    return False


def _raws(x):
    """一笔的原表各列;几份反馈合成一笔的,另一份的也算。"""
    return [d for d in [x.get('raw'), *((x.get('_merge') or {}).get('others') or {}).values()] if isinstance(d, dict)]


def columns(records):
    """这批流水里哪些列是备注类 → {列名: True/False}。
    列名不认识(或没有表头)、但内容是各不相同的中文文字的,也算。"""
    out, look = {}, {}
    for x in records:
        for raw in _raws(x):
            for h, v in raw.items():
                if h not in out:
                    out[h] = is_memo(h)
                    if not out[h] and maybe(h):
                        look[h] = set()
                got = look.get(h)
                if got is not None and not out[h] and len(_HAN.findall(str(v))) >= 2:
                    got.add(str(v).strip())
                    if len(got) >= enough(h):
                        out[h] = True
    return out


def _within(t, o):
    """t 这句话 o 里已经有了:整段包含,或够长的原文包含。「3月」不算在「13月」里。"""
    return t in o and (t == o or t in _CUT.split(o) or len(t) >= 4 and not re.fullmatch(r'[\d.\-]+', t))


def text(x, known=None, kinds=False, sep=' '):
    """一笔的全部备注类文字,重复的不写两遍。known:columns 的结果;kinds:后面再接上交易类型、渠道。sep:几段之间用什么隔开。"""
    known = {} if known is None else known
    parts = [x.get('remark')]
    for raw in _raws(x):
        for h, v in raw.items():
            if h not in known:
                known[h] = is_memo(h)
            if known[h]:
                parts.append(v)
    out = []
    for t in parts:
        t = '' if t is None else str(t).strip()
        if t in _EMPTY or any(_within(t, o) for o in out):
            continue
        out = [o for o in out if not _within(o, t)] + [t]
    if kinds:
        for t in (x.get('tx_type'), x.get('channel')):
            t = str(t or '').strip()
            if t not in _EMPTY and not any(t in o for o in out):
                out.append(t)
    return sep.join(out)
