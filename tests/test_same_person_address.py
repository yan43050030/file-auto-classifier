# -*- coding: utf-8 -*-
"""号码反查按人算(同一个人登记在几份文件里只算一个);写法不同的同一处地址认作一个。数据都是编造的。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fac import info_extract as IE  # noqa: E402
from fac.address import group, split  # noqa: E402
from fac.idcard import check_digit  # noqa: E402
from fac.library import LEDGER_NAME  # noqa: E402
from test_info_extract import _xlsx  # noqa: E402

FULL = '北京市朝阳区太阳小区一号楼101'
ZS, WF = '110101199001012336', '11010119910505432' + check_digit('11010119910505432')
Q = lambda *a: None  # noqa: E731


@pytest.mark.parametrize('other', ['朝阳区太阳小区一号楼101', '北京朝阳区太阳小区1号楼101室', '北京市市辖区朝阳区太阳小区1栋101',
                                   '北京市北京市朝阳区 太阳小区１号楼101', '中国北京市朝阳区太阳小区一号楼一零一'])
def test_same_address(other):
    for strict in (False, True):
        got = group([other, FULL], strict)
        assert got[other] == got[FULL]


@pytest.mark.parametrize('a,b', [
    (FULL, '北京市朝阳区太阳小区二号楼101'), (FULL, '北京市朝阳区太阳小区一号楼102'), (FULL, '北京市丰台区太阳小区一号楼101'),
    (FULL, '吉林省长春市朝阳区太阳小区一号楼101'), ('北京市朝阳区', '北京市'), ('北京路8号', '北京市8号'),
    ('某区八一路1号', '某区81路1号')])
def test_different_address(a, b):
    assert set(group([a, b]).values()) == {a, b}


def test_ambiguous_and_strict():
    cc = '吉林省长春市朝阳区太阳小区一号楼101'
    short = '朝阳区太阳小区一号楼101'
    assert group([FULL, cc, short])[short] == short                       # 两个朝阳区,分不清
    bare = '太阳小区一号楼101'
    assert group([FULL, bare])[bare] == FULL and group([FULL, bare], True)[bare] == bare
    ks = '江苏省苏州市昆山市玉山镇一路3号'
    assert group([ks, '昆山市玉山镇一路3号'], True)['昆山市玉山镇一路3号'] == ks
    assert split('杭州西湖区文三路二十四号')[4] == '文三路24号'


def _lib(tmp_path, files):
    lib = tmp_path / 'lib'
    lib.mkdir()
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    head = ['姓名', '证件号码', '联系电话', '住址']
    for rel, rows in files.items():
        p = lib / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(_xlsx(head, rows))
    from openpyxl import load_workbook
    wb = load_workbook(IE.run(str(lib), log=Q)['out'])
    rows = [r for r in wb['按人汇总'].iter_rows(min_row=2, values_only=True) if r[1]]
    rev = [r for r in wb['号码反查'].iter_rows(min_row=2, values_only=True) if r[0] and r[1]]
    return rows, rev


def test_one_person_in_many_files_is_one(tmp_path):
    d = f'张三_{ZS}/其他数据/'
    rows, rev = _lib(tmp_path, {
        d + '【交通银行】登记.xlsx': [('张三', ZS, '13800000001', FULL)],
        d + '【建设银行】登记.xlsx': [('张三', '110101********2336', '13800000001', '朝阳区太阳小区1号楼101')],
        d + '【电信】登记.xlsx': [('张*', '1101**********2336', '13800000001', '')],
        '未分类/通讯录.xlsx': [('张三', '', '138-0000-0001', '')],
        '未分类/会员.xlsx': [('张三', 'E12345678', '13800000001', '')]})
    assert len(rows) == 1 and rows[0][0] == f'张三_{ZS}', [r[0] for r in rows]
    assert rows[0][7].startswith(FULL) and '\n' not in rows[0][7]
    assert not rev


def test_different_people_still_listed(tmp_path):
    rows, rev = _lib(tmp_path, {
        f'张三_{ZS}/其他数据/【交通银行】登记.xlsx': [('张三', ZS, '13800000001', FULL)],
        f'张三_{ZS}/其他数据/【电信】登记.xlsx': [('张三', ZS, '13800000001', '')],
        f'王芳_{WF}/其他数据/【建设银行】登记.xlsx': [('王芳', WF, '13800000001', '朝阳区太阳小区1号楼101')],
        '未分类/a.xlsx': [('张三', '', '13900000009', '')]})                 # 只是同名,号码不同:不并
    assert [r[2] for r in rows] == ['张三', '王芳', '张三']
    got = {r[0]: r for r in rev}
    assert set(got) == {'手机号 / 电话', '地址'}
    ph = got['手机号 / 电话']
    assert ph[2] == 2 and ph[3].split('\n') == [f'张三_{ZS}', f'王芳_{WF}']
    assert '张三:交通银行、电信' in ph[4].split('\n') and '王芳:建设银行' in ph[4].split('\n')
    assert got['地址'][1] == FULL and got['地址'][2] == 2
