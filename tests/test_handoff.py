# -*- coding: utf-8 -*-
"""Case Intel 打开本软件(fac-handoff/1)。数据全部编造。"""
import hashlib
import json
import csv
import os
import threading
import time
import zipfile

import pytest
from openpyxl import Workbook

from fac import handoff as HO
from fac.pipeline import JobOptions, run_job
from fac.roster import Roster
from fake_case_intel import FakeCaseIntel

ID = '110101199203077752'


def snapshot(d):
    return {os.path.relpath(os.path.join(r, f), d): hashlib.sha1(open(os.path.join(r, f), 'rb').read()).hexdigest()
            for r, _d, fs in os.walk(d) for f in fs}


def flow(path):
    wb = Workbook()
    ws = wb.active
    ws.append(['本方账号', '本方户名', '交易日期', '交易金额', '余额', '对方户名', '对方账号', '摘要'])
    ws.append(['6222000000000009', '张三', '2024-01-02', '100.00', '1100.00', '李四', '6222000000000001', '转账'])
    ws.append(['6222000000000009', '张三', '认不出', '77.00', '', '赵六', '', '没写日期'])
    ws.append(['6222000000000009', '张三', '2024-01-03', '-50.00', '1050.00', '王五', '6222000000000002', '还款'])
    wb.save(path)


@pytest.fixture
def stuff(tmp_path):
    src = tmp_path / '材料'
    src.mkdir()
    flow(src / f'工商银行_张三_{ID}_交易明细.xlsx')
    (src / f'张三_{ID}_情况说明.txt').write_text('张三的情况说明,内容编造。' * 50, 'utf-8')
    inner = tmp_path / 'i.zip'
    with zipfile.ZipFile(inner, 'w') as z:
        z.writestr(f'张三_{ID}_房产.txt', '房产查询结果,内容编造。' * 50)
    with zipfile.ZipFile(src / '反馈.zip', 'w') as z:
        z.write(inner, '里层.zip')
    inner.unlink()
    return src


def job(tmp, **kw):
    a = tmp / 'a.zip'
    a.write_bytes(b'x')
    return dict({'schema': HO.SCHEMA, 'job_id': 'j1', 'case_id': 1, 'inputs': [str(a)], 'out_dir': str(tmp / 'out'), 'return_ticket': 't'}, **kw)


def test_check_job(tmp_path):
    ok = HO.check_job(job(tmp_path, people=[{'name': '张 三', 'id_card': ID, 'aliases': ['小,张']}, {'name': ''}, 5], review='x', later=1))
    assert ok['people'] == [['张三', ID, '小张']] and ok['review'] == 'doubt'
    for bad in ({'schema': 'x'}, {'job_id': '../a'}, {'inputs': []}, {'inputs': ['a.zip']}, {'inputs': [str(tmp_path / '没有.zip')]}, {'out_dir': 'out'},
                {'return_ticket': ''}, {'inputs': [str(tmp_path)]}, {'inputs': [str(tmp_path)], 'out_dir': str(tmp_path)},
                {'out_dir': str(tmp_path)}):
        with pytest.raises(HO.LinkError):
            HO.check_job(job(tmp_path, **bad))


def test_register(tmp_path, monkeypatch):
    monkeypatch.setattr(HO, 'where_file', lambda: str(tmp_path / 'x' / 'where.json'))
    assert not HO.register()                                       # 源码运行不登记
    assert HO.register(str(tmp_path / 'a.exe'))
    d = json.loads((tmp_path / 'x' / 'where.json').read_text('utf-8'))
    assert d['app'] == HO.APP and d['handoff'] == 1 and d['command'] == [str(tmp_path / 'a.exe')]


def test_keep_source_never_touches_materials(stuff, tmp_path):
    before, out = snapshot(stuff), tmp_path / 'out'

    def once():
        o = JobOptions([str(stuff)], str(out), Roster.from_text(''), unit_mode='category', tidy_flows=True, delete_ok=True, lib_roster=True)
        o.keep_source = True
        s = {}
        run_job(o, lambda *_a: None, lambda *_a: None, lambda *_a: None, done_cb=s.update)
        return s
    s = once()
    assert s['files'] == 3 and not s['failed'] and snapshot(stuff) == before
    assert not s.get('backups') and not any(p.name.startswith('.分类tmp') for p in out.iterdir())
    again = once()
    assert again['reimport_skipped'] == 3 and snapshot(stuff) == before


