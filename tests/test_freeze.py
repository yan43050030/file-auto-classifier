# -*- coding: utf-8 -*-
"""整理后的流水表只冻结首行,左边的列不冻结;以前整理过的升级时一起改。数据是编造的。"""
from flow_samples import icbc_csv
from openpyxl import load_workbook

from fac import accounts as A
from fac import own_account as OA

PAGES = ('整理后流水', '对手透视', '透视数据')


def _frozen(p):
    return {ws.title: ws.freeze_panes for ws in load_workbook(p) if ws.title.startswith(PAGES)}


def test_only_first_row_frozen(tmp_path):
    f = tmp_path / '张三_工商银行_流水.csv'
    f.write_bytes(icbc_csv())
    _st, out = A.tidy_file(str(f), str(tmp_path))
    assert _frozen(out) == dict.fromkeys(PAGES, 'A2')
    # 装作是旧版整理的:左边两列也冻结着、没有新的标记
    wb = load_workbook(out)
    wb['整理后流水'].freeze_panes = wb['对手透视'].freeze_panes = 'C2'
    del wb.custom_doc_props[OA.MARK]
    OA.finish_book(wb, [], None)
    wb.save(out)
    assert _frozen(out) == dict.fromkeys(PAGES, 'A2')


def test_summary_and_flow_book_freeze_rows_only(tmp_path):
    d = tmp_path / '张三_110101199001012336' / '银行流水'
    d.mkdir(parents=True)
    (d / '张三_工商银行_流水.csv').write_bytes(icbc_csv())
    A.build(str(d.parent), summary=True, tidy=True, log=lambda *_: None)
    made = [p for p in d.glob('*.xlsx') if '原件' not in p.name]
    assert made
    for p in made:
        for ws in load_workbook(p):
            assert not ws.freeze_panes or ws.freeze_panes.startswith('A'), (p.name, ws.title, ws.freeze_panes)
