# -*- coding: utf-8 -*-
"""「软件记录」文件夹、你自己建的文件夹不搬动 / 放回原样、手动改归类、批次标记。数据全部是编造的。"""
import json
import os
import shutil
import sys
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fac import adjust, batch, checkup as CK, keep, putback, tidyup  # noqa: E402
from fac.library import Library  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402
from test_checkup import ccb_xlsx, icbc_csv  # noqa: E402

Q = lambda *_a, **_k: None  # noqa: E731
ZS, LS = '110101199003074258', '110101199001012336'


def opts(inputs, out, **kw):
    return JobOptions(inputs, out, Roster.from_text(kw.pop('names', f'张三 {ZS}\n李四 {LS}')), unit_mode='category', short_names=True, auto_id=True, empty_detect=True,
                      lib_roster=True, account_summary=True, tidy_flows=True, **kw)


def go(tmp, out, files, **kw):
    src = tmp / 'in'
    shutil.rmtree(src, ignore_errors=True)
    for name, data in files.items():
        p = src / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
    res = {}
    run_job(opts([str(src)], str(out), **kw), log=Q, progress=Q, ask_password=Q, done_cb=res.update, confirm_cb=kw.get('confirm') or Q)
    return res


def tree(d):
    return {str(p.relative_to(d)).replace(os.sep, '/'): p.read_bytes() for p in d.rglob('*') if p.is_file()}


def lib_with(tmp):
    out = tmp / 'lib'
    go(tmp, out, {f'建设银行反馈/张三_{ZS}_建行.xlsx': ccb_xlsx(), f'张三_{ZS}_户籍.txt': '户籍登记内容' * 40})
    return out


def own(out):
    """用户自己建的文件夹,里面有子文件夹、流水、压缩包。"""
    m = out / '我整理的'
    (m / '张三' / '合同').mkdir(parents=True)
    (m / '笔录').mkdir()
    (m / '张三' / '合同' / '说明.txt').write_text('甲乙双方约定' * 50, encoding='utf-8')
    (m / '张三' / '工行.csv').write_bytes(icbc_csv())
    (m / '笔录' / f'李四 {LS} 笔录.txt').write_text('问:答:' * 80, encoding='utf-8')
    with zipfile.ZipFile(m / '笔录' / '附件.zip', 'w') as z:
        z.writestr('说明.txt', '内容' * 100)
    return m


def test_root_only_keeps_what_you_read(tmp_path):
    out = lib_with(tmp_path)
    assert {p.name for p in out.iterdir()} == {f'张三_{ZS}', '反馈核对表_软件生成.xlsx', '软件记录'}
    box = {p.name for p in (out / '软件记录').iterdir()}
    assert {'日志', '归档记录.jsonl', '文件名对照表.xlsx', '反馈核对表.csv'} == box
    assert [p.name[:6] for p in (tmp_path / 'in' / '软件记录').iterdir()] == ['原文件备份_']


def test_old_layout_is_settled_and_records_still_read(tmp_path):
    out = lib_with(tmp_path)
    box = out / '软件记录'
    for p in list(box.iterdir()):                       # 摆成旧版的样子
        if p.name != '日志':
            shutil.move(p, out / p.name)
    for p in (box / '日志').iterdir():
        shutil.move(p, out / p.name)
    shutil.rmtree(box)
    (out / '原文件备份_20240101_000000' / '甲').mkdir(parents=True)
    (out / '原文件备份_20240101_000000' / '甲' / 'a.txt').write_text('x')
    n = len(Library(str(out)).current_files())
    assert n == 2 and not CK.inspect(str(out))['files']['loose']
    assert len(keep.logs(str(out))) == 1 and len(keep.backups(str(out))) == 1
    keep.settle(str(out))
    assert {p.name for p in out.iterdir()} == {f'张三_{ZS}', '反馈核对表_软件生成.xlsx', '软件记录'}
    assert (box / '原文件备份_20240101_000000' / '甲' / 'a.txt').is_file() and len(Library(str(out)).current_files()) == n
    # 又用旧版跑过,最外层多出一份归档记录:接到一起
    (out / '归档记录.jsonl').write_text(json.dumps({'type': 'file', 'id': 'old', 'folder': '李四', 'path': '李四/a.txt', 'name': 'a.txt'}) + '\n', encoding='utf-8')
    keep.settle(str(out))
    assert not (out / '归档记录.jsonl').exists() and set(Library(str(out)).current_files()) > {'old'}
    res = go(tmp_path, out, {f'张三_{ZS}_户籍.txt': '户籍登记内容' * 40})
    assert res['reimport_skipped'] == 1


