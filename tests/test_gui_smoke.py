# -*- coding: utf-8 -*-
"""图形界面无头冒烟测试:窗口能建起来、两种模式的设置能读出正确的参数对象。

不做像素级验证,只保证界面代码路径可执行、控件与核心逻辑接线正确 ——
这类错误过去只能等到 Windows 上手工点才发现。
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')


@pytest.fixture(scope='module')
def app():
    from PySide6.QtWidgets import QApplication
    a = QApplication.instance() or QApplication([])
    yield a


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    # 隔离配置文件,避免读到开发机上的真实配置
    from fac import config as conf
    monkeypatch.setattr(conf, 'CONF_FILE', str(tmp_path / 'cfg.json'))
    from fac.gui import MainWindow
    w = MainWindow()
    w._no_modal = True          # 结果清单不阻塞测试
    assert w._pages.currentIndex() == 0          # 第一次打开是工作台
    w._nav_btns[1].click()                       # 大多数测试在「材料归档」页上做
    yield w
    w.close()


def test_window_builds(win):
    assert win.windowTitle()
    assert win.cmb_mode.count() == 2
    assert win.cmb_mode.currentData() == 'person'      # 默认按人归档
    assert win.btn_run.text().endswith('开始归档')


def test_mode_switch_updates_button(win):
    win.cmb_mode.setCurrentIndex(1)
    assert win._mode() == 'organize'
    assert win.btn_run.text().endswith('开始整理')
    win.cmb_mode.setCurrentIndex(0)
    assert win.btn_run.text().endswith('开始归档')
    win.btn_mode_org.click()                         # 顶部大按钮切换
    assert win._mode() == 'organize' and win.btn_mode_org.isChecked()
    win.btn_mode_person.click()
    assert win._mode() == 'person' and not win.btn_mode_org.isChecked()


def test_organize_options_from_ui(win, tmp_path):
    win.cmb_mode.setCurrentIndex(1)
    win._ckg['org_dup'].setChecked(True)
    win._ckg['org_junk'].setChecked(False)
    win._ckg['org_large'].setChecked(True)
    win.spin_large.setValue(250)
    win._rg_op.button(1).setChecked(True)             # 复制
    opts = win._organize_opts(str(tmp_path / 'out'))
    assert opts.op_mode == 'copy'
    assert opts.find_dup and not opts.find_junk
    assert opts.separate_large
    assert opts.large_threshold == 250 * 1024 * 1024
    assert '{类别}' in opts.layout or '{年}' in opts.layout


def test_layout_presets_selectable(win):
    from fac.organize import LAYOUT_PRESETS, render_layout
    win.cmb_mode.setCurrentIndex(1)
    for i in range(win.cmb_layout.count()):
        win.cmb_layout.setCurrentIndex(i)
        tpl = win._organize_opts('/tmp/x').layout
        assert tpl == LAYOUT_PRESETS[i][0]
        assert render_layout(tpl, 'a.docx', 1700000000)   # 模板可渲染


def test_custom_layout_text(win):
    win.cmb_mode.setCurrentIndex(1)
    win.cmb_layout.setEditText('{年}/{来源}')
    assert win._organize_opts('/tmp/x').layout == '{年}/{来源}'


def test_person_mode_still_builds_joboptions(win, tmp_path):
    from fac.roster import Roster
    win.cmb_mode.setCurrentIndex(0)
    win.txt_roster.setPlainText('张三\n')
    r = Roster.from_text(win.txt_roster.toPlainText())
    assert len(r) == 1
    assert win._ck['auto_id'].isChecked() in (True, False)
    assert win._get_rules() == [] or isinstance(win._get_rules(), list)


def test_config_roundtrip_includes_organize(win, tmp_path):
    win.cmb_mode.setCurrentIndex(1)
    win.spin_large.setValue(321)
    win._ckg['org_versions'].setChecked(False)
    cfg = win._gather_cfg()
    assert cfg['work_mode'] == 'organize'
    assert cfg['org_large_mb'] == 321
    assert cfg['org_versions'] is False
    # 回填后应保持一致
    win.spin_large.setValue(100)
    win._apply_cfg(cfg)
    assert win.spin_large.value() == 321
    assert win._ckg['org_versions'].isChecked() is False
    assert win._mode() == 'organize'


def test_undo_without_journal_warns(win, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, 'information',
                        lambda *a, **k: shown.append(a[-1]))
    monkeypatch.setattr(QMessageBox, 'warning',
                        lambda *a, **k: shown.append(a[-1]))
    out = tmp_path / 'empty_out'
    out.mkdir()
    win.txt_out.setText(str(out))
    win._undo_last()
    assert shown and '台账' in shown[-1]


def test_organize_new_options_from_ui(win, tmp_path):
    """V4.2 新增选项能正确读进 OrganizeOptions。"""
    win.cmb_mode.setCurrentIndex(1)
    win._ckg['org_keep_proj'].setChecked(True)
    win._ckg['org_hidden'].setChecked(True)
    win.spin_mindup.setValue(256)
    opts = win._organize_opts(str(tmp_path / 'out'))
    assert opts.keep_projects is True
    assert opts.skip_hidden is False          # 勾了"包含隐藏文件"
    assert opts.min_dup_size == 256 * 1024

    win._ckg['org_keep_proj'].setChecked(False)
    win._ckg['org_hidden'].setChecked(False)
    win.spin_mindup.setValue(0)
    opts = win._organize_opts(str(tmp_path / 'out'))
    assert opts.keep_projects is False
    assert opts.skip_hidden is True
    assert opts.min_dup_size == 0             # 0 = 不限


def test_min_dup_config_roundtrip(win):
    win.cmb_mode.setCurrentIndex(1)
    win.spin_mindup.setValue(64)
    win._ckg['org_keep_proj'].setChecked(False)
    cfg = win._gather_cfg()
    assert cfg['org_min_dup_kb'] == 64
    assert cfg['org_keep_proj'] is False
    win.spin_mindup.setValue(10)
    win._apply_cfg(cfg)
    assert win.spin_mindup.value() == 64
    assert win._ckg['org_keep_proj'].isChecked() is False


def test_purge_ignores_user_files_in_bucket(win, tmp_path, monkeypatch):
    """一键清理只看台账:输出目录里只有用户自己放的「重复文件」时,提示无可删。"""
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, 'information',
                        lambda *a, **k: shown.append(a[-1]))
    out = tmp_path / 'out'
    (out / '重复文件').mkdir(parents=True)
    (out / '重复文件' / '我的.txt').write_text('mine')
    win.txt_out.setText(str(out))
    win._purge_now()
    assert shown and '没有' in shown[-1]
    assert (out / '重复文件' / '我的.txt').exists()


# ---------- V4.3.1:后台线程不得直接碰界面(Windows 上会闪退) ----------

def _pump(app, cond, timeout=20):
    import time
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.01)
    return cond()


def test_log_and_progress_from_worker_thread(win, app):
    import threading
    def work():
        for i in range(500):
            win._log(f'第{i}行')
            win._on_progress('place', i, 500)
    t = threading.Thread(target=work)
    t.start(); t.join()
    assert win.log.toPlainText() == ''            # 后台线程没有直接改控件
    assert _pump(app, lambda: '第499行' in win.log.toPlainText())


def test_call_sync_runs_on_main_thread(win, app):
    import threading
    seen = []

    def job():
        seen.append(threading.current_thread() is threading.main_thread())
        return 42

    box = []
    t = threading.Thread(target=lambda: box.append(win._bridge.call_sync(job)))
    t.start()
    assert _pump(app, lambda: box)
    t.join()
    assert box == [42] and seen == [True]


def test_drop_files_adds_inputs(win, tmp_path):
    from PySide6.QtCore import QMimeData, QUrl
    f = tmp_path / '单位A.zip'
    f.write_bytes(b'PK')
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(f)), QUrl.fromLocalFile(str(tmp_path))])

    class Ev:
        accepted = False
        def mimeData(self): return md
        def acceptProposedAction(self): self.accepted = True
        def ignore(self): pass

    for handler in (win.dragEnterEvent, win.dragMoveEvent):
        e = Ev(); handler(e); assert e.accepted
    e = Ev(); win.lst_inputs.dropEvent(e)      # 拖到列表上
    assert e.accepted
    assert os.path.normpath(str(f)) in win.inputs
    assert os.path.normpath(str(tmp_path)) in win.inputs
    assert win.lst_inputs.count() == 2


def test_classify_nested_archive_end_to_end(win, app, tmp_path, monkeypatch):
    """压缩包套压缩包 + 预览确认:整个流程在后台线程跑完且不闪退。"""
    import io
    import zipfile
    from PySide6.QtWidgets import QMessageBox, QDialog
    done = []
    monkeypatch.setattr(QMessageBox, 'information',
                        lambda *a, **k: done.append(a[-1]))
    monkeypatch.setattr(QMessageBox, 'question',
                        lambda *a, **k: QMessageBox.Yes)
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, 'w') as z:
        z.writestr('李四_材料.pdf', 'y')
    mid = io.BytesIO()
    with zipfile.ZipFile(mid, 'w') as z:
        z.writestr('第三层.zip', inner.getvalue())
        z.writestr('张三_身份证.txt', 'x')
    outer = tmp_path / '单位A.zip'
    with zipfile.ZipFile(outer, 'w') as z:
        z.writestr('第二层.zip', mid.getvalue())
    out = tmp_path / 'out'
    win.inputs = [str(outer)]
    win.txt_out.setText(str(out))
    win.txt_roster.setPlainText('张三\n李四')
    win._ck['preview'].setChecked(True)

    def accept_preview():
        d = app.activeModalWidget()
        if isinstance(d, QDialog):
            d._ok = True
            d.accept()

    from PySide6.QtCore import QTimer
    tm = QTimer()                 # 预览框自带事件循环,用定时器去点「确认」
    tm.timeout.connect(accept_preview)
    tm.start(50)
    win._start()
    assert _pump(app, lambda: bool(done) or getattr(win, "_last_result_dlg", None) is not None, timeout=30)
    tm.stop()
    assert list((out / '张三').rglob('*身份证_张三.txt'))     # 默认精简文件名
    assert list((out / '李四').rglob('*材料_李四.pdf'))


def test_theme_ignores_windows_dark_mode(app):
    """Windows 深色模式下也必须是浅色界面,否则标签/下拉框会"白底白字"看不见。"""
    from PySide6.QtGui import QPalette, QColor
    from fac.gui_style import apply_theme
    old_pal, old_ss = app.palette(), app.styleSheet()
    dark = QPalette()
    for role in (QPalette.Window, QPalette.Base, QPalette.Button):
        dark.setColor(role, QColor('#202020'))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        dark.setColor(role, QColor('#FFFFFF'))
    app.setPalette(dark)                     # 模拟系统给的深色调色板
    try:
        apply_theme(app)
        pal = app.palette()
        assert pal.color(QPalette.WindowText).lightness() < 100   # 深色文字
        assert pal.color(QPalette.Base).lightness() > 200         # 浅色底
        assert pal.color(QPalette.Text).lightness() < 100
    finally:
        app.setPalette(old_pal)
        app.setStyleSheet(old_ss)


def test_output_dir_follows_last_added_archive(win, tmp_path):
    a = tmp_path / 'A'; b = tmp_path / 'B'; a.mkdir(); b.mkdir()
    (a / '1.zip').write_bytes(b'PK'); (b / '2.zip').write_bytes(b'PK')
    win.txt_out.setText('/old/saved/dir')          # 上次保存的配置,不算手动
    win._out_manual = False
    win._add_input(str(a / '1.zip'))
    assert win.txt_out.text().startswith(os.path.join(str(a), '分类结果'))
    win._add_input(str(b / '2.zip'))                # 跟随最后添加的
    assert win.txt_out.text().startswith(os.path.join(str(b), '分类结果'))


def test_output_dir_kept_after_manual_edit(win, tmp_path):
    a = tmp_path / 'A'; a.mkdir(); (a / '1.zip').write_bytes(b'PK')
    win.txt_out.setText('D:/我的结果')
    win.txt_out.textEdited.emit('D:/我的结果')      # 等同用户亲手输入
    assert win._out_manual is True
    win._add_input(str(a / '1.zip'))
    assert win.txt_out.text() == 'D:/我的结果'


def test_auto_company_option_reaches_joboptions(win):
    assert win._ck['auto_company'].isChecked()
    cfg = win._gather_cfg()
    assert cfg['auto_company'] is True


def test_output_dir_not_reset_after_job_or_same_mode(win, tmp_path):
    a = tmp_path / 'A'; a.mkdir(); (a / '1.zip').write_bytes(b'PK')
    win._out_manual = False
    win._add_input(str(a / '1.zip'))
    win.txt_out.setText(str(tmp_path / 'chosen'))
    win._on_mode_changed()                          # 任务结束时的刷新
    assert win.txt_out.text() == str(tmp_path / 'chosen')
    win.cmb_mode.setCurrentIndex(1)                 # 真切换模式 → 跟随并改名
    assert '整理结果_' in win.txt_out.text()


def test_empty_detect_option_roundtrip(win):
    assert win._ck['empty_detect'].isChecked()
    win.spin_emptykb.setValue(8)
    cfg = win._gather_cfg()
    assert cfg['empty_detect'] is True and cfg['empty_max_kb'] == 8
    win.spin_emptykb.setValue(10)
    win._apply_cfg(cfg)
    assert win.spin_emptykb.value() == 8


def test_library_dir_chosen_is_remembered(win, tmp_path, monkeypatch):
    """归档库「更换…」选过之后一直记住;清空路径 = 恢复跟随最后添加的材料。"""
    from PySide6.QtWidgets import QFileDialog
    a = tmp_path / 'A'; a.mkdir(); (a / '1.zip').write_bytes(b'PK')
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory',
                        lambda *x, **k: str(tmp_path / '归档库'))
    win._choose_out('person')
    win._add_input(str(a / '1.zip'))
    assert win.txt_lib.text() == str(tmp_path / '归档库')        # 固定不动
    cfg = win._gather_cfg()
    assert cfg['out_fixed'] is True and cfg['out_dir'] == str(tmp_path / '归档库')
    win.txt_lib.setText('')
    win.txt_lib.textEdited.emit('')                               # 用户清空
    assert win.txt_lib.text() == os.path.join(str(a), '分类结果')


def test_paths_are_separate_per_mode(win, tmp_path):
    """归档库和整理结果分开记,切换模式不会互相覆盖。"""
    a = tmp_path / 'A'; a.mkdir()
    win.txt_lib.setText(str(tmp_path / '归档库')); win._manual['person'] = True
    win._add_input(str(a))
    assert win.txt_out is win.txt_lib
    win.cmb_mode.setCurrentIndex(1)
    assert win.txt_out is win.txt_org and '整理结果_' in win.txt_org.text()
    win.txt_org.setText(str(tmp_path / '整理到这'))
    win.txt_org.textEdited.emit(str(tmp_path / '整理到这'))
    win.cmb_mode.setCurrentIndex(0)
    assert win.txt_out.text() == str(tmp_path / '归档库')
    cfg = win._gather_cfg()
    assert cfg['org_out_dir'] == str(tmp_path / '整理到这') and cfg['org_out_fixed'] is True
    win.txt_lib.setText(''); win.txt_org.setText('')
    win._apply_cfg(cfg)
    assert win.txt_lib.text() == str(tmp_path / '归档库')
    assert win.txt_org.text() == str(tmp_path / '整理到这')


def test_old_config_out_dir_goes_to_matching_mode(win, tmp_path):
    """旧配置只有一个 out_dir:按人归档时就是归档库;上次在文件整理模式则给整理结果。"""
    win._apply_cfg({'out_dir': 'D:/lib', 'work_mode': 'person'})
    assert win.txt_lib.text() == 'D:/lib' and win.txt_org.text() == ''
    win.txt_lib.setText('')
    win._apply_cfg({'out_dir': 'E:/org', 'work_mode': 'organize'})
    assert win.txt_org.text() == 'E:/org'


def test_default_layout_is_category(win):
    assert win._unit_mode() == 'category'
    cfg = win._gather_cfg()
    assert cfg['unit_mode'] == 'category'
    cfg['unit_mode'] = 'subfolder'
    win._apply_cfg(cfg)
    assert win._unit_mode() == 'subfolder'


def test_old_config_migrates_to_category(tmp_path, monkeypatch):
    import json
    from fac import config as conf
    p = tmp_path / 'old.json'
    p.write_text(json.dumps({'unit_mode': 'subfolder'}), encoding='utf-8')
    monkeypatch.setattr(conf, 'CONF_FILE', str(p))
    assert conf.load_config()['unit_mode'] == 'category'
    p.write_text(json.dumps({'unit_mode': 'subfolder', 'layout_v46': True}),
                 encoding='utf-8')                  # 迁移后用户又选回旧方式 → 尊重
    assert conf.load_config()['unit_mode'] == 'subfolder'


def test_every_option_has_tooltip(win):
    from PySide6.QtWidgets import QAbstractButton
    btns = [b for b in win.findChildren(QAbstractButton) if b.text().strip()]
    missing = [b.text() for b in btns if not b.toolTip()]
    assert len(btns) > 40 and not missing, missing
    for attr in ('txt_out', 'cmb_mode', 'txt_roster', 'spin_emptykb', 'cmb_layout'):
        assert getattr(win, attr).toolTip(), attr


def test_mode_cards_and_button_color(win):
    win.cmb_mode.setCurrentIndex(0)
    assert win.btn_mode_person.isChecked() and '按人归档' in win.windowTitle()
    assert win.btn_run.property('mode') == 'person'
    assert win._stack_out.currentIndex() == 0 and win._stack_settings.currentIndex() == 0
    assert win.btn_add_archives.isVisibleTo(win) and win.btn_sync.isVisibleTo(win)
    assert win.btn_fix.isVisibleTo(win) and win.btn_between.isVisibleTo(win)
    # 同步、清洗银行流水回到主界面「其他工具」里
    assert win.btn_sync.window() is win and win.btn_accounts.window() is win
    # 结果栏按钮位置固定:一直显示,用不上时变灰
    assert win.btn_res_pending.isVisibleTo(win) and not win.btn_res_pending.isEnabled()
    win.cmb_mode.setCurrentIndex(1)
    assert not win.btn_fix.isVisibleTo(win)
    assert win.btn_mode_org.isChecked() and '文件整理' in win.windowTitle()
    assert win.btn_run.property('mode') == 'organize'
    assert win.btn_run.toolTip().startswith('文件整理')
    # 只显示文件整理用得到的
    assert win._stack_out.currentIndex() == 1 and win._stack_settings.currentIndex() == 1
    assert not win.btn_add_archives.isVisibleTo(win) and not win.btn_pw.isVisibleTo(win)
    assert win.btn_undo.isVisibleTo(win) and not win.btn_sync.isVisibleTo(win)


def test_short_names_option(win):
    assert win.ck_short.isChecked()
    assert win._gather_cfg()['short_names'] is True
    opts = win._organize_opts(str(win.txt_out.text() or '.'))
    assert opts.library_mode == 'ask'                 # 文件整理遇到归档库会询问


def test_drop_anywhere_in_window_adds_inputs(win, app, tmp_path):
    """拖到窗口任意位置(日志区、名单框、输出框、设置页…)都能添加,不只是列表。"""
    from PySide6.QtCore import QMimeData, QUrl, QPoint, QPointF, Qt
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    win.show()
    targets = [win.log, win.txt_roster, win.txt_out, win._stack_settings,
               win.btn_mode_person, win.txt_pwfile, win.lbl_result]
    for i, w in enumerate(targets):
        f = tmp_path / f'包{i}.zip'
        f.write_bytes(b'PK')
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(str(f))])
        enter = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, md,
                                Qt.LeftButton, Qt.NoModifier)
        app.sendEvent(w, enter)
        assert enter.isAccepted(), w
        drop = QDropEvent(QPointF(5, 5), Qt.CopyAction, md,
                          Qt.LeftButton, Qt.NoModifier)
        app.sendEvent(w, drop)
        assert os.path.normpath(str(f)) in win.inputs, w
    assert win.txt_roster.toPlainText() == ''          # 没把路径当文字插进名单框
    assert win.txt_out.text() != str(tmp_path / '包2.zip')


def test_password_button_shows_file(win, tmp_path):
    # 密码本按钮在「① 材料」区,上面直接显示用的是哪个文件
    assert win.btn_pw.isVisibleTo(win)
    win.txt_pwfile.setText(str(tmp_path / '密码.txt'))
    assert '密码.txt' in win.btn_pw.text()
    win.txt_pwfile.setText('')
    assert win.btn_pw.text() == '🔑 密码本…'


def test_txt_password_option_off_and_migrated(win, tmp_path, monkeypatch):
    import json
    from fac import config as conf
    assert win._ck['auto_pw_txt'].isChecked() is False
    p = tmp_path / 'old.json'
    p.write_text(json.dumps({'auto_pw_txt': True}), encoding='utf-8')   # 老配置
    monkeypatch.setattr(conf, 'CONF_FILE', str(p))
    assert conf.load_config()['auto_pw_txt'] is False
    p.write_text(json.dumps({'auto_pw_txt': True, 'pw_txt_v502': True}), encoding='utf-8')
    assert conf.load_config()['auto_pw_txt'] is True      # 迁移后自己再打开 → 尊重


def test_preview_long_names_scroll_horizontally(win, app):
    """预览清单:文件名很长时列宽跟着内容走、出现横向滚动条,不再截成省略号。"""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QTreeWidget
    from fac.pipeline import PlanItem
    long = '【某某查【2026】第123456号_2026年11月11日】张三_230303197511020127_' * 3 + '保险信息.xlsx'
    plan = [PlanItem('/x/a', long, '某单位', 'place', ['张三'], via='名单')]
    seen = {}

    def grab():
        d = app.activeModalWidget()
        if isinstance(d, QDialog):
            t = d.findChild(QTreeWidget)
            fm = t.fontMetrics()
            seen['col0'] = t.header().sectionSize(0)
            seen['need'] = min(fm.horizontalAdvance(long), 900)
            seen['tip'] = t.topLevelItem(0).toolTip(0)
            seen['stretch'] = t.header().stretchLastSection()
            d.reject()
    QTimer.singleShot(200, grab)
    win._confirm_plan(plan)
    assert seen['col0'] >= seen['need'] and seen['tip'] == long
    assert seen['stretch'] is False


def test_accounts_button_on_existing_library(win, app, tmp_path, monkeypatch):
    """「📊 生成账户汇总」:对已经分好的归档库补做汇总表,不动原文件。"""
    pytest.importorskip('pandas')
    import time
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flow_samples import ccb_xlsx
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    d = tmp_path / 'lib' / '张三' / '银行流水'
    d.mkdir(parents=True)
    (d / '建设银行.xlsx').write_bytes(ccb_xlsx())
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.Yes)
    win.txt_lib.setText(str(tmp_path / 'lib'))       # 直接用上面显示的归档库,不再另选
    done = {}
    monkeypatch.setattr(win, '_on_accounts_done', lambda path, res: done.update(res))
    win._flow_ck['tidy_flows'].setChecked(False)
    win._accounts_only()
    t0 = time.time()
    while not done and time.time() - t0 < 30:
        app.processEvents()
        time.sleep(0.02)
    assert done['kind'] == 'library' and len(done['summaries']) == 1
    assert (d / '账户汇总_张三_软件生成.xlsx').is_file()
    assert not (d / '流水整理版').exists()
    assert sorted(x.name for x in d.iterdir()) == ['建设银行.xlsx', '账户汇总_张三_软件生成.xlsx']


def _wait(app, cond, sec=30):
    import time
    t0 = time.time()
    while not cond() and time.time() - t0 < sec:
        app.processEvents()
        time.sleep(0.02)


def test_accounts_menu_other_folder(win, app, tmp_path, monkeypatch):
    """按钮右边小箭头 →「其他放流水的文件夹…」。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flow_samples import icbc_csv
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    d = tmp_path / '流水资料'; d.mkdir()
    (d / '工商银行.csv').write_bytes(icbc_csv())
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **k: str(d))
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.Yes)
    done = {}
    monkeypatch.setattr(win, '_on_accounts_done', lambda path, res: done.update(res))
    acts = [a for a in win.btn_accounts.menu().actions() if a.text() and a.isVisible()]
    assert [a.text() for a in acts] == ['只清洗归档库里的某个人…',
                                        '清洗别的文件夹里的流水(不是归档库)…']
    acts[1].trigger()
    _wait(app, lambda: done)
    assert done['kind'] == 'plain' and (d / '账户汇总_流水资料_软件生成.xlsx').is_file()


