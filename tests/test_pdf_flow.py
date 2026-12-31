# -*- coding: utf-8 -*-
"""带文字层的 PDF 流水进识别(Issue #14 第 0 期):有框线 / 无框线表格、跨页重复表头、
表格上方的户名账号、文字页加扫描页混排、整份扫描件报明原因。样例在 tests/fixtures/pdf/,数据是编的。"""
import os
import shutil
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import openpyxl

from fac import accounts as A
from fac import pdf_flow

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'pdf')


def _read(name):
    with open(os.path.join(FIX, name), 'rb') as fp:
        return fp.read()


def _parse(name):
    from fac import parse_cache
    return parse_cache.parse_flow(name, _read(name))


def test_text_pdf_lined_and_unlined():
    for name in ('流水_有框线.pdf', '流水_无框线.pdf'):
        p = _parse(name)
        assert p.res, (name, p.error)
        recs = p.res.records
        assert len(recs) == 30, name                         # 两页,第 2 页重复的表头不算交易
        assert p.res.meta['pdf_text_pages'] == [1, 2] and p.res.meta['pdf_image_pages'] == []
        assert str(recs[0]['amount']) == '1000.00' and recs[0]['counterpart'] == '对手0'
        assert p.res.meta.get('format') == 'PDF(文字层)'


def test_scanned_pdf_reports_reason():
    p = _parse('流水_扫描件.pdf')
    assert not p.res and '扫描版 PDF' in p.error
    try:
        pdf_flow.read_pdf(_read('流水_扫描件.pdf'))
        assert False
    except pdf_flow.ScannedPDF:
        pass


def test_mixed_pdf_summary_tidy(tmp_path):
    d = tmp_path / '张三_110101199003078515'
    flow = d / '银行流水'
    flow.mkdir(parents=True)
    for n in ('流水_有框线.pdf', '流水_文字页加扫描页.pdf', '流水_扫描件.pdf'):
        shutil.copy(os.path.join(FIX, n), flow / n)
    r = A.summarize(A.flow_files(str(flow)), who_name='张三', person_dir=str(d))
    accs = [a for a in r['accounts'] if a['count']]
    assert len(accs) == 1 and accs[0]['account'] == '6222111122223333'   # 表格上方的账号认出来了
    assert accs[0]['count'] == 30                                          # 两份重叠的 15 笔只算一次
    files = {f['file']: f for f in r['files']}
    assert files['流水_扫描件.pdf']['ok'] is False
    assert files['流水_文字页加扫描页.pdf']['quality']['pdf_image_pages'] == [2]

    out, _s, n = A.build(str(d), summary=True, tidy=True, log=lambda *a: None)
    ws = openpyxl.load_workbook(out)['文件情况']
    text = {r[0]: r for r in ws.iter_rows(values_only=True) if r and r[0]}
    key = next(k for k in text if k.startswith('流水_文字页加扫描页'))
    assert '第 2 页是图片' in text[key][6]
    assert text['流水_扫描件.pdf'][2] == '未计入' and '扫描版 PDF' in text['流水_扫描件.pdf'][6]
    # 文字层 PDF 照常整理成 xlsx(整理页、透视表),原件留底;扫描件不动
    names = set(os.listdir(flow))
    assert {'流水_有框线_软件整理.xlsx', '流水_文字页加扫描页_软件整理.xlsx', '流水_扫描件.pdf', A.ORIG_DIR} <= names
    assert os.path.isfile(flow / A.ORIG_DIR / '流水_有框线.pdf')


def test_pages_text():
    assert A._pages_text([1, 2, 3, 5, 7, 8]) == '1-3、5、7-8'