def test_your_own_folders_never_move(tmp_path):
    out = lib_with(tmp_path)
    m = own(out)
    mine = out / f'张三_{ZS}' / '我建的子文件夹'
    mine.mkdir()
    (mine / '照片.jpg').write_bytes(b'x' * 9000)
    (out / '李四').mkdir()
    (out / '李四' / '我写的.txt').write_text('李四的情况' * 30, encoding='utf-8')
    before, a, b = tree(m), tree(mine), tree(out / '李四')
    scan = CK.inspect(str(out))
    on = {i['key'] for i in scan['items'] if i['on']}
    assert not on & {'loose', 'own', 'regroup', 'putback'}
    assert scan['todo'] == len([i for i in scan['items'] if i['n'] and not i.get('info') and not i.get('quiet')])
    tidyup.run(str(out), on, log=Q, make_opts=opts, workers=1)
    pl = tidyup.plan(str(out), log=Q, everything=True)
    tidyup.run(str(out), set(), the_plan=pl, log=Q, workers=1)
    go(tmp_path, out, {f'李四_{LS}_户籍.txt': '李四户籍登记' * 40})
    Library(str(out)).sync()
    assert tree(m) == before and tree(mine) == a
    assert b.items() <= tree(out / '李四').items()          # 可以往里放,不改名、不动原来的


def test_own_folder_picked_alone_is_tidied_in_place(tmp_path):
    out = lib_with(tmp_path)
    m = own(out)
    before = set(tree(m))
    scan = CK.inspect(str(m))
    assert scan['kind'] == 'folder' and scan['root'] == str(m)
    tidyup.run(str(m), {i['key'] for i in scan['items'] if i['on']}, log=Q, workers=1)
    now = set(tree(m))
    assert before - {'张三/工行.csv'} <= now and '张三/工行_软件整理.xlsx' in now and '张三/流水原件/工行.csv' in now
    assert CK.inspect(str(m))['kind'] == 'folder'
    assert '我整理的' in {os.path.basename(x) for x in CK.inspect(str(out))['files']['own']}


def _old_logs(out):
    """旧版日志里写的备份位置(那时直接放在「手动放入的材料」下)。"""
    for p in keep.logs(str(out)):
        with open(p, encoding='utf-8') as fp:
            t = fp.read()
        with open(p, 'w', encoding='utf-8') as fp:
            fp.write(t.replace(f'软件记录{os.sep}原文件备份_', '原文件备份_'))


def _taken_apart(tmp_path):
    """V5.14.0 整理后的样子:你的文件夹被拆开归档,原件在最外层的备份里,压缩包留在「手动放入的材料」。"""
    out = lib_with(tmp_path)
    m = own(out)
    before = tree(m)
    stage = out / '手动放入的材料'
    stage.mkdir()
    time.sleep(1.1)
    shutil.move(m, stage / '我整理的')
    got = {}
    run_job(opts([str(stage)], str(out)), log=Q, progress=Q, ask_password=Q, done_cb=got.update)
    b, = got['backups']
    shutil.move(b, out / os.path.basename(b))
    shutil.rmtree(stage / '软件记录')
    _old_logs(out)
    for p in (out / '软件记录').iterdir():
        shutil.move(p, out / p.name) if p.name != '日志' else [shutil.move(x, out / x.name) for x in p.iterdir()]
    return out, m, before


