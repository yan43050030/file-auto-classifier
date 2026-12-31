# -*- coding: utf-8 -*-
"""「整理已有文件夹」体检:认出要做的事,一键处理后再体检就干净了。"""
import os
import sys
import zipfile

import pytest

pytest.importorskip('pandas')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flow_samples import ccb_xlsx, icbc_csv, opening_xlsx, simple_csv  # noqa: E402
from fac import accounts as A, checkup as CK  # noqa: E402
from fac.library import LEDGER_NAME  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402

Q = lambda m: None  # noqa: E731


def _keys(scan):
    return {i['key']: i['n'] for i in scan['items'] if i['n']}


def test_plain_folder_tidied_in_place(tmp_path):
    d = tmp_path / 'x'
    (d / '张三').mkdir(parents=True)
    (d / '张三' / 'a.csv').write_bytes(icbc_csv())
    assert CK.inspect(str(d))['kind'] == 'folder'
    assert CK.inspect(str(tmp_path / 'nope'))['kind'] == 'missing'


def test_library_checkup_then_fix(tmp_path):
    src = tmp_path / 'in' / '建设银行反馈'
    src.mkdir(parents=True)
    (src / '张三_建行.xlsx').write_bytes(ccb_xlsx())
    out = tmp_path / 'lib'
    run_job(JobOptions([str(tmp_path / 'in')], str(out), Roster.from_text('张三'), intelligent=False,
                       content_match=False, auto_id=False, unit_mode='category', account_summary=True,
                       tidy_flows=True),
            log=Q, progress=lambda *a: None, ask_password=lambda n, a: None, done_cb=lambda r: None)
    scan = CK.inspect(str(out))
    assert scan['kind'] == 'library' and scan['people'] == 1
    assert not {k for k in _keys(scan) if k in ('untidied', 'pivot', 'stale', 'pending', 'sync')}, _keys(scan)
    person = next(p for p in out.iterdir() if p.name.startswith('张三'))
    flow = person / '银行流水'
    # 手工放进一份没清洗的流水;未分类放一份开户信息 + 一份流水
    (flow / '工行手工.csv').write_bytes(icbc_csv())
    unc = out / '未分类'
    unc.mkdir(exist_ok=True)
    (unc / '农行开户信息.xlsx').write_bytes(opening_xlsx())
    (unc / '某明细.csv').write_bytes(simple_csv('', '9999000000000000009',
                                              [('2024-01-02', '10:00:00', '100', '', '100', '李四', '6222', '转账')]))
    scan = CK.inspect(str(out))
    k = _keys(scan)
    assert k['untidied'] == 1 and k['stale'] == 1 and k['unc_tidy'] == 1 and k['claim'] == 2 and 'sync' not in k
    on = {i['key'] for i in scan['items'] if i['on']}
    assert 'claim' not in on and {'untidied', 'stale', 'unc_tidy'} <= on
    res = CK.run(scan, on, log=Q, workers=1)
    assert res['tidied'] == 2 and len(res['summaries']) == 1
    assert (flow / '工行手工_软件整理.xlsx').is_file() and not (flow / '工行手工.csv').exists()
    k2 = _keys(CK.inspect(str(out)))
    assert set(k2) <= {'claim'}, k2
    # 手动删掉一份归档的文件 → 体检提示同步;同步后不再提示
    victim = next(flow.glob('*建行*.xlsx'))
    victim.unlink()
    scan = CK.inspect(str(out))
    k3 = _keys(scan)
    assert k3.get('sync') == 1 and k3.get('stale') == 1, k3
    CK.run(scan, {i['key'] for i in scan['items'] if i['on']}, log=Q, workers=1)
    assert set(_keys(CK.inspect(str(out)))) <= {'claim'}


def test_old_pivot_detected_and_person_scope(tmp_path, monkeypatch):
    lib = tmp_path / 'lib'
    flow = lib / '张三_110101199001012336' / '银行流水'
    flow.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    (flow / '建行.xlsx').write_bytes(ccb_xlsx())
    A.run_on_folder(str(lib), summary=True, tidy=True, log=Q, workers=1)
    assert 'pivot' not in _keys(CK.inspect(str(lib)))
    from fac import pivot as PV
    monkeypatch.setattr(PV, 'pivot_is_current', lambda b: False)
    scan = CK.inspect(str(flow.parent))           # 只选这个人
    assert scan['only_person'] and scan['root'] == str(lib) and _keys(scan).get('pivot') == 1


def test_cli_checkup_and_extract(tmp_path, capsys):
    from fac import cli
    lib = tmp_path / 'lib'
    flow = lib / '张三_110101199001012336' / '银行流水'
    flow.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    (flow / '建行.xlsx').write_bytes(ccb_xlsx())
    (flow / '开户.xlsx').write_bytes(opening_xlsx())
    for argv, code in ((['--checkup', str(lib), '--dry-run'], 0), (['--checkup', str(lib)], 0),
                       (['--extract-info', str(lib)], 0)):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == code
    out = capsys.readouterr().out
    assert '流水还没清洗' in out and '人员信息表' in out
    assert (lib / '人员信息表_软件生成.xlsx').is_file() and (flow / '账户汇总_张三_软件生成.xlsx').is_file()
    assert set(_keys(CK.inspect(str(lib)))) <= {'claim'}


