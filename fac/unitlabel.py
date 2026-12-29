# -*- coding: utf-8 -*-
"""文件名前面的【来源】写什么:只写认得出的银行 / 单位名,不写压缩包名。

压缩包名是打包的人随手起的(「某案协查反馈第3批」「县监委调取材料」),多半不是来源单位。所以:
- 压缩包名(包括套在里面的包):去掉「反馈、第3批、日期」这类字以后,**整个就是一家银行 / 支付机构的名字**才写,写规范名;
- 文件夹名:里面写着一家银行,或者去掉这类字以后是某某局、某某公司这样的单位名,才写;
- 都认不出就不写。归档记录里的来源单位仍记压缩包名,以前导入过的照样认得出。
"""
import re

from .doctype import _BANK_FULL, _SOURCES
from .flowcore.bankname import canonical_bank
from .idcard import find_ids

NESTED = re.compile(r'_解压(\(\d+\))?$')                # 套在里面的包解压到「包名_解压」
_ARC_EXT = re.compile(r'\.(zip|rar|7z|tar|gz|tgz|bz2|xz|z\d\d|part\d+|\d{3})(?=$|[._(])', re.I)
_FILLER = re.compile(
    r'第[一二三四五六七八九十百\d]+[批次份套号]|[一二三四五六七八九十]+[批次]|\d+[批次份]|批次|反馈|回函|复函|回复|回执|答复|'
    r'协查|调证|调取|查询|结果|材料|资料|数据|文件|附件|汇总|导出|补充|更新|电子版|'
    r'\d{4}年(\d{1,2}月(\d{1,2}[日号])?)?|\d{1,2}月(\d{1,2}[日号])?|的|[^\u4e00-\u9fa5]')
_FLOW = re.compile(r'银行|交易|流水|账单|对账单|明细|账户|信息')
_INST = re.compile(r'(局|厅|署|所|院|队|站|中心|委员会|卫健委|发改委|公司|集团|合作社|信用社|保险|证券|基金|信托|平台|支付)$')
_JUNK = re.compile(r'信息|流水|交易|账户|户籍|各|和|案|年|月|日')
_MANY = re.compile(r'等|多家|几家|各家|各银行|\d+家')
_NOT_SOURCE = re.compile(r'纪委|监委|监察|专案|案件|本院|我局')          # 办案单位自己,不是反馈单位


def _one(h):
    """正则命中的一段 → 银行规范名;「户籍信息和银行」「协查反馈银行」这种不是银行名。"""
    b = canonical_bank(h) or h
    if b.endswith('银行') and b == h and (len(h) < 4 or _JUNK.search(h)):
        return ''
    return '' if _JUNK.search(b) else b


def _bank(s, whole):
    if _MANY.search(s):
        return ''
    s = _FILLER.sub(' ', s)
    names = {b for b in (_one(m.group(0)) for m in _BANK_FULL.finditer(s)) if b}
    if len(names) != 1:                                  # 没写银行,或者写了几家:说不准是哪家
        return ''
    if whole and _FLOW.sub('', _BANK_FULL.sub('', s)).strip():
        return ''
    return names.pop()


def _clean(s):
    s = re.sub(r'【[^】]*】', ' ', _ARC_EXT.sub('', NESTED.sub('', s or '')))
    return '' if find_ids(s) or re.search(r'\d{15,18}', s) else s        # 「张三_1101…」是人,不是单位


def from_archive(name):
    return _bank(_clean(name), True)


def from_folder(name):
    if NESTED.search(name or ''):
        return from_archive(name)
    s = _clean(name)
    if not s or _NOT_SOURCE.search(s):
        return ''
    b = _bank(s, False)
    if b:
        return b
    t = _FILLER.sub('', s)
    return t if 3 <= len(t) <= 25 and _INST.search(t) or t in {n for _rx, n in _SOURCES} else ''


def label_of(archive='', rel_dir=''):
    """压缩包名 + 包里的文件夹(散放的材料只有文件夹)→ 文件名前面写的来源;认不出返回 ''。"""
    for x in re.split(r'[\\/]+', rel_dir or ''):
        got = from_folder(x) if x and x != '.' else ''
        if got:
            return got
    return from_archive(archive)


def relabel(name, unit):
    """以前归档的文件名前面写的如果是压缩包名 → (改成什么, 要不要请人核对);不是、或不用改返回 None。

    只认程序自己加的:【】里的字要和归档记录里的来源单位对得上。你自己改过名的对不上,不动。"""
    from .naming import shorten_unit
    m = re.match(r'【(.+?)】(?=.)', name)
    full = f'【{unit}】'                                  # 单位名里自己带着【2026】的
    if unit and name.startswith(full) and len(name) > len(full):
        old, rest = unit, name[len(full):]
    elif unit and m and m.group(1) == shorten_unit(unit):
        old, rest = m.group(1), name[m.end():]
    else:
        return None
    new = from_archive(unit)
    if new == old or not rest.strip(' _') or rest.startswith('.'):
        return None
    return (f'【{new}】{rest}' if new else rest), not new and from_folder(old) == old