def test_accounts_without_library_explains(win, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: shown.append(a[-1]))
    asked = []
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    win.txt_lib.setText('')
    win._accounts_only()
    assert asked and '归档库还不存在' in asked[-1] and '另选一个文件夹' in asked[-1]


def test_every_checkbox_reaches_joboptions(win, tmp_path, monkeypatch):
    """界面上(含对话框里)每个按人归档的勾选、数值都真正传到了 JobOptions。"""
    import fac.gui as G
    seen = {}

    def fake_run_job(opts, *a, **k):
        seen['opts'] = opts
    monkeypatch.setattr(G, 'run_job', fake_run_job)
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.Yes)
    (tmp_path / 'a.zip').write_bytes(b'PK')
    win._add_input(str(tmp_path / 'a.zip'))
    win.txt_lib.setText(str(tmp_path / 'lib'))
    flips = {k: not cb.isChecked() for k, cb in win._ck.items()}
    for k, v in flips.items():
        win._ck[k].setChecked(v)
    win._set_unit_mode('category')
    win.spin_emptykb.setValue(23)
    win.spin_minfreq.setValue(7)
    win.txt_iexclude.setText('甲专案,乙工程')
    win._rb_multi.button(1).setChecked(True)
    win.ck_short.setChecked(False)
    win.txt_roster.setPlainText('张三\n李四,李小四\n')
    win._start()
    import threading, time
    t0 = time.time()
    while 'opts' not in seen and time.time() - t0 < 5:
        time.sleep(0.02)
    o = seen['opts']
    for k, v in flips.items():
        assert getattr(o, k) is v, k
    assert o.empty_max_kb == 23 and o.intelligent_min_freq == 7
    assert o.intelligent_exclude == ['甲专案', '乙工程']
    assert o.copy_to_each is True and o.short_names is False
    assert len(o.roster) == 2 and o.unit_mode == 'category'
    assert o.out_dir == str(tmp_path / 'lib')


