# -*- coding: utf-8 -*-
"""少误归、不悄悄漏:15 位号码、一个文件几个人 / 几家企业、没分隔符的人名、按人拆分的表头、
Word / PDF 登记表、超长表格提示。数据全部是编造的。"""
import io
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fac import idcard, info_extract as IE  # noqa: E402
from fac.company import uscc_check_char  # noqa: E402
from fac.excel_split import split_workbook  # noqa: E402
from fac.intelligent import _tokenize_name, build_name_id_map  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402


def make_id(d17):
    return d17 + idcard.check_digit(d17)


ID_A, ID_B = make_id('11010119900101233'), make_id('11010119920202345')


def job(tmp_path, names, roster='', **kw):
    src = tmp_path / 's'
    src.mkdir()
    for n in names:
        (src / n).write_text('内容', encoding='utf-8')
    plan = {}

    def confirm(items):
        plan.update({i.fname: i for i in items})
        return False
    run_job(JobOptions([str(src)], str(tmp_path / 'o'), Roster.from_text(roster), preview=True, **kw),
            lambda m: None, lambda *a: None, lambda n, a: None, confirm_cb=confirm)
    return plan


def test_impossible_birth_date_is_not_an_id():
    assert not idcard.valid_id15('110101900230123') and idcard.valid_id15('110101900228123')
    assert not idcard.valid_id18(make_id('11010119900230123'))
    assert idcard.valid_id18(make_id('11010120000229123')) and not idcard.valid_id18(make_id('11010119000229123'))


def test_doubts_for_weak_id_matches(tmp_path):
    p = job(tmp_path, [f'回执_{ID_A}.txt', '回执_110101900101123.txt', f'两人_{ID_A}_{ID_B}.txt',
                       f'同一人_110101900101123_{idcard.id15_to_18("110101900101123")}.txt'], intelligent=False)
    d = {k.split('_')[0] + str(len(k)): v.doubt for k, v in p.items()}
    assert p[f'回执_{ID_A}.txt'].doubt == ''
    assert '15 位' in p['回执_110101900101123.txt'].doubt
    assert '2 个证号' in p[f'两人_{ID_A}_{ID_B}.txt'].doubt
    assert next(v for k, v in p.items() if k.startswith('同一人')).doubt == '', d


def test_doubt_for_two_companies(tmp_path):
    c17 = '91110108MA01AB2C3'
    code = c17 + uscc_check_char(c17)
    p = job(tmp_path, ['海蓝科技有限公司_青禾商贸有限公司_往来.txt', '海蓝科技有限公司_账户.txt',
                       f'海蓝科技有限公司_{code}.txt'], intelligent=False)
    assert '青禾商贸有限公司' in p['海蓝科技有限公司_青禾商贸有限公司_往来.txt'].doubt
    assert not p['海蓝科技有限公司_账户.txt'].doubt
    assert not [v for k, v in p.items() if '9111' in k and v.doubt]


@pytest.mark.parametrize('fname,name', [('张三银行流水2023.pdf', '张三'), ('欧阳建华建设银行开户信息.xlsx', '欧阳建华'),
                                        ('李明工行.xls', '李明'), ('王小明户籍信息.docx', '王小明')])
def test_name_without_separator(fname, name):
    assert name in _tokenize_name(fname)


@pytest.mark.parametrize('fname', ['中国建设银行流水.xlsx', '建设银行交易明细.xlsx', '不动产登记信息.pdf', '公安局户籍信息.pdf',
                                   '关于协助查询账户的函.docx', '银行流水.xlsx', '高新区房产信息.pdf', '交通银行账户.xls', '全部流水.xlsx',
                                   '关于账户的说明.docx', '常用账户.xlsx'])
def test_no_false_name(fname):
    from fac.intelligent import is_probable_person_name
    assert [t for t in _tokenize_name(fname) if is_probable_person_name(t)] == []


def test_name_id_link_uses_names_without_separator():
    files = [('', f'张三银行流水{ID_A}.xlsx')]
    assert build_name_id_map(files, {'张三'})[0] == {'张三': ID_A}


# ---------- 按人拆分 ----------

def _wb(path, rows):
    from openpyxl import Workbook
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    wb.save(path)
    return str(path)


def _read(path):
    from openpyxl import load_workbook
    return [list(r) for r in load_workbook(path).active.iter_rows(values_only=True)]


