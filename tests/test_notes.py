# -*- coding: utf-8 -*-
"""备注类文字一个不漏:摘要、备注、留言、附言、用途、补充备注、扩充备注……几列都有就几列都带上。数据全部编造。"""
import io

import openpyxl
import pytest

from fac import notes

HEAD = ['户名', '账号', '交易日期', '借贷标志', '交易金额', '余额', '对方户名', '摘要', '备注', '留言', '附言', '用途',
        '补充备注', '扩充备注', '收款人备注', '', '资料栏']
WORDS = ['货款', '备注文字', '留言文字', '附言文字', '用途文字', '补充文字', '扩充文字', '收款人写的']


def book(path=None):
    wb = openpyxl.Workbook()
    wb.active.append(HEAD)
    for i in range(6):
        wb.active.append(['张三', '6222021234567890127', f'2024-03-0{i + 1}', '借', '5.00', f'{100 - 5 * i}.00', '李四',
                          *(f'{w}{i}' for w in WORDS), f'没有表头的话{i}', f'不认识的说明{i}'])
    b = io.BytesIO()
    wb.save(b)
    if path:
        path.write_bytes(b.getvalue())
    return b.getvalue()


def everything(i):
    return [f'{w}{i}' for w in WORDS] + [f'没有表头的话{i}', f'不认识的说明{i}']


def test_text_keeps_every_note_column():
    from fac.flowcore import statement_parser as SP
    recs = SP.parse_statement(book(), '流水.xlsx').records
    cols = notes.columns(recs)
    for i, r in enumerate(recs):
        got = notes.text(r, cols)
        assert not [w for w in everything(i) if w not in got], got


@pytest.mark.parametrize('h', ['摘要', '交易摘要', '备注', '备注1', '备注_2', '补充备注', '扩充备注', '客户备注', '商户备注', '转账备注', '附言', '汇款附言',
                               '用途', '资金用途', '商品说明', '交易描述', '注释', '附加信息', '交易事由'])
def test_known_note_headers(h):
    assert notes.is_memo(h)


@pytest.mark.parametrize('h', ['合并说明', '两份不一致', '提示说明', '交易类型', '对方户名', '交易流水号', '商品编号', '对方开户行'])
def test_not_notes(h):
    assert not notes.is_memo(h)


def test_repeats_written_once_but_short_words_kept():
    assert notes.text({'remark': '货款', 'raw': {'摘要': '货款', '备注': '货款', '用途': '货款 尾款'}}) == '货款 尾款'
    assert notes.text({'remark': '13月', 'raw': {'摘要': '13月', '备注': '3月'}}) == '13月 3月'
    assert notes.text({'remark': '转账', 'tx_type': '转账', 'channel': '手机银行', 'raw': {}}, kinds=True) == '转账 手机银行'


def test_other_copy_of_the_same_deal_counts():
    r = {'remark': '转账', 'raw': {'摘要': '转账'}, '_merge': {'others': {'乙平台.xlsx': {'补充备注': '还上次借的'}}}}
    assert '还上次借的' in notes.text(r)


def test_id_like_columns_are_not_notes():
    recs = [{'raw': {'业务编号': f'甲乙丙{i}', '受理单位': f'某某公司{i}', '其他栏': f'文字文字{i}'}} for i in range(5)]
    assert notes.columns(recs) == {'业务编号': False, '受理单位': False, '其他栏': True}


def test_all_outputs_carry_every_note(tmp_path):
    """整理后流水、流水总表、流水查看都带全。"""
    from fac import accounts as A, flow_book as FB, flow_view as FV
    d = tmp_path / '张三_110101199001012336' / '银行流水'
    d.mkdir(parents=True)
    book(d / '张三_工商银行_流水.xlsx')
    A.build(str(d.parent), tidy=True, log=lambda *a: None)
    f = next(p for p in d.iterdir() if '软件整理' in p.name)
    ws = openpyxl.load_workbook(f)['整理后流水']
    cells = [str(c.value) for c in ws[3]]
    assert not [w for w in everything(1) if w not in cells]
    got = FV.load_person(str(d.parent))
    first = min(got['records'], key=lambda x: x['date'])
    assert not [w for w in everything(0) if w not in first['memo']]
    out = tmp_path / '总表.xlsx'
    FB.write(str(out), '张三', FB.merge([(d.parent.name, got, None)]))
    ws = openpyxl.load_workbook(out)['流水总表']
    head = [c.value for c in ws[1]]
    assert head.index('余额') == head.index('支出') + 1
    text = ws.cell(2, head.index('摘要') + 1).value
    assert not [w for w in everything(0) if w not in text]


def test_unknown_text_columns_fold_and_nothing_is_hidden(monkeypatch):
    """像文字说明的列也折行;很长的备注,行高给足。"""
    from fac import screen
    monkeypatch.setenv(screen.ENV, '1')                       # 别的测试可能关过换行
    ws = openpyxl.Workbook().active
    ws.append(['户名', '交易金额', '余额', '备注', '', '资料栏'])
    for i in range(4):
        ws.append(['张三', 5, 100, '很长的备注' * 30, f'没有表头{i}' * 12, f'不认识的说明{i}' * 12])
    screen.fit(ws)
    from fac.flowcore import flow_layout as FL
    for col in 'DEF':
        assert ws[f'{col}2'].alignment.wrap_text
        assert ws.row_dimensions[2].height >= 15 * FL.lines(ws[f'{col}2'].value, ws.column_dimensions[col].width)