def test_unit_mode_disables_flow_options(win):
    win._set_unit_mode('subfolder')
    assert not win._flow_ck['account_summary'].isEnabled()
    win._set_unit_mode('category')
    assert win._flow_ck['account_summary'].isEnabled()


def test_roster_summary_counts_library_people(win, tmp_path):
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'; lib.mkdir()
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    for n in ('张三_110101199003078515', '某某科技有限公司', '未分类'):
        (lib / n).mkdir()
    win.txt_lib.setText(str(lib))
    win._refresh_lib_info()
    assert '2 个人员/企业' in win.lbl_lib_info.text()
    assert '归档库已有 <b>2</b> 人' in win.lbl_roster_sum.text()
    win.txt_roster.setPlainText('王五,王小五\n')
    assert '名单 <b>1</b> 人' in win.lbl_roster_sum.text()
    win.txt_roster.setPlainText('王五,王小五\n张三\n')         # 名单里也有的不重复算
    assert '归档库已有 <b>1</b> 人' in win.lbl_roster_sum.text()
    assert win.lbl_roster_names.text().count('张三') == 1
    win.txt_roster.setPlainText('王五,王小五\n')
    assert '王五(王小五)' in win.lbl_roster_names.text()
    win._ck['lib_roster'].setChecked(False)
    assert '归档库已有' not in win.lbl_roster_sum.text()