def test_put_back_and_undo(tmp_path):
    out, m, before = _taken_apart(tmp_path)
    assert not m.exists() and (out / f'李四_{LS}').is_dir()
    was = {k for k in tree(out) if not k.startswith(('软件记录', '原文件备份', '分类日志', '案件数据包')) and '.jsonl' not in k}
    scan = CK.inspect(str(out))
    it, = [i for i in scan['items'] if i['key'] == 'putback']
    assert it['n'] == 1 and not it['on'] and '我整理的' in it['detail']
    res = tidyup.run(str(out), {'putback'}, log=Q, workers=1)
    assert not res['failed'] and tree(m) == before           # 一字不差,包括压缩包
    assert not list((out / '手动放入的材料').rglob('*')), list((out / '手动放入的材料').rglob('*'))
    assert not (out / f'李四_{LS}').exists() and not (out / '手动放入的材料').exists()
    assert (out / f'张三_{ZS}' / '银行流水').is_dir() and len(putback.plan(str(out))['tops']) == 0
    assert (out / '软件记录').is_dir() and not [p for p in out.iterdir() if p.name.startswith('原文件备份')]
    tidyup.undo(str(out), log=Q)
    now = {k for k in tree(out) if not k.startswith(('软件记录', '案件数据包'))}
    assert not m.exists() and {k for k in was if k.split('/')[-1] not in ('文件名对照表.xlsx', '反馈核对表.csv')} <= now
    assert putback.plan(str(out))['tops'] == ['我整理的']


def test_put_back_leaves_files_archived_before(tmp_path):
    """那份材料以前正常归档过的,放回时不能把正常归档的收走。"""
    out = lib_with(tmp_path)
    keepers = {k for k in tree(out) if k.startswith('张三')}
    m = out / '我的'
    m.mkdir()
    (m / f'张三_{ZS}_户籍.txt').write_text('户籍登记内容' * 40, encoding='utf-8')
    (m / '别的.txt').write_text('另外的内容' * 40, encoding='utf-8')
    stage = out / '手动放入的材料'
    stage.mkdir()
    time.sleep(1.1)
    shutil.move(m, stage / '我的')
    got = {}
    run_job(opts([str(stage)], str(out)), log=Q, progress=Q, ask_password=Q, done_cb=got.update)
    b, = got['backups']
    shutil.move(b, out / os.path.basename(b))
    _old_logs(out)
    ids = {k for k, st in Library(str(out)).current_files().items() if st['path'].startswith('张三')}
    assert not ids & set(putback.plan(str(out))['placed']) or got['reimport_skipped'] == 0
    tidyup.run(str(out), {'putback'}, log=Q, workers=1)
    assert keepers <= set(tree(out)) and len(list(m.iterdir())) == 2


def test_cancelled_archive_goes_back(tmp_path):
    """勾了「你自己建的文件夹」按人归档,中途取消:没轮到的搬回原处。"""
    import threading
    out = lib_with(tmp_path)
    m = own(out)
    before = tree(m)
    ev = threading.Event()
    ev.set()
    CK.run(CK.inspect(str(out)), {'own'}, log=Q, make_opts=opts, cancel=ev)
    assert tree(m) == before and not (out / CK.LOOSE_DIR).exists()


