# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""同一账户由两个平台（两份文件）各反馈一份：认出同一笔、合成一笔。入库和文件分类软件的流水整理共用，不碰数据库。

记录用 statement_parser 的记录（tx_date、tx_time、amount、balance_after、counterpart、counterpart_account、channel、
remark、tx_type、raw、row_no），另加 src = 来源文件名。

- 认同一笔：同一天、同金额同方向，再看流水号 → 余额 → 对方账号 / 时刻。一笔只抵一笔，同一份文件里的两笔互不相抵。
- 拿不准的不合并，配成「可能是同一笔」交给人看。
- 合并只补空；写法有简有全的取全的；真不一致的两边都留，注明各自来自哪份。主值按内容选，不看谁先导入。
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date as _date
from functools import lru_cache
from typing import Iterable, Optional

from .acct_norm import norm_acct

FIELDS = {"tx_time": "时刻", "balance_after": "余额", "counterpart": "对方户名", "counterpart_account": "对方账号",
          "channel": "渠道", "remark": "摘要备注"}
NOTE, CLASH = "合并说明", "两份不一致"
_BLANK = {"", "-", "--", "—", "/", "\\", "空", "无", "null", "none", "nan", "n/a", "na", "未知", "不详"}
# 不算信息的列：序号、查询条件、来源标注，以及已经整理成标准字段的日期、金额、方向
_NOISE = re.compile(r"序号|^编号$|查询|来源文件|原表|页码|行号|日期|时间|时刻|金额|余额|发生额|借贷|收付标|收支|进出|币种|币别|反馈|补全说明|"
                    r"合并说明|两份不一致|可能是同一笔|^[a-z_]+$")
_OWN = re.compile(r"^(本方|我方|查询|主体|客户|开户|账户|账号|帐号|卡号|户名|交易卡号|交易账号|交易户名|证件)")
_SENSITIVE = re.compile(r"户名|姓名|名称|账号|帐号|卡号|证件|身份证|电话|手机|网点|机构")
_ORG = re.compile(r"公司|商行|商店|超市|中心|银行|支行|分行|医院|学校|酒店|饭店|工厂|集团|合作社|事务所|经营部")
_SERIAL = re.compile(r"流水号|交易单号|交易参考号|交易唯一")


@lru_cache(maxsize=4096)
def _kind(col: str) -> tuple[bool, bool, bool, bool]:
    c = str(col)
    return bool(_NOISE.search(c)), bool(_OWN.search(c)), bool(_SENSITIVE.search(c)), bool(_SERIAL.search(c)) and "任务" not in c


@lru_cache(maxsize=300_000)
def _canon(s: str) -> str:
    """只为比较：全半角、空格、千分位、日期写法不算差别。"""
    t = re.sub(r"\s+", "", unicodedata.normalize("NFKC", s)).strip().lower()
    if t in _BLANK:
        return ""
    if re.fullmatch(r"[+-]?[\d,]*\.?\d+", t) and ("," in t or "." in t):
        t = t.replace(",", "").lstrip("+")
        return (t.rstrip("0").rstrip(".") if "." in t else t) or "0"
    if re.match(r"\d{4}[-/.年]\d", t):
        return re.sub(r"\D", "", t)
    return t


def canon(v) -> str:
    return "" if v is None else _canon(v if isinstance(v, str) else str(v))


@lru_cache(maxsize=100_000)
def _parts(x: str) -> str:
    return re.sub(r"[\s,，.。;；、:：|/\\\-_()（）\[\]【】]+", "|", f"|{x}|")


def says(short, long) -> bool:
    """long 里已经有 short 这句话：整句一样，或按标点、空格断开后是完整的一段。「3月」不算在「13月」里。"""
    return canon(short) == canon(long) or _parts(str(short or "")) in _parts(str(long or ""))


def _cents(v) -> Optional[int]:
    return None if v is None or v == "" else int(round(float(v) * 100))


@lru_cache(maxsize=100_000)
def _secs(t: str) -> Optional[tuple[int, bool]]:
    """→ (秒数, 有没有写到秒)；没写时刻、00:00:00 返回 None。"""
    d = re.findall(r"\d+", t or "")
    if len(d) == 1 and len(d[0]) in (4, 6):
        d = [d[0][i:i + 2] for i in range(0, len(d[0]), 2)]
    if len(d) < 2:
        return None
    h, m, s = int(d[0]), int(d[1]), int(d[2]) if len(d) > 2 else 0
    return None if not (h or m or s) else (h * 3600 + m * 60 + s, len(d) > 2)