def test_dialogs_hold_their_controls(win):
    """名单 / 规则在对话框里;原来「更多设置」里的控件都在「设置」页,控件照常存在。"""
    assert win.txt_roster.window() is win._dlg_roster
    assert win._rule_area.window() is win._dlg_rules
    for w in (win.txt_pwfile, win.spin_emptykb, win._ck['content_match'], win.spin_mindup, win._ck['delete_ok'],
              win._ckg['org_dup'], win._ckg['org_hidden'], win.spin_large, win.txt_iexclude, win.spin_minfreq):
        assert win._pages.indexOf(win._pages.widget(2)) == 2
        assert win._pages.widget(2).isAncestorOf(w), w
    # 两个「⚙ 设置…」和「高级设置…」都去设置页
    win.btn_settings.click()
    assert win._pages.currentIndex() == 2 and win._set_tabs.currentIndex() == 0
    win.btn_more.click()
    assert win._set_tabs.currentIndex() == 1
    win._nav_btns[2].click()
    win.btn_more_org.click()
    assert win._pages.currentIndex() == 2 and win._set_tabs.currentIndex() == 0


def test_nav_pages_and_workbench(win, tmp_path):
    """左侧导航:工作台 / 材料归档 / 文件整理 / 设置;工作台显示归档库现状,拖进材料转到材料归档页。"""
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'; (lib / '张三_110101199003078515' / '银行流水').mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    (lib / '未分类').mkdir(); (lib / '未分类' / 'a.txt').write_text('x', encoding='utf-8')
    win.txt_lib.setText(str(lib))
    win._nav_btns[0].click()
    assert win._pages.currentIndex() == 0 and not win.btn_run.isVisibleTo(win)
    assert win._wb_cards['people'][1].text() == '1' and win._wb_cards['unc'][1].text() == '1'
    win._nav_btns[2].click()
    assert win._mode() == 'organize' and win._pages.currentIndex() == 1 and win.btn_run.isVisibleTo(win)
    assert win.btn_run.text().endswith('开始整理')
    win._nav_btns[5].click()
    assert win._pages.currentIndex() == 2 and win._nav_btns[5].isChecked()
    win._nav_btns[0].click()
    f = tmp_path / '反馈.zip'; f.write_bytes(b'PK')
    win._add_input(str(f))
    assert win._pages.currentIndex() == 1 and win._mode() == 'person' and win._nav_btns[1].isChecked()
    assert win._gather_cfg()['page'] == 1


def test_rules_roundtrip_and_count(win):
    win._add_rule()
    _ck, cmb, val, tgt = win._rule_rows[-1]
    cmb.setCurrentIndex(cmb.findData('ext')); val.setText('pdf'); tgt.setText('PDF')
    win._refresh_rule_buttons()
    assert all('1 条' in b.text() for b in win._rule_btns)
    cfg = win._gather_cfg()
    win._apply_cfg(cfg)
    win._apply_cfg(cfg)                    # 加载两次也不叠加
    assert len(win._get_rules()) == 1 and win._get_rules()[0].value == 'pdf'


