# -*- coding: utf-8 -*-
"""文件名前面的【来源】:只写认得出的银行、单位名,不写压缩包名。"""
import json
import os
import zipfile

import pytest

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fac import tidyup  # noqa: E402
from fac.library import LEDGER_NAME, Library
from fac.pipeline import JobOptions, run_job
from fac.roster import Roster
from fac.unitlabel import from_archive, from_folder, relabel

ZS = '110101199001012336'
Q = lambda *a, **k: None  # noqa: E731


@pytest.mark.parametrize('name,arc,folder', [
    ('建设银行', '建设银行', '建设银行'), ('第3批工商银行反馈', '工商银行', '工商银行'),
    ('中国银行股份有限公司', '中国银行', '中国银行'), ('某某农村商业银行协查回函(1)', '某某农村商业银行', '某某农村商业银行'),
    ('支付宝', '支付宝', '支付宝'), ('工商银行北京朝阳支行反馈20261101', '工商银行', '工商银行'),
    ('张某案协查反馈', '', ''), ('县监委调取材料', '', ''), ('某县纪委监委', '', ''), ('工行建行', '', ''), ('工商银行等5家', '', ''),
    ('银行流水', '', ''), ('银行反馈', '', ''), ('202600010001查询结果', '', ''), ('案件材料', '', ''),
    ('2.张三户籍信息和银行交易流水等', '', ''), (f'张三_{ZS}', '', ''),
    ('某某县公安局反馈', '', '某某县公安局'), ('不动产登记中心', '', '不动产登记中心'),
    ('张某案协查反馈.zip_解压', '', ''), ('工商银行.zip_解压(1)', '工商银行', '工商银行')])
def test_label(name, arc, folder):
    assert (from_archive(name), from_folder(name)) == (arc, folder)


def test_relabel_only_what_the_program_added():
    u = '张某案协查反馈'
    assert relabel(f'【{u}】流水_张三.xlsx', u) == ('流水_张三.xlsx', False)
    assert relabel('【建设银行反馈】流水.xlsx', '建设银行反馈') == ('【建设银行】流水.xlsx', False)
    assert relabel('【重点】流水.xlsx', u) is None                          # 你自己加的
    assert relabel(f'重点_【{u}】流水.xlsx', u) is None                      # 你自己改过名的
    assert relabel('【建设银行】流水.xlsx', '建设银行') is None
    assert relabel('【某某县公安局】户籍.xlsx', '某某县公安局') == ('户籍.xlsx', True)      # 可能真是来源,请人看
    assert relabel(f'【{u}】.xlsx', u) is None


def test_pipeline_does_not_use_archive_name(tmp_path):
    src, out = tmp_path / 'in', tmp_path / 'lib'
    src.mkdir()
    inner = tmp_path / '第二层反馈.zip'
    with zipfile.ZipFile(inner, 'w') as z:
        z.writestr(f'张三_{ZS}_房产.txt', '甲' * 30)
    with zipfile.ZipFile(src / '张某案协查反馈第3批.zip', 'w') as z:
        z.writestr(f'张三_{ZS}_户籍.txt', '乙' * 30)
        z.writestr(f'某某县公安局/张三_{ZS}_驾驶证.txt', '丙' * 30)
        z.write(inner, inner.name)
    run_job(JobOptions([str(src)], str(out), Roster.from_text(f'张三,{ZS}'), unit_mode='category', short_names=True),
            log=Q, progress=Q, ask_password=lambda n, a: None, done_cb=Q)
    names = {p.name for p in (out / f'张三_{ZS}').rglob('*.txt')}
    assert names == {f'户籍_张三_{ZS}.txt', f'【某某县公安局】驾驶证_张三_{ZS}.txt', f'房产_张三_{ZS}.txt'}
    assert {s['unit'] for s in Library(str(out)).current_files().values()} == {'张某案协查反馈第3批'}       # 记录里照旧


def test_old_names_are_fixed_and_undone(tmp_path):
    from flow_samples import ccb_xlsx
    lib, u = tmp_path / 'lib', '张某案协查反馈'
    d = lib / f'张三_{ZS}'
    rows = [(f'张三_{ZS}/银行流水/【{u}】流水_张三_{ZS}.xlsx', u, ccb_xlsx()), (f'张三_{ZS}/其他数据/【{u}】户籍_张三_{ZS}.txt', u, b'x' * 60),
            (f'张三_{ZS}/其他数据/【{u}】重点_张三_{ZS}.txt', '别的包', b'y' * 60), (f'张三_{ZS}/其他数据/【车管所】车辆_张三_{ZS}.txt', '车管所', b'z' * 60)]
    recs = []
    for i, (rel, unit, data) in enumerate(rows):
        p = lib / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        recs.append({'type': 'file', 'id': f'r{i}', 'path': rel.replace('/', os.sep), 'folder': d.name, 'name': p.name.split('】')[1], 'unit': unit,
                     'sha1': '', 'category': p.parent.name, 'empty': False})
    (lib / LEDGER_NAME).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in recs), encoding='utf-8')
    (lib / '文件名对照表.xlsx').write_bytes(b'old')
    from fac import accounts as A
    A.run_on_folder(str(lib), summary=False, tidy=True, log=Q, workers=1)              # 旧版已经清洗过,原件在「流水原件」里
    before = {str(p.relative_to(lib)) for p in lib.rglob('*') if p.is_file()}
    pl = tidyup.plan(str(lib), log=Q)
    ren = {os.path.basename(x['rel']): x for x in pl['items'] if x.get('newname')}
    assert {k: v['newname'] for k, v in ren.items()} == {
        f'【{u}】流水_张三_{ZS}_软件整理.xlsx': f'流水_张三_{ZS}_软件整理.xlsx', f'【{u}】户籍_张三_{ZS}.txt': f'户籍_张三_{ZS}.txt',
        f'【车管所】车辆_张三_{ZS}.txt': f'车辆_张三_{ZS}.txt'}
    assert [k for k, v in ren.items() if not v['on']] == [f'【车管所】车辆_张三_{ZS}.txt']
    res = tidyup.run(str(lib), set(), the_plan=pl, only={x['rel'] for x in pl['items'] if x['on']}, log=Q, workers=1)
    assert res['moved'] == 2 and not res['failed']
    left = [str(p.relative_to(lib)) for p in lib.rglob('*') if p.is_file() and not p.relative_to(lib).parts[0].startswith('软件记录')]
    assert sorted(os.path.basename(x) for x in left if '【' in x) == [f'【张某案协查反馈】重点_张三_{ZS}.txt', f'【车管所】车辆_张三_{ZS}.txt'], left
    assert all((lib / s['path']).is_file() for s in Library(str(lib)).current_files().values())
    assert (lib / '软件记录' / '文件名对照表.xlsx').read_bytes() != b'old'
    assert not [x for x in tidyup.plan(str(lib), log=Q, everything=True)['items'] if x.get('newname') and x['on']]
    tidyup.undo(str(lib), log=Q)
    assert before - {LEDGER_NAME, '文件名对照表.xlsx'} <= {str(p.relative_to(lib)) for p in lib.rglob('*') if p.is_file()}
    assert (lib / '软件记录' / '文件名对照表.xlsx').read_bytes() == b'old'
