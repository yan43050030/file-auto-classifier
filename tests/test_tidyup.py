# -*- coding: utf-8 -*-
"""整理已有文件夹:旧版归档库升级到新版、自己分好的文件夹就地整理、反复运行、退回。数据全部是编造的。"""
import csv
import hashlib
import json
import os
import shutil
import sys

import pytest

pytest.importorskip('pandas')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flow_samples import ccb_xlsx, icbc_csv, simple_csv  # noqa: E402
from fac import checkup as CK, layout, tidyup  # noqa: E402
from fac.library import LEDGER_NAME, Library  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402

ZS, LS = '110101199001012336', '110101199102024569'
Q = lambda *a, **k: None  # noqa: E731
ROW = [('2024-01-02', '10:00:00', '100', '', '100', '王五', '6222', '转账')]


@pytest.fixture(autouse=True)
def _ids():
    from fac.idcard import valid_id18
    assert valid_id18(ZS)


def _tree(d):
    out = {}
    for r, _dirs, fs in os.walk(d):
        for f in fs:
            rel = os.path.relpath(os.path.join(r, f), d)
            if f.startswith(('分类日志', LEDGER_NAME)) or rel.startswith(('软件记录', '案件数据包')):
                continue
            with open(os.path.join(r, f), 'rb') as fp:
                out[rel] = hashlib.sha1(fp.read()).hexdigest()
    return out


def _on(scan):
    return {i['key'] for i in scan['items'] if i['on'] and not i.get('info')}


def _n(scan):
    return {i['key']: i['n'] for i in scan['items'] if i['n'] and not i.get('info')}


def _old_lib(root):
    """旧版的样子:归档记录没有规则版次;文件名写了证号的留在「未分类」;流水没清洗;没有数据包。"""
    put = [(f'张三_{ZS}/银行流水/张三建行.xlsx', ccb_xlsx(), f'张三_{ZS}'),
           (f'未分类/李四_{LS}_明细.csv', simple_csv('李四', '6222030000000000009', ROW), '未分类'),
           ('未分类/照片.jpg', b'\xff\xd8\xff' + b'x' * 5000, '未分类')]
    with_led = []
    for i, (rel, data, folder) in enumerate(put):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        with_led.append({'type': 'file', 'id': f'r{i}', 'path': rel.replace('/', os.sep), 'folder': folder, 'name': p.name,
                         'unit': '', 'sha1': hashlib.sha1(data).hexdigest(), 'category': '银行流水', 'empty': False})
    (root / LEDGER_NAME).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in with_led), encoding='utf-8')


def test_new_library_is_not_old(tmp_path):
    src = tmp_path / 'in'
    src.mkdir()
    (src / '张三_建行.xlsx').write_bytes(ccb_xlsx())
    out = tmp_path / 'lib'
    run_job(JobOptions([str(src)], str(out), Roster.from_text('张三'), unit_mode='category'),
            log=Q, progress=Q, ask_password=lambda n, a: None, done_cb=Q)
    assert not tidyup.is_old(str(out))


def test_old_library_upgrade_repeat_undo(tmp_path):
    lib = tmp_path / 'lib'
    _old_lib(lib)
    root, before = str(lib), _tree(lib)
    assert tidyup.is_old(root)
    scan = CK.inspect(root)
    assert scan['kind'] == 'library' and 'claim' in _on(scan)
    pl = tidyup.plan(root, log=Q)
    assert _tree(lib) == before                              # 体检、出清单都不动文件
    it = next(x for x in pl['items'] if '李四' in x['rel'])
    assert it['on'] and it['folder'] == f'李四_{LS}'
    res = tidyup.run(root, _on(scan), the_plan=pl, only={x['rel'] for x in pl['items'] if x['on']}, log=Q, workers=1)
    assert res['moved'] == 1 and not res['failed'] and res['backup']
    assert list((lib / f'李四_{LS}' / '银行流水').glob('*.xlsx')) and (lib / '未分类' / '照片.jpg').is_file()
    assert (lib / '案件数据包' / 'manifest.json').is_file()
    from openpyxl import load_workbook
    wb = load_workbook(lib / f'张三_{ZS}' / '银行流水' / '张三建行_软件整理.xlsx', read_only=True)
    assert any(n.startswith('整理后流水') for n in wb.sheetnames)
    wb.close()
    # 再体检:没有要做的
    again = CK.inspect(root)
    assert not again['old'] and not _n(again), _n(again)
    st = tidyup.undo(root, log=Q)
    assert st['failed'] == 0 and _tree(lib) == before
    assert tidyup.is_old(root)
    assert {s['path'] for s in Library(root).current_files().values() if not s['gone']} == \
        {k for k in before}


def test_hand_moved_file_left_alone(tmp_path):
    """你自己从别处挪到某人名下的,重新识别时不动。"""
    lib = tmp_path / 'lib'
    _old_lib(lib)
    a = lib / '未分类' / f'李四_{LS}_明细.csv'
    b = lib / f'张三_{ZS}' / '其他数据'
    b.mkdir()
    shutil.move(str(a), str(b / a.name))
    Library(str(lib)).sync()
    pl = tidyup.plan(str(lib), log=Q)
    assert not [x for x in pl['items'] if '李四' in x['rel']]


