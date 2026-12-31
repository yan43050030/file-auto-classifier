# -*- coding: utf-8 -*-
"""文件名标明是谁弄的:软件生成 / 软件整理 / 原始文件。数据全是编造的。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flow_samples import ccb_xlsx, icbc_csv, opening_xlsx  # noqa: E402

from fac import accounts as A  # noqa: E402
from fac import batch, checkup as CK, keep, marks, tidyup  # noqa: E402
from fac.adjust import check_name  # noqa: E402
from fac.library import LEDGER_NAME, Library  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402
from fac.util import unique_path  # noqa: E402

ZS = '110101199001012336'
Q = lambda *a, **k: None  # noqa: E731


def test_names(tmp_path):
    assert marks.made('共同对手.xlsx') == marks.made('共同对手_软件生成.xlsx') == '共同对手_软件生成.xlsx'
    assert marks.tidied('a_第3批.xlsx') == 'a_第3批_软件整理.xlsx' == batch.mark('a_第2批_软件整理.xlsx', 3)
    (tmp_path / 'a_软件整理.xlsx').write_bytes(b'1')
    assert os.path.basename(unique_path(str(tmp_path), 'a_软件整理.xlsx')) == 'a(1)_软件整理.xlsx'
    assert check_name('新名字', 'a_软件整理.xlsx') == ('新名字_软件整理.xlsx', '')
    assert check_name('新名字_软件整理', 'a_软件整理.xlsx') == ('新名字_软件整理.xlsx', '')


def _archive(src, out):
    got = {}
    run_job(JobOptions([str(src)], str(out), Roster.from_text(f'张三,{ZS}'), unit_mode='category', account_summary=True, tidy_flows=True,
                       extract_info=True), log=Q, progress=Q, ask_password=lambda n, a: None, done_cb=got.update)
    return got


def _files(d):
    return sorted(str(p.relative_to(d)).replace(os.sep, '/') for p in d.rglob('*') if p.is_file() and '软件记录' not in p.parts and '案件数据包' not in p.parts)


def test_archive_marks_and_same_stem_originals(tmp_path):
    """两份同名的 csv 和 xlsx 都整理:各自找得回自己的原件;没动过的不加标记;再归档一次、拿整理结果当材料都不会乱。"""
    src, out = tmp_path / 'in', tmp_path / 'lib'
    src.mkdir()
    a, b = ccb_xlsx(), icbc_csv()
    (src / f'张三_{ZS}_流水.xlsx').write_bytes(a)
    (src / f'张三_{ZS}_流水.csv').write_bytes(b)
    (src / f'张三_{ZS}_开户信息.xlsx').write_bytes(opening_xlsx())
    (src / f'张三_{ZS}_说明.txt').write_text('情况说明' * 60, encoding='utf-8')
    _archive(src, out)
    fs = _files(out)
    flows = [f for f in fs if '/银行流水/' in f and '流水原件' not in f and '账户汇总' not in f and '流水总表' not in f and '开户' not in f]
    assert len(flows) == 2 and all(f.endswith('_软件整理.xlsx') for f in flows), fs
    from fac.export_pkg import _original
    p = next(out.glob('张三*'))
    raws = {open(_original(str(p), str(out / f)), 'rb').read() for f in flows}
    assert raws == {a, b}
    made = [f for f in fs if '_软件生成' in f]
    assert {'反馈核对表_软件生成.xlsx', '人员信息表_软件生成.xlsx'} <= set(made) and any('账户汇总_张三_软件生成' in f for f in made)
    assert [f for f in fs if '说明' in f and '软件' in f] == []
    st = Library(str(out)).sync()
    assert not st['gone'] and not st['unregistered']
    # 把整个结果当材料再放进另一个库:生成的表不进去,「软件整理」不会被当成人名
    out2 = tmp_path / 'lib2'
    one = tmp_path / 'in2'
    one.mkdir()
    for f in flows + made:
        (one / os.path.basename(f)).write_bytes((out / f).read_bytes())
    _archive(one, out2)
    assert not [f for f in _files(out2) if '软件整理_' in f.split('/')[0]]
    assert sorted(x.name for x in out2.iterdir() if x.is_dir() and x.name not in ('软件记录', '案件数据包')) == [p.name]


def _old(lib):
    """V5.14 的样子:表和整理过的流水都没有标记。"""
    flow = lib / f'张三_{ZS}' / '银行流水'
    flow.mkdir(parents=True)
    raw = icbc_csv()
    (flow / '工行.csv').write_bytes(raw)
    (flow / '开户信息.xlsx').write_bytes(opening_xlsx())
    (lib / LEDGER_NAME).write_text(json.dumps({'type': 'file', 'id': 'r1', 'path': f'张三_{ZS}/银行流水/工行.csv', 'folder': f'张三_{ZS}', 'name': '工行.csv',
                                               'unit': '', 'sha1': '', 'category': '银行流水', 'empty': False}, ensure_ascii=False) + '\n', encoding='utf-8')
    scan = CK.inspect(str(lib))
    tidyup.run(str(lib), {i['key'] for i in scan['items'] if i['on']}, log=Q, workers=1, scan=scan)
    from openpyxl import load_workbook
    for f in lib.rglob('*.xlsx'):
        if '软件记录' in f.parts or marks.split(f.name)[1] == '':
            continue
        if marks.TIDIED in f.name:
            wb = load_workbook(f)
            del wb.custom_doc_props['FAC本方账号']
            wb.save(f)
        f.rename(f.with_name(marks.drop_mark(f.name)))
    led = keep.find(str(lib), LEDGER_NAME)
    with open(led, encoding='utf-8') as fp:
        t = fp.read()
    with open(led, 'w', encoding='utf-8') as fp:
        fp.write(t.replace('_软件整理', ''))
    return raw


def test_old_library_renamed_once_and_undone(tmp_path):
    lib = tmp_path / 'lib'
    raw = _old(lib)
    root = str(lib)
    from openpyxl import load_workbook
    info = lib / '人员信息表.xlsx'
    wb = load_workbook(info)
    ws = wb.worksheets[0]
    j = [c.value for c in ws[1]].index('备注') + 1
    ws.cell(2, j).value = '我写的备注'
    wb.save(info)
    assert not [f for f in _files(lib) if '_软件' in f]
    scan = CK.inspect(root)
    keys = {i['key'] for i in scan['items'] if i['on'] and not i.get('info')}
    assert 'pivot' in keys
    tidyup.run(root, keys, log=Q, workers=1, scan=scan)
    fs = _files(lib)
    assert [f for f in fs if '_软件' not in f] == [f'张三_{ZS}/银行流水/开户信息.xlsx', f'张三_{ZS}/银行流水/流水原件/工行.csv'], fs
    assert len({marks.drop_mark(f) for f in fs}) == len(fs)                       # 没有新旧两份
    ws = load_workbook(lib / '人员信息表_软件生成.xlsx').worksheets[0]
    assert '我写的备注' in [c.value for c in ws[2]]
    ws = load_workbook(lib / f'张三_{ZS}' / '银行流水' / '账户汇总_张三_软件生成.xlsx')['账户汇总']
    assert '工行_软件整理.xlsx' in [c.value for r in ws.iter_rows() for c in r]
    lb = Library(root)
    assert lb.current_files()['r1']['path'].replace('\\', '/').endswith('/工行_软件整理.xlsx')
    again = CK.inspect(root)
    assert not [i['key'] for i in again['items'] if i['n'] and not i.get('info') and i['key'] != 'claim']
    st = tidyup.undo(root, log=Q)
    assert not st['failed'] and (lib / f'张三_{ZS}' / '银行流水' / '工行.xlsx').is_file()
    assert Library(root).current_files()['r1']['path'].replace('\\', '/').endswith('/工行.xlsx')
    assert not [f for f in _files(lib) if '工行_软件整理' in f]
    assert (lib / f'张三_{ZS}' / '银行流水' / '流水原件' / '工行.csv').read_bytes() == raw


def test_undo_job_done_by_older_version(tmp_path):
    """旧版做的整理(记录里是没标记的名字),升级后才退回:表已经改名也找得到,不留两份。"""
    lib = tmp_path / 'lib'
    _old(lib)
    root = str(lib)
    b = tidyup.last(root)
    log = os.path.join(b['dir'], tidyup.LOG)
    with open(log, encoding='utf-8') as fp:
        t = fp.read()
    with open(log, 'w', encoding='utf-8') as fp:
        fp.write(t.replace('_软件生成', '').replace('_软件整理', ''))
    keep.settle(root)
    assert (lib / '人员信息表_软件生成.xlsx').is_file()
    st = tidyup.undo(root, log=Q)
    assert not st['failed'] and _files(lib) == [f'张三_{ZS}/银行流水/{x}' for x in ('工行.csv', '开户信息.xlsx')], _files(lib)


def test_user_drops_the_mark(tmp_path):
    """你把「_软件整理」删掉:同步时认得还是那一份。"""
    lib = tmp_path / 'lib'
    _old(lib)
    root = str(lib)
    A.run_on_folder(root, log=Q, workers=1)
    f = next((lib / f'张三_{ZS}' / '银行流水').glob('工行_软件整理.xlsx'))
    f.rename(f.with_name('工行.xlsx'))
    st = Library(root).sync()
    assert st['gone'] == 0 and st['moved'] == 1 and st['unregistered'] == 1          # 1 份是没登记的开户信息
    assert not tidyup._hand_moved(Library(root))
