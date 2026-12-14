# -*- coding: utf-8 -*-
"""按人归档的三个入口:📦 新材料一键归档 / 🗂 整理已有文件夹(体检 + 一键处理)/ 🧾 涉案信息摘录。"""

import os
import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .gui_style import BORDER, PRIMARY, TEXT_SEC

TASKS = [('📦  新材料一键归档', '解压 → 归档 → 清洗流水'),
         ('🗂  整理已有文件夹', '体检,补做没做完的'),
         ('🧾  涉案信息摘录', '姓名、证号、预留手机号、住址')]

TASK_HELP = [
    '<b>📦 新材料一键归档</b><br>把压缩包或材料文件夹拖进左边,点「开始归档」:解压 → 按人 / 企业归档 → 银行流水清洗'
    '(账户汇总表、整理页、对手透视、透视表),一次做完。新反馈会并进同一个归档库,导入过的自动跳过。',
    '<b>🗂 整理已有文件夹</b><br>选一个文件夹(默认就是归档库),先体检:<br>'
    '· <b>本软件分好的归档库</b>:列出还没做完的事 —— 同步记录、跳过的大流水、没清洗的流水、旧版透视表、'
    '过期的账户汇总表、未分类 —— 勾好点「一键处理」,做完自动再体检。<br>'
    '· <b>手工整理 / 自己解压的文件夹</b>:当作材料归档,不用重新解压;原件先按原结构备份在「原文件备份_日期」。',
    '<b>🧾 涉案信息摘录</b><br>从归档库里各人的开户信息摘出姓名、证件号、各银行预留的手机号、住址、工作单位、'
    '账号卡号,生成《涉案信息摘录.xlsx》(放在归档库里):<br>'
    '· 按人汇总:手机号 / 住址去重,注明哪几家银行登记的<br>'
    '· 逐条明细:每家银行的每条登记,附来源文件<br>'
    '· 号码反查:同一手机号 / 地址登记在几个人名下的(发现关系人)',
]

RUN_TEXT = ['▶  开始归档', '🔍  体检', '▶  生成摘录表']


def _short(path):
    """长路径只显示最后两级(完整路径在提示里),免得撑宽界面。"""
    parts = os.path.normpath(path).split(os.sep)
    return path if len(parts) <= 3 else '…' + os.sep + os.path.join(*parts[-2:])