def test_own_folders_tidied_in_place(tmp_path):
    d = tmp_path / '我分好的'
    (d / '1.张三' / '建行').mkdir(parents=True)
    (d / '李四的材料').mkdir()
    (d / '1.张三' / '建行' / '流水.xlsx').write_bytes(ccb_xlsx())
    (d / '1.张三' / '说明.txt').write_text('随手记的', encoding='utf-8')
    (d / '李四的材料' / '工行.csv').write_bytes(icbc_csv())
    before = _tree(d)
    scan = CK.inspect(str(d))
    assert scan['kind'] == 'folder' and scan['people'] == 2 and _tree(d) == before
    res = tidyup.run(str(d), _on(scan), log=Q, workers=1, scan=scan)
    assert res['tidied'] == 2 and not res['failed']
    # 原来的分法、文件夹名都没变;csv 整理成 xlsx,原件有留底
    assert (d / '1.张三' / '建行' / '流水_软件整理.xlsx').is_file() and (d / '1.张三' / '说明.txt').read_text(encoding='utf-8') == '随手记的'
    assert (d / '李四的材料' / '工行_软件整理.xlsx').is_file()
    assert set(before.values()) <= set(_tree(d).values())   # 每份原件的内容都还在
    assert (d / '软件记录' / layout.MARKER).is_file() and (d / '案件数据包' / 'manifest.json').is_file()
    assert not (d / '未分类').exists() and not (d / LEDGER_NAME).exists()
    # 再运行:没有要做的
    scan = CK.inspect(str(d))
    assert scan['kind'] == 'folder' and not _n(scan), _n(scan)
    # 加一份新的:只处理新的
    kept = _tree(d)
    (d / '李四的材料' / '农行.csv').write_bytes(simple_csv('李四', '6228480000000000003', ROW))
    scan = CK.inspect(str(d))
    assert _n(scan)['untidied'] == 1
    assert tidyup.run(str(d), _on(scan), log=Q, workers=1, scan=scan)['tidied'] == 1
    now = _tree(d)
    assert all(now[k] == kept[k] for k in kept if k.startswith('1.张三') and '账户汇总' not in k and '流水总表' not in k)
    # 一次一次退回
    tidyup.undo(str(d), log=Q)
    tidyup.undo(str(d), log=Q)
    after = _tree(d)
    extra = set(after) - set(before)
    assert {k: after[k] for k in before} == before
    assert extra <= {os.path.join('李四的材料', '农行.csv')}, extra


def test_package_keeps_original_sha1(tmp_path):
    """数据包里记的是原件的 sha1:先直接导过原件的,不会再导一遍。"""
    d = tmp_path / 'x'
    (d / '张三').mkdir(parents=True)
    (d / '李四').mkdir()
    data = ccb_xlsx()
    (d / '张三' / 'a.xlsx').write_bytes(data)
    (d / '李四' / 'b.csv').write_bytes(icbc_csv())
    scan = CK.inspect(str(d))
    tidyup.run(str(d), _on(scan), log=Q, workers=1, scan=scan)
    with open(d / '案件数据包' / '归档文件.csv', encoding='utf-8-sig', newline='') as fp:
        rows = list(csv.DictReader(fp))
    row = next(r for r in rows if r['归档路径'].replace('\\', '/') == '张三/a_软件整理.xlsx')
    assert hashlib.sha1(data).hexdigest() in row.values()


def test_cli_dry_run_and_undo(tmp_path, monkeypatch, capsys):
    from fac import cli
    lib = tmp_path / 'lib'
    _old_lib(lib)
    before = _tree(lib)

    def go(*a):
        monkeypatch.setattr(sys, 'argv', ['x', *a])
        with pytest.raises(SystemExit) as e:
            cli.main()
        return e.value.code, capsys.readouterr().out
    code, out = go('--checkup', str(lib), '--with-claim', '--dry-run')
    assert code == 0 and f'李四_{LS}' in out and _tree(lib) == before
    code, out = go('--checkup', str(lib), '--with-claim')
    assert code == 0 and '--undo-checkup' in out and _tree(lib) != before
    code, _out = go('--undo-checkup', str(lib))
    assert code == 0 and _tree(lib) == before


def test_package_tells_who_own_folder_is(tmp_path):
    """自己起名的文件夹,数据包里写明姓名和证号;同名但证号不止一个的不写证号。"""
    import openpyxl

    def reg(p, *rows):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['查询对象名称', '证件号码', '账号', '卡号', '账户余额'])
        for r in rows:
            ws.append(r)
        p.parent.mkdir(parents=True, exist_ok=True)
        wb.save(p)
    d = tmp_path / '案子'
    reg(d / '1.张三' / '账户.xlsx', ['张三', ZS, '1202020209900012345', '6222020000000000001', '1.00'])
    reg(d / '李四的材料' / '账户.xlsx', ['李四', LS, '1202020209900012346', '6222020000000000002', '1.00'],
        ['李四', ZS, '1202020209900012347', '6222020000000000003', '1.00'])
    layout.mark(str(d))
    from fac import export_pkg
    export_pkg.export(str(d), log=Q)
    with open(d / '案件数据包' / '人员.csv', encoding='utf-8-sig', newline='') as fp:
        rows = {r['人员 / 企业']: r for r in csv.DictReader(fp)}
    assert (rows['1.张三']['姓名 / 名称'], rows['1.张三']['证件号 / 信用代码']) == ('张三', ZS)
    assert rows['李四的材料']['姓名 / 名称'].split('、')[0] == '李四'