def rows(lib, name):
    # 整理过的流水文件名会带标记,除此以外应该一样
    with open(lib / '案件数据包' / name, encoding='utf-8-sig', newline='') as fp:
        rs = list(csv.reader(fp))
    i = rs[0].index('归档编号') if '归档编号' in rs[0] else -1              # 归档编号带时间,每次都不同
    return sorted(tuple(v.replace('_软件整理', '') for j, v in enumerate(r) if j != i) for r in rs)


def test_lean_same_package_without_books(stuff, tmp_path):
    (tmp_path / '另').mkdir()
    flow(stuff / f'建设银行_李四_110101199001012344_交易明细.xlsx')
    flow(stuff / f'工商银行_张三_{ID}_交易明细(1).xlsx')
    wb = Workbook()
    wb.active.append(['姓名', '身份证号', '联系电话', '家庭住址'])
    wb.active.append(['张三', ID, '13800000000', '编造市编造路1号'])
    wb.save(stuff / f'张三_{ID}_户籍信息.xlsx')

    def once(out, lean):
        o = JobOptions([str(stuff)], str(out), Roster.from_text(''), unit_mode='category', tidy_flows=not lean, account_summary=not lean,
                       extract_info=not lean, case_package=True, kick_dups=True, lib_roster=True, auto_claim=True)
        o.keep_source, o.lean = True, lean
        s = {}
        run_job(o, lambda *_a: None, lambda *_a: None, lambda *_a: None, done_cb=s.update)
        assert s['package']['transactions'] and not s.get('error')
        return s
    full, lean = tmp_path / 'full', tmp_path / 'lean'
    once(full, False)
    once(lean, True)
    left = rows(lean, '没导入的流水.csv')
    assert len(left) == 3 and any(r[1] == '6222000000000009' and r[3] == '3' and r[4] == 'no_date' and '没写日期' in r[5] for r in left), left
    assert {p.name for p in (full / '案件数据包').iterdir()} == {p.name for p in (lean / '案件数据包').iterdir()}
    for p in (lean / '案件数据包').glob('*.csv'):
        assert rows(lean, p.name) == rows(full, p.name), p.name
    made = [p.name for p in lean.rglob('*.xlsx') if any(k in p.name for k in ('流水总表', '账户汇总', '人员信息表', '共同对手', '软件整理'))]
    assert not made and not list(lean.rglob('流水原件'))
    # 以后想要:「整理已有文件夹」里补做,不用重新分类
    from fac import checkup
    scan = checkup.inspect(str(lean))
    on = {i['key'] for i in scan['items'] if i['n'] and i['on']}
    assert {'untidied', 'extract'} <= on
    checkup.run(scan, on)
    made = ' '.join(p.name for p in lean.rglob('*.xlsx'))
    assert [k for k in ("流水总表", "账户汇总", "人员信息表", "软件整理") if k not in made] == [], made
    assert rows(lean, '交易.csv') == rows(full, '交易.csv')


def last(ci):
    return ci.got[-1]['state'] if ci.got else ''


def wait(app, cond, secs=60):
    t = time.time()
    while not cond():
        assert time.time() - t < secs, '等太久了'
        app.processEvents()
        time.sleep(0.01)


@pytest.fixture
def gui(monkeypatch, tmp_path):
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    from fac import config as conf
    from fac import gui as g
    app = QApplication.instance() or QApplication([])
    cfg = tmp_path / 'cfg.json'
    cfg.write_text(json.dumps({'out_dir': '平时的位置', 'roster_text': '别的案子的人', 'preview': True, 'delete_ok': True}, ensure_ascii=False), 'utf-8')
    monkeypatch.setattr(conf, 'CONF_FILE', str(cfg))
    monkeypatch.setattr(conf, 'LOCKED', False)
    old = cfg.read_bytes()
    wins, cis = [], []

    def start(ci):
        cis.append(ci)
        link = HO.Link(ci.port, ci.ticket, beat=0.05)
        link.take()
        w = g.MainWindow()
        wins.append(w)
        w.show()
        w.link_start(link)
        return w, link
    yield app, start
    for w in wins:                       # 测试中途失败的:先停下来,别把输密码的窗口留给下一个测试
        w._link_cancel()
        t = time.time()
        while not w.btn_run.isEnabled() and time.time() - t < 20:
            app.processEvents()
            time.sleep(0.01)
        w.close()
    for c in cis:
        c.close()
    assert cfg.read_bytes() == old, '联动不能改平时的设置'


