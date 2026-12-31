# -*- coding: utf-8 -*-
"""协查资料.csv:同一个人几份文件里一样的行只写一次。编造的数据。"""
from fac.assets import Item, csv_rows
from fac.flowcore import materials as M


def _item(person, name, *times):
    recs = [M.from_row('话单', 'S', i, {'本机号码': '13800000000', '对方号码': '13900000000', '开始时间': t})
            for i, t in enumerate(times, 2)]
    M.number_keys(recs)
    return Item(person, name, name, name, '', 'x' * 40, recs, [])


def test_same_rows_once():
    a = _item('甲', 'a.xlsx', '2026-01-01 10:00:00', '2026-01-02 10:00:00')
    more = _item('甲', 'b.xlsx', '2026-01-01 10:00:00', '2026-01-01 10:00:00', '2026-01-02 10:00:00', '2026-01-03 10:00:00')
    again = _item('甲', 'c.xlsx', '2026-01-02 10:00:00', '2026-01-03 10:00:00')
    other = _item('乙', 'd.xlsx', '2026-01-01 10:00:00')
    got = [(r[1], r[4], r[8]) for r in csv_rows([a, more, again, other])]
    # b 比 a 多一行一模一样的:b 的两行都留(按文件编号);c 全在前面写过,省掉;别人的不受影响
    assert got == [('甲', 'a.xlsx', 2), ('甲', 'a.xlsx', 3), ('甲', 'b.xlsx', 2), ('甲', 'b.xlsx', 3), ('甲', 'b.xlsx', 5),
                   ('乙', 'd.xlsx', 2)]