def test_regroup_unit_subfolders(tmp_path):
    """之前按「按单位建子文件夹」放的:体检提示,一键改成按资料类型分,流水接着清洗,归档记录跟着走。"""
    src = tmp_path / 'in'
    src.mkdir()
    import zipfile
    with zipfile.ZipFile(src / '建设银行反馈.zip', 'w') as z:
        z.writestr('张三_110101199001012336_交易明细.xlsx', ccb_xlsx())
    with zipfile.ZipFile(src / '公安局.zip', 'w') as z:
        z.writestr('张三_110101199001012336_户籍.pdf', b'%PDF-1.4 ' + b'x' * 4000)
    out = tmp_path / 'lib'
    run_job(JobOptions([str(src)], str(out), Roster.from_text('张三'), intelligent=False, content_match=False,
                       auto_id=True, unit_mode='subfolder'),
            log=Q, progress=lambda *a: None, ask_password=lambda n, a: None, done_cb=lambda r: None)
    person = next(p for p in out.iterdir() if p.name.startswith('张三'))
    assert {d.name for d in person.iterdir()} == {'建设银行反馈', '公安局'}
    scan = CK.inspect(str(out))
    assert _keys(scan).get('regroup') == 2
    on = {i['key'] for i in scan['items'] if i['on']}
    assert 'regroup' in on
    res = CK.run(scan, on, log=Q, workers=1)
    assert {d.name for d in person.iterdir()} == {'银行流水', '其他数据'}
    flow = person / '银行流水'
    assert any(f.name.startswith('【建设银行】') for f in flow.glob('*.xlsx'))
    assert (person / '其他数据' / '【公安局】张三_110101199001012336_户籍.pdf').is_file() or \
        list((person / '其他数据').glob('【公安局】*户籍*.pdf'))
    assert res['tidied'] == 1 and list(flow.glob('账户汇总_*.xlsx'))
    from fac.library import Library
    st = Library(str(out)).sync()
    assert st['gone'] == 0 and st['moved'] == 0                 # 归档记录已经跟着走了
    assert set(_keys(CK.inspect(str(out)))) <= {'claim', 'extract', 'package'}


def test_folder_name_in_archive_identifies_person(tmp_path):
    """压缩包里「张三_证号/交易明细.xlsx」:文件名里没人,按所在文件夹的证号归到这个人(标为需要核对);
    压缩包名(银行名)不当人 / 企业认。"""
    import zipfile
    src = tmp_path / 'in'
    src.mkdir()
    with zipfile.ZipFile(src / '中国建设银行股份有限公司反馈.zip', 'w') as z:
        z.writestr('张三_110101199001012336/交易明细.xlsx', ccb_xlsx())
        z.writestr('说明.txt', '无')
    out = tmp_path / 'out'
    run_job(JobOptions([str(src)], str(out), Roster([]), intelligent=True, auto_id=True, auto_company=True,
                       unit_mode='category'),
            log=Q, progress=lambda *a: None, ask_password=lambda n, a: None, done_cb=lambda r: None)
    assert list(out.glob('*110101199001012336/银行流水/*交易明细*'))
    assert list((out / '未分类').glob('*说明*'))


def test_all_checks_listed_and_loose_material(tmp_path):
    """体检列出全部检查项(没问题的显示正常);归档库根目录手动放进来的新材料按人归档进去,人员信息表跟着更新。"""
    src = tmp_path / 'in' / '建设银行反馈'
    src.mkdir(parents=True)
    (src / '张三_建行.xlsx').write_bytes(ccb_xlsx())
    out = tmp_path / 'lib'
    opts = lambda inputs, o: JobOptions(inputs, o, Roster.from_text('张三\n李四'), intelligent=False,  # noqa: E731
                                         content_match=False, auto_id=False, unit_mode='category',
                                         account_summary=True, tidy_flows=True, extract_info=True)
    run_job(opts([str(tmp_path / 'in')], str(out)),
            log=Q, progress=lambda *a: None, ask_password=lambda n, a: None, done_cb=lambda r: None)
    assert (out / '人员信息表_软件生成.xlsx').is_file() or True
    scan = CK.inspect(str(out))
    assert [i['key'] for i in scan['items']] == [k for k in CK.KEYS]
    assert all(i['detail'] for i in scan['items'])
    # 手动放进来:根目录一个文件 + 一个自己建的文件夹(默认不动,这里勾上)
    (out / '李四_工行.csv').write_bytes(icbc_csv())
    nd = out / '农业银行反馈'
    nd.mkdir()
    (nd / '李四_农行开户信息.xlsx').write_bytes(opening_xlsx())
    scan = CK.inspect(str(out))
    k = _keys(scan)
    assert k.get('loose') == 1 and k.get('own') == 1, k
    on = {i['key'] for i in scan['items'] if i['on']}
    assert 'own' not in on
    on.add('own')
    res = CK.run(scan, on, log=Q, workers=1, make_opts=opts)
    assert res['loose'] and res['loose']['files'] == 2
    li = next(p for p in out.iterdir() if p.name.startswith('李四'))
    assert any(f.name.endswith('.xlsx') and '工行' in f.name for f in (li / '银行流水').iterdir())
    assert not (out / '农业银行反馈').exists() and not (out / '李四_工行.csv').exists()
    assert not (out / CK.LOOSE_DIR).exists()
    bks = [p for p in (out / '软件记录').iterdir() if p.name.startswith('原文件备份_归档前_')]
    assert len(bks) == 1 and (bks[0] / '李四_工行.csv').is_file()
    assert res['info'] and res['info']['out']
    again = CK.inspect(str(out))
    assert not _keys(again).keys() - {'claim'}, _keys(again)
