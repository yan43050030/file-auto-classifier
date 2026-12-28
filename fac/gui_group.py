# -*- coding: utf-8 -*-
"""「选几个人一起看」对话框:勾选几个人、或其中几张卡,放在一张流水总表里看,组合可以保存。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QLineEdit, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QMessageBox)

from .gui_style import TEXT_SEC


class GroupDialog(QDialog):
    """people:[(人员文件夹, 姓名, [{'account','card','bank','count'}], 提示文字)];groups:已保存的组合。
    点「保存并查看」后 result_group 是 {'name', 'members'};点删除后 deleted 是组合名。"""

    def __init__(self, parent, people, groups, current=''):
        super().__init__(parent)
        self.people, self.groups = people, {g['name']: g for g in groups}
        self.result_group, self.deleted = None, ''
        self._filling = True            # 控件还没建好时勾选状态变化不处理
        self.setWindowTitle('选几个人一起看')
        self.resize(720, 600)
        lay = QVBoxLayout(self)
        t = QLabel('勾选要放在一起看的人,比如一家人,或者本人加代持卡的持卡人。只想看某几张卡,就展开这个人,只勾那几张。\n'
                   '所选账户之间的互转会单独标出,不算整组的收入、支出。')
        t.setWordWrap(True)
        t.setStyleSheet(f'color:{TEXT_SEC};')
        lay.addWidget(t)
        r = QHBoxLayout()
        r.addWidget(QLabel('已保存的组合'))
        self.cmb = QComboBox()
        self.cmb.setToolTip('选一个以前保存的组合,可以改了再保存')
        self.cmb.addItem('(新的组合)', '')
        for n in self.groups:
            self.cmb.addItem(n, n)
        self.cmb.currentIndexChanged.connect(lambda _i: self._load_group())
        r.addWidget(self.cmb, 1)
        self.btn_del = QPushButton('删除这个组合')
        self.btn_del.setToolTip('删掉保存的组合和它的流水总表,各人的流水不动')
        self.btn_del.clicked.connect(self._delete)
        r.addWidget(self.btn_del)
        lay.addLayout(r)
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText('搜索姓名、账号')
        self.txt_search.textChanged.connect(self._filter)
        lay.addWidget(self.txt_search)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(['人员 / 账户', '笔数', '资料里的关系'])
        self.tree.setColumnWidth(0, 380)
        self.tree.itemChanged.connect(lambda *_a: self._changed())
        for folder, name, accts, hint in people:
            top = QTreeWidgetItem(self.tree, [folder, f'{sum(int(a["count"] or 0) for a in accts):,}', hint])
            top.setData(0, Qt.UserRole, folder)
            top.setToolTip(2, hint)
            top.setFlags(top.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            for a in accts:
                it = QTreeWidgetItem(top, [' '.join(x for x in (a['bank'], a['card'] or a['account'], a.get('name') if a.get('name') != name else '')
                                                    if x), f'{int(a["count"] or 0):,}', ''])
                it.setData(0, Qt.UserRole, a['account'] or a['card'])
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Unchecked)
            top.setCheckState(0, Qt.Unchecked)
        lay.addWidget(self.tree, 1)
        r = QHBoxLayout()
        r.addWidget(QLabel('组合名称'))
        self.txt_name = QLineEdit()
        self.txt_name.setPlaceholderText('不填就用第一个人的名字加人数')
        r.addWidget(self.txt_name, 1)
        lay.addLayout(r)
        self.lbl = QLabel('')
        lay.addWidget(self.lbl)
        r = QHBoxLayout()
        r.addStretch()
        b = QPushButton('取消')
        b.clicked.connect(self.reject)
        r.addWidget(b)
        self.btn_ok = QPushButton('保存并查看')
        self.btn_ok.setDefault(True)
        self.btn_ok.setToolTip('保存这个组合,在「流水查看」里显示,并生成《流水总表_组合名.xlsx》')
        self.btn_ok.clicked.connect(self._ok)
        r.addWidget(self.btn_ok)
        lay.addLayout(r)
        i = self.cmb.findData(current) if current else -1
        if i > 0:
            self.cmb.setCurrentIndex(i)
        self._load_group()

    def _tops(self):
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def _load_group(self):
        from .flow_tags import norm
        name = self.cmb.currentData() or ''
        self.btn_del.setEnabled(bool(name))
        want = {m['folder']: {norm(a) for a in m['accounts']} for m in self.groups[name]['members']} if name else {}
        accts = {f: a for f, _n, a, _h in self.people}
        self._filling = True
        for top in self._tops():
            f = top.data(0, Qt.UserRole)
            for j in range(top.childCount()):
                a = accts[f][j]
                on = f in want and (not want[f] or bool({norm(a['account']), norm(a['card'])} & want[f]))
                top.child(j).setCheckState(0, Qt.Checked if on else Qt.Unchecked)
            if not top.childCount():
                top.setCheckState(0, Qt.Checked if f in want else Qt.Unchecked)
            top.setExpanded(f in want and bool(want[f]))
        self._filling = False
        self.txt_name.setText(name)
        self._changed()

    def _filter(self, text):
        t = text.strip().lower()
        for top in self._tops():
            hit = not t or t in ' '.join([top.text(0), top.text(2)] + [top.child(j).text(0) for j in range(top.childCount())]).lower()
            top.setHidden(not hit)

    def members(self):
        out = []
        for top in self._tops():
            if top.checkState(0) == Qt.Unchecked:
                continue
            kids = [top.child(j) for j in range(top.childCount())]
            on = [k.data(0, Qt.UserRole) for k in kids if k.checkState(0) == Qt.Checked]
            out.append({'folder': top.data(0, Qt.UserRole), 'accounts': [] if len(on) == len(kids) else on})
        return out

    def _changed(self):
        if self._filling:
            return
        ms = self.members()
        part = sum(1 for m in ms if m['accounts'])
        self.lbl.setText(f'已选 {len(ms)} 个人' + (f',其中 {part} 个人只选了部分账户' if part else '') if ms else '还没勾选')
        self.btn_ok.setEnabled(bool(ms))

    def _ok(self):
        ms = self.members()
        names = {f: n for f, n, _a, _h in self.people}
        name = self.txt_name.text().strip()
        if not name:
            name = names[ms[0]['folder']] + (f'等{len(ms)}人' if len(ms) > 1 else '部分账户' if ms[0]['accounts'] else '')
        from .flow_book import safe_name
        same = next((n for n in self.groups if safe_name(n).lower() == safe_name(name).lower()), '')
        if same and same != self.cmb.currentData() and QMessageBox.question(
                self, '选几个人一起看', f'已经有叫「{same}」的组合,换成现在选的吗?') != QMessageBox.Yes:
            return
        self.result_group = {'name': same or name, 'members': ms}
        self.accept()

    def _delete(self):
        n = self.cmb.currentData()
        if n and QMessageBox.question(self, '删除组合', f'删掉组合「{n}」和它的流水总表吗?各人的流水不受影响。') == QMessageBox.Yes:
            self.deleted = n
            self.accept()
