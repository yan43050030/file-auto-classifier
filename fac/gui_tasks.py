# -*- coding: utf-8 -*-
"""按人归档的辅助窗口:🩺 整理已有文件夹(列出全部检查项,勾选后一键处理)、人员信息表、归档完成后的结果清单。

主界面只有一个入口:拖入材料 → 开始归档(解压 → 按人归档 → 银行流水清洗 → 人员信息表,一次做完)。
"""

import os
import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from .gui_style import BORDER, PRIMARY, TEXT_SEC



def _short(path):
    """长路径只显示最后两级(完整路径在提示里),免得撑宽界面。"""
    parts = os.path.normpath(path).split(os.sep)
    return path if len(parts) <= 3 else '…' + os.sep + os.path.join(*parts[-2:])


class TasksMixin:
    """MainWindow 的体检窗口、人员信息表、结果清单。"""

    # ---------- 兼容旧接口:以前的三个入口 ----------

    def _task(self):
        return 0

    def _set_task(self, i):
        """以前的三个入口。现在:1 = 打开体检窗口,2 = 重新生成人员信息表;0 = 主界面。"""
        if i == 1:
            self._open_fix()
        elif i == 2:
            self._ext_start()

    def _refresh_run_text(self):
        pass

    def _fit_texts(self):
        """窗口窄时,顶栏的模式说明放不下就省略成一行(鼠标悬停看全文),不显示半截字。"""
        lbl = getattr(self, 'lbl_mode_desc', None)
        if lbl is None:
            return
        if hasattr(self, '_fit_nav'):
            self._fit_nav()
        full = self._page_desc() if hasattr(self, '_page_desc') else self._mode_desc[
            1 if self._mode() == 'organize' else 0]
        fm = lbl.fontMetrics()
        lbl.setText(fm.elidedText(full, Qt.ElideRight, max(0, lbl.width())))
        lbl.setToolTip(full)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._fit_texts)

    def _task_drop(self, path):
        """拖进窗口:体检窗口开着时拖文件夹 = 体检它;其余照旧添加材料。"""
        path = os.path.normpath(path)
        dlg = getattr(self, '_dlg_fix', None)
        if dlg is not None and dlg.isVisible() and os.path.isdir(path) and self._mode() != 'organize':
            self.txt_fix.setText(path)
            self._fix_inspect()
            return
        self._add_input(path)

    # ---------- 体检窗口 ----------

    def _build_fix_dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle('🩺 整理已有文件夹')
        dlg.setModal(False)
        dlg.resize(720, 620)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(6)
        h = QLabel('任何文件夹都能整理,可以经常用:归档库(旧版整理的也行),或你自己分好的文件夹。'
                   '自己分好的<b>不搬动、不改名</b>,只清洗流水、生成各种表和案件数据包;没变的会跳过,只做新增和有变化的。'
                   '<b>体检只读,不改动任何文件</b>;勾好点「一键处理勾选的」,做完可以退回。')
        h.setWordWrap(True)
        h.setTextFormat(Qt.RichText)
        h.setStyleSheet(f'color:{TEXT_SEC};')
        lay.addWidget(h)
        r = QHBoxLayout()
        r.setSpacing(6)
        lbl = QLabel('文件夹')
        lbl.setStyleSheet(f'background:{PRIMARY};color:white;border-radius:4px;padding:4px 10px;font-weight:600;')
        r.addWidget(lbl)
        self.txt_fix = QLineEdit()
        self.txt_fix.setPlaceholderText('不填 = 归档库')
        self.txt_fix.setToolTip('要体检的文件夹:本软件分好的归档库(或其中某个人的文件夹),'
                                '或你手工整理 / 自己解压的材料文件夹。也可以直接把文件夹拖进窗口。')
        self.txt_fix.textEdited.connect(lambda _t: self._fix_reset())
        r.addWidget(self.txt_fix, 1)
        b = QPushButton('选择…')
        b.setToolTip('选一个文件夹来体检')
        b.clicked.connect(self._fix_choose)
        r.addWidget(b)
        self.btn_fix_scan = QPushButton('🔍 体检')
        self.btn_fix_scan.setToolTip('看看这个文件夹是什么、还有哪些事没做完(只读,不改动任何文件)')
        self.btn_fix_scan.clicked.connect(lambda: self._fix_inspect())
        r.addWidget(self.btn_fix_scan)
        lay.addLayout(r)
        self.lbl_fix = QLabel('')
        self.lbl_fix.setWordWrap(True)
        self.lbl_fix.setTextFormat(Qt.RichText)
        lay.addWidget(self.lbl_fix)
        box = QWidget()
        self._fix_lay = QVBoxLayout(box)
        self._fix_lay.setContentsMargins(6, 4, 6, 4)
        self._fix_lay.setSpacing(2)
        self._fix_lay.addStretch()
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setFrameShape(QFrame.StyledPanel)
        sa.setStyleSheet(f'QScrollArea{{border:1px solid {BORDER};border-radius:6px;background:white;}}')
        sa.setWidget(box)
        sa.setMinimumHeight(140)
        lay.addWidget(sa, 1)
        self._fix_checks = {}
        self._fix_scan = None

        # 单项操作(同步归档记录、清洗银行流水在主界面「其他工具」里)
        t = QLabel('单项操作(不体检,直接做):')
        t.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        lay.addWidget(t)
        ops = QHBoxLayout()
        ops.setSpacing(6)
        self._fix_ops = ops
        self.btn_extract = QPushButton('🧾 单独重做人员信息表')
        self.btn_extract.setToolTip('按归档库现在的文件重新摘录:姓名、证件号、手机号、住址、工作单位,'
                                    '单位的信用代码、法定代表人、联系人……生成《人员信息表》')
        self.btn_extract.clicked.connect(self._ext_start)
        ops.addWidget(self.btn_extract)
        self.btn_pkg = QPushButton('📦 导出案件数据包')
        self.btn_pkg.setToolTip('把归档库里认好的人员、账户、交易(已去重)、可疑交易、文件情况存成 CSV + JSON,'
                                '放在归档库的「案件数据包」文件夹里(整体重写),Case Intel 选中归档库就能导入;不改归档的材料')
        self.btn_pkg.clicked.connect(self._pkg_start)
        ops.addWidget(self.btn_pkg)
        ops.addStretch()
        lay.addLayout(ops)
        br = QHBoxLayout()
        self.btn_fix_run = QPushButton('▶  一键处理勾选的')
        self.btn_fix_run.setObjectName('btnRun')
        self.btn_fix_run.setMinimumHeight(40)
        self.btn_fix_run.setToolTip('按勾选的处理;做完自动再体检一次')
        self.btn_fix_run.clicked.connect(self._fix_start)
        br.addWidget(self.btn_fix_run)
        self.btn_fix_again = QPushButton('按软件的规则重新归档…')
        self.btn_fix_again.setToolTip('不想保留自己的分法时用:把这个文件夹当材料,按人分到归档库里(原件先备份)')
        self.btn_fix_again.clicked.connect(lambda: self._fix_as_material(self._fix_scan['root']) if self._fix_scan else None)
        self.btn_fix_again.setVisible(False)
        br.addWidget(self.btn_fix_again)
        self.btn_fix_undo = QPushButton('↩ 退回上次整理')
        self.btn_fix_undo.setToolTip('把最近一次整理退回去')
        self.btn_fix_undo.clicked.connect(self._fix_undo)
        self.btn_fix_undo.setVisible(False)
        br.addWidget(self.btn_fix_undo)
        br.addStretch()
        b = QPushButton('关闭')
        b.setToolTip('关掉体检窗口(正在处理的照常继续)')
        b.clicked.connect(dlg.hide)
        br.addWidget(b)
        lay.addLayout(br)
        self._dlg_fix = dlg
        self._fix_reset()
        return dlg

    def _open_fix(self, path=''):
        if path:
            self.txt_fix.setText(path)
        self._fix_default()
        self._dlg_fix.show()
        self._dlg_fix.raise_()
        self._fix_inspect(quiet=True)

    def _fix_dir(self):
        t = self.txt_fix.text().strip() or self.txt_lib.text().strip()
        return os.path.normpath(t) if t else ''

    def _fix_default(self):
        lib = self.txt_lib.text().strip()
        self.txt_fix.setPlaceholderText(f'不填 = 归档库:{lib}' if lib else '选一个文件夹,或拖进窗口')

    def _fix_choose(self):
        d = QFileDialog.getExistingDirectory(self, '选择要体检的文件夹', self._fix_dir())
        if d:
            self.txt_fix.setText(os.path.normpath(d))
            self._fix_inspect()

    def _fix_reset(self):
        self._fix_scan = None
        self._fix_fill(None)
        self.lbl_fix.setText('选好文件夹(或拖进窗口)后点「🔍 体检」。')
        self.btn_fix_run.setText('▶  一键处理勾选的')
        self.btn_fix_run.setEnabled(False)

    def _fix_inspect(self, quiet=False):
        from . import checkup
        d = self._fix_dir()
        if not d:
            if not quiet:
                QMessageBox.information(self._dlg_fix, '体检', '先选一个文件夹(或把文件夹拖进窗口)。')
            return
        self.lbl_fix.setText(f'正在体检「{_short(d)}」……')
        self.btn_fix_scan.setEnabled(False)
        self.btn_fix_run.setEnabled(False)
        pw = self.txt_pwfile.text().strip()

        def work():
            try:
                scan = checkup.inspect(d, pw_path=pw)
            except Exception as e:
                scan = {'kind': 'error', 'root': d, 'items': [], 'error': str(e), 'people': 0, 'files': {}}
            scan['input'] = d
            self._ui_call(lambda: self._fix_show(scan))

        threading.Thread(target=work, daemon=True).start()

    def _fix_show(self, scan):
        self.btn_fix_scan.setEnabled(True)
        self._fix_scan = scan
        kind = scan['kind']
        d = scan['root']
        self.btn_fix_run.setText('▶  一键处理勾选的')
        self.btn_fix_run.setEnabled(False)
        if kind == 'missing':
            self.lbl_fix.setText(f'<span style="color:#B91C1C;">文件夹不存在:{d}</span>')
        elif kind == 'error':
            self.lbl_fix.setText(f'<span style="color:#B91C1C;">体检失败:{scan.get("error")}</span>')
        else:
            who = f'只看 {os.path.basename(scan.get("input", ""))}' \
                if scan.get('only_person') else f'{scan["people"]} 个人员 / 企业'
            todo = [it for it in scan['items'] if it['n'] and not it.get('info') and not it.get('quiet')]
            self.lbl_fix.setToolTip(scan['root'])
            self.lbl_fix.setText(
                (f'<b>按你自己的分法就地整理</b>「{_short(scan["root"])}」({self._fix_groups(scan)};不搬动、不改名,原件留底),检查了 '
                 if kind == 'folder' else f'<b>本软件的归档库</b>「{_short(scan["root"])}」({who}),检查了 ')
                + f'{len(scan["items"])} 项:'
                + ('<span style="color:#15803D;"><b>都正常,没有要补做的。</b></span>' if not todo else
                   f'<b style="color:#B45309;">{len(todo)} 项要处理</b>,勾好点「一键处理勾选的」。'))
            self.btn_fix_run.setEnabled(any(it['n'] and not it.get('info') for it in scan['items']))
        self.btn_fix_again.setVisible(kind == 'folder' and not scan.get('only_person'))
        from . import tidyup
        b = tidyup.last(d) if kind in ('folder', 'library') else None
        self.btn_fix_undo.setVisible(bool(b))
        if b:
            self.btn_fix_undo.setToolTip(f'退回 {b["time"]} 的整理:搬回 {b["moves"]} 处,恢复 {b["saves"]} 份,拿掉当时新增的 {b["news"]} 份。'
                                         '之后你又改过的,现在的样子也会留一份')
        self._fix_fill(scan)

    @staticmethod
    def _fix_groups(scan):
        names = [os.path.basename(p) for p in scan.get('persons') or []]
        return f'分成 {len(names)} 组:' + '、'.join(names[:5]) + (' 等' if len(names) > 5 else '') if len(names) > 1 else '整个文件夹算一个人'

    def _fix_undo(self):
        from . import tidyup
        scan = self._fix_scan
        b = tidyup.last(scan['root']) if scan else None
        if not b:
            return
        if not self.btn_run.isEnabled():
            QMessageBox.information(self._dlg_fix, '退回上次整理', '还有任务在处理,等它做完再点。')
            return
        if QMessageBox.question(self._dlg_fix, '退回上次整理',
                                f'退回 {b["time"]} 的整理:搬回、改回名 {b["moves"]} 处,恢复改写前的文件 {b["saves"]} 份,'
                                f'拿掉当时新增的 {b["news"]} 份。\n\n整理之后你又改过的文件,现在的样子会收进备份文件夹的「退回前」,不会丢。继续?',
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        root = scan['root']
        self._begin_job()

        def work():
            res = {'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [], 'cancelled': True}
            try:
                n = tidyup.undo(root, log=self._log)
                txt = f'已退回 {b["time"]} 的整理' + (f',有 {n["failed"]} 处没退回,见日志' if n and n['failed'] else '') + '。'
            except Exception as e:  # noqa: BLE001
                self._log(f'退回失败: {e}')
                txt = f'退回没做成:{e}'

            def done():
                self._fix_after = True
                self._on_accounts_done(root, res)
                self.lbl_result.setText(self._stamp() + txt)
            self._ui_call(done)

        threading.Thread(target=work, daemon=True).start()

    def _fix_fill(self, scan):
        lay = self._fix_lay
        while lay.count() > 1:
            w = lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._fix_checks = {}
        self._fix_ok = []
        if not scan or scan['kind'] not in ('library', 'folder'):
            return
        # 要处理的排前面,正常的在后面
        for it in sorted(scan['items'], key=lambda it: not it['n']):
            row = QWidget()
            rl = QVBoxLayout(row)
            rl.setContentsMargins(0, 2, 0, 4)
            rl.setSpacing(0)
            if it.get('info'):
                t = QLabel(f'⚠ <b>{it["title"]}</b>')
                t.setTextFormat(Qt.RichText)
                t.setStyleSheet('color:#B45309;')
                rl.addWidget(t)
            elif not it['n']:
                t = QLabel(f'<span style="color:#15803D;">✓ 正常</span>&nbsp; {it["detail"]}')
                t.setTextFormat(Qt.RichText)
                t.setWordWrap(True)
                t.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                t.setMinimumWidth(0)
                rl.addWidget(t)
                self._fix_ok.append(it['key'])
                lay.insertWidget(lay.count() - 1, row)
                continue
            else:
                cb = QCheckBox(('' if it.get('quiet') else '⚠ ') + f'{it["title"]}({it["n"]})')
                cb.setChecked(it['on'])
                cb.setToolTip(it['detail'])
                cb.setStyleSheet('font-weight:600;color:#92400E;')
                self._fix_checks[it['key']] = cb
                rl.addWidget(cb)
            h = QLabel(it['detail'])
            h.setWordWrap(True)
            h.setMinimumWidth(0)
            h.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            h.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;margin-left:22px;')
            rl.addWidget(h)
            lay.insertWidget(lay.count() - 1, row)

    def _fix_start(self):
        scan = self._fix_scan
        d = self._fix_dir()
        if not scan or os.path.normcase(scan.get('input', '')) != os.path.normcase(d):
            self._fix_inspect()          # 还没体检,或换了文件夹:先体检
            return
        if scan['kind'] not in ('library', 'folder'):
            self._fix_inspect()
            return
        keys = {k for k, cb in self._fix_checks.items() if cb.isChecked()}
        if not keys:
            QMessageBox.information(self._dlg_fix, '整理已有文件夹', '没有勾选要处理的事项。')
            return
        if not self.btn_run.isEnabled():
            QMessageBox.information(self._dlg_fix, '整理已有文件夹', '还有任务在处理,等它做完再点。')
            return
        root = scan['root']
        summ, _tidy = self._flow_opts()
        self._begin_job()
        self.btn_fix_run.setEnabled(False)
        self._fix_after = True
        from . import tidyup
        kw = dict(summary=summ, log=self._log, progress=self._on_progress, cancel=self._cancel, monitor=self._flow_mon,
                  make_opts=lambda inputs, out: self._job_opts(inputs, out))
        ahead = tidyup.AHEAD

        def bad(e):
            self._log(f'处理失败: {e}')
            return {'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [root], 'cancelled': False, 'kind': 'checkup'}

        def work():
            if 'claim' not in keys:
                try:
                    res = tidyup.run(root, keys, scan=scan, **kw)
                except Exception as e:  # noqa: BLE001
                    res = bad(e)
                self._ui_call(lambda: self._on_accounts_done(root, res))
                return
            try:                     # 要重新识别的:先出清单,确认后再一起做
                if keys & ahead:
                    res = tidyup.run(root, keys & ahead, scan=scan, **kw)
                    if res.get('cancelled') or res['failed']:
                        self._ui_call(lambda: self._on_accounts_done(root, res))
                        return
                pl = tidyup.plan(root, log=self._log, progress=self._on_progress, cancel=self._cancel, roster=self._fix_roster())
            except Exception as e:  # noqa: BLE001
                res = bad(e)
                self._ui_call(lambda: self._on_accounts_done(root, res))
                return
            self._ui_call(lambda: self._claim_review(root, pl, keys - ahead - {'claim'}))

        threading.Thread(target=work, daemon=True).start()

    def _fix_after_job(self):
        """处理完自动再体检一次(认领、待整理等都走 _on_accounts_done)。"""
        dlg = getattr(self, '_dlg_fix', None)
        if getattr(self, '_fix_after', False) and dlg is not None and dlg.isVisible():
            self._fix_after = False
            self._fix_inspect(quiet=True)

    def _fix_as_material(self, d):
        r = QMessageBox.question(
            self._dlg_fix, '当作材料归档',
            f'把这个文件夹当作材料归档(不重新解压):\n{d}\n\n'
            f'按人 / 企业归档、清洗银行流水、更新人员信息表,结果并进归档库:\n'
            f'{self.txt_lib.text().strip() or "(自动:所选文件夹里的「分类结果」)"}\n\n'
            '文件会搬进归档库并按设置改名;搬之前先按原来的文件夹结构备份在「软件记录」里的「原文件备份_日期」,'
            '确认新分的没问题后可手动删除备份。继续?',
            QMessageBox.Yes | QMessageBox.No)
        if r != QMessageBox.Yes:
            return
        self._dlg_fix.hide()
        self._clr_inputs()
        self._add_input(d)
        self._start()

    # ---------- 人员信息表(单独重新生成) ----------

    def _ext_start(self):
        from . import info_extract
        t = self.txt_fix.text().strip() if self._dlg_fix.isVisible() else ''
        d = os.path.normpath(t or self.txt_lib.text().strip() or '.')
        if not os.path.isdir(d) or not (t or self.txt_lib.text().strip()):
            QMessageBox.information(self, '人员信息表', f'归档库不存在:{d}\n先选一个归档库。')
            return
        if not self.btn_run.isEnabled():
            QMessageBox.information(self, '人员信息表', '还有任务在处理,等它做完再点。')
            return
        self._begin_job()

        def work():
            try:
                res = info_extract.run(d, log=self._log, progress=self._on_progress, cancel=self._cancel)
            except Exception as e:
                self._log(f'人员信息表生成失败: {e}')
                res = {'kind': 'extract', 'out': '', 'people': 0, 'records': 0, 'reverse': 0, 'error': str(e)}
            self._ui_call(lambda: self._ext_done(d, res))

        threading.Thread(target=work, daemon=True).start()

    def _ext_done(self, d, res):
        self.btn_run.setEnabled(True)
        self._on_mode_changed()
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.lbl_prog.setVisible(False)
        self._fix_after = True
        self._fix_after_job()
        if res.get('cancelled'):
            self.lbl_result.setText(self._stamp() + '人员信息表已取消。')
            return
        if not res.get('out'):
            msg = res.get('error') or '没有读到人员信息(姓名、证件号、手机号、地址……),没有生成人员信息表。'
            self.lbl_result.setText(self._stamp() + '人员信息表:' + msg)
            QMessageBox.information(self, '人员信息表', msg)
            return
        self._last_extract = res['out']
        txt = (f'{res["people"]} 个人员 / 单位,{res["records"]} 条信息,号码反查 {res["reverse"]} 条')
        self.lbl_result.setText(self._stamp() + '人员信息表:' + txt)
        self._result_dialog('人员信息表', [('人员信息表', txt, res['out'])])

    def _pkg_start(self):
        from . import export_pkg
        t = self.txt_fix.text().strip() if self._dlg_fix.isVisible() else ''
        d = os.path.normpath(t or self.txt_lib.text().strip() or '.')
        if not os.path.isdir(d) or not (t or self.txt_lib.text().strip()):
            QMessageBox.information(self, '案件数据包', f'归档库不存在:{d}\n先选一个归档库。')
            return
        if not self.btn_run.isEnabled():
            QMessageBox.information(self, '案件数据包', '还有任务在处理,等它做完再点。')
            return
        self._begin_job()

        def work():
            try:
                res = export_pkg.export(d, log=self._log, progress=self._on_progress, cancel=self._cancel)
            except Exception as e:
                self._log(f'案件数据包导出失败: {e}')
                res = {'kind': 'package', 'out': '', 'error': str(e)}
            self._ui_call(lambda: self._pkg_done(res))

        threading.Thread(target=work, daemon=True).start()

    def _pkg_done(self, res):
        self.btn_run.setEnabled(True)
        self._on_mode_changed()
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.lbl_prog.setVisible(False)
        self._fix_after = True
        self._fix_after_job()
        if res.get('cancelled'):
            self.lbl_result.setText(self._stamp() + '案件数据包已取消。')
            return
        if not res.get('out'):
            msg = res.get('error') or '没有导出。'
            self.lbl_result.setText(self._stamp() + '案件数据包:' + msg)
            QMessageBox.information(self, '案件数据包', msg)
            return
        txt = (f'人员 {res["people"]} 行,账户 {res["accounts"]} 个,交易 {res["transactions"]:,} 笔,'
               f'可疑交易 {res["suspicious"]} 笔')
        self.lbl_result.setText(self._stamp() + '案件数据包:' + txt)
        self._result_dialog('案件数据包', [('案件数据包', txt + '(CSV + manifest.json)', res['out'])],
                            note='数据包里有流水和身份信息,请和归档库一样保管;字段说明见 manifest.json。')

    # ---------- 结果清单 ----------

    def _result_dialog(self, title, rows, note=''):
        """rows:[(名称, 说明, 打开的路径 / None / (按钮文字, 回调))]。"""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(660, min(640, 150 + 46 * len(rows)))
        lay = QVBoxLayout(dlg)
        gb = QGroupBox('得到了什么')
        g = QGridLayout(gb)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        g.setColumnStretch(1, 1)
        self._result_btns = []
        for i, (name, desc, target) in enumerate(rows):
            n = QLabel(f'<b>{name}</b>')
            n.setTextFormat(Qt.RichText)
            g.addWidget(n, i, 0, Qt.AlignTop)
            d = QLabel(desc)
            d.setWordWrap(True)
            d.setMinimumWidth(0)
            d.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            d.setTextFormat(Qt.RichText)
            g.addWidget(d, i, 1)
            if target:
                if isinstance(target, tuple):
                    b = QPushButton(target[0])
                    b.setToolTip(name)
                    b.clicked.connect(lambda _c=False, f=target[1]: (dlg.accept(), f()))
                else:
                    b = QPushButton('打开')
                    b.setToolTip(target)
                    b.clicked.connect(lambda _c=False, p=target: self._open_path(p))
                g.addWidget(b, i, 2, Qt.AlignTop)
                self._result_btns.append(b)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setWidget(gb)
        lay.addWidget(sa, 1)
        if note:
            h = QLabel(note)
            h.setWordWrap(True)
            h.setTextFormat(Qt.RichText)
            h.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
            lay.addWidget(h)
        br = QHBoxLayout()
        br.addStretch()
        b = QPushButton('完成')
        b.setToolTip('关掉这个清单(上面的结果都已保存)')
        b.clicked.connect(dlg.accept)
        br.addWidget(b)
        lay.addLayout(br)
        self._last_result_dlg = dlg
        self._last_result_rows = rows
        if getattr(self, '_no_modal', False):
            dlg.show()
        else:
            dlg.exec()

    def _person_result_rows(self, summary):
        """归档完成后的结果清单:每样得到了什么、多少个,后面跟「打开」。"""
        lib = self.txt_lib.text().strip()
        stats = summary.get('stats') or {}
        people = [k for k in stats if k not in ('未分类', '解压失败', '暂未解压', '解压超限', '原始反馈')]
        files = summary.get('files', 0)
        skipped = summary.get('reimport_skipped', 0)
        unc = stats.get('未分类', 0)
        rows = [('按人归档', f'{files} 个文件 → {len(people)} 个人员 / 企业文件夹'
                 + (f';{skipped} 个以前导入过,已跳过' if skipped else ''), lib or None)]
        if summary.get('batch'):
            rows.append(('这次是第几批', f'第 {summary["batch"]} 批,新放进来的可以单独列出来看;归得不对的,手动换文件夹、改名字',
                         ('看这一批 / 改…', lambda: self._adjust_open(latest=True))))
        if summary.get('doubts'):
            rows.append(('需要核对', f'<span style="color:#B45309;">{len(summary["doubts"])} 个</span>'
                         '不是靠名单或证号直接认出的(按文件夹名推测、内容里找到的……),清单在反馈核对表「本次需要核对」页', ('逐个看 / 改…', lambda: self._adjust_open(latest=True))))
        if summary.get('claimed'):
            rows.append(('从未分类认领', f'{summary["claimed"]} 份原本认不出是谁的,按文件名里的证号、开户信息的'
                         '户名证号、卡号放进了对应的人(同一人的开户信息和各家银行流水在一起)', None))
        if unc:
            rows.append(('未分类', f'<span style="color:#DC2626;">{unc} 个</span>认不出是谁'
                         + (f'(其中 {summary["id_off"]} 个文件名有身份证号,但「自动识别身份证号」关着,请到设置里打开)'
                            if summary.get('id_off') else ''),
                         ('打开 / 认领…', self._unclassified_menu)))
        if summary.get('account_summaries'):
            rows.append(('账户汇总表', f'{len(summary["account_summaries"])} 份:每人「银行流水」里的'
                         '《账户汇总_姓名》(账户、余额、收支、可疑交易)', summary['account_summaries'][0]))
        if summary.get('tidied') or summary.get('flow_skipped'):
            t = f'{summary.get("tidied", 0)} 份流水加了整理页、对手透视、透视表;原件在「流水原件」'
            if summary.get('flow_skipped'):
                t += (f';<span style="color:#B45309;">{len(summary["flow_skipped"])} 份大流水跳过</span>'
                      '(🩺 体检里可以接着整理)')
            rows.append(('流水整理', t, None))
        info = summary.get('info') or {}
        if info.get('out'):
            rows.append(('人员信息表', f'{info["people"]} 个人员 / 单位,{info["records"]} 条信息'
                         + (f',号码反查 {info["reverse"]} 条' if info.get('reverse') else ''), info['out']))
        asked = info.get('queries')
        if asked:
            from . import marks
            from .report import MATRIX
            bad = asked['problems']
            rows.append(('查询情况核对', f'查了 {asked["queries"]} 项:'
                         + (f'<span style="color:#DC2626;">{bad} 项要核对</span>(写有结果却是空的、没看到内容的……),' if bad else '')
                         + f'{asked["none"]} 项没有结果,{asked["wait"]} 项还没反馈;疑似空值证实 {asked["empty_sure"]} 份。在反馈核对表最前面几页',
                         marks.find(lib, MATRIX)))
        if info.get('assets_out'):
            rows.append(('资产信息表', f'{info["assets"]} 项财产(房产土地、车辆、保险、理财、企业股权……)', info['assets_out']))
        pkg = summary.get('package') or {}
        if pkg.get('out'):
            rows.append(('案件数据包', '已更新;Case Intel 里选中这个归档库就能导入', pkg['out']))
        reps = [r for r in summary.get('reports') or [] if r.endswith('.xlsx')]
        if reps:
            rows.append(('反馈核对表', '人 × 单位:哪个单位反馈了谁、还缺谁', reps[0]))
        bad = summary.get('failed', 0) + summary.get('skipped_pw', 0)
        if bad:
            rows.append(('没解开的包', f'<span style="color:#DC2626;">{bad} 个</span>'
                         '(在「解压失败」「暂未解压」里;加密包可以选好密码本后再导入一次)', None))
        over = summary.get('over_limit') or []
        if over:
            more = f'等 {len(over)} 个' if len(over) > 1 else ''
            rows.append(('超过解压上限', f'<span style="color:#DC2626;">{over[0]["name"]}{more}</span>没有解压:'
                         f'{over[0]["reason"]}。确认是正常材料的,到「设置 → 高级设置 → 解压上限」调高后再导入一次',
                         os.path.join(lib, '解压超限') if os.path.isdir(os.path.join(lib, '解压超限')) else None))
        if summary.get('orphans'):
            rows.append(('分卷不全', f'<span style="color:#DC2626;">{len(summary["orphans"])} 个</span>分卷找不到首卷,'
                         '没有解压;请把同一套分卷放在一起再导入', None))
        if summary.get('backups'):
            rows.append(('原文件备份', '散放的原文件按原结构备份在「软件记录」里的「原文件备份_时间」,确认无误后可手动删除',
                         summary['backups'][0]))
        if summary.get('pw_risk'):
            rows.append(('⚠ 密码本', '<span style="color:#B45309;">密码本放在归档库 / 材料文件夹里,建议挪走</span>',
                         None))
        return rows

    def _unclassified_menu(self):
        r = QMessageBox.question(self, '未分类', '要按开户信息 / 卡号认领「未分类」吗?\n'
                                 '(选「否」只打开「未分类」文件夹)', QMessageBox.Yes | QMessageBox.No)
        if r == QMessageBox.Yes:
            self._claim_unclassified()
        else:
            self._open_unclassified()