def test_whole_run_done_and_again(gui, stuff, tmp_path):
    app, start = gui
    before, out = snapshot(stuff), tmp_path / '归档'
    ci = FakeCaseIntel([stuff], out, people=[{'name': '张三', 'id_card': ID}])
    w, link = start(ci)
    wait(app, lambda: last(ci) == 'done')
    end = ci.got[-1]
    assert ci.states() == ['running', 'done'] and end['seq'] == 1 and end['percent'] == 100 and end['case_id'] == 12
    assert end['summary']['files'] == 3 and end['summary']['people'] == 1 and not end['summary']['unclassified']
    assert (out / '案件数据包' / 'manifest.json').is_file() and snapshot(stuff) == before
    st = HO.read_state(str(out))
    assert st['state'] == 'done' and st['seq'] == 1 and st['job_id'] == 'job-1'
    text = (out / '软件记录' / HO.JOB_FILE).read_text('utf-8')
    assert ci.back not in text and '张三' not in text
    assert [g['percent'] for g in ci.got] == sorted(g['percent'] for g in ci.got)
    ci.reply = {'ok': True, 'importing': True}
    wait(app, lambda: link.importing)
    w._link_again()
    assert w.btn_run.isEnabled() and '正在导入' in w.lbl_link.text()
    ci.reply = {'ok': True}
    wait(app, lambda: not link.importing)
    w._link_again()
    wait(app, lambda: ci.got[-1]['state'] == 'done' and ci.got[-1]['seq'] == 2)
    w.close()
    assert ci.got[-1]['state'] == 'closed' and HO.read_state(str(out))['state'] == 'done'


def test_password_review_cancel_and_resume(gui, stuff, tmp_path, monkeypatch):
    pyzipper = pytest.importorskip('pyzipper')
    from PySide6.QtWidgets import QInputDialog
    app, start = gui
    with pyzipper.AESZipFile(stuff / '加密.zip', 'w', encryption=pyzipper.WZ_AES) as z:
        z.setpassword(b'abc')
        z.writestr('不知道是谁的.txt', '看不出是谁的材料。' * 50)
    monkeypatch.setattr(QInputDialog, 'getText', lambda *a, **k: (time.sleep(0.3), ('abc', True))[1])
    out = tmp_path / '归档'
    ci = FakeCaseIntel([stuff], out)
    w, link = start(ci)

    def press_cancel():                          # 正开着清单(界面停在对话框里),Case Intel 点了取消
        t = time.time()
        while time.time() - t < 60 and not (ci.got and ci.got[-1]['need'] == 'review'):
            time.sleep(0.02)
        ci.reply = {'ok': True, 'cancel': True}
    threading.Thread(target=press_cancel, daemon=True).start()
    wait(app, lambda: last(ci) == 'cancelled')
    assert HO.read_state(str(out))['state'] == 'cancelled'
    w.close()
    # 接着做:同一个任务,这次不停下来看
    ci2 = FakeCaseIntel([stuff], out, review='none')
    start(ci2)
    wait(app, lambda: last(ci2) == 'done')
    assert any(g['need'] == 'password' for g in ci2.got) and ci2.got[-1]['summary']['unclassified'] == 1


def test_case_intel_gone_work_still_finishes(gui, stuff, tmp_path):
    app, start = gui
    ci = FakeCaseIntel([stuff], tmp_path / '归档')
    ci.code = 401
    _w, link = start(ci)
    wait(app, lambda: HO.read_state(str(tmp_path / '归档')).get('state') == 'done')
    assert link.cut_off and len(ci.got) <= 2


def test_bad_job_reports_reason(tmp_path):
    ci = FakeCaseIntel([tmp_path / '没有.zip'], tmp_path / 'out')
    try:
        with pytest.raises(HO.LinkError, match='找不到这些材料'):
            HO.Link(ci.port, ci.ticket).take()
        assert ci.got[-1]['state'] == 'failed' and '找不到' in ci.got[-1]['text']
        with pytest.raises(HO.LinkError, match='过期'):
            HO.Link(ci.port, 'x').take()
    finally:
        ci.close()
    with pytest.raises(HO.LinkError, match='连不上'):
        HO.Link(ci.port, 'x').take()
    with pytest.raises(HO.LinkError):
        HO.Link('', '')


def test_env_ticket_is_removed(monkeypatch):
    monkeypatch.setenv('CI_PORT', '5')
    monkeypatch.setenv('CI_TICKET', 'x')
    HO.Link.from_env()
    assert 'CI_TICKET' not in os.environ and 'CI_PORT' not in os.environ
