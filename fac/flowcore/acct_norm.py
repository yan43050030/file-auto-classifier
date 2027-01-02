# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""账号归一（全系统唯一来源）。

查控平台 / 部分银行反馈的账号后面会挂币种、钞汇标志："6222021234567890123_156"、"…-156-1"、"…_CNY"。
交易对方那一侧写的却是光秃秃的账号 —— 不去掉后缀，本人账户之间的互转、追踪、内部往来全都对不上。

只去掉"分隔符 + 币种代码（+ 钞汇标志）"这种确定的写法；没有分隔符的（"…123156"）不动，
那种由「账户核对」按前后缀相近给出候选，人确认后记成别名（account_aliases）。
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

# 币种代码：数字（ISO 4217）或字母；后面可再跟钞汇标志
_CUR = {"156": "CNY", "CNY": "CNY", "RMB": "CNY",
        "840": "USD", "USD": "USD", "978": "EUR", "EUR": "EUR", "344": "HKD", "HKD": "HKD",
        "392": "JPY", "JPY": "JPY", "826": "GBP", "GBP": "GBP", "036": "AUD", "AUD": "AUD",
        "124": "CAD", "CAD": "CAD", "702": "SGD", "SGD": "SGD", "756": "CHF", "CHF": "CHF",
        "446": "MOP", "MOP": "MOP", "KRW": "KRW", "NZD": "NZD", "THB": "THB", "SEK": "SEK", "NOK": "NOK", "DKK": "DKK", "RUB": "RUB", "TWD": "TWD",
        "人民币": "CNY", "美元": "USD", "欧元": "EUR", "港币": "HKD", "日元": "JPY", "英镑": "GBP", "澳元": "AUD", "加元": "CAD"}
_SUFFIX = re.compile(r"^(?P<base>.*?[0-9A-Za-z*]{6,})\s*[_\-/#.·|\s（(\[【]\s*(?P<cur>156|CNY|RMB|840|USD|978|EUR|344|HKD|392|JPY|"
                     r"826|GBP|036|AUD|124|CAD|702|SGD|756|CHF|446|MOP|KRW|NZD|THB|SEK|NOK|DKK|RUB|TWD|人民币|美元|欧元|港币|日元|英镑|澳元|加元)"
                     r"(?:\s*[_\-/#.·|\s]\s*(?:0|1|2|钞|汇|现钞|现汇|钞户|汇户))?\s*[)）\]】]?\s*$", re.I)


# 软件生成的文件在扩展名前加标记，和原始文件分开：从头生成的「_软件生成」，在原始文件上整理过的「_软件整理」
# 管理、清算机构：它们反馈的是「哪些银行有开户」，自己不给个人开户，不能当成开户银行
_OVERSEER = re.compile(r"人民银行|反洗钱|银保监|银监|金融监督|金融监管|外汇管理|征信中心|[银网]联(?!商务)|清算(中心|总中心|公司)|登记(托管|结算)|国库")


def overseer(name: str) -> bool:
    return bool(_OVERSEER.search(name or ""))


MADE, TIDIED = "_软件生成", "_软件整理"


def drop_mark(name: str) -> str:
    """文件名去掉软件标记：同一份材料加没加标记，都认成同一份。"""
    return re.sub(rf"({MADE}|{TIDIED})(?=\.[A-Za-z0-9]{{1,5}}$|$)", "", name or "")


def split_suffix(s: str) -> tuple[str, str]:
    """"6222…_156_1" → ("6222…", "CNY")；没有币种后缀 → (原样, "")。"""
    t = unicodedata.normalize("NFKC", str(s or "")).strip()
    m = _SUFFIX.match(t)
    if not m:
        return t, ""
    return m.group("base"), _CUR[m.group("cur").upper()]


def norm_acct(s: str) -> str:
    """账号归一：去掉人民币后缀（外币后缀保留，免得和人民币户混成一个）、空格横杠，只留字母数字和打码星号。"""
    return _norm(s if isinstance(s, str) else str(s or ""))


@lru_cache(maxsize=200_000)            # 同一批账号在流水里反复出现，算一次就够
def _norm(s: str) -> str:
    base, cur = split_suffix(s)
    t = base if cur == "CNY" else unicodedata.normalize("NFKC", str(s or ""))
    return re.sub(r"[^0-9A-Za-z*]", "", t).upper()


# 尾部没有分隔符、直接接着币种和序号的子账户：…0123CNY0、…0123EUR2；软件自己分开放外币时加的：…0123-USD、-FX
_GLUED = re.compile(r"^(?P<base>[0-9*]{8,})(?P<cur>CNY|RMB|USD|EUR|HKD|JPY|GBP|AUD|CAD|SGD|CHF|MOP|KRW|NZD|THB|SEK|NOK|DKK|RUB|TWD)(?P<no>\d{0,2})$", re.I)
_NAMES = {"USD": "美元", "EUR": "欧元", "HKD": "港币", "JPY": "日元", "GBP": "英镑", "AUD": "澳元", "CAD": "加元", "SGD": "新加坡元", "CHF": "瑞士法郎", "MOP": "澳门元",
          "KRW": "韩元", "NZD": "新西兰元", "THB": "泰铢", "SEK": "瑞典克朗", "NOK": "挪威克朗", "DKK": "丹麦克朗", "RUB": "卢布", "TWD": "新台币", "FX": "外币"}


@lru_cache(maxsize=50_000)
def split_tail(s: str) -> tuple[str, str, str]:
    """账号、币种代码、子账户序号："…0123-USD" → ("…0123", "USD", "")；"…0123CNY0" → ("…0123", "CNY", "0")。没有尾巴的原样。只用来显示和核对，库里的号不改。"""
    t = unicodedata.normalize("NFKC", str(s or "")).strip()
    if t.endswith("-FX"):
        return t[:-3], "FX", ""
    base, cur = split_suffix(t)
    if cur:
        return base, cur, ""
    m = _GLUED.match(t)
    return (m.group("base"), _CUR[m.group("cur").upper()], m.group("no")) if m else (str(s or "").strip(), "", "")


def cur_name(code: str) -> str:
    """币种的中文名，人民币返回空。"""
    c = (code or "").upper()
    return "" if c in ("", "CNY", "RMB", "人民币") else _NAMES.get(c, c)
