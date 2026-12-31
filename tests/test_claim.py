# -*- coding: utf-8 -*-
"""认领「未分类」:按开户信息的户名 / 证号 / 卡号把未分类里的开户信息和流水放到人。"""
import os
import sys
import zipfile

import pytest

pytest.importorskip('pandas')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flow_samples import ccb_xlsx, icbc_csv, opening_xlsx, simple_csv  # noqa: E402
from fac import accounts as A, claim as C  # noqa: E402
from fac.library import LEDGER_NAME, Library  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402

ID = '110101199001012336'      # 样例开户信息里张三的证号


def _lib(tmp_path):
    lib = tmp_path / 'lib'
    unc = lib / '未分类'
    unc.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    return lib, unc


def test_opening_and_flows_claimed_by_card(tmp_path):
    """开户信息认出张三(证号);卡号对得上的流水跟过去;认不出的留在未分类并写明原因。"""
    lib, unc = _lib(tmp_path)
    (unc / '农行开户信息.xlsx').write_bytes(opening_xlsx())
    # 流水里没写户名,只有本方账号 —— 账号在张三的开户信息里
    (unc / '建行明细.csv').write_bytes(simple_csv('', '2301000000000000001',
                                                [('2024-01-02', '10:00:00', '100', '', '100', '李四', '6222', '转账')]))
    (unc / '某某明细.csv').write_bytes(simple_csv('', '9999000000000000009',
                                                [('2024-01-02', '10:00:00', '100', '', '100', '李四', '6222', '转账')]))
    (unc / '说明.xlsx').write_bytes(b'not a sheet')
    pl = C.plan(str(lib), log=lambda m: None)
    got = {i['rel']: i for i in pl['items']}
    who = f'张三_{ID}'
    assert got[os.path.join('未分类', '农行开户信息.xlsx')]['folder'] == who
    fl = got[os.path.join('未分类', '建行明细.csv')]
    assert fl['folder'] == who and '卡号' in fl['basis'] and fl['kind'] == '银行流水'
    left = {x['rel']: x['why'] for x in pl['left']}
    assert '对不上' in left[os.path.join('未分类', '某某明细.csv')]
    res = C.run(str(lib), log=lambda m: None, the_plan=pl)
    assert res['moved'] == 2 and res['people'] == 1
    flow = lib / who / '银行流水'
    assert (flow / '农行开户信息.xlsx').is_file() and (flow / '建行明细_软件整理.xlsx').is_file()   # 顺带清洗
    assert (flow / '账户汇总_张三_软件生成.xlsx').is_file()
    assert (unc / '某某明细.csv').is_file()


def test_flow_with_holder_name_and_existing_person(tmp_path):
    """流水自己写了户名 + 证号:并进归档库里已有的这个人;只写户名且归档库里同名唯一:并进去。"""
    lib, unc = _lib(tmp_path)
    (lib / f'张三_{ID}' / '银行流水').mkdir(parents=True)
    (unc / '建行.xlsx').write_bytes(ccb_xlsx())            # 户名张三、证号、账号都有
    (unc / '工行.csv').write_bytes(icbc_csv())             # 只有户名张三
    pl = C.plan(str(lib), log=lambda m: None)
    got = {os.path.basename(i['rel']): i for i in pl['items']}
    assert got['建行.xlsx']['folder'] == f'张三_{ID}' and '证件号码' in got['建行.xlsx']['basis']
    assert got['工行.csv']['folder'] == f'张三_{ID}'
    assert not pl['left']


def test_same_name_different_people_not_merged(tmp_path):
    """归档库里有两个同名的张三:只写户名的流水分不清,不动。"""
    lib, unc = _lib(tmp_path)
    (lib / '张三_110101199001010015').mkdir()
    (lib / '张三_110101199001010023').mkdir()
    (unc / '工行.csv').write_bytes(icbc_csv())
    pl = C.plan(str(lib), log=lambda m: None)
    assert not pl['items'] and '2 个同名' in pl['left'][0]['why']


