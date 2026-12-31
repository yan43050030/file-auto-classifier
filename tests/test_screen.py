# -*- coding: utf-8 -*-
"""流水表的显示:卡号在前、账号在后,都是完整的文本;自动换行可开可关,改了开关以前整理的会重做。数据是编造的。"""
import pytest
from openpyxl import Workbook, load_workbook

from fac import accounts as A
from fac import own_account as OA
from fac import flow_book as FB
from fac import flow_view as FV
from fac import screen


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv(screen.ENV, '0')


def _col(ws, title):
    return next(c for c in ws[1] if c.value == title)


def _values(p):
    return {ws.title: [r for r in ws.iter_rows(values_only=True)] for ws in load_workbook(p)}


CARD, ACCT = '6222021234567890127', '1202020209900012345'


def _flow(tmp_path, rows):
    wb = Workbook()
    wb.active.append(['户名', '账号', '卡号', '交易日期', '收入金额', '支出金额', '余额', '对方户名', '对方账号', '摘要', '附言', '柜员号'])
    for i, (a, c) in enumerate(rows):
        wb.active.append(['张三', a, c, f'2024-01-0{i + 1}', '100.00', '', f'{100 * (i + 1)}.00', '李四', '6228480000000000018', '转账', '货款' * (30 if i == 0 else 1), 'A1'])
    f = tmp_path / '张三_工商银行_流水.xlsx'
    wb.save(f)
    _st, out = A.tidy_file(str(f), str(tmp_path))
    return out, load_workbook(out)['整理后流水']


def test_card_in_front_account_behind(tmp_path):
    out, ws = _flow(tmp_path, [(ACCT, CARD)] * 3)
    head = [c.value for c in ws[1]]
    assert head.index('卡号') < head.index('交易日期') < head.index('附言') < head.index('账号')
    assert [ws.cell(2, head.index(h) + 1).value for h in ('卡号', '账号', '摘要')] == [CARD, ACCT, '转账']
    assert ws.column_dimensions[_col(ws, '卡号').column_letter].width >= len(CARD) + 1       # 能看全
    assert ws.cell(2, head.index('账号') + 1).number_format == '@'
    before = _values(out)
    screen.set_wrap(True)                    # 重做一遍:位置不再变,内容不变
    assert A.tidy_file(out, str(tmp_path))[0] == 'pivot' and _values(out) == before


def test_account_stays_in_front_without_card(tmp_path):
    for i, rows in enumerate(([(ACCT, '')] * 3, [(ACCT, CARD), (ACCT, CARD), ('1202020209900099999', '')])):
        d = tmp_path / str(i)
        d.mkdir()
        head = [c.value for c in _flow(d, rows)[1][1]]
        assert min(j for j, h in enumerate(head) if h and '账号' in h) < head.index('交易日期'), head


def test_user_rules_block_moving():
    from openpyxl.formatting.rule import CellIsRule
    ws = Workbook().active
    ws.append(['账号', '卡号', '余额', '摘要'])
    ws.append([ACCT, CARD, 1.5, '转账'])
    ws.conditional_formatting.add('C2:C2', CellIsRule(operator='greaterThan', formula=['1']))
    screen.to_back(ws)
    assert [c.value for c in ws[1]] == ['账号', '卡号', '余额', '摘要']


def test_switch_redoes_old_files_and_keeps_content(tmp_path):
    out, _ws = _flow(tmp_path, [(ACCT, CARD)] * 3)
    before = _values(out)
    assert OA.is_current(out) and A.tidy_file(out, str(tmp_path))[0] == 'kept'
    screen.set_wrap(True)
    assert not OA.is_current(out)
    assert A.tidy_file(out, str(tmp_path)) == ('pivot', out)
    ws = load_workbook(out)['整理后流水']
    c = _col(ws, '附言').offset(1)
    assert c.alignment.wrap_text and ws.row_dimensions[c.row].height > 30
    assert _values(out) == before and A.tidy_file(out, str(tmp_path))[0] == 'kept'
    screen.set_wrap(False)
    assert A.tidy_file(out, str(tmp_path))[0] == 'pivot'
    ws = load_workbook(out)['整理后流水']
    assert not any(x.alignment.wrap_text for r in ws.iter_rows(min_row=2) for x in r)
    assert _values(out) == before


def test_money_never_too_narrow():
    ws = Workbook().active
    ws.append(['账号', '交易金额', '余额', '对方户名', '摘要'])
    for _ in range(2100):
        ws.append(['6222000000000000001', 1.5, 2.5, '李四', '转账'])
    ws.append(['6222000000000000001', -123456789012.34, 99999999999.99, '李四', '货' * 60])
    screen.fit(ws)
    assert ws.column_dimensions['B'].width >= len('-123,456,789,012.34') + 1
    assert ws.column_dimensions['C'].width >= len('99,999,999,999.99') + 1


def test_loaded_columns_do_not_overlap(tmp_path):
    """相邻同宽的列读进来合成一段;重定列宽后不能有重叠的列段(Excel 会报文件损坏)。"""
    ws = Workbook().active
    ws.append(['账号', '对方账号', '摘要', '备注', '余额'])
    ws.append(['6222000000000000001', '6222000000000000002', '货款', '尾款', 1.5])
    for x in 'ABCDE':
        ws.column_dimensions[x].width = 21
    ws.parent.save(tmp_path / 'a.xlsx')
    wb = load_workbook(tmp_path / 'a.xlsx')
    screen.fit(wb.active)
    wb.save(tmp_path / 'b.xlsx')
    import re
    import zipfile
    x = zipfile.ZipFile(tmp_path / 'b.xlsx').read('xl/worksheets/sheet1.xml').decode()
    spans = [(int(a), int(b)) for t in re.findall(r'<col [^>]*>', x)
             for a, b in [(re.search(r'min="(\d+)"', t)[1], re.search(r'max="(\d+)"', t)[1])]]
    assert sorted(j for a, b in spans for j in range(a, b + 1)) == [1, 2, 3, 4, 5]


def test_flow_book_follows_switch(tmp_path):
    d = tmp_path / '张三_110101199001012336' / '银行流水'
    d.mkdir(parents=True)
    _flow(d, [(ACCT, CARD)] * 3)

    def book():
        FB.write_person(str(d.parent), FV.load_person(str(d.parent)), lambda *_: None)
        p = next(p for p in d.glob('*流水总表*.xlsx'))
        ws = load_workbook(p)['流水总表']
        return any(c.alignment.wrap_text for r in ws.iter_rows(min_row=2) for c in r)
    assert not book()
    screen.set_wrap(True)
    assert book()


def test_flow_book_row_card_first():
    from decimal import Decimal
    x = {'date': '2024-01-01', 'time': '', 'person': '张三', 'holder': '', 'bank': '工商银行', 'own': ACCT, 'amount': Decimal(5), 'balance': '',
         'counterpart': '', 'cptype': '', 'cp_account': '', 'remark': '', 'tags': [], 'file': 'a.xlsx', 'row': 2, '_src': {}}
    front, back = FB.HEAD.index('本方账户'), FB.HEAD.index('本方账号')
    r = FB._row(x, {ACCT: CARD})
    assert (r[front], r[back]) == (CARD, ACCT) and len(r) == len(FB.HEAD) == len(FB._W)
    r = FB._row(x)
    assert (r[front], r[back]) == (ACCT, '')
