# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""用已知内容补空：同一个账号在别处写全了的户名、卡号、开户行，补到没写的地方。流水整理和入库共用一套规则。

- 按去掉币种后缀的号码对；带星号的、不足 8 位的号码不拿来对。
- 只补空的，不改已有的。不按户名反推账号：一个人可能有几个账号。
- 依据有先后：开户登记 → 同一账号的其他流水 → 其他流水里同一对方账号写的户名。
  同一级里写法不一样就不补；"张*"和"张三"算一致，用写得全的。
"""
from __future__ import annotations

import re
from typing import Optional

from .acct_norm import norm_acct

OPENING, OWN, SEEN = 0, 1, 2
LEVEL_NAMES = {OPENING: "开户登记", OWN: "同一账号的其他流水", SEEN: "其他流水里同一账号的写法"}
_BAD = re.compile(r"^[\d\W_]*$")
_BLANK = {"", "空", "无", "null", "none", "nan", "未知", "不详"}


def usable(number: str) -> str:
    """能拿来对的号码（归一后）；不能用返回空。"""
    n = norm_acct(number or "")
    return n if len(n) >= 8 and "*" not in n and any(c.isdigit() for c in n) else ""


def _fuller(a: str, b: str) -> Optional[str]:
    """两个写法一致（可带打码星号）返回写得全的，不一致返回 None。"""
    if a == b:
        return a
    if len(a) != len(b) or not all(x == y or "*" in (x, y) for x, y in zip(a, b)):
        return None
    return a if a.count("*") <= b.count("*") else b


class Known:
    def __init__(self) -> None:
        self._v: dict[tuple, dict[int, list]] = {}       # (号码, 项) → 级 → [值, 来源]；值为 None 表示写法打架

    def add(self, number: str, field: str, value: str, level: int, source: str = "") -> None:
        n, v = usable(number), str(value or "").strip()
        if not n or v.lower() in _BLANK or (field in ("name", "bank") and _BAD.match(v)):
            return
        if field in ("card", "account") and (not usable(v) or usable(v) == n):
            return
        at = self._v.setdefault((n, field), {})
        if level not in at:
            at[level] = [v, source]
        elif at[level][0] is not None:
            both = (at[level][0] if usable(at[level][0]) == usable(v) else None) if field in ("card", "account") else _fuller(at[level][0], v)
            if both is None:
                at[level][0] = None
            elif both != at[level][0]:
                at[level] = [both, source]

    def get(self, number: str, field: str) -> tuple[str, str]:
        """→ (值, 依据)；没有或拿不准返回 ("", "")。"""
        at = self._v.get((usable(number), field))
        if not at:
            return "", ""
        level = min(at)
        v, src = at[level]
        if not v or "*" in v:
            return "", ""
        return v, LEVEL_NAMES[level] + (f"（{src}）" if src else "")

    def add_parsed(self, res, source: str = "") -> None:
        """把一份解析好的流水里写明的都记下来。"""
        for r in res.meta.get("opening_records") or []:
            a, c = r.get("account_no") or "", r.get("card_no") or ""
            for n in (a, c):
                self.add(n, "name", r.get("open_name"), OPENING, source)
                self.add(n, "bank", r.get("bank_name"), OPENING, source)
            self.add(a, "card", c, OPENING, source)
            self.add(c, "account", a, OPENING, source)
        for o in res.meta.get("own_accounts") or []:
            a, c = o.get("account") or "", o.get("card") or ""
            for n in (a, c):
                self.add(n, "name", o.get("name"), OWN, source)
                self.add(n, "bank", o.get("bank"), OWN, source)
            self.add(a, "card", c, OWN, source)
            self.add(c, "account", a, OWN, source)
        bank = next((h for h, f in (res.meta.get("mapping") or {}).items() if f == "cp_bank"), None)
        for r in res.records:
            n = r.get("counterpart_account") or ""
            if n:
                self.add(n, "name", r.get("counterpart"), SEEN, source)
                if bank:
                    self.add(n, "bank", (r.get("raw") or {}).get(bank), SEEN, source)
