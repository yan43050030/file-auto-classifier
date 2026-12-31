# -*- coding: utf-8 -*-
"""第几批:每次归档算一批,归档记录里每份文件记着批次(以前没记的,按导入时间隔开 10 分钟以上推算)。
勾了「文件名后面标出批次」的,新放进来的文件名末尾带「_第3批」。"""
import datetime
import os
import re

GAP = 600


def _t(s):
    try:
        return datetime.datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def numbers(lib):
    """{记录 id: 第几批}"""
    out, cur, last = {}, 0, None
    for r in lib._read_ledger():
        if r.get('type') != 'file':
            continue
        n, t = r.get('batch'), _t(r.get('time'))
        if isinstance(n, int) and n > 0:
            cur, last = max(cur, n), None
        else:
            if last is None or t is None or (t - last).total_seconds() > GAP:
                cur += 1
            n, last = cur, t
        out[r.get('id') or r.get('path')] = n
    return out


def following(lib):
    return max(numbers(lib).values(), default=0) + 1


def mark(name, n):
    from .marks import split
    stem, soft, ext = split(name)
    return f'{re.sub(r"_第[0-9]+批$", "", stem)}_第{n}批{soft}{ext}'
