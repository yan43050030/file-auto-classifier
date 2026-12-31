# -*- coding: utf-8 -*-
"""「整理后流水」要有本方账号 / 本方卡号(数据都是编造的)。"""
import os
import io

import openpyxl
import pytest

from fac import accounts as A
from fac import marks
from fac import own_account as OA

T = ['交易日期', '交易时间', '借贷标志', '交易金额', '账户余额', '对方户名', '对方账号', '摘要']
D = [[f'2024-01-0{i}', '10:00:00', '贷', f'{i * 100}.00', f'{i * 1000}.00', f'李{i}', '6222030000000000009', '转账']
     for i in range(1, 6)]
C1, C2, AC = '6222020000000000001', '6222020000000000019', '1202020209900012345'
GOOD = '6222020000000000000'
GOOD = next(GOOD[:-1] + str(k) for k in range(10) if OA._luhn(GOOD[:-1] + str(k)))


def book(**sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for n, rows in sheets.items():
        ws = wb.create_sheet(n)
        for r in rows:
            ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def person(tmp_path):
    d = tmp_path / '张三_110101199001012336' / '银行流水'
    d.mkdir(parents=True)
    return d


def tidy(d, name, data):
    (d / name).write_bytes(data)
    A.build(str(d.parent), summary=True, tidy=True, log=lambda *a: None)
    return openpyxl.load_workbook(d / marks.tidied(name))


def col(wb, title, sheet=None):
    ws = wb[sheet or next(s for s in wb.sheetnames if s.startswith('整理后流水'))]
    head = [c.value for c in ws[1]]
    if title not in head:
        return None
    j = head.index(title) + 1
    return [ws.cell(r, j).value for r in range(2, ws.max_row + 1)]


@pytest.mark.parametrize('rows,want', [
    ([['户名:张三', f'账号:{AC}'], []] + [T] + D, ('本方账号', [AC] * 5)),
    ([['查询卡号'] + T] + [[C1] + r for r in D], ('本方卡号', [C1] * 5)),
    ([['查询账号'] + T] + [[AC] + r for r in D], ('本方账号', [AC] * 5)),
    ([['查询卡号'] + T] + [[C1] + D[0], [C2] + D[1], [C1] + D[2]], ('本方卡号', [C1, C2, C1])),
])
def test_columns_added(tmp_path, rows, want):
    wb = tidy(person(tmp_path), '工商银行流水.xlsx', book(Sheet1=rows))
    assert col(wb, want[0]) == want[1]
    assert col(wb, '本方户名') == ['张三'] * len(want[1])


def test_both_from_account_sheet(tmp_path):
    """账户信息、交易明细两张表:明细里只有查询卡号,账号从账户信息补;账户信息页不加列。"""
    opening = [['户名', '证件号码', '卡号', '账号', '开户行', '账户余额', '账户状态'],
               ['张三', '110101199001012336', C1, AC, '工商银行北京分行', '10.00', '正常'],
               ['张三', '110101199001012336', C2, AC[:-1] + '6', '工商银行北京分行', '20.00', '正常']]
    wb = tidy(person(tmp_path), '工商银行反馈.xlsx',
              book(账户信息=opening, 交易明细=[['查询卡号'] + T] + [[C1] + D[0], [C2] + D[1]]))
    s = next(n for n in wb.sheetnames if n.startswith('整理后流水') and '账户信息' not in n)
    assert col(wb, '本方卡号', s) == [C1, C2]
    assert col(wb, '本方账号', s) == [AC, AC[:-1] + '6']
    assert col(wb, '本方户名', s) == ['张三', '张三']


def test_single_account_sheet_without_column(tmp_path):
    opening = [['户名', '证件号码', '卡号', '账号', '开户行', '账户余额', '账户状态'],
               ['张三', '110101199001012336', C1, AC, '工商银行北京分行', '10.00', '正常']]
    wb = tidy(person(tmp_path), '工商银行反馈.xlsx', book(账户信息=opening, 交易明细=[T] + D))
    s = next(n for n in wb.sheetnames if n.startswith('整理后流水') and '账户信息' not in n)
    assert col(wb, '本方卡号', s) == [C1] * 5 and col(wb, '本方账号', s) == [AC] * 5


def test_existing_columns_not_repeated(tmp_path):
    wb = tidy(person(tmp_path), 'a.xlsx', book(S=[['交易卡号', '交易账号'] + T] + [[C1, AC] + r for r in D]))
    assert col(wb, '本方卡号') is None and col(wb, '本方账号') is None and col(wb, '账号来源') is None
    assert col(wb, '交易卡号') == [C1] * 5


def test_from_file_name_and_not_found(tmp_path):
    wb = tidy(person(tmp_path), f'工商银行_{GOOD}流水.xlsx', book(S=[T] + D))
    assert col(wb, '本方卡号') == [GOOD] * 5 and col(wb, '账号来源') == ['文件名'] * 5
    d2 = tmp_path / 'b' / '李四_110101199001012336' / '银行流水'
    d2.mkdir(parents=True)
    wb = tidy(d2, '工商银行流水.xlsx', book(S=[T] + D))
    assert col(wb, '账号来源')[0].startswith('没找到')


def test_number_in_name():
    f = OA.number_in_name
    assert f(f'工商银行_{GOOD}.xlsx') == GOOD
    assert f('账号1202020209900012345_明细.xls') == AC
    assert f('张三_110101199001012336流水.xlsx') == ''
    assert f('622827199001012330流水.xlsx') == ''            # 证号写错一位,不是卡号
    assert f(f'对方账号{GOOD}.xlsx') == ''


def test_inferred_from_only_account_of_bank(tmp_path):
    d = person(tmp_path)
    (d / '工商银行开户信息.xlsx').write_bytes(book(S=[
        ['户名', '证件号码', '卡号', '账号', '开户行', '账户余额', '账户状态'],
        ['张三', '110101199001012336', C1, AC, '工商银行北京分行', '10.00', '正常']]))
    wb = tidy(d, '工商银行流水.xlsx', book(S=[T] + D))
    assert col(wb, '本方卡号') == [C1] * 5 and '请核对' in col(wb, '账号来源')[0]


def test_old_tidied_file_upgraded_keeps_marks(tmp_path, monkeypatch):
    """5.13 整理过的:补上列,用户标的颜色、排序、手工加的行都还在;第二次不再动。"""
    from openpyxl.styles import PatternFill
    from fac import checkup  # noqa: F401
    from fac.flowcore import quick_tools as QT
    d = person(tmp_path)
    raw = book(S=[['查询卡号'] + T] + [[C1 if i % 2 else C2] + r for i, r in enumerate(D)])
    with monkeypatch.context() as m:
        m.setattr(OA, 'tables_hook', lambda *a, **k: (lambda t: t))
        m.setattr(OA, 'mark', lambda *a: None)
        m.setattr(QT, '_with_own', lambda tables, *a: tables)
        wb = tidy(d, '工商银行流水.xlsx', raw)
    assert col(wb, '本方卡号') is None
    ws = wb['整理后流水']
    vals = [[c.value for c in r] for r in ws.iter_rows(min_row=2)]
    for i, r in enumerate(reversed(vals), 2):                 # 用户倒过来排了序
        for j, v in enumerate(r, 1):
            ws.cell(i, j).value = v
    ws.cell(2, 1).fill = PatternFill('solid', fgColor='FFFF00')
    ws.append(['我的备注'])
    ws.column_dimensions['F'].width, marked = 33, ws['F1'].value
    os.remove(d / '工商银行流水_软件整理.xlsx')           # 旧版的名字没有标记
    wb.save(d / '工商银行流水.xlsx')
    f = str(d / '工商银行流水.xlsx')
    assert not OA.is_current(f)
    st, f, _log = A._job_tidy(f, str(d))
    assert st == 'pivot' and os.listdir(d).count('工商银行流水.xlsx') == 0 and f.endswith('工商银行流水_软件整理.xlsx')
    wb = openpyxl.load_workbook(f)
    assert col(wb, '本方卡号') == [C2, C1, C2, C1, C2, None]
    ws = wb['整理后流水']
    assert [ws.cell(2, j).fill.fgColor.rgb[-6:] for j in (3,)] == ['FFFF00']
    assert ws.cell(7, 3).value == '我的备注' 
    j = next(c.column_letter for c in ws[1] if c.value == marked)
    assert ws.column_dimensions[j].width == 33 and ws.auto_filter.ref.startswith(f'A1:{ws.cell(1, ws.max_column).column_letter}')
    assert '透视表' in wb.sheetnames and wb.sheetnames.count('整理后流水') == 1
    assert OA.is_current(f) and A._job_tidy(f, str(d))[0] == 'kept'
    assert A._strip_generated((d / '工商银行流水_软件整理.xlsx').read_bytes())
