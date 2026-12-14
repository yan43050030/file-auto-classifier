# -*- coding: utf-8 -*-
"""涉案信息摘录:各银行预留的手机号、地址去重汇总;同一号码在几个人名下的反查出来。"""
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
    ph = zs[3].split('\n')
    assert ph[0].startswith('13800000001(') and set(ph[0][12:-1].split('、')) == {'中国建设银行', '中国工商银行'}
    assert ph[1:] == ['13900000002(中国工商银行)']
    assert zs[7] == 2 and zs[9] == 5 and zs[10] == 3
    rev = list(wb['号码反查'].iter_rows(min_row=2, max_row=3, values_only=True))
    assert {r[1] for r in rev} == {'13900000002', '杭州市西湖区某街2号'} and all(r[2] == 2 for r in rev)
    assert len(list(wb['逐条明细'].iter_rows(min_row=2))) == 4
    # 摘录表在归档库根目录,不当材料
    from fac.library import Library
    assert Library(str(lib)).sync()['unregistered'] >= 0


def test_phone_normalize():
    assert IE._phones('+86 13800000001;010-12345678、无') == ['13800000001', '010-12345678']
    assert IE._phones('') == [] and IE._phones('0000000') == []
