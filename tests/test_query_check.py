# -*- coding: utf-8 -*-
"""查询情况汇总表:按人归、不当流水,和疑似空值、收到的材料对照。全部是编造数据。"""
import os
from pathlib import Path

import openpyxl
import pytest
from flow_samples import icbc_csv
from openpyxl import Workbook

from fac import assets, query_check as QC, subject
from fac.pipeline import JobOptions, run_job
from fac.roster import Roster

Z, L = '110101199001012336', '110101198505050011'
HEAD = ['审批单', '查询主体类别', '名称', '证件类型', '查询号码', '协查单位', '查询项', '查询状态', '申请时间', '反馈时间', '是否有结果', '交易开始时间', '交易结束时间']
ASKED = [('中国工商银行', '账户信息、交易明细', '已反馈', '有结果'), ('中国农业银行', '账户信息、交易明细', '已反馈', '无结果'),
         ('中国银行', '账户信息、交易明细', '已反馈', '有结果'), ('中国建设银行', '账户信息、交易明细', '待反馈', ''),
         ('公安部', '机动车信息', '已反馈', '有结果')]


def query_book(path, people, asked=ASKED, merged=False):
    wb = Workbook()
    ws = wb.active
    ws.append(HEAD)
    for who, code in people:
        top = ws.max_row + 1
        for i, (unit, item, status, result) in enumerate(asked):
            ws.append((['调证字1号', '个人', who, '身份证', code] if i == 0 else [None] * 5)
                      + [unit, item, status, '2025-01-02 10:00:00', '2025-01-05 10:00:00' if status == '已反馈' else '', result, '2020-01-01', '2025-01-01'])
        if merged:
            for c in 'ABCDE':
                ws.merge_cells(f'{c}{top}:{c}{ws.max_row}')
    wb.save(path)


def empty_book(path):
    wb = Workbook()
    wb.active.append(['交易时间', '金额'])
    wb.save(path)


def archive(tmp, people=(('张三', Z),), roster='', **kw):
    src, lib = tmp / '反馈', tmp / '库'
    src.mkdir()
    query_book(src / '查询情况汇总表.xlsx', people, **kw)
    (src / f'张三_{Z}_中国工商银行_流水.csv').write_bytes(icbc_csv())
    for bank in ('中国银行', '中国农业银行', '招商银行'):
        empty_book(src / f'张三_{Z}_{bank}_交易明细.xlsx')
    logs = []
    run_job(JobOptions([str(src)], str(lib), Roster.from_text(roster), unit_mode='category', account_summary=True, extract_info=True, auto_id=True,
                       lib_roster=True, empty_detect=True),
            log=logs.append, progress=lambda *a: None, ask_password=lambda *a: None, done_cb=lambda s: None)
    return lib, logs


def pages(lib):
    wb = openpyxl.load_workbook(lib / '反馈核对表_软件生成.xlsx')
    return {s: [dict(zip([c.value for c in wb[s][2]], [v or '' for v in r])) for r in wb[s].iter_rows(min_row=3, values_only=True)]
            for s in QC.SHEETS if s in wb.sheetnames}


@pytest.mark.parametrize('merged', [False, True])
def test_no_result_proves_empty_and_result_flags_it(tmp_path, merged):
    lib, _logs = archive(tmp_path, merged=merged)
    assert [p for p in lib.rglob('*查询情况汇总表.xlsx') if '其他数据' in p.parts and Z in str(p)]
    p = pages(lib)
    got = {r['协查单位']: r['核对结论'] for r in p['查询情况核对']}
    assert got == {'中国工商银行': QC.OK, '中国农业银行': QC.NONE, '中国银行': QC.VOID, '公安部': QC.LOST}
    assert p['查询情况核对'][0]['核对结论'] == QC.VOID                    # 要核对的排最前
    assert [r['协查单位'] for r in p['等反馈']] == ['中国建设银行']
    empty = {r['疑似空值文件'].split('_')[-2]: r['核对结论'] for r in p['疑似空值核对']}
    assert empty == {'中国银行': QC.CLASH, '中国农业银行': QC.SURE, '招商银行': QC.ABSENT}      # 清单里没有的不猜


