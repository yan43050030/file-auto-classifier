# -*- coding: utf-8 -*-
"""「流水查看」「人员信息」两页:只看,不改动任何文件。

流水查看:选人 → 他名下全部流水逐笔列出(跨文件去重),可按账户、日期、收付、关键字筛;
右边是粗筛提示(大额存取现、和不常往来个人的大额转账、节日前后给个人的转账、大额消费),点一下只看这类。
人员信息:归档库里的人员 / 企业列表,选一个看基本信息(各银行登记的手机号、住址、单位……)、
名下账户和逐条登记。数据和《人员信息表》《账户汇总》同一套,读流水用识别缓存。
"""

import os
import threading
from decimal import Decimal

from PySide6.QtCore import Qt, QAbstractTableModel, QModelIndex, QDate
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QLineEdit, QPushButton,
                               QTableView, QCheckBox, QDateEdit, QFrame, QSplitter, QListWidget, QListWidgetItem,
                               QAbstractItemView, QHeaderView, QTextBrowser, QScrollArea,
                               QTabWidget, QTableWidget, QTableWidgetItem, QDialog, QDialogButtonBox)

from . import layout
from .gui_style import TEXT_SEC, CARD_BG, BORDER
from .gui_mapping import MappingDialog


def _money(v):
    if v is None or v == '':
        return ''
    try:
        return f'{Decimal(v):,.2f}'
    except Exception:
        return str(v)


HOT = ('两份不一致', '可能是同一笔', '大额', '当天大额进出', '深夜', '存现', '取现')


GROUP = 'group:'                 # 「人员 / 企业」下拉里组合的标记