def _gap(a, b) -> Optional[int]:
    """两边时刻差几秒；按写得短的那个比（10:15 和 10:15:30 算一样）；有一边没写返回 None。"""
    if a is None or b is None:
        return None
    if a[1] and b[1]:
        return abs(a[0] - b[0])
    return abs(a[0] // 60 - b[0] // 60) * 60


def _mask_fit(a: str, b: str) -> bool:
    if "*" not in a and "*" not in b:
        return a == b
    if "*" in a and "*" in b:
        return len(a) == len(b) and all(x == y or "*" in (x, y) for x, y in zip(a, b))
    m, full = (a, b) if "*" in a else (b, a)
    parts = re.split(r"\*+", m)
    head, tail = parts[0], parts[-1]
    return bool(head or tail) and len(full) >= len(head) + len(tail) and full.startswith(head) and full.endswith(tail)


def same_name(a: str, b: str) -> bool:
    """户名写法一致：相同、打码、带括号的附注、较长名称的简写。「张三」和「张三丰」不算。"""
    x, y = canon(a), canon(b)
    if not x or not y or _mask_fit(x, y):
        return True
    x, y = (re.sub(r"[（(].*?[)）]|[^\w*]", "", z) for z in (x, y))
    if _mask_fit(x, y):
        return True
    s, l = sorted((x, y), key=len)
    return s in l and (len(s) >= 4 or len(s) == 3 and bool(_ORG.search(l)))


def same_number(a: str, b: str) -> bool:
    x, y = norm_acct(a or ""), norm_acct(b or "")
    return not x or not y or _mask_fit(x, y)


class _K:
    """比对用的一行：先算好，免得反复算。"""
    __slots__ = ("i", "bucket", "bal", "t", "acct", "name", "ser", "src", "sort")

    def __init__(self, i: int, r: dict, serial_ok) -> None:
        self.i, self.src = i, r.get("src") or ""
        self.bucket = ((r.get("tx_date") or "")[:10], _cents(r["amount"]))
        self.bal, self.t = _cents(r.get("balance_after")), _secs(r.get("tx_time") or "")
        a = norm_acct(r.get("counterpart_account") or "")
        self.acct, self.name = (a if len(a) >= 6 else ""), canon(r.get("counterpart"))
        self.ser = frozenset(x for x in serials(r) if serial_ok(x))
        self.sort = (self.t[0] if self.t else -1, -1 if self.bal is None else self.bal, self.acct, self.name, canon(r.get("remark")))


def serials(r: dict) -> set[str]:
    out = set()
    for k, v in (r.get("raw") or {}).items():
        if _kind(k)[3]:
            c = canon(v)
            if len(c) >= 6 and len(set(c)) > 1:
                out.add(c)
    return out


def _serial_ok(rows: list[dict]):
    n = Counter(x for r in rows for x in serials(r))        # 一份里大量重复的编号（柜员号、批次号）不能用
    return lambda x: n[x] <= 5


def _judge(a: _K, b: _K) -> Optional[tuple]:
    """→ (把握顺序, 时刻差) 是同一笔；("maybe",) 拿不准，("balance",) 余额也相同但对方不同；None 不是。日期和金额已经相同。"""
    if a.ser and b.ser and a.ser & b.ser:
        return 0, 0
    gap = _gap(a.t, b.t)
    acct_clash = bool(a.acct and b.acct) and not _mask_fit(a.acct, b.acct)
    name_clash = bool(a.name and b.name) and not same_name(a.name, b.name)
    if a.bal is not None and b.bal is not None:
        if a.bal != b.bal:
            return None
        if gap == 0:
            return 1, 0
        clash = acct_clash or (name_clash and not (a.acct and b.acct))
        if not clash:
            return 2, gap or 0
        if gap is None:
            return ("balance",)
        return (3, gap) if gap <= 300 else None
    if gap is not None and gap > 60 or acct_clash:
        return None
    if a.acct and b.acct:
        return 4, gap or 0
    if name_clash:
        return None
    if gap == 0 and a.t[1] and b.t[1]:
        return 5, 0
    return ("maybe",)


def match(xs: list[dict], ys: list[dict]) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """两份记录配对 → (同一笔 [(x 下标, y 下标)], 可能是同一笔 [...])。都是一对一。

    余额都对得上、只是对方写得不同的，偶尔一两笔拿不准；有 3 笔以上（余额各不相同）就是两家写法不同，算同一笔，对方不一致由 merge 标出。
    """
    ok_x, ok_y = _serial_ok(xs), _serial_ok(ys)
    left: dict = defaultdict(list)
    for i, r in enumerate(xs):
        k = _K(i, r, ok_x)
        left[k.bucket].append(k)
    right: dict = defaultdict(list)
    for j, r in enumerate(ys):
        k = _K(j, r, ok_y)
        if k.bucket in left:
            right[k.bucket].append(k)
    same, maybe, by_bal = [], [], []
    for b, rs in right.items():
        ls = left[b]
        if len(ls) * len(rs) > 10_000:                      # 同一天上百笔同额：先把逐项都相同的配掉
            ls, rs = _exact(ls, rs, same)
        sure, unsure = [], []
        for x in ls:
            for y in rs:
                v = _judge(x, y)
                if v is None:
                    continue
                key = tuple(sorted((x.sort, y.sort)))
                if len(v) == 2:
                    sure.append((v, key, x.i, y.i))
                elif not (x.src and x.src == y.src):
                    unsure.append((v[0] != "balance", key, x.i, y.i, x.bal))
        ux, uy = set(), set()
        for _, _, i, j in sorted(sure):
            if i not in ux and j not in uy:
                ux.add(i)
                uy.add(j)
                same.append((i, j))
        for other, _, i, j, bal in sorted(unsure):
            if i not in ux and j not in uy:
                ux.add(i)
                uy.add(j)
                (maybe if other else by_bal).append((i, j) if other else (i, j, bal))
    (same if len({b for *_, b in by_bal}) >= 3 else maybe).extend((i, j) for i, j, _ in by_bal)
    return same, maybe


def _exact(ls: list, rs: list, same: list) -> tuple[list, list]:
    at: dict = defaultdict(list)
    for y in rs:
        at[(y.t and y.t[0], y.bal, y.acct)].append(y)
    rest, used = [], set()
    for x in ls:
        c = at.get((x.t and x.t[0], x.bal, x.acct)) if (x.t or x.bal is not None) else None
        if c:
            y = c.pop(0)
            used.add(y.i)
            same.append((x.i, y.i))
        else:
            rest.append(x)
    return rest, [y for y in rs if y.i not in used]


# ── 合成一笔 ──────────────────────────────────────────────

def _info(r: dict) -> dict[str, str]:
    """这一行原表里算得上信息的列 → 比较用的值。"""
    return {k: c for k, v in (r.get("raw") or {}).items() if not _kind(k)[0] and (c := canon(v))}


def _present(r: dict, f: str) -> bool:
    v = r.get(f)
    if f == "tx_time":
        return _secs(v or "") is not None
    return v is not None if f == "balance_after" else bool(canon(v))


def _values(r: dict) -> set[str]:
    out = {canon(v) for v in (r.get("raw") or {}).values()} | {canon(r.get(f)) for f in FIELDS}
    return (out | {norm_acct(r.get("counterpart_account") or "").lower()}) - {""}


def extra(a: dict, b: dict) -> list[str]:
    """b 比 a 多出（或写得不一样）的列名；空 = a 完全包含 b。"""
    out = []
    for f, label in FIELDS.items():
        if not _present(b, f):
            continue
        x, y = a.get(f), b.get(f)
        if f == "balance_after":
            hit = _cents(x) == _cents(y)
        elif f == "tx_time":
            p, q = _secs(x or ""), _secs(y or "")
            hit = p is not None and _gap(p, q) == 0 and (p[1] or not q[1])
        elif f == "counterpart_account":
            p, q = norm_acct(x or ""), norm_acct(y or "")
            hit = bool(p) and _mask_fit(p, q) and p.count("*") <= q.count("*")
        else:
            hit = canon(y) in canon(x)
        if not hit:
            out.append(label)
    have, text = _values(a), canon(a.get("remark"))
    return out + [k for k, c in _info(b).items() if c not in have and c not in text and norm_acct(c).lower() not in have]


def covers(a: dict, b: dict) -> bool:
    return not extra(a, b)


def contains(xs: list[dict], ys: list[dict]) -> tuple[bool, dict]:
    """xs 这份是不是完全包含 ys 这份 → (是否, {"missing": ys 里 xs 没有的笔数, "columns": {多出来的列: 笔数}})。"""
    same, _ = match(xs, ys)
    cols: Counter = Counter(c for i, j in same for c in extra(xs[i], ys[j]))
    miss = len(ys) - len(same)
    return not miss and not cols, {"missing": miss, "columns": dict(cols)}


def _rank(r: dict) -> tuple:
    return -sum(_present(r, f) for f in FIELDS), -len(_info(r)), tuple(str(canon(r.get(f))) for f in FIELDS), str(sorted(_info(r).items())), r.get("src") or ""


def _pick(f: str, vals: list[tuple]) -> tuple:
    """[(值, 来源)]（主的在前）→ (选中的, 来源, 是否不一致)。"""
    best, src = vals[0]
    clash = False
    for v, s in vals[1:]:
        if f == "balance_after":
            clash |= _cents(v) != _cents(best)
        elif f == "tx_time":
            p, q = _secs(best), _secs(v)
            if _gap(p, q) == 0:
                if q[1] and not p[1]:
                    best, src = v, s
            elif _gap(p, q) > 300:                           # 两个平台差几秒几分钟是记账先后，不提醒
                clash = True
        elif f in ("counterpart", "counterpart_account"):
            num = f == "counterpart_account"
            if (same_number if num else same_name)(best, v):
                x, y = (norm_acct(best), norm_acct(v)) if num else (canon(best), canon(v))
                if (y.count("*"), -len(y)) < (x.count("*"), -len(x)):
                    best, src = v, s
            else:
                clash = True
    return best, src, clash


def merge(versions: Iterable[dict]) -> dict:
    """同一笔的几份写法合成一笔。结果与传入先后无关。

    → {record, filled: [{field, value, src}], clashes: [{field, values: [{value, src}]}], others: {来源: {原列名: 值}}}
    record["raw"] 是主的那份的原表各列，另一份多出来的列接在后面，并写明「合并说明」「两份不一致」。
    """
    vs = sorted(versions, key=_rank)
    main = vs[0]
    out, filled, clashes = dict(main), [], []
    for f, label in FIELDS.items():
        vals = [(v[f], v.get("src") or "") for v in vs if _present(v, f)]
        if not vals:
            continue
        if f == "remark":                                    # 自由文字：两边写法不同都留着，不算不一致
            keep: list[tuple] = []
            for v, s in vals:
                if any(says(v, k) for k, _ in keep):
                    continue
                keep = [(k, t) for k, t in keep if not says(k, v)] + [(v, s)]
            out[f] = "；".join(str(k) for k, _ in keep)
            filled += [{"field": label, "value": str(k), "src": s} for k, s in keep if s != (main.get("src") or "")]
            continue
        v, src, clash = _pick(f, vals)
        out[f] = v
        if clash:
            clashes.append({"field": label, "values": [{"value": str(x), "src": s} for x, s in vals]})
        elif src != (main.get("src") or "") and f != "channel":
            filled.append({"field": label, "value": str(v), "src": src})
    out["tx_type"] = next((v["tx_type"] for v in vs if canon(v.get("tx_type"))), main.get("tx_type") or "")
    raw = dict(main.get("raw") or {})
    raw.pop(NOTE, None)
    raw.pop(CLASH, None)
    seen = _values(out) | {canon(v) for v in raw.values()}
    others: dict[str, dict] = {}
    std = {canon(out.get(f)) for f in FIELDS}
    told = {canon(v.get(f)) for v in vs for f in FIELDS}               # 标准字段里已经比过、说明过的
    for v in vs:
        mine = {k: x for k, x in (v.get("raw") or {}).items() if not _kind(k)[0] and canon(x) and canon(x) not in std}
        if mine:
            others.setdefault(v.get("src") or "", {}).update(mine)
    for v in vs[1:]:
        src = v.get("src") or ""
        for k, c in _info(v).items():
            _, own, sens, serial = _kind(k)
            x, cur = v["raw"][k], canon(raw.get(k))
            if cur == c or c in seen:
                continue
            seen.add(c)
            if not cur:
                raw[k] = x
                if not own and not serial and c not in told:
                    filled.append({"field": k, "value": str(x), "src": src})
                continue
            if sens and not own and c not in told and not (same_name(cur, c) or same_number(cur, c)):
                clashes.append({"field": k, "values": [{"value": str(raw[k]), "src": main.get("src") or ""}, {"value": str(x), "src": src}]})
            n, key = 2, f"{k}（另一份）"
            while key in raw:
                n, key = n + 1, f"{k}（另一份{n}）"
            raw[key] = x
    if filled:
        by: dict[str, list] = {}
        for x in filled:
            by.setdefault(x["src"], []).append(x["field"])
        raw[NOTE] = "；".join(f"{'、'.join(dict.fromkeys(fs))}来自「{s}」" for s, fs in by.items())
    if clashes:
        raw[CLASH] = "；".join(f"{c['field']}：" + "，".join(f"「{v['src']}」写 {v['value']}" for v in c["values"]) for c in clashes)
    out["raw"] = raw
    return {"record": out, "filled": filled, "clashes": clashes, "others": others}


def merge_files(files: list[list[dict]]) -> dict:
    """同一账户的几份文件合成一份。

    → {records: [{**合并后的记录, versions: [原记录…], filled, clashes, others}], maybe: [(records 下标, 下标)], matched: 合掉的笔数}
    顺序：先按第一份的顺序，只在后面几份里有的接在后面；要按时间排由调用方排。
    """
    rows = [{"versions": [r]} for r in files[0]] if files else []
    maybe, matched = [], 0
    for f in files[1:]:
        now = [x["versions"][0] if len(x["versions"]) == 1 else merge(x["versions"])["record"] for x in rows]
        same, unsure = match(now, f)
        to = {j: i for i, j in same}
        at = {}
        for j, r in enumerate(f):
            if j in to:
                rows[to[j]]["versions"].append(r)
                matched += 1
            else:
                at[j] = len(rows)
                rows.append({"versions": [r]})
        maybe += [(i, at[j]) for i, j in unsure]
    out = []
    for x in rows:
        m = merge(x["versions"])
        out.append({**m["record"], "versions": x["versions"], "filled": m["filled"], "clashes": m["clashes"], "others": m["others"]})
    return {"records": out, "maybe": maybe, "matched": matched}


# ── 是不是同一个账户 ──────────────────────────────────────

def full_number(s: str) -> str:
    """写全了的账号 / 卡号（归一后）；带星号、只有尾号、空的返回空。"""
    n = norm_acct(s or "")
    return n if len(n) >= 9 and "*" not in n and sum(c.isdigit() for c in n) >= 8 else ""


def _part_fit(a: str, b: str) -> bool:
    """不全的号码和另一个比，已有的数字冲不冲突；空的不算冲突。"""
    x, y = norm_acct(a or ""), norm_acct(b or "")
    if not x or not y or _mask_fit(x, y):
        return True
    if full_number(x) and full_number(y):
        return False
    s, l = sorted((x, y), key=len)
    if "*" not in s and len(s) < 9:                          # 只有尾号
        return l.endswith(s)
    if "*" in s and "*" in l:                                # 都打码、长度不同：比两头写明的数字
        (h1, t1), (h2, t2) = ((re.split(r"\*+", z)[0], re.split(r"\*+", z)[-1]) for z in (s, l))
        n, m = min(len(h1), len(h2)), min(len(t1), len(t2))
        return h1[:n] == h2[:n] and (not m or t1[-m:] == t2[-m:])
    return False


def same_account(a: dict, b: dict, xs: list[dict], ys: list[dict], links: Iterable[tuple[str, str]] = ()) -> dict:
    """两份流水是不是同一个账户。a、b = {account, card, name, bank, currency, sub}，links = 资料里写明的 (卡号, 账号)。

    → {auto: 可以自动合并, likely: 很可能是（要人确认）, apart: 写法、户主、银行都相同，但时间没有重叠、比不出来（要人自己定），gap: 相隔几天, matched: 对上几笔, unmatched: 时间重叠部分里对不上几笔,
       conflicts: 时刻金额都相同、余额却不同的笔数, why: 依据}
    只有号码写全且一致、或资料写明卡号对应账号，才自动合并。姓名、银行、尾号相同不算依据。
    """
    no = {"auto": False, "likely": False, "apart": False, "gap": 0, "matched": 0, "unmatched": 0, "conflicts": 0}
    if (a.get("currency") or "CNY") != (b.get("currency") or "CNY"):
        return {**no, "why": "币种不同"}
    if canon(a.get("sub")) != canon(b.get("sub")):
        return {**no, "why": "子账户不同"}
    na, nb = full_number(a.get("account")), full_number(b.get("account"))
    ca, cb = full_number(a.get("card")), full_number(b.get("card"))
    if na and nb:
        return {**no, "auto": na == nb, "why": "账号写全了，" + ("一致" if na == nb else "不一致")}
    on: dict[str, set] = defaultdict(set)
    for c, n in links:
        if full_number(c) and full_number(n):
            on[full_number(c)].add(full_number(n))
    for n, c in ((na, cb), (nb, ca)):
        if n and c and (n == c or on.get(c) == {n}):
            return {**no, "auto": True, "why": "资料里写明这张卡对应这个账号"}
    if ca and ca == cb and len(on.get(ca, ())) <= 1:
        return {**no, "auto": True, "why": "卡号写全了，一致"}
    if not canon(a.get("name")) or not canon(b.get("name")) or not same_name(a["name"], b["name"]):
        return {**no, "why": "户主不一致或没有写"}
    if canon(a.get("bank")) and canon(b.get("bank")) and canon(a["bank"]) not in canon(b["bank"]) and canon(b["bank"]) not in canon(a["bank"]):
        return {**no, "why": "银行不同"}
    if not _part_fit(a.get("account"), b.get("account")) or not _part_fit(a.get("card"), b.get("card")):
        return {**no, "why": "号码里写明的数字对不上"}
    day = lambda r: (r.get("tx_date") or "")[:10]            # noqa: E731
    dx, dy = sorted(d for r in xs if (d := day(r))), sorted(d for r in ys if (d := day(r)))
    if not dx or not dy or max(dx[0], dy[0]) > min(dx[-1], dy[-1]):
        out = {**no, "why": "两份流水的时间没有重叠，比不出来"}
        if not dx or not dy or canon(a.get("account")) != canon(b.get("account")) or not canon(a.get("account")) \
                or not canon(a.get("bank")) or not canon(b.get("bank")):
            return out
        early, late = (xs, ys) if dx[-1] < dy[0] else (ys, xs)
        d1, d2 = min(dx[-1], dy[-1]), max(dx[0], dy[0])
        # 前一份最后一天的某个余额，加上后一份第一天某一笔，正好是那一笔的余额
        ends = {_cents(r.get("balance_after")) for r in early if day(r) == d1} - {None}
        seam = any(_cents(r.get("balance_after")) is not None and _cents(r["balance_after"]) - _cents(r["amount"]) in ends
                   for r in late if day(r) == d2)
        try:
            gap = (_date.fromisoformat(d2) - _date.fromisoformat(d1)).days
        except ValueError:
            gap = 9999
        return {**out, "apart": True, "gap": gap,
                "why": f"号码写法、户主、银行都相同，但两份流水的时间没有重叠（一份到 {d1}，一份从 {d2} 起），"
                       + ("前后余额接得上" if seam else "前后余额接不上") + "，不能确定是同一张卡，请核对"}
    lo, hi = max(dx[0], dy[0]), min(dx[-1], dy[-1])
    xs, ys = ([r for r in z if lo <= day(r) <= hi] for z in (xs, ys))
    pairs, _ = match(xs, ys)
    good = [(i, j) for i, j in pairs if _cents(xs[i].get("balance_after")) is not None
            and _cents(xs[i].get("balance_after")) == _cents(ys[j].get("balance_after"))
            and (_gap(_secs(xs[i].get("tx_time") or ""), _secs(ys[j].get("tx_time") or "")) or 0) <= 300]
    kinds = len({(_cents(xs[i]["amount"]), _cents(xs[i]["balance_after"])) for i, _ in good})
    hit_x, hit_y = {i for i, _ in good}, {j for _, j in good}
    at: dict = defaultdict(set)
    for i, r in enumerate(xs):
        if i not in hit_x and _secs(r.get("tx_time") or "") and r.get("balance_after") is not None:
            at[(day(r), _secs(r["tx_time"])[0], _cents(r["amount"]))].add(i)
    clash = sum(1 for j, r in enumerate(ys) if j not in hit_y and _secs(r.get("tx_time") or "") and r.get("balance_after") is not None
                and (day(r), _secs(r["tx_time"])[0], _cents(r["amount"])) in at)
    un = len(xs) + len(ys) - 2 * len(good)
    likely = kinds >= 3 and not clash and len(good) * 2 >= min(len(xs), len(ys))
    return {**no, "likely": likely, "matched": len(good), "unmatched": un, "conflicts": clash,
            "why": f"户主相同，{lo} 至 {hi} 两份都有流水：{len(good)} 笔的时间、金额、余额对得上，{un} 笔只在一份里有"
                   + (f"，{clash} 笔时刻和金额相同但余额不同" if clash else "")}
