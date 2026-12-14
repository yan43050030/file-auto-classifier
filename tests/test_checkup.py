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
    return {i['key']: i['n'] for i in scan['items']}


def test_plain_folder_is_material(tmp_path):
    d = tmp_path / 'x'
    (d / '张三').mkdir(parents=True)
    (d / '张三' / 'a.csv').write_bytes(icbc_csv())
    assert CK.inspect(str(d))['kind'] == 'material'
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
    assert (flow / '工行手工.xlsx').is_file() and not (flow / '工行手工.csv').exists()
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
    assert '流水还没清洗' in out and '涉案信息摘录' in out
    assert (lib / '涉案信息摘录.xlsx').is_file() and (flow / '账户汇总_张三.xlsx').is_file()
    assert set(_keys(CK.inspect(str(lib)))) <= {'claim'}