class TasksMixin:
    """MainWindow 的三个入口。"""

    # ---------- 搭建 ----------

    def _build_task_bar(self):
        w = QWidget()
        r = QHBoxLayout(w)
        r.setContentsMargins(0, 0, 0, 0)
        r.setSpacing(6)
        self._task_btns = []
        for i, (title, sub) in enumerate(TASKS):
            b = QPushButton(f'{title}    {sub}')
            b.setObjectName('taskBtn')
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(TASK_HELP[i].replace('<br>', '\n').replace('<b>', '').replace('</b>', ''))
            b.setMinimumHeight(40)
            b.setMinimumWidth(0)
            b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            b.clicked.connect(lambda _c=False, i=i: self._set_task(i))
            r.addWidget(b, 1)
            self._task_btns.append(b)
        self._task_bar = w
        return w

    def _build_fix_card(self):
        gb = QGroupBox('要整理的文件夹')
        lay = QVBoxLayout(gb)
        lay.setSpacing(6)
        r = QHBoxLayout()
        r.setSpacing(6)
        lbl = QLabel('文件夹')
        lbl.setStyleSheet(f'background:{PRIMARY};color:white;border-radius:4px;padding:4px 10px;font-weight:600;')
        r.addWidget(lbl)
        self.txt_fix = QLineEdit()
        self.txt_fix.setPlaceholderText('不填 = 归档库')
        self.txt_fix.setToolTip('要整理的文件夹:本软件分好的归档库(或其中某个人的文件夹),'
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
        self.lbl_fix = QLabel('选好文件夹(或拖进窗口)后点「🔍 体检」。只读,不改动任何文件。')
        self.lbl_fix.setWordWrap(True)
        self.lbl_fix.setTextFormat(Qt.RichText)
        lay.addWidget(self.lbl_fix)
        box = QWidget()
        self._fix_lay = QVBoxLayout(box)
        self._fix_lay.setContentsMargins(4, 4, 4, 4)
        self._fix_lay.setSpacing(2)
        self._fix_lay.addStretch()
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setFrameShape(QFrame.StyledPanel)
        sa.setStyleSheet(f'QScrollArea{{border:1px solid {BORDER};border-radius:6px;background:white;}}')
        sa.setWidget(box)
        sa.setMinimumHeight(120)
        lay.addWidget(sa, 1)
        self._fix_checks = {}
        self._fix_scan = None

        # 单项操作(老用户习惯的按钮;体检里都有)
        t = QLabel('单项操作:')
        t.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        lay.addWidget(t)
        self._fix_ops = QHBoxLayout()
        self._fix_ops.setSpacing(6)
        lay.addLayout(self._fix_ops)
        return gb

    def _build_extract_card(self):
        gb = QGroupBox('从哪个归档库摘录')
        lay = QVBoxLayout(gb)
        lay.setSpacing(6)
        r = QHBoxLayout()
        r.setSpacing(6)
        lbl = QLabel('归档库')
        lbl.setStyleSheet(f'background:{PRIMARY};color:white;border-radius:4px;padding:4px 10px;font-weight:600;')
        r.addWidget(lbl)
        self.txt_ext = QLineEdit()
        self.txt_ext.setPlaceholderText('不填 = 「新材料一键归档」里的归档库')
        self.txt_ext.setToolTip('从这个归档库(或任意放着开户信息的文件夹)摘录')
        r.addWidget(self.txt_ext, 1)
        b = QPushButton('选择…')
        b.setToolTip('选归档库或放着开户信息的文件夹')
        b.clicked.connect(self._ext_choose)
        r.addWidget(b)
        lay.addLayout(r)
        h = QLabel('读各人「银行流水」(及「未分类」)里的<b>开户信息</b>:户名、证件号、银行、账号卡号、'
                   '<b>预留手机号、住址、工作单位</b>、职业、开户日期、网点、账户状态。'
                   '交易流水本身不读(账户汇总表里记作流水的跳过),几十人的归档库一般几十秒。<br><br>'
                   '生成《涉案信息摘录.xlsx》放在归档库里,有三页:<br>'
                   '· <b>按人汇总</b>:每人一行,手机号 / 住址 / 工作单位去重,括号里是登记它的银行<br>'
                   '· <b>逐条明细</b>:每家银行的每条开户登记一行,附来源文件和行号,可筛选<br>'
                   '· <b>号码反查</b>:同一个手机号 / 地址 / 工作单位登记在几个人名下的,列出来<br><br>'
                   '<span style="color:#64748B;">以开户时银行登记为准,可能已经过时;扫描件、PDF 读不了。'
                   '再点一次会按现在的文件重新生成。</span>')
        h.setWordWrap(True)
        h.setTextFormat(Qt.RichText)
        lay.addWidget(h)
        self.lbl_ext = QLabel('')
        self.lbl_ext.setWordWrap(True)
        self.lbl_ext.setTextFormat(Qt.RichText)
        lay.addWidget(self.lbl_ext)
        lay.addStretch()
        return gb

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # 布局要等这一轮事件处理完才更新按钮宽度
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._fit_texts)

    def _fit_texts(self):
        """窗口窄(笔记本 150% 缩放、最小窗口)时:入口按钮只显示标题,模式按钮的副标题放不下就藏起来,
        不显示半截字。完整说明在鼠标悬停提示里。"""
        if not hasattr(self, '_task_btns'):
            return
        for (title, sub), b in zip(TASKS, self._task_btns):
            full = f'{title}    {sub}'
            fm = b.fontMetrics()
            pad = b.sizeHint().width() - fm.horizontalAdvance(b.text())     # 边框、内边距、图标
            need = fm.horizontalAdvance(full) + pad + 4
            want = full if b.width() >= need else title
            if b.text() != want:
                b.setText(want)
        for t, sub in getattr(self, '_mode_labels', []):
            btn = t.parentWidget()
            room = btn.width() - t.sizeHint().width() - 56
            sub.setVisible(room >= sub.fontMetrics().horizontalAdvance(sub.text()))

    # ---------- 切换 ----------

    def _task(self):
        return getattr(self, '_task_idx', 0)

    def _set_task(self, i):
        self._task_idx = i
        if self._mode() == 'organize':
            i = 0
        for j, b in enumerate(self._task_btns):
            b.setChecked(j == self._task_idx)
            on = j == self._task_idx
            b.setStyleSheet(
                f'QPushButton#taskBtn{{text-align:left;padding:4px 10px;border-radius:6px;'
                f'border:{2 if on else 1}px solid {PRIMARY if on else "#CBD5E1"};'
                f'background:{"#E3EEFC" if on else "white"};color:{"#1D4ED8" if on else "#334155"};'
                f'font-weight:{600 if on else 400};}}')
        self._stack_task.setCurrentIndex(i)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._fit_texts)          # 选中的那个是粗体,宽度变了
        if hasattr(self, 'lbl_task_help'):
            self.lbl_task_help.setText(TASK_HELP[self._task_idx])
        if i == 1:
            self._fix_default()
        if i == 2 and not self.txt_ext.text().strip():
            self.txt_ext.setPlaceholderText(f'不填 = 归档库:{self.txt_lib.text().strip() or "(还没选)"}')
        self._refresh_run_text()
        self._refresh_plan()

    def _refresh_run_text(self):
        if self._mode() == 'organize':
            return
        i = self._task()
        txt = RUN_TEXT[i]
        if i == 1 and self._fix_scan:
            kind = self._fix_scan['kind']
            txt = '▶  当作材料归档' if kind == 'material' else '▶  一键处理勾选的' if kind == 'library' else txt
        self.btn_run.setText(txt)

    def _fix_dir(self):
        return os.path.normpath(self.txt_fix.text().strip() or self.txt_lib.text().strip() or '.') \
            if (self.txt_fix.text().strip() or self.txt_lib.text().strip()) else ''

    def _fix_default(self):
        lib = self.txt_lib.text().strip()
        self.txt_fix.setPlaceholderText(f'不填 = 归档库:{lib}' if lib else '选一个文件夹,或拖进窗口')

    def _fix_choose(self):
        d = QFileDialog.getExistingDirectory(self, '选择要整理的文件夹', self._fix_dir())
        if d:
            self.txt_fix.setText(os.path.normpath(d))
            self._fix_inspect()

    def _ext_choose(self):
        d = QFileDialog.getExistingDirectory(self, '选择归档库', self.txt_ext.text().strip()
                                             or self.txt_lib.text().strip())
        if d:
            self.txt_ext.setText(os.path.normpath(d))

    def _task_drop(self, path):
        """拖进窗口:「整理已有文件夹」「摘录」页拖文件夹 = 选它;其余照旧添加材料。"""
        path = os.path.normpath(path)
        if self._mode() != 'organize' and self._task() in (1, 2) and os.path.isdir(path):
            if self._task() == 1:
                self.txt_fix.setText(path)
                self._fix_inspect()
            else:
                self.txt_ext.setText(path)
            return
        self._add_input(path)

    # ---------- 体检 ----------

    def _fix_reset(self):
        self._fix_scan = None
        self._fix_fill(None)
        self._refresh_run_text()

    def _fix_inspect(self, quiet=False):
        from . import checkup
        d = self._fix_dir()
        if not d:
            if not quiet:
                QMessageBox.information(self, '整理已有文件夹', '先选一个文件夹(或把文件夹拖进窗口)。')
            return
        self.lbl_fix.setText(f'正在体检「{_short(d)}」……')
        self.btn_fix_scan.setEnabled(False)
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
        if kind == 'missing':
            self.lbl_fix.setText(f'<span style="color:#B91C1C;">文件夹不存在:{d}</span>')
        elif kind == 'error':
            self.lbl_fix.setText(f'<span style="color:#B91C1C;">体检失败:{scan.get("error")}</span>')
        elif kind == 'material':
            self.lbl_fix.setText(
                f'<b>「{_short(d)}」</b>不是本软件分好的归档库(手工整理或自己解压的材料)。<br>'
                f'点「当作材料归档」:不重新解压,直接按人归档、清洗银行流水,结果并进归档库'
                f'「{self.txt_lib.text().strip() or "所选文件夹里的「分类结果」"}」;'
                '原件先按原结构备份在「原文件备份_日期」里,确认无误后可手动删除备份。')
        else:
            who = f'只看 {os.path.basename(scan.get("input", ""))}' \
                if scan.get('only_person') else f'{scan["people"]} 个人员 / 企业'
            todo = [it for it in scan['items'] if not it.get('info')]
            self.lbl_fix.setToolTip(scan['root'])
            self.lbl_fix.setText(
                f'<b>本软件的归档库</b>「{_short(scan["root"])}」({who})。'
                + ('<span style="color:#15803D;">都做完了,没有要处理的。</span>' if not todo else
                   f'还有 <b>{len(todo)}</b> 项没做完,勾好点「一键处理勾选的」:'))
        self._fix_fill(scan)
        self._refresh_run_text()

    def _fix_fill(self, scan):
        lay = self._fix_lay
        while lay.count() > 1:
            w = lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._fix_checks = {}
        if not scan or scan['kind'] != 'library':
            return
        for it in scan['items']:
            row = QWidget()
            rl = QVBoxLayout(row)
            rl.setContentsMargins(0, 2, 0, 4)
            rl.setSpacing(0)
            if it.get('info'):
                t = QLabel(f'⚠ <b>{it["title"]}</b>')
                t.setTextFormat(Qt.RichText)
                t.setStyleSheet('color:#B45309;')
                rl.addWidget(t)
            else:
                cb = QCheckBox(f'{it["title"]}({it["n"]})')
                cb.setChecked(it['on'])
                cb.setToolTip(it['detail'])
                cb.setStyleSheet('font-weight:600;')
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
        if scan['kind'] == 'material':
            self._fix_as_material(scan['root'])
            return
        if scan['kind'] != 'library':
            self._fix_inspect()
            return
        keys = {k for k, cb in self._fix_checks.items() if cb.isChecked()}
        if not keys:
            QMessageBox.information(self, '整理已有文件夹', '没有勾选要处理的事项。')
            return
        claim_too = 'claim' in keys
        keys.discard('claim')
        root = scan['root']
        if not keys:
            self._fix_after = True
            self._claim_unclassified(root)
            return
        summ, _tidy = self._flow_opts()
        self._begin_job()

        def work():
            from . import checkup
            try:
                res = checkup.run(scan, keys, summary=summ, log=self._log, progress=self._on_progress,
                                  cancel=self._cancel, monitor=self._flow_mon)
            except Exception as e:
                self._log(f'处理失败: {e}')
                res = {'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [root], 'cancelled': False,
                       'kind': 'checkup'}
            self._ui_call(lambda: self._fix_done(root, res, claim_too))

        threading.Thread(target=work, daemon=True).start()

    def _fix_done(self, root, res, claim_too):
        self._fix_after = True
        self._on_accounts_done(root, res)
        if claim_too and not res.get('cancelled'):
            self._claim_unclassified(root)        # 先列清单,确认后再移
            return

    def _fix_after_job(self):
        """处理完自动再体检一次(认领、待整理等都走 _on_accounts_done)。"""
        if getattr(self, '_fix_after', False) and self._task() == 1:
            self._fix_after = False
            self._fix_inspect(quiet=True)

    def _fix_as_material(self, d):
        r = QMessageBox.question(
            self, '当作材料归档',
            f'把这个文件夹当作材料归档(不重新解压):\n{d}\n\n'
            f'按人 / 企业归档、清洗银行流水,结果并进归档库:\n{self.txt_lib.text().strip() or "(自动:所选文件夹里的「分类结果」)"}\n\n'
            '文件会搬进归档库并按设置改名;搬之前先按原来的文件夹结构备份在「原文件备份_日期」里,'
            '确认新分的没问题后可手动删除备份。继续?',
            QMessageBox.Yes | QMessageBox.No)
        if r != QMessageBox.Yes:
            return
        self._clr_inputs()
        self._add_input(d)
        self._set_task(0)
        self._start()

    # ---------- 摘录 ----------

    def _ext_start(self):
        from . import info_extract
        d = os.path.normpath(self.txt_ext.text().strip() or self.txt_lib.text().strip() or '')
        if not d or d == '.' or not os.path.isdir(d):
            QMessageBox.information(self, '涉案信息摘录', f'归档库不存在:{d or "(没填)"}\n先选一个归档库。')
            return
        self._begin_job()

        def work():
            try:
                res = info_extract.run(d, log=self._log, progress=self._on_progress, cancel=self._cancel)
            except Exception as e:
                self._log(f'摘录失败: {e}')
                res = {'kind': 'extract', 'out': '', 'people': 0, 'records': 0, 'reverse': 0, 'error': str(e)}
            self._ui_call(lambda: self._ext_done(d, res))

        threading.Thread(target=work, daemon=True).start()

    def _ext_done(self, d, res):
        self.btn_run.setEnabled(True)
        self._on_mode_changed()
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.lbl_prog.setVisible(False)
        if res.get('cancelled'):
            self.lbl_result.setText(self._stamp() + '涉案信息摘录已取消。')
            return
        if not res.get('out'):
            msg = res.get('error') or '没有读到开户信息(户名、证件号、手机号、地址),没有生成摘录表。'
            self.lbl_ext.setText(f'<span style="color:#B91C1C;">{msg}</span>')
            self.lbl_result.setText(self._stamp() + '涉案信息摘录:' + msg)
            QMessageBox.information(self, '涉案信息摘录', msg)
            return
        self._last_extract = res['out']
        txt = (f'{res["people"]} 人,{res["records"]} 条开户信息'
               + (f',<b style="color:#B45309;">号码反查 {res["reverse"]} 条</b>' if res['reverse'] else ',号码反查 0 条'))
        self.lbl_ext.setText(f'已生成:{res["out"]}<br>{txt}')
        self.lbl_result.setText(self._stamp() + '涉案信息摘录:' + txt)
        box = QMessageBox(self)
        box.setWindowTitle('涉案信息摘录')
        box.setText(f'已生成《涉案信息摘录.xlsx》:{res["people"]} 人,{res["records"]} 条开户信息,'
                    f'号码反查 {res["reverse"]} 条。\n\n{res["out"]}')
        b_open = box.addButton('打开表格', QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is b_open:
            self._open_path(res['out'])
