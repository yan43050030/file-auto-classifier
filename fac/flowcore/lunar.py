# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""农历（阴历）与公历换算，1900–2100 年。不依赖第三方库（便携版离线可用）。

数据表为通行的农历月份编码：每年一个整数
  低 4 位      闰哪个月（0 = 无闰月）
  0x8000 >> m  第 m 月为大月（30 天），否则小月（29 天）
  0x10000      闰月为大月
起点：公历 1900-01-31 = 农历 1900 年正月初一。
"""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from typing import Optional

_INFO = [
    0x04bd8, 0x04ae0, 0x0a570, 0x054d5, 0x0d260, 0x0d950, 0x16554, 0x056a0, 0x09ad0, 0x055d2,  # 1900
    0x04ae0, 0x0a5b6, 0x0a4d0, 0x0d250, 0x1d255, 0x0b540, 0x0d6a0, 0x0ada2, 0x095b0, 0x14977,  # 1910
    0x04970, 0x0a4b0, 0x0b4b5, 0x06a50, 0x06d40, 0x1ab54, 0x02b60, 0x09570, 0x052f2, 0x04970,  # 1920
    0x06566, 0x0d4a0, 0x0ea50, 0x16a95, 0x05ad0, 0x02b60, 0x186e3, 0x092e0, 0x1c8d7, 0x0c950,  # 1930
    0x0d4a0, 0x1d8a6, 0x0b550, 0x056a0, 0x1a5b4, 0x025d0, 0x092d0, 0x0d2b2, 0x0a950, 0x0b557,  # 1940
    0x06ca0, 0x0b550, 0x15355, 0x04da0, 0x0a5b0, 0x14573, 0x052b0, 0x0a9a8, 0x0e950, 0x06aa0,  # 1950
    0x0aea6, 0x0ab50, 0x04b60, 0x0aae4, 0x0a570, 0x05260, 0x0f263, 0x0d950, 0x05b57, 0x056a0,  # 1960
    0x096d0, 0x04dd5, 0x04ad0, 0x0a4d0, 0x0d4d4, 0x0d250, 0x0d558, 0x0b540, 0x0b6a0, 0x195a6,  # 1970
    0x095b0, 0x049b0, 0x0a974, 0x0a4b0, 0x0b27a, 0x06a50, 0x06d40, 0x0af46, 0x0ab60, 0x09570,  # 1980
    0x04af5, 0x04970, 0x064b0, 0x074a3, 0x0ea50, 0x06b58, 0x05ac0, 0x0ab60, 0x096d5, 0x092e0,  # 1990
    0x0c960, 0x0d954, 0x0d4a0, 0x0da50, 0x07552, 0x056a0, 0x0abb7, 0x025d0, 0x092d0, 0x0cab5,  # 2000
    0x0a950, 0x0b4a0, 0x0baa4, 0x0ad50, 0x055d9, 0x04ba0, 0x0a5b0, 0x15176, 0x052b0, 0x0a930,  # 2010
    0x07954, 0x06aa0, 0x0ad50, 0x05b52, 0x04b60, 0x0a6e6, 0x0a4e0, 0x0d260, 0x0ea65, 0x0d530,  # 2020
    0x05aa0, 0x076a3, 0x096d0, 0x04afb, 0x04ad0, 0x0a4d0, 0x1d0b6, 0x0d250, 0x0d520, 0x0dd45,  # 2030
    0x0b5a0, 0x056d0, 0x055b2, 0x049b0, 0x0a577, 0x0a4b0, 0x0aa50, 0x1b255, 0x06d20, 0x0ada0,  # 2040
    0x14b63, 0x09370, 0x049f8, 0x04970, 0x064b0, 0x168a6, 0x0ea50, 0x06b20, 0x1a6c4, 0x0aae0,  # 2050
    0x092e0, 0x0d2e3, 0x0c960, 0x0d557, 0x0d4a0, 0x0da50, 0x05d55, 0x056a0, 0x0a6d0, 0x055d4,  # 2060
    0x052d0, 0x0a9b8, 0x0a950, 0x0b4a0, 0x0b6a6, 0x0ad50, 0x055a0, 0x0aba4, 0x0a5b0, 0x052b0,  # 2070
    0x0b273, 0x06930, 0x07337, 0x06aa0, 0x0ad50, 0x14b55, 0x04b60, 0x0a570, 0x054e4, 0x0d160,  # 2080
    0x0e968, 0x0d520, 0x0daa0, 0x16aa6, 0x056d0, 0x04ae0, 0x0a9d4, 0x0a2d0, 0x0d150, 0x0f252,  # 2090
    0x0d520,                                                                                    # 2100
]
MIN_YEAR, MAX_YEAR = 1900, 2100
_BASE = date(1900, 1, 31)

_MONTH_CN = ["正", "二", "三", "四", "五", "六", "七", "八", "九", "十", "冬", "腊"]
_DAY_TEN = ["初", "十", "廿", "三"]
_DIGIT = ["日", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十"]


def _leap_month(y: int) -> int:
    return _INFO[y - MIN_YEAR] & 0xF


def _leap_days(y: int) -> int:
    if not _leap_month(y):
        return 0
    return 30 if _INFO[y - MIN_YEAR] & 0x10000 else 29


def _month_days(y: int, m: int) -> int:
    return 30 if _INFO[y - MIN_YEAR] & (0x10000 >> m) else 29


@lru_cache(maxsize=None)
def _year_days(y: int) -> int:
    return sum(_month_days(y, m) for m in range(1, 13)) + _leap_days(y)


@lru_cache(maxsize=None)
def _year_start(y: int) -> date:
    """农历 y 年正月初一对应的公历日期。"""
    return _BASE + timedelta(days=sum(_year_days(x) for x in range(MIN_YEAR, y)))


def to_lunar(d: date) -> Optional[tuple[int, int, int, bool]]:
    """公历 → (农历年, 月, 日, 是否闰月)。超出 1900-01-31 ~ 2100 年底返回 None。"""
    if d < _BASE:
        return None
    y = MIN_YEAR
    while y <= MAX_YEAR and _year_start(y) + timedelta(days=_year_days(y)) <= d:
        y += 1
    if y > MAX_YEAR:
        return None
    off = (d - _year_start(y)).days
    leap = _leap_month(y)
    for m in range(1, 13):
        n = _month_days(y, m)
        if off < n:
            return y, m, off + 1, False
        off -= n
        if m == leap:
            n = _leap_days(y)
            if off < n:
                return y, m, off + 1, True
            off -= n
    return None


@lru_cache(maxsize=4096)
def to_solar(y: int, m: int, d: int, leap: bool = False) -> Optional[date]:
    """农历 → 公历。该月没有这一天（小月的三十）取当月最后一天；要的闰月今年没有，按正常月。"""
    if not (MIN_YEAR <= y <= MAX_YEAR) or not (1 <= m <= 12):
        return None
    off = 0
    lm = _leap_month(y)
    for k in range(1, m):
        off += _month_days(y, k)
        if k == lm:
            off += _leap_days(y)
    if leap and lm == m:
        off += _month_days(y, m)
        n = _leap_days(y)
    else:
        n = _month_days(y, m)
    return _year_start(y) + timedelta(days=off + min(d, n) - 1)


def lunar_text(m: int, d: int, leap: bool = False) -> str:
    """九月初八、闰四月廿一、腊月三十。"""
    if d == 10:
        dd = "初十"
    elif d == 20:
        dd = "二十"
    elif d == 30:
        dd = "三十"
    else:
        dd = _DAY_TEN[d // 10] + _DIGIT[d % 10]
    return f"{'闰' if leap else ''}{_MONTH_CN[m - 1]}月{dd}"


def birthdays_in(birth: date, year: int) -> list[tuple[date, str]]:
    """birth 出生的人在公历 year 年的生日：[(公历日期, "阳历生日"), (公历日期, "阴历生日（九月初八）")]。

    阴历生日：按出生那天的农历月日，每年换算回公历（同一公历年里可能有两次或一次都没有，都照实列）；
    生在闰月的按正常月过；2 月 29 日出生的平年按 2 月 28 日。
    """
    out = []
    try:
        out.append((date(year, birth.month, birth.day), "阳历生日"))
    except ValueError:
        out.append((date(year, 2, 28), "阳历生日"))
    lb = to_lunar(birth)
    if lb:
        _, lm, ld, _leap = lb
        label = f"阴历生日（{lunar_text(lm, ld)}）"
        for ly in (year - 1, year):
            s = to_solar(ly, lm, ld)
            if s and s.year == year:
                out.append((s, label))
    return out


def near_birthday(birth: Optional[date], d: date, before: int = 3, after: int = 0) -> Optional[tuple[str, int, date]]:
    """d 是否在生日前 before 天到后 after 天之内。返回 (阳历生日 / 阴历生日（…）, 距生日天数（负 = 生日前）, 生日日期)。"""
    if birth is None:
        return None
    best = None
    for y in (d.year - 1, d.year, d.year + 1):
        for bd, label in birthdays_in(birth, y):
            gap = (d - bd).days
            if -before <= gap <= after and (best is None or abs(gap) < abs(best[1])):
                best = (label, gap, bd)
    return best


def gap_text(gap: int) -> str:
    return "当天" if gap == 0 else (f"前 {-gap} 天" if gap < 0 else f"后 {gap} 天")
