# -*- coding: utf-8 -*-
"""「流水查看」「人员信息」两页:只看,不改动任何文件。

流水查看:选人 → 他名下全部流水逐笔列出(跨文件去重),可按账户、日期、收付、关键字筛;
右边是粗筛提示(大额存取现、和不常往来个人的大额转账、节日前后给个人的转账、大额消费),点一下只看这类。
人员信息:归档库里的人员 / 企业列表,选一个看基本信息(各银行登记的手机号、住址、单位……)、
名下账户和逐条登记。数据和《人员信息表.xlsx》《账户汇总》同一套,读流水用识别缓存。
"""

import os
import threading
from decimal import Decimal

from PySide6.QtCore import Qt, QAbstractTableModel, QModelIndex, QDate
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QLineEdit, QPushButton,
                               QTableView, QCheckBox, QDateEdit, QFrame, QSplitter, QListWidget, QListWidgetItem,
                               QAbstractItemView, QHeaderView, QTextBrowser, QScrollArea)

from .gui_style import TEXT_SEC, CARD_BG, BORDER
from .gui_mapping import MappingDialog


def _money(v):
    if v is None or v == '':
        return ''
    try:
        return f'{Decimal(v):,.2f}'
    except Exception:
        return str(v)


class RecordModel(QAbstractTableModel):
    """逐笔交易表(几十万行也不卡:只画看得见的行)。"""
    COLS = [('date', '日期'), ('time', '时间'), ('bank', '银行'), ('own', '本方账号 / 卡号'), ('dir', '收付'),
            ('amount', '金额'), ('balance', '余额'), ('counterpart', '对方户名'), ('cp_account', '对方账号'),
            ('remark', '摘要 / 类型'), ('flag', '粗筛提示'), ('file', '来源文件'), ('row', '行号')]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.COLS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.COLS[section][1]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        d = self.rows[index.row()]
        key = self.COLS[index.column()][0]
        if role == Qt.DisplayRole:
            v = d.get(key)
            if key == 'amount':
                return _money(abs(v))
            if key == 'balance':
                return _money(v)
            return '' if v is None else str(v)
        if role == Qt.TextAlignmentRole and key in ('amount', 'balance', 'row'):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and key in ('amount', 'dir'):
            return QColor('#15803D') if d['amount'] > 0 else QColor('#B91C1C')
        if role == Qt.BackgroundRole and d.get('flag'):
            return QColor('#FEF3C7')
        if role == Qt.ToolTipRole:
            if d.get('why'):
                return f'{d["flag"]}:{d["why"]}'
            if key == 'file':
                return d.get('path') or ''
        return None

    def sort(self, column, order=Qt.AscendingOrder):
        key = self.COLS[column][0]
        rev = order == Qt.DescendingOrder

        def k(d):
            v = d.get(key)
            if key == 'amount':
                return abs(v)
            if key == 'balance':
                return v if v is not None else Decimal('-1e30')
            if key == 'row':
                return int(v) if str(v).isdigit() else 0
            if key == 'date':
                return (d['date'], d['time'])
            return '' if v is None else str(v)
        self.layoutAboutToBeChanged.emit()
        self.rows.sort(key=k, reverse=rev)
        self.layoutChanged.emit()


