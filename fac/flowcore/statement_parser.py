# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""银行流水解析（v3.10）：读文件 → 找表头 → 认列 → 逐行解析 → 体检。

为什么单独成模块
----------------
原来的解析散在 bank_import 里，实测一批常见格式全军覆没：
  - GBK 编码的 CSV（国内银行、支付宝导出的默认编码）整份乱码 ——
    解码用了 errors="replace"，UTF-8 永远"成功"，GBK 回退从来没走到；
  - 借方发生额 / 贷方发生额 分两列（对公账户、多数银行柜面打印）→ 0 笔入库；
  - 只有一列"交易时间 2023-01-05 14:23:45" → 日期丢了，存成空串；
  - 查控平台反馈格式（交易卡号 / 收付标志 / 交易对手账卡号 / 对手户名）
    → 对手账号没认出来、"出"没当成支出、日期丢了；
  - .xls（老格式）读不了；银行导出的".xls"其实是网页表格或文本的，也读不了；
  - 括号负数 (1,000.00)、英文表头 → 0 笔；
  - 认不出来的列只能忽略，没有办法手动指定。
而且跳过了多少行、为什么跳过，导入前后都看不到。

这里的原则
----------
1. 能自动认的自动认，认不出或认错的**可以手动指定**，指定过的格式可以**存成模板**，
   下次同样表头自动套用。
2. 导入前就把"会入库多少笔、跳过多少笔、为什么、是哪几行"算清楚给人看，
   不在导入时悄悄丢行。
3. 用**余额连续性**做体检：金额方向对不对、借贷有没有认反，余额一算就知道。
   文件里根本没有方向信息（金额全是正数、也没有借贷列）时，用余额推断每一笔的方向；
   推断不出来的如实列出，不瞎猜。