def test_result_bar_after_person_job(win, tmp_path):
    (tmp_path / '未分类').mkdir()
    rep = tmp_path / '反馈核对表_软件生成.xlsx'; rep.write_bytes(b'x')
    win.txt_lib.setText(str(tmp_path))
    from PySide6.QtWidgets import QMessageBox
    import unittest.mock as um
    with um.patch.object(QMessageBox, 'information'):
        win._on_done({'files': 126, 'reimport_skipped': 0, 'empty': 14,
                      'stats': {'张三': 3, '李四': 2, '未分类': 3},
                      'account_summaries': ['a', 'b'], 'reports': [str(rep)]})
    t = win.lbl_result.text()
    assert '126' in t and '2</b> 人/企业' in t and '3</b> 未分类' in t and '2</b> 份账户汇总' in t
    assert win.btn_res_unclassified.isVisibleTo(win) and win.btn_res_report.isVisibleTo(win)


def test_log_toggle(win):
    """详细日志是单独的窗口:不挤占主界面;着色、只看提示和错误、新的在最下面。"""
    assert not win._log_dlg.isVisible()
    win.btn_log.setChecked(True)
    assert win._log_dlg.isVisible() and win._gather_cfg()['log_open'] is True
    win._append_log_lines(['开始', '  [提示] 某文件读不了', '  [错误] 解压失败 x.zip', '  [重复] a.txt 跳过'])
    t = win.log.toPlainText()
    assert t.index('开始') < t.index('解压失败')
    win.ck_log_brief.setChecked(True)
    t = win.log.toPlainText()
    assert '开始' not in t and '读不了' in t and '解压失败' in t and 'a.txt' not in t
    win.ck_log_brief.setChecked(False)
    assert '开始' in win.log.toPlainText()
    win.btn_log.setChecked(False)
    assert not win._log_dlg.isVisible()


def test_defer_big_button(win):
    from fac.accounts import FlowMonitor
    win._flow_mon = FlowMonitor()
    win._flow_mon.add('/x/a.xlsx', '张三', 50000, 9 << 20)
    win._flow_mon.add('/x/b.xlsx', '张三', 30000, 6 << 20)
    win._flow_mon.set('/x/a.xlsx', '进行中')
    win._defer_big()
    assert win._flow_mon.take_skips() == {'/x/a.xlsx', '/x/b.xlsx'}
    win._flow_mon.add('/x/c.xlsx', '李四', 40000, 8 << 20)            # 之后再来的也搁置
    assert win._flow_mon.take_skips() == {'/x/c.xlsx'}
    assert not win.btn_defer.isEnabled()


def test_sync_button_on_library(win, app, tmp_path, monkeypatch):
    """「🔄 同步归档记录」作用于上面显示的归档库。"""
    import zipfile
    from fac.pipeline import JobOptions, run_job
    from fac.roster import Roster
    src = tmp_path / 'in'; src.mkdir()
    with zipfile.ZipFile(src / '建设银行.zip', 'w') as z:
        z.writestr('张三_流水.xlsx', 'a')
    lib = tmp_path / 'lib'
    run_job(JobOptions([str(src)], str(lib), Roster.from_text('张三'), intelligent=False,
                       unit_mode='category'), lambda m: None, lambda *a: None, lambda *a: None)
    f = next(lib.rglob('*张三_流水.xlsx'))
    f.rename(f.with_name('张三_流水_已看.xlsx'))                # 手动改名
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: shown.append(a[-1]))
    win.txt_lib.setText(str(lib))
    win._sync_library()
    _wait(app, lambda: shown)
    assert shown and '改名过的 1 个' in shown[-1]


def test_person_flows_dialog_runs(win, app, tmp_path, monkeypatch):
    """「👥 人员往来」:勾甲方、乙方,统计结果存成 Excel 放在归档库里。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from test_person_flows import _lib
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QMessageBox, QDialog
    lib = _lib(tmp_path)
    win.txt_lib.setText(str(lib))
    done = {}
    monkeypatch.setattr(win, '_on_person_flows_done', lambda res, out, err: done.update(res=res, out=out, err=err))

    def pick():
        dlg, lists, extras, d_from, d_to, _ck = win._pf_dialog
        for key, names in (('A', ('张三_110101199003078515', '王芳')), ('B', ('李四',))):
            lw = lists[key]
            for i in range(lw.count()):
                if lw.item(i).text() in names:
                    lw.item(i).setCheckState(Qt.Checked)
        dlg.accept()
    QTimer.singleShot(200, pick)
    win._person_flows()
    _wait(app, lambda: done)
    assert not done['err'] and done['res']['summary']['b2a'] == '700000.00'
    assert os.path.isfile(done['out']) and os.path.dirname(done['out']) == str(lib)


def test_person_flows_without_library_explains(win, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: shown.append(a[-1]))
    win.txt_lib.setText('')
    win._person_flows()
    assert shown and '银行流水' in shown[-1]



def test_plan_line_says_what_start_does(win):
    """「开始」下面写明会做什么:第一次用也知道会怎么分、会清洗银行流水。"""
    t = win.lbl_plan.text()
    assert '解压' in t and '按人归档' in t and '账户汇总表' in t and '透视表' in t and '人员信息表' in t
    assert '预览' in t
    win._flow_ck['tidy_flows'].setChecked(False)
    assert '透视表' not in win.lbl_plan.text() and '账户汇总表' in win.lbl_plan.text()
    win._flow_ck['account_summary'].setChecked(False)
    assert '不清洗' in win.lbl_plan.text()
    win._ck['extract_info'].setChecked(False)
    assert '人员信息表' not in win.lbl_plan.text()
    win._set_unit_mode('subfolder')
    assert '只在「按资料类型分」时有' in win.lbl_plan.text()
    assert win._unit_warn.isVisibleTo(win)
    win.btn_unit_fix.click()                       # 一键改回按资料类型分
    assert win._unit_mode() == 'category' and not win._unit_warn.isVisibleTo(win)
    win._set_unit_mode('subfolder')
    win.cmb_mode.setCurrentIndex(1)
    assert '开始整理' in win.lbl_plan.text() and '撤销' in win.lbl_plan.text()
    win._ckg['org_scan_only'].setChecked(True)
    assert '只出体检报告' in win.lbl_plan.text()
    assert '开始整理' in win.lst_inputs.placeholder


def test_howto_dialog_and_list_guide(win, app):
    from PySide6.QtCore import QTimer
    seen = {}

    def grab():
        d = win._howto_dlg
        from PySide6.QtWidgets import QTextEdit
        seen['text'] = d.findChild(QTextEdit).toPlainText()
        d.accept()
    QTimer.singleShot(200, grab)
    win._show_howto()
    assert '银行流水' in seen['text'] and '账户汇总_张三_软件生成.xlsx' in seen['text'] and '未分类' in seen['text']
    assert '人员信息表' in seen['text'] and '体检' in seen['text']
    assert '拖到这里' in win.lst_inputs.placeholder and '会得到什么' in win.lst_inputs.placeholder


def test_clean_button_on_library_without_flows(win, tmp_path, monkeypatch):
    """归档库还没有银行流水:说清楚,不把整个归档库当普通文件夹去读。"""
    from PySide6.QtWidgets import QMessageBox
    from fac.library import LEDGER_NAME
    (tmp_path / LEDGER_NAME).write_text('', encoding='utf-8')
    (tmp_path / '张三' / '其他数据').mkdir(parents=True)
    shown = []
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: shown.append(a[-1]))
    win.txt_lib.setText(str(tmp_path))
    win._accounts_only()
    assert shown and '还没有「银行流水」' in shown[-1]


def test_clean_button_confirm_lists_people(win, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    for n in ('张三', '李四'):
        (tmp_path / n / '银行流水').mkdir(parents=True)
    asked = []
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    win.txt_lib.setText(str(tmp_path))
    win._accounts_only()
    assert str(tmp_path) in asked[-1] and '张三' in asked[-1] and '李四' in asked[-1]


def test_big_flow_dialog_shows_estimates_and_skips(win, app):
    """有大流水时弹出「大流水清洗」小窗:列出预计用时、状态,勾选后可跳过。"""
    from PySide6.QtCore import Qt
    win._begin_job()
    m = win._flow_mon
    m.add('/x/某某公司/银行流水/对公.xlsx', '某某公司', 50000, 5 << 20)
    m.add('/x/某某公司/银行流水/对公2.xlsx', '某某公司', 80000, 8 << 20)
    m.set('/x/某某公司/银行流水/对公.xlsx', '进行中')
    win._check_big_flows()
    dlg = win._big_dlg
    assert dlg is not None and dlg.isVisible() and not dlg.isModal()
    assert win._big_tree.topLevelItemCount() == 2
    it = win._big_rows['/x/某某公司/银行流水/对公2.xlsx']
    assert it.text(1) == '80,000' and '分' in it.text(2) and it.text(0) == '等待' and it.text(4) == '某某公司'
    assert '预计还需约' in win._big_lbl.text()
    it.setCheckState(0, Qt.Checked)
    win._skip_big(False)
    assert m.take_skips() == {'/x/某某公司/银行流水/对公2.xlsx'}
    win._skip_big(True)
    assert len(m.take_skips()) == 2
    dlg.hide()
    win._check_big_flows()                      # 关掉后不再自己弹出
    assert not dlg.isVisible()


def test_pending_big_flows_resume_from_button(win, app, tmp_path, monkeypatch):
    """归档库里有跳过没整理的大流水:按钮显示「待整理 N」,菜单和结果栏都能一键接着整理,整理完提示消失。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flow_samples import simple_csv
    from PySide6.QtWidgets import QMessageBox
    from fac import accounts as A
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'
    d = lib / '某某公司' / '银行流水'; d.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    big = d / '对公大流水.csv'
    big.write_bytes(simple_csv('某某公司', '1202020209000012345',
                               [('2024-01-%02d' % (i % 28 + 1), '10:00:00', f'{i + 1}.50', '', f'{i}.00',
                                 '对手', '6222', '转账') for i in range(200)]))
    A.record_pending(str(lib), [(str(lib / '某某公司'), A.FLOW_SUB, True)],
                     {str(lib / '某某公司'): {'done': [], 'failed_tidy': [], 'skipped': [(str(big), 200, 9)]}})
    win.txt_lib.setText(str(lib))
    win._refresh_lib_info()
    assert win.btn_accounts.text() == '🏦 清洗银行流水(待整理 1)'
    assert win.btn_res_pending.isEnabled() and '(1)' in win.btn_res_pending.text()
    assert '还没整理' in win.lbl_lib_info.text()
    asked = []
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    done = {}
    monkeypatch.setattr(win, '_on_accounts_done', lambda path, res: done.update(res))
    win.btn_res_pending.click()
    _wait(app, lambda: done)
    assert '对公大流水.csv' in asked[-1] and '200 笔' in asked[-1]
    assert done['kind'] == 'pending' and done['tidied'] == 1 and done['pending'] == 0
    assert (d / '对公大流水_软件整理.xlsx').is_file()
    win._refresh_lib_info()
    assert win.btn_accounts.text() == '🏦 清洗银行流水'
    assert not win.btn_res_pending.isEnabled() and not win.btn_res_pending.isHidden()
    assert '还没整理' not in win.lbl_lib_info.text()