def test_batches_numbered_marked_and_reimport_still_known(tmp_path):
    out = lib_with(tmp_path)
    files = {f'张三_{ZS}_户籍补充.txt': '第二次回来的' * 40}
    res = go(tmp_path, out, files, batch_mark=True)
    assert res['batch'] == 2
    new, = [k for k in tree(out) if '_第2批' in k]
    assert new.startswith(f'张三_{ZS}/') and new.endswith('_第2批.txt')
    assert not [k for k in tree(out) if '_第1批' in k]
    assert go(tmp_path, out, files, batch_mark=True)['reimport_skipped'] == 1
    lib = Library(str(out))
    assert sorted(batch.numbers(lib).values()) == [1, 1, 2] and batch.following(lib) == 3
    recs = [r for r in lib._read_ledger() if r['type'] == 'file']
    for r in recs:                                         # 旧版没记批次的:按时间隔开推算
        r.pop('batch')
    recs[-1]['time'] = '2099-01-01T00:00:00'
    (out / '软件记录' / '归档记录.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in recs), encoding='utf-8')
    assert sorted(batch.numbers(Library(str(out))).values()) == [1, 1, 2]
    assert batch.mark('流水_第2批.xlsx', 3) == '流水_第3批.xlsx'


def test_adjust_by_hand_and_undo(tmp_path):
    out = lib_with(tmp_path)
    go(tmp_path, out, {'说不清是谁的.txt': '没有姓名的内容' * 40})
    rows = {r['name']: r for r in adjust.rows(str(out))}
    flow, = [r for r in rows.values() if r['kind'] == '银行流水']
    unk, = [r for r in rows.values() if r['folder'] == '未分类']
    before = set(tree(out))
    res = adjust.run(str(out), [(flow, {'folder': '王五', 'name': '王五的建行流水.xlsx'}), (unk, {'folder': f'张三_{ZS}'})],
                     [(f'张三_{ZS}', f'张三_{ZS}_重点')], log=Q, workers=1)
    assert res['moved'] == 2 and not res['failed']
    now = set(tree(out))
    assert '王五/银行流水/王五的建行流水.xlsx' in now and '王五/银行流水/流水原件/王五的建行流水.xlsx' in now
    assert any(k.startswith(f'张三_{ZS}_重点/其他数据/说不清') for k in now) and not (out / f'张三_{ZS}').exists()
    lib = Library(str(out))
    assert all((out / st['path']).is_file() for st in lib.current_files().values())
    hand = tidyup._hand_moved(lib)
    assert {flow['rid'], unk['rid']} <= hand               # 重新识别不会再改回去
    assert not [i for i in tidyup.plan(str(out), log=Q, everything=True)['items'] if i['rid'] in hand]
    tidyup.undo(str(out), log=Q)
    back = set(tree(out))
    assert {k for k in before if not k.startswith('软件记录')} <= back and not (out / '王五').exists()


def test_adjust_checks_names(tmp_path):
    out = lib_with(tmp_path)
    assert adjust.check_name('新名字', 'a.xlsx') == ('新名字.xlsx', '') and adjust.check_name('新名字.xlsx', 'a.xlsx')[0] == '新名字.xlsx'
    assert adjust.check_name('  ', 'a.xlsx')[1] and adjust.check_name('账户汇总_x', 'a.xlsx')[1]
    assert adjust.check_folder('软件记录', str(out))[1] and adjust.check_folder('', str(out))[1]
    (out / '李四').mkdir()
    assert adjust.check_folder('李四', str(out), f'张三_{ZS}')[1] and adjust.check_folder('李四', str(out)) == ('李四', '')
    assert '..' not in adjust.check_folder('../x', str(out))[0].replace('/', os.sep).split(os.sep)


def test_backup_not_repeated(tmp_path):
    """反复整理:没改动的不进备份,和以前备份一样的不再多占空间。"""
    out = lib_with(tmp_path)
    f = out / f'张三_{ZS}' / '其他数据'
    f = next(f.iterdir())
    k1 = tidyup.Keeper(str(out))
    k1.save(str(f))
    old = f.read_bytes()
    f.write_bytes(b'new')
    k1.finish({}, {})
    f.write_bytes(old)
    k2 = tidyup.Keeper(str(out))
    k2.save(str(f))
    p1, p2 = (os.path.join(k.dir, '改写前', os.path.relpath(f, out)) for k in (k1, k2))
    assert os.path.samefile(p1, p2)
    k2.finish(k2.snapshot(), {})
    assert not os.path.exists(p2) and os.path.exists(p1) and k2.empty()


def test_preview_name_edit_is_used(tmp_path):
    out = tmp_path / 'lib'

    def edit(plan):
        plan[0].hand_name = '我起的名字.txt'
        return True
    src = tmp_path / 'in'
    src.mkdir()
    (src / f'张三_{ZS}_户籍.txt').write_text('户籍登记内容' * 40, encoding='utf-8')
    run_job(opts([str(src)], str(out), preview=True), log=Q, progress=Q, ask_password=Q, confirm_cb=edit)
    assert (out / f'张三_{ZS}' / '其他数据' / '我起的名字.txt').is_file()
