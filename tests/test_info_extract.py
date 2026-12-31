# -*- coding: utf-8 -*-
"""人员信息表:各银行预留的手机号、地址去重汇总;同一号码在几个人名下的反查出来。"""
import io
import os
import sys

import pytest

pytest.importorskip('pandas')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flow_samples import ccb_xlsx  # noqa: E402
from fac import accounts as A, info_extract as IE  # noqa: E402
from fac.library import LEDGER_NAME  # noqa: E402

Q = lambda m: None  # noqa: E731


def _opening(rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(['户名', '证件号码', '账号', '卡号', '开户行', '开户网点', '开户日期', '联系电话', '联系地址', '工作单位'])
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_extract(tmp_path):
    lib = tmp_path / 'lib'
    (lib / LEDGER_NAME).parent.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    z = lib / '张三_110101199001012336' / '银行流水'
    l = lib / '李四_110101199202023456' / '银行流水'
    z.mkdir(parents=True)
    l.mkdir(parents=True)
    (z / '建行开户.xlsx').write_bytes(_opening([
        ('张三', '110101199001012336', '2301', '6217001', '中国建设银行股份有限公司', '北京分行', '2015-03-02',
         '13800000001', '北京市朝阳区某路1号', '某某公司'),
        ('张三', '110101199001012336', '2302', '', '中国建设银行股份有限公司', '北京分行', '2016-03-02',
         '138-0000-0001', '北京市朝阳区某路1号', '某某公司')]))
    (z / '工行开户.xlsx').write_bytes(_opening([
        ('张三', '110101199001012336', '0200', '6222002', '中国工商银行', '杭州分行', '2018-01-01',
         '13900000002、13800000001', '杭州市西湖区某街2号', '')]))
    (z / '建行流水.xlsx').write_bytes(ccb_xlsx())
    (l / '农行开户.xlsx').write_bytes(_opening([
        ('李四', '110101199202023456', '6228', '', '中国农业银行', '杭州分行', '2019-01-01',
         '13900000002', '杭州市西湖区某街2号', '')]))
    A.run_on_folder(str(lib), summary=True, tidy=True, log=Q, workers=1)      # 有汇总表时流水不再读
    res = IE.run(str(lib), log=Q)
    assert res['people'] == 2 and res['records'] == 4 and res['reverse'] == 2
    from openpyxl import load_workbook
    wb = load_workbook(res['out'])
    rows = list(wb['按人汇总'].iter_rows(min_row=2, values_only=True))
    zs = next(r for r in rows if r[0].startswith('张三'))
    assert zs[1] == '个人' and zs[3] == '110101199001012336'
    ph = zs[6].split('\n')
    assert ph[0].startswith('13800000001(') and set(ph[0][12:-1].split('、')) == {'中国建设银行', '中国工商银行'}
    assert ph[1:] == ['13900000002(中国工商银行)']
    assert zs[11] == 2 and zs[13] == 5 and zs[14] == 3
    # 工作单位、职业紧跟在证件号后面;三页都有表格线(空格子也有,最下面的说明没有)
    for name, i in (('按人汇总', 4), ('逐条明细', 3)):
        head = [c.value for c in wb[name][1]]
        assert head[i - 1].startswith('证件号') and head[i].startswith('工作单位') and head[i + 1].startswith('职业')
    assert zs[4].startswith('某某公司(')
    for name in ('按人汇总', '逐条明细', '号码反查'):
        for row in wb[name].iter_rows(min_row=1, max_row=3):
            assert all(c.border.left.style and c.border.right.style and c.border.top.style and c.border.bottom.style
                       for c in row), name
    ws = wb['按人汇总']
    assert ws.cell(ws.max_row, 1).value.startswith('说明') and not ws.cell(ws.max_row, 1).border.left.style
    rev = list(wb['号码反查'].iter_rows(min_row=2, max_row=3, values_only=True))
    assert {r[1] for r in rev} == {'13900000002', '杭州市西湖区某街2号'} and all(r[2] == 2 for r in rev)
    assert len(list(wb['逐条明细'].iter_rows(min_row=2))) == 4
    # 摘录表在归档库根目录,不当材料
    from fac.library import Library
    assert Library(str(lib)).sync()['unregistered'] >= 0


def test_phone_normalize():
    assert IE._phones('+86 13800000001;010-12345678、无') == ['13800000001', '010-12345678']
    assert IE._phones('') == [] and IE._phones('0000000') == []


def _xlsx(head, rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(['某某市场监督管理局 登记信息'])
    ws.append(head)
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_generic_tables_company_and_related(tmp_path):
    """工商登记、户籍这类非银行的表也摘;表里出现的别的人(法定代表人、家属)单独成「关联人」行。"""
    lib = tmp_path / 'lib'
    lib.mkdir()
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    co = lib / '某某科技有限公司_91110000MA01ABCD1X' / '其他数据'
    zs = lib / '张三_110101199001012336' / '其他数据'
    co.mkdir(parents=True)
    zs.mkdir(parents=True)
    (co / '【市场监管局】工商登记.xlsx').write_bytes(_xlsx(
        ['企业名称', '统一社会信用代码', '法定代表人', '注册地址', '联系电话', '联系人', '电子邮箱'],
        [('某某科技有限公司', '91110000MA01ABCD1X', '张三', '北京市海淀区某路8号', '010-62345678', '王五',
          'a@b.cn')]))
    (zs / '【公安局】户籍信息.xlsx').write_bytes(_xlsx(
        ['姓名', '公民身份号码', '性别', '出生日期', '户籍地址', '联系电话', '与户主关系'],
        [('张三', '110101199001012336', '男', '1990-01-01', '北京市朝阳区某路1号', '13800000001', '户主'),
         ('王芳', '110101199105054321', '女', '1991-05-05', '北京市朝阳区某路1号', '13700000003', '妻')]))
    res = IE.run(str(lib), log=Q)
    assert res['people'] == 3 and res['records'] == 3
    from openpyxl import load_workbook
    wb = load_workbook(res['out'])
    rows = {r[0]: r for r in wb['按人汇总'].iter_rows(min_row=2, values_only=True) if r[0]}
    c = rows['某某科技有限公司_91110000MA01ABCD1X']
    assert c[1] == '单位' and c[8].startswith('张三(市场监管局)') and c[9].startswith('王五') and c[10].startswith('a@b.cn')
    assert '010-62345678' in c[6] and '海淀区' in c[7]
    z = rows['张三_110101199001012336']
    assert z[1] == '个人' and '13800000001(公安局)' in z[6]
    w = rows['王芳_110101199105054321']
    assert w[1] == '关联个人' and w[15] == '张三_110101199001012336'
    rev = list(wb['号码反查'].iter_rows(min_row=2, values_only=True))
    assert any(r[1] == '北京市朝阳区某路1号' and r[2] == 2 for r in rev)
    assert IE.is_stale(str(lib))[0] is False


def test_gender_birth_only_not_listed(tmp_path):
    """只摘到性别、出生日期的登记不单独占一条;性别、出生日期仍进「按人汇总」,没有别的登记的人留一条。"""
    lib = tmp_path / 'lib'
    d = lib / '张三_110101199001012336' / '其他数据'
    d.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    (d / '【移民局】出入境.xlsx').write_bytes(_xlsx(
        ['姓名', '证件号码', '性别', '出生日期'],
        [('张三', '110101199001012336', '男', '1990-01-01')] * 3
        + [('王芳', '110101199105054321', '女', '1991-05-05')] * 2))
    (d / '【电信】登记.xlsx').write_bytes(_xlsx(
        ['姓名', '证件号码', '联系电话'], [('张三', '110101199001012336', '13800000001')]))
    res = IE.run(str(lib), log=Q)
    from openpyxl import load_workbook
    wb = load_workbook(res['out'])
    det = [r for r in wb['逐条明细'].iter_rows(min_row=2, values_only=True)]
    assert [(r[1], r[5]) for r in det] == [('张三', '电信'), ('王芳', '移民局')] and res['records'] == 2
    rows = {r[2]: r for r in wb['按人汇总'].iter_rows(min_row=2, values_only=True) if r[2]}
    assert rows['张三'][14] == 1
    for ws in wb.worksheets:                                       # 性别、出生日期不进表,数据包里照样有
        assert not {'性别', '出生日期'} & {c.value for c in ws[1]}
    z = next(r for r in IE.summarize(IE.collect(str(lib), log=Q))[0] if r[2] == '张三')
    assert z[11:13] == ['男', '1990-01-01']
    assert rows['王芳'][15] == '张三_110101199001012336'


def test_remarks_kept_on_regenerate(tmp_path):
    """「备注」列给用户填:重新生成、文件夹改了名都带过来;人不在了的写在表下面,不丢。"""
    from openpyxl import load_workbook
    lib = tmp_path / 'lib'
    (lib / LEDGER_NAME).parent.mkdir()
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    head = ['姓名', '证件号码', '联系电话']
    for n, i, p in (('张三', '110101199001012336', '13800000001'), ('李四', '110101199202023456', '13800000002')):
        (lib / f'{n}_{i}' / '其他数据').mkdir(parents=True)
        (lib / f'{n}_{i}' / '其他数据' / '登记.xlsx').write_bytes(_xlsx(head, [(n, i, p)]))
    out = IE.run(str(lib), log=Q)['out']

    def notes():
        ws = load_workbook(out)['按人汇总']
        assert ws.cell(1, ws.max_column).value == '备注'
        return {r[2]: r[-1] for r in ws.iter_rows(min_row=2, values_only=True) if r[2]}, \
            [r[0] for r in ws.iter_rows(min_row=2, values_only=True) if r[0] and not r[2]]
    assert notes()[0] == {'张三': None, '李四': None}
    wb = load_workbook(out)
    ws = wb['按人汇总']
    for row in ws.iter_rows(min_row=2):
        if row[2].value:
            row[-1].value = f'{row[2].value}的备注:重点'
    wb.save(out)
    zs = lib / '张三_110101199001012336'
    zs.rename(lib / '张三_110101199001012336_重点')
    assert IE.run(str(lib), log=Q) and notes()[0] == {'张三': '张三的备注:重点', '李四': '李四的备注:重点'}
    import shutil
    shutil.move(str(lib / '李四_110101199202023456'), str(tmp_path / 'away'))
    for _ in range(2):
        IE.run(str(lib), log=Q)
        got, below = notes()
        assert got == {'张三': '张三的备注:重点'} and any('李四的备注:重点' in t for t in below)
    shutil.move(str(tmp_path / 'away'), str(lib / '李四_110101199202023456'))
    IE.run(str(lib), log=Q)
    assert notes()[0]['李四'] == '李四的备注:重点' and not any('李四' in t for t in notes()[1])


def test_flow_like_table_not_extracted(tmp_path):
    d = tmp_path / 'x'
    d.mkdir()
    (d / '明细.xlsx').write_bytes(_xlsx(['姓名', '证件号码', '交易金额', '交易日期'],
                                        [('张三', '110101199001012336', '100', '2024-01-01')]))
    assert IE.collect(str(d), log=Q) == []


def test_old_file_name_replaced(tmp_path):
    """旧版本生成的《涉案信息摘录.xlsx》:重新生成时换成《人员信息表_软件生成.xlsx》,不留两份。"""
    from fac import info_extract as IE
    (tmp_path / '涉案信息摘录.xlsx').write_bytes(b'old')
    rec = {'name': '张三', 'id': '', 'phones': ['13800000000'], 'address': '', 'work': '', 'job': '', 'legal': '',
           'contact': '', 'email': '', 'gender': '', 'birth': '', 'open_date': '', 'status': '', 'bank': '工商银行',
           'branch': '', 'account': '', 'card': '', 'person': '张三', 'file': 'x.xlsx', 'row': 2}
    IE.write(str(tmp_path), [rec])
    assert (tmp_path / '人员信息表_软件生成.xlsx').is_file()
    assert not (tmp_path / '涉案信息摘录.xlsx').exists()
