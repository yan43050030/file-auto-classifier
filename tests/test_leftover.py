# -*- coding: utf-8 -*-
"""「手动放入的材料」不是一个人:不进人员索引,数据包里不当人员;留下的文件下次整理接着归档。数据全部编造。"""
import csv
import os

import openpyxl

from fac import checkup, export_pkg, layout, leftover
from fac.library import SPECIAL_FOLDERS, Library

ID1, ID2 = '110101199001012336', '11010119900307109X'
HEAD = ['户名', '证件号码', '账号', '交易日期', '借贷标志', '交易金额', '余额', '对方户名', '摘要']


def flow(path, name, code, n=3):
    wb = openpyxl.Workbook()
    wb.active.append(HEAD)
    for i in range(n):
        wb.active.append([name, code, '62220212345678901' + code[-2:].replace('X', '0'), f'2024-03-0{i + 1}', '借', '5.00', f'{100 - 5 * i}.00', '李四', '货款'])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def rows(lib, name):
    with open(lib / '案件数据包' / name, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def make(tmp_path):
    lib = tmp_path / '库'
    src = tmp_path / '来'
    flow(src / f'张三_{ID1}_工商银行流水.xlsx', '张三', ID1)
    from fac.pipeline import JobOptions, run_job
    from fac.roster import Roster
    lib.mkdir()
    run_job(JobOptions([str(src)], str(lib), Roster.from_text(f'张三 {ID1}'), unit_mode='category', short_names=True, auto_id=True,
                       empty_detect=True, lib_roster=True, account_summary=True, tidy_flows=False),
            lambda *a: None, lambda *a: None, lambda *a: None)
    assert (lib / f'张三_{ID1}').is_dir(), os.listdir(lib)
    return lib


def test_names():
    for n in ('手动放入的材料', '手动放入的材料 (2)', '手动放入的材料_2'):
        assert n in SPECIAL_FOLDERS and n in SPECIAL_FOLDERS - {'未分类'}
    assert '张三' not in SPECIAL_FOLDERS and '未分类' not in SPECIAL_FOLDERS - {'未分类'}


def test_leftover_is_not_a_person(tmp_path):
    lib = make(tmp_path)
    box = lib / '手动放入的材料'
    flow(box / '甲.xlsx', '张三', ID1, 4)
    (box / '说明.txt').write_text('没有名字', encoding='utf-8')
    flow(box / '原文件备份_归档前_20270101_000000' / '旧.xlsx', '张三', ID1, 5)
    assert '手动放入的材料' not in Library(str(lib)).existing
    assert str(box) not in layout.own_dirs(str(lib))
    export_pkg.export(str(lib), log=lambda *a: None)
    for f in ('人员.csv', '登记明细.csv', '归档文件.csv', '账户.csv', '交易.csv', '协查资料.csv'):
        if (lib / '案件数据包' / f).exists():
            for r in rows(lib, f):
                assert '手动放入' not in next(iter(r.values())), (f, r)
    got = {r['文件名'] if '文件名' in r else r['归档路径'].split('/')[-1]: r['人员文件夹'] for r in rows(lib, '归档文件.csv')}
    assert got['甲.xlsx'] == f'张三_{ID1}' and got['说明.txt'] == '未分类' and '旧.xlsx' not in got


def test_next_run_archives_leftover(tmp_path):
    lib = make(tmp_path)
    box = lib / '手动放入的材料'
    flow(box / f'王五_{ID2}_建设银行流水.xlsx', '王五', ID2)
    flow(box / '你分的' / '乙.xlsx', '王五', ID2, 5)
    scan = checkup.inspect(str(lib))
    res = checkup.run(scan, {'loose'}, log=lambda *a: None)
    assert any(ID2 in n for n in os.listdir(lib))
    assert [os.path.basename(f) for f in res['left_loose']] == ['乙.xlsx'] and (box / '你分的' / '乙.xlsx').exists()
    (box / '你分的' / '乙.xlsx').unlink()
    assert leftover.clean(str(lib)) == [] and not box.exists()


def test_own_folder_name_not_used_as_a_person(tmp_path):
    lib = make(tmp_path)
    flow(lib / '补充反馈' / '甲.xlsx', '赵六', ID2)
    wb = openpyxl.Workbook()
    wb.active.append(['姓名', '身份证号', '手机号', '住址'])
    wb.active.append(['赵六', ID2, '13800000001', '某市某路1号'])
    wb.active.append(['钱七', '110101198505051234', '13800000002', '某市某路2号'])
    wb.save(lib / '补充反馈' / '登记.xlsx')
    export_pkg.export(str(lib), log=lambda *a: None)
    for r in rows(lib, '人员.csv'):
        if r['人员 / 企业'] == '补充反馈':
            assert r['姓名 / 名称'] == '' and r['证件号 / 信用代码'] == ''
        assert r['姓名 / 名称'] != '补充反馈'
    assert {'赵六', '钱七'} <= {n for r in rows(lib, '人员.csv') for n in r['姓名 / 名称'].split('、')}