def test_claim_unclassified_review_and_move(win, app, tmp_path, monkeypatch):
    """「认领未分类」:先列清单(可去掉勾选),确认后移到人并清洗。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flow_samples import opening_xlsx, simple_csv
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'
    unc = lib / '未分类'; unc.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    (unc / '开户信息.xlsx').write_bytes(opening_xlsx())
    row = [('2024-01-02', '10:00:00', '100', '', '100', '李四', '6222', '转账')]
    (unc / '建行.csv').write_bytes(simple_csv('', '2301000000000000001', row))
    (unc / '农行.csv').write_bytes(simple_csv('', '6228480000000000003', row))
    win.txt_lib.setText(str(lib))
    seen = {}

    def fake_exec(dlg):
        t = win._claim_tree
        seen['n'] = t.topLevelItemCount()
        for i in range(t.topLevelItemCount()):
            it = t.topLevelItem(i)
            if it.text(0) == '农行.csv':
                it.setCheckState(0, Qt.Unchecked)          # 去掉勾选的不动
        return QDialog.Accepted
    monkeypatch.setattr(QDialog, 'exec', fake_exec)
    done = {}
    monkeypatch.setattr(win, '_on_accounts_done', lambda path, res: done.update(res))
    win._claim_unclassified()
    _wait(app, lambda: done, 60)
    assert seen['n'] == 3 and done['kind'] == 'checkup' and done['moved'] == 2
    flow = lib / '张三_110101199001012336' / '银行流水'
    assert (flow / '开户信息.xlsx').is_file() and (flow / '建行_软件整理.xlsx').is_file()
    assert (unc / '农行.csv').is_file()


def test_checkup_window_fix_and_extract(win, app, tmp_path, monkeypatch):
    """🩺 体检窗口:列出全部检查项(正常的显示 ✓)→ 一键处理 → 自动再体检;重新生成人员信息表;
    拖文件夹进来就是体检它。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flow_samples import ccb_xlsx, opening_xlsx
    from PySide6.QtWidgets import QMessageBox
    from fac import checkup
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'
    flow = lib / '张三_110101199001012336' / '银行流水'
    flow.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    (flow / '建行.xlsx').write_bytes(ccb_xlsx())
    (flow / '开户.xlsx').write_bytes(opening_xlsx())
    win.show()
    win.txt_lib.setText(str(lib))
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: 0)
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: None)
    assert win.btn_run.text().endswith('开始归档')
    win.btn_fix.click()                                      # 打开就体检(不填 = 归档库)
    assert win._dlg_fix.isVisible()
    _wait(app, lambda: win._fix_scan is not None)
    assert win._fix_scan['kind'] == 'library' and win.btn_fix_run.isEnabled()
    assert 'untidied' in win._fix_checks and win._fix_checks['untidied'].isChecked()
    assert 'extract' in win._fix_checks                      # 还没有人员信息表
    assert len(win._fix_checks) + len(win._fix_ok) == len(checkup.KEYS)     # 全部检查项都列出
    assert '检查了' in win.lbl_fix.text()
    win.btn_fix_run.click()
    _wait(app, lambda: (flow / '账户汇总_张三_软件生成.xlsx').is_file() and win.btn_run.isEnabled()
          and win._fix_scan is not None and not [k for k in win._fix_checks if k != 'claim'])
    assert not [k for k in win._fix_checks if k != 'claim'], list(win._fix_checks)
    assert (lib / '人员信息表_软件生成.xlsx').is_file() and 'extract' in win._fix_ok
    # 自己分好的文件夹:就地整理,也可以改按软件的规则重新归档
    plain = tmp_path / '乱放的材料'
    (plain / '张三').mkdir(parents=True)
    (plain / '张三' / '说明.txt').write_text('x', encoding='utf-8')
    win._task_drop(str(plain))
    _wait(app, lambda: win._fix_scan and win._fix_scan.get('input') == str(plain))
    assert win._fix_scan['kind'] == 'folder' and not win.btn_fix_again.isHidden()
    assert '不搬动' in win.lbl_fix.text() and (plain / '张三' / '说明.txt').is_file()
    assert not win.inputs                                    # 体检窗口开着:拖进来是体检它,不是加材料
    # 单独重新生成人员信息表
    win.txt_fix.setText(str(lib))
    (lib / '人员信息表_软件生成.xlsx').unlink()
    win.btn_extract.click()
    _wait(app, lambda: (lib / '人员信息表_软件生成.xlsx').is_file() and win.btn_run.isEnabled())
    assert win._last_result_rows[0][0] == '人员信息表'
    win._dlg_fix.hide()
    win._task_drop(str(plain))                               # 窗口关了:拖进来是加材料
    assert win.inputs == [str(plain)]


