# -*- coding: utf-8 -*-
"""「纠正认列」对话框:某份流水自动认错了列,手动对应一次,存成模板,以后同样表头的流水都照它认。

左边每一列一行:原表列名、前几行的样例、认成什么(下拉选);下面选金额方向(自动 / 照原样 / 取反)。
「试一下」按现在的选法重新识别,显示认出几笔、收支合计、余额对得上几笔;满意再「保存为模板」。
"""

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QHeaderView, QMessageBox, QAbstractItemView)

from .gui_style import TEXT_SEC

SIGNS = [('auto', '自动(按方向列 / 正负号 / 余额判断)'), ('as_is', '照原样(正数收入、负数支出)'),
         ('flip', '取反(收支方向整体反过来)')]


def _money(v):
    try:
        return f'{v:,.2f}'
    except Exception:
        return str(v)


class MappingDialog(QDialog):
    def __init__(self, parent, path, raw):
        super().__init__(parent)
        from . import flow_templates as FT
        from .flowcore import statement_parser as SP
        self.path, self.raw, self.name = path, raw, os.path.basename(path)
        self.saved = False
        self.headers = None
        self.setWindowTitle(f'纠正认列 — {self.name}')
        self.resize(820, 620)
        try:
            res = FT.parse_raw(raw, self.name)
        except Exception as e:  # noqa: BLE001
            QMessageBox.information(parent, '纠正认列', f'这个文件读不出表格:{e}\n'
                                    '(扫描件、PDF、回函这类不是表格的文件没法纠正认列)')
            return
        self.res = res
        self.sheet = res.meta.get('sheet')
        self.headers = list(res.meta.get('headers') or [])
        self.sig = res.meta.get('signature') or ''
        mapping = res.meta.get('mapping') or {}
        samples = self._samples(SP, res)

        lay = QVBoxLayout(self)
        tpl = FT.load().get(self.sig)
        src = {'auto': '自动认的', 'template': '按已存的模板', 'manual': '手动指定的'}.get(
            res.meta.get('mapping_source'), '')
        top = QLabel(f'<b>{self.name}</b>　工作表「{self.sheet}」第 {res.meta.get("header_row")} 行是表头;'
                     f'现在的认法是{src}。<br>'
                     '把每一列对应到它实际的内容(不需要的选「不用」),点「试一下」看结果,对了再保存为模板。'
                     '模板按表头认:以后<b>表头一样</b>的流水(不管哪个人、哪个文件)都照它认。')
        top.setTextFormat(Qt.RichText)
        top.setWordWrap(True)
        lay.addWidget(top)

        self.tbl = QTableWidget(len(self.headers), 3)
        self.tbl.setHorizontalHeaderLabels(['原表列名', '前几行的内容', '认成'])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setSelectionMode(QAbstractItemView.NoSelection)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.combos = []
        fields = [('', '不用')] + [(k, v[0]) for k, v in SP.FIELDS.items()]
        for i, h in enumerate(self.headers):
            it = QTableWidgetItem(h)
            it.setFlags(Qt.ItemIsEnabled)
            self.tbl.setItem(i, 0, it)
            sm = QTableWidgetItem(' | '.join(samples.get(i, [])))
            sm.setFlags(Qt.ItemIsEnabled)
            sm.setForeground(Qt.darkGray)
            self.tbl.setItem(i, 1, sm)
            cb = QComboBox()
            for k, label in fields:
                cb.addItem(label, k)
                if k:
                    cb.setItemData(cb.count() - 1, SP.FIELDS[k][2] or label, Qt.ToolTipRole)
            cb.setCurrentIndex(max(0, cb.findData(mapping.get(h, ''))))
            self.tbl.setCellWidget(i, 2, cb)
            self.combos.append(cb)
        lay.addWidget(self.tbl, 1)

        r = QHBoxLayout()
        r.addWidget(QLabel('金额方向:'))
        self.cmb_sign = QComboBox()
        for k, label in SIGNS:
            self.cmb_sign.addItem(label, k)
        cur_sign = (tpl or {}).get('sign') or 'auto'
        self.cmb_sign.setCurrentIndex(max(0, self.cmb_sign.findData(cur_sign)))
        r.addWidget(self.cmb_sign, 1)
        lay.addLayout(r)

        self.lbl_res = QLabel(self._describe(res))
        self.lbl_res.setWordWrap(True)
        self.lbl_res.setTextFormat(Qt.RichText)
        self.lbl_res.setStyleSheet(f'color:{TEXT_SEC};')
        lay.addWidget(self.lbl_res)

        br = QHBoxLayout()
        b = QPushButton('试一下')
        b.setToolTip('按现在的选法重新识别这份文件(不保存),看认出几笔、余额对得上几笔')
        b.clicked.connect(self._try)
        br.addWidget(b)
        self.btn_save = QPushButton('保存为模板')
        self.btn_save.setObjectName('btnRun')
        self.btn_save.setToolTip('以后表头和这份一样的流水都按这个认法(账户汇总、整理页、透视表、流水查看都用它)')
        self.btn_save.clicked.connect(self._save)
        br.addWidget(self.btn_save)
        self.btn_del = QPushButton('删除这个模板')
        self.btn_del.setToolTip('不再用模板,恢复自动认列')
        self.btn_del.setVisible(bool(tpl))
        self.btn_del.clicked.connect(self._delete)
        br.addWidget(self.btn_del)
        br.addStretch()
        b = QPushButton('关闭')
        b.clicked.connect(self.reject)
        br.addWidget(b)
        lay.addLayout(br)

    def _samples(self, SP, res):
        """表头下面前 3 行有内容的值,按列。"""
        out = {}
        try:
            sheets, _m = SP.read_sheets(self.raw, self.name)
            df = next((d for n, d in sheets if n == self.sheet), None)
            if df is None:
                return out
            hr = int(res.meta.get('header_row') or 1) - 1
            body = df.loc[[i for i in df.index if i > hr]].head(40)
            for _idx, row in body.iterrows():
                vals = list(row)
                for i in range(min(len(vals), len(self.headers))):
                    v = str(vals[i]).strip()
                    if v and len(out.setdefault(i, [])) < 3:
                        out[i].append(v[:24])
        except Exception:
            pass
        return out

    def _mapping(self):
        return {h: cb.currentData() or '' for h, cb in zip(self.headers, self.combos)}

    def _describe(self, res, err=''):
        if err:
            return f'<span style="color:#B91C1C;">认不出:{err}</span>'
        recs = res.records
        inc = sum((r['amount'] for r in recs if r['amount'] > 0), 0)
        out = -sum((r['amount'] for r in recs if r['amount'] < 0), 0)
        chk = res.meta.get('balance_check') or {}
        bal = (f';余额对得上 <b>{chk.get("consistent", 0)}/{chk["checked"]}</b>' if chk.get('checked') else
               ';没有余额列,没法核对')
        w = ';'.join(res.warnings[:2])
        return (f'认出 <b>{len(recs):,}</b> 笔:收入 {_money(inc)},支出 {_money(out)}{bal}。'
                + (f'<br>提示:{w}' if w else ''))

    def _try(self):
        from . import flow_templates as FT
        try:
            res = FT.parse_raw(self.raw, self.name, {'mapping': self._mapping(), 'sign': self.cmb_sign.currentData(),
                                                     'sheet': self.sheet})
            self.lbl_res.setText(self._describe(res))
            return res
        except Exception as e:  # noqa: BLE001
            self.lbl_res.setText(self._describe(None, str(e)))
            return None

    def _save(self):
        from . import flow_templates as FT
        m = self._mapping()
        if not any(f in ('tx_date',) for f in m.values()) or \
                not any(f in ('amount', 'amount_in', 'amount_out') for f in m.values()):
            QMessageBox.information(self, '纠正认列', '至少要有「交易日期」和一列金额(交易金额 / 收入 / 支出)。')
            return
        res = self._try()
        if res is None or not res.records:
            if QMessageBox.question(self, '纠正认列', '按这个认法一笔也认不出来,还要保存吗?') != QMessageBox.Yes:
                return
        FT.save(self.sig, m, self.cmb_sign.currentData(), name=self.name, headers=self.headers)
        self.saved = True
        self.btn_del.setVisible(True)
        self.accept()

    def _delete(self):
        from . import flow_templates as FT
        if QMessageBox.question(self, '纠正认列', '删除这个模板,以后这种表头的流水恢复自动认列?') != QMessageBox.Yes:
            return
        FT.delete(self.sig)
        self.saved = True
        self.accept()
