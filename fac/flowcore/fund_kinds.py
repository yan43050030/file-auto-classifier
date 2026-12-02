# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""理财 / 证券 / 定期 往返：同一笔钱买进去、赎回来，再买进去……

这类交易在流水里一进一出各记一次，常买理财的卡一年能"流过"几亿元，但钱还是那笔钱。
统计收入、支出、交易量时要单列、不算进去 —— 否则资金量会被放大几十倍。

判断规则与资金审查（money_follow 的去向 / 来源分类）用同一套关键词，免得两处结论对不上。
"""
from __future__ import annotations

from .fundwords import (
    _KW_PURE_INTEREST, _KW_SECURITIES, _KW_TERM, _KW_WEALTH_BACK, _KW_WEALTH_BUY, _has, _norm_acct, _wtxt)

NAMES = {"wealth": "理财 / 基金 / 存单", "securities": "证券 / 期货", "term": "定期存款"}
_BACK = ("赎回", "到期", "兑付", "本息", "转活期")


def round_trip(text: str, cp_acct: str, cents: int) -> str:
    """'wealth' / 'securities' / 'term'，不是往返返回 ''。

    text：摘要、渠道、交易类型、对方户名拼在一起；cents：带符号金额（分），入正出负。
    结息、利息（不带赎回 / 到期字样）是实际收入，不算往返。
    """
    t = _wtxt(text or "")         # 「投资管理有限公司」「基金会」不是理财
    has_cp = bool(_norm_acct(cp_acct or ""))
    if cents < 0:
        if _has(t, _KW_WEALTH_BUY):
            return "wealth"
        if _has(t, _KW_SECURITIES):
            return "securities"
        if _has(t, _KW_TERM):
            return "term"
        return ""
    if _has(t, _KW_PURE_INTEREST) and not has_cp and not _has(t, _BACK + ("本金", "支取")):
        return ""
    if _has(t, _BACK) or (_has(t, _KW_WEALTH_BACK) and not has_cp):
        return "term" if _has(t, _KW_TERM) and not _has(t, _KW_WEALTH_BUY) else "wealth"
    if _has(t, _KW_SECURITIES):
        return "securities"
    if _has(t, _KW_TERM):
        return "term"
    return ""