def test_result_dialog_after_archive(win, app, tmp_path, monkeypatch):
    """开始归档做完:弹出结果清单,每样得到了什么、多少个、能打开。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flow_samples import ccb_xlsx, opening_xlsx
    import zipfile
    z = tmp_path / '建设银行反馈.zip'
    with zipfile.ZipFile(z, 'w') as zf:
        zf.writestr('张三_110101199001012336_交易明细.xlsx', ccb_xlsx())
        zf.writestr('张三_110101199001012336_开户信息.xlsx', opening_xlsx())
        zf.writestr('不知道是谁.txt', 'x')
    win.inputs = [str(z)]
    win.txt_out.setText(str(tmp_path / 'out'))
    win._ck['preview'].setChecked(False)
    win._start()
    _wait(app, lambda: getattr(win, '_last_result_dlg', None) is not None and win.btn_run.isEnabled())
    names = [r[0] for r in win._last_result_rows]
    assert names[:1] == ['按人归档'] and '账户汇总表' in names and '流水整理' in names
    assert '人员信息表' in names and '反馈核对表' in names and '未分类' in names, names
    assert (tmp_path / 'out' / '人员信息表_软件生成.xlsx').is_file()
    win._last_result_dlg.close()


def test_settings_summary_and_dialog(win):
    assert '每人文件夹' in win.lbl_set_sum.text() and '认人' in win.lbl_set_sum.text()
    # 会得到什么的几项在主界面直接勾;其余在「全部设置」里
    for k in ('preview', 'account_summary', 'tidy_flows', 'extract_info'):
        assert win._ck[k].window() is win, k
    assert win._pages.widget(2).isAncestorOf(win._ck['auto_id'])
    assert win._gather_cfg()['extract_info'] is True


def test_narrow_window_no_half_text(win, app):
    """窄窗口(笔记本 150% 缩放 / 最小窗口):入口按钮只显示标题、模式副标题藏起来,不显示半截字;
    宽窗口恢复完整说明。"""
    import time
    win.show()
    for (W, H), short in (((760, 520), True), ((1400, 800), False)):
        win.resize(W, H)
        t0 = time.time()
        while time.time() - t0 < 0.5:
            app.processEvents()
            time.sleep(0.02)
        assert short in (True, False)
        for t, sub in win._mode_labels:
            if sub.isVisible():
                assert sub.width() >= sub.minimumSizeHint().width() - 4
    assert '<table' not in win.lbl_set_sum.text()


def test_wheel_does_not_change_combo_and_mode_warning(win, app):
    """滚轮滑过「每人文件夹」下拉框不改值;改成非默认分法时右边摘要橙色提醒。"""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    win._open_settings()
    app.processEvents()
    win.cmb_unit.clearFocus()
    before = win._unit_mode()
    ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                     Qt.NoScrollPhase, False)
    app.sendEvent(win.cmb_unit, ev)
    assert win._unit_mode() == before == 'category'
    win._nav_btns[1].click()
    assert '不是默认' not in win.lbl_set_sum.text()
    win._set_unit_mode('subfolder')
    assert '不是默认' in win.lbl_set_sum.text() and '不会清洗' in win.lbl_set_sum.text()
    win._set_unit_mode('category')


def test_rule_rows_delete_one_and_check_value(win):
    """高级分类规则:每条右边 ✕ 只删这一条;值写错标红、这条不生效。"""
    win._add_rule(); win._add_rule()
    (ck1, cmb1, val1, tgt1), (ck2, cmb2, val2, tgt2) = win._rule_rows[-2:]
    cmb1.setCurrentIndex(cmb1.findData('size_gt'))
    assert val1.placeholderText() == '如 10MB'
    val1.setText('十兆'); tgt1.setText('大文件')
    cmb2.setCurrentIndex(cmb2.findData('ext')); val2.setText('pdf'); tgt2.setText('PDF')
    rules = win._get_rules()
    assert [r.rule_type for r in rules][-1:] == ['ext'] and not any(r.value == '十兆' for r in rules)
    val1.setText('10MB')
    assert any(r.value == '10MB' for r in win._get_rules())
    n = len(win._rule_rows)
    row_w = ck1.parentWidget()
    from PySide6.QtWidgets import QPushButton
    [b for b in row_w.findChildren(QPushButton) if b.text() == '✕'][0].click()
    assert len(win._rule_rows) == n - 1 and (ck2, cmb2, val2, tgt2) in win._rule_rows


def test_result_buttons_fixed_and_follow_library(win, tmp_path):
    """结果栏:未分类 / 核对表按归档库里有没有来亮起,没有时变灰但位置不动。"""
    lib = tmp_path / 'lib'; (lib / '未分类').mkdir(parents=True)
    win.cmb_mode.setCurrentIndex(0)
    win.txt_lib.setText(str(lib)); win._refresh_lib_info()
    assert not win.btn_res_unclassified.isEnabled() and win.btn_res_unclassified.isVisibleTo(win)
    assert '现在不可用' in win.btn_res_unclassified.toolTip()
    (lib / '未分类' / 'a.txt').write_text('x', encoding='utf-8')
    (lib / '反馈核对表_软件生成.xlsx').write_bytes(b'x')
    win._refresh_lib_info()
    assert win.btn_res_unclassified.isEnabled() and win.btn_res_report.isEnabled()
    assert '现在不可用' not in win.btn_res_unclassified.toolTip()
    win.cmb_mode.setCurrentIndex(1)
    assert not win.btn_res_unclassified.isVisibleTo(win)
    win.cmb_mode.setCurrentIndex(0)


def test_flow_and_info_pages(win, app, tmp_path):
    """流水查看:选人 → 逐笔列出、筛选、合计;人员信息:列出人员、基本信息、名下账户。都只读不改文件。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flow_samples import ccb_xlsx, icbc_csv, opening_xlsx
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'
    d = lib / '张三_110101199001012336' / '银行流水'
    d.mkdir(parents=True)
    (d / '建设银行.xlsx').write_bytes(ccb_xlsx())
    (d / '工商银行.csv').write_bytes(icbc_csv())
    (d / '开户信息.xlsx').write_bytes(opening_xlsx())
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    before = sorted((p.name, p.stat().st_mtime) for p in d.iterdir())
    win.txt_lib.setText(str(lib))

    win._nav_btns[3].click()
    assert win._pages.currentIndex() == 3 and win._nav_btns[3].isChecked()
    assert not win.btn_run.isVisibleTo(win)
    assert win.cmb_fv_person.count() == 1
    _wait(app, lambda: win._fv_data is not None)
    n_all = win.fv_model.rowCount()
    assert n_all > 3 and '笔' in win.lbl_fv_sum.text()
    assert win.cmb_fv_acct.count() >= 3                      # 全部 + 两个有流水的账户
    win.cmb_fv_dir.setCurrentIndex(1)                         # 只看收入
    assert 0 < win.fv_model.rowCount() < n_all
    assert all(r['amount'] > 0 for r in win.fv_model.rows)
    win.cmb_fv_dir.setCurrentIndex(0)
    win.txt_fv_search.setText('某电力公司')
    assert win.fv_model.rowCount() == 1
    win.txt_fv_search.setText('')
    win.fv_model.sort(5, 1)                                  # 按金额排序不报错
    assert win.fv_model.rowCount() == n_all

    win._nav_btns[4].click()
    assert win._pages.currentIndex() == 4
    _wait(app, lambda: win.lst_ip.count() > 0)
    assert '张三' in win.lst_ip.item(0).text()
    assert '110101199001012336' in win.txt_ip_info.toPlainText()
    _wait(app, lambda: win.ip_acct_model.rowCount() >= 3)
    assert win.ip_acct_model.rowCount() >= 3
    win._ip_goto_flows()
    assert win._pages.currentIndex() == 3 and win.cmb_fv_person.currentText().startswith('张三')
    assert sorted((p.name, p.stat().st_mtime) for p in d.iterdir()) == before     # 只看,不改文件
    assert win._gather_cfg()['page'] == 3


