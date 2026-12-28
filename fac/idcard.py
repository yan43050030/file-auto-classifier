# -*- coding: utf-8 -*-
"""身份证号识别与校验(GB 11643)。

18 位:前 17 位加权求和模 11 查表得校验位;
15 位:老式号码,校验省份码与出生日期的合理性。
"""

import calendar
import re

_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CHECK = '10X98765432'

# 有效省级行政区代码前两位
_PROVINCES = {
    '11', '12', '13', '14', '15', '21', '22', '23',
    '31', '32', '33', '34', '35', '36', '37',
    '41', '42', '43', '44', '45', '46',
    '50', '51', '52', '53', '54',
    '61', '62', '63', '64', '65', '71', '81', '82', '83',
}

ID18_RE = re.compile(r'(?<![0-9Xx])(\d{17}[\dXx])(?![0-9Xx])')
ID15_RE = re.compile(r'(?<!\d)(\d{15})(?!\d)')


def check_digit(digits17: str) -> str:
    """由前 17 位计算校验位。"""
    s = sum(int(d) * w for d, w in zip(digits17, _WEIGHTS))
    return _CHECK[s % 11]


def _plausible_date(yyyymmdd: str) -> bool:
    y, m, d = int(yyyymmdd[:4]), int(yyyymmdd[4:6]), int(yyyymmdd[6:8])
    return 1900 <= y <= 2099 and 1 <= m <= 12 and 1 <= d <= calendar.monthrange(y, m)[1]


def valid_id18(s: str) -> bool:
    if len(s) != 18 or not s[:17].isdigit():
        return False
    return _plausible17(s) and s[17].upper() == check_digit(s[:17])


def _plausible17(s: str) -> bool:
    """前 17 位像不像身份证号:地区码 + 出生日期。9 开头的是外国人永久居留身份证(第 2、3 位是地区码)。"""
    area = s[1:3] if s[0] == '9' else s[:2]
    return area in _PROVINCES and _plausible_date(s[6:14])


def valid_id15(s: str) -> bool:
    if len(s) != 15 or not s.isdigit():
        return False
    return s[:2] in _PROVINCES and _plausible_date('19' + s[6:12])


def id15_to_18(s: str) -> str:
    """15 位老号码升位为 18 位(出生年补 19,加校验位)。"""
    d17 = s[:6] + '19' + s[6:]
    return d17 + check_digit(d17)


def find_ids(text: str):
    """从文本中找出通过校验的身份证号(18 位原样返回,15 位也原样返回)。"""
    found = []
    for m in ID18_RE.finditer(text):
        v = m.group(1)
        if valid_id18(v) and v.upper() not in found:
            found.append(v.upper())
    for m in ID15_RE.finditer(text):
        v = m.group(1)
        if valid_id15(v) and v not in found:
            # 避免把 18 位号的子串当成 15 位号:上面的负向断言已保证边界
            found.append(v)
    return found


def find_content_ids(text: str):
    """正文里的证号。15 位的要前面不远写着「证」字才算:账号、商户号、IMSI、流水号常常也是 15 位。"""
    out = []
    for i in find_ids(text):
        if len(i) == 15:
            at = [m.start() for m in re.finditer(rf'(?<!\d){i}(?!\d)', text)]
            if not any('证' in text[max(0, a - 20):a] for a in at):
                continue
        out.append(i)
    return out


# ---------- 文件名里写得不规整的证号 ----------

_WIDE = str.maketrans('０１２３４５６７８９＊', '0123456789*')
_X_LIKE = re.compile(r'(?<=\d{17})[×✕✖ＸｘХх]')
_SPACED = re.compile(r'(?<!\d)\d(?:[\s\-_.·—–]{0,2}\d){16}[\s\-_.·—–]{0,2}[\dXx](?![\dXx])')
_WINDOW = re.compile(r'(?=(\d{17}[\dXx]))')
_ALONE18 = re.compile(r'(?<!\d)\d{17}[\dXx](?![\dXx])')
_ALONE17 = re.compile(r'(?<!\d)\d{17}(?![\dXx])')
_MASKED = re.compile(r'(?<![\dXx*])(\d{4,14})(?:[*#]{2,}|[Xx]{3,}|_{3,})(\d{2,3}[\dXx])(?![\dXx])')