"""
from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter, OrderedDict
import re
import unicodedata
from datetime import date as _date
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from threading import Lock
from typing import Any, Iterable, Optional

import pandas as pd

from . import acct_norm as _acct_norm
from .acct_norm import drop_mark, overseer

# ── 标准字段 ──────────────────────────────────────────────────────────
# key: (显示名, 分组, 说明)
FIELDS: dict[str, tuple[str, str, str]] = {
    "tx_date": ("交易日期", "时间", "可以是只有日期，也可以是日期+时间在一格"),
    "tx_time": ("交易时间", "时间", "只有时刻的列；日期时间在一格的选「交易日期」即可"),
    "amount": ("交易金额", "金额", "一列金额：带正负号，或配合「收支方向」列"),
    "amount_out": ("支出金额（借方）", "金额", "收支分两列时的支出列，如 借方发生额"),
    "amount_in": ("收入金额（贷方）", "金额", "收支分两列时的收入列，如 贷方发生额"),
    "direction": ("收支方向", "金额", "借/贷、收/支、进/出、D/C 这类标志列"),
    "balance_after": ("交易后余额", "金额", ""),
    "counterpart": ("对方户名", "对方", ""),
    "counterpart_account": ("对方账号/卡号", "对方", ""),
    "cp_bank": ("对方开户行", "对方", ""),
    "counterpart_phone": ("对方手机号", "对方", ""),
    "counterpart_id_card": ("对方证件号", "对方", ""),
    "remark": ("摘要/用途", "其他", ""),
    "tx_type": ("交易类型", "其他", "转账/消费/取现 这类描述（不是收支方向）"),
    "channel": ("交易渠道", "其他", ""),
    "branch": ("交易网点", "其他", "取现-存现配对要用"),
    "currency": ("币种", "其他", ""),
    "own_account": ("本方账号/卡号", "本方", "查控反馈一个文件里常有多张卡"),
    "own_card": ("本方卡号", "本方", "账号、卡号分两列时的卡号列（如查询卡号）"),
    "own_name": ("本方户名", "本方", ""),
    "own_id": ("本方证件号", "本方", "查控反馈里查询对象的证件号码"),
    "own_bank": ("本方银行", "本方", "如反馈单位"),
    "cash_flag": ("现金标志", "其他", "现金 / 转账；标明现金的按存取现处理"),
    "success": ("交易是否成功", "其他", "失败的交易不导入"),
    "merchant": ("商户名称", "对方", "对方户名为空时用它"),
    "counterpart_card": ("对方卡号", "对方", "对方账号为空时用它"),
    "sub_account": ("子账户", "本方", "同一账号下的定期等子账户分开成单独账户"),
    "deposit_kind": ("储种", "本方", "活期 / 整存整取 / 通知存款……"),
    "term_len": ("存期", "本方", "有存期的是定期"),
    # 网银导出常把收付双方分列（自己有时在付款方、有时在收款方）：按收支方向取另一方当对手
    "payer_name": ("付款人户名", "对方", "收付款人分列时：收入的对方是付款人"),
    "payer_account": ("付款人账号", "对方", "收付款人分列时用"),
    "payee_name": ("收款人户名", "对方", "收付款人分列时：支出的对方是收款人"),
    "payee_account": ("收款人账号", "对方", "收付款人分列时用"),
}

ALIASES: dict[str, list[str]] = {
    "tx_date": ["交易日期", "日期", "记账日期", "记帐日期", "交易日", "业务日期", "入账日期",
                "发生日期", "会计日期", "账务日期", "交易发生日期", "交易时间", "创建时间",
                "付款时间", "交易创建时间", "trade_date", "trans_date", "date", "transaction date",
                "txn date", "posting date", "value date", "txndate", "postdate", "交易日期时间"],
    "tx_time": ["交易时间", "时间", "记账时间", "交易时刻", "发生时间", "trans_time", "time"],
    "amount": ["交易金额", "金额", "发生额", "发生金额", "交易额", "人民币金额", "amount", "txnamt",
               "amt", "transaction amount", "记账金额", "记帐金额", "交易发生额", "本次发生额", "收付金额"],
    "amount_out": ["借方发生额", "借方金额", "借方", "支出金额", "支出", "付款金额", "转出金额",
                   "取款金额", "支取金额", "出账金额", "付出金额", "debit", "debit amount",
                   "withdrawal", "withdrawals", "withdrawal amount"],
    "amount_in": ["贷方发生额", "贷方金额", "贷方", "收入金额", "收入", "收款金额", "转入金额",
                  "存入金额", "存款金额", "入账金额", "credit", "credit amount", "deposit",
                  "deposits", "deposit amount"],
    "direction": ["借贷标志", "借贷标识", "借贷方向", "借贷", "收付标志", "收付方向", "资金方向",
                  "出入账标志", "进出标志", "收支类型", "方向", "借贷方向标志", "收/支", "收/付", "收付", "收支", "交易方向",
                  "记账方向", "收支标志", "debit_credit", "dc_flag", "dr/cr", "d/c"],
    "balance_after": ["账户余额", "余额", "本次余额", "交易后余额", "交易余额", "联机余额", "可用余额",
                      "当前余额", "账面余额", "更新后余额", "合约当前余额", "balance", "closing balance", "running balance"],
    "counterpart": ["交易对手", "对方户名", "对方名称", "对方姓名", "对手户名", "对手名称", "对手姓名",
                    "对方账户名", "对方账户名称", "交易对手名称", "交易对手户名", "交易对方", "对方",
                    "收款方", "收款人", "交易对象", "对方单位", "对方账户户名", "对方客户名称", "payee", "counterparty",
                    "counterpart", "cp_name", "beneficiary"],
    "counterpart_account": ["对方账号", "对方账户", "对手账号", "对方账户号", "对手账卡号",
                            "交易对手账卡号", "交易对手账号", "对方账卡号", "对方帐号",
                            "对方账号卡号", "对方卡号/账号", "对方账号/卡号", "通用对方客户账号", "对方合约外部服务标识", "counterparty account", "counterpart_account", "cp_acct"],
    "counterpart_card": ["对方卡号", "对手卡号", "交易对方卡号", "对方卡号码"],
    "sub_account": ["子账户", "子账号", "子账户号", "子账户序号", "子户号", "子户", "账户序号", "册号", "笔号",
                    "存单号", "存折册号", "子账户编号", "分户号", "子账户号码", "定期序号"],
    "deposit_kind": ["储种", "存款种类", "储蓄种类", "存款类型", "子账户类别", "子账户类型", "储蓄种类名称",
                     "储种名称", "存款品种", "储蓄品种"],
    "term_len": ["存期", "定期存期", "存款期限", "存期代码"],
    "cp_bank": ["对方行名", "对方开户行", "对方银行", "对方开户机构", "对手行名", "对方账户开户行",
                "对方金融机构名称", "对手开户银行", "对方开户行名", "交易对手开户行", "对方账号开户行",
                "对方开户银行", "对方账户开户银行"],
    "counterpart_phone": ["对方手机号", "对手手机", "对方电话", "counterpart_phone"],
    "counterpart_id_card": ["对方身份证号", "对方证件号", "对手身份证", "对手证件号码",
                            "对方证件号码", "counterpart_id_card"],
    "remark": ["摘要", "交易摘要", "摘要说明", "备注", "用途", "附言", "交易附言", "交易备注",
               "摘要描述", "交易用途", "description", "narrative", "memo", "remark",
               "商品", "商品说明", "商品名称", "交易说明", "交易描述", "摘要长内容", "文字摘要", "注释", "对公摘要信息",
               "零售存取款摘要"],
    "tx_type": ["交易类型", "业务类型", "类型", "交易种类", "业务种类", "交易名称"],
    "channel": ["交易渠道", "渠道", "渠道名称", "交易渠道代码", "交易方式", "支付方式", "交易介质", "交易发生地", "channel"],
    "branch": ["交易网点", "交易网点名称", "交易机构", "交易机构名称", "网点", "网点名称", "营业网点",
               "交易行", "交易行名", "交易地点", "受理机构", "交易营业厅", "交易机构号"],
    "currency": ["币种", "币别", "货币", "币种名称", "分录货币代码", "currency"],
    "own_account": ["本方账号", "交易账号", "查询账号", "账号", "客户账号", "存款账户", "合约外部服务标识"],
    "own_card": ["本方卡号", "查询卡号", "交易卡号", "卡号"],
    "own_name": ["交易户名", "本方户名", "查询户名", "客户名称", "户名", "账户名称", "查询对象名称", "查询对象",
                 "持卡人", "持卡人姓名", "客户姓名"],
    "own_id": ["证件号码", "证件号", "查询对象证件号码", "本方证件号码", "客户证件号码", "持卡人证件号码",
               "身份证号", "身份证号码"],
    "own_bank": ["反馈单位", "反馈银行", "查询银行", "本方开户行", "本方银行", "所属银行"],
    "cash_flag": ["现金标志", "现转标志", "现转标识", "转现", "现转", "现金转账标志", "钞汇现转标志"],
    "success": ["交易是否成功", "是否成功", "交易状态", "交易结果", "成功标志", "交易成功标志"],
    "merchant": ["商户名称", "商户名"],
    "payer_name": ["付款人户名", "付款人名称", "付款人姓名", "付款人", "付款方户名", "付款方名称", "付款方",
                   "付款户名", "付款账户名", "付款账户名称", "付款名称", "汇款人", "汇款人户名", "汇款人名称",
                   "转出户名", "转出方户名", "转出方", "转出账户名"],
    "payer_account": ["付款人账号", "付款账号", "付款方账号", "付款人账户", "付款账户", "付款人卡号", "付款卡号",
                      "付款方账户", "汇款人账号", "转出账号", "转出方账号", "转出卡号", "转出账户"],
    "payee_name": ["收款人户名", "收款人名称", "收款人姓名", "收款方户名", "收款方名称", "收款户名",
                   "收款账户名", "收款账户名称", "收款名称", "转入户名", "转入方户名", "转入方", "转入账户名"],
    "payee_account": ["收款人账号", "收款账号", "收款方账号", "收款人账户", "收款账户", "收款人卡号", "收款卡号",
                      "收款方账户", "转入账号", "转入方账号", "转入卡号", "转入账户"],
}


def _norm(s: Any) -> str:
    """表头归一：全角转半角、去空白、去单位括号、英文小写。"""
    return _norm_text(str(s or ""))


@lru_cache(maxsize=100_000)
def _norm_text(s: str) -> str:
    t = unicodedata.normalize("NFKC", s).strip()
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"[\(\[（【](?:(?:金额)?单位[:：]?)?(元|人民币|人民币元|rmb|cny|万元|分)[\)\]）】]$", "", t, flags=re.I)
    return t.lower()


_ALIAS_INDEX: dict[str, list[str]] = {}
for _k, _vs in ALIASES.items():
    for _v in _vs:
        _ALIAS_INDEX.setdefault(_norm(_v), []).append(_k)


def _lookup(h: Any) -> list[str]:
    """列名 → 可能的标准字段。先精确匹配；对不上再试常见写法差异：
    交易对方 / 交易对手 / 对手 → 对方，帐 → 账，开头多个"交易"（交易对方名称 → 对方名称）。"""
    n = _norm(h)
    if n in _ALIAS_INDEX:
        return _ALIAS_INDEX[n]
    variants = [n.replace("交易对方", "对方"), n.replace("交易对手", "对方"), n.replace("对手", "对方"),
                n.replace("帐", "账")]
    if n.startswith("交易") and len(n) > 4:
        variants.append(n[2:])
    for v in variants:
        v2 = v.replace("帐", "账")
        for x in (v, v2):
            if x != n and x in _ALIAS_INDEX:
                return _ALIAS_INDEX[x]
    return []


# ── 读文件 ────────────────────────────────────────────────────────────
def _decode(b: bytes) -> tuple[str, str]:
    """严格解码：解不开就换下一个，不能用 replace 把乱码当成功。"""
    if b.startswith(b"\xff\xfe") or b.startswith(b"\xfe\xff"):
        return b.decode("utf-16"), "UTF-16"
    if len(b) > 64 and b[1::2].count(0) > len(b) // 4:     # 无 BOM 的 UTF-16LE
        try:
            return b.decode("utf-16-le"), "UTF-16"
        except UnicodeDecodeError:
            pass
    for enc, label in (("utf-8-sig", "UTF-8"), ("gb18030", "GBK")):
        try:
            return b.decode(enc), label
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="replace"), "未知（按 UTF-8 容错读取，可能有乱码）"


def _sniff_delim(text: str) -> str:
    lines = [l for l in text.splitlines()[:60] if l.strip()]
    best, best_score = ",", -1
    for d in (",", "\t", "|", ";"):
        counts = [l.count(d) for l in lines]
        counts = [c for c in counts if c > 0]
        if not counts:
            continue
        # 出现的行多、且列数稳定
        common = max(set(counts), key=counts.count)
        score = counts.count(common) * (common >= 2) + len(counts)
        if score > best_score:
            best, best_score = d, score
    return best


def _text_to_df(text: str, delim: str) -> pd.DataFrame:
    # 空行也保留（后面统一删），否则报给人看的行号和文件里对不上
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    if not any(any(c.strip() for c in r) for r in rows):
        return pd.DataFrame()
    w = max(len(r) for r in rows)
    return pd.DataFrame([[c.strip() for c in r] + [""] * (w - len(r)) for r in rows], dtype=str)


def _read_xlsx(file_bytes: bytes) -> dict:
    """xlsx:优先用 calamine 读(比 openpyxl 快 5~10 倍,几万行的对公流水差别很大),
    没装或读不了再用 openpyxl;两者读出的文字一样。"""
    try:
        import python_calamine  # noqa: F401
        return pd.read_excel(io.BytesIO(file_bytes), sheet_name=None, header=None, dtype=str, engine="calamine")
    except Exception:  # noqa: BLE001 —— 没装 / 个别文件读不了:退回 openpyxl
        return pd.read_excel(io.BytesIO(file_bytes), sheet_name=None, header=None, dtype=str)


# 同一份文件常被连着读几遍(识别、整理、透视……):记住最近几份的读取结果
_SHEETS_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_SHEETS_CACHE_MAX = 4
_SHEETS_LOCK = Lock()


def read_sheets(file_bytes: bytes, filename: str = "") -> tuple[list[tuple[str, pd.DataFrame]], dict]:
    """按文件内容（不按扩展名）判断格式，返回 [(工作表名, 原始表)] 和读取信息。"""
    import hashlib
    key = (hashlib.sha1(file_bytes).hexdigest(), len(file_bytes), filename)
    hit = _SHEETS_CACHE.get(key)
    if hit is None:
        hit = _read_sheets_uncached(file_bytes, filename)
        if len(file_bytes) <= 30_000_000:                  # 特别大的不留，几十万行的表很占内存
            with _SHEETS_LOCK:
                _SHEETS_CACHE[key] = hit
                while len(_SHEETS_CACHE) > _SHEETS_CACHE_MAX:
                    _SHEETS_CACHE.popitem(last=False)
    sheets, meta = hit
    return [(n, df.copy()) for n, df in sheets], dict(meta)


def _read_sheets_uncached(file_bytes: bytes, filename: str = "") -> tuple[list[tuple[str, pd.DataFrame]], dict]:
    head = file_bytes[:2048]
    meta: dict = {}
    if head.startswith(b"PK\x03\x04"):
        meta["format"] = "Excel（xlsx）"
        book = _read_xlsx(file_bytes)
    elif head.startswith(b"\xd0\xcf\x11\xe0"):
        meta["format"] = "Excel（xls 老格式）"
        try:
            book = pd.read_excel(io.BytesIO(file_bytes), sheet_name=None, header=None,
                                 dtype=str, engine="xlrd")
        except ImportError:
            raise ValueError("读取 .xls 需要 xlrd 组件，请更新到最新安装包")
    else:
        text, enc = _decode(file_bytes)
        meta["encoding"] = enc
        low = text[:4096].lower()
        if "<table" in low or "<html" in low:
            meta["format"] = "网页表格（扩展名可能是 .xls）"
            tables = pd.read_html(io.StringIO(text), header=None)
            book = {}
            for i, t in enumerate(tables):
                if not isinstance(t.columns, pd.RangeIndex):   # <thead> 里的表头被当成了列名
                    cols = [" ".join(map(str, c)) if isinstance(c, tuple) else str(c) for c in t.columns]
                    t = pd.concat([pd.DataFrame([cols]), pd.DataFrame(t.values)], ignore_index=True)
                book[f"表{i + 1}"] = t.astype(str)
        else:
            d = _sniff_delim(text)
            meta["format"] = "文本表格"
            meta["delimiter"] = {",": "逗号", "\t": "制表符", "|": "竖线", ";": "分号"}[d]
            book = {"文本": _text_to_df(text, d)}
    kind = derived_book([str(n) for n in book])
    if kind:
        raise ValueError(f"这是文件分类工具生成的「{kind}」，不是银行流水，没有读取；请导入流水文件本身，或用「从归档库导入」选案件数据包")
    sheets = []
    for name, df in book.items():
        df = df.fillna("").astype(str)
        df = df.map(lambda v: "" if v.strip().lower() in ("nan", "none", "nat") else v.strip())
        # 删空行空列，但保留原始行号（index = 文件里的第几行 - 1），跳过原因要能对回原文件
        df = df.loc[(df != "").any(axis=1), (df != "").any(axis=0)]
        df.columns = range(df.shape[1])
        sheets.append((str(name), df))
    sheets, gen = drop_generated(sheets)
    stat = {n: k for n, d in sheets if (k := _copied_stat(d))}
    if stat and len(stat) == len(sheets):
        raise ValueError(f"这是整理流水时生成的「{'、'.join(dict.fromkeys(stat.values()))}」，内容在原来的流水文件里都有，没有读取，免得重复；请导入流水文件本身")
    if stat:
        sheets, gen = [(n, d) for n, d in sheets if n not in stat], gen + list(stat)
    if gen:
        meta["sheets_generated"] = gen
    return sheets, meta


# ── 流水整理时生成的工作表 ────────────────────────────────────────────
# 文件分类工具和本软件的「流水整理」都在流水文件里加这几张表，内容是同一份流水的另一种摆法：
# 再读一遍就重复了，而且「透视数据」的金额不带正负号，当原始流水读会把支出当成收入。
_GEN_SHEET = re.compile(r"^(整理后流水|对手透视|透视数据|透视表)(?:\d+|-.*)?$")
# 分类工具生成的统计工作簿：工作表名同时有这几张的就是
_DERIVED_BOOKS = {"账户汇总表": {"账户汇总", "文件情况"}, "人员信息表": {"按人汇总", "逐条明细", "号码反查"},
                  "人员往来表": {"按账户", "逐笔明细", "依据流水"}, "流水总表": {"流水总表", "包含的账户"},
                  "共同对手表": {"共同对手", "每人往来"}, "补充调取线索": {"可能没调取的账户", "余额接不上"},
                  "反馈核对表": {"反馈核对表"}, "资产信息表": {"资产信息表"}}


def is_generated_sheet(name: str) -> bool:
    return bool(_GEN_SHEET.match(name or ""))


def derived_book(names: list[str]) -> str:
    """分类工具生成的统计表（账户汇总 / 人员信息 / 人员往来）→ 名称；不是返回空。"""
    have = set(names)
    return next((k for k, need in _DERIVED_BOOKS.items() if need <= have), "")


def _copied_stat(df: pd.DataFrame) -> str:
    """生成的统计表被单独另存、改了工作表名：按内容认（透视表的「(全部)」筛选格、流水总表特有的列）→ 名称；不是返回空。"""
    head = df.head(8)
    if (head == "(全部)").sum().sum() >= 2:
        return "透视表"
    for row in head.values.tolist():
        if any("只是帮着先看哪几笔" in x or x.startswith("收入、支出不含理财证券定期") for x in row):
            return "透视表-概览"
        if {"人员", "本方账户", "收付", "提示", "来源文件", "行号"} <= set(row):
            return "流水总表"
    return ""


def _is_flow_sheet(df: pd.DataFrame) -> bool:
    hr, _ = find_header(df)
    if hr < 0:
        return False
    df, hr = merge_two_row_header(df, hr)
    f = set(auto_mapping([str(c) for c in df.iloc[hr].tolist()]).values())
    return "tx_date" in f and bool({"amount", "amount_in", "amount_out"} & f)


def drop_generated(sheets: list[tuple[str, pd.DataFrame]]) -> tuple[list[tuple[str, pd.DataFrame]], list[str]]:
    """去掉流水整理时生成的工作表 → (留下的, 去掉的表名)。

    原始流水还在：生成的全去掉。原始流水已被删掉、只剩生成的：用「整理后流水」，再没有才用「透视数据」。
    """
    gen = [(n, d) for n, d in sheets if is_generated_sheet(n)]
    if not gen:
        return sheets, []
    # 本软件「流水清洗」导出的表里，剔除的流水不是原始流水
    real = [(n, d) for n, d in sheets if not is_generated_sheet(n) and n != "剔除的流水"]
    keep: list = []
    if not any(_is_flow_sheet(d) for _, d in real):
        for kind in ("整理后流水", "透视数据"):
            keep = [(n, d) for n, d in gen if n.startswith(kind) and not d.empty]
            if keep:
                break
        if keep and keep[0][0].startswith("透视数据"):
            keep = [(n, _pivot_data(d)) for n, d in keep]
    kept = {n for n, _ in real} | {n for n, _ in keep}
    return real + keep, [n for n, _ in sheets if n not in kept]


def _pivot_data(df: pd.DataFrame) -> pd.DataFrame:
    """「透视数据」：「对手」是拼出来的显示名，去掉；写着没有户名的占位文字清空。"""
    if df.empty:
        return df
    cols = [c for c in df.columns if str(df[c].iloc[0]) != "对手"]
    out = df[cols].replace({"（无对方户名）": "", "(未写账号)": ""})
    out.columns = range(out.shape[1])
    return out


# ── 找表头 / 认列 ─────────────────────────────────────────────────────
def _header_score(cells: list[str]) -> int:
    hits = {k for c in cells if c for k in _lookup(c)}
    return len(hits)


# 两行表头的下一行:单位网银、对公账户明细常见「发生额」下分「借方 / 贷方」,「对方信息」下分「户名 / 账号」
_SUB_HEAD = {"借方", "贷方", "借", "贷", "收入", "支出", "户名", "账号", "帐号", "名称", "开户行", "行名",
             "开户银行", "账户", "卡号", "金额", "日期", "时间", "收", "付"}
_PARTY = re.compile(r"(对方|对手|交易对方|收款人|收款方|付款人|付款方)")
_DATE_LIKE = re.compile(r"\d{4}[-/.年]\d{1,2}|^\d{8}$|^\d{6,}$")


def _is_sub_header(cells: list[str]) -> bool:
    vals = [str(c).strip() for c in cells if str(c).strip()]
    if len(vals) < 2 or any(_DATE_LIKE.search(v) or re.fullmatch(r"-?[\d,]+(\.\d+)?", v) for v in vals):
        return False
    known = sum(1 for v in vals if _norm(v) in _SUB_HEAD or _lookup(v))
    return known >= max(2, (len(vals) + 1) // 2)


def merge_two_row_header(df: pd.DataFrame, hr: int) -> tuple[pd.DataFrame, int]:
    """表头占两行(上一行是大类、合并单元格,下一行是 借方 / 贷方、户名 / 账号 这类小项)时,
    合成一行:「发生额」+「借方」→「借方」,「对方信息」+「户名」→「对方户名」。返回 (新表, 表头行)。
    不是两行表头时原样返回。"""
    if hr < 0 or hr + 1 >= len(df):
        return df, hr
    top = [str(c).strip() for c in df.iloc[hr].tolist()]
    sub = [str(c).strip() for c in df.iloc[hr + 1].tolist()]
    if not _is_sub_header(sub):
        return df, hr
    merged, parent = [], ""
    for t, b in zip(top, sub):
        if t:
            parent = t
        elif not b:
            parent = ""
        p = t or parent
        if not b:
            merged.append(t)
            continue
        m = _PARTY.search(p or "")
        if m and not _PARTY.search(b):
            word = "对方" if m.group(1) in ("对方", "对手", "交易对方") else m.group(1)
            merged.append(word + b)
        elif p and not _lookup(b) and _lookup(p + b):
            merged.append(p + b)
        else:
            merged.append(b)
    out = df.drop(index=df.index[hr + 1]).copy()
    out.iloc[hr] = merged
    return out, hr


def find_header(df: pd.DataFrame, max_scan: int = 40) -> tuple[int, int]:
    """返回 (表头行号, 命中的标准字段数)。说明行通常只有 1~2 格有字，真表头命中多个别名。"""
    best, best_hits = -1, 0
    for i in range(min(max_scan, len(df))):
        cells = [c for c in df.iloc[i].tolist()]
        if sum(1 for c in cells if c) < 3:
            continue
        h = _header_score(cells)
        if h >= 2 and h > best_hits:
            best, best_hits = i, h
    return best, best_hits


def auto_mapping(headers: list[str], filled: Optional[dict] = None) -> dict[str, str]:
    """原始列名 → 标准字段。每个标准字段只给一列；歧义的"交易时间"按有没有日期列来定。

    filled：{列名: 有内容的行数}。同一字段有几列都能对上时，选内容多的那列；
    全空的列不抢字段（查控反馈常有"商户名称""本方卡号"这类整列空着的）。
    """
    cands: dict[str, list[str]] = {}
    for h in headers:
        for k in _lookup(h):
            cands.setdefault(k, []).append(h)
    if filled:
        for k, hs in cands.items():
            hs.sort(key=lambda h: -(filled.get(h) or 0))       # 稳定排序：同样多时保持原来的先后
            if any(filled.get(h) for h in hs):
                cands[k] = [h for h in hs if filled.get(h)]
    m: dict[str, str] = {}
    used: set[str] = set()
    # 先定日期：有专门的日期列就用它，"交易时间"让给时刻
    date_cols = [h for h in cands.get("tx_date", []) if _norm(h) != "交易时间"]
    if date_cols:
        m[date_cols[0]] = "tx_date"
        used.add(date_cols[0])
    elif cands.get("tx_date"):
        m[cands["tx_date"][0]] = "tx_date"
        used.add(cands["tx_date"][0])
    # 别名表里排在前面的优先：同一列只认一个字段
    order = ["amount_out", "amount_in", "amount", "direction", "balance_after",
             "counterpart_account", "counterpart_card", "counterpart", "merchant", "cp_bank",
             "counterpart_phone", "counterpart_id_card", "tx_time", "remark", "tx_type", "channel",
             "branch", "currency", "own_account", "own_card", "own_name", "own_id", "own_bank",
             "cash_flag", "success", "sub_account", "deposit_kind", "term_len",
             "payer_name", "payer_account", "payee_name", "payee_account"]
    for k in order:
        for h in cands.get(k, []):
            if h in used:
                continue
            m[h] = k
            used.add(h)
            break
    # 收付款人分列：有付款人列时，"收款人 / 收款方"是收款一方，不是对手
    have = set(m.values())
    if {"payer_name", "payer_account"} & have:
        for h, f in list(m.items()):
            if f == "counterpart" and _norm(h) in ("收款人", "收款方") and "payee_name" not in have:
                m[h] = "payee_name"
                have = set(m.values())
    # 只有一列"收入"/"支出"、没有另一半时，它不是分列，别乱认
    if ("amount_in" in have) != ("amount_out" in have) and "amount" not in have:
        pass   # 只有收入或只有支出的单边表（比如收入明细），照样按单边处理
    return m


def header_signature(headers: list[str]) -> str:
    return hashlib.sha1("|".join(_norm(h) for h in headers if h).encode("utf-8")).hexdigest()[:16]


# ── 逐格解析 ──────────────────────────────────────────────────────────
# "0/1" 各家银行含义相反，不认；要用的话手动选方向列后在预览里核对余额体检
_OUT_EXACT = {"借", "支", "出", "付", "支出", "转出", "取", "d", "dr", "debit", "-", "减", "付款",
              "出账", "借方", "取款"}
_IN_EXACT = {"贷", "收", "入", "进", "存", "收入", "转入", "c", "cr", "credit", "+", "增", "收款",
             "入账", "贷方", "存款"}


def parse_direction(v: str) -> Optional[int]:
    """-1 支出 / +1 收入 / 0 明确不计收支 / None 认不出。"0/1"只在单独出现时认。"""
    t = _norm(v)
    if not t:
        return None
    if "不计收支" in t or t in ("其他", "中性", "/"):     # 微信账单里中性交易的收/支写 "/"
        return 0
    if t in _OUT_EXACT:
        return -1
    if t in _IN_EXACT:
        return 1
    if any(k in t for k in ("支出", "转出", "付款", "借方", "取款", "出账", "debit")) or t.startswith("借"):
        return -1
    if any(k in t for k in ("收入", "转入", "收款", "贷方", "存款", "入账", "credit")) or t.startswith("贷"):
        return 1
    return None


def parse_amount(v: str) -> Optional[Decimal]:
    """'¥1,000.00' '(1,000.00)' '1000.00-' '－1000' '1.2E+05' → Decimal；空或认不出 → None。"""
    t = unicodedata.normalize("NFKC", str(v or "")).strip()
    if not t:
        return None
    neg = False
    t = t.replace(",", "").replace("¥", "").replace("元", "").replace(" ", "")
    t = re.sub(r"^(rmb|cny)", "", t, flags=re.I)
    m = re.fullmatch(r"\((.+)\)", t)
    if m:
        t, neg = m.group(1), True
    if t.endswith("-") and len(t) > 1:
        t, neg = t[:-1], not neg
    if t.upper().endswith(("DR", "CR")):
        neg = neg or t.upper().endswith("DR")
        t = t[:-2]
    t = t.lstrip("+")
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return -d if neg else d


_DT_PATTERNS = [
    (re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T]+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:\.\d+)?)?$"), "ymdhms"),
    (re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})日?(?:(\d{1,2})[:时](\d{1,2})(?:[:分](\d{1,2})秒?)?)?$"), "ymdhms"),
    (re.compile(r"^(\d{4})(\d{2})(\d{2})(?:[ T]?(\d{2})(\d{2})(\d{2})?)?$"), "ymdhms"),
    (re.compile(r"^(\d{4})(\d{2})(\d{2})[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?$"), "ymdhms"),
]
_TIME_PATTERNS = [
    re.compile(r"^(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:\.\d+)?$"),
    re.compile(r"^(\d{1,2})\.(\d{2})\.(\d{2})(?:\.\d+)?$"),            # 工行 15.39.12
    re.compile(r"^(\d{1,2})时(\d{1,2})分(?:(\d{1,2})秒)?$"),
    re.compile(r"^(\d{2})(\d{2})(\d{2})$"),
]


def parse_datetime(v: str) -> tuple[Optional[str], Optional[str]]:
    """一格 → (YYYY-MM-DD, HH:MM:SS)，各自可能为 None。"""
    t = unicodedata.normalize("NFKC", str(v or "")).strip()
    if not t:
        return None, None
    for pat, _ in _DT_PATTERNS:
        m = pat.match(t)
        if not m:
            continue
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not (1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
            continue
        try:
            _date(y, mo, d)                   # 2 月 30 日、6 月 31 日这种不存在的日期不认
        except ValueError:
            continue
        date = f"{y:04d}-{mo:02d}-{d:02d}"
        tm = None
        if m.lastindex and m.lastindex >= 5 and m.group(4) is not None:
            h, mi = int(m.group(4)), int(m.group(5))
            s = int(m.group(6)) if m.lastindex >= 6 and m.group(6) else 0
            if h < 24 and mi < 60 and s < 60:
                tm = f"{h:02d}:{mi:02d}:{s:02d}"
        if tm == "00:00:00" and re.search(r"\s00:00(:00)?$", t):
            tm = None          # Excel 把纯日期读成 "2023-01-05 00:00:00"，不是真的零点
        return date, tm
    # 时间写坏了（「2023010519:54:」缺秒、15 位数字多一位），日期是好的：留住日期，时刻认得出才写
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(?:\s*(\d{1,2}):(\d{1,2}):?|\d{7})", t)
    if m:
        d8, _ = parse_datetime(t[:8])
        if d8:
            return d8, parse_time(f"{m[4]}:{m[5]}") if m[4] else None
    # Excel 序列号（单元格设成了数字格式）
    if re.fullmatch(r"\d{5}(\.\d+)?", t):
        f = float(t)
        if 20000 < f < 80000:
            ts = pd.Timestamp("1899-12-30") + pd.Timedelta(days=f)
            return ts.strftime("%Y-%m-%d"), (ts.strftime("%H:%M:%S") if f % 1 else None)
    return None, parse_time(t)


def parse_time(v: str) -> Optional[str]:
    t = unicodedata.normalize("NFKC", str(v or "")).strip()
    for pat in _TIME_PATTERNS:
        m = pat.match(t)
        if m:
            h, mi = int(m.group(1)), int(m.group(2))
            s = int(m.group(3)) if m.group(3) else 0
            if h < 24 and mi < 60 and s < 60:
                return f"{h:02d}:{mi:02d}:{s:02d}"
    return None


def _norm_acct(s: str) -> str:
    """见 acct_norm：去掉"_156"这类人民币后缀，只留字母数字和打码星号。"""
    return _acct_norm.norm_acct(s)


# ── 财付通（微信支付）调取的流水 ────────────────────────────────────────
# 和银行流水差别很大：金额、余额的单位是分，多数文件的表头不写；对手写在「对手侧账户名称 / 对手方ID」；
# 用银行卡直接付的（快捷支付）不经过零钱，余额不变。
_TENPAY_NEED = ("用户侧账号名称", "借贷类型", "交易金额", "对手侧账户名称")
_TENPAY_MAP = {"交易时间": "tx_date", "交易金额": "amount", "账户余额": "balance_after", "借贷类型": "direction",
               "交易用途类型": "tx_type", "交易业务类型": "channel", "用户ID": "own_account", "用户侧账号名称": "own_name",
               "对手侧账户名称": "counterpart", "对手方ID": "counterpart_account", "对手侧银行名称": "cp_bank", "备注1": "remark"}
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def is_tenpay(headers: Iterable[Any]) -> bool:
    hs = {_norm(h) for h in headers}
    return all(_norm(x) in hs for x in _TENPAY_NEED)


def _tenpay_map(headers: list[str]) -> dict[str, str]:
    want = {_norm(k): f for k, f in _TENPAY_MAP.items()}
    out: dict[str, str] = {}
    for h in headers:
        f = want.pop(_norm(h), None)            # 「第三方账户名称」「网联/银联」会出现两次，只认第一次
        if f:
            out[h] = f
    return out


def _tenpay_row(rec: dict) -> None:
    """把财付通一行里的对手、渠道、备注整理成和银行流水一样的意思。原值都在原始数据里。"""
    raw = {_norm(k): _INVISIBLE.sub("", str(v)).strip() for k, v in rec["raw"].items()}
    kind, use = raw.get("交易业务类型", ""), raw.get("交易用途类型", "")
    card = _norm_acct(raw.get("用户银行卡号", ""))
    name, cid = raw.get("对手侧账户名称", ""), raw.get(_norm("对手方ID"), "")
    m = re.fullmatch(r"(\d{12,21})([\u4e00-\u9fa5·]{2,})", name)      # 银行卡转入：卡号和户名连在一起写
    if m:
        cid, name = m.group(1), m.group(2)
    elif use == "提现" and rec["amount"] < 0 and raw.get("对手方银行卡号"):
        cid = raw["对手方银行卡号"]
    elif re.search(r"[\u4e00-\u9fa5]", cid):                         # 商户：「名称(商户号)」，不是账户
        cid = ""
    by_card = bool(card) or (rec["amount"] < 0 and kind == "快捷支付")
    rec["counterpart"], rec["counterpart_account"] = name, cid
    rec["channel"] = (f"银行卡({card[-4:]})" if card else "银行卡") if by_card else "零钱"
    rec["remark"] = "；".join(dict.fromkeys(x for x in (raw.get("备注1", ""), raw.get("备注2", "")) if x)) or use
    if by_card:
        rec["balance_after"] = None                                  # 钱没经过零钱，这一行的余额不能拿来核对


# ── 主流程 ────────────────────────────────────────────────────────────
@dataclass
class ParseResult:
    records: list[dict] = field(default_factory=list)
    skipped: dict = field(default_factory=dict)          # 原因 → [行号]
    left: list = field(default_factory=list)             # 没导入的行，原样留着：{reason, row_no, own, raw}（重复的表头行不留）
    warnings: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)


SKIP_REASONS = {
    "no_date": "日期认不出",
    "no_amount": "金额为空或认不出",
    "zero": "金额为 0",
    "neutral": "标注为不计收支（如支付宝内部划转）",
    "summary": "合计 / 小计行",
    "repeat_header": "重复的表头行（分页导出）",
    "same_account": "同一账户换了一种写法，这笔已经有了",
    "failed": "交易未成功（交易是否成功 / 交易状态 写明失败）",
}
_FAIL_WORDS = {"否", "失败", "不成功", "未成功", "交易失败", "n", "no", "false", "fail", "failed"}
_BLANK_CELL = {"空", "?", "？", "-", "--", "—", "/", "null", "none", "无", "nan"}       # 导出时表示"没有"的占位
_GENERIC_REMARK = {"正常", "无", "-", "--", "/", "成功", "交易成功", "null", "none"}


def _is_cash_flag(v: str) -> bool:
    """现金标志："现金交易""现金""现" → 是；"其他""转账""转" → 否。"""
    t = _norm(v)
    return ("现" in t and not re.search(r"转|非|汇", t)) or t in ("cash", "c")


def _float_born(s: str) -> bool:
    """这串数字像是 Excel 当成数字存过、精度已经丢了：17 位以上，且恰好是双精度能精确表示的整数
    （15 位以后的数字被补成了 0 或一串凑出来的数）。真号码碰巧满足的概率极低（18 位约 1/128）。"""
    d = re.sub(r"\D", "", s or "")
    if len(d) < 17 or d != s.strip() or d[0] == "0":     # 前导 0 的号码 Excel 存成数字会丢掉 0，不会是这样
        return False
    n = int(d)
    x = float(n)
    # Excel 只存 15 位有效数字：丢过精度的号码，正好等于某个 15 位有效数字换成双精度后的值
    return x == n and int(float(f"{x:.15g}")) == n


def _id_ok(v: str) -> bool:
    """18 位身份证号校验码对不对。与 services/idcard.checksum_ok 逐字等价（tests/test_idcard.py 交叉检查）；
    本文件要整份同步给「文件自动分类工具」，所以不 import，自带这一小段。"""
    t = re.sub(r"\s", "", v or "").upper()
    if not re.fullmatch(r"\d{17}[\dX]", t):
        return False
    w = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    return "10X98765432"[sum(int(c) * k for c, k in zip(t[:17], w)) % 11] == t[17]


def _merge_lost_precision(res: "ParseResult", own: dict) -> None:
    """本方账号被 Excel 存成数字、丢了精度的那几行（如 906020006669568000），并回真正的账号：
    同一行的卡号能对上某个账户的卡号，或前 15 位只和一个账户相同。对不上的保持原样并提示。"""
    if len(own) < 2:
        return
    majors = {k: o for k, o in own.items() if not _float_born(k)}
    moved: dict[str, str] = {}
    for k, o in list(own.items()):
        if k in majors:
            continue
        target = None
        cards = set(o["_cards"])
        by_card = [m for m, mo in majors.items() if cards & set(mo["_cards"])]
        if len(by_card) == 1:
            target = by_card[0]
        else:
            by_prefix = [m for m in majors if m[:15] == k[:15]]
            if len(by_prefix) == 1:
                target = by_prefix[0]
        if target:
            moved[k] = target
            t = majors[target]
            t["rows"] += o["rows"]
            for key in ("_cards", "_ids", "_banks"):
                for v, n in o[key].items():
                    if not _float_born(v):
                        t[key][v] = t[key].get(v, 0) + n
            del own[k]
    if moved:
        for r in res.records:
            if r["own_account"] in moved:
                r["own_account"] = moved[r["own_account"]]
        res.warnings.append("；".join(f"本方账号 {k} 像是被 Excel 存成数字后丢了精度，已按卡号 / 前 15 位并入 {v}"
                                     for k, v in moved.items()))
    left = [k for k in own if _float_born(k)]
    if left:
        res.warnings.append(f"本方账号 {'、'.join(left)} 像是被 Excel 存成数字后丢了精度，且对不上其他账号，"
                            "按原样单独列出；请核对原始文件")


_CASH_WORDS = ("现存", "现支", "现取", "现开", "现金", "存现", "取现", "ATM取", "ATM存", "柜面取", "柜面存")


def _cash_codes(res: "ParseResult") -> None:
    """现金标志写成代码（农行 0 / 1 之类）时，哪个代码是现金因行而异：看摘要里明说"现存 / 现支"的行用的是哪个代码。

    某个代码的行里一半以上明写着现金、其他代码几乎没有，就认定它是现金；认不出就不用这一列。
    """
    from collections import Counter
    codes, hits = Counter(), Counter()
    for r in res.records:
        c = _norm(r.get("_cf") or "")
        if c and re.fullmatch(r"[0-9a-z]{1,3}", c):
            codes[c] += 1
            if any(w in f"{r['tx_type']}{r['remark']}" for w in _CASH_WORDS):
                hits[c] += 1
    cash = None
    if len(codes) >= 2:
        share = {c: hits[c] / n for c, n in codes.items()}
        top = max(share, key=share.get)
        if share[top] >= 0.5 and all(v < 0.2 for c, v in share.items() if c != top):
            cash = top
    for r in res.records:
        c = _norm(r.pop("_cf", "") or "")
        if cash and c == cash:
            if "现金" not in r["channel"]:
                r["channel"] = f"{r['channel']} 现金".strip()[:64]
            if len(_norm_acct(r["counterpart_account"])) < 6:
                r["counterpart_account"] = ""
    if cash:
        res.meta["cash_flag_code"] = cash
        res.warnings.append(f"现金标志是代码：按摘要里写明现存 / 现支的行推断「{cash}」= 现金，"
                            f"共 {codes[cash]} 笔按存取现处理")
    elif codes:
        res.meta["cash_flag_code"] = None


def _own_from_opening(res: "ParseResult") -> None:
    """流水里没有户名 / 证件号（农行等把开户信息放在另一张表）：按账号或卡号从开户信息表补上。"""
    recs = res.meta.get("opening_records") or []
    if not recs:
        return
    for o in res.meta.get("own_accounts", []):
        rec = match_opening(recs, [o["account"], o.get("card", "")])
        if not rec:
            continue
        if not o.get("name") and rec.get("open_name"):
            o["name"] = rec["open_name"]
        if not o.get("id") and _id_ok(rec.get("open_id", "")):
            o["id"] = rec["open_id"]
        if rec.get("bank_name"):          # 开户信息表是银行自己的账户资料，以它为准
            o["bank"] = _canonical_bank(rec["bank_name"]) or rec["bank_name"]
        card = rec.get("card_no", "")
        if not o.get("card") and card and _norm_acct(card) != _norm_acct(o["account"]):
            o["card"] = card


def _canonical_bank(text: str) -> Optional[str]:
    from .bankname import canonical_bank
    return canonical_bank(text)


def _order_same_day(res: "ParseResult") -> None:
    """只有日期没有时刻时，同一天几笔的先后在文件里常是乱的：按余额把它们串起来排好。

    同一账户、同一日期（且同一时刻）的一组，能用"上一笔余额 + 本笔金额 = 本笔余额"一笔不漏串成一条链，
    才按链重排；串不起来就保持原样。文件整体倒序的，组内也排成倒序。
    """
    recs = res.records
    by_acct: dict[str, list[int]] = {}
    for i, r in enumerate(recs):
        by_acct.setdefault(r.get("own_account") or "", []).append(i)
    days = 0
    for idxs in by_acct.values():
        dates = [recs[i]["tx_date"] for i in idxs]
        desc = sum(a > b for a, b in zip(dates, dates[1:])) > sum(a < b for a, b in zip(dates, dates[1:]))
        runs, cur = [], [idxs[0]] if idxs else []
        for i in idxs[1:]:
            p, q = recs[cur[-1]], recs[i]
            if (q["tx_date"], q["tx_time"]) == (p["tx_date"], p["tx_time"]):
                cur.append(i)
            else:
                runs.append(cur)
                cur = [i]
        if cur:
            runs.append(cur)
        prev_bal = None
        for run in (runs[::-1] if desc else runs):
            group = [recs[i] for i in run]
            if len(group) >= 2 and all(r["balance_after"] is not None for r in group):
                chain = _balance_chain(group, prev_bal)
                if chain is not None:
                    if desc:
                        chain = chain[::-1]
                    if [id(r) for r in chain] != [id(r) for r in group]:
                        for i, r in zip(run, chain):
                            recs[i] = r
                        days += 1
            last = [recs[i] for i in run]
            prev_bal = (last[0] if desc else last[-1])["balance_after"]
    if days:
        res.meta["reordered_days"] = days
        res.warnings.append(f"有 {days} 天的流水只有日期、同一天内先后是乱的，已按余额前后衔接重新排好顺序")


def _balance_chain(group: list[dict], prev_bal) -> Optional[list[dict]]:
    """把一组流水排成"余额 = 上一笔余额 + 金额"的链（时间正序）。排不出返回 None。"""
    n = len(group)
    if n > 200:
        return None
    before = [r["balance_after"] - r["amount"] for r in group]
    after = [r["balance_after"] for r in group]
    # 起点优先级：接得上前一天的余额 > 余额不是本组任何一笔的结果 > 账户第一天从 0 开始（开户存入）> 其余
    starts = [i for i in range(n) if prev_bal is not None and before[i] == prev_bal]
    starts += [i for i in range(n) if i not in starts and before[i] not in after]
    starts += [i for i in range(n) if i not in starts and prev_bal is None and before[i] == 0]
    starts += [i for i in range(n) if i not in starts]
    budget = [5000]

    def dfs(path: list[int], used: set) -> Optional[list[int]]:
        if len(path) == n:
            return path
        budget[0] -= 1
        if budget[0] < 0:
            return None
        last = after[path[-1]]
        for j in range(n):
            if j not in used and before[j] == last:
                got = dfs(path + [j], used | {j})
                if got:
                    return got
        return None

    for s0 in starts:
        got = dfs([s0], {s0})
        if got:
            return [group[i] for i in got]
        if budget[0] < 0:
            break
    return None


_TERM_WORDS = ("定期", "整存整取", "零存整取", "存本取息", "定活两便", "通知", "存单", "教育储蓄", "整整", "零整")


def _is_term_row(r: dict) -> bool:
    k = r.get("_dkind") or ""
    t = _norm(r.get("_tlen") or "")
    return any(w in k for w in _TERM_WORDS) or (bool(t) and t not in ("0", "00", "000", "活期"))


def _split_sub_accounts(res: "ParseResult", own: dict) -> None:
    """同一账号下有几个子账户（活期 + 一笔笔定期，常见于册号 / 子账户序号列）：各自余额独立，
    混在一个账户里余额对不上、转定期和定期开户还会重复计数。拆成"账号-子账户"单独的账户，标明储种。
    只有一个子账户但写着定期 / 有存期的，整个账户标成定期。"""
    rows_of: dict[str, list[dict]] = {}
    for r in res.records:
        rows_of.setdefault(r["own_account"], []).append(r)
    split = 0
    for oa, rs in rows_of.items():
        subs: dict[str, list[dict]] = {}
        for r in rs:
            subs.setdefault(r.get("_sub") or "", []).append(r)
        if len(subs) < 2:
            if oa in own and rs and sum(_is_term_row(r) for r in rs) > len(rs) / 2:
                own[oa]["kind"] = next((r["_dkind"] for r in rs if r.get("_dkind")), "") or "定期"
            continue
        # 活期那个子账户留在原账号上：不是定期的里面笔数最多的；全是定期就留笔数最多的
        def score(item):
            k, v = item
            return (sum(not _is_term_row(r) for r in v) > len(v) / 2, len(v))
        main = max(subs.items(), key=score)[0]
        base = own.get(oa)
        for sub, v in subs.items():
            if sub == main:
                continue
            key = f"{oa}-{sub}" if sub else f"{oa}-0"
            for r in v:
                r["own_account"] = key
            kind = next((r["_dkind"] for r in v if r.get("_dkind")), "") or \
                ("定期" if any(_is_term_row(r) for r in v) else "子账户")
            own[key] = {"account": key, "name": base["name"] if base else "", "rows": len(v),
                        "_cards": {}, "_ids": dict(base["_ids"]) if base else {},
                        "_banks": dict(base["_banks"]) if base else {}, "kind": kind, "sub_of": oa}
            if base:
                base["rows"] -= len(v)
            split += 1
    for r in res.records:
        for k in ("_sub", "_dkind", "_tlen"):
            r.pop(k, None)
    if split:
        res.warnings.append(f"有 {split} 个子账户（定期等）和主账户写在同一账号下，已按子账户拆成单独的账户"
                            "（账号后加子账户号），各自核对余额；本人活期和定期之间的转存不算收支")


_RMB = ("人民币", "cny", "rmb", "156", "本币", "", "人民币元", "rmb元", "元", "¥", "￥", "0", "本外币",
        "1", "01", "001", "10")          # 中信、浦发、工行写的是行内代码，这几个都是人民币
_FX = {"美元": "USD", "usd": "USD", "840": "USD", "美金": "USD", "欧元": "EUR", "eur": "EUR", "978": "EUR",
       "港币": "HKD", "港元": "HKD", "hkd": "HKD", "344": "HKD", "日元": "JPY", "jpy": "JPY", "392": "JPY",
       "英镑": "GBP", "gbp": "GBP", "826": "GBP", "澳元": "AUD", "aud": "AUD", "036": "AUD", "澳大利亚元": "AUD", "加元": "CAD", "cad": "CAD", "124": "CAD", "加拿大元": "CAD",
       "新加坡元": "SGD", "sgd": "SGD", "702": "SGD", "瑞士法郎": "CHF", "chf": "CHF", "756": "CHF", "澳门元": "MOP", "mop": "MOP", "446": "MOP",
       "韩元": "KRW", "krw": "KRW", "新台币": "TWD", "twd": "TWD", "新西兰元": "NZD", "nzd": "NZD", "泰铢": "THB", "泰国铢": "THB", "thb": "THB", "卢布": "RUB", "rub": "RUB",
       "014": "USD", "14": "USD", "013": "HKD", "13": "HKD", "012": "GBP", "12": "GBP", "038": "EUR", "38": "EUR", "027": "JPY", "27": "JPY",      # 老的行内代码，中行、工行等通用
       "外币": "FX", "外汇": "FX"}
FX_NAMES = {"USD": "美元", "EUR": "欧元", "HKD": "港币", "JPY": "日元", "GBP": "英镑", "AUD": "澳元",
            "CAD": "加元", "SGD": "新加坡元", "CHF": "瑞士法郎", "MOP": "澳门元", "KRW": "韩元", "TWD": "新台币", "NZD": "新西兰元", "THB": "泰铢", "RUB": "卢布",
            "FX": "外币"}


def _split_acct_suffix(s: str) -> tuple[str, str]:
    return _acct_norm.split_suffix(s)


def _fx_code(cur: str, unsure: str = "") -> str:
    """币种 → 外币代码（人民币 / 空 → ""）。"现钞 / 现汇"这类后缀不影响。认不出写的是什么的返回 unsure。"""
    n = re.sub(r"(现钞|现汇|钞|汇|户)$", "", _norm(cur))
    if n in _RMB:
        return ""
    if n in _FX:
        return _FX[n]
    if re.search(r"人民币|rmb|cny|本外币", n):
        return ""
    return next((_FX[w] for w in sorted(_FX, key=len, reverse=True) if not w.isdigit() and w in n), unsure)


def _settle_currency(res: "ParseResult") -> None:
    """币种写的字认不出来的（行内代码等）：同一张表里另有写明人民币的，它多半真是外币，单独放；整张表都这样写的就是人民币。

    以前一律当外币，同一笔在另一份文件里是人民币，就成了两个账户、两笔。"""
    odd = Counter(r["_cur"] for r in res.records if r["_fx"] == "?")
    if odd:
        known = any(r["_cur"] and not r["_fx"] for r in res.records)
        for r in res.records:
            if r["_fx"] == "?":
                r["_fx"] = "FX" if known else ""
        what = "、".join(f"「{c}」{n} 笔" for c, n in odd.most_common(5))
        res.warnings.append(f"币种写的是 {what}，没认出来，" + ("表里另有人民币的流水，这些先单独放，请核对是哪种外币" if known else "先按人民币算，如果其实是外币，请撤销这次导入，把那一列改成「美元」这类写法再导"))
    for r in res.records:
        r.pop("_cur", None)


def _split_currency(res: "ParseResult", own: dict) -> None:
    """同一账号下的外币：余额是各币种分开记的，混进人民币里余额对不上、收支合计也错。
    拆成"账号-USD"这类单独的账户（金额按原币，不换算）。"""
    moved: dict[str, int] = {}
    for r in res.records:
        code = r.get("_fx") or ""
        if not code:
            continue
        oa = r["own_account"] or ""
        key = f"{oa}-{code}"
        r["own_account"] = key
        if key not in own:
            base = own.get(oa)
            own[key] = {"account": key, "name": base["name"] if base else "", "rows": 0,
                        "_cards": {}, "_ids": dict(base["_ids"]) if base else {},
                        "_banks": dict(base["_banks"]) if base else {},
                        "kind": f"外币（{FX_NAMES.get(code, code)}）", "sub_of": oa, "currency": code}
        own[key]["rows"] += 1
        if oa in own:
            own[oa]["rows"] -= 1
        moved[code] = moved.get(code, 0) + 1
    for k in [k for k, o in own.items() if o["rows"] <= 0 and not o.get("sub_of")]:
        if not any(r["own_account"] == k for r in res.records):
            own.pop(k)
    if moved:
        res.meta["fx_split"] = moved
        res.warnings.append("外币交易已和人民币分开，单独成账户（账号后加币种代码，金额按原币、不换算）："
                            + "、".join(f"{FX_NAMES.get(c, c)} {n} 笔" for c, n in moved.items()))


def _finish_own(own: dict, res: "ParseResult") -> dict:
    """每个本方账号：卡号、证件号、银行取出现最多的那个；丢了精度的卡号、校验位不对的证件号不用。"""
    lost_cards, bad_ids = set(), set()
    for o in own.values():
        cards = {}
        for c, n in o.pop("_cards").items():
            if _float_born(c):
                lost_cards.add(c)
            else:
                cards[c] = n
        ids = o.pop("_ids")
        good_ids = {i: n for i, n in ids.items() if _id_ok(i) and not _float_born(i)}
        bad_ids |= set(ids) - set(good_ids)
        banks = o.pop("_banks")
        o["card"] = max(cards, key=cards.get) if cards else ""
        o["id"] = max(good_ids, key=good_ids.get) if len(good_ids) == 1 else ""
        o["bank"] = max(banks, key=banks.get) if banks else ""
    if lost_cards:
        res.warnings.append(f"卡号 {'、'.join(sorted(lost_cards))} 像是被 Excel 存成数字后丢了精度，没有采用")
    if bad_ids:
        res.warnings.append(f"证件号码 {'、'.join(sorted(bad_ids))} 校验位不对或被 Excel 存成数字丢了精度，"
                            "没有写进开户信息；请核对原始文件")
    return own


def _prefer_split_amounts(mapping: dict, headers: list[str], parts: list) -> None:
    """既有「收入」「支出」两列、又有一列不带正负号的「金额」、还没有方向列时，按收入 / 支出两列算；
    只看「金额」会把支出全当成收入。"""
    col = {f: headers.index(h) for h, f in mapping.items()}
    if "direction" in col or not {"amount", "amount_in", "amount_out"} <= set(col):
        return
    out_rows = 0
    for _, part in parts:
        for amt, ai, ao in zip(*(part[col[k]] if col[k] in part.columns else [""] * len(part)
                                 for k in ("amount", "amount_in", "amount_out"))):
            a, i, o = parse_amount(amt), parse_amount(ai), parse_amount(ao)
            if a is None:
                continue
            if a < 0 or (a and not i and not o):
                return                      # 金额自己带正负号，或有的行只填了金额：照原来的办法
            out_rows += bool(o)
    if out_rows:
        mapping.pop(next(h for h, f in mapping.items() if f == "amount"))


def parse_statement(file_bytes: bytes, filename: str = "", options: Optional[dict] = None,
                    templates: Optional[dict] = None) -> ParseResult:
    """options（全部可选）:
        mapping      {原始列名: 标准字段 或 ""(忽略)}，给了就以它为准（未列出的列按自动识别）
        header_row   表头在第几行（从 1 数，指选中的工作表）
        sheet        只读哪个工作表（默认：自动选表头最像的，并合并表头相同的其他表）
        sign         auto / as_is / flip   金额方向
        only_own_account  只导入这个本方账号的行（文件里有多张卡时）
    templates: {签名: 模板 options}，没有手动 mapping 时按表头签名自动套用。
    """
    opts = dict(options or {})
    res = ParseResult()
    sheets, meta = read_sheets(file_bytes, filename)
    res.meta.update(meta)
    if not sheets and meta.get("sheets_generated"):
        raise ValueError(f"文件里只有整理流水时生成的「{'、'.join(meta['sheets_generated'])}」，内容在原来的流水文件里都有，没有读取，免得重复")
    if not sheets or all(df.empty for _, df in sheets):
        raise ValueError("文件里没有读到任何表格内容")

    # 1. 选工作表 + 表头
    found = []
    for name, df in sheets:
        if opts.get("sheet") and name != opts["sheet"]:
            continue
        if opts.get("header_row"):
            # 用户给的是打开文件时看到的行号
            pos = list(df.index).index(int(opts["header_row"]) - 1) \
                if int(opts["header_row"]) - 1 in df.index else -1
            if pos < 0:
                raise ValueError(f"第 {opts['header_row']} 行是空行或不存在")
            found.append((name, df, pos, _header_score(df.iloc[pos].tolist())))
        else:
            hr, hits = find_header(df)
            if hr >= 1 and _is_sub_header(df.iloc[hr].tolist()) and \
                    _header_score(df.iloc[hr - 1].tolist()) >= 2:
                hr -= 1                     # 认成了两行表头的下一行:从上一行起算
            df, hr = merge_two_row_header(df, hr)
            if hr >= 0:
                hits = max(hits, _header_score(df.iloc[hr].tolist()))
            found.append((name, df, hr, hits))
    if not found:
        raise ValueError(f"没有名为「{opts.get('sheet')}」的工作表")
    main = max(found, key=lambda x: (x[3], len(x[1])))
    name, df, hr, hits = main
    if hr < 0 or hr >= len(df):
        hr = 0
        res.warnings.append("没认出表头行，暂按第 1 行当表头 —— 请在下方指定表头所在行，并手动对应各列")
    headers = [str(h) for h in df.iloc[hr].tolist()]
    # 空表头补名，重名加序号
    seen: dict[str, int] = {}
    for i, h in enumerate(headers):
        h = h or f"第{i + 1}列"
        if h in seen:
            seen[h] += 1
            h = f"{h}_{seen[h]}"
        else:
            seen[h] = 1
        headers[i] = h
    sig = header_signature(headers)
    body_parts = [(name, df.iloc[hr + 1:])]
    used_sheets = [name]
    skipped_sheets = []
    for n2, d2, hr2, _ in found:
        if n2 == name:
            continue
        if hr2 >= 0 and header_signature([str(x) for x in d2.iloc[hr2].tolist()]) == sig:
            body_parts.append((n2, d2.iloc[hr2 + 1:]))
            used_sheets.append(n2)
        elif not d2.empty:
            skipped_sheets.append(n2)
    res.meta.update({
        "sheet": name, "sheets_used": used_sheets, "sheets_skipped": skipped_sheets,
        "header_row": int(df.index[hr]) + 1, "headers": headers, "signature": sig,
        "header_rows": df.iloc[:hr].copy(),
    })
    # 同一个文件里另一张列名不同的流水表（工行借记卡、信用卡各一张）：也要读，不能当成开户信息
    flow_sheets = [] if opts.get("sheet") or opts.get("header_row") or opts.get("mapping") else \
        [n for n, d in sheets if n in skipped_sheets and _is_flow_sheet(d)]
    skipped_sheets = [n for n in skipped_sheets if n not in flow_sheets]
    # 其他工作表里如果是开户信息，读出来（不算"没读取"）
    res.meta["opening_records"] = opening_from_sheets(
        [(n, d) for n, d in sheets if n in skipped_sheets], set())
    res.meta["opening_header"] = extract_open_kv(df.iloc[:hr])
    open_sheets = {r["_sheet"] for r in res.meta["opening_records"]}
    skipped_sheets = [n for n in skipped_sheets if n not in open_sheets]
    res.meta["sheets_skipped"] = skipped_sheets
    if open_sheets:
        res.meta["opening_sheets"] = sorted(open_sheets)
    if skipped_sheets:
        res.warnings.append(f"工作表 {'、'.join(skipped_sheets)} 的表头和主表不同，没有读取；需要的话单独选它导入")

    # 2. 列映射：手动 > 模板 > 自动
    body = df.iloc[hr + 1:]
    filled = {h: int((body[i] != "").sum()) if i in body.columns else 0 for i, h in enumerate(headers)}
    tenpay = is_tenpay(headers)
    auto = _tenpay_map(headers) if tenpay else auto_mapping(headers, filled)
    tpl = (templates or {}).get(sig)
    mapping = dict(auto)
    source = "auto"
    if tpl and not opts.get("mapping"):
        mapping = {h: f for h, f in (tpl.get("mapping") or {}).items() if h in headers and f}
        for k in ("sign",):
            opts.setdefault(k, tpl.get(k))
        source = "template"
    if opts.get("mapping"):
        manual = {h: f for h, f in opts["mapping"].items() if h in headers}
        for h, f in manual.items():
            mapping.pop(h, None)
            if f:
                # 一个标准字段只能对应一列：手动指定的顶掉自动的
                for other, ff in list(mapping.items()):
                    if ff == f:
                        mapping.pop(other)
                mapping[h] = f
        source = "manual"
    if source == "auto" and not tenpay:
        _prefer_split_amounts(mapping, headers, body_parts)
    bad = {f for f in mapping.values() if f not in FIELDS}
    if bad:
        raise ValueError(f"未知的字段：{'、'.join(bad)}")
    res.meta.update({"mapping": mapping, "auto_mapping": auto, "mapping_source": source,
                     "template": tpl and {"id": tpl.get("id"), "name": tpl.get("name")}})
    col_of = {f: headers.index(h) for h, f in mapping.items()}
    # 没有单独的本方账号列、只有卡号列时，卡号就是本方账号
    if "own_card" in col_of and "own_account" not in col_of:
        col_of["own_account"] = col_of["own_card"]
    have = set(col_of)
    # 摘要写成代码（工行「004」）或空着时，用另一列说明文字（「交易描述」「注释」）
    more_remarks = [j for j, h in enumerate(headers) if h not in mapping and "remark" in _lookup(h)]
    id_cols = [j for f, j in col_of.items() if f.startswith(("own_", "counterpart", "payer_", "payee_"))
               or f in ("cp_bank", "merchant")]
    if "tx_date" not in have:
        res.warnings.append("没有对应「交易日期」的列，无法导入 —— 请手动指定")
    if not ({"amount", "amount_in", "amount_out"} & have):
        res.warnings.append("没有对应金额的列（交易金额，或 收入/支出 两列），无法导入 —— 请手动指定")

    # 3. 逐行
    dir_source = ("收支分两列" if {"amount_in", "amount_out"} & have and "amount" not in have
                  else "收支方向列" if "direction" in have else "金额正负号")
    norm_headers = {_norm(h) for h in headers}
    unknown_dir = 0
    type_dir = False
    sci = 0
    bad_time = 0
    failed = 0
    currencies: dict[str, int] = {}
    own: dict[str, dict] = {}
    split_parties = bool({"payer_name", "payer_account", "payee_name", "payee_account"} & have)
    suffixed = 0
    # 金额列标着"万元"的（汇总表、部分对公打印）：按万元换成元，Decimal 精确相乘
    scale = {f: Decimal(10000) for f in ("amount", "amount_in", "amount_out", "balance_after")
             if f in col_of and re.search(r"万元|[（(]万[)）]|万$", str(headers[col_of[f]]))}

    def pa(f: str):
        x = parse_amount(g(f))
        return x * scale[f] if x is not None and f in scale else x
    if scale:
        res.warnings.append("金额单位是「万元」（" + "、".join(str(headers[col_of[f]]) for f in scale)
                            + "），已乘以 10000 换算成元")
    fen = {f for f in ("amount", "amount_in", "amount_out", "balance_after")
           if f in col_of and re.search(r"[（(\[【](?:(?:金额)?单位\s*[:：]?\s*)?分[)）\]】]$", str(headers[col_of[f]]).strip())}
    in_yuan = any(re.search(r"元[)）\]】]?$", str(headers[col_of[f]]).strip()) for f in ("amount", "balance_after") if f in col_of)
    if tenpay and not fen and not scale and not in_yuan:
        # 财付通给的都是分，不带小数点；写成 100.00 的是别人已经换算成元的，不再动。只有「.0」的是 Excel 读整数读出来的，还算分
        vals = [str(x).strip() for _, part in body_parts for f in ("amount", "balance_after") if f in col_of and col_of[f] in part.columns
                for x in part[col_of[f]] if str(x).strip()]
        if vals and all(re.fullmatch(r"-?\d+(\.0)?", v) for v in vals):
            fen = {f for f in ("amount", "balance_after") if f in col_of}
    if fen:
        scale.update({f: Decimal("0.01") for f in fen})
        res.warnings.append("金额单位是「分」" + ("（财付通调取的流水，表里没写单位，金额全是整数）" if tenpay else "")
                            + "，已除以 100 换算成元。请抽一两笔核对")
    party_flip = 0
    for part_name, part in body_parts:
        for idx, row in zip(part.index.tolist(), part.itertuples(index=False, name=None)):
            cells = [str(x) for x in row] + [""] * (len(headers) - len(row))
            row_no = int(idx) + 1 if part_name == name else f"{part_name}!{int(idx) + 1}"
            for j in id_cols:                       # 「空」「?」是没有内容，不是一个叫「空」的人或账号
                if j < len(cells) and _norm(cells[j]) in _BLANK_CELL:
                    cells[j] = ""
            g = lambda f: cells[col_of[f]].strip() if f in col_of and col_of[f] < len(cells) else ""  # noqa: E731

            def skip(why, row_no=row_no, cells=cells, g=g):
                res.skipped.setdefault(why, []).append(row_no)
                raw = {h: c for h, c in zip(headers, cells) if c.strip()}
                if raw:
                    res.left.append({"reason": why, "row_no": row_no, "raw": raw,
                                     "own": _norm_acct(_split_acct_suffix(g("own_account") or g("own_card"))[0])})
            head = [c for c in cells if c]
            if head and all(_norm(c) in norm_headers for c in head):
                res.skipped.setdefault("repeat_header", []).append(row_no)
                continue
            sv = g("success")
            if sv and _norm(sv) in _FAIL_WORDS:
                skip("failed")
                continue
            date, tm = parse_datetime(g("tx_date"))
            odd_time = date and not tm and not re.search(r"[ T]0?0:00(:00)?$", g("tx_date")) and re.fullmatch(r"\d{14,15}|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}[ T]\S+", g("tx_date"))
            if "tx_time" in col_of:
                t2 = parse_time(g("tx_time")) or parse_datetime(g("tx_time"))[1]
                tm = t2 or tm
                if not date:
                    date = parse_datetime(g("tx_time"))[0]
            bad_time += bool(odd_time and not tm)      # 日期认得出、时刻不合法（如 09:43:62）：保留日期
            if not date:
                # 合计行一般没有日期；只在日期认不出时才归为合计行，免得误伤正常交易
                summ = re.search(r"(合计|小计|总计|本页|累计|笔数)", "".join(cells))
                skip("summary" if summ else "no_date")
                continue
            # 金额 + 方向
            if "amount" in col_of:
                amt = pa("amount")
                if amt is None and ({"amount_in", "amount_out"} & have):
                    amt = (pa("amount_in") or 0) - (pa("amount_out") or 0)
            else:
                ai, ao = pa("amount_in"), pa("amount_out")
                # 支出列里有的银行写正数、有的写负数，一律当支出
                amt = None if ai is None and ao is None else (ai or 0) - abs(ao or 0)
            if amt is None:
                skip("no_amount")
                continue
            dcode = ""
            d = parse_direction(g("direction")) if "direction" in col_of else None
            if d is None and "direction" not in col_of and "amount" in col_of and "tx_type" in col_of:
                # 没有专门的方向列时，"交易类型 = 转账支出"这类也能定方向（只认明确的收/支字样）
                dt_ = parse_direction(g("tx_type"))
                if dt_ in (1, -1):
                    d = dt_
                    type_dir = True
            if d == 0:
                skip("neutral")
                continue
            red = "amount" in col_of and d in (1, -1) and amt < 0       # 标了收或支，金额又是负数：可能是红字冲正
            if "amount" in col_of and d in (1, -1, None):
                if d == -1:
                    amt = -abs(amt)
                elif d == 1:
                    amt = abs(amt)
                elif "direction" in col_of and g("direction"):
                    unknown_dir += 1
                    if re.fullmatch(r"[012]", _norm(g("direction"))) and amt > 0:
                        dcode = _norm(g("direction"))
            if amt == 0:
                skip("zero")
                continue
            bal = pa("balance_after")
            cur = g("currency")
            if cur:
                currencies[cur] = currencies.get(cur, 0) + 1
            if re.fullmatch(r"\d(\.\d+)?[eE]\+\d+", g("counterpart_account")):
                sci += 1
            # 本方账号挂着币种后缀（"…_156"、"…_840_1"）：人民币的去掉；外币的按币种另成子账户
            own_raw = g("own_account") or g("own_card")
            obase, ocur = _split_acct_suffix(own_raw)
            if ocur:
                suffixed += 1
                if ocur != "CNY" and not cur:
                    cur = FX_NAMES.get(ocur, ocur)
                    currencies[cur] = currencies.get(cur, 0) + 1
                own_raw = obase
            oa = _norm_acct(own_raw)
            card = _norm_acct(_split_acct_suffix(g("own_card"))[0])
            if oa:
                o = own.setdefault(oa, {"account": own_raw, "name": g("own_name"),
                                        "rows": 0, "_cards": {}, "_ids": {}, "_banks": {}})
                o["rows"] += 1
                if not o["name"] and g("own_name"):
                    o["name"] = g("own_name")
                for key, v in (("_cards", card if card != oa else ""), ("_ids", g("own_id")),
                               ("_banks", g("own_bank") if re.search(r"[\u4e00-\u9fa5]", g("own_bank")) else "")):      # 有的只写机构代码
                    if v:
                        o[key][v] = o[key].get(v, 0) + 1
            raw = {h: c for h, c in zip(headers, cells) if c}
            for f in ("branch", "cp_bank", "currency"):
                if g(f):
                    raw[f] = g(f)
            # 交易类型（工资、消费、ATM取款……）比借贷标志（出 / 进）有用得多：方向已经体现在金额正负上
            tt = g("tx_type")
            rm = g("remark")
            if _norm(rm) in _GENERIC_REMARK or re.fullmatch(r"[\d\s.\-/]+", rm):
                rm = next((c for j in more_remarks if j < len(cells) and re.search(r"[\u4e00-\u9fa5]", c := cells[j].strip())), "")
                # "0 8 0 1" 这类摘要代码看不懂，用交易类型；原值在原始数据里
            ch = g("channel")
            cf = g("cash_flag")
            cp_name = g("counterpart") or g("merchant")
            cp_acct = g("counterpart_account") or g("counterpart_card")
            if not cp_name and not cp_acct and split_parties:
                # 收付款人分列：收入的对方是付款人，支出的对方是收款人（自己在另一边）
                side = "payer" if amt > 0 else "payee"
                cp_name, cp_acct = g(f"{side}_name"), g(f"{side}_account")
                other = "payee" if side == "payer" else "payer"
                if oa and _norm_acct(cp_acct) == oa and _norm_acct(g(f"{other}_account")) != oa:
                    cp_name, cp_acct = g(f"{other}_name"), g(f"{other}_account")   # 方向写反了的少数行
                    party_flip += 1
            if not cp_acct and re.search(r"ATM|自动柜员|自助取款|自助存款", f"{tt}{ch}", re.I) \
                    and "转" not in f"{tt}{rm}" and "现金" not in ch:
                ch = f"{ch} 现金".strip()           # ATM 上没有对方账号的存取 = 存取现
            if cf and _is_cash_flag(cf):
                if "现金" not in ch:
                    ch = f"{ch} 现金".strip()       # 现金标志 → 渠道里带"现金"，存取现识别据此
                # 柜面他人代存的现金汇款：对方户名是存款人，"对方账号"常是 1、3 这类占位，不是账户；
                # 留着会把它当成转账，追不到之前的取现。原值仍在原始数据里
                if len(_norm_acct(cp_acct)) < 6:
                    cp_acct = ""
            res.records.append({
                "row_no": row_no, "tx_date": date, "tx_time": tm or "",
                "amount": amt, "balance_after": bal,
                "counterpart": cp_name,
                "counterpart_account": cp_acct,
                "tx_type": (tt or g("direction"))[:16], "channel": ch[:64],
                "remark": rm or tt or g("remark") or (ch if re.search(r"[\u4e00-\u9fa5]", ch) else ""),
                "own_card": card,
                "counterpart_phone": g("counterpart_phone"),
                "counterpart_id_card": g("counterpart_id_card"),
                "own_account": oa, "raw": raw, "_cf": cf, "_dc": dcode, "_red": red,
                "_fx": _fx_code(cur, "?"), "_cur": cur,
                "_sub": _norm_acct(g("sub_account")), "_dkind": g("deposit_kind"), "_tlen": g("term_len"),
                # 旧版指纹用的原始字符串，重复导入同一文件时也能认出来
                "legacy_date": g("tx_date")[:32], "legacy_time": g("tx_time")[:16],
            })
            if tenpay:
                _tenpay_row(res.records[-1])
    coded = _coded_direction(res, " ".join([filename, name, *headers, *(str(x) for x in df.iloc[:hr].values.ravel())]))
    unknown_dir -= coded
    _merge_lost_precision(res, own)
    _split_sub_accounts(res, own)
    _settle_currency(res)
    _split_currency(res, own)
    if opts.get("only_own_account"):
        keep = _norm_acct(opts["only_own_account"])
        before = len(res.records)
        res.records = [r for r in res.records if r["own_account"] == keep]
        res.warnings.append(f"只导入本方账号 {opts['only_own_account']} 的 {len(res.records)} 笔，"
                            f"其余 {before - len(res.records)} 笔不属于它")
    if sci:
        res.warnings.append(f"有 {sci} 笔的对方账号是科学计数法（如 6.22E+18）—— 在 Excel 里被当成数字存了，"
                            "后几位已经丢失，无法据此匹配账户。请向银行要原始导出文件，或把该列设成文本后重新导出")
    if res.skipped.get("no_date"):
        nd = res.skipped["no_date"]
        res.warnings.append(f"有 {len(nd)} 行的日期认不出（没写，或是不存在的日期），没有导入，请核对原表（行号 {'、'.join(map(str, nd[:10]))}" + (" 等）" if len(nd) > 10 else "）"))
    if bad_time:
        res.warnings.append(f"有 {bad_time} 笔的交易时刻不合法（如 09:43:62），只保留了日期")
    if type_dir and dir_source == "金额正负号":
        dir_source = "交易类型里的收/支字样"
    if suffixed:
        res.warnings.append(f"有 {suffixed} 笔的本方账号后面挂着币种后缀（如「_156」），已按去掉后缀的账号认 ——"
                            "这样交易对方写的正常账号也能对上；原写法保留在原始数据里")
    if party_flip:
        res.warnings.append(f"有 {party_flip} 笔收付款人与收支方向对不上（本方账号出现在对方一侧），已按本方账号取另一方")
    if unknown_dir:
        res.warnings.append(f"有 {unknown_dir} 笔的收支方向列内容认不出，按金额原本的正负号处理")
    if len([o for o in own.values() if not o.get("sub_of")]) > 1 and not opts.get("only_own_account"):
        res.warnings.append(f"文件里有 {len([o for o in own.values() if not o.get('sub_of')])} 个不同的本方账号/卡号，全导进一个账户会混在一起 —— "
                            "可以选「按本方账号拆成多个账户」，或只导入其中一个")
    foreign = {c: n for c, n in currencies.items() if _fx_code(c)}
    if foreign and not res.meta.get("fx_split"):
        res.warnings.append("含外币交易：" + "、".join(f"{c} {n} 笔" for c, n in foreign.items())
                            + "。金额按原币记录，没有换算成人民币")
    _cash_codes(res)
    res.meta["own_accounts"] = sorted(_finish_own(own, res).values(), key=lambda o: -o["rows"])
    _own_from_opening(res)
    _order_same_day(res)
    res.meta["direction_source"] = dir_source

    _flip_accounts(res)
    if dir_source != "金额正负号" and (opts.get("sign") or "auto") == "auto":
        _one_way_accounts(res)
    _red_sign(res)
    _refund_sign(res)
    _same_account_twice(res)
    # 4. 余额体检 / 方向推断
    _balance_check(res, opts.get("sign") or "auto", dir_source)
    for n in flow_sheets:
        _add_sheet(res, n, parse_statement(file_bytes, filename, {"sheet": n, "sign": opts.get("sign")}),
                   opts.get("only_own_account"))
    return res


def _add_sheet(res: "ParseResult", name: str, sub: "ParseResult", only: Optional[str]) -> None:
    """把另一张列名不同的流水表并进来。内容和已读的基本一样（筛选出来的副本）就不要。"""
    def key(r):
        return r["own_account"], r["tx_date"], r["tx_time"], r["amount"], r["balance_after"]
    recs = [r for r in sub.records if not only or r["own_account"] == _norm_acct(only)]
    if not recs:
        res.meta["sheets_skipped"] = [*res.meta["sheets_skipped"], name]
        res.warnings.append(f"工作表 {name} 像是流水，但没有可以导入的交易")
        return
    have = {key(r) for r in res.records}
    if sum(key(r) in have for r in recs) >= len(recs) * 0.9:
        res.meta["sheets_skipped"] = [*res.meta["sheets_skipped"], name]
        res.warnings.append(f"工作表 {name} 的交易在 {res.meta['sheet']} 里已经有了，没有重复读取")
        return
    for r in recs:
        r["row_no"] = r["row_no"] if "!" in str(r["row_no"]) else f"{name}!{r['row_no']}"
    res.records += recs
    for k, v in sub.skipped.items():
        res.skipped.setdefault(k, []).extend(f"{name}!{x}" for x in v)
    res.left += [{**x, "row_no": f"{name}!{x['row_no']}"} for x in sub.left]
    old = {_norm_acct(o["account"]): o for o in res.meta["own_accounts"]}
    for o in sub.meta["own_accounts"]:
        o0 = old.get(_norm_acct(o["account"]))
        if o0:
            o0["rows"] += o["rows"]
            for f in ("name", "id", "card", "bank"):
                o0[f] = o0.get(f) or o.get(f, "")
        elif not only or _norm_acct(o["account"]) == _norm_acct(only):
            res.meta["own_accounts"].append(o)
    res.meta["sheets_used"] = [*res.meta["sheets_used"], name]
    res.warnings.append(f"工作表 {name} 的列名和 {res.meta['sheet']} 不同，已按它自己的列名一并读入 {len(recs)} 笔")
    res.warnings += [f"{name}：{w}" for w in sub.warnings]


def _continuity(recs: list[dict], sign: int = 1) -> tuple[int, int]:
    """相邻两笔的余额差是否正好等于金额：返回 (对得上, 可检查)。文件正序倒序都试，取好的。"""
    best = (0, 0)
    for seq in (recs, recs[::-1]):
        ok = n = 0
        for p, q in zip(seq, seq[1:]):
            if p["balance_after"] is None or q["balance_after"] is None:
                continue
            n += 1
            if q["balance_after"] - p["balance_after"] == q["amount"] * sign:
                ok += 1
        if ok > best[0] or n > best[1] and ok == best[0]:
            best = (ok, n)
    return best


def _continuity_by_account(recs: list[dict], sign: int = 1) -> tuple[int, int]:
    """一个文件里有几个本方账号（查控反馈常见）时，各账户分开核对余额，再加总。"""
    groups: dict[str, list] = {}
    for r in recs:
        groups.setdefault(r.get("own_account") or "", []).append(r)
    ok = n = 0
    for g in groups.values():
        a, b = _continuity(g, sign)
        ok, n = ok + a, n + b
    return ok, n


def _balance_check(res: ParseResult, sign_opt: str, dir_source: str) -> None:
    recs = res.records
    if sign_opt == "flip":
        for r in recs:
            r["amount"] = -r["amount"]
    ok, n = _continuity_by_account(recs)
    chk = {"checked": n, "consistent": ok}
    # 文件没有任何方向信息（金额全为正、没有借贷列、也没分列）→ 用余额推断每笔方向
    no_dir_info = dir_source == "金额正负号" and recs and all(r["amount"] > 0 for r in recs)
    if no_dir_info and n and sign_opt == "auto":
        groups: dict[str, list] = {}
        for r in recs:                                      # 一个文件里几个账户：各看各的余额
            groups.setdefault(r.get("own_account") or "", []).append(r)
        fixed = unsure = 0
        for g in groups.values():
            a, b = _infer_direction(g)
            fixed, unsure = fixed + a, unsure + b
        ok, n = _continuity_by_account(recs)
        chk.update({"checked": n, "consistent": ok, "inferred_direction": fixed,
                    "direction_unsure": unsure})
        res.meta["direction_source"] = "按余额变化推断"
        res.warnings.append(
            f"文件里没有收支方向（金额都是正数，也没有借贷列），已按前后余额的变化推断出 {fixed} 笔的方向"
            + (f"；另有 {unsure} 笔推断不出，暂按收入处理，请核对或手动指定方向列" if unsure else ""))
    elif n >= 5:
        flipped_ok, _ = _continuity_by_account(recs, -1)
        chk["flipped_consistent"] = flipped_ok
        if ok < n * 0.5 and flipped_ok >= n * 0.8:
            res.warnings.append(
                f"按现在的认法，余额只对得上 {ok}/{n}；如果把金额方向整体反过来能对上 {flipped_ok}/{n} —— "
                "收支方向很可能认反了，请在「金额方向」里选「取反」")
        elif ok < n * 0.8:
            same_day, cross = _gap_profile(recs)
            if same_day == 0 and cross:
                res.warnings.append(
                    f"余额有 {cross} 处前后接不上，全都在两个日期之间（同一天内的都对得上）—— "
                    "通常是银行没有列出的交易（如结息、扣费）或流水不全，不是读错了；需要时向银行调取完整流水")
                chk["gaps_between_days"] = cross
            else:
                res.warnings.append(
                    f"余额只对得上 {ok}/{n}：可能流水不全、排序打乱，或者某些列认错了，请核对")
    res.meta["balance_check"] = chk


def _flip_accounts(res: "ParseResult") -> None:
    """汇总表里个别账户的借贷标志是反的（按银行记账的角度写）：余额能证明时，只把这个账户反过来。
    整份文件都反的不动，由余额体检提示人选「取反」。"""
    groups: dict[str, list] = {}
    for r in res.records:
        groups.setdefault(r.get("own_account") or "", []).append(r)
    if len(groups) < 2:
        return
    done = []
    for acct, g in groups.items():
        ok, n = _continuity(g)
        back, _ = _continuity(g, -1)
        if n >= 20 and ok <= n * 0.2 and back >= n * 0.7:
            one_way = len({r["amount"] > 0 for r in g}) == 1
            for r in g:
                r["amount"] = -r["amount"]
            if one_way:             # 标志全写成同一个方向，等于没写：余额说明是另一个方向的单独改
                bal = _DayBalances(g)
                for r in g:
                    if bal.sign(r) == (-1 if r["amount"] > 0 else 1):
                        r["amount"] = -r["amount"]
            done.append(f"{acct}（取反后余额对得上 {back}/{n}，原来只有 {ok}/{n}）")
    if done and len(done) < len(groups):
        res.warnings.append("这些账户的收支标志和余额变化正好相反，已按余额改过来，请核对：" + "；".join(done))


_REFUND = re.compile(r"退货|退款|冲正|撤销|冲销|返还")


class _DayBalances:
    """一个账户每天出现过的余额。同一天里流水的先后常常靠不住，所以不看紧挨着的那一行，
    看当天和前一个有流水的日子里，有没有哪个余额加上（减去）这一笔正好等于这一笔之后的余额。"""

    def __init__(self, recs: list[dict]):
        self.by: dict[str, set] = {}
        for r in recs:
            if r["balance_after"] is not None:
                self.by.setdefault(r["tx_date"][:10], set()).add(r["balance_after"])
        days = sorted(self.by)
        self.prev = dict(zip(days[1:], days))

    def sign(self, r: dict) -> int:
        """1 收入，-1 支出，0 看不出（两个方向都说得通或都说不通）。"""
        b, a, day = r["balance_after"], abs(r["amount"]), r["tx_date"][:10]
        if b is None or not a:
            return 0
        s = self.by.get(day, set()) | self.by.get(self.prev.get(day, ""), set())
        return (b - a in s) - (b + a in s)


def _red_sign(res: "ParseResult") -> None:
    """红字冲正：标着「出」、金额是负数。多数银行的支出本来就写负数，所以只看少数写成负数的，
    而且紧挨着的余额正好说明是反方向，才改过来；证明不了的不动。"""
    groups: dict[tuple, list] = {}
    for r in res.records:
        groups.setdefault(r.get("own_account") or "", []).append(r)
    rows = []
    for g in groups.values():
        for way in (1, -1):
            same = [r for r in g if (r["amount"] > 0) == (way > 0)]
            red = [r for r in same if r.get("_red")]
            if not red or len(red) * 5 > len(same):
                continue
            ids, flip = {id(r) for r in red}, {}
            for seq in (g, g[::-1]):
                for p, q in zip(seq, seq[1:]):
                    if id(q) in ids and None not in (p["balance_after"], q["balance_after"]) and q["balance_after"] - p["balance_after"] == -q["amount"]:
                        flip[id(q)] = q
            for r in flip.values():
                r["amount"] = -r["amount"]
                rows.append(r["row_no"])
    if rows:
        res.warnings.append(f"有 {len(rows)} 笔红字冲正（标着原来的收支方向、金额是负数），余额说明钱退回来了，已按反方向记（行号 {'、'.join(map(str, rows[:10]))}"
                            + (" 等）" if len(rows) > 10 else "）"))


def _refund_sign(res: "ParseResult") -> None:
    """退货、冲正仍标着原来的收支方向，而余额正好说明是反方向：按余额改过来。"""
    groups: dict[str, list] = {}
    for r in res.records:
        groups.setdefault(r.get("own_account") or "", []).append(r)
    rows = []
    for g in groups.values():
        def hits(seq):
            return [q for p, q in zip(seq, seq[1:]) if _REFUND.search(q["remark"]) and None not in (p["balance_after"], q["balance_after"])
                    and q["balance_after"] - p["balance_after"] == -q["amount"]]
        best = max((hits(g), hits(g[::-1])), key=len)
        done, bal = {id(r) for r in best}, _DayBalances(g)
        best = best + [r for r in g if id(r) not in done and _REFUND.search(r["remark"]) and bal.sign(r) == (-1 if r["amount"] > 0 else 1)]
        for r in best:
            r["amount"] = -r["amount"]
            rows.append(r["row_no"])
    if rows:
        res.warnings.append(f"有 {len(rows)} 笔退货 / 冲正的收支标志和余额变化相反，已按余额改过来（行号 {'、'.join(map(str, rows[:10]))}"
                            + (" 等）" if len(rows) > 10 else "）"))


def _sign_rest(res: "ParseResult", a: str, b: str, ga: list[dict], gb: list[dict], rest: list[dict]) -> None:
    """b 的收支标志和 a 相反、不可信：b 比 a 多出来的每一笔单独定方向。先看余额，再看摘要，都看不出的留着请人核对。"""
    bal = _DayBalances(ga + gb)
    # 一收一支都写反了才是"标志反着写"；全写成同一个方向的，标志等于没写，反过来也不对
    swapped = len({r["amount"] > 0 for r in gb}) == 2
    turned, unsure = 0, []
    for r in rest:
        sign = bal.sign(r)
        if not sign:
            i, o = bool(_IN_WORDS.search(r["remark"])), bool(_OUT_WORDS.search(r["remark"]))
            sign = i - o
        if not sign:
            unsure.append(r["row_no"])
            sign = (1 if r["amount"] > 0 else -1) * (-1 if swapped else 1)
        turned += (r["amount"] > 0) != (sign > 0)
        r["amount"] = abs(r["amount"]) * sign
    res.warnings.append(f"账户 {b} 的收支标志和 {a} 相反，{a} 的余额接得上；{b} 多出来的 {len(rest)} 笔已逐笔按余额和摘要定方向，改了 {turned} 笔"
                        + (f"，其中 {len(unsure)} 笔看不出方向，请核对（行号 {'、'.join(map(str, unsure[:10]))}{' 等' if len(unsure) > 10 else ''}）" if unsure else ""))


def _same_account_twice(res: "ParseResult") -> None:
    """同一个账户用账号、卡号各导出一遍：日期、金额、余额几乎逐笔相同。只留一份，另一份多出来的并进来。"""
    groups: dict[str, list] = {}
    for r in res.records:
        if r["balance_after"] is not None and r.get("own_account"):
            groups.setdefault(r["own_account"], []).append(r)
    # 余额接得最好的那份当主账户：两份的收支标志相反时，以它的为准
    good = {k: _continuity(v)[0] / len(v) for k, v in groups.items()}
    order = sorted((k for k, v in groups.items() if len(v) >= 20), key=lambda k: (-round(good[k], 1), -len(groups[k])))
    gone: set[int] = set()
    merged: dict[str, str] = {}
    for i, a in enumerate(order):
        if a in merged:
            continue
        for b in order[i + 1:]:
            if b in merged or groups[a][0].get("_fx") != groups[b][0].get("_fx"):
                continue
            def key(r):
                return r["tx_date"], abs(r["amount"]), r["balance_after"]
            left: dict = {}
            for r in groups[a]:
                left[key(r)] = left.get(key(r), 0) + 1
            same, rest, sign_of = [], [], {}
            for r in groups[a]:
                sign_of.setdefault(key(r), r["amount"] > 0)
            for r in groups[b]:
                if left.get(key(r)):
                    left[key(r)] -= 1
                    same.append(r)
                else:
                    rest.append(r)
            if len(same) >= min(len(groups[a]), len(groups[b])) * 0.8 and len(same) >= len(groups[b]) * 0.6:
                opposite = sum(sign_of[key(r)] != (r["amount"] > 0) for r in same)
                if opposite > len(same) * 0.9 and good[a] > good[b] and rest:
                    _sign_rest(res, a, b, groups[a], groups[b], rest)
                merged[b] = a
                gone |= {id(r) for r in same}
                res.skipped.setdefault("same_account", []).extend(r["row_no"] for r in same)
                res.left += [{"reason": "same_account", "row_no": r["row_no"], "own": b, "raw": r["raw"]} for r in same]
                for r in groups[b]:
                    r["own_account"] = a
                res.warnings.append(f"账户 {a} 和 {b} 有 {len(same)} 笔日期、金额、余额逐笔相同，是同一个账户的两种写法，"
                                    f"只算一次（并到 {a}）")
    if not merged:
        return
    res.records = [r for r in res.records if id(r) not in gone]
    own = {_norm_acct(o["account"]): o for o in res.meta["own_accounts"]}
    for b, a in merged.items():
        x, y = own.get(a), own.get(b)
        if x and y:
            for f in ("name", "id", "bank"):
                x[f] = x.get(f) or y.get(f, "")
            x["card"] = x.get("card") or y.get("card") or (y["account"] if y["account"] != x["account"] else "")
            res.meta["own_accounts"].remove(y)
        if x:
            x["rows"] = sum(r["own_account"] == a for r in res.records)


def _gap_profile(recs: list[dict]) -> tuple[int, int]:
    """余额接不上的地方：(同一天内的, 跨日期的)。按各账户对得更好的那个方向（正序 / 倒序）数。"""
    groups: dict[str, list] = {}
    for r in recs:
        groups.setdefault(r.get("own_account") or "", []).append(r)
    same = cross = 0
    for g in groups.values():
        best = None
        for seq in (g, g[::-1]):
            bad = [(p, q) for p, q in zip(seq, seq[1:])
                   if p["balance_after"] is not None and q["balance_after"] is not None
                   and q["balance_after"] - p["balance_after"] != q["amount"]]
            if best is None or len(bad) < len(best):
                best = bad
        for p, q in best:
            if p["tx_date"] == q["tx_date"]:
                same += 1
            else:
                cross += 1
    return same, cross


_IN_WORDS = re.compile(r"工资|代发|结息|利息|存入|存款|退款|转存|薪")
_OUT_WORDS = re.compile(r"消费|取款|支取|扣款|扣费|手续费|缴费|代扣|还款|取现")


ONE_WAY_MIN = 5


def one_way(recs: list[dict]) -> tuple[str, list[int]]:
    """一个账户的流水全是收入（或全是支出）：是本来就这样，还是方向没读出来。→ (ok / wrong / unsure, 每笔应有的方向)。

    recs 每笔要有 tx_date、amount、balance_after、remark；_dir 是原表借贷标志写的方向（没有就不给）。
    只收利息、只进不出的卡很常见，不能一看全是收入就说读错了：先看原表标志，再看余额，最后看摘要。"""
    way = 1 if recs[0]["amount"] > 0 else -1
    said = [r.get("_dir") if r.get("_dir") in (1, -1) else 0 for r in recs]
    bal = _DayBalances(recs)
    seen = [bal.sign(r) for r in recs]
    agree, against = seen.count(way), seen.count(-way)
    signs = [a or b or way for a, b in zip(said, seen)]
    if said.count(-way):
        return "wrong", signs
    # 每一笔都反着、原表又明明写着方向的，多半是信用卡这类余额记的是欠款，不算读错
    if against >= 2 and against * 10 >= agree and (agree or way > 0 and not any(said)):
        return "wrong", [b or way for b in seen]
    if not against and (agree >= 2 or all(said)):
        return "ok", signs
    words = [bool(_IN_WORDS.search(r.get("remark") or "")) - bool(_OUT_WORDS.search(r.get("remark") or "")) for r in recs]
    if not against and words.count(way) * 10 >= len(recs) * 8:
        return "ok", signs
    return "unsure", signs


def raw_direction(raw: dict) -> Optional[int]:
    """原表那一行里借贷标志写的方向；没有这一列、或写的是代码的返回 None。"""
    names = {_norm(x) for x in ALIASES["direction"]}
    return next((d for k, v in raw.items() if _norm(str(k)) in names and (d := parse_direction(str(v or ""))) in (1, -1)), None)


def _one_way_accounts(res: "ParseResult") -> None:
    """有借贷列，但某个账户每一笔都写成同一个方向，而余额有增有减：按余额逐笔改。"""
    groups: dict[str, list] = {}
    for r in res.records:
        groups.setdefault(r.get("own_account") or "", []).append(r)
    done = []
    for acct, g in groups.items():
        if len(g) < ONE_WAY_MIN or len({r["amount"] > 0 for r in g}) > 1:
            continue
        got, signs = one_way(g)
        if got == "wrong":
            n = 0
            for r, s in zip(g, signs):
                n += (r["amount"] > 0) != (s > 0)
                r["amount"] = abs(r["amount"]) * s
            done.append(f"{acct or '本账户'} {n} 笔")
    if done:
        res.warnings.append("这些账户的收支标志全写成了同一个方向，余额却有增有减，已按余额逐笔改过来，请核对：" + "；".join(done))


def _coded_direction(res: "ParseResult", title: str) -> int:
    """借贷标志写成「1」「2」（或 0/1）的：哪个是收入各行不一样，看证据定，返回定下来的笔数。

    依次看：前后余额接不接得上；摘要（代发工资是收入、消费是支出）；都看不出、又是建行的按 1 借 2 贷。
    定不了的不动，由提示交代。"""
    recs = [r for r in res.records if r.get("_dc")]
    codes = {r["_dc"] for r in recs}
    if not recs or codes - {"1", "2"} and codes - {"0", "1"}:
        return 0
    pair = ("1", "2") if codes <= {"1", "2"} else ("0", "1")

    def apply(income: str) -> None:
        for r in recs:
            r["amount"] = abs(r["amount"]) * (1 if r["_dc"] == income else -1)

    score, words = {}, {}
    for inc in pair:
        apply(inc)
        score[inc] = _continuity_by_account(res.records)[0]
        words[inc] = sum((r["amount"] > 0) == bool(_IN_WORDS.search(r["remark"])) for r in recs
                         if bool(_IN_WORDS.search(r["remark"])) != bool(_OUT_WORDS.search(r["remark"])))
    a, b = pair
    why = ""
    if score[a] != score[b]:
        best, why = max(pair, key=score.get), "前后余额"
    elif words[a] != words[b]:
        best, why = max(pair, key=words.get), "摘要（如代发工资是收入、消费是支出）"
    elif "建设银行" in title and pair == ("1", "2"):
        best, why = "2", "建设银行的写法（1 借、2 贷）"
    if not why:
        for r in recs:
            r["amount"] = abs(r["amount"])
        return 0
    apply(best)
    res.warnings.append(f"收支方向写的是代码「{a}」「{b}」，按{why}认定「{best}」是收入，请核对一笔")
    return len(recs)


def _infer_direction(recs: list[dict]) -> tuple[int, int]:
    """金额都是正数时，用相邻余额差的符号定方向。返回 (定下来的, 定不了的)。"""
    def try_order(seq):
        signs = {}
        for p, q in zip(seq, seq[1:]):
            if p["balance_after"] is None or q["balance_after"] is None:
                continue
            diff = q["balance_after"] - p["balance_after"]
            if diff == q["amount"]:
                signs[id(q)] = 1
            elif diff == -q["amount"]:
                signs[id(q)] = -1
        # 第一笔：用 自己的余额 - 金额 与下一笔的关系推不出来，只能看它后面一笔的余额
        return signs
    a, b = try_order(recs), try_order(recs[::-1])
    signs = a if len(a) >= len(b) else b
    fixed = unsure = 0
    for r in recs:
        s = signs.get(id(r))
        if s in (1, -1):
            r["amount"] = abs(r["amount"]) * s
            fixed += 1
        else:
            unsure += 1
    return fixed, unsure


def field_options() -> list[dict]:
    return [{"key": k, "label": v[0], "group": v[1], "hint": v[2]} for k, v in FIELDS.items()]


# 调取平台：流水大多不是银行直接给的，而是从两个查控平台调来 —— 同一平台各家银行格式相同。
# 按表头里该平台特有的列认（不看银行名），达到 need 个就算。
PLATFORMS = (
    ("platform_a", "查控平台一（反馈单位 / 审批表格式）",
     ("反馈单位", "审批表", "查询对象名称", "查询反馈结果原因", "本方账号", "本方卡号", "交易对方账号开户行"), 4),
    ("platform_b", "查控平台二（任务流水号 / md5 格式）",
     ("任务流水号", "请求单标识", "md5", "所属银行", "查询反馈结果", "钞汇标志", "证照号码"), 3),
    ("platform_c", "查控平台反馈（交易卡号 / 收付标志格式）", ("交易对手账卡号", "收付标志", "对手户名", "交易卡号"), 2),
)


def detect_platform(headers: list) -> Optional[dict]:
    """认出调取平台的格式：{"key", "name"}；不是平台格式（银行直接给的、微信支付宝……）回 None。"""
    hs = {_norm(str(h)) for h in headers if h is not None}
    best = None
    for key, name, cols, need in PLATFORMS:
        n = sum(1 for c in cols if _norm(c) in hs)
        if n >= need and (best is None or n > best[0]):
            best = (n, key, name)
    return {"key": best[1], "name": best[2]} if best else None


_BANK_RE = re.compile(r"([\u4e00-\u9fa5]{2,14}?(?:银行|信用社|信用合作联社|农商行|村镇银行))")


def bank_from_text(text: str) -> str:
    """表头上方标题、文件名里写着的银行名（认不出是哪家大行时用）：如"某某农村商业银行个人账户明细"。"""
    for m in _BANK_RE.finditer(text or ""):
        name = re.sub(r"^(?:个人|对公|账户|交易|明细|流水|查询|打印)+", "", m.group(1))
        if len(name) >= 4 and not overseer(name):
            return name
    return ""


def account_from_filename(filename: str) -> str:
    """文件名里的账号 / 卡号（如"张三6222020200011112222流水.xlsx"）：12～25 位连续数字，不像日期。"""
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", filename or "")
    for m in re.finditer(r"(?<!\d)(\d{12,25})(?!\d)", stem):
        n = m.group(1)
        if re.fullmatch(r"(19|20)\d{6}(?:(19|20)\d{6})?\d{0,6}", n) and len(n) in (12, 14, 16):
            continue        # 20230101 + 时刻 / 两个日期连写，不是账号
        return n
    return ""


_FN_STOP = re.compile(r"流水|明细|交易|账户|账号|银行|对账|账单|查询|反馈|打印|个人|导出|数据|记录|汇总|信息|资料|"
                      r"工作表|附件|副本|新建|微信|支付宝|财付通|整理|调取|调查|复制")
_BANK_ABBR = {"工行", "农行", "中行", "建行", "交行", "招行", "邮储", "浦发", "光大", "民生", "兴业", "平安", "广发", "华夏", "中信", "浙商", "渤海", "恒丰", "徽商", "农商", "农商行", "农信", "农信社", "城商行"}


def name_from_filename(filename: str) -> str:
    """文件名里的户名（如"李四_6230…_交易明细.xlsx"）：被分隔开的 2～4 个字、像人名的一段。"""
    from . import names as R
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", drop_mark(filename))
    stem = re.sub(r"^.*[\\/]", "", stem)
    for tok in re.split(r"[_\-\s（）()·.,，、+]+|\d+", stem):
        if 2 <= len(tok) <= 4 and re.fullmatch(r"[\u4e00-\u9fa5]+", tok) and tok not in _BANK_ABBR and not _FN_STOP.search(tok) \
                and R.is_person_name(tok):
            return tok
    return ""


def detect_source(headers: list[str], header_rows: Optional[pd.DataFrame] = None) -> str:
    if is_tenpay(headers):
        return "微信支付账单"
    text = " ".join(headers)
    if header_rows is not None and not header_rows.empty:
        text += " " + " ".join(str(x) for x in header_rows.values.ravel())
    for name, keys in (("支付宝账单", ("支付宝",)), ("微信支付账单", ("微信",)),
                       ("工商银行", ("工商银行", "工行", "ICBC")), ("建设银行", ("建设银行", "建行", "CCB")),
                       ("农业银行", ("农业银行", "农行")), ("中国银行", ("中国银行", "中行", "BOC")),
                       ("交通银行", ("交通银行", "交行")), ("招商银行", ("招商银行", "招行", "CMB")),
                       ("邮储银行", ("邮储", "邮政储蓄")), ("平安银行", ("平安银行",)),
                       ("浦发银行", ("浦发",)), ("兴业银行", ("兴业银行",)), ("中信银行", ("中信银行",)),
                       ("民生银行", ("民生银行",)), ("光大银行", ("光大银行",)), ("华夏银行", ("华夏银行",)),
                       ("广发银行", ("广发",)), ("农商行/农信社", ("农商", "农村商业", "信用社", "农信"))):
        if any(k in text for k in keys):
            return name
    p = detect_platform(headers)
    if p:       # 平台格式表头里没有银行名：银行看每行的「反馈单位 / 所属银行」
        return p["name"]
    return "未识别的银行（按通用规则读取）"


# ═══════════ v3.11 开户信息摘录 ═══════════
# 三个来源：流水表头上方的说明行 / 同一工作簿里的"开户信息"工作表 / 单独的开户资料文件。
# 键名一律**整词匹配**（归一后相等）—— 子串匹配会把"网点电话""对方地址"当成开户人的。
OPEN_FIELDS: dict[str, str] = {
    "open_name": "开户姓名", "open_id": "证件号码", "account_no": "账号/卡号",
    "bank_name": "开户银行", "branch": "开户网点", "open_date": "开户日期",
    "open_phone": "联系电话", "open_address": "地址", "open_occupation": "职业",
    "open_work_unit": "工作单位", "account_type": "账户类型",
    "card_no": "卡号", "close_date": "销户日期", "account_status": "账户状态",
    "balance": "查询时余额", "last_tx_date": "最后交易日期", "currency": "币种",
}
OPEN_ALIASES: dict[str, list[str]] = {
    "open_name": ["户名", "客户名称", "开户名称", "持卡人姓名", "姓名", "账户名称", "账户名",
                  "账户持有人", "查询对象名称", "被查对象名称", "客户姓名", "开户人", "开户人姓名",
                  "账户户名", "客户名", "持卡人", "微信昵称", "支付宝昵称", "真实姓名"],
    "account_no": ["账号", "账户", "查询账号", "帐号", "客户账号", "账户号码", "账号卡号", "交易账号"],
    "card_no": ["卡号", "银行卡号", "卡片号码", "查询卡号", "交易卡号", "卡折号", "介质号"],
    "close_date": ["销户日期", "销户时间", "销户日"],
    "account_status": ["账户状态", "卡状态", "账户状态描述", "卡片状态"],
    "balance": ["账户余额", "当前余额", "账户当前余额", "余额"],
    "last_tx_date": ["最后交易时间", "最后交易日期", "末次交易日期", "最近交易日期", "最后动户日期", "末笔交易日期"],
    "currency": ["币种", "币别", "货币"],
    "bank_name": ["开户银行", "开户行", "发卡银行", "银行名称", "查询银行", "银行", "所属银行",
                  "行名", "金融机构名称", "反馈机构", "反馈单位"],
    "open_id": ["身份证号", "身份证号码", "证件号码", "身份证", "公民身份号码", "证件号",
                "开户证件号码", "证照号码", "证件号码身份证"],
    "branch": ["开户网点", "开户支行", "开户机构", "网点名称", "开户行名称", "开户网点名称",
               "开户机构名称", "开户网点号"],
    "open_phone": ["联系电话", "手机号码", "手机号", "移动电话", "联系方式", "电话号码", "电话",
                   "预留电话", "预留手机号", "预留手机号码", "联系手机", "手机", "联系人电话", "住宅电话",
                   "家庭电话"],
    "open_address": ["联系地址", "通讯地址", "家庭住址", "居住地址", "住址", "地址", "证件地址",
                     "户籍地址", "住宅地址", "家庭地址", "通信地址"],
    "open_occupation": ["职业", "职务", "职业类别", "职业名称"],
    "open_work_unit": ["工作单位", "单位名称", "任职单位", "工作单位名称", "单位", "工作单位地址名称"],
    "open_date": ["开户日期", "开户时间", "开户日"],
    "account_type": ["账户类型", "卡种", "卡类型", "账户性质", "卡片类型", "账户类别"],
}
_OPEN_INDEX: dict[str, str] = {}
for _k, _vs in OPEN_ALIASES.items():
    for _v in _vs:
        _OPEN_INDEX[_norm(_v)] = _k


def _open_key(cell: str) -> Optional[str]:
    return _OPEN_INDEX.get(_norm(re.sub(r"[：:]\s*$", "", str(cell or ""))))


def _clean_val(field: str, v: str) -> str:
    v = str(v or "").strip().strip("[]【】")
    if field in ("open_date", "close_date", "last_tx_date"):
        if re.fullmatch(r"(9999|0000)\D?\d{2}\D?\d{2}.*|0+", v):
            return ""                 # 99991231、00000000 之类是"没有"的占位
        d = parse_datetime(v)[0]
        if d and (d < "1901" or d > "2200"):          # 19000101 之类同样是占位
            return ""
        return d or v
    if field == "balance":
        try:
            return f"{Decimal(v.replace(',', '')):.2f}"
        except (InvalidOperation, ValueError):
            return ""
    if field == "account_type":
        if v.upper() in ("CC", "C", "CREDIT"):
            return "信用卡"
        if re.fullmatch(r"[0-9A-Za-z]{1,3}", v):   # 11、DC 这类内部代码，不认识就不写
            return {"DC": "借记卡"}.get(v.upper(), "")
    if field == "bank_name" and re.fullmatch(r"[0-9A-Z]{8,}", v):      # 查控平台的机构代码（C004H…），不是银行名
        return ""
    return v


def _backfill_account(r: dict) -> dict:
    """只有卡号没有账号时，卡号也当账号用（多数银行卡号即账号）。"""
    if r.get("card_no") and not r.get("account_no"):
        r["account_no"] = r["card_no"]
    return r


# 表头上方说明行里常见、但不是开户信息的键：用来切分一格里的多对 键：值
_OTHER_HEAD_KEYS = ("查询期间", "查询日期", "起止日期", "打印日期", "打印时间", "起始日期", "截止日期", "币种", "钞汇",
                    "页码", "第", "查询时间", "导出时间", "交易期间", "账户类型", "单位")


def _kv_segments(cell: str) -> list[tuple[str, str]]:
    """「账号：6222… 户名：张三　开户行：某行」→ [(账号, 6222…), (户名, 张三), (开户行, 某行)]。
    只在认得的键前面切开，值里本身带空格（如网点名）不会被切断。"""
    cell = cell.replace("\u3000", " ")
    marks = []
    for m in re.finditer(r"([\u4e00-\u9fa5A-Za-z（）()/]{1,12})\s*[：:]", cell):
        key = m.group(1)
        st = m.start(1)
        if st == 0 or cell[st - 1].isspace() or cell[st - 1] in "；;，,":
            # 前面是开头 / 空格 / 分隔符：整个词就是键（"网点电话"就是网点电话，不是开户人电话）
            marks.append((st, m.end(), key))
            continue
        # 键和前一个值粘在一起（"张三户名："）：从左往右找最长的认得的键
        for i in range(1, len(key)):
            k = key[i:]
            if _open_key(k) or k in _OTHER_HEAD_KEYS:
                marks.append((st + i, m.end(), k))
                break
    out = []
    for n, (st, en, k) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(cell)
        v = cell[en:end].strip(" \t；;，,")
        out.append((k, v))
    if not marks:
        m = re.match(r"^\s*([^：:]{1,12})[：:]\s*(.*)$", cell)
        if m:
            out.append((m.group(1), m.group(2).strip()))
    return out


def extract_open_kv(df: Optional[pd.DataFrame]) -> dict:
    """说明行 / 竖排的开户信息：返回 {字段: {value, source_row, source_key}}。

    认三种写法：一格里"户名：张三"、一格里"户名：张三  账号：6222…"、键值分在相邻两格。
    """
    out: dict = {}
    if df is None or getattr(df, "empty", True):
        return out
    for idx, row in df.iterrows():
        cells = [str(c).strip() for c in row.tolist()]
        rno = int(idx) + 1 if isinstance(idx, (int,)) or str(idx).isdigit() else None
        nonempty = [c for c in cells if c]
        # 一格里的 键：值（可能一格几对：用空格、全角空格、分号隔开，也可能只隔一个空格）
        for c in nonempty:
            for key, val in _kv_segments(c):
                f = _open_key(key)
                val = _clean_val(f, val) if f else ""
                if f and val and f not in out:
                    out[f] = {"value": val, "source_row": rno, "source_key": key.strip()}
        # 键、值分在相邻两格
        for i in range(len(nonempty) - 1):
            f = _open_key(nonempty[i])
            if f and f not in out and not re.search(r"[：:].", nonempty[i]):
                val = nonempty[i + 1]
                if _open_key(val) is None and len(val) <= 200:
                    out[f] = {"value": _clean_val(f, val), "source_row": rno,
                              "source_key": nonempty[i]}
    if "card_no" in out and "account_no" not in out:
        out["account_no"] = dict(out["card_no"])
    return out


def _open_table(df: pd.DataFrame) -> list[dict]:
    """横排的开户信息表（查控反馈常见：一行一张卡）。认不出返回 []。"""
    best, best_hits = -1, 0
    for i in range(min(20, len(df))):
        cells = df.iloc[i].tolist()
        hits = {_open_key(c) for c in cells if c} - {None}
        tx_hits = _header_score(cells)
        if len(hits) >= 3 and len(hits) > best_hits and tx_hits <= len(hits) - 1:
            best, best_hits = i, len(hits)
    if best < 0:
        return []
    # 同一字段几列都能对上（如"联系电话""联系手机"）：每行取第一个有内容的
    cols = [(j, f) for j, c in enumerate(df.iloc[best].tolist()) if (f := _open_key(c))]
    recs = []
    for idx, row in df.iloc[best + 1:].iterrows():
        cells = row.tolist()
        r: dict = {}
        for j, f in cols:
            if j < len(cells) and str(cells[j]).strip():
                v = _clean_val(f, cells[j])
                if not v:
                    continue
                if f not in r:
                    r[f] = v
                elif f == "bank_name" and overseer(r[f]):
                    r[f] = v                          # 反馈单位写的是人民银行，后面的列才是开户银行
                elif f == "open_phone" and v not in r[f].split("、"):
                    r[f] = f"{r[f]}、{v}"[:64]       # 联系电话、联系手机、住宅电话都留
        if overseer(r.get("bank_name", "")):
            del r["bank_name"]
        _backfill_account(r)
        if r.get("open_name") or r.get("account_no") or r.get("open_id"):
            r["_row"] = int(idx) + 1
            recs.append(r)
    return recs


# 有这些列的不是开户登记：强制措施、共有权、企业登记、不动产、保单……里面的"权利人""证件号码"说的是别人
_NOT_OPENING = {_norm(x) for x in ("措施序号", "权利序号", "主体身份代码", "不动产单元号", "保单号", "信托登记系统产品编码", "产品登记编码",
                                   "纳税人识别号", "发票代码", "乘车人姓名", "乘机人中文名", "同行人姓名", "注册人姓名", "使用人证件号码", "商户代码",
                                   "对方号码", "号牌号码")}


def opening_from_sheets(sheets: list[tuple[str, pd.DataFrame]], skip: set) -> list[dict]:
    """工作簿里除流水表以外的工作表：横排表一行一条，竖排键值整表一条。"""
    out = []
    for name, df in sheets:
        if name in skip or df.empty or any(_norm(c) in _NOT_OPENING for row in df.head(15).values for c in row):
            continue
        if _is_flow_sheet(df):            # 流水表：表头不是"键：值"，只看表头上面的说明行
            df = df.iloc[:find_header(df)[0]]
        recs = _open_table(df)
        if not recs:
            kv = extract_open_kv(df)
            if len(kv) >= 2:
                recs = [{k: v["value"] for k, v in kv.items()}]
        for r in recs:                      # 「空」「-」「无」这些字是没有内容，不是账号
            for k in [k for k, v in r.items() if not k.startswith("_") and _norm(str(v or "")) in _BLANK_CELL]:
                del r[k]
            r["_sheet"] = name
        out.extend(r for r in recs if any(v for k, v in r.items() if not k.startswith("_")))
    return out


def parse_opening_file(file_bytes: bytes, filename: str = "") -> list[dict]:
    """单独的开户资料文件。"""
    sheets, _ = read_sheets(file_bytes, filename)
    recs = opening_from_sheets(sheets, set())
    if not recs:
        raise ValueError("没有在文件里认出开户信息（需要有 户名 / 证件号码 / 账号 这类列，"
                         "或 \"户名：张三\" 这样的键值）")
    bank = bank_from_text(filename)
    for r in recs:
        if bank and not r.get("bank_name"):
            r["bank_name"] = bank
    return recs


def match_opening(records: list[dict], account_numbers: list[str]) -> Optional[dict]:
    """多条开户记录时按账号/卡号严格对应；只有一条且没有账号可比时就用它。"""
    nums = {_norm_acct(n) for n in account_numbers if n}
    for r in records:
        if nums and {_norm_acct(r.get("account_no", "")), _norm_acct(r.get("card_no", ""))} & nums:
            return r
    if len(records) == 1 and (not nums or not records[0].get("account_no")):
        return records[0]
    return None