class RecordModel(QAbstractTableModel):
    """逐笔交易表(几十万行也不卡:只画看得见的行)。"""
    # 要紧的在前(和整理后的 Excel 同一个顺序)
    COLS = [('person', '人员'), ('own', '本方账号 / 卡号'), ('date', '日期'), ('time', '时间'), ('dir', '收付'),
            ('amount', '金额'), ('balance', '余额'), ('counterpart', '对方户名'), ('cp_account', '对方账号'),
            ('memo', '摘要 / 类型'), ('tags', '提示'), ('real', '实际对手'), ('seen', '资料对照'), ('flag', '粗筛提示'),
            ('bank', '银行'), ('cptype', '对方类型'), ('files', '来源文件'), ('row', '行号'), ('merged', '合并说明'), ('clash', '两份不一致')]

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
            if key == 'tags':
                return '、'.join(v or ())
            if key == 'amount':
                return _money(abs(v))
            if key == 'balance':
                return _money(v)
            return '' if v is None else str(v)
        if role == Qt.TextAlignmentRole and key in ('amount', 'balance', 'row'):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and key in ('amount', 'dir'):
            return QColor('#B91C1C') if d['amount'] > 0 else QColor('#15803D')
        if role == Qt.BackgroundRole:
            if d.get('flag'):
                return QColor('#FEF3C7')
            if key == 'seen' and d.get('seen'):
                return QColor('#DBEAFE')
            if key == 'clash' and d.get('clash'):
                return QColor('#FEE2E2')
            if key == 'tags' and any(t in HOT for t in d.get('tags') or ()):
                return QColor('#FFEDD5')
        if role == Qt.ToolTipRole:
            if d.get('why'):
                return f'{d["flag"]}:{d["why"]}'
            if key == 'files':
                return d.get('path') or ''
            if key == 'memo':                       # 列里放不下的,停一下看全
                return d.get('memo') or ''
            if key == 'seen' and d.get('seen'):
                return d['seen'] + '\n(按姓名、证件号、电话对上的;只凭姓名的不一定是同一个人)'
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
            if key == 'tags':
                return '、'.join(v or ())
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
        self.btn_fv_group = QPushButton('👥 选几个人一起看…')
        self.btn_fv_group.setToolTip('把一家人、本人和代持卡持卡人的流水放在一起看;也可以只选某几张卡。组合能保存,下次直接在「人员 / 企业」里选')
        self.btn_fv_group.clicked.connect(self._fv_group)
        r.addWidget(self.btn_fv_group)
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
        r = QHBoxLayout()
        r.setSpacing(6)
        from . import flow_tags as FT
        from .flow_view import SEEN
        from . import acctmerge as AM
        self.cmb_fv_cp, self.cmb_fv_period, self.cmb_fv_tag = QComboBox(), QComboBox(), QComboBox()
        for c, first, items, tip in (
                (self.cmb_fv_cp, '全部对手类型', (FT.PERSON, FT.ORG, FT.PAY, FT.BANK, FT.SELF, FT.OTHER, FT.NUM, FT.NONE),
                 '只看和个人的、和单位的、走支付平台的……'),
                (self.cmb_fv_period, '全部时段', FT.PERIODS, '只看某个时段的交易'),
                (self.cmb_fv_tag, '全部提示', ('大额', '当天大额进出', '存现', '取现', '深夜', '整万', SEEN, AM.CLASH_TAG, AM.MAYBE_TAG),
                 '只看带某种提示的;「对方在资料里出现过」指对方是同行人、亲属、股东这类,或与归档库里别的人同名')):
            c.addItem(first, '')
            for t in items:
                c.addItem(t, t)
            c.setToolTip(tip)
            c.currentIndexChanged.connect(lambda _i: self._fv_apply())
            r.addWidget(c, 1)
        self.ck_fv_out = QCheckBox('不看互转和理财往返')
        self.ck_fv_out.setToolTip('去掉本人账户之间(或所选的几个人之间)的互转、理财证券定期的买进赎回,只看对外的收支')
        self.ck_fv_out.toggled.connect(lambda _v: self._fv_apply())
        r.addWidget(self.ck_fv_out)
        b = QPushButton('清除筛选')
        b.setToolTip('账户、日期、收付、搜索、类型这些筛选全部还原')
        b.clicked.connect(self._fv_clear)
        r.addWidget(b)
        lay.addLayout(r)
        self.btn_fv_same = QPushButton('')
        self.btn_fv_same.setStyleSheet('text-align:left;background:#FEF3C7;border:1px solid #F59E0B;border-radius:6px;padding:4px 8px;')
        self.btn_fv_same.setToolTip('账号、卡号不全的几份流水,先各算各的。你确认是同一账户的才合并;确认过的以后不再问,也可以在这里改')
        self.btn_fv_same.clicked.connect(self._fv_same)
        self.btn_fv_same.setVisible(False)
        lay.addWidget(self.btn_fv_same)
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
        self.tbl_fv.selectionModel().currentRowChanged.connect(lambda i, _o: self._fv_show_row(i))
        self.fv_tabs = QTabWidget()
        self.fv_tabs.addTab(self.tbl_fv, '逐笔')
        self.fv_month, self.tbl_fv_month = self._list_table(FT.MONTH_HEAD, '按上面筛选后的交易算。双击一个月,只看这个月')
        self.tbl_fv_month.doubleClicked.connect(self._fv_pick_month)
        self.fv_tabs.addTab(self.tbl_fv_month, '按月收支')
        self.fv_cp, self.tbl_fv_cp = self._list_table(FT.CP_HEAD, '按上面筛选后的交易算,从大到小。双击一个对手,只看和他的往来')
        self.tbl_fv_cp.doubleClicked.connect(self._fv_pick_cp)
        self.fv_tabs.addTab(self.tbl_fv_cp, '对手合计')
        self.fv_tabs.currentChanged.connect(lambda _i: self._fv_tab())
        sp.addWidget(self.fv_tabs)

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
        self.lbl_fv_row = QLabel('点一笔交易,这里显示对方在资料里的情况。')
        self.lbl_fv_row.setTextFormat(Qt.RichText)
        self.lbl_fv_row.setWordWrap(True)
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
        t = QLabel('<b>所选交易的对方</b>')
        t.setTextFormat(Qt.RichText)
        sl.addWidget(t)
        sl.addWidget(self.lbl_fv_row)
        sl.addSpacing(8)
        self.btn_fv_info = QPushButton('🪪 看这个人的资料')
        self.btn_fv_info.setToolTip('转到「人员信息」页,看所选交易这个人的登记信息、关联人、财产、行程')
        self.btn_fv_info.clicked.connect(self._fv_goto_info)
        sl.addWidget(self.btn_fv_info)
        self.btn_fv_book = QPushButton('📑 打开流水总表')
        self.btn_fv_book.setToolTip('打开现在看的这个人(或这个组合)的《流水总表》;还没有就现在生成')
        self.btn_fv_book.clicked.connect(self._fv_open_book)
        sl.addWidget(self.btn_fv_book)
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
        self._prof = None
        self._prof_lock = threading.Lock()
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
        from . import flow_book as FB
        for g in FB.load_groups(lib) if lib else []:
            self.cmb_fv_person.addItem(f'👥 {g["name"]}', GROUP + g['name'])
        n_group = self.cmb_fv_person.count()
        for n in FV.people_with_flows(lib) if lib else []:
            self.cmb_fv_person.addItem(n, layout.dir_of(lib, n))
        if cur:
            i = self.cmb_fv_person.findData(cur)
            if i >= 0:
                self.cmb_fv_person.setCurrentIndex(i)
        elif n_group < self.cmb_fv_person.count():
            self.cmb_fv_person.setCurrentIndex(n_group)           # 默认先看第一个人,不是组合
        self.cmb_fv_person.blockSignals(False)
        if reload:
            with self._prof_lock:
                self._prof = None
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
        lib, group = self._fv_lib or '', d[len(GROUP):] if d.startswith(GROUP) else ''
        self.lbl_fv_sum.setText(f'正在读取「{group or os.path.basename(d)}」的流水……(读过的文件用缓存,第一次会慢一些)')
        self._fv_data = None
        self.fv_model.set_rows([])
        self.fv_month.set_rows([])
        self.fv_cp.set_rows([])

        def work():
            try:
                if group:
                    from . import flow_book as FB
                    g = next((g for g in FB.load_groups(lib) if g['name'] == group), None)
                    if g is None:
                        raise ValueError('这个组合已经删掉了')
                    data = FV.load_group(lib, g)
                else:
                    data = FV.load_person(d)
                err = ''
            except Exception as e:  # noqa: BLE001
                data, err = None, str(e)
            self._ui_call(lambda: self._fv_loaded(seq, data, err))
            if data is None or seq != self._fv_seq:
                return
            index = self._profile(lib)[2]                 # 资料读得慢,读好了再补上「资料对照」
            if index is not None:
                self._ui_call(lambda: self._fv_seen(seq, index))

        threading.Thread(target=work, daemon=True).start()

    def _fv_loaded(self, seq, data, err):
        if seq != self._fv_seq:
            return
        if err or data is None:
            self.lbl_fv_sum.setText(f'<span style="color:#B91C1C;">读取失败:{err}</span>')
            return
        self._fv_data = data
        n_ask, n_done = len(data.get('likely') or ()), len(data.get('decided') or ())
        self.btn_fv_same.setText(f'🔗 是不是同一账户:有 {n_ask} 对账号、卡号不全的账户等你确认,现在分开算。点这里看依据、确认' if n_ask
                                 else f'🔗 是不是同一账户:你确认过 {n_done} 对。点这里查看、更改')
        self.btn_fv_same.setStyleSheet('text-align:left;border-radius:6px;padding:4px 8px;'
                                       + ('background:#FEF3C7;border:1px solid #F59E0B;' if n_ask else ''))
        self.btn_fv_same.setVisible(bool(n_ask or n_done))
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
        group = bool(data.get('group'))
        self.btn_fv_summary.setEnabled(not group)
        self.tbl_fv.setColumnHidden([k for k, _t in RecordModel.COLS].index('person'), not group)
        for k, b in self._fv_flag_btns.items():
            b.setText(f'{k}({data["sus_counts"].get(k, 0)})')
            b.setEnabled(bool(data['sus_counts'].get(k)))
        self._fv_flag_on = ''
        self._fv_apply()
        self.tbl_fv.resizeColumnsToContents()
        for c in range(self.fv_model.columnCount()):
            if self.tbl_fv.columnWidth(c) > 260:
                self.tbl_fv.setColumnWidth(c, 260)

    def _fv_seen(self, seq, index):
        """资料读好了:对方在资料里出现过的标出来。"""
        data = self._fv_data
        if seq != self._fv_seq or not data:
            return
        from . import flow_tags as FT
        folder = os.path.basename(self.cmb_fv_person.currentData() or '')
        for x in data['records']:
            x['seen'] = FT.seen(index, x.get('folder') or folder, x) if x['cptype'] != FT.SELF else ''
        data['index'] = index
        if self.cmb_fv_tag.currentData():
            self._fv_apply()
        else:
            self.tbl_fv.viewport().update()
        self._fv_show_row(self.tbl_fv.currentIndex())

    def _fv_clear(self):
        for c in (self.cmb_fv_acct, self.cmb_fv_dir, self.cmb_fv_cp, self.cmb_fv_period, self.cmb_fv_tag):
            c.blockSignals(True)
            c.setCurrentIndex(0)
            c.blockSignals(False)
        for c in (self.ck_fv_date, self.ck_fv_out):
            c.setChecked(False)
        self.txt_fv_search.clear()
        self._fv_flag('')

    def _fv_tab(self):
        """「按月收支」「对手合计」切过去才算(几万笔要一会儿)。"""
        i = self.fv_tabs.currentIndex()
        if i == 0 or getattr(self, '_fv_tab_done', None) is None or i in self._fv_tab_done:
            return
        self._fv_tab_done.add(i)
        from . import flow_tags as FT
        recs = sorted(self.fv_model.rows, key=lambda x: (x['date'], x['time']))
        if i == 1:
            model, tbl, rows, money = self.fv_month, self.tbl_fv_month, FT.by_month(recs), FT.MONTH_MONEY
        else:
            several = bool((self._fv_data or {}).get('group'))
            model, tbl, money = self.fv_cp, self.tbl_fv_cp, FT.CP_MONEY
            rows = FT.by_counterpart(recs, (lambda x: f'{x["person"]} {x["own"]}') if several else None)
        model.set_rows([[_money(v) if j in money else '' if v is None else v for j, v in enumerate(r)] for r in rows])
        tbl.resizeColumnsToContents()
        for c in range(model.columnCount()):
            if tbl.columnWidth(c) > 260:
                tbl.setColumnWidth(c, 260)

    def _fv_pick_month(self, index):
        m = str(self.fv_month.rows[index.row()][1]) if index.isValid() else ''
        d = QDate.fromString(m + '-01', 'yyyy-MM-dd')
        if d.isValid():
            self.de_fv_from.setDate(d)
            self.de_fv_to.setDate(d.addMonths(1).addDays(-1))
            self.ck_fv_date.setChecked(True)
            self.fv_tabs.setCurrentIndex(0)

    def _fv_pick_cp(self, index):
        if index.isValid():
            row = self.fv_cp.rows[index.row()]
            name = str(row[0])
            self.txt_fv_search.setText(str(row[10]).split('、')[0] if name.startswith('（无户名）') else
                                       name.split('）', 1)[1] if name.startswith('（无对方户名）') else name)
            self.fv_tabs.setCurrentIndex(0)

    def _fv_show_row(self, index):
        """右栏:所选交易的对方,和本人往来合计、在资料里的情况。"""
        data = self._fv_data
        if not data or not index.isValid() or index.row() >= len(self.fv_model.rows):
            self.lbl_fv_row.setText('点一笔交易,这里显示对方在资料里的情况。')
            return
        import html
        from . import flow_tags as FT
        x = self.fv_model.rows[index.row()]
        def who(y):
            """(户名, 账号):经支付平台的按实际对手,看不出的按「经……」。"""
            return (FT.plain_name(FT.cp_name(y)), '') if y.get('real') else (FT.plain_name(y['counterpart']), FT.norm(y['cp_account']))
        name, acct = who(x)
        if not name and not acct:
            self.lbl_fv_row.setText('这一笔没写对方。')
            return
        same = [y for y in data['records'] if (acct and who(y)[1] == acct) or (name and who(y)[0] == name)]
        i, o = [y for y in same if y['amount'] > 0], [y for y in same if y['amount'] < 0]
        lines = [f'<b>{html.escape(name or x["cp_account"])}</b>({x["real_type"] if x.get("real") else x["cptype"]})',
                 f'共 {len(same)} 笔:收 {len(i)} 笔 {_money(sum(y["amount"] for y in i))},付 {len(o)} 笔 {_money(-sum(y["amount"] for y in o))}',
                 f'{min(y["date"] for y in same)[:10]} 至 {max(y["date"] for y in same)[:10]}']
        if x['tags']:
            lines.append('提示:' + html.escape('、'.join(x['tags'])))
        if data.get('index') is None:
            lines.append(f'<span style="color:{TEXT_SEC};">正在读资料……</span>')
        elif x.get('seen'):
            lines.append(f'资料里:<b>{html.escape(x["seen"])}</b><br><span style="color:{TEXT_SEC};">只凭姓名对上的不一定是同一个人</span>')
        else:
            lines.append(f'<span style="color:{TEXT_SEC};">资料里没有出现过</span>')
        self.lbl_fv_row.setText('<br>'.join(lines))

    # ---------- 几个人一起看 ----------

    def _profile(self, lib):
        """(在后台线程里)归档库的人身、财产资料,读一次记住。→ (items, facts, index)"""
        with self._prof_lock:
            if self._prof and self._prof[0] == lib:
                return self._prof[1]
            from . import assets, profile
            from .library import Library, parse_folder
            try:
                items = assets.collect(lib)
                facts = assets.facts_of(items)
                got = items, facts, profile.Index(facts, [(f, parse_folder(f)[0]) for f in Library(lib).existing])
            except Exception as e:  # noqa: BLE001
                self._log(f'人身、财产资料没读出来:{e}')
                got = [], None, None
            self._prof = (lib, got)
            return got

    def _fv_group(self):
        from . import flow_book as FB
        from . import flow_view as FV
        from .gui_group import GroupDialog
        from .own_account import summary_accounts
        from .flow_tags import plain_name
        lib = self.txt_lib.text().strip()
        folders = FV.people_with_flows(lib) if lib else []
        if not folders:
            return
        index = self._prof[1][2] if self._prof and self._prof[0] == lib else None
        people = []
        for f in folders:
            accts = [{'bank': a.get('银行', ''), 'name': a.get('户名', ''), 'account': a.get('账号', ''), 'card': a.get('卡号', ''),
                      'count': (a.get('笔数') or '0').split('.')[0]}
                     for a in summary_accounts(layout.flow_dir(layout.dir_of(lib, f))) if a.get('情况') == '有流水' and (a.get('账号') or a.get('卡号'))]
            name = FV.person_name(f)
            people.append((f, name, accts, '、'.join(list((index.all if index else {}).get(plain_name(name)) or {})[:3])))
        cur = self.cmb_fv_person.currentData() or ''
        dlg = GroupDialog(self, people, FB.load_groups(lib), cur[len(GROUP):] if cur.startswith(GROUP) else '')
        dlg.exec()
        try:
            if dlg.deleted:
                FB.drop_group(lib, dlg.deleted)
                self._fv_people(reload=True)
            elif dlg.result_group:
                self._fv_save_group(lib, dlg.result_group)
        except OSError as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, '选几个人一起看', f'组合没存上:{e}')

    def _fv_save_group(self, lib, group):
        from . import flow_book as FB
        FB.put_group(lib, group['name'], group['members'])
        self._fv_lib = None
        self.cmb_fv_person.blockSignals(True)
        self.cmb_fv_person.clear()
        self.cmb_fv_person.addItem('', GROUP + group['name'])         # 重新列人时会回到这一项
        self.cmb_fv_person.blockSignals(False)
        self._fv_people()
        self._fv_write_book(lib, group, open_it=False)

    def _fv_write_book(self, lib, group, open_it=True):
        def work():
            from . import flow_book as FB
            from . import flow_view as FV
            try:
                index = self._profile(lib)[2]
                if isinstance(group, dict):
                    path = FB.write_group(lib, group, log=self._log, index=index)[0]
                else:
                    path = FB.write_person(group, FV.load_person(group), self._log, index)
                if path:
                    self._log(f'流水总表:{path}')
            except Exception as e:  # noqa: BLE001
                path = ''
                self._log(f'流水总表没生成:{e}')
            if open_it and path:
                self._ui_call(lambda: self._open_path(path))

        threading.Thread(target=work, daemon=True).start()

    def _fv_open_book(self):
        d, lib = self.cmb_fv_person.currentData(), self._fv_lib or ''
        if not d:
            return
        from . import flow_book as FB
        if d.startswith(GROUP):
            g = next((g for g in FB.load_groups(lib) if g['name'] == d[len(GROUP):]), None)
            if g:
                self._fv_write_book(lib, g)
        else:
            self._fv_write_book(lib, d)

    def _fv_goto_info(self):
        d = self.cmb_fv_person.currentData() or ''
        i = self.tbl_fv.currentIndex()
        folder = (self.fv_model.rows[i.row()].get('folder') if i.isValid() and i.row() < len(self.fv_model.rows) else '') \
            or ('' if d.startswith(GROUP) else os.path.basename(d)) or next((x['folder'] for x in self.fv_model.rows if x.get('folder')), '')
        self._ip_want = folder
        self._goto_page(4)
        self._ip_select(folder)

    def _list_table(self, heads, tip=''):
        t = QTableView()
        m = _ListModel(heads, t)
        t.setModel(m)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(24)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setAlternatingRowColors(True)
        t.horizontalHeader().setStretchLastSection(True)
        t.setToolTip(tip)
        return m, t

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
                                 self._fv_flag_on, self.cmb_fv_cp.currentData() or '', self.cmb_fv_period.currentData() or '',
                                 self.cmb_fv_tag.currentData() or '', self.ck_fv_out.isChecked())
        self.fv_model.set_rows(rows)
        self._fv_tab_done = set()
        self._fv_tab()
        self._fv_show_row(QModelIndex())
        t = FV.totals([x for x in rows if not x.get('inner')])        # 组内互转不算收支,另外写
        t['n'] = len(rows)
        all_n = len(data['records'])
        flt = ' (已筛选,共 {:,} 笔)'.format(all_n) if len(rows) != all_n else ''
        inner = ''
        if data.get('group'):
            a = [x for x in rows if x.get('inner')]
            inner = f' · 其中组内互转 {len(a):,} 笔,转出 {_money(-sum((x["amount"] for x in a if x["amount"] < 0), Decimal(0)))}'
            if data.get('lost'):
                inner += f'<span style="color:#B45309;"> · 找不到 {"、".join(data["lost"])},没算进来</span>'
        from . import acctmerge as AM
        dup = AM.maybe_text(AM.maybe_total(rows, fx=lambda x: x.get('fx') or ''))
        if dup:
            inner += f'<span style="color:#B45309;"> · {dup}(在「全部提示」里选「可能是同一笔」核对)</span>'
        self.lbl_fv_sum.setText(
            f'<b>{data["name"]}</b> · {t["n"]:,} 笔{flt} · '
            f'<span style="color:#15803D;">收入 {t["n_in"]:,} 笔 {_money(t["in"])}</span> · '
            f'<span style="color:#B91C1C;">支出 {t["n_out"]:,} 笔 {_money(t["out"])}</span> · '
            f'净额 {_money(t["net"])}' + inner +
            f'<span style="color:{TEXT_SEC};">  (多份流水时间段重叠的,重叠的交易只算一次;理财买进赎回也照常列出)</span>')

    def _fv_open_row(self, index):
        if not index or not index.isValid():
            return
        d = self.fv_model.rows[index.row()]
        if d.get('path'):
            self._open_path(d['path'])

    def _fv_open_summary(self):
        d = self.cmb_fv_person.currentData()
        if not d or d.startswith(GROUP):
            return
        flow = layout.flow_dir(d)
        try:
            fs = [f for f in os.listdir(flow) if f.startswith('账户汇总_') and f.endswith('.xlsx')]
        except OSError:
            fs = []
        if fs:
            self._open_path(os.path.join(flow, fs[0]))
        else:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, '账户汇总表', '这个人还没有账户汇总表。'
                                    '在「材料归档」页右边点「🏦 清洗银行流水」,或「🩺 整理已有文件夹」补做。')

    # ---------- 纠正认列(列映射模板) ----------

    def _fv_fix_mapping(self, path=None):
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        if not path:
            idx = self.tbl_fv.currentIndex()
            if idx.isValid():
                path = self.fv_model.rows[idx.row()].get('path')
        if not path:
            d = self.cmb_fv_person.currentData() or ''
            d = d if d and not d.startswith(GROUP) else self.txt_lib.text().strip()
            start = layout.flow_dir(d) if d and os.path.isdir(layout.flow_dir(d)) else (d or '')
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

    def _fv_same(self):
        """账号、卡号不全的:一对一对列出依据,确认了才合并。"""
        from . import acctmerge as AM
        d, data = self.cmb_fv_person.currentData() or '', self._fv_data
        pairs = [dict(x, now=0) for x in (data or {}).get('likely') or ()] + \
                [dict(x, now=1 if x['same'] else 2) for x in (data or {}).get('decided') or ()]
        if not pairs or d.startswith(GROUP):
            return
        dlg = self._dialog('是不是同一账户', 1080, 460)
        lay = QVBoxLayout(dlg)
        lay.addWidget(self._hint('下面每一对,账号或卡号不全,光看号码确定不了。软件按时间重叠部分的流水核对过,依据写在最右边。'
                                 '选「是」的合成一份,同一笔只算一次;选「不是」的分开算。都会记住,以后不再问;确认过的也在这里,可以改回来。选「先不定」的分开算。原件不改动。'))
        t = QTableWidget(len(pairs), 6)
        t.setHorizontalHeaderLabels(['是不是', '户名 / 银行', '账号甲', '账号乙', '对上几笔', '依据'])
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setWordWrap(True)
        picks = []
        for i, x in enumerate(pairs):
            c = QComboBox()
            c.addItems(['先不定', '是同一账户', '不是'])
            c.setCurrentIndex(x['now'])
            t.setCellWidget(i, 0, c)
            picks.append(c)
            for j, v in enumerate((f'{x["name"]}\n{x["bank"]}' if not x['now'] else '(确认过的)', f'{x["a"] or "(没写)"}\n{x["fa"]}', f'{x["b"] or "(没写)"}\n{x["fb"]}', str(x.get('matched') or ''), x['why']), 1):
                it = QTableWidgetItem(v)
                it.setToolTip(v)
                t.setItem(i, j, it)
        for j, w in enumerate((110, 100, 190, 190, 70, 380)):
            t.setColumnWidth(j, w)
        t.horizontalHeader().setStretchLastSection(True)
        t.resizeRowsToContents()
        lay.addWidget(t, 1)
        box = QDialogButtonBox()
        box.addButton('确定', QDialogButtonBox.AcceptRole)
        box.addButton('取消', QDialogButtonBox.RejectRole)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        self._fv_same_picks = picks
        if dlg.exec() != QDialog.Accepted:
            return
        lib = self._fv_lib or os.path.dirname(os.path.normpath(d))
        got = [{'folder': x.get('folder') or layout.label(d), 'same': {0: None, 1: True, 2: False}[c.currentIndex()], **{k: x[k] for k in ('a', 'fa', 'b', 'fb', 'why')}}
               for c, x in zip(picks, pairs) if c.currentIndex() != x['now']]
        if got:
            AM.save(lib, got)
            self._fv_rebuild(d, '按你的确认')

    def _fv_rebuild(self, person, why='按新认法'):
        from . import accounts as A
        self.lbl_fv_sum.setText(f'正在{why}重新汇总「{os.path.basename(person)}」……')

        def work():
            try:
                A.build(person, summary=True, tidy=False, log=lambda *_a: None)
            except Exception as e:  # noqa: BLE001
                self._log(f'重新汇总失败:{e}')
            self._ui_call(self._fv_load)
            if why != '按新认法' and self._fv_lib:              # 流水总表、案件数据包跟着更新
                from . import export_pkg as EP
                EP.refresh(self._fv_lib, log=self._log)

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
        self.tbl_ip_acct = QTableView()
        self.ip_acct_model = _ListModel(['银行', '账号', '卡号', '情况', '起止日期', '笔数', '收入', '支出', '当前余额'],
                                        self.tbl_ip_acct)
        self.tbl_ip_acct.setModel(self.ip_acct_model)
        self.tbl_ip_acct.verticalHeader().setVisible(False)
        self.tbl_ip_acct.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_ip_acct.horizontalHeader().setStretchLastSection(True)
        self.tbl_ip_acct.setToolTip('有流水的来自流水,其余来自开户信息')
        self.ip_tabs = QTabWidget()
        self.ip_tabs.addTab(self.tbl_ip_acct, '名下账户')
        w = QWidget()
        wl = QVBoxLayout(w)
        wl.setContentsMargins(0, 4, 0, 0)
        self.cmb_ip_sec = QComboBox()
        self.cmb_ip_sec.setToolTip('财产、关联人、行程是整理过的;后面是协查反馈的原表,一列不少')
        self.cmb_ip_sec.currentIndexChanged.connect(lambda _i: self._ip_section())
        wl.addWidget(self.cmb_ip_sec)
        self.ip_sec_model, self.tbl_ip_sec = self._list_table([], '一行对应原表一行')
        wl.addWidget(self.tbl_ip_sec, 1)
        self.ip_tabs.addTab(w, '人身和财产资料')
        right.addWidget(self.ip_tabs, 3)
        r = QHBoxLayout()
        b = QPushButton('📒 打开人员信息表')
        b.setToolTip('打开归档库里的《人员信息表》(全部人员,含逐条明细和号码反查)')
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
        self._ip_briefs = {}
        self._ip_want = ''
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
                if force:
                    with self._prof_lock:
                        self._prof = None
                items, facts, _index = self._profile(lib)
                recs = IE.collect(lib, log=lambda *_a: None, materials=items)
                rows, _rev = IE.summarize(recs)
                by = {}
                for r in (r for r in recs if not r.get('thin')):
                    by.setdefault(IE._who(r), []).append(r)
                from .profile import briefs
                self._ip_briefs = briefs(items, facts) if facts else {}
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
        if self._ip_want:
            self._ip_select(self._ip_want)

    def _ip_select(self, folder):
        for i in range(self.lst_ip.count()):
            if self._ip_rows[self.lst_ip.item(i).data(Qt.UserRole)][0] == folder:
                self._ip_want = ''
                self.lst_ip.setCurrentRow(i)
                return

    def _ip_section(self):
        head, rows = self.cmb_ip_sec.currentData() or ([], [])
        self.ip_sec_model.beginResetModel()
        self.ip_sec_model.heads, self.ip_sec_model.rows = head, rows
        self.ip_sec_model.endResetModel()
        self.tbl_ip_sec.resizeColumnsToContents()
        for c in range(len(head)):
            if self.tbl_ip_sec.columnWidth(c) > 300:
                self.tbl_ip_sec.setColumnWidth(c, 300)

    def _ip_fill_sections(self, folder):
        from .profile import sections
        got = self._prof[1] if self._prof and self._prof[0] == self._ip_lib else None
        self.cmb_ip_sec.blockSignals(True)
        self.cmb_ip_sec.clear()
        n = 0
        for title, head, rows in sections(got[0], got[1], folder) if got and got[1] else []:
            self.cmb_ip_sec.addItem(f'{title}({len(rows)})', (head, rows))
            n += 1
        if not n:
            self.cmb_ip_sec.addItem('这个人的文件夹里没有认出人身、财产类的资料', None)
        self.cmb_ip_sec.blockSignals(False)
        self.ip_tabs.setTabText(1, f'人身和财产资料({n} 类)' if n else '人身和财产资料')
        self._ip_section()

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
            for h, v in [(h, v) for h, v in zip(HEAD_SUM, r) if h not in ('性别', '出生日期')]
            + list((self._ip_briefs.get(r[0]) or {}).items()) if str(v).strip())
        self._ip_fill_sections(str(r[0]))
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
        d = layout.dir_of(lib, who)
        self.ip_acct_model.set_rows([])
        if not os.path.isdir(layout.flow_dir(d)):
            return
        self._ip_seq += 1
        seq = self._ip_seq

        def work():
            from . import accounts as A
            try:
                r = A.summarize(A.flow_files(layout.flow_dir(d)), who_name=who.split('_')[0])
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
        from .marks import find
        f = find(self._ip_lib or '', OUT_NAME)
        if os.path.isfile(f):
            self._open_path(f)
        else:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, '人员信息表', '归档库里还没有《人员信息表》。'
                                    '归档时会自动生成,也可以在「🩺 整理已有文件夹」里单独重做。')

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
            r = self.rows[index.row()]
            v = r[index.column()] if index.column() < len(r) else ''
            return '' if v is None else str(v)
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
            return p if parts and parts[-1] == '银行流水' or layout.in_place(lib) else ''
        parts.append(os.path.basename(p))
        p = parent
