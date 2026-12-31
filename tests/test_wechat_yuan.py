# -*- coding: utf-8 -*-
"""微信(财付通)账单按分记:整理页、对手透视换成元,以前没换的升级时一起改。数据全是编造的。"""
import io
import os

import pytest
from openpyxl import Workbook, load_workbook

from fac import accounts as A
from fac import own_account as OA

HEAD = ['用户ID', '交易单号', '大单号', '用户侧账号名称', '借贷类型', '交易业务类型', '交易用途类型', '交易时间',
        '交易金额', '账户余额', '用户银行卡号', '第三方账户名称', '对手方ID', '对手侧账户名称', '备注1']


def _book(p, amts, unit=''):
    wb = Workbook()
    ws = wb.active
    ws.append([h + unit if h in ('交易金额', '账户余额') else h for h in HEAD])
    for i, (d, a, b) in enumerate(amts):
        ws.append(['wxa', f'T{i}', f'D{i}', '张三', d, '零钱', '转账', f'2025-01-{i + 1:02d} 10:00:00', a, b, '', '', 'wxb', '李四', ''])
    wb.save(p)


def _rows(p, sheet):
    wb = load_workbook(p)
    rs = list(wb[sheet].iter_rows(values_only=True))
    return [dict(zip(rs[0], r)) for r in rs[1:]]


FEN = [('出', '12345', '900000'), ('入', '5', '900005'), ('出', '100000', '800005')]


@pytest.mark.parametrize('unit', ['', '(分)', '（分）'])
def test_tidy_page_in_yuan(tmp_path, unit):
    f = tmp_path / '微信流水_张三.xlsx'
    _book(f, FEN, unit)
    raw = f.read_bytes()
    st, out = A.tidy_file(str(f), str(tmp_path))
    assert st == 'new'
    got = _rows(out, '整理后流水')
    assert [r['交易金额(元)'] for r in got] == [123.45, 0.05, 1000]
    assert [r['账户余额(元)'] for r in got] == [9000, 9000.05, 8000.05]
    cp = _rows(out, '对手透视')[-1]
    assert (cp['转入金额'], cp['转出金额']) == (0.05, 1123.45)
    pv = _rows(out, '透视数据')
    raw_col = [k for k in pv[0] if k and '单位是分' in k]
    assert len(raw_col) == 2 and pv[0][raw_col[0]] == '12345' and pv[0]['金额'] == 123.45
    assert (tmp_path / '流水原件' / '微信流水_张三.xlsx').read_bytes() == raw


@pytest.mark.parametrize('amts,unit', [(FEN, '(元)'), ([(d, a + '.00', b + '.00') for d, a, b in FEN], '')])
def test_already_yuan_not_divided(tmp_path, amts, unit):
    f = tmp_path / '微信流水_张三.xlsx'
    _book(f, amts, unit)
    _st, out = A.tidy_file(str(f), str(tmp_path))
    got = _rows(out, '整理后流水')
    assert [r['交易金额' + unit] for r in got] == [12345, 5, 100000]


def test_old_page_upgraded_once(tmp_path, monkeypatch):
    """旧版整理的:整理页是分、对手透视是旧数字。升级后全是元,手工写的备注还在,再跑一遍不会再除。"""
    f = tmp_path / '微信流水_张三.xlsx'
    _book(f, FEN)
    with monkeypatch.context() as m:
        m.setattr(OA, 'fen_columns', lambda *a: {})
        m.setattr(OA, '_VER', '3')
        os.rename(A.tidy_file(str(f), str(tmp_path))[1], f)
    wb = load_workbook(f)
    ws = wb['整理后流水']
    assert ws.cell(2, [c.value for c in ws[1]].index('交易金额') + 1).value == 12345
    j = ws.max_column + 1
    ws.cell(1, j, '我的备注')
    ws.cell(3, j, '核过')
    cp = wb['对手透视']
    cp.cell(cp.max_row, 7).value = 112345
    b = io.BytesIO()
    wb.save(b)
    f.write_bytes(b.getvalue())
    assert not OA.is_current(str(f))
    st, f = A.tidy_file(str(f), str(tmp_path))
    assert st == 'pivot' and os.listdir(tmp_path).count('微信流水_张三.xlsx') == 0 and f.endswith('微信流水_张三_软件整理.xlsx')
    for _ in range(2):
        got = _rows(f, '整理后流水')
        assert [r['交易金额(元)'] for r in got] == [123.45, 0.05, 1000]
        assert got[1]['我的备注'] == '核过'
        assert _rows(f, '对手透视')[-1]['转出金额'] == 1123.45
        assert A.tidy_file(str(f), str(tmp_path))[0] == 'kept'