def test_split_keeps_title_and_two_row_header(tmp_path):
    r = Roster.from_text('张三\n李四')
    f = _wb(tmp_path / 'a.xlsx', [['某某局查询结果'], ['姓名', '缴费', None], [None, '基数', '金额'],
                                  ['张三', 1, 2], ['李四', 3, 4], ['张三、李四', 5, 6], ['王五', 7, 8]])
    (tmp_path / 'o').mkdir()
    got, un, shared = split_workbook(f, r, str(tmp_path / 'o'))
    rows = {p.name: _read(v) for p, v in got.items()}
    assert rows['张三'][:3] == [['某某局查询结果', None, None], ['姓名', '缴费', None], [None, '基数', '金额']]
    assert [x[0] for x in rows['张三'][3:]] == ['张三', '张三、李四'] and un == 1 and shared == 1


def test_split_without_header_keeps_first_person(tmp_path):
    f = _wb(tmp_path / 'a.xlsx', [['张三', 1], ['李四', 2]])
    (tmp_path / 'o').mkdir()
    got, un, _s = split_workbook(f, Roster.from_text('张三\n李四'), str(tmp_path / 'o'))
    assert {p.name: _read(v) for p, v in got.items()} == {'张三': [['张三', 1]], '李四': [['李四', 2]]} and un == 0


def test_roster_without_header_ignores_remarks(tmp_path):
    f = _wb(tmp_path / 'a.xlsx', [['张三', ID_A, '张小三', '重点关注'], ['李四', ID_B, None, '科长']])
    r = Roster.from_excel(f)
    assert r.persons[0].aliases == ['张小三'] and not r.persons[1].aliases


# ---------- 人员信息表 ----------

def _docx(tables):
    import docx
    d = docx.Document()
    for rows in tables:
        t = d.add_table(rows=len(rows), cols=len(rows[0]))
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                t.cell(i, j).text = v
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


FORM = [['姓名', '张三', '性别', '男'], ['出生日期', '1990-01-01', '公民身份号码', ID_A],
        ['住址', '某市某区某路1号', '联系电话', '13800000001']]


def test_word_form_and_word_list():
    got = IE._generic_rows(_docx([FORM]), '户籍.docx')
    assert len(got) == 1
    r = got[0][2]
    assert (r['name'], r['id'], r['phone'], r['gender'], r['address']) == \
        ('张三', ID_A, '13800000001', '男', '某市某区某路1号')
    got = IE._generic_rows(_docx([[['姓名', '关系', '身份证号'], ['张三', '本人', ID_A], ['王芳', '配偶', ID_B]]]), '家庭.docx')
    assert [(x[2]['name'], x[2]['id']) for x in got] == [('张三', ID_A), ('王芳', ID_B)]


def test_excel_form(tmp_path):
    f = _wb(tmp_path / 'a.xlsx', FORM)
    got = IE._generic_rows(open(f, 'rb').read(), 'a.xlsx')
    assert len(got) == 1 and got[0][2]['id'] == ID_A


def test_pdf_form():
    pytest.importorskip('pdfplumber')
    rl = pytest.importorskip('reportlab')
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import SimpleDocTemplate, Table
    assert rl
    pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
    b = io.BytesIO()
    SimpleDocTemplate(b).build([Table(FORM, style=[('FONT', (0, 0), (-1, -1), 'STSong-Light'),
                                                   ('GRID', (0, 0), (-1, -1), 1, 'black')])])
    got = IE._generic_rows(b.getvalue(), '户籍.pdf')
    assert len(got) == 1 and got[0][2]['id'] == ID_A and got[0][2]['name'] == '张三'


def test_long_table_is_mentioned(tmp_path):
    p = tmp_path / f'张三_{ID_A}'
    p.mkdir()
    _wb(p / '通讯录.xlsx', [['姓名', '电话']] + [[f'人{i}', f'1380000{i:04d}'] for i in range(400)])
    (p / '户籍.docx').write_bytes(_docx([FORM]))
    logs = []
    res = IE.run(str(tmp_path), log=logs.append)
    assert any('通讯录.xlsx' in m and '400 行' in m for m in logs)
    from openpyxl import load_workbook
    ws = load_workbook(res['out'])['按人汇总']
    txt = [str(r[0]) for r in ws.iter_rows(values_only=True)]
    assert any('没有摘录的大表' in t and '通讯录' in t for t in txt) and res['records'] == 1


def test_landline_forms_are_the_same():
    f = IE._phones
    assert f('01012345678') == f('010-1234-5678') == f('(010)12345678') == ['010-12345678']
    assert f('0571-87654321') == f('057187654321') == ['0571-87654321']
    assert f('87654321') == ['87654321']
