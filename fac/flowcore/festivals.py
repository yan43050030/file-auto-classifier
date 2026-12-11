# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
"""特定金额、特殊日期(摘自 Case Intel fund_review.rules)。"""
from __future__ import annotations

from datetime import date
from typing import Optional

# ═══════════════════════════════════════════════════════════
# 一、特定金额
# ═══════════════════════════════════════════════════════════
# 金额以"分"为单位。
LOVE_AMOUNTS: dict[int, str] = {
    520: "5.20（我爱你）", 521: "5.21（我爱你）", 1314: "13.14（一生一世）",
    5200: "52.00（我爱你）", 5210: "52.10（我爱你）", 13140: "131.40（一生一世）",
    52000: "520（我爱你）", 52100: "521（我爱你）", 131400: "1314（一生一世）",
    131452: "1314.52（一生一世我爱）", 334400: "3344（生生世世）",
    520000: "5200（我爱你）", 520100: "5201（我爱你）", 1314000: "13140（一生一世）",
    5200000: "52000（我爱你）", 13140000: "131400（一生一世）",
    52052000: "520520（我爱你我爱你）", 131452000: "1314520（一生一世我爱你）",
    520131400: "5201314（我爱你一生一世）",
}
# 吉利数：常见于礼金、红包、节日人情；单独出现意义不大，与节日、企业、非亲属个人叠加才提示
LUCKY_AMOUNTS: dict[int, str] = {
    c * 100: f"{c}（吉利数）" for c in (
        666, 888, 999, 1666, 1688, 1888, 2888, 3888, 5888, 6666, 6688, 6888, 8888, 9999,
        16888, 18888, 28888, 66666, 68888, 88888, 99999, 166666, 168888, 188888, 666666, 888888)
}
# 微信单个红包上限 200 元：特殊日子给个人转 200，常是"发红包"
RED_PACKET_MAX = 20000

# ═══════════════════════════════════════════════════════════
# 二、特殊日期
# ═══════════════════════════════════════════════════════════
FIXED_DAYS: dict[tuple[int, int], str] = {
    (2, 14): "情人节", (3, 14): "白色情人节", (5, 20): "5·20", (5, 21): "5·21",
    (12, 24): "平安夜",
}
# 农历节日的公历日期：按农历换算（backend/services/lunar.py，1900–2100 年），不再手填表格 ——
# 原来的手填表只到 2026 年，2027 年起七夕、春节、中秋会悄悄判不出来。
# 换算结果与原表 2013–2026 年逐一核对一致（见 tests/test_lunar_festivals.py）。
def _lunar_table(month: int, day: int) -> dict[int, tuple[int, int]]:
    from . import lunar as _L
    out = {}
    for y in range(_L.MIN_YEAR + 1, _L.MAX_YEAR):
        d = _L.to_solar(y, month, day)
        if d:
            out[y] = (d.month, d.day)
    return out


QIXI = _lunar_table(7, 7)            # 七月初七
SPRING = _lunar_table(1, 1)          # 正月初一
MID_AUTUMN = _lunar_table(8, 15)     # 八月十五
LUNAR_YEARS = (min(QIXI), max(QIXI))
# 节前送礼窗口：春节、中秋前多少天内（含当天）
FESTIVAL_WINDOW_DAYS = 15


def love_day(d: date) -> Optional[str]:
    """表白类特殊日子：情人节、520、七夕等。"""
    name = FIXED_DAYS.get((d.month, d.day))
    if name:
        return name
    q = QIXI.get(d.year)
    if q and (d.month, d.day) == q:
        return "七夕"
    return None


def festival_eve(d: date) -> Optional[str]:
    """春节、中秋节前 FESTIVAL_WINDOW_DAYS 天内（含当天）。表外年份返回 None。"""
    for name, table in (("春节", SPRING), ("中秋", MID_AUTUMN)):
        m = table.get(d.year)
        if not m:
            continue
        fd = date(d.year, *m)
        if 0 <= (fd - d).days <= FESTIVAL_WINDOW_DAYS:
            return f"{name}前（{fd.isoformat()}）"
    # 春节在 1 月下旬，12 月下旬的交易要看下一年的春节
    m = SPRING.get(d.year + 1)
    if m:
        fd = date(d.year + 1, *m)
        if 0 <= (fd - d).days <= FESTIVAL_WINDOW_DAYS:
            return f"春节前（{fd.isoformat()}）"
    return None
