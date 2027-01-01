# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""快捷工具：不建案件、不入库，拿到流水文件马上出结果。

  一、账户快捷统计   每个账户：收 / 付笔数和金额、交易量、净额、期初 / 期末 / 最高 / 最低余额、存取现；
                     几个文件里的账户之间互转单列，给出剔除互转后的合计
  二、流水快速清洗   一批流水合成一张、按日期时间排好：本方、收付、金额、余额、对方，加上摘要 / 附言 / 备注
                     各列（一个不丢），以及网点、柜员号、终端号、传票 / 凭证号、日志号、IP、MAC、商户等
                     查传票、看用卡轨迹用得上的列；全空的列、每行都一样的列不放进表里（写在「说明」页）
  三、流水整理       保留原表每一行、每个有内容的列：查询卡号、审批表、查询反馈原因和全空的列删掉（或隐藏），
                     户名、账号、时间、类型、金额、余额、对方、摘要附言等重要列移到前面，其余放后面；
                     调好列宽行高、冻结表头、加筛选，时间写成 年-月-日 时:分:秒，金额变成数字（不取整）

金额全程用 Decimal，原样两位小数，不四舍五入。
"""
from __future__ import annotations

import io
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional

from . import cash_kind
from . import flow_layout as FL
from . import fund_kinds as FK
from . import statement_parser as SP
from .acct_norm import split_suffix
from .known_info import Known

MAX_FILES = 200
MAX_TOTAL = 300 * 1024 * 1024


# ═══════════════════════════════════════════════════════════
# 列分类（整理、清洗共用）
# ═══════════════════════════════════════════════════════════
def _row_key(n):
    """原表行号的排序键：多个工作表的文件里，第一张表是数字，其余是「表名!行号」，两种不能直接比大小。"""
    sheet, _, row = str(n).rpartition("!")
    return sheet, int(row) if row.isdigit() else 0


def _n(h: str) -> str:
    return re.sub(r"[\s_（）()【】\[\]:：/\\\-]+", "", str(h or "")).lower()


_CP = ("对方", "对手", "收款", "付款", "交易对")
_ADMIN = re.compile(r"审批表|查询卡号|查询账号|查询对象账号|反馈结果|反馈原因|反馈说明|查询结果原因|查询反馈|文书号|协查编号|查询编号|查询单号")


def is_admin(h: str) -> bool:
    """查询 / 审批类的列：对看流水没有用（查询卡号、审批表、查询反馈结果原因……）。"""
    return bool(_ADMIN.search(_n(h)))


def _has(h: str, *ws) -> bool:
    return any(w in h for w in ws)


# 重要列：顺序就是整理后从左到右的顺序。每条：(组名, 判断)
_GROUPS: list[tuple[str, Callable[[str], bool]]] = [
    ("户名", lambda h: (h in ("名称", "姓名", "户名", "客户名", "持卡人") or _has(h, "查询对象名称", "账户名称", "客户名称",
                                                                     "账户户名", "本方户名", "本方名称", "持卡人姓名", "户主"))
     and not _has(h, *_CP, "商户", "网点", "开户行", "机构", "行名", "单位", "银行")),
    ("账号", lambda h: _has(h, "账号", "卡号", "账户号") and not _has(h, *_CP, "查询", "商户", "流水", "子账")),
    ("时间", lambda h: (_has(h, "交易时间", "交易日期", "记账日期", "记账时间", "入账日期", "入账时间", "发生时间", "发生日期")
                      or h in ("日期", "时间", "交易时刻"))),
    ("类型", lambda h: _has(h, "交易类型", "借贷标志", "借贷", "收付标志", "收支", "业务类型", "交易方式", "交易种类",
                           "现金标志", "钞汇") and not _has(h, *_CP)),
    ("金额", lambda h: _has(h, "金额", "发生额", "收入", "支出", "存入", "取出", "借方", "贷方") and not _has(h, "余额", *_CP)),
    ("余额", lambda h: _has(h, "余额") and not _has(h, *_CP)),
    ("对方户名", lambda h: _has(h, *_CP) and _has(h, "名称", "户名", "姓名", "名字", "人") and not _has(h, "开户行", "银行", "行名", "证件", "机构")),
    ("对方账号", lambda h: _has(h, *_CP) and _has(h, "账号", "卡号", "账户") and not _has(h, "开户行", "银行", "行名", "机构", "余额")),
    ("对方银行", lambda h: _has(h, *_CP) and _has(h, "开户行", "银行", "行名", "机构", "网点")),
    ("摘要附言", lambda h: FL.is_memo(h)),
    ("网点地点", lambda h: _has(h, "网点", "交易机构", "交易行", "营业", "发生地", "交易地点", "地址", "地区", "受理机构")),
    ("商户", lambda h: _has(h, "商户", "商家")),
    ("柜员终端", lambda h: _has(h, "柜员", "终端", "设备", "ip", "mac", "渠道")),
    ("凭证流水", lambda h: _has(h, "传票", "凭证", "日志号", "流水号", "交易号", "序号码", "订单", "参考号", "检索号", "批次")),
    ("对方其他", lambda h: _has(h, *_CP)),
]
GROUP_NAMES = [g for g, _ in _GROUPS] + ["其他"]


def group_of(header: str) -> str:
    h = _n(header)
    if h == "补全说明":
        return "其他"
    if FL.is_memo(h):           # 「收款人备注」「金额备注」是备注，不是对方户名、金额
        return "摘要附言"
    for g, f in _GROUPS:
        if f(h):
            return g
    return "其他"


# ═══════════════════════════════════════════════════════════
# 值的整理
# ═══════════════════════════════════════════════════════════
_TS14 = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$")
_TS8 = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_NUM = re.compile(r"^-?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")


def nice_time(v: str) -> str:
    s = str(v or "").strip()
    m = _TS14.match(s)
    if m:
        return f"{m[1]}-{m[2]}-{m[3]} {m[4]}:{m[5]}:{m[6]}"
    m = _TS8.match(s)
    if m and 1900 < int(m[1]) < 2100 and 1 <= int(m[2]) <= 12:
        return f"{m[1]}-{m[2]}-{m[3]}"
    return s


def as_decimal(v: str) -> Optional[Decimal]:
    s = str(v or "").strip().replace("¥", "").replace("￥", "")
    if not s or not _NUM.match(s):
        return None
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None


def _w(s: str) -> int:
    """显示宽度：汉字算 2。"""
    return sum(2 if ord(c) > 0x2E80 else 1 for c in str(s))


def _y(d: Optional[Decimal]) -> str:
    return "" if d is None else f"{d:.2f}"


# ═══════════════════════════════════════════════════════════
# 读文件
# ═══════════════════════════════════════════════════════════
@dataclass
class Parsed:
    filename: str
    res: Optional[SP.ParseResult] = None
    error: str = ""


def parse_all(files: list[tuple[str, bytes]]) -> list[Parsed]:
    if len(files) > MAX_FILES:
        raise ValueError(f"一次最多 {MAX_FILES} 个文件")
    if sum(len(b) for _, b in files) > MAX_TOTAL:
        raise ValueError("文件合计超过 300 MB，请分批处理")
    out = []
    for name, b in files:
        try:
            res = SP.parse_statement(b, name)
        except Exception as e:  # noqa: BLE001 —— 一个文件认不出不影响其他文件
            out.append(Parsed(name, error=str(e)[:200] or type(e).__name__))
            continue
        if not res.records:
            why = next((w for w in res.warnings if "无法" in w or "没认出" in w), "") or \
                ("；".join(f"{SP.SKIP_REASONS.get(k, k)} {len(v)} 行" for k, v in res.skipped.items() if v) or "没有读到交易")
            out.append(Parsed(name, error=f"没认出流水：{why}"[:200]))
            continue
        out.append(Parsed(name, res))
    return out


def _bank(p: Parsed) -> str:
    own = (p.res.meta.get("own_accounts") or [])
    b = next((o["bank"] for o in own if o.get("bank")), "")
    if b:
        return b
    src = SP.detect_source(p.res.meta.get("headers") or [])
    return "" if src.startswith(("未识别", "查控平台")) else src.replace("（", "(").split("(")[0]


def _dt(r: dict) -> str:
    return f"{r['tx_date']} {r['tx_time']}".strip()


# ═══════════════════════════════════════════════════════════
# 一、账户快捷统计
# ═══════════════════════════════════════════════════════════


@dataclass
class Acct:
    key: str
    account: str = ""
    card: str = ""
    name: str = ""
    bank: str = ""
    currency: str = ""
    files: list = field(default_factory=list)
    rows: list = field(default_factory=list)


def account_stats(files: list[tuple[str, bytes]]) -> dict:
    return stats_from_parsed(parse_all(files))


def stats_from_parsed(parsed: list[Parsed]) -> dict:
    accts: dict[str, Acct] = {}
    for p in parsed:
        if not p.res:
            continue
        own = {o["account"]: o for o in p.res.meta.get("own_accounts") or []}
        for r in p.res.records:
            oa = r.get("own_account") or ""
            key = (oa or f"文件:{p.filename}") + (f"|{r['_fx']}" if r.get("_fx") else "")
            a = accts.get(key)
            if a is None:
                o = own.get(oa) or {}
                a = accts[key] = Acct(key, oa, o.get("card") or r.get("own_card") or "", o.get("name") or "",
                                      o.get("bank") or _bank(p), r.get("_fx") or "")
            if p.filename not in a.files:
                a.files.append(p.filename)
            a.rows.append(r)
    nums = {}
    for a in accts.values():
        for n in (a.account, a.card):
            if n:
                nums[SP._norm_acct(n)] = a.key
    rows, tot = [], defaultdict(Decimal)
    for a in accts.values():
        rs = sorted(a.rows, key=lambda r: (r["tx_date"], r["tx_time"] or "", _row_key(r["row_no"])))
        s = defaultdict(Decimal)
        cnt = defaultdict(int)
        rt_kinds = defaultdict(lambda: defaultdict(Decimal))
        for r in rs:
            amt = r["amount"]
            d = "in" if amt > 0 else "out"
            s[f"raw_{d}"] += abs(amt)
            other = nums.get(SP._norm_acct(r.get("counterpart_account") or ""))
            if other and other != a.key:
                s[f"self_{d}"] += abs(amt)
                cnt[f"self_{d}"] += 1
                cnt[d] += 1
                continue
            else:
                # 理财 / 证券 / 定期 买进去又赎回来：单列，不算收入支出（不然常买理财的卡"流过"几亿）
                k = FK.round_trip(" ".join(filter(None, [r.get("remark"), r.get("channel"), r.get("tx_type"),
                                                          r.get("counterpart")])),
                                  r.get("counterpart_account") or "", int(amt * 100))
                if k:
                    s[f"rt_{d}"] += abs(amt)
                    cnt[f"rt_{d}"] += 1
                    rt_kinds[k][d] += abs(amt)
                    continue
            s[d] += abs(amt)
            cnt[d] += 1
            if cash_kind.side(amt < 0, f"{r.get('channel', '')} {r.get('remark', '')} {r.get('tx_type', '')}", r.get("counterpart_account") or "",
                              r.get("counterpart") or "", a.name):
                s[f"cash_{d}"] += abs(amt)
                cnt[f"cash_{d}"] += 1
        bals = [(r["balance_after"], _dt(r)) for r in rs if r.get("balance_after") is not None]
        first = next((r for r in rs if r.get("balance_after") is not None), None)
        opening = (first["balance_after"] - first["amount"]) if first else None
        if opening is not None:          # 第一笔之前的余额也算：期初就是最高 / 最低的情形
            bals = [(opening, "期初")] + bals
        hi = max(bals, key=lambda x: x[0]) if bals else None
        lo = min(bals, key=lambda x: x[0]) if bals else None
        row = {
            "key": a.key, "name": a.name, "bank": a.bank, "account": a.account, "card": a.card,
            "currency": a.currency or "人民币", "files": a.files,
            "first": rs[0]["tx_date"] if rs else "", "last": rs[-1]["tx_date"] if rs else "",
            "count": len(rs), "in_count": cnt["in"], "out_count": cnt["out"],
            "in": _y(s["in"] + s["self_in"]), "out": _y(s["out"] + s["self_out"]),
            "volume": _y(s["in"] + s["self_in"] + s["out"] + s["self_out"]),
            "net": _y(s["in"] + s["self_in"] - s["out"] - s["self_out"]),
            "raw_in": _y(s["raw_in"]), "raw_out": _y(s["raw_out"]),
            "rt_in": _y(s["rt_in"]), "rt_out": _y(s["rt_out"]), "rt_in_count": cnt["rt_in"], "rt_out_count": cnt["rt_out"],
            "rt_detail": "；".join(f"{FK.NAMES[k]} 转出 {_y(v['out'])}、转回 {_y(v['in'])}" for k, v in rt_kinds.items()),
            "opening": _y(opening), "closing": _y(bals[-1][0]) if bals else "",
            "max_balance": _y(hi[0]) if hi else "", "max_balance_at": hi[1] if hi else "",
            "min_balance": _y(lo[0]) if lo else "", "min_balance_at": lo[1] if lo else "",
            "cash_in": _y(s["cash_in"]), "cash_in_count": cnt["cash_in"],
            "cash_out": _y(s["cash_out"]), "cash_out_count": cnt["cash_out"],
            "self_in": _y(s["self_in"]), "self_out": _y(s["self_out"]),
            "in_ext": _y(s["in"]), "out_ext": _y(s["out"]),
            "no_balance": not bals,
        }
        rows.append(row)
        if not a.currency:
            for k in ("in", "out", "cash_in", "cash_out", "self_in", "self_out", "rt_in", "rt_out", "raw_in", "raw_out"):
                tot[k] += s[k]
            tot["count"] += len(rs)
            if bals:
                tot["closing"] += bals[-1][0]
    rows.sort(key=lambda r: (r["currency"] != "人民币", r["name"], r["bank"], r["account"]))
    between = _between(accts, nums)
    total = {"accounts": sum(1 for r in rows if r["currency"] == "人民币"), "count": int(tot["count"]),
             "in": _y(tot["in"] + tot["self_in"]), "out": _y(tot["out"] + tot["self_out"]),
             "volume": _y(tot["in"] + tot["self_in"] + tot["out"] + tot["self_out"]),
             "net": _y(tot["in"] + tot["self_in"] - tot["out"] - tot["self_out"]), "closing": _y(tot["closing"]),
             "self_in": _y(tot["self_in"]), "self_out": _y(tot["self_out"]),
             "in_ext": _y(tot["in"]), "out_ext": _y(tot["out"]),
             "rt_in": _y(tot["rt_in"]), "rt_out": _y(tot["rt_out"]), "raw_in": _y(tot["raw_in"]), "raw_out": _y(tot["raw_out"]),
             "cash_in": _y(tot["cash_in"]), "cash_out": _y(tot["cash_out"])}
    return {"accounts": rows, "total": total, "between": between, "files": _file_report(parsed)}


def _between(accts: dict, nums: dict) -> list[dict]:
    """所列账户之间的往来：谁的哪张卡转给谁的哪张卡、几笔、多少。
    两边流水都有的同一笔（金额相同、3 天内）只算一次：以付款方那条为准，收款方那条只在付款方流水里找不到时才算。"""
    from datetime import datetime as _D

    def dt(r):
        try:
            return _D.strptime(f"{r['tx_date']} {r['tx_time'] or '00:00:00'}"[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return _D.strptime(r["tx_date"][:10], "%Y-%m-%d")
    outs, ins = [], []
    for a in accts.values():
        for r in a.rows:
            other = nums.get(SP._norm_acct(r.get("counterpart_account") or ""))
            if not other or other == a.key:
                continue
            (outs if r["amount"] < 0 else ins).append((a.key, other, abs(r["amount"]), dt(r), r))
    used = set()
    legs = [(f, t, amt, d, r) for f, t, amt, d, r in outs]
    for to, frm, amt, d, r in ins:
        hit = next((i for i, (f, t, am, dd, _) in enumerate(outs) if i not in used and f == frm and t == to
                    and am == amt and abs((dd - d).days) <= 3), None)
        if hit is None:
            legs.append((frm, to, amt, d, r))
        else:
            used.add(hit)
    agg: dict[tuple, dict] = {}
    for f, t, amt, d, r in legs:
        x = agg.setdefault((f, t), {"from": accts[f].name, "from_account": f"{accts[f].bank} {accts[f].card or accts[f].account}".strip(),
                                    "to": accts[t].name, "to_account": f"{accts[t].bank} {accts[t].card or accts[t].account}".strip(),
                                    "count": 0, "cents": Decimal(0), "first": d, "last": d})
        x["count"] += 1
        x["cents"] += amt
        x["first"], x["last"] = min(x["first"], d), max(x["last"], d)
    return [{**{k: v for k, v in x.items() if k not in ("cents", "first", "last")}, "amount": _y(x["cents"]),
             "first": x["first"].strftime("%Y-%m-%d"), "last": x["last"].strftime("%Y-%m-%d")}
            for x in sorted(agg.values(), key=lambda x: -x["cents"])]


def _file_report(parsed: list[Parsed]) -> list[dict]:
    out = []
    for p in parsed:
        if not p.res:
            out.append({"file": p.filename, "ok": False, "error": p.error})
            continue
        sk = {SP.SKIP_REASONS.get(k, k): len(v) for k, v in p.res.skipped.items() if v}
        # 开户信息相关的提示（证件号校验位等）与快捷工具无关：这里不写开户信息
        ws = [w for w in p.res.warnings if "开户信息" not in w and "按本方账号拆成多个账户" not in w]
        out.append({"file": p.filename, "ok": True, "rows": len(p.res.records), "skipped": sk,
                    "warnings": ws[:6], "format": SP.detect_source(p.res.meta.get("headers") or [])})
    return out


STAT_COLS = [("name", "户名"), ("bank", "银行"), ("account", "账号"), ("card", "卡号"), ("currency", "币种"),
             ("first", "起始日期"), ("last", "截止日期"), ("count", "笔数"),
             ("in_count", "收入笔数"), ("in", "收入金额"), ("out_count", "支出笔数"), ("out", "支出金额"),
             ("volume", "交易量（收+支）"), ("net", "净额（收-支）"),
             ("rt_out", "理财证券定期·转出"), ("rt_in", "理财证券定期·转回"), ("rt_detail", "往返明细"),
             ("raw_in", "原始流入（含往返）"), ("raw_out", "原始流出（含往返）"),
             ("opening", "期初余额"), ("closing", "期末余额"), ("max_balance", "最高余额"), ("max_balance_at", "最高余额时间"),
             ("min_balance", "最低余额"), ("cash_in", "存现金额"), ("cash_out", "取现金额"),
             ("self_in", "其中来自所列其他账户"), ("self_out", "其中转往所列其他账户"),
             ("in_ext", "剔除互转后收入"), ("out_ext", "剔除互转后支出")]
_MONEY_KEYS = {"in", "out", "volume", "net", "rt_in", "rt_out", "raw_in", "raw_out", "opening", "closing", "max_balance", "min_balance", "cash_in", "cash_out",
               "self_in", "self_out", "in_ext", "out_ext"}


def stats_xlsx(r: dict) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "账户统计"
    ws.append([t for _, t in STAT_COLS] + ["来源文件"])
    for a in r["accounts"]:
        ws.append([_cell(a[k], k in _MONEY_KEYS) for k, _ in STAT_COLS] + ["、".join(a["files"])])
    t = r["total"]
    ws.append([])
    tr = {**t, "name": "人民币合计", "account": f"{t['accounts']} 个账户", "count": t["count"]}
    ws.append([_cell(tr.get(k, ""), k in _MONEY_KEYS) if k not in ("bank", "card", "currency", "first", "last",
                                                                   "in_count", "out_count", "opening", "max_balance",
                                                                   "max_balance_at", "min_balance", "rt_detail")
               else "" for k, _ in STAT_COLS])
    ws.append([])
    ws.append(["说明：金额为流水原样（两位小数，未取整）；期初余额 = 第一笔交易后余额 − 该笔金额；"
               "收入、支出、交易量不含理财 / 基金 / 证券 / 定期的买入和赎回（同一笔钱反复进出，单列在「理财证券定期」两列），"
               "原始流入流出是全部交易的合计；互转指对方账号是本次所列另一个账户；外币账户单列，不计入人民币合计。"])
    _style(ws, header_row=1, money_cols={i + 1 for i, (k, _) in enumerate(STAT_COLS) if k in _MONEY_KEYS},
           text_cols={3, 4})
    at = [k for k, _ in STAT_COLS]
    paint_flow(ws, 1, None, in_cols=[at.index("in") + 1], out_cols=[at.index("out") + 1])
    if r.get("between"):
        wb2 = wb.create_sheet("账户之间往来")
        wb2.append(["付款人", "付款账户", "收款人", "收款账户", "笔数", "金额", "首次", "末次"])
        for x in r["between"]:
            wb2.append([x["from"], x["from_account"], x["to"], x["to_account"], x["count"], _num(Decimal(x["amount"])),
                        x["first"], x["last"]])
        _style(wb2, money_cols={6}, text_cols={2, 4})
    _files_sheet(wb, r["files"])
    return _save(wb)


# ═══════════════════════════════════════════════════════════
# 二、流水快速清洗
# ═══════════════════════════════════════════════════════════
# 已经放进前面标准列的原始字段，不再重复
_STD_FIELDS = {"tx_date", "tx_time", "tx_type", "amount", "income", "expense", "direction", "balance_after", "counterpart",
               "counterpart_account", "counterpart_card", "own_account", "own_card", "own_name", "own_bank", "currency",
               "success", "payer_name", "payer_account", "payee_name", "payee_account"}
# 清洗时直接不要的原始列（证件类型这类每行一样、看流水用不上的；身份证在说明页）
_CLEAN_SKIP = re.compile(r"证件类型|^币种$|交易是否成功|是否成功|^序号$|^行号$")
_KEEP_GROUPS = ("对方银行", "摘要附言", "网点地点", "商户", "柜员终端", "凭证流水", "对方其他", "类型")

# 要紧的放前面，中间接摘要附言各列，余额跟在金额后面，银行、类型往后放（用户 2026-12-31 定）
CLEAN_HEAD = ["本方户名", "本方账号", "交易时间", "收付", "金额", "余额", "对方户名", "对方账号"]
CLEAN_BACK = ["银行", "交易类型"]


def quick_clean(files: list[tuple[str, bytes]]) -> tuple[bytes, dict]:
    parsed = parse_all(files)
    extra_cols: list[str] = []          # 保留的原始列（按出现先后，同名合并）
    col_vals: dict[str, set] = defaultdict(set)
    recs = []
    file_info = []
    for p in parsed:
        if not p.res:
            continue
        mp = p.res.meta.get("mapping") or {}
        own = {o["account"]: o for o in p.res.meta.get("own_accounts") or []}
        bank = _bank(p)
        keep = []
        for h in p.res.meta.get("headers") or []:
            if is_admin(h) or _CLEAN_SKIP.search(_n(h)) or mp.get(h) in _STD_FIELDS:
                continue
            if group_of(h) in ("户名", "账号", "时间", "金额", "余额", "对方户名", "对方账号"):
                continue
            keep.append(h)
        for r in p.res.records:
            raw = r.get("raw") or {}
            o = own.get(r.get("own_account") or "") or {}
            ex = {}
            for h in keep:
                v = str(raw.get(h, "") or "").strip()
                if v:
                    ex[h] = v
                    col_vals[h].add(v)
            recs.append((r, p.filename, o.get("name") or "", r.get("own_account") or o.get("card") or "",
                         o.get("bank") or bank, ex))
        for h in keep:
            if h not in extra_cols:
                extra_cols.append(h)
        file_info.append(p)
    # 全空的列不要；每行都一样的列放到说明页（备注类的除外，一定留在表里）
    const = {h: next(iter(col_vals[h])) for h in extra_cols if len(col_vals[h]) == 1 and not FL.is_memo(h)
             and sum(1 for x in recs if h in x[5]) == len(recs) and len(recs) > 1}
    cols = [h for h in extra_cols if col_vals[h] and h not in const]
    order = {g: i for i, g in enumerate(_KEEP_GROUPS)}
    cols.sort(key=lambda h: (order.get(group_of(h), 99), extra_cols.index(h)))
    recs.sort(key=lambda x: (x[0]["tx_date"], x[0]["tx_time"] or "", x[1], _row_key(x[0]["row_no"])))

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "清洗后流水"
    memo = [h for h in cols if group_of(h) == "摘要附言"]
    rest = [h for h in cols if h not in memo]
    head = CLEAN_HEAD + memo + CLEAN_BACK + rest + ["来源文件", "原表行号"]
    ws.append(head)
    for r, fn, name, acct, bank, ex in recs:
        amt = r["amount"]
        ws.append([name, acct, _dt(r), "收" if amt > 0 else "付", _num(abs(amt)), _num(r.get("balance_after")),
                   r.get("counterpart") or "", r.get("counterpart_account") or ""] + [ex.get(h, "") for h in memo]
                  + [bank, r.get("tx_type") or ""] + [ex.get(h, "") for h in rest] + [fn, r["row_no"]])
    n0 = len(CLEAN_HEAD)
    n1 = n0 + len(memo)
    money = {5, 6}
    _style(ws, header_row=1, money_cols=money, text_cols={2, 8} | {n1 + len(CLEAN_BACK) + i + 1 for i, h in enumerate(rest)
                                                                 if group_of(h) in ("对方其他", "凭证流水", "柜员终端")},
           wrap_cols={7} | {n0 + i + 1 for i in range(len(memo))}, key_cols=n1, in_out_col=4,
           widths={n0 + i + 1: FL.fit_width(h, "摘要附言", *_measure(ws, n0 + i + 1, 2, ws.max_row), memos=len(memo)) for i, h in enumerate(memo)})
    # 说明页
    info = wb.create_sheet("说明")
    info.append(["项目", "内容"])
    info.append(["整理方式", "各文件的流水合成一张，按交易日期、时间先后排列；金额为流水原样（未取整），收 / 付单列一栏"])
    info.append(["保留的原始列", "、".join(cols) or "（无）"])
    for h, v in const.items():
        info.append([f"每笔都相同：{h}", v])
    dropped = sorted({h for p in file_info for h in p.res.meta.get("headers") or [] if h not in cols and h not in const})
    info.append(["未放进表里的列", "、".join(dropped) + "（已在前面标准列里、全空、或是查询审批类信息）"])
    for p in parsed:
        if p.res:
            sk = "；".join(f"{SP.SKIP_REASONS.get(k, k)} {len(v)} 行" for k, v in p.res.skipped.items() if v)
            info.append([p.filename, f"{len(p.res.records)} 笔" + (f"；跳过 {sk}" if sk else "")
                         + "".join("；" + w for w in p.res.warnings[:4] if "开户信息" not in w and "按本方账号拆成多个账户" not in w)])
        else:
            info.append([p.filename, f"认不出 —— {p.error}"])
    _style(info, header_row=1, wrap_cols={2}, max_width=100)
    summary = {"rows": len(recs), "columns": head, "kept_raw": cols,
               "constant": const, "files": _file_report(parsed),
               "preview": [[(f"{Decimal(str(c.value)):,.2f}" if c.column in money and i and isinstance(c.value, (int, float))
                             else c.value) for c in row]
                           for i, row in enumerate(ws.iter_rows(min_row=1, max_row=min(ws.max_row, 21)))]}
    return _save(wb), summary


# ═══════════════════════════════════════════════════════════
# 三、流水整理（保留原表）
# ═══════════════════════════════════════════════════════════
def _tables(b: bytes, filename: str):
    """文件里每个像流水的工作表：(表名, 表头上方的说明行, 表头, 数据行)。"""
    sheets, _ = SP.read_sheets(b, filename)
    out = []
    for name, df in sheets:
        if df.empty:
            continue
        hr, hits = SP.find_header(df)
        if hr < 0 or hits < 2:
            continue
        if hr >= 1 and SP._is_sub_header(df.iloc[hr].tolist()) and SP._header_score(df.iloc[hr - 1].tolist()) >= 2:
            hr -= 1
        df, hr = SP.merge_two_row_header(df, hr)
        above = [" ".join(x for x in df.iloc[i].tolist() if x) for i in range(hr)]
        headers = [str(h) or f"列{j + 1}" for j, h in enumerate(df.iloc[hr].tolist())]
        seen = defaultdict(int)
        for j, h in enumerate(headers):
            seen[h] += 1
            if seen[h] > 1:
                headers[j] = f"{h}_{seen[h]}"
        data = [list(df.iloc[i].tolist()) for i in range(hr + 1, len(df))]
        data = [r for r in data if [str(x) for x in r] != headers]          # 分页导出重复的表头行
        out.append((name, above, headers, data))
    return out


def tidy_plan(headers: list[str], data: list[list[str]]) -> dict:
    """每列：保留 / 删除（及原因）、所属分组、新顺序。"""
    cols = []
    for j, h in enumerate(headers):
        filled = sum(1 for r in data if j < len(r) and str(r[j]).strip())
        if is_admin(h):
            why = "查询 / 审批信息"
        elif filled == 0:
            why = "整列没有内容"
        else:
            why = ""
        cols.append({"index": j, "header": h, "group": group_of(h), "filled": filled, "drop": why})
    # 列顺序两个软件共用一份规则（flow_layout）：不滑动就能看到要紧的，其余往后放
    keep = [c for c in cols if not c["drop"]]
    val = lambda j: [r[keep[j]["index"]] if keep[j]["index"] < len(r) else "" for r in data]      # noqa: E731
    order, front = FL.tidy_order([c["header"] for c in keep], val, group_of)
    return {"keep": [keep[j] for j in order], "front": front, "drop": [c for c in cols if c["drop"]]}


def _paint_tidy(ws, order: list[dict], res) -> None:
    """整理后流水的金额涂色。有收付、借贷这类列的，哪个字是收、哪个是付以识别结果为准（同一个字两种都有的不用）；没有的看金额正负或收入、支出列。"""
    money = [(k + 1, _n(c["header"])) for k, c in enumerate(order) if c["group"] == "金额"]
    heads = [c["header"] for c in order]
    if FL.SIDE in heads:
        return paint_flow(ws, 1, heads.index(FL.SIDE) + 1, [j for j, _ in money])
    ins = [j for j, h in money if _has(h, "收入", "存入", "贷方")]
    outs = [j for j, h in money if _has(h, "支出", "取出", "借方") and j not in ins]
    if ins and outs:
        return paint_flow(ws, 1, None, in_cols=ins, out_cols=outs)
    for k, c in enumerate(order):
        if c["group"] != "类型" or res is None:
            continue
        sign = defaultdict(set)
        for r in res.records:
            v = str((r.get("raw") or {}).get(c["header"], "") or "").strip()
            if v and r["amount"]:
                sign[v].add(r["amount"] > 0)
        if sign and len(sign) <= 6 and all(len(x) == 1 for x in sign.values()):
            return paint_flow(ws, 1, k + 1, [j for j, _ in money], [v for v, x in sign.items() if True in x] or ["收"],
                              [v for v, x in sign.items() if False in x] or ["付"])
    paint_flow(ws, 1, None, [j for j, _ in money])


def _write_tidy(ws, headers, data, drop_mode: str, sort_time: bool, res=None) -> dict:
    plan = tidy_plan(headers, data)
    order = plan["keep"] + (plan["drop"] if drop_mode == "hide" else [])
    ws.append([c["header"] for c in order])
    tcol = next((k for k, c in enumerate(order) if c["group"] == "时间"), None)
    rows = data
    if sort_time and tcol is not None:
        j = order[tcol]["index"]
        rows = sorted(data, key=lambda r: nice_time(r[j] if j < len(r) else ""))
    money = {k + 1 for k, c in enumerate(order) if c["group"] in ("金额", "余额")}
    marks = []
    for i, r in enumerate(rows, 2):
        marks += [(i, k + 1) for k, c in enumerate(order) if c["index"] < len(r) and isinstance(r[c["index"]], Filled)]
        line = []
        for k, c in enumerate(order):
            v = str(r[c["index"]]) if c["index"] < len(r) else ""
            if c["group"] == "时间":
                v = nice_time(v)
            elif k + 1 in money and as_decimal(v) is not None:
                v = _num(as_decimal(v))
            line.append(v)
        ws.append(line)
    widths, wrap = {}, set()
    memos = sum(c["group"] == "摘要附言" for c in order if not c["drop"])
    for k, c in enumerate(order, 1):
        g = FL.group_for(c["header"], group_of)
        widths[k] = FL.fit_width(c["header"], g, *_measure(ws, k, 2, ws.max_row), memos=memos)
        if g in FL.WRAP:
            wrap.add(k)
    _style(ws, header_row=1, money_cols=money,
           text_cols={k + 1 for k, c in enumerate(order) if c["group"] in ("账号", "对方账号", "凭证流水", "柜员终端", "对方其他")
                      or "证件" in c["header"]},
           wrap_cols=wrap, wrap_only=True, widths=widths,
           hidden_cols={k + 1 for k, c in enumerate(order) if c["drop"]}, key_cols=plan["front"])
    _paint_tidy(ws, order, res)
    if marks:
        from openpyxl.styles import PatternFill
        light = PatternFill("solid", fgColor="FFF2CC")
        for i, j in marks:
            ws.cell(row=i, column=j).fill = light
    return plan


PIVOT_HEAD = ["对方户名", "对方账号", "对方开户行", "转入次数", "转入金额", "转出次数", "转出金额",
              "进出相抵（转入−转出）", "往来次数", "首次", "末次", "说明"]


def counterparty_pivot(res: "SP.ParseResult", known: Optional[Known] = None) -> list[list]:
    """按对手汇总：转入几次、多少，转出几次、多少，进出相抵剩多少。没有对方户名的按摘要分开列（理财、结息、取现……）。"""
    mp = res.meta.get("mapping") or {}
    bank_col = next((h for h, f in mp.items() if f == "cp_bank"), None)
    g: dict[tuple, dict] = {}
    for r in res.records:
        name = (r.get("counterpart") or "").strip()
        acct = split_suffix((r.get("counterpart_account") or "").strip())[0]
        if not name and acct:
            name = known.get(acct, "name")[0] if known else ""
        key = (name, SP._norm_acct(acct)) if (name or acct) else ("", "", (r.get("remark") or r.get("tx_type") or "").strip())
        x = g.setdefault(key, {"name": name or f"（无对方户名）{key[2] if len(key) > 2 else ''}", "acct": acct,
                               "bank": "", "in": Decimal(0), "out": Decimal(0), "nin": 0, "nout": 0,
                               "first": _dt(r), "last": _dt(r), "kinds": set()})
        if bank_col and not x["bank"]:
            x["bank"] = str((r.get("raw") or {}).get(bank_col) or "").strip()
        amt = r["amount"]
        if amt > 0:
            x["in"] += amt
            x["nin"] += 1
        else:
            x["out"] += -amt
            x["nout"] += 1
        x["first"], x["last"] = min(x["first"], _dt(r)), max(x["last"], _dt(r))
        k = FK.round_trip(" ".join(filter(None, [r.get("remark"), r.get("channel"), r.get("tx_type"), name])),
                          acct, int(amt * 100))
        if k:
            x["kinds"].add(FK.NAMES[k])
    rows = sorted(g.values(), key=lambda x: -(x["in"] + x["out"]))
    out = [[x["name"], x["acct"], x["bank"], x["nin"], _num(x["in"]), x["nout"], _num(x["out"]), _num(x["in"] - x["out"]),
            x["nin"] + x["nout"], x["first"], x["last"],
            ("、".join(sorted(x["kinds"])) + "往返（同一笔钱反复进出）") if x["kinds"] else ""] for x in rows]
    tin, tout = sum((x["in"] for x in rows), Decimal(0)), sum((x["out"] for x in rows), Decimal(0))
    out.append([f"合计（{len(rows)} 个对手）", "", "", sum(x["nin"] for x in rows), _num(tin),
                sum(x["nout"] for x in rows), _num(tout), _num(tin - tout), len(res.records), "", "", ""])
    return out


def _free_title(wb, want: str) -> str:
    t, k = want[:31], 1
    while t in wb.sheetnames:
        k += 1
        t = f"{want[:28]}{k}"
    return t


OWN_NAME, OWN_ACCT, OWN_CARD, OWN_FROM = "本方户名", "本方账号", "本方卡号", "账号来源"
_CARD_NO = re.compile(r"(?:6[02]\d{14,17}|9558\d{15})")
_ID_LIKE = re.compile(r"\d{6}(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{4}")      # 身份证号的样子，不当卡号


def _card_in_name(fname: str) -> str:
    """文件名里写的卡号（校验位要对、只有一个）；没有返回空。"""
    def luhn(n: str) -> bool:
        ds = [int(c) for c in reversed(n)]
        return sum(ds[0::2] + [sum(divmod(2 * d, 10)) for d in ds[1::2]]) % 10 == 0
    stem = re.sub(r"(?:对方|对手)\D{0,4}\d+", " ", fname.replace("\\", "/").split("/")[-1])
    got = {x for x in re.findall(r"(?<!\d)\d{16,19}(?!\d)", stem)
           if _CARD_NO.fullmatch(x) and luhn(x) and not _ID_LIKE.fullmatch(x)}
    return got.pop() if len(got) == 1 else ""


def _with_own(tables: list, b: bytes, fname: str) -> list:
    """整理页补上本方户名、账号、卡号，否则看不出是哪张卡的流水。

    「查询卡号」「查询账号」当查询信息去掉了，写在表头上面、另一张账户信息表、文件名里的号码也带不过来。
    依次从这些地方找；几个账户说不准是哪个的不填。原表已有本方号码列的不加。"""
    out, whole = [], None
    for sname, above, headers, data in tables:
        try:
            if any(h in headers for h in (OWN_NAME, OWN_ACCT, OWN_CARD, OWN_FROM)) or \
                    any(c["group"] == "账号" for c in tidy_plan(headers, data)["keep"]):
                raise LookupError                       # 已经有了
            res = SP.parse_statement(b, fname, {"sheet": sname})
            if not res.records:
                raise LookupError                       # 不是流水表
            n, new = len(data), []
            for h, f in (res.meta.get("mapping") or {}).items():
                if f in ("own_account", "own_card") and h in headers:
                    j = headers.index(h)
                    title = OWN_CARD if f == "own_card" or ("卡" in h and "账" not in h) else OWN_ACCT
                    vals = [str(r[j]).strip() if j < len(r) else "" for r in data]
                    if any(vals) and title not in [t for t, _ in new]:
                        new.append((title, vals))
            if not new:
                head = {k: (v.get("value") if isinstance(v, dict) else v) or ""
                        for k, v in (res.meta.get("opening_header") or {}).items()}
                why = "表头上方"
                if not (head.get("account_no") or head.get("card_no")):
                    whole = whole or SP.parse_statement(b, fname)
                    recs = {(r.get("account_no") or "", r.get("card_no") or "", r.get("open_name") or "")
                            for r in whole.meta.get("opening_records") or [] if r.get("account_no") or r.get("card_no")}
                    if len(recs) == 1:
                        a, c, nm = recs.pop()
                        head, why = {"account_no": a, "card_no": c, "open_name": nm}, "同一文件的账户信息表"
                    elif recs:
                        raise LookupError               # 几个账户，说不准
                    else:
                        head, why = {"card_no": _card_in_name(fname)}, "文件名"
                new = [(t, [str(head[k]).strip()] * n) for t, k in
                       ((OWN_NAME, "open_name"), (OWN_ACCT, "account_no"), (OWN_CARD, "card_no")) if head.get(k)]
                if any(t in (OWN_ACCT, OWN_CARD) for t, _ in new):
                    new.append((OWN_FROM, [why] * n))
                else:
                    new = []
                if any(c["group"] == "户名" for c in tidy_plan(headers, data)["keep"]):
                    new = [x for x in new if x[0] != OWN_NAME]
            if new:
                w = len(headers)
                data = [list(r) + [""] * (w - len(r)) + [v[i] for _, v in new] for i, r in enumerate(data)]
                headers = headers + [t for t, _ in new]
        except Exception:  # noqa: BLE001 —— 补不出来不影响整理
            pass
        out.append((sname, above, headers, data))
    return out


class Filled(str):
    """补出来的值：写进整理页时标底色。"""


NOTE_COL, FX_COL = "补全说明", "账号币种"
# 有这些列的不是流水：强制措施、共有权、账户信息
_NOT_FLOW = {_n(x) for x in ("措施序号", "权利序号", "子账户序号", "冻结开始日", "开户网点", "账户状态", "销户日期")}


def _fill_known(tables: list, parsed: dict, known: Known) -> list:
    """整理页的号码去掉平台挂的币种后缀；空着的本方户名、账号、卡号、对方户名、对方开户行用已知内容补，末尾写明补了什么、依据哪里。"""
    out = []
    for sname, above, headers, data in tables:
        res = parsed.get(sname)
        if res is None or NOTE_COL in headers:
            out.append((sname, above, headers, data))
            continue
        col: dict[str, int] = {}
        for h, f in (res.meta.get("mapping") or {}).items():
            if h in headers:
                col.setdefault(f, headers.index(h))
        for f, h in (("own_name", OWN_NAME), ("own_account", OWN_ACCT), ("own_card", OWN_CARD)):
            if h in headers:
                col[f] = headers.index(h)
        # 原表只有卡号一列的：别处写明了是谁、哪个账号，就加上这一列
        for f, title, item, by in (("own_name", OWN_NAME, "name", ("own_account", "own_card")), ("own_account", OWN_ACCT, "account", ("own_card",))):
            srcs = [col[b] for b in by if b in col]
            if f not in col and any(known.get(str(r[j]), item)[0] for r in data for j in srcs if j < len(r)):
                data = [list(r) + [""] * (len(headers) - len(r)) + [""] for r in data]
                headers = headers + [title]
                col[f] = len(headers) - 1
        nums = [col[f] for f in ("own_account", "own_card", "counterpart_account", "counterpart_card") if f in col]
        w, rows, notes, curs = len(headers), [], [], []
        for r in data:
            r = list(r) + [""] * (w - len(r))
            cur = ""
            for j in nums:
                base, c = split_suffix(str(r[j]))
                if c:
                    r[j] = type(r[j])(base) if isinstance(r[j], str) else base
                    cur = cur or ("" if c == "CNY" else c)
            note = []

            def fill(f, label, by, item):
                j = col.get(f)
                if j is None or str(r[j]).strip():
                    return
                for b in by:
                    if b in col and str(r[col[b]]).strip():
                        v, why = known.get(str(r[col[b]]), item)
                        if v:
                            r[j] = Filled(split_suffix(v)[0] if item in ("account", "card") else v)
                            note.append(f"{label}：{why}")
                            return
            if any(str(x).strip() for x in r):
                fill("own_account", "本方账号", ("own_card",), "account")
                fill("own_card", "本方卡号", ("own_account",), "card")
                fill("own_name", "本方户名", ("own_account", "own_card"), "name")
                fill("counterpart", "对方户名", ("counterpart_account", "counterpart_card"), "name")
                fill("cp_bank", "对方开户行", ("counterpart_account", "counterpart_card"), "bank")
            rows.append(r)
            notes.append("；".join(note))
            curs.append(cur)
        for title, vals in ((FX_COL, curs), (NOTE_COL, notes)):
            if any(vals):
                headers = headers + [title]
                rows = [r + [v] for r, v in zip(rows, vals)]
        out.append((sname, above, headers, rows))
    return out


def tidy_one(fname: str, b: bytes, drop_mode: str = "delete", sort_time: bool = False,
             known: Optional[Known] = None, on_book: Optional[Callable] = None, on_tables: Optional[Callable] = None) -> tuple[Optional[bytes], list[dict]]:
    """一份流水 → 原文件（原工作表原样保留）+「整理后流水」+「对手透视」。
    xlsx 在原文件上加工作表；xls / csv / 网页表格转成 xlsx，原内容放「原始流水」。"""
    from openpyxl import Workbook, load_workbook
    tables = _tables(b, fname)
    if on_tables is not None:
        tables = on_tables(tables)
    if not tables:
        return None, [{"file": fname, "ok": False, "error": "没有认出流水表头"}]
    # 只整理认出交易的表：强制措施、共有权、账户信息这些原表留着，不另建整理页
    parsed = {}
    for t in tables:
        try:
            r = SP.parse_statement(b, fname, {"sheet": t[0]})
        except ValueError:
            continue
        if r.records and (on_tables is not None or not any(_n(h) in _NOT_FLOW for h in t[2])):
            parsed[t[0]] = r
    tables = [t for t in tables if t[0] in parsed]
    if not tables:
        return None, [{"file": fname, "ok": False, "error": "没有认出交易记录"}]
    if known is None:
        known = Known()
        known.add_parsed(SP.parse_statement(b, fname))
    if on_tables is None:
        tables = _fill_known(_with_own(tables, b, fname), parsed, known)
    wb = None
    if b[:4] == b"PK\x03\x04":
        try:
            wb = load_workbook(io.BytesIO(b))
        except Exception:  # noqa: BLE001 —— 打不开就按转换处理
            wb = None
    converted = wb is None
    if converted:
        wb = Workbook()
        wb.remove(wb.active)
        sheets, _ = SP.read_sheets(b, fname)
        for sname, df in sheets:
            ws = wb.create_sheet(_free_title(wb, "原始流水" if len(sheets) == 1 else f"原始-{sname}"))
            for row in df.itertuples(index=False):
                ws.append(list(row))
    report = []
    first_new = None
    for sname, above, headers, data in tables:
        suffix = "" if len(tables) == 1 else f"-{sname}"
        ws = wb.create_sheet(_free_title(wb, f"整理后流水{suffix}"))
        first_new = first_new or ws.title
        plan = _write_tidy(ws, headers, data, drop_mode, sort_time, parsed[sname])
        piv_title, piv_n = None, 0
        try:
            res = parsed[sname]
            if res.records:
                pv = wb.create_sheet(_free_title(wb, f"对手透视{suffix}"))
                pv.append(PIVOT_HEAD)
                rows = counterparty_pivot(res, known)
                for r in rows:
                    pv.append(r)
                _style(pv, money_cols={5, 7, 8}, text_cols={2}, wrap_cols={12}, max_width=40)
                from openpyxl.styles import Alignment, Font
                for row in pv.iter_rows(min_row=2):
                    for j in (3, 5, 8):          # 次数列居中，别贴着旁边的金额 / 日期
                        row[j].alignment = Alignment(horizontal="center", vertical="top")
                for c in pv[pv.max_row]:
                    c.font = Font(bold=True)
                piv_title, piv_n = pv.title, len(rows) - 1
        except Exception:  # noqa: BLE001 —— 透视做不出来不影响整理
            pass
        report.append({"file": fname, "ok": True, "sheet": ws.title, "rows": len(data), "pivot": piv_title,
                       "pivot_rows": piv_n, "converted": converted, "original_sheets": [n for n in wb.sheetnames
                                                                                       if not n.startswith(("整理后流水", "对手透视"))],
                       "front": [c["header"] for c in plan["keep"][:plan["front"]]],
                       "back": [c["header"] for c in plan["keep"][plan["front"]:]],
                       "dropped": [{"header": c["header"], "why": c["drop"]} for c in plan["drop"]],
                       "mode": drop_mode})
    if first_new:
        wb.active = wb.sheetnames.index(first_new)
        for w in wb.worksheets:
            w.sheet_view.tabSelected = w.title == first_new
    if on_book is not None:
        on_book(wb)
    return _save(wb), report


def _out_name(fname: str) -> str:
    base = re.sub(r"\.(xlsx|xlsm|xls|csv|txt|htm|html|et)$", "", fname, flags=re.I)
    base = re.sub("_软件整理$", "", base)
    return f"{base}_软件整理.xlsx"


def tidy(files: list[tuple[str, bytes]], drop_mode: str = "delete", sort_time: bool = False) -> tuple[bytes, dict]:
    """每份文件一个结果：原文件 + 整理后流水 + 对手透视。一份直接给 xlsx，多份打成 zip。"""
    import zipfile
    outs, report = [], []
    known = Known()                     # 一起整理的几份互相补：前面只有账号、后面写了户名的
    for fname, b in files:
        try:
            known.add_parsed(SP.parse_statement(b, fname), fname.split("/")[-1])
        except Exception:  # noqa: BLE001 —— 认不出的下面会报
            pass
    for fname, b in files:
        try:
            body, rep = tidy_one(fname, b, drop_mode, sort_time, known)
        except Exception as e:  # noqa: BLE001
            body, rep = None, [{"file": fname, "ok": False, "error": str(e)[:200]}]
        report += rep
        if body:
            outs.append((_out_name(fname.split("/")[-1]), body))
    if not outs:
        raise ValueError("所有文件都没有认出流水表：" + "；".join(f"{r['file']}：{r['error']}" for r in report))
    if len(outs) == 1:
        return outs[0][1], {"files": report, "zip": False, "out_name": outs[0][0]}
    buf = io.BytesIO()
    seen = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, body in outs:
            k, nn = 1, n
            while nn in seen:
                k += 1
                nn = n.replace("_软件整理.xlsx", f"_{k}_软件整理.xlsx")
            seen.add(nn)
            z.writestr(nn, body)
    return buf.getvalue(), {"files": report, "zip": True}


def _sheet_title(fname: str, sname: str, n: int, used: set) -> str:
    base = re.sub(r"\.(xlsx|xls|csv|txt|htm|html|et)$", "", fname, flags=re.I)
    t = base if n == 1 else f"{base}-{sname}"
    t = re.sub(r"[\[\]:*?/\\]", "_", t)[:28] or "流水"
    k, out = 1, t
    while out in used:
        k += 1
        out = f"{t[:25]}_{k}"
    used.add(out)
    return out


# ═══════════════════════════════════════════════════════════
# Excel 样式
# ═══════════════════════════════════════════════════════════
def _num(d) -> object:
    """Decimal → Excel 数字单元格（两位小数显示；值本身不取整）。"""
    if d is None or d == "":
        return ""
    d = Decimal(str(d))
    return int(d) if d == d.to_integral_value() and abs(d) < 10 ** 15 else float(d)


def _cell(v, money: bool):
    if money and v not in ("", None):
        return _num(Decimal(v))
    return v


IN_COLOR, OUT_COLOR = "C00000", "00703C"          # 收款红、支出绿（用户 2026-12-31 定；界面 index.css 的 money-in / money-out 同一套）
LINE_H = 15
MONEY_FMT = "#,##0.00_ "          # 右边留一点空，不贴着后面的户名


def paint_flow(ws, header_row: int, side_col: Optional[int], money_cols=(), words_in=("收",), words_out=("付",),
               in_cols=(), out_cols=()) -> None:
    """收款红、支出绿：用条件格式，几十万行也不慢，排序、筛选后仍然对。公式里都带 ="收" 或 ="付"，重做时靠它认出是软件加的。
    有收付（借贷）一列的按那一列；没有的，side_col 传 None，按金额正负。
    收入、支出各占一列的，列号放 in_cols / out_cols。"""
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter as L
    first, last = header_row + 1, max(ws.max_row, header_row + 1)
    esc = lambda w: str(w).replace('"', '""')      # noqa: E731
    for words, mark, rgb, sign in ((words_in, "收", IN_COLOR, ">0"), (words_out, "付", OUT_COLOR, "<0")):
        for j in sorted({side_col, *money_cols} - {None}):
            if side_col:
                every = [mark] + [w for w in words if w != mark]
                f = "OR(" + ",".join(f'${L(side_col)}{first}="{esc(w)}"' for w in every) + ")"
            else:
                f = f'AND(ISNUMBER({L(j)}{first}),{L(j)}{first}{sign},"{mark}"="{mark}")'
            ws.conditional_formatting.add(f"{L(j)}{first}:{L(j)}{last}", FormulaRule(formula=[f], font=Font(color=rgb)))
    for cols, mark, rgb in ((in_cols, "收", IN_COLOR), (out_cols, "付", OUT_COLOR)):
        for j in sorted(cols):
            ws.conditional_formatting.add(f"{L(j)}{first}:{L(j)}{last}", FormulaRule(
                formula=[f'AND(ISNUMBER({L(j)}{first}),"{mark}"="{mark}")'], font=Font(color=rgb)))


def _measure(ws, j: int, first: int, last: int) -> tuple[int, int]:
    """一列内容有多宽 →（数字最宽, 文字最宽）。"""
    num = txt = 0
    for (v,) in ws.iter_rows(min_row=first, max_row=last, min_col=j, max_col=j, values_only=True):
        if v is None or v == "":
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            num = max(num, len(f"{v:,.2f}"))
        elif len(str(v)) * 2 > txt:
            txt = max(txt, _w(str(v)))
    return num, txt


def _style(ws, header_row: int = 1, money_cols: set = frozenset(), text_cols: set = frozenset(),
           wrap_cols: set = frozenset(), hidden_cols: set = frozenset(), key_cols: int = 0,
           in_out_col: Optional[int] = None, max_width: int = 46, widths: Optional[dict] = None,
           wrap_only: bool = False) -> None:
    """列宽按内容定，表头长就折行；放不下的文字换行，行高跟着内容走。widths：{列号: 宽}，已经定好的照用；
    wrap_only：只有 wrap_cols 换行，别的列放不下就截住，不把行撑高。"""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    thin = Side(style="thin", color="D0D7E2")
    head_fill = PatternFill("solid", fgColor="DCE6F1")
    key_fill = PatternFill("solid", fgColor="C5D9F1")
    ncol, last = ws.max_column, ws.max_row
    wide: dict[int, int] = {}
    long_cols = set()                    # 有内容放不下的列，才逐格看要不要换行
    for j in range(1, ncol + 1):
        letter = get_column_letter(j)
        num, txt = _measure(ws, j, header_row + 1, last)
        w = (widths or {}).get(j)
        if w is None:
            body = max(num + 2 if num else 0, txt + 2 if txt else 0, FL.fit_width(str(ws.cell(header_row, j).value or ""), "", 0, 0))
            w = max(min(body, 34 if j in wrap_cols else max_width), num + 2 if num else 0)
        wide[j] = w
        if txt > w - 1 and j not in hidden_cols and (j in wrap_cols or not wrap_only):
            long_cols.add(j)
        ws.column_dimensions[letter].width = w
        if j in hidden_cols:
            ws.column_dimensions[letter].hidden = True
    head_lines = 1
    for c in ws[header_row]:
        c.font = Font(bold=True)
        c.fill = key_fill if c.column <= key_cols else head_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        if c.value and c.column not in hidden_cols:
            head_lines = max(head_lines, min(4, FL.lines(c.value, wide[c.column])))
    ws.row_dimensions[header_row].height = max(30, LINE_H * head_lines + 6)
    # 几万行的流水逐格加边框、对齐要好几分钟:前 2000 行完整排版,后面只设金额 / 文本格式和换行
    full_to = min(last, header_row + 2000)
    if last > full_to:
        fmt_cols = sorted(money_cols | text_cols)
        for j in fmt_cols:
            fmt = MONEY_FMT if j in money_cols else "@"
            for (c,) in ws.iter_rows(min_row=full_to + 1, max_row=last, min_col=j, max_col=j):
                if j in text_cols or isinstance(c.value, (int, float)):
                    c.number_format = fmt
    top, wrap = Alignment(vertical="top"), Alignment(wrap_text=True, vertical="top")
    hair = Border(bottom=Side(style="hair", color="E0E0E0"))
    lines: dict[int, int] = {}
    for j in sorted(long_cols - set(money_cols)):
        for (c,) in ws.iter_rows(min_row=header_row + 1, max_row=last, min_col=j, max_col=j):
            v = c.value
            if v is None or len(str(v)) * 2 <= wide[j] - 1:
                continue
            n = FL.lines(v, wide[j])
            if n > 1:
                c.alignment = wrap
                lines[c.row] = max(lines.get(c.row, 1), min(FL.MAX_LINES, n))
    for row in ws.iter_rows(min_row=header_row + 1, max_row=full_to):
        for c in row:
            j = c.column
            if j in money_cols and isinstance(c.value, (int, float)):
                c.number_format = MONEY_FMT
            elif j in text_cols:
                c.number_format = "@"
            if not c.alignment.wrap_text:
                c.alignment = top
            c.border = hair
        ws.row_dimensions[row[0].row].height = LINE_H * lines.get(row[0].row, 1) + 4
    for r, n in lines.items():
        if r > full_to:
            ws.row_dimensions[r].height = LINE_H * n + 4
    if in_out_col:
        paint_flow(ws, header_row, in_out_col, {in_out_col + 1} & set(money_cols))
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)          # 只冻结首行，左边的列不冻结（用户 2026-12-31 定）
    ws.page_setup.orientation = "landscape"          # 打印：横向，每页都带表头
    ws.print_title_rows = f"{header_row}:{header_row}"
    if last > header_row:
        ws.auto_filter.ref = f"A{header_row}:{get_column_letter(ncol)}{last}"


def _files_sheet(wb, files: list[dict]) -> None:
    ws = wb.create_sheet("文件情况")
    ws.append(["文件", "结果", "说明"])
    for f in files:
        if f["ok"]:
            sk = "；".join(f"{k} {v} 行" for k, v in f["skipped"].items())
            ws.append([f["file"], f"{f['rows']} 笔", "；".join(filter(None, [f.get("format"), sk and f"跳过 {sk}"] + f["warnings"]))])
        else:
            ws.append([f["file"], "认不出", f["error"]])
    _style(ws, wrap_cols={3}, max_width=90)


def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