def _one_slip(a, b):
    """两个 18 位号码只差一位,或只是相邻两位写反。"""
    if a[:8] != b[:8] and a[10:] != b[10:]:         # 先粗筛:错一处不可能前后两段都不一样
        return False
    diff = [i for i in range(18) if a[i] != b[i]]
    return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                              and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])


def tidy_name_ids(text: str, known=()):
    """文件名里的证号写得不规整时,换成规整的写法,后面各步(名单、智能识别、证号)就都认得。

    认这些:中间有空格 / 横线、全角数字、末位写成 ×、前后和日期或流水号连在一起;
    错一位、少末位、中间打了星号的,能唯一对上 known(名单、归档库、同一批文件里的证号)就按那个。
    返回 (整理后的文件名, 要核对的原因, 校验位不对但其余像身份证号的号码)。已有规整 18 位证号的原样返回。"""
    if any(len(i) == 18 for i in find_ids(text)):
        return text, '', ''
    t = _X_LIKE.sub('X', text.translate(_WIDE))

    def put(m, value):
        return f'{t[:m.start()]} {value} {t[m.end():]}'
    for m in _SPACED.finditer(t):
        v = re.sub(r'[^\dXx]', '', m.group(0)).upper()
        if valid_id18(v):
            return put(m, v), '', ''
    hits = {}
    for m in _WINDOW.finditer(t):
        v = m.group(1).upper()
        if valid_id18(v):
            hits.setdefault(v, m.start())
    if hits:                              # 几个证号连着写的都分开,由后面按「几个证号」处理
        out, at = '', 0
        for v, i in sorted(hits.items(), key=lambda kv: kv[1]):
            if i >= at:
                out, at = f'{out}{t[at:i]} {v} ', i + 18
        return out + t[at:], '', ''
    if find_ids(t):
        return t, '', ''                 # 15 位老号码
    known = {k.upper() for k in known if len(k) == 18}
    for m in _ALONE18.finditer(t):
        near = [k for k in known if _one_slip(m.group(0).upper(), k)]
        if len(near) == 1:
            return put(m, near[0]), f'文件名里的证号 {m.group(0)} 有误,和 {near[0]} 只差一处,按这个人归的', ''
    for m in _ALONE17.finditer(t):
        if _plausible17(m.group(0)):
            v = m.group(0) + check_digit(m.group(0))
            return put(m, v), f'文件名里的证号只有 17 位,末位按校验规则补成 {v}', ''
    for m in _MASKED.finditer(t):
        near = [k for k in known if k.startswith(m.group(1)) and k.endswith(m.group(2).upper())]
        if len(near) == 1:
            return put(m, near[0]), f'文件名里的证号打了码,只对得上 {near[0]},按这个人归的', ''
    for m in _ALONE18.finditer(t):
        v = m.group(0).upper()
        if _plausible17(v):
            return t, f'文件名里的证号 {v} 校验位不对,可能写错了一位', v
    return t, '', ''


def birth_of(s: str):
    """通过校验的身份证号 → (出生日期 date, 是否 15 位老号码);不是有效身份证号返回 (None, False)。

    15 位号码只校验省份和日期合理性、没有校验位,容易和账号、单据号撞上,调用方要标「待核」。
    """
    from datetime import date
    s = re.sub(r'\s', '', str(s or '')).upper()
    if valid_id18(s):
        ymd = s[6:14]
    elif valid_id15(s):
        ymd = '19' + s[6:12]
    else:
        return None, False
    try:
        return date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8])), len(s) == 15
    except ValueError:
        return None, False
