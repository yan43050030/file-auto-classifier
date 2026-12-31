# -*- coding: utf-8 -*-
"""「归得不对?自己改」窗口:列出归档库里的文件,手动换文件夹、改资料类型、改文件名 / 文件夹名。"""
import os
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from . import keep
from .gui_style import TEXT_SEC, fit_tree_columns

_COLS = ('文件名', '放在谁的文件夹', '资料类型', '来源单位', '第几批', '导入时间')


class AdjustMixin:
    """MainWindow 的手动改归类。"""

    def _adjust_open(self, latest=False):
        from . import adjust
        root = self.txt_lib.text().strip()
        if not root or not keep.has_ledger(root):
            QMessageBox.information(self, '改归类 / 改名字', '先在左边选好归档库。\n\n你自己分好的文件夹不用在这里改,直接在资源管理器里挪动、改名就行。')
            return
        if not self.btn_run.isEnabled():
            QMessageBox.information(self, '改归类 / 改名字', '还有任务在处理,等它做完再点。')
            return
        self._adj_root, self._adj_rows = root, adjust.rows(root)
        if not self._adj_rows:
            QMessageBox.information(self, '改归类 / 改名字', '归档库里还没有文件。')
            return
        self._adj_new, self._adj_ren = {}, {}            # 行号 → {'folder','kind','name'};旧文件夹名 → 新文件夹名
        dlg = self._adj_dlg = self._dialog('归得不对?自己改', 1180, 680)
        lay = QVBoxLayout(dlg)
        tip = QLabel('选中文件(按住 Ctrl / Shift 可多选),点下面的按钮改;双击「文件名」「放在谁的文件夹」「资料类型」也能改。'
                     '改过的标黄,点「按改的执行」才真正动文件;不满意可以在「🩺 整理已有文件夹」里点「↩ 退回上次整理」。')
        tip.setWordWrap(True)
        tip.setStyleSheet(f'color:{TEXT_SEC};')
        lay.addWidget(tip)
        r = QHBoxLayout()
        self.txt_adj = QLineEdit()
        self.txt_adj.setPlaceholderText('找文件:输入文件名、姓名、单位里的字')
        self.txt_adj.textChanged.connect(lambda _t: self._adj_filter())
        r.addWidget(self.txt_adj, 1)
        self.cmb_adj_who = QComboBox()
        self.cmb_adj_who.addItem('全部人员 / 企业', '')
        for f in sorted({x['folder'] for x in self._adj_rows}, key=lambda f: (f != '未分类', f)):
            self.cmb_adj_who.addItem(f, f)
        self.cmb_adj_batch = QComboBox()
        self.cmb_adj_batch.addItem('全部批次', -1)
        for b in sorted({x['batch'] for x in self._adj_rows}, reverse=True):
            one = [x for x in self._adj_rows if x['batch'] == b]
            self.cmb_adj_batch.addItem(f'第{b}批 · {one[0]["time"]} · {len(one)} 份' if b else f'你自己放进去的 · {len(one)} 份', b)
        if latest and self.cmb_adj_batch.count() > 1:
            self.cmb_adj_batch.setCurrentIndex(1)
        for c in (self.cmb_adj_who, self.cmb_adj_batch):
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(18)
            c.currentIndexChanged.connect(lambda _i: self._adj_filter())
            r.addWidget(c)
        lay.addLayout(r)
        t = self._adj_tree = QTreeWidget()
        t.setHeaderLabels(list(_COLS))
        t.setRootIsDecorated(False)
        t.setAlternatingRowColors(True)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        for i, x in enumerate(self._adj_rows):
            it = QTreeWidgetItem(t)
            it.setData(0, Qt.UserRole, i)
            it.setToolTip(0, f'{x["rel"]}\n原文件名:{x["orig"]}')
            self._adj_paint(it)
        fit_tree_columns(t, 420)
        t.itemDoubleClicked.connect(self._adj_double)
        lay.addWidget(t, 1)
        r = QHBoxLayout()
        self._adj_btns = {}
        for key, text, fn in (('folder', '📁 换到别的文件夹…', self._adj_folder), ('kind', '🏷 改资料类型…', self._adj_kind),
                              ('name', '✏ 改文件名…', self._adj_name), ('person', '👤 改文件夹名…', self._adj_person),
                              ('open', '打开文件', self._adj_view), ('reset', '撤掉选中的改动', self._adj_reset)):
            b = QPushButton(text)
            b.clicked.connect(lambda _c=False, f=fn: f())
            self._adj_btns[key] = b
            r.addWidget(b)
        r.addStretch()
        lay.addLayout(r)
        r = QHBoxLayout()
        self.lbl_adj = QLabel('')
        self.lbl_adj.setWordWrap(True)
        r.addWidget(self.lbl_adj, 1)
        self.btn_adj_ok = QPushButton('▶  按改的执行')
        self.btn_adj_ok.clicked.connect(self._adj_run)
        r.addWidget(self.btn_adj_ok)
        b = QPushButton('关闭')
        b.clicked.connect(dlg.reject)
        r.addWidget(b)
        lay.addLayout(r)
        self._adj_filter()
        if getattr(self, '_no_modal', False):
            dlg.show()
        else:
            dlg.exec()

    # ---------- 显示 ----------

    def _adj_paint(self, it):
        i = it.data(0, Qt.UserRole)
        x, new = self._adj_rows[i], self._adj_new.get(i, {})
        folder = self._adj_ren.get(x['folder'], x['folder'])
        to = new.get('folder', folder)
        vals = [new.get('name', x['name']), to if to == x['folder'] else f'{to}  (原来:{x["folder"]})',
                new.get('kind', x['kind'] or ('' if x['folder'] == '未分类' else '没分类型')), x['unit'], f'第{x["batch"]}批' if x['batch'] else '', x['time']]
        for c, v in enumerate(vals):
            it.setText(c, v)
            on = (c == 0 and 'name' in new) or (c == 1 and to != x['folder']) or (c == 2 and 'kind' in new)
            it.setBackground(c, QColor('#FEF3C7') if on else QColor(0, 0, 0, 0))

    def _adj_items(self):
        t = self._adj_tree
        return [t.topLevelItem(k) for k in range(t.topLevelItemCount())]

    def _adj_filter(self):
        words = self.txt_adj.text().split()
        who, b, n = self.cmb_adj_who.currentData(), self.cmb_adj_batch.currentData(), 0
        for it in self._adj_items():
            x = self._adj_rows[it.data(0, Qt.UserRole)]
            text = ' '.join((x['name'], x['orig'], x['folder'], x['unit'], x['kind'])).lower()
            show = (not who or x['folder'] == who) and (b in (None, -1) or x['batch'] == b) and all(w.lower() in text for w in words)
            it.setHidden(not show)
            if not show:
                it.setSelected(False)
            n += show
        self._adj_shown = n
        self._adj_sum()

    def _adj_sum(self):
        n = len(self._adj_new) + len(self._adj_ren)
        self.lbl_adj.setText(f'列出 {self._adj_shown} 份' + (f';<b style="color:#B45309;">改了 {n} 处,还没执行</b>' if n else ''))
        self.btn_adj_ok.setEnabled(bool(n))

    def _adj_sel(self, one=False):
        sel = [it for it in self._adj_tree.selectedItems() if not it.isHidden()]
        if not sel or (one and len(sel) != 1):
            QMessageBox.information(self._adj_dlg, '改归类 / 改名字', '请先在列表里选中一份文件。' if one else '请先在列表里选中要改的文件。')
            return []
        return sel

    def _adj_set(self, items, key, value):
        for it in items:
            i = it.data(0, Qt.UserRole)
            d = self._adj_new.setdefault(i, {})
            if value == self._adj_rows[i][key]:
                d.pop(key, None)
            else:
                d[key] = value
            if not d:
                self._adj_new.pop(i, None)
            self._adj_paint(it)
        self._adj_sum()

    # ---------- 各个按钮 ----------

    def _adj_double(self, it, col):
        {0: self._adj_name, 1: self._adj_folder, 2: self._adj_kind}.get(col, self._adj_view)()

    def _adj_folder(self):
        from . import adjust
        sel = self._adj_sel()
        if not sel:
            return
        names = adjust.folders(self._adj_root)
        cur = self._adj_rows[sel[0].data(0, Qt.UserRole)]['folder']
        got, ok = QInputDialog.getItem(self._adj_dlg, '换到别的文件夹', f'把选中的 {len(sel)} 份放到谁的文件夹(可以直接输入新的名字):',
                                       names, names.index(cur) if cur in names else 0, True)
        if not ok:
            return
        to, err = adjust.check_folder(got, self._adj_root)
        if err:
            QMessageBox.information(self._adj_dlg, '换到别的文件夹', err)
            return
        self._adj_set(sel, 'folder', to)

    def _adj_kind(self):
        from . import adjust
        sel = self._adj_sel()
        if not sel:
            return
        got, ok = QInputDialog.getItem(self._adj_dlg, '改资料类型', f'选中的 {len(sel)} 份是:', list(adjust.KINDS), 0, False)
        if ok:
            self._adj_set(sel, 'kind', got)

    def _adj_name(self):
        from . import adjust
        sel = self._adj_sel(one=True)
        if not sel:
            return
        i = sel[0].data(0, Qt.UserRole)
        old = self._adj_rows[i]['name']
        stem = os.path.splitext(self._adj_new.get(i, {}).get('name', old))[0]
        got, ok = QInputDialog.getText(self._adj_dlg, '改文件名', f'新的文件名(后面的 {os.path.splitext(old)[1]} 不用写):', QLineEdit.Normal, stem)
        if not ok:
            return
        name, err = adjust.check_name(got, old)
        if err:
            QMessageBox.information(self._adj_dlg, '改文件名', err)
            return
        self._adj_set(sel, 'name', name)

    def _adj_person(self):
        from . import adjust
        sel = self._adj_sel()
        if not sel:
            return
        who = {self._adj_rows[it.data(0, Qt.UserRole)]['folder'] for it in sel}
        if len(who) != 1 or who == {'未分类'}:
            QMessageBox.information(self._adj_dlg, '改文件夹名', '请只选同一个人的文件;「未分类」不能改名。')
            return
        old = who.pop()
        got, ok = QInputDialog.getText(self._adj_dlg, '改文件夹名', '整个文件夹改名为(写成「姓名_证件号」最好,以后的新材料会自动并进来):',
                                       QLineEdit.Normal, self._adj_ren.get(old, old))
        if not ok:
            return
        new, err = adjust.check_folder(got, self._adj_root, old)
        if err or (new != old and new in {v for k, v in self._adj_ren.items() if k != old}):
            QMessageBox.information(self._adj_dlg, '改文件夹名', err or '另一个文件夹已经要改成这个名字了')
            return
        if new == old:
            self._adj_ren.pop(old, None)
        else:
            self._adj_ren[old] = new
        for it in self._adj_items():
            if self._adj_rows[it.data(0, Qt.UserRole)]['folder'] == old:
                self._adj_paint(it)
        self._adj_sum()

    def _adj_view(self):
        sel = self._adj_sel(one=True)
        if sel:
            self._open_path(os.path.join(self._adj_root, self._adj_rows[sel[0].data(0, Qt.UserRole)]['rel']))

    def _adj_reset(self):
        for it in self._adj_sel():
            i = it.data(0, Qt.UserRole)
            self._adj_new.pop(i, None)
            self._adj_ren.pop(self._adj_rows[i]['folder'], None)
        for it in self._adj_items():
            self._adj_paint(it)
        self._adj_sum()

    def _adj_run(self):
        from . import adjust
        root = self._adj_root
        changes = [(self._adj_rows[i], d) for i, d in sorted(self._adj_new.items())]
        renames = list(self._adj_ren.items())
        if not (changes or renames):
            return
        self._adj_dlg.done(QDialog.Accepted)
        summ, tidy = self._flow_opts()
        self._begin_job()

        def work():
            try:
                res = adjust.run(root, changes, renames, summary=summ, tidy=tidy, log=self._log, progress=self._on_progress,
                                 cancel=self._cancel, monitor=self._flow_mon)
                res = dict(res, by_hand=True)
            except Exception as e:  # noqa: BLE001
                self._log(f'处理失败: {e}')
                res = {'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [root], 'cancelled': False, 'kind': 'checkup', 'moved': 0}
            self._ui_call(lambda: self._on_accounts_done(root, res))

        threading.Thread(target=work, daemon=True).start()