def test_pipeline_unclassified_then_claim_keeps_ledger(tmp_path):
    """归档时进了未分类(已清洗过)的流水,认领后归档记录跟到新位置、原件留底一起挪,同步不报丢失。"""
    src = tmp_path / 'in'; src.mkdir()
    with zipfile.ZipFile(src / '农业银行.zip', 'w') as z:
        z.writestr('开户资料查询结果.xlsx', opening_xlsx())
        z.writestr('交易明细.csv', simple_csv('', '6228480000000000003',
                                          [('2024-01-02', '10:00:00', '100', '', '100', '李四', '6222', '转账')]))
    out = tmp_path / 'out'
    run_job(JobOptions([str(src)], str(out), Roster([]), intelligent=False, content_match=False,
                       auto_id=False, unit_mode='category', account_summary=True, tidy_flows=True),
            log=lambda m: None, progress=lambda *a: None, ask_password=lambda n, a: None,
            done_cb=lambda r: None)
    assert list((out / '未分类').rglob('*交易明细_软件整理.xlsx'))                   # 未分类里已清洗
    res = C.run(str(out), log=lambda m: None)
    assert res['moved'] == 2
    flow = out / f'张三_{ID}' / '银行流水'
    assert list(flow.glob('*交易明细*.xlsx')) and list((flow / A.ORIG_DIR).glob('*交易明细*.csv'))
    assert not list((out / '未分类').rglob('*交易明细*'))
    st = Library(str(out)).sync()
    assert st['gone'] == 0 and st['unregistered'] == 0


def test_archive_auto_claims_opening_and_flows_of_two_banks(tmp_path):
    """开始归档时自动认领:文件名里都没有人名,开户信息认出张三,
    这家银行和别家银行的流水按卡号跟过去,开户信息和流水都在 张三_证号/银行流水 里。"""
    src = tmp_path / 'in'; src.mkdir()
    row = [('2024-01-02', '10:00:00', '100', '', '100', '李四', '6222', '转账')]
    with zipfile.ZipFile(src / '农业银行.zip', 'w') as z:
        z.writestr('开户资料查询结果.xlsx', opening_xlsx())
        z.writestr('交易明细.csv', simple_csv('', '6228480000000000003', row))
    with zipfile.ZipFile(src / '建设银行.zip', 'w') as z:
        z.writestr('查询结果.csv', simple_csv('', '2301000000000000001', row))
    out = tmp_path / 'out'
    got = {}
    run_job(JobOptions([str(src)], str(out), Roster([]), intelligent=False, content_match=False,
                       auto_id=False, unit_mode='category', account_summary=True, tidy_flows=True,
                       auto_claim=True),
            log=lambda m: None, progress=lambda *a: None, ask_password=lambda n, a: None,
            done_cb=got.update)
    flow = out / f'张三_{ID}' / '银行流水'
    names = sorted(p.name for p in flow.iterdir() if p.is_file())
    assert any('开户资料' in n for n in names), names
    assert any('交易明细' in n for n in names) and any('查询结果' in n for n in names), names
    assert (flow / '账户汇总_张三_软件生成.xlsx').is_file()                     # 认领后照常清洗
    assert not [p for p in (out / '未分类').rglob('*') if p.is_file()]  # 未分类空了
    assert got['claimed'] == 3 and got['unclassified'] == 0
    assert any(d['via'] == '按开户信息认领' for d in got['doubts'])
    st = Library(str(out)).sync()
    assert st['gone'] == 0 and st['unregistered'] == 0


def test_same_name_with_and_without_id_merged(tmp_path):
    """一份开户信息只写户名「哈某某」(没证号),另一份同名带证号:两份都归到带证号的那个人,不报错。"""
    import io
    import openpyxl
    lib, unc = _lib(tmp_path)

    def book(rows):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['户名', '证件号码', '账号', '开户行', '开户日期'])
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
    (unc / '工行开户信息.xlsx').write_bytes(book([['哈某某', ID, '6222000011110001', '工商银行某支行', '2015-01-01']]))
    (unc / '农行开户信息.xlsx').write_bytes(book([['哈某某', '', '6228000011110002', '农业银行某支行', '2016-01-01']]))
    (unc / '农行明细.csv').write_bytes(simple_csv('', '6228000011110002',
                                               [('2024-01-02', '10:00:00', '100', '', '100', '李四', '6222', '转账')]))
    pl = C.plan(str(lib), log=lambda m: None)
    got = {i['rel'].split(os.sep)[-1]: i['folder'] for i in pl['items']}
    assert got == {'工行开户信息.xlsx': f'哈某某_{ID}', '农行开户信息.xlsx': f'哈某某_{ID}',
                   '农行明细.csv': f'哈某某_{ID}'}, (got, pl['left'])