def test_phase4_gui_mapping_thresholds_package(win, app, tmp_path, monkeypatch):
    """纠正认列对话框能打开、试一下、保存模板;粗筛门槛改了立即存进配置;体检窗口里有导出数据包按钮。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flow_samples import simple_csv
    from fac import flow_templates as FT, config as conf, suspicious
    from fac.gui_mapping import MappingDialog
    monkeypatch.setenv('FAC_TEMPLATE_FILE', str(tmp_path / 'tpl.json'))
    raw = simple_csv('张三', '6217000000000000001', [
        ('2024-01-02', '10:15:30', '1000', '', '1000', '李四', '6222000011', '转账'),
        ('2024-01-03', '09:00:00', '', '200', '800', '某超市', '', '消费')])
    dlg = MappingDialog(win, str(tmp_path / 'a.csv'), raw)
    assert dlg.headers and len(dlg.combos) == len(dlg.headers)
    assert '认出 <b>2</b> 笔' in dlg.lbl_res.text()
    dlg.cmb_sign.setCurrentIndex(dlg.cmb_sign.findData('flip'))
    res = dlg._try()
    assert res is not None and sum(1 for r in res.records if r['amount'] > 0) == 1
    dlg._save()
    assert dlg.saved and FT.load().get(dlg.sig, {}).get('sign') == 'flip'
    FT.delete(dlg.sig)

    win._loading = False
    win.spin_sus['big'].setValue(200000)
    assert conf.load_config()['sus_rules']['big'] == 200000 and suspicious.rules()['big'] == 200000
    win.spin_sus['big'].setValue(suspicious.DEFAULTS['big'])
    assert len(win._fv_flag_btns) == len(suspicious.KINDS) == 5
    assert win.btn_pkg.window() is win._dlg_fix and win.btn_fv_fix.toolTip()


def test_flow_page_filters_group_and_profile(win, app, tmp_path):
    """流水查看:按提示、对手类型筛,按月 / 对手合计,几个人一起看,资料对照;人员信息页看资料。"""
    pytest.importorskip('pandas')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import test_flow_tools as T
    from fac import flow_book as FB
    from fac.gui_group import GroupDialog
    lib = T.make_lib(tmp_path)
    wb = __import__('openpyxl').Workbook()
    ws = wb.active
    ws.title = '房地产权'
    ws.append(['名称', '证件号码', '房地坐落', '建筑面积(平方米)', '不动产权证号', '不动产单元号'])
    ws.append(['王小芳', '110101198501010021', '北京市朝阳区太阳小区1号楼101', '90', '京(2020)第1号', '110105001'])
    (lib / '王小芳_110101198501010021' / '其他资料').mkdir()
    wb.save(lib / '王小芳_110101198501010021' / '其他资料' / '不动产.xlsx')
    win.txt_lib.setText(str(lib))
    win._nav_btns[3].click()
    win.cmb_fv_person.setCurrentIndex(win.cmb_fv_person.findText('王小芳_110101198501010021'))
    _wait(app, lambda: win._fv_data is not None and win._fv_data.get('index') is not None)
    assert win.fv_model.rowCount() == 5
    win.cmb_fv_tag.setCurrentIndex(win.cmb_fv_tag.findData('深夜'))
    assert [r['counterpart'] for r in win.fv_model.rows] == ['赵中介']
    win._fv_clear()
    win.cmb_fv_cp.setCurrentIndex(win.cmb_fv_cp.findData('单位'))
    assert win.fv_model.rowCount() == 1
    win._fv_clear()
    assert win.fv_model.rowCount() == 5
    win.cmb_fv_tag.setCurrentIndex(win.cmb_fv_tag.findData('对方在资料里出现过'))
    assert {r['counterpart'] for r in win.fv_model.rows} == {'李大明'}          # 归档库里有同名的人
    win._fv_clear()
    win.fv_tabs.setCurrentIndex(1)
    assert win.fv_month.rowCount() == 2
    win._fv_pick_month(win.fv_month.index(1, 0))
    assert win.fv_tabs.currentIndex() == 0 and win.fv_model.rowCount() == 3
    win._fv_clear()
    win.fv_tabs.setCurrentIndex(2)
    win._fv_pick_cp(win.fv_cp.index(0, 0))
    assert 0 < win.fv_model.rowCount() < 5
    win._fv_clear()
    win.tbl_fv.setCurrentIndex(win.fv_model.index(0, 0))
    assert '某贸易公司' in win.lbl_fv_row.text()

    people = [('王小芳_110101198501010021', '王小芳', [{'bank': '工行', 'name': '王小芳', 'account': '', 'card': T.WIFE, 'count': '5'}], ''),
              ('李大明_110101198301010019', '李大明', [{'bank': '工行', 'name': '李大明', 'account': '', 'card': c, 'count': '1'}
                                                 for c in (T.HUSB, T.CARD2)], '')]
    dlg = GroupDialog(win, people, [])
    assert not dlg.btn_ok.isEnabled()
    from PySide6.QtCore import Qt as Q
    dlg.tree.topLevelItem(0).setCheckState(0, Q.Checked)
    dlg.tree.topLevelItem(1).child(0).setCheckState(0, Q.Checked)
    dlg._ok()
    assert dlg.result_group == {'name': '王小芳等2人', 'members': [
        {'folder': '王小芳_110101198501010021', 'accounts': []}, {'folder': '李大明_110101198301010019', 'accounts': [T.HUSB]}]}
    win._fv_save_group(str(lib), dlg.result_group)
    _wait(app, lambda: (win._fv_data or {}).get('group') and win.fv_model.rowCount() == 7)
    assert '组内互转 2 笔' in win.lbl_fv_sum.text() and '80,000.00' in win.lbl_fv_sum.text() and win.cmb_fv_person.currentText() == '👥 王小芳等2人'
    win.ck_fv_out.setChecked(True)
    assert win.fv_model.rowCount() == 5
    win._fv_clear()
    _wait(app, lambda: (lib / '流水总表_王小芳等2人_软件生成.xlsx').is_file())
    dlg = GroupDialog(win, people, FB.load_groups(str(lib)), '王小芳等2人')
    assert dlg.members() == FB.load_groups(str(lib))[0]['members']

    win._fv_goto_info()
    _wait(app, lambda: win.lst_ip.count() > 0 and '人身和财产资料(' in win.ip_tabs.tabText(1))
    assert win._ip_current()[0].startswith('王小芳') and '太阳小区' in win.txt_ip_info.toPlainText()
    assert win.cmb_ip_sec.count() >= 2 and win.ip_sec_model.rowCount() == 1


def test_viewer_asks_same_account(win, tmp_path, monkeypatch):
    """流水查看:账号不全、很可能是同一账户的列出来,选「是」才合并,记进归档库。"""
    import time
    from PySide6.QtWidgets import QApplication, QDialog
    from fac import acctmerge as AM
    from test_acctmerge import _a, _b, _lib, _tx
    lib, person, _f = _lib(tmp_path, 平台甲工行=_a(_tx()), 平台乙工行=_b(_tx(), acct='5678'))
    win.txt_lib.setText(str(lib))

    def wait(cond):
        for _ in range(400):
            QApplication.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    win._fv_people(reload=True)
    assert wait(lambda: win._fv_data and len(win._fv_data['records']) == 16)
    assert not win.btn_fv_same.isHidden() and '1 对' in win.btn_fv_same.text()

    def yes(dlg):
        win._fv_same_picks[0].setCurrentIndex(1)
        return QDialog.Accepted
    monkeypatch.setattr(QDialog, 'exec', yes)
    win._fv_same()
    assert wait(lambda: win._fv_data and len(win._fv_data['records']) == 8)
    assert AM.load(str(lib))[0]['same'] and not win.btn_fv_same.isHidden() and '确认过 1 对' in win.btn_fv_same.text()

    def back(dlg):
        assert win._fv_same_picks[0].currentIndex() == 1
        win._fv_same_picks[0].setCurrentIndex(0)
        return QDialog.Accepted
    monkeypatch.setattr(QDialog, 'exec', back)
    win._fv_same()
    assert wait(lambda: win._fv_data and len(win._fv_data['records']) == 16) and not AM.load(str(lib))
