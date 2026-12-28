# -*- coding: utf-8 -*-
"""地址归一:同一个地址各家登记的写法不同(省市写没写全、「一号楼」和「1号楼」、带不带「室」)时认作一个。

拆成 省 / 市 / 区县 / 街道乡镇 / 其余 五段:「其余」归一后相同、前面几段没有互相矛盾的,是同一个地址。
「朝阳区某小区」同时对得上北京和长春两个地址时分不清,单独留着。
"""
import re
import unicodedata

_PROV = ('北京 天津 上海 重庆 河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 福建 江西 山东 河南 湖北 湖南 广东 海南 '
         '四川 贵州 云南 陕西 甘肃 青海 台湾 内蒙古 广西 西藏 宁夏 新疆 香港 澳门').split()
_CITY_PROV = {'北京', '天津', '上海', '重庆'}
_PROV_RE = re.compile('(' + '|'.join(_PROV) + r')(?:省|市|壮族自治区|回族自治区|维吾尔自治区|自治区|特别行政区)?')
_CITY_RE = re.compile(r'([一-龥]{2,10}?)(?:市|自治州|地区|盟)(?!场|政|民|辖)')
_DIST_RE = re.compile(r'[一-龥]{1,9}?(?:区|县|旗|市)(?!场|政|民|委|域)')
_TOWN_RE = re.compile(r'([一-龥]{1,7}?)(?:街道办事处|街道办|街道|镇|乡)(?!村)')
_NOT_ADMIN = re.compile(r'[小社园校厂库院]区|[路街巷村弄号]|大厦|花园|公寓')
_DIGIT = {c: i for i, c in enumerate('零一二三四五六七八九')}
_DIGIT.update({'〇': 0, '两': 2})
_CN_NUM = re.compile(r'[零〇一二三四五六七八九十百]+(?=号|楼|栋|幢|座|单元|层|室|弄|组|队|门)|'
                     r'(?<=[楼栋幢座元层号])[零〇一二三四五六七八九十百]+$')


def _num(s):
    if not re.search('[十百]', s):
        return ''.join(str(_DIGIT[c]) for c in s)
    total = cur = 0
    for c in s:
        if c in '十百':
            total += (cur or 1) * (10 if c == '十' else 100)
            cur = 0
        else:
            cur = _DIGIT[c]
    return str(total + cur)


def split(addr):
    """→ (省, 市, 区县, 街道乡镇, 其余)。前四段没写的是空串。"""
    t = unicodedata.normalize('NFKC', str(addr or '')).upper()
    t = re.sub(r'[\s,,。.;、·()\[\]【】"“”\']+', '', t)
    t = re.sub(r'^中国', '', t).replace('市辖区', '').replace('#', '号')
    prov = city = dist = town = ''
    m = _PROV_RE.match(t)
    if m and not re.match(r'[东西南北中]?[路街巷]', t[m.end():]):     # 「北京路 8 号」不是北京市
        prov, t = m.group(1), t[m.end():]
        if prov in _CITY_PROV and t.startswith(prov + '市'):           # 「北京市北京市朝阳区」
            t = t[len(prov) + 1:]
    m = _CITY_RE.match(t)
    if m and prov not in _CITY_PROV and not _NOT_ADMIN.search(m.group(0)):
        city, t = m.group(1), t[m.end():]
    m = _DIST_RE.match(t)
    if m and not _NOT_ADMIN.search(m.group(0)):
        dist, t = m.group(0), t[m.end():]
    m = _TOWN_RE.match(t)
    if m and not _NOT_ADMIN.search(m.group(1)) and len(t) > m.end():
        town, t = m.group(1), t[m.end():]
    t = _CN_NUM.sub(lambda k: _num(k.group(0)), t)
    t = re.sub(r'(?<=\d)(?:号?[栋幢]|号楼|楼(?=\d+(?:单元|室|$)))', '号楼', t)
    t = re.sub(r'(?<=\d)[室户]$', '', t)
    return prov, city, dist, town, re.sub(r'[-—–_~]+', '-', t)


def _fits(a, b):
    """前四段互不矛盾(一边没写不算矛盾)。"""
    (pa, ca, da, ta), (pb, cb, db, tb) = a[:4], b[:4]
    if ca and not da and db == ca + '市':     # 「昆山市」单写时像地级市,写全了是苏州市下面的县级市
        ca, da = '', db
    elif cb and not db and da == cb + '市':
        cb, db = '', da
    if da != db and da and db:              # 「杭州西湖区」= 杭州市 + 西湖区
        if len(da) < len(db):
            (pa, ca, da, ta), (pb, cb, db, tb) = (pb, cb, db, tb), (pa, ca, da, ta)
        if not da.endswith(db) or ca or len(da) - len(db) < 2:
            return False
        ca, da = da[:-len(db)], db
    return all(not x or not y or x == y for x, y in ((pa, pb), (ca, cb), (da, db), (ta, tb)))


def group(addrs, strict=False):
    """{地址原文: 代表写法}。代表写法取这一组里写得最全的。
    strict(不同人之间比对时用):除了「其余」相同,省、市、区县里至少有一段两边都写了且相同,
    免得各地同名的小区被当成一处。"""
    out, buckets = {}, {}
    for a in dict.fromkeys(addrs):
        s = split(a)
        # 没有门牌、楼号,剩下的又很短的(只写到区县、街道),只认写法完全一样的
        tail = s[4] if re.search(r'\d', s[4]) and len(s[4]) >= 3 or len(s[4]) >= 4 else None
        buckets.setdefault(tail if tail is not None else ('=',) + s, []).append((a, s))
    for lst in buckets.values():
        lst.sort(key=lambda x: (-sum(map(bool, x[1][:4])), -len(x[0])))
        reps = []
        for a, s in lst:
            hits = [r for r in reps if _fits(s, r[1]) and (not strict or s == r[1] or _shares(s, r[1]))]
            if len(hits) == 1:
                out[a] = hits[0][0]
            else:                              # 没有对得上的,或对得上几个、分不清
                reps.append((a, s))
                out[a] = a
    return out


def _shares(a, b):
    if a[0] and a[0] == b[0] and a[0] in _CITY_PROV:
        return True
    if (a[1] and b[2] == a[1] + '市') or (b[1] and a[2] == b[1] + '市'):
        return True
    return bool(a[1] and a[1] == b[1]) or bool(a[2] and b[2] and (a[2].endswith(b[2]) or b[2].endswith(a[2])))
