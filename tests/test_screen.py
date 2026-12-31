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
    assert head[:9] == ['户名', '卡号', '交易日期', '收付标志(统一)', '收入金额', '对方户名', '对方账号', '摘要', '附言'], head
    assert head.index('账号') > head.index('余额') > 8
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
    screen.arrange(ws)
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
        assert any('货款货款' in (c.value or '') for c in ws[_col(ws, '摘要').column_letter])      # 附言也看得到
        return any(c.alignment.wrap_text for r in ws.iter_rows(min_row=2) for c in r)
    assert not book()
    screen.set_wrap(True)
    assert book()


def test_flow_book_row_card_first():
    from decimal import Decimal
    x = {'date': '2024-01-01', 'time': '', 'person': '张三', 'holder': '', 'bank': '工商银行', 'own': ACCT, 'amount': Decimal(5), 'balance': '',
         'counterpart': '', 'cptype': '', 'cp_account': '', 'remark': '', 'tags': [], 'file': 'a.xlsx', 'row': 2, '_src': {}}
    front, back = FB._FIELDS.index('本方账户'), FB._FIELDS.index('本方账号')
    r = FB._row(x, {ACCT: CARD})
    assert (r[front], r[back]) == (CARD, ACCT) and len(r) == len(FB._FIELDS) and set(FB.HEAD) == set(FB._FIELDS)
    r = FB._row(x)
    assert (r[front], r[back]) == (ACCT, '')


def _order(rows, *head):
    from fac.flowcore import flow_layout as FL
    from fac.fillin import group_of
    o, n = FL.tidy_order(list(head), lambda j: [r[j] for r in rows], group_of)
    got = [head[j] for j in o]
    again = FL.tidy_order(got, lambda j: [r[o[j]] for r in rows], group_of)
    assert again == (list(range(len(head))), n)              # 排过的再排不动
    return got[:n], got[n:]


def test_order_important_first():
    head = ('户名', '账号', '卡号', '记账日期', '交易时间', '交易类型', '借贷标志', '现金标志', '收付标志(统一)', '交易金额', '余额', '对方户名',
            '对方账号', '对方开户行', '摘要', '备注', '提示说明', '柜员号', '币种')
    row = ['x'] * (len(head) - 1) + ['人民币']
    front, back = _order([row], *head)
    assert front == ['户名', '卡号', '交易时间', '收付标志(统一)', '交易金额', '对方户名', '对方账号', '摘要', '备注', '提示说明']
    assert back[:2] == ['余额', '账号'] and set(back) == {'余额', '账号', '记账日期', '交易类型', '借贷标志', '现金标志', '对方开户行', '柜员号', '币种'}
    assert '币种' in _order([row, row[:-1] + ['美元']], *head)[0]
    front, _b = _order([['借', '1', '李四']], '借贷标志', '金额', '对方户名')         # 没有统一的收付列
    assert front == ['借贷标志', '金额', '对方户名']


def test_counterpart_card_only_rows_keep_both():
    front, _b = _order([['A', ''], ['', 'C']], '对方账号', '对方卡号')
    assert front == ['对方账号', '对方卡号']
    front, back = _order([['A', 'C'], ['A', '']], '对方账号', '对方卡号')
    assert (front, back) == (['对方账号'], ['对方卡号'])
    assert _order([['C']], '对方卡号')[0] == ['对方卡号']


def test_width_follows_content_not_header(tmp_path):
    ws = Workbook().active
    ws.append(['借贷标志', '收付标志(统一)', '摘要'])
    ws.append(['借', '付', '短'])
    screen.fit(ws)
    assert ws.column_dimensions['A'].width == 5 and ws.column_dimensions['B'].width <= 8
    assert ws.row_dimensions[1].height >= 36


def test_colors_in_red_out_green():
    from fac import flow_tags as FT
    ws = Workbook().active
    ws.append(['收付标志(统一)', '金额'])
    ws.append(['收', 1])
    FT.color(ws, 1, [2])
    got = {r.formula[0]: r.dxf.font.color.rgb[-6:] for x in ws.conditional_formatting for r in x.rules}
    assert got == {'$A2="收"': 'C00000', '$A2="付"': '00703C'}


def test_old_default_migrates_once(tmp_path, monkeypatch):
    import json
    from fac import config
    f = tmp_path / 'c.json'
    monkeypatch.setattr(config, 'CONF_FILE', str(f))
    f.write_text(json.dumps({'wrap_text': False}))           # V5.15.0 存下的默认值
    assert config.load_config()['wrap_text'] is True
    f.write_text(json.dumps({'wrap_text': False, 'wrap_v516': True}))
    assert config.load_config()['wrap_text'] is False