@pytest.mark.parametrize('roster', ['', f'张三 {Z}\n李四 {L}'])
def test_two_people_are_split_and_judged_apart(tmp_path, roster):
    lib, _ = archive(tmp_path, (('张三', Z), ('李四', L)), roster=roster)
    assert list((lib / '原始反馈').glob('*查询情况汇总表.xlsx'))
    mine = [d for d in lib.iterdir() if L in d.name]
    assert len(mine) == 1
    rows = pages(lib)['查询情况核对']
    if not roster:                       # 别的文件只认出证号的,也并到同一个「姓名_证号」里
        assert not (lib / Z).exists() and {r['核对结论'] for r in rows if Z in r['人员 / 企业']} >= {QC.OK, QC.VOID}
    li = {r['协查单位']: r['核对结论'] for r in rows if L in r['人员 / 企业']}
    assert li == {'中国工商银行': QC.LOST, '中国农业银行': QC.NONE, '中国银行': QC.LOST, '公安部': QC.LOST}
    info = openpyxl.load_workbook(next(lib.glob('人员信息表*.xlsx'))) if list(lib.glob('人员信息表*.xlsx')) else None
    assert info is None or not any('证件类型' == c for ws in info for r in ws.iter_rows(min_row=3, values_only=True) for c in r)
    # 拆出来的每一行都带着是谁,和从原表读的标识一样
    book = next(mine[0].rglob('*查询情况汇总表.xlsx'))
    part = assets.book_of(book.read_bytes(), '').records
    whole = assets.book_of(next((lib / '原始反馈').glob('*.xlsx')).read_bytes(), '').records
    assert len(part) == len(ASKED) and {r.id_no for r in part} == {L}
    assert {r.key for r in part} < {r.key for r in whole}


def test_result_without_folder_is_not_judged(tmp_path):
    (tmp_path / '张三').mkdir()
    (tmp_path / '未分类').mkdir()
    query_book(tmp_path / '未分类' / '查询情况汇总表.xlsx', [('王五', '')])
    items = [assets.Item('', str(tmp_path / '未分类' / '查询情况汇总表.xlsx'), '未分类/查询情况汇总表.xlsx', '查询情况汇总表.xlsx', '', '',
                         assets.book_of((tmp_path / '未分类' / '查询情况汇总表.xlsx').read_bytes(), '').records, [])]
    qs, voids = QC.rows_of(str(tmp_path), items)
    assert {q['check'] for q in qs if q['state'] == '有结果'} == {QC.PLAIN} and voids == []


def test_no_result_but_content_is_flagged_and_rerun_keeps_one_copy(tmp_path):
    asked = [('中国工商银行', '交易明细', '已反馈', '无结果')]
    lib, _ = archive(tmp_path, asked=asked)
    assert [r['核对结论'] for r in pages(lib)['查询情况核对']] == [QC.ODD]
    before = openpyxl.load_workbook(lib / '反馈核对表_软件生成.xlsx').sheetnames
    QC.update(str(lib), log=lambda *_: None)
    assert openpyxl.load_workbook(lib / '反馈核对表_软件生成.xlsx').sheetnames == before


def test_later_answer_wins(tmp_path):
    asked = [('中国农业银行', '交易明细', '待反馈', ''), ('中国农业银行', '交易明细', '已反馈', '无结果')]
    lib, _ = archive(tmp_path, asked=asked)
    p = pages(lib)
    assert [r['核对结论'] for r in p['查询情况核对']] == [QC.NONE] and '等反馈' not in p


def test_other_tables_are_not_query_lists(tmp_path):
    empty_book(tmp_path / '查询反馈.xlsx')
    assert not subject.is_query_list(str(tmp_path / '查询反馈.xlsx'))
    assert not subject.is_query_list(os.path.join(str(tmp_path), '没有这个文件_查询.xlsx'))
    assert Path(tmp_path).exists()
