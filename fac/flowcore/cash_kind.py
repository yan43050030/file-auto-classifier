# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""一笔流水是不是存取现。资金审查、资金追踪、流水筛选、行踪研判、快捷工具都用这一份。

只有真的拿了现金、存了现金才算：
  有对方账号（6 位以上）的是转账，不管在不在柜面办；
  写着转账支取、转账存入、非现金、现金管理的不是；
  写着利息、结息、计息的入账不是存现（「存款计息」带着「存款」两个字）；
  写明现金支取、ATM取款、现存的是。只有「现金」两个字、付给的又是别的人或单位，也不算取现。
本文件不碰数据库（sql 只拼条件），文件自动分类工具也用。
"""
import re

OUT = ("取现", "取款", "ATM取", "柜面取", "现支", "支取现金", "现金支取", "无卡取", "现金")
IN = ("存现", "现金存入", "现存", "ATM存", "柜面存", "现金缴存", "无卡存", "存款", "现金")
NOT = ("转账", "转帐", "划转", "转支", "转存", "非现金", "现汇", "现金管理", "现金宝", "现金+", "现金分红", "现金红利", "现金贷", "现金分期",
       "现金借款", "现金价值", "现金券")
NOT_IN = ("利息", "结息", "计息", "付息", "季息", "存款息", "活期存款", "协定存款", "存款户", "存款账户", "现金返还", "现金奖励", "现金红包", "返现金")   # 利息、返利带着「存款」「现金」两个字，不是存现
RAW_NOT = ("非现金", '"非现"', '"现汇"')                  # 老版本把「现金标志」写的这几样也记成了现金，看原始那一行
_OK_NAME = ("现金", "ATM", "银行", "支行", "分行", "分理处", "营业", "柜", "自助", "信用社", "信用联社", "农商行", "网点", "取款", "本人")


def _no_acct(s: str) -> bool:
    return len(re.sub(r"[^0-9A-Za-z*]", "", s or "")) < 6


def side(out: bool, text: str, acct: str = "", name: str = "", own: str = "", raw: str = "") -> str:
    """"cash" 取现 / "cash_in" 存现 / "" 都不是。text 是摘要、渠道、类型连在一起；raw 是原始那一行的 JSON，没有可以不给。"""
    words = OUT if out else IN
    if not out and any(w in text for w in NOT_IN):
        return ""
    if not any(w in text for w in words) or any(w in text for w in NOT) or not _no_acct(acct):
        return ""
    if raw and any(w in raw for w in RAW_NOT):
        return ""
    if out:
        n = re.sub(r"[\s\W\d_]", "", name or "")
        if n and n != re.sub(r"[\s\W\d_]", "", own or "") and not any(w in name for w in _OK_NAME) and not any(w in text for w in OUT[:-1]):
            return ""
        return "cash"
    return "cash_in"


def sql(T, A):
    """和 side 同样的条件，给数据库筛。T 流水表，A 账户表。"""
    from sqlalchemy import and_, func, or_, select
    nz = lambda c: func.coalesce(c, "")  # noqa: E731
    text, name = nz(T.remark) + nz(T.channel) + nz(T.tx_type), nz(T.counterpart)
    has = lambda c, ws: or_(*[c.like(f"%{w}%") for w in ws])  # noqa: E731
    own = select(A.open_name).where(A.id == T.account_id).correlate(T).scalar_subquery()
    return and_(func.length(nz(T.counterpart_account)) < 6, ~has(text, NOT), ~has(nz(T.raw_data), RAW_NOT),
                or_(and_(T.amount > 0, has(text, IN), ~has(text, NOT_IN)),
                    and_(T.amount < 0, or_(has(text, OUT[:-1]), and_(has(text, OUT[-1:]), or_(name.in_(("", "-", "--", "无")), has(name, _OK_NAME), name == own))))))