class ViewerMixin:
    """MainWindow 的「流水查看」「人员信息」页。"""

    # ---------- 流水查看 ----------

    def _build_flow_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        r = QHBoxLayout()
        r.setSpacing(6)
        r.addWidget(QLabel('人员 / 企业'))
        self.cmb_fv_person = QComboBox()
        self.cmb_fv_person.setMinimumContentsLength(14)
        self.cmb_fv_person.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_fv_person.setToolTip('归档库里有「银行流水」的人员 / 企业')
        self.cmb_fv_person.currentIndexChanged.connect(lambda _i: self._fv_load())
        r.addWidget(self.cmb_fv_person, 2)
        r.addWidget(QLabel('账户'))
        self.cmb_fv_acct = QComboBox()
        self.cmb_fv_acct.setMinimumContentsLength(12)
        self.cmb_fv_acct.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_fv_acct.setToolTip('只看某一个账户 / 卡的流水')
        self.cmb_fv_acct.currentIndexChanged.connect(lambda _i: self._fv_apply())
        r.addWidget(self.cmb_fv_acct, 2)
        self.cmb_fv_dir = QComboBox()
        self.cmb_fv_dir.setToolTip('只看收入、只看支出,或都看')
        for t in ('收入和支出', '收入', '支出'):
            self.cmb_fv_dir.addItem(t)
        self.cmb_fv_dir.currentIndexChanged.connect(lambda _i: self._fv_apply())
        r.addWidget(self.cmb_fv_dir)
        b = QPushButton('↻ 重新读取')
        b.setToolTip('流水文件有新增、改动时重新读(读过的文件用缓存,很快)')
        b.clicked.connect(lambda: self._fv_people(reload=True))
        r.addWidget(b)
        lay.addLayout(r)
        r = QHBoxLayout()
        r.setSpacing(6)
        self.ck_fv_date = QCheckBox('只看这段时间')
        self.ck_fv_date.setToolTip('勾上后只看两个日期之间(含当天)的交易;不勾不限时间')
        self.ck_fv_date.toggled.connect(lambda _v: self._fv_apply())
        r.addWidget(self.ck_fv_date)
        self.de_fv_from, self.de_fv_to = QDateEdit(), QDateEdit()
        for e, d0 in ((self.de_fv_from, QDate.currentDate().addYears(-3)), (self.de_fv_to, QDate.currentDate())):
            e.setCalendarPopup(True)
            e.setDisplayFormat('yyyy-MM-dd')
            e.setDate(d0)
            e.setEnabled(False)
            e.dateChanged.connect(lambda _d: self._fv_apply())
            self.ck_fv_date.toggled.connect(e.setEnabled)
            r.addWidget(e)
        self.txt_fv_search = QLineEdit()
        self.txt_fv_search.setPlaceholderText('搜索:对方户名、账号、摘要、金额、文件名')
        self.txt_fv_search.textChanged.connect(lambda _t: self._fv_apply())
        r.addWidget(self.txt_fv_search, 1)
        lay.addLayout(r)
        self.lbl_fv_sum = QLabel('')
        self.lbl_fv_sum.setTextFormat(Qt.RichText)
        self.lbl_fv_sum.setWordWrap(True)
        lay.addWidget(self.lbl_fv_sum)

        sp = QSplitter(Qt.Horizontal)
        self.tbl_fv = QTableView()
        self.fv_model = RecordModel(self.tbl_fv)
        self.tbl_fv.setModel(self.fv_model)
        self.tbl_fv.setSortingEnabled(True)
        self.tbl_fv.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_fv.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_fv.setAlternatingRowColors(True)
        self.tbl_fv.verticalHeader().setDefaultSectionSize(24)
        self.tbl_fv.verticalHeader().setVisible(False)
        self.tbl_fv.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.tbl_fv.horizontalHeader().setStretchLastSection(True)
        self.tbl_fv.doubleClicked.connect(self._fv_open_row)
        self.tbl_fv.setToolTip('双击一行打开它所在的流水文件')
        sp.addWidget(self.tbl_fv)

        side = QFrame()
        side.setObjectName('fvSide')
        side.setStyleSheet(f'QFrame#fvSide{{background:{CARD_BG};border:1px solid {BORDER};border-radius:8px;}}'
                           'QFrame#fvSide QLabel{border:none;background:transparent;}')
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 8, 10, 8)
        t = QLabel('<b>粗筛提示</b>')
        t.setTextFormat(Qt.RichText)
        sl.addWidget(t)
        h = QLabel('和账户汇总表「可疑交易」页同一套规则(门槛在「设置 → 高级设置」里改),只是粗筛;点一类只看这类,深入分析请用 Case Intel。')
        h.setWordWrap(True)
        h.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        sl.addWidget(h)
        self._fv_flag_btns = {}
        from .suspicious import KINDS
        for k in KINDS:
            b = QPushButton(k)
            b.setCheckable(True)
            b.setStyleSheet('text-align:left;')
            b.setToolTip(f'只看「{k}」这类;括号里是笔数。再点「显示全部」恢复')
            b.clicked.connect(lambda _c=False, k=k: self._fv_flag(k))
            sl.addWidget(b)
            self._fv_flag_btns[k] = b
        b = QPushButton('显示全部')
        b.setToolTip('取消粗筛提示的筛选,显示全部交易(账户、日期、收付、搜索的筛选照旧)')
        b.clicked.connect(lambda: self._fv_flag(''))
        sl.addWidget(b)
        sl.addSpacing(8)
        self.btn_fv_summary = QPushButton('📊 打开账户汇总表')
        self.btn_fv_summary.setToolTip('打开这个人「银行流水」里的《账户汇总》表')
        self.btn_fv_summary.clicked.connect(self._fv_open_summary)
        sl.addWidget(self.btn_fv_summary)
        self.btn_fv_file = QPushButton('📄 打开所选流水文件')
        self.btn_fv_file.setToolTip('打开所选交易所在的流水文件(双击表格里的一行也可以)')
        self.btn_fv_file.clicked.connect(lambda: self._fv_open_row(self.tbl_fv.currentIndex()))
        sl.addWidget(self.btn_fv_file)
        self.btn_fv_fix = QPushButton('🛠 纠正认列…')
        self.btn_fv_fix.setToolTip('所选交易所在的流水认错了列(日期 / 金额 / 收支方向 / 对方……)时,手动对应一次,'
                                   '存成模板:以后表头一样的流水都照它认(没选交易时让你挑一个文件,'
                                   '整份没认出来的流水也可以)')
        self.btn_fv_fix.clicked.connect(self._fv_fix_mapping)
        sl.addWidget(self.btn_fv_fix)
        sl.addStretch()
        sa = QScrollArea()                          # 窗口矮时右栏可滚动,不压扁说明文字
        sa.setWidget(side)
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setMinimumWidth(200)
        sp.addWidget(sa)
        sp.setStretchFactor(0, 1)
        sp.setStretchFactor(1, 0)
        sp.setSizes([800, 220])
        lay.addWidget(sp, 1)
        self._fv_data = None
        self._fv_flag_on = ''
        self._fv_seq = 0
        self._fv_lib = None
        return page

    def _fv_people(self, reload=False):
        """进入流水查看页:按当前归档库列人(归档库换了才重列)。"""
        from . import flow_view as FV
        lib = self.txt_lib.text().strip()
        if not reload and lib == self._fv_lib and self.cmb_fv_person.count():
            return
        self._fv_lib = lib
        cur = self.cmb_fv_person.currentData()
        self.cmb_fv_person.blockSignals(True)
        self.cmb_fv_person.clear()
        for n in FV.people_with_flows(lib) if lib else []:
            self.cmb_fv_person.addItem(n, os.path.join(lib, n))
        if cur:
            i = self.cmb_fv_person.findData(cur)
            if i >= 0:
                self.cmb_fv_person.setCurrentIndex(i)
        self.cmb_fv_person.blockSignals(False)
        if not self.cmb_fv_person.count():
            self._fv_data = None
            self.fv_model.set_rows([])
            self.lbl_fv_sum.setText('归档库里还没有带「银行流水」的人员。先在「材料归档」页归档一批银行反馈,'
                                    '或在工作台「更换…」选以前的归档库。' if lib else '还没选归档库。')
            return
        self._fv_load()

    def _fv_load(self):
        d = self.cmb_fv_person.currentData()
        if not d:
            return
        from . import flow_view as FV
        self._fv_seq += 1
        seq = self._fv_seq
        self.lbl_fv_sum.setText(f'正在读取「{os.path.basename(d)}」的流水……(读过的文件用缓存,第一次会慢一些)')
        self.fv_model.set_rows([])

        def work():
            try:
                data = FV.load_person(d)
                err = ''
            except Exception as e:  # noqa: BLE001
                data, err = None, str(e)
            self._ui_call(lambda: self._fv_loaded(seq, data, err))

        threading.Thread(target=work, daemon=True).start()

    def _fv_loaded(self, seq, data, err):
        if seq != self._fv_seq:
            return
        if err or data is None:
            self.lbl_fv_sum.setText(f'<span style="color:#B91C1C;">读取失败:{err}</span>')
            return
        self._fv_data = data
        self.cmb_fv_acct.blockSignals(True)
        self.cmb_fv_acct.clear()
        self.cmb_fv_acct.addItem('全部账户', '')
        seen = set()
        for a in data['accounts']:
            n = a.get('account') or a.get('card')
            if not n or n in seen or a.get('status') != '有流水':
                continue
            seen.add(n)
            self.cmb_fv_acct.addItem(f'{a.get("bank") or "?"} {n}({a.get("count", 0)} 笔)', n)
        self.cmb_fv_acct.blockSignals(False)
        for k, b in self._fv_flag_btns.items():
            b.setText(f'{k}({data["sus_counts"].get(k, 0)})')
            b.setEnabled(bool(data['sus_counts'].get(k)))
        self._fv_flag_on = ''
        self._fv_apply()
        self.tbl_fv.resizeColumnsToContents()
        for c in range(self.fv_model.columnCount()):
            if self.tbl_fv.columnWidth(c) > 260:
                self.tbl_fv.setColumnWidth(c, 260)

    def _fv_flag(self, k):
        self._fv_flag_on = k
        for kk, b in self._fv_flag_btns.items():
            b.setChecked(kk == k)
        self._fv_apply()

    def _fv_apply(self):
        from . import flow_view as FV
        data = getattr(self, '_fv_data', None)
        if not data:
            return
        own = self.cmb_fv_acct.currentData() or ''
        df = dt = ''
        if self.ck_fv_date.isChecked():
            df = self.de_fv_from.date().toString('yyyy-MM-dd')
            dt = self.de_fv_to.date().toString('yyyy-MM-dd')
        direction = {1: '收入', 2: '支出'}.get(self.cmb_fv_dir.currentIndex(), '')
        rows = FV.filter_records(data['records'], own, df, dt, direction, self.txt_fv_search.text(),
                                 self._fv_flag_on)
        self.fv_model.set_rows(rows)
        t = FV.totals(rows)
        all_n = len(data['records'])
        flt = ' (已筛选,共 {:,} 笔)'.format(all_n) if len(rows) != all_n else ''
        self.lbl_fv_sum.setText(
            f'<b>{data["name"]}</b> · {t["n"]:,} 笔{flt} · '
            f'<span style="color:#15803D;">收入 {t["n_in"]:,} 笔 {_money(t["in"])}</span> · '
            f'<span style="color:#B91C1C;">支出 {t["n_out"]:,} 笔 {_money(t["out"])}</span> · '
            f'净额 {_money(t["net"])}'
            f'<span style="color:{TEXT_SEC};">  (多份流水时间段重叠的,重叠的交易只算一次;理财买进赎回也照常列出)</span>')

    def _fv_open_row(self, index):
        if not index or not index.isValid():
            return
        d = self.fv_model.rows[index.row()]
        if d.get('path'):
            self._open_path(d['path'])

    def _fv_open_summary(self):
        d = self.cmb_fv_person.currentData()
        if not d:
            return
        flow = os.path.join(d, '银行流水')
        try:
            fs = [f for f in os.listdir(flow) if f.startswith('账户汇总_') and f.endswith('.xlsx')]
        except OSError:
            fs = []
        if fs:
            self._open_path(os.path.join(flow, fs[0]))
        else:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, '账户汇总表', '这个人还没有账户汇总表。'
                                    '在「材料归档」页右边点「🏦 清洗银行流水」,或「🩺 体检 / 补做」补做。')

    # ---------- 纠正认列(列映射模板) ----------

    def _fv_fix_mapping(self, path=None):
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        if not path:
            idx = self.tbl_fv.currentIndex()
            if idx.isValid():
                path = self.fv_model.rows[idx.row()].get('path')
        if not path:
            d = self.cmb_fv_person.currentData() or self.txt_lib.text().strip()
            start = os.path.join(d, '银行流水') if d and os.path.isdir(os.path.join(d, '银行流水')) else (d or '')
            path, _f = QFileDialog.getOpenFileName(self, '选要纠正认列的流水文件', start,
                                                   '表格 (*.xlsx *.xls *.csv *.txt *.htm *.html *.et);;所有文件 (*)')
        if not path:
            return
        from . import accounts as A
        b = A._read(path)
        if b is None:
            QMessageBox.information(self, '纠正认列', '读不了这个文件(打不开或太大)。')
            return
        try:
            b = A._strip_generated(b)
        except Exception:
            pass
        dlg = MappingDialog(self, path, b)
        if dlg.headers is None:
            return
        dlg.exec()
        if dlg.saved:
            person = _person_dir_of(path, self.txt_lib.text().strip())
            if person and QMessageBox.question(
                    self, '纠正认列', f'模板已保存。现在按新认法重新生成「{os.path.basename(person)}」的账户汇总表吗?'
                    '(流水文件里的整理页、透视表下次清洗时更新)') == QMessageBox.Yes:
                self._fv_rebuild(person)
            elif self.cmb_fv_person.currentData():
                self._fv_load()

    def _fv_rebuild(self, person):
        from . import accounts as A
        self.lbl_fv_sum.setText(f'正在按新认法重新汇总「{os.path.basename(person)}」……')

        def work():
            try:
                A.build(person, summary=True, tidy=False, log=lambda *_a: None)
            except Exception as e:  # noqa: BLE001
                self._log(f'重新汇总失败:{e}')
            self._ui_call(self._fv_load)

        threading.Thread(target=work, daemon=True).start()

    # ---------- 人员信息 ----------

    def _build_info_page(self):
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        left = QFrame()
        left.setObjectName('ipLeft')
        left.setStyleSheet(f'QFrame#ipLeft{{background:{CARD_BG};border:1px solid {BORDER};border-radius:8px;}}')
        ll = QVBoxLayout(left)
        ll.setContentsMargins(8, 8, 8, 8)
        self.txt_ip_search = QLineEdit()
        self.txt_ip_search.setPlaceholderText('搜索姓名、证号、手机号')
        self.txt_ip_search.textChanged.connect(lambda _t: self._ip_fill_list())
        ll.addWidget(self.txt_ip_search)
        self.lst_ip = QListWidget()
        self.lst_ip.currentItemChanged.connect(lambda _a, _b: self._ip_show())
        ll.addWidget(self.lst_ip, 1)
        b = QPushButton('↻ 重新读取')
        b.setToolTip('按归档库现在的文件重新读(读过的表格用缓存)')
        b.clicked.connect(lambda: self._ip_load(force=True))
        ll.addWidget(b)
        left.setMinimumWidth(200)
        left.setMaximumWidth(300)
        lay.addWidget(left)

        right = QVBoxLayout()
        right.setSpacing(6)
        self.lbl_ip_status = QLabel('')
        self.lbl_ip_status.setWordWrap(True)
        self.lbl_ip_status.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        right.addWidget(self.lbl_ip_status)
        self.txt_ip_info = QTextBrowser()
        self.txt_ip_info.setOpenExternalLinks(False)
        self.txt_ip_info.setStyleSheet(f'QTextBrowser{{background:{CARD_BG};border:1px solid {BORDER};'
                                       'border-radius:8px;padding:6px;}')
        right.addWidget(self.txt_ip_info, 3)
        t = QLabel('<b>名下账户</b>(有流水的来自流水,其余来自开户信息)')
        t.setTextFormat(Qt.RichText)
        right.addWidget(t)
        self.tbl_ip_acct = QTableView()
        self.ip_acct_model = _ListModel(['银行', '账号', '卡号', '情况', '起止日期', '笔数', '收入', '支出', '当前余额'],
                                        self.tbl_ip_acct)
        self.tbl_ip_acct.setModel(self.ip_acct_model)
        self.tbl_ip_acct.verticalHeader().setVisible(False)
        self.tbl_ip_acct.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_ip_acct.horizontalHeader().setStretchLastSection(True)
        right.addWidget(self.tbl_ip_acct, 2)
        r = QHBoxLayout()
        b = QPushButton('📒 打开人员信息表')
        b.setToolTip('打开归档库里的《人员信息表.xlsx》(全部人员,含逐条明细和号码反查)')
        b.clicked.connect(self._ip_open_xlsx)
        r.addWidget(b)
        b = QPushButton('📂 打开这个人的文件夹')
        b.setToolTip('在资源管理器里打开所选人员的文件夹')
        b.clicked.connect(self._ip_open_folder)
        r.addWidget(b)
        b = QPushButton('💳 看他的流水')
        b.setToolTip('转到「流水查看」页,选中这个人')
        b.clicked.connect(self._ip_goto_flows)
        r.addWidget(b)
        r.addStretch()
        right.addLayout(r)
        lay.addLayout(right, 1)
        self._ip_rows = []
        self._ip_recs = {}
        self._ip_lib = None
        self._ip_seq = 0
        return page

    def _ip_load(self, force=False):
        lib = self.txt_lib.text().strip()
        if not force and lib == self._ip_lib:
            return
        self._ip_lib = lib
        self.lst_ip.clear()
        self.txt_ip_info.clear()
        self.ip_acct_model.set_rows([])
        if not lib or not os.path.isdir(lib):
            self.lbl_ip_status.setText('还没选归档库。')
            return
        self.lbl_ip_status.setText('正在读取各人的开户信息和登记表……')
        self._ip_seq += 1
        seq = self._ip_seq

        def work():
            from . import info_extract as IE
            try:
                recs = IE.collect(lib, log=lambda *_a: None)
                rows, _rev = IE.summarize(recs)
                by = {}
                for r in (r for r in recs if not r.get('thin')):
                    by.setdefault(IE._who(r), []).append(r)
                err = ''
            except Exception as e:  # noqa: BLE001
                rows, by, err = [], {}, str(e)
            self._ui_call(lambda: self._ip_loaded(seq, rows, by, err))

        threading.Thread(target=work, daemon=True).start()

    def _ip_loaded(self, seq, rows, by, err):
        if seq != self._ip_seq:
            return
        if err:
            self.lbl_ip_status.setText(f'读取失败:{err}')
            return
        self._ip_rows = rows
        self._ip_recs = by
        # 归档库里有文件夹、但没读到登记信息的人也列出来(只有流水 / 其他材料)
        from .library import Library, SPECIAL_FOLDERS
        have = {r[0] for r in rows}
        try:
            for n in sorted(Library(self._ip_lib).existing):
                if n not in have and n not in SPECIAL_FOLDERS:
                    self._ip_rows.append([n, '人员 / 企业'] + [''] * 16)
        except Exception:
            pass
        n_own = sum(1 for r in self._ip_rows if not str(r[1]).startswith('关联'))
        self.lbl_ip_status.setText(f'{n_own} 个人员 / 企业,{len(self._ip_rows) - n_own} 个关联人(在别人材料里出现的家属、'
                                   '法定代表人、联系人等)。信息以登记时为准,可能已经过时。')
        self._ip_fill_list()

    def _ip_fill_list(self):
        t = self.txt_ip_search.text().strip().lower()
        cur = self.lst_ip.currentItem().data(Qt.UserRole) if self.lst_ip.currentItem() else None
        self.lst_ip.blockSignals(True)
        self.lst_ip.clear()
        for i, r in enumerate(self._ip_rows):
            if t and t not in ' '.join(str(x) for x in r).lower():
                continue
            rel = str(r[1]).startswith('关联')
            it = QListWidgetItem(('  ↳ ' if rel else '') + str(r[0]))
            it.setData(Qt.UserRole, i)
            if rel:
                it.setForeground(QColor('#64748B'))
            self.lst_ip.addItem(it)
            if i == cur:
                self.lst_ip.setCurrentItem(it)
        self.lst_ip.blockSignals(False)
        if self.lst_ip.currentItem() is None and self.lst_ip.count():
            self.lst_ip.setCurrentRow(0)
        else:
            self._ip_show()

    def _ip_current(self):
        it = self.lst_ip.currentItem()
        if it is None:
            return None
        return self._ip_rows[it.data(Qt.UserRole)]

    def _ip_show(self):
        from .info_extract import HEAD_SUM
        r = self._ip_current()
        if r is None:
            self.txt_ip_info.clear()
            self.ip_acct_model.set_rows([])
            return
        import html
        rows = ''.join(
            f'<tr><td style="color:{TEXT_SEC};padding:2px 10px 2px 0;white-space:nowrap;">{html.escape(h)}</td>'
            f'<td style="padding:2px 0;">{html.escape(str(v)).replace(chr(10), "<br>")}</td></tr>'
            for h, v in zip(HEAD_SUM, r) if str(v).strip())
        recs = self._ip_recs.get(r[0]) or []
        src = ''
        if recs:
            src = (f'<p style="color:{TEXT_SEC};">共 {len(recs)} 条登记,来自:'
                   + html.escape('、'.join(sorted({os.path.basename(x.get("file") or "") for x in recs})[:8]))
                   + ('……' if len(recs) > 8 else '') + '</p>')
        self.txt_ip_info.setHtml(f'<h3 style="margin:2px 0 6px 0;">{html.escape(str(r[0]))}</h3>'
                                 f'<table>{rows}</table>{src}')
        self._ip_accounts(r[0])

    def _ip_accounts(self, who):
        lib = self._ip_lib or ''
        d = os.path.join(lib, who)
        self.ip_acct_model.set_rows([])
        if not os.path.isdir(os.path.join(d, '银行流水')):
            return
        self._ip_seq += 1
        seq = self._ip_seq

        def work():
            from . import accounts as A
            try:
                r = A.summarize(A.flow_files(os.path.join(d, A.FLOW_SUB)), who_name=who.split('_')[0])
                rows = [[a.get('bank', ''), a.get('account', ''), a.get('card', ''), a.get('status', ''),
                         f'{a.get("first", "")} ~ {a.get("last", "")}' if a.get('first') else '',
                         a.get('count', '') or '', _money(a.get('in')), _money(a.get('out')),
                         _money(a.get('balance'))] for a in r['accounts']]
            except Exception:  # noqa: BLE001
                rows = []
            self._ui_call(lambda: seq == self._ip_seq and self._ip_set_accounts(rows))

        threading.Thread(target=work, daemon=True).start()

    def _ip_set_accounts(self, rows):
        self.ip_acct_model.set_rows(rows)
        self.tbl_ip_acct.resizeColumnsToContents()

    def _ip_open_xlsx(self):
        from .info_extract import OUT_NAME
        f = os.path.join(self._ip_lib or '', OUT_NAME)
        if os.path.isfile(f):
            self._open_path(f)
        else:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, '人员信息表', '归档库里还没有《人员信息表.xlsx》。'
                                    '归档时会自动生成,也可以在「🩺 体检 / 补做」里单独重做。')

    def _ip_open_folder(self):
        r = self._ip_current()
        if r is None:
            return
        d = os.path.join(self._ip_lib or '', str(r[0]))
        self._open_path(d if os.path.isdir(d) else (self._ip_lib or ''))

    def _ip_goto_flows(self):
        r = self._ip_current()
        if r is None:
            return
        self._goto_page(3)
        i = self.cmb_fv_person.findText(str(r[0]))
        if i >= 0:
            self.cmb_fv_person.setCurrentIndex(i)


class _ListModel(QAbstractTableModel):
    def __init__(self, heads, parent=None):
        super().__init__(parent)
        self.heads, self.rows = heads, []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.heads)

    def headerData(self, s, o, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and o == Qt.Horizontal:
            return self.heads[s]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and index.isValid():
            return str(self.rows[index.row()][index.column()])
        return None


def _person_dir_of(path, lib):
    """流水文件所在的人员文件夹(归档库/某人/银行流水/…);不在归档库里返回 ''。"""
    if not lib:
        return ''
    lib = os.path.normcase(os.path.abspath(lib))
    p = os.path.abspath(path)
    parts = []
    while True:
        parent = os.path.dirname(p)
        if parent == p:
            return ''
        if os.path.normcase(parent) == lib:
            return p if parts and parts[-1] == '银行流水' else ''
        parts.append(os.path.basename(p))
        p = parent
