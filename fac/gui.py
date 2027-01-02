# -*- coding: utf-8 -*-
"""PySide6 Qt 图形界面——简洁现代风格。

设计原则:白底 + 蓝色强调 + 卡片式分区 + 引导式流程。
所有核心逻辑(fac/extract, pipeline, roster, intelligent 等)原样复用。
"""

import os
import re
import sys
import datetime
import gc
import threading

from PySide6.QtCore import Qt, Signal, QThread, QSize, QEvent, QRect, QPoint
from PySide6.QtGui import QFont, QIcon, QAction, QColor
from PySide6.QtWidgets import (
    QAbstractSpinBox, QAbstractScrollArea,
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QGroupBox, QListWidget, QListWidgetItem, QPushButton, QLabel,
    QScrollBar,
    QLineEdit, QTabWidget, QPlainTextEdit, QTextEdit, QProgressBar,
    QComboBox, QCheckBox, QRadioButton, QButtonGroup, QFileDialog,
    QMessageBox, QInputDialog, QSplitter, QFrame, QSizePolicy, QMenu,
    QScrollArea, QDialog, QDialogButtonBox, QTreeWidget, QTreeWidgetItem,
    QHeaderView, QSpinBox, QStackedWidget, QToolButton, QLayout,
)

from . import VERSION, APP_NAME
from .util import resource_path, safe_rel_path
from .roster import Roster
from .pipeline import JobOptions, run_job
from .organize import LAYOUT_PRESETS
from .rules import Rule
from . import config as conf
from . import extract as ex
from . import keep, marks, screen

from .gui_style import QSS, TEXT_SEC, CARD_BG, BORDER, PRIMARY, apply_theme  # noqa: F401
from .gui_style import fit_tree_columns, roomy_dialog
from .gui_organize import OrganizeMixin
from .gui_tasks import TasksMixin
from .gui_home import HomeMixin
from .gui_viewer import ViewerMixin
from .gui_adjust import AdjustMixin
from .gui_tips import apply_tooltips, TIPS
from .gui_link import LinkMixin
from .gui_bridge import UiBridge, in_main_thread

# ---------- 拖拽 ----------

def _accept_urls(e):
    if e.mimeData().hasUrls():
        e.acceptProposedAction()
    else:
        e.ignore()


def _drop_urls(e, add):
    if not e.mimeData().hasUrls():
        e.ignore()
        return
    for url in e.mimeData().urls():
        p = url.toLocalFile()
        if p:
            add(os.path.normpath(p))
    e.acceptProposedAction()


class _DropList(QListWidget):
    """可从资源管理器拖入文件/文件夹的输入列表。

    QListWidget 默认在 dragMove 阶段拒绝外部文件(光标一直是禁止符号),
    所以 dragEnter / dragMove / drop 三个事件都要接管。"""

    def __init__(self, on_path, parent=None):
        super().__init__(parent)
        self._on_path = on_path
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DropOnly)

    def dragEnterEvent(self, e):
        _accept_urls(e)

    def dragMoveEvent(self, e):
        _accept_urls(e)

    def dropEvent(self, e):
        _drop_urls(e, self._on_path)

    placeholder = ''

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.count() == 0 and self.placeholder:
            from PySide6.QtGui import QPainter, QColor
            p = QPainter(self.viewport())
            p.setPen(QColor(TEXT_SEC))
            r = self.viewport().rect().adjusted(12, 10, -12, -10)
            p.drawText(r, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, self.placeholder)
            p.end()


class _FlowLayout(QLayout):
    """按钮一行放不下时自动换行(窄屏 / 笔记本缩放时按钮不会被挤成"清…流水")。"""

    def __init__(self, spacing=6):
        super().__init__()
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        sz = QSize()
        for it in self._items:
            sz = sz.expandedTo(it.minimumSize())
        return sz

    def _do(self, rect, test):
        x, y, line = rect.x(), rect.y(), 0
        for it in self._items:
            if it.widget() is not None and not it.widget().isVisibleTo(it.widget().parentWidget()):
                continue
            hint = it.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x, y, line = rect.x(), y + line + self._sp, 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._sp
            line = max(line, hint.height())
        return y + line - rect.y()


# ---------- 主窗口 ----------

class MainWindow(HomeMixin, ViewerMixin, TasksMixin, OrganizeMixin, AdjustMixin, LinkMixin, QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f'{APP_NAME} {VERSION}')
        self.inputs = []
        self._cancel = threading.Event()
        self._rule_rows = []
        # 后台线程只往这里投递,由主线程定时刷到界面(见 _flush_ui)
        self._bridge = UiBridge(self)
        self._log_buf = []
        self._log_lock = threading.Lock()
        self._prog_state = None
        self._manual = {'person': False, 'organize': False}
        self._flow_mon = None
        self._big_dlg = None
        self._big_seen = False
        self._last_out = ''
        self._last_report = ''
        self._loading = True
        self._setup_ui()
        self._wire_plan()
        from PySide6.QtCore import QTimer
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(100)
        self._ui_timer.timeout.connect(self._flush_ui)
        self._big_timer = QTimer(self)
        self._big_timer.setInterval(1000)
        self._big_timer.timeout.connect(self._check_big_flows)
        self._big_timer.start()
        self._ui_timer.start()
        # Python 的循环垃圾回收可能恰好在后台线程里触发,顺手释放掉已不用的
        # 对话框等 Qt 对象 —— Qt 要求它们只能在主线程销毁,否则直接闪退。
        # 所以关掉自动回收,改由主线程每 2 秒回收一次。
        gc.disable()
        self._gc_timer = QTimer(self)
        self._gc_timer.setInterval(2000)
        self._gc_timer.timeout.connect(gc.collect)
        self._gc_timer.start()
        cfg = conf.load_config()
        self._apply_cfg(cfg)
        self._set_icon()
        apply_tooltips(self)
        self._on_mode_changed()
        self._loading = False
        # 打开时回到上次的页面(第一次打开是工作台)
        page = cfg.get('page', 0)
        self._goto_page(page if page in (0, 1, 2, 3, 4) else 0)

    def _set_icon(self):
        try:
            self.setWindowIcon(QIcon(resource_path('app.ico')))
        except Exception:
            pass

    # ---------- UI 搭建 ----------

    def _setup_ui(self):
        cw = QWidget()
        self.setCentralWidget(cw)
        main = QVBoxLayout(cw)
        main.setContentsMargins(12, 8, 12, 8)
        main.setSpacing(8)

        # ── 顶部:两种工作模式,像两个大按钮(当前模式着色) ──
        # cmb_mode 不显示,只作为"当前模式"的唯一来源(配置、测试、旧代码都用它)
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem('按人归档(查询反馈 / 办案材料)', 'person')
        self.cmb_mode.addItem('文件整理(下载目录 / 移动硬盘)', 'organize')
        self.cmb_mode.setVisible(False)
        self.cmb_mode.setToolTip('当前工作模式')
        self.cmb_mode.currentIndexChanged.connect(self._on_mode_changed)
        # 一条细栏:软件名 + 版本号 | 当前页面是干什么的
        top = QFrame(); top.setObjectName('topBar')
        top.setStyleSheet(f'QFrame#topBar{{background:{CARD_BG};border:1px solid {BORDER};border-radius:10px;}}'
                          'QFrame#topBar QLabel{border:none;background:transparent;}')
        mr = QHBoxLayout(top); mr.setContentsMargins(14, 6, 14, 6); mr.setSpacing(10)
        self.lbl_app = QLabel(f'<b style="font-size:15px;">{APP_NAME}</b>'
                              f'&nbsp;<span style="color:{TEXT_SEC};font-size:12px;">{VERSION}</span>')
        self.lbl_app.setTextFormat(Qt.RichText)
        mr.addWidget(self.lbl_app)
        mr.addSpacing(12)
        self._mode_labels = []
        self._mode_desc = ['案件材料、查询反馈 → 每人一个文件夹,清洗银行流水,出人员信息表',
                           '与案件无关的杂乱文件:下载目录、移动硬盘 → 按类型 / 时间整理']
        self.lbl_mode_desc = QLabel('')
        self.lbl_mode_desc.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        self.lbl_mode_desc.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        mr.addWidget(self.lbl_mode_desc, 1)
        main.addWidget(top)
        main.addWidget(self.cmb_mode)

        # ── 中部:左 = 导航;右 = 当前页面 ──
        body = QHBoxLayout(); body.setSpacing(10)
        body.addWidget(self._build_nav())
        self._pages = QStackedWidget()
        body.addWidget(self._pages, 1)
        main.addLayout(body, 1)

        # 「材料归档」「文件整理」共用一个工作页:左 = 材料 + 结果放哪;右 = 会得到什么 / 怎么整理
        work = QWidget()
        mid = QHBoxLayout(work); mid.setSpacing(10); mid.setContentsMargins(0, 0, 0, 0)
        lw = QWidget()
        left = QVBoxLayout(lw); left.setSpacing(8); left.setContentsMargins(0, 0, 0, 0)
        self._stack_task = QStackedWidget()
        p0 = QWidget()
        l0 = QVBoxLayout(p0); l0.setSpacing(8); l0.setContentsMargins(0, 0, 0, 0)
        l0.addWidget(self._build_input_card(), 1)
        l0.addWidget(self._build_output_card())
        self._stack_task.addWidget(p0)
        left.addWidget(self._stack_task, 1)
        # 窗口矮(笔记本 125%/150% 缩放)时左栏整体滚动,而不是把列表压没、按钮叠在一起
        mid.addWidget(self._scroll_plain(lw), 3)
        self._stack_settings = QStackedWidget()
        self._stack_settings.addWidget(self._build_person_side())
        self._stack_settings.addWidget(self._build_organize_settings())
        self._stack_settings.setMinimumWidth(305)
        mid.addWidget(self._stack_settings, 2)
        self._work_page = work

        # 名单、规则放对话框里;其余设置都在「设置」页(控件照常存在,随时可用)
        self._build_roster_dialog()
        self._build_rules_dialog()
        self._pages.addWidget(self._build_workbench())   # 0 工作台
        self._pages.addWidget(work)                      # 1 材料归档 / 文件整理
        self._pages.addWidget(self._build_settings_page())  # 2 设置
        self._pages.addWidget(self._build_flow_page())   # 3 流水查看
        self._pages.addWidget(self._build_info_page())   # 4 人员信息
        # 整理已有文件夹(同步、清洗银行流水、人员信息表这些单项操作也在里面)
        self._build_fix_dialog()

        # ── 底部:开始 / 取消 / 进度 + 上次结果 + 详细日志(可展开) ──
        btn_row = QHBoxLayout(); btn_row.setSpacing(12)
        self.btn_run = QPushButton('▶  开始归档')
        self.btn_run.setObjectName('btnRun')
        self.btn_run.setMinimumHeight(46)
        self.btn_run.setMinimumWidth(150)
        self.btn_run.clicked.connect(self._start)
        btn_row.addWidget(self.btn_run)
        self.btn_cancel = QPushButton('取消')
        self.btn_cancel.setObjectName('btnCancel')
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_job)
        btn_row.addWidget(self.btn_cancel)
        self.btn_defer = QPushButton('⏸ 大流水先搁置')
        self.btn_defer.setToolTip('等不及了:2 万笔以上(或 3 MB 以上)的大流水先不整理 ——\n'
                                  '正在整理的停下、文件恢复原样,还没开始的和后面再遇到的都不做,其余照常做完。\n'
                                  '搁置的记在归档库的待整理清单里:以后在「工作台」卡片「跳过的大流水」\n'
                                  '或「🩺 整理已有文件夹」里点一下就接着整理。账户汇总照常把它们算进去。')
        self.btn_defer.clicked.connect(self._defer_big)
        self.btn_defer.setVisible(False)
        btn_row.addWidget(self.btn_defer)
        self.btn_big = QPushButton('⏳ 大流水')
        self.btn_big.setToolTip('打开「大流水清洗」小窗:看每份大流水的预计用时、进度,不想等可以选择跳过。')
        self.btn_big.clicked.connect(self._show_big_dialog)
        self.btn_big.setVisible(False)
        btn_row.addWidget(self.btn_big)
        pv = QVBoxLayout(); pv.setSpacing(2)
        # 点「开始」会做什么:随选项变化,第一次用也知道会怎么分、会不会清洗银行流水
        self.lbl_plan = QLabel('')
        self.lbl_plan.setWordWrap(True)
        self.lbl_plan.setTextFormat(Qt.RichText)
        self.lbl_plan.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        pv.addWidget(self.lbl_plan)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(10)
        self.progress.setTextVisible(False)        # 百分比写在下面那行字里,条上不挤字
        self.progress.setVisible(False)
        pv.addWidget(self.progress)
        self.lbl_prog = QLabel('')
        self.lbl_prog.setWordWrap(True)
        self.lbl_prog.setStyleSheet('color:#1F2937;font-size:13px;')
        self.lbl_prog.setVisible(False)
        pv.addWidget(self.lbl_prog)
        btn_row.addLayout(pv, 1)
        self.btn_howto = QPushButton('❓ 会得到什么?')
        self.btn_howto.clicked.connect(self._show_howto)
        btn_row.addWidget(self.btn_howto)
        main.addLayout(btn_row)

        gb = QFrame()
        gb.setObjectName('resultBar')
        gb.setStyleSheet(f'QFrame#resultBar{{background:{CARD_BG};border:1px solid {BORDER};'
                         f'border-radius:8px;}}')
        rl = QVBoxLayout(gb); rl.setSpacing(4); rl.setContentsMargins(10, 6, 10, 6)
        rr = QHBoxLayout(); rr.setSpacing(6)
        t = QLabel('上次结果'); t.setStyleSheet('font-weight:600;')
        rr.addWidget(t)
        self.lbl_result = QLabel('还没有运行过。')
        self.lbl_result.setTextFormat(Qt.RichText)
        self.lbl_result.setWordWrap(True)
        rr.addWidget(self.lbl_result, 1)
        self.btn_res_unclassified = QPushButton('查看未分类')
        self.btn_res_unclassified.clicked.connect(self._open_unclassified)
        self.btn_res_unclassified.setEnabled(False)
        rr.addWidget(self.btn_res_unclassified)
        self.btn_res_claim = QPushButton('认领未分类…')
        self.btn_res_claim.setToolTip('读「未分类」里的开户信息和流水:按户名 / 证件号 / 账号卡号认出是谁,'
                                      '先列清单给你看,确认后放进那个人的「银行流水」并清洗')
        self.btn_res_claim.clicked.connect(self._claim_unclassified)
        self.btn_res_claim.setEnabled(False)
        rr.addWidget(self.btn_res_claim)
        self.btn_res_pending = QPushButton('整理跳过的大流水')
        self.btn_res_pending.setToolTip('跳过或没整理成的大流水记在归档库的待整理清单里;'
                                        '点这里只整理它们,别的流水不动。以后打开软件也能接着整理。')
        self.btn_res_pending.clicked.connect(self._accounts_pending)
        self.btn_res_pending.setEnabled(False)
        rr.addWidget(self.btn_res_pending)
        self.btn_res_report = QPushButton('打开核对表')
        self.btn_res_report.clicked.connect(self._open_report)
        self.btn_res_report.setEnabled(False)
        rr.addWidget(self.btn_res_report)
        self.btn_log = QPushButton('详细日志 ↗')
        self.btn_log.setToolTip('在单独的窗口里看每一步(可拉大、可只看提示和错误)')
        self.btn_log.setCheckable(True)
        self.btn_log.toggled.connect(self._toggle_log)
        rr.addWidget(self.btn_log)
        rl.addLayout(rr)
        self._build_log_window()
        main.addWidget(gb, 0)
        self._result_bar = gb

        # 按屏幕可用区域决定初始大小:笔记本(1366×768、125%/150% 缩放)
        # 上窗口不能比屏幕还高,否则底部的「开始」按钮会被挡住
        self.setMinimumSize(820, 520)
        w, h = 1080, 740
        try:
            scr = QApplication.primaryScreen()
            if scr is not None:
                g = scr.availableGeometry()
                w = min(w, int(g.width() * 0.95))
                h = min(h, int(g.height() * 0.92))
        except Exception:
            pass
        self.resize(max(w, 820), max(h, 520))

    @staticmethod
    def _scroll(page):
        """设置页放进可滚动区域:窗口/屏幕较小时内容滚动显示,
        而不是被压扁成几像素高、文字互相重叠。"""
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page.setObjectName('tabPage')
        page.setStyleSheet('QWidget#tabPage{background:white;}')
        sa.setWidget(page)
        sa.viewport().setStyleSheet('background:white;')
        return sa

    @staticmethod
    def _scroll_plain(page):
        """右侧设置栏:内容多 / 窗口矮时竖向滚动,底色跟窗口一致。"""
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setWidget(page)
        return sa

    @staticmethod
    def _hint(text):
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        return lbl

    def _build_input_card(self):
        self._gb_input = gb = QGroupBox('要归档的材料')
        gb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay = QVBoxLayout(gb); lay.setSpacing(6)
        self.lst_inputs = _DropList(self._add_input)
        self.lst_inputs.setMinimumHeight(96)
        self.lst_inputs.setAlternatingRowColors(True)
        self.lst_inputs.setSelectionMode(QListWidget.ExtendedSelection)
        self.lst_inputs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lst_inputs.customContextMenuRequested.connect(self._input_menu)
        lay.addWidget(self.lst_inputs, 1)
        br = _FlowLayout(6)
        self.btn_add_archives = QPushButton('添加压缩包')
        self.btn_add_archives.clicked.connect(self._add_archives)
        br.addWidget(self.btn_add_archives)
        for txt, slot in [('添加文件夹', self._add_folder),
                          ('添加文件', self._add_files),
                          ('移除', self._rm_inputs),
                          ('清空', self._clr_inputs)]:
            b = QPushButton(txt); b.clicked.connect(slot)
            br.addWidget(b)
        # 密码本:按钮上直接显示用的是哪个文件
        self.btn_pw = QPushButton('🔑 密码本…')
        self.btn_pw.clicked.connect(self._pw_menu)
        br.addWidget(self.btn_pw)
        lay.addLayout(br)
        self._setup_drop()
        return gb

    def _path_row(self, tag, color, edit, choose):
        r = QHBoxLayout(); r.setSpacing(6)
        lbl = QLabel(tag)
        lbl.setStyleSheet(f'background:{color};color:white;border-radius:4px;'
                          f'padding:4px 10px;font-weight:600;')
        r.addWidget(lbl)
        r.addWidget(edit, 1)
        b = QPushButton('更换…'); b.clicked.connect(choose)
        r.addWidget(b)
        return r

    def _build_output_card(self):
        gb = QGroupBox('结果放到')
        lay = QVBoxLayout(gb); lay.setSpacing(6)
        self._stack_out = QStackedWidget()

        # 按人归档:归档库(选好后一直记住,以后的新反馈都并进来)
        pw = QWidget(); pl = QVBoxLayout(pw); pl.setContentsMargins(0, 0, 0, 0); pl.setSpacing(4)
        self.txt_lib = QLineEdit()
        self.txt_lib.setPlaceholderText('未选时:放在最后添加的材料旁的「分类结果」')
        self.txt_lib.textEdited.connect(lambda t: self._set_manual('person', bool(t.strip())))
        self.txt_lib.textChanged.connect(lambda _t: self._lib_info_timer.start())
        row = self._path_row('归档库', PRIMARY, self.txt_lib, lambda: self._choose_out('person'))
        self.btn_open = QPushButton('📂 打开')
        self.btn_open.clicked.connect(self._open_out)
        row.addWidget(self.btn_open)
        pl.addLayout(row)
        self.lbl_lib_info = self._hint('')
        pl.addWidget(self.lbl_lib_info)
        ar = _FlowLayout(6)
        self.btn_sync = QPushButton('🔄 同步归档记录')
        self.btn_sync.clicked.connect(self._sync_library)
        self.btn_accounts = QToolButton()
        self.btn_accounts.setText('🏦 清洗银行流水')
        self.btn_accounts.setPopupMode(QToolButton.MenuButtonPopup)
        self.btn_accounts.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.btn_accounts.clicked.connect(lambda: self._accounts_only())
        self.btn_accounts.setToolTip('点按钮本身:清洗上面这个归档库(全部人员)。\n'
                                     '点右边小箭头:只清洗某个人,或清洗不是归档库的文件夹。')
        # 菜单只放按钮本身做不到的;整理跳过的大流水、认领未分类在结果栏和体检里
        m = QMenu(self.btn_accounts)
        m.addAction('只清洗归档库里的某个人…', lambda: self._accounts_pick(person=True))
        m.addAction('清洗别的文件夹里的流水(不是归档库)…', lambda: self._accounts_pick(person=False))
        self.btn_accounts.setMenu(m)
        self.btn_between = QPushButton('👥 人员往来…')
        self.btn_between.clicked.connect(self._person_flows)
        self.btn_adjust = QPushButton('✏ 改归类 / 改名字…')
        self.btn_adjust.setToolTip('不同意软件归的:列出归档库里的文件(可以只看最近一批),手动换到别的文件夹、改资料类型、改文件名和文件夹名')
        self.btn_adjust.clicked.connect(lambda: self._adjust_open())
        self.btn_fix = QPushButton('🩺 整理已有文件夹…')
        self.btn_fix.setToolTip('旧版整理过的归档库、你自己分好的文件夹、整理后又放了新文件的,都用这个:先列出要改什么,'
                                '勾选后一键处理,没变的跳过,可以退回。自己分好的不搬动、不改名')
        self.btn_fix.clicked.connect(lambda: self._open_fix())
        pl.addLayout(ar)
        self._stack_out.addWidget(pw)

        # 文件整理:整理结果目录(和归档库分开记)
        ow = QWidget(); ol = QVBoxLayout(ow); ol.setContentsMargins(0, 0, 0, 0); ol.setSpacing(4)
        self.txt_org = QLineEdit()
        self.txt_org.setPlaceholderText('未选时:放在所选文件夹下的「整理结果_日期」')
        self.txt_org.textEdited.connect(lambda t: self._set_manual('organize', bool(t.strip())))
        row = self._path_row('整理结果', '#EA580C', self.txt_org, lambda: self._choose_out('organize'))
        self.btn_open_org = QPushButton('📂 打开')
        self.btn_open_org.clicked.connect(self._open_out)
        row.addWidget(self.btn_open_org)
        ol.addLayout(row)
        ol.addWidget(self._hint('只给文件整理用,和归档库分开记。'))
        orr = _FlowLayout(6)
        self.btn_undo = QPushButton('↩ 撤销上次整理')
        self.btn_undo.clicked.connect(self._undo_last)
        orr.addWidget(self.btn_undo)
        self.btn_purge = QPushButton('🗑 一键清理')
        self.btn_purge.clicked.connect(self._purge_now)
        orr.addWidget(self.btn_purge)
        self.btn_hist = QPushButton('🔍 查文件去向')
        self.btn_hist.clicked.connect(self._search_history)
        orr.addWidget(self.btn_hist)
        ol.addLayout(orr)
        self._stack_out.addWidget(ow)

        lay.addWidget(self._stack_out)
        from PySide6.QtCore import QTimer
        self._lib_info_timer = QTimer(self)
        self._lib_info_timer.setSingleShot(True)
        self._lib_info_timer.setInterval(300)
        self._lib_info_timer.timeout.connect(self._refresh_lib_info)
        return gb

    def _build_person_side(self):
        """右栏(按人归档):点「开始归档」会得到什么(可勾选)+ 其他工具 + 设置一览。"""
        page = QWidget()
        lay = QVBoxLayout(page); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        gb = QGroupBox('点「开始归档」会得到')
        gl = QVBoxLayout(gb); gl.setSpacing(2)

        def item(cb_or_text, where):
            if isinstance(cb_or_text, QCheckBox):
                gl.addWidget(cb_or_text)
            else:
                t = QLabel(cb_or_text)
                t.setTextFormat(Qt.RichText)
                gl.addWidget(t)
            h = self._hint(where)
            h.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;margin-left:22px;margin-bottom:3px;')
            gl.addWidget(h)
            return h
        h = item('<span style="color:#15803D;">✔</span>&nbsp; <b>按人归档</b>(必做)',
                 '每人一个文件夹;认不出的进「未分类」;反馈核对表')
        h.setToolTip('解压(已解压的直接用)→ 每人 / 每个企业一个文件夹,分 银行流水 / 其他数据 / 疑似空值;'
                     '「未分类」里能按开户信息、卡号认出是谁的,自动放到那个人。还有《反馈核对表》')
        self._out_ck = {}
        for key, label, short, where in [
                ('account_summary', '账户汇总表', '每人「银行流水」里的《账户汇总_姓名》',
                 '每人「银行流水」里的《账户汇总_姓名》:账户、余额、收支、可疑交易'),
                ('tidy_flows', '流水整理 + 透视表', '流水里加整理页、对手透视、透视表',
                 '每份流水里加「整理后流水」「对手透视」「透视表」;原件留在「流水原件」'),
                ('extract_info', '人员信息表 + 资产信息表', '归档库里的《人员信息表》《资产信息表》',
                 '归档库里的《人员信息表》:姓名、证件号、手机号、住址、工作单位、关联人、行程;'
                 '单位的信用代码、法定代表人、联系人。《资产信息表》:房产土地、车辆、保险、理财信托、企业股权……'),
                ('case_package', '案件数据包', '归档库里的「案件数据包」,给 Case Intel 用',
                 '归档库里的「案件数据包」文件夹,每次归档后整体重写:人员、账户、交易(已去重)、协查资料。'
                 'Case Intel 选中归档库就能导入,重复导入不会多出来'),
                ('preview', '先预览清单,确认后再执行', '先看「哪个文件 → 哪个文件夹」',
                 '弹出「哪个文件 → 哪个文件夹」,分错的可以直接改,存的文件名也能改'),
                ('batch_mark', '新文件名后面标出批次', '如「流水_张三_第3批.xlsx」,一眼看出哪些是新回来的',
                 '每次归档算一批。勾上后,这次新放进归档库的文件名末尾带「_第3批」,以前的文件不动、不改名;'
                 '重复导入仍按原文件名判断。不勾也能在「✏ 改归类 / 改名字」里按批次查看')]:
            cb = QCheckBox(label)
            cb.setChecked(key != 'batch_mark')
            cb.setStyleSheet('font-weight:600;')
            cb.setToolTip(where)
            self._out_ck[key] = cb
            item(cb, short).setToolTip(where)
        self._flow_ck = {k: self._out_ck[k] for k in ('account_summary', 'tidy_flows')}
        # 每人文件夹不是按资料类型分:醒目提醒,一键改回
        self._unit_warn = QFrame()
        self._unit_warn.setStyleSheet('QFrame{background:#FFF7ED;border:1px solid #FDBA74;border-radius:6px;}'
                                      'QLabel{border:none;background:transparent;}')
        wl = QVBoxLayout(self._unit_warn); wl.setContentsMargins(8, 6, 8, 6); wl.setSpacing(4)
        self.lbl_unit_warn = QLabel('')
        self.lbl_unit_warn.setWordWrap(True)
        self.lbl_unit_warn.setTextFormat(Qt.RichText)
        wl.addWidget(self.lbl_unit_warn)
        self.btn_unit_fix = QPushButton('改回「按资料类型分」')
        self.btn_unit_fix.setToolTip('每人文件夹改回默认的「按资料类型分」(银行流水 / 其他数据 / 疑似空值),'
                                     '银行流水才会清洗')
        self.btn_unit_fix.clicked.connect(lambda: self._set_unit_mode('category'))
        wl.addWidget(self.btn_unit_fix, 0, Qt.AlignLeft)
        self._unit_warn.setVisible(False)
        gl.addWidget(self._unit_warn)
        lay.addWidget(gb)

        gb = QGroupBox('其他工具(要时再用,都作用于左边的归档库)')
        gl = QGridLayout(gb); gl.setHorizontalSpacing(8); gl.setVerticalSpacing(2)
        for i, (btn, short, where) in enumerate([
                (self.btn_fix, '旧归档库、自己分好的都行',
                 '以前分好的归档库:手动放进新文件、挪动过,或以前版本没做全的,检查并补做'),
                (self.btn_accounts, '补做账户汇总、整理页、透视表',
                 '对归档库里的银行流水补做账户汇总表、整理页、透视表;已经做过的自动略过'),
                (self.btn_sync, '手动挪动 / 改名 / 删除后',
                 '你在归档库里手动挪动、改名、删除过文件:让归档记录跟上,涉及的人重新清洗'),
                (self.btn_between, '两人 / 两家人互转统计',
                 '流水清洗以后:选两个人(或两家人),按名下全部银行卡统计互相转了多少,附依据流水'),
                (self.btn_adjust, '归错了:换人、改类型、改名',
                 '不同意软件归的:列出归档库里的文件(可以只看最近一批),手动换到别的文件夹、改资料类型、改文件名和文件夹名;可以退回')]):
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.setMinimumWidth(0)
            r, col = divmod(i, 2)
            gl.addWidget(btn, r * 2, col)
            h = self._hint(short)
            h.setToolTip(where)
            gl.addWidget(h, r * 2 + 1, col)
            gl.setColumnStretch(col, 1)
        lay.addWidget(gb)

        gb = QGroupBox('设置(一般不用改)')
        gl = QVBoxLayout(gb); gl.setSpacing(6)
        self.lbl_set_sum = QLabel('')
        self.lbl_set_sum.setWordWrap(True)
        self.lbl_set_sum.setTextFormat(Qt.RichText)
        gl.addWidget(self.lbl_set_sum)
        r = _FlowLayout(6)
        self.btn_settings = QPushButton('⚙ 设置…')
        self.btn_settings.setToolTip('认人(名单、自动识别)、每人文件夹怎么分、文件名、'
                                     '命中多人、内容匹配、密码本、分类规则……')
        self.btn_settings.clicked.connect(self._open_settings)
        r.addWidget(self.btn_settings)
        self.btn_roster2 = QPushButton('✏ 名单…')
        self.btn_roster2.setToolTip('编辑人员名单(一般不用:身份证号、企业、归档库里已有的人都会自动认)')
        self.btn_roster2.clicked.connect(self._edit_roster)
        r.addWidget(self.btn_roster2)
        gl.addLayout(r)
        lay.addWidget(gb)
        lay.addStretch()
        return self._scroll_plain(page)

    def _open_settings(self, tab=0):
        """「⚙ 设置」:切到左侧导航的「设置」页(tab 0 = 常用,1 = 高级设置)。"""
        self._goto_page(2)
        self._set_tabs.setCurrentIndex(tab)

    def _refresh_settings_sum(self):
        if not hasattr(self, 'lbl_set_sum'):
            return
        summ, tidy = self._flow_opts()
        cat = self._unit_mode() == 'category'
        clean = '、'.join(x for x, on in (('账户汇总表', summ), ('整理页 + 透视表', tidy)) if on) if cat else ''
        auto = '、'.join(label for label, key in (('身份证号', 'auto_id'), ('企业', 'auto_company'),
                                                 ('智能识别', 'intelligent'), ('归档库已有的人', 'lib_roster'))
                         if self._ck[key].isChecked())
        rows = [('认人', (self.lbl_roster_sum.text() if hasattr(self, 'lbl_roster_sum') else '')
                 + (f';自动认:{auto}' if auto else '')),
                ('每人文件夹', (self.cmb_unit.currentText() if cat else
                           f'<span style="color:#B45309;"><b>{self.cmb_unit.currentText()}</b>'
                           '(不是默认的「按资料类型分」,银行流水不会清洗)</span>')
                 + (';精简文件名' if self.ck_short.isChecked() else '')
                 + (';疑似空值单独放' if self._ck['empty_detect'].isChecked() else '')
                 + (';重复的踢出去' if self._ck['kick_dups'].isChecked() else ''))]
        del clean
        if hasattr(self, '_unit_warn'):
            self._unit_warn.setVisible(not cat)
            self.lbl_unit_warn.setText(
                f'⚠ 设置里「每人文件夹」现在是<b>「{self.cmb_unit.currentText()}」</b>:'
                '账户汇总表、流水整理都不会做(要按资料类型分才有「银行流水」文件夹)。')
        # 不用表格:窄窗口里表格不折行会被裁掉;一行一项,自动折行
        self.lbl_set_sum.setText('<br>'.join(
            f'<span style="color:{TEXT_SEC};">{k}:</span>{v}' for k, v in rows))

    def _build_person_settings(self):
        page = QWidget()
        lay = QVBoxLayout(page); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)

        gb = QGroupBox('认人(一般不用改)')
        gl = QVBoxLayout(gb); gl.setSpacing(4)
        r = QHBoxLayout()
        self.lbl_roster_sum = QLabel('')
        r.addWidget(self.lbl_roster_sum, 1)
        self.btn_roster = QPushButton('✏ 编辑名单…')
        self.btn_roster.clicked.connect(self._edit_roster)
        r.addWidget(self.btn_roster)
        gl.addLayout(r)
        self.lbl_roster_names = self._hint('')
        gl.addWidget(self.lbl_roster_names)
        self._ck = dict(self._out_ck)
        for key, label, default in [
                ('lib_roster', '归档库里已有的人自动认', True),
                ('auto_id', '自动识别身份证号', True),
                ('auto_company', '自动识别企业(名称 / 信用代码)', True),
                ('intelligent', '智能识别人名', True)]:
            cb = QCheckBox(label); cb.setChecked(default); self._ck[key] = cb
            gl.addWidget(cb)
        self._ck['lib_roster'].toggled.connect(lambda _v: self._refresh_roster_summary())
        lay.addWidget(gb)

        gb = QGroupBox('怎么放(一般不用改)')
        gl = QVBoxLayout(gb); gl.setSpacing(4)
        r = QHBoxLayout(); r.setSpacing(6)
        r.addWidget(QLabel('每人文件夹里:'))
        self.cmb_unit = QComboBox()
        for mode, label, tip in [('category', '按资料类型分(推荐)', '按资料类型分'),
                                 ('subfolder', '按单位建子文件夹', '按单位建子文件夹'),
                                 ('prefix', '文件名前加【单位】,不分子文件夹', '文件名加【单位】前缀,不分子文件夹'),
                                 ('none', '不标注来源', '不标注来源')]:
            self.cmb_unit.addItem(label, mode)
            self.cmb_unit.setItemData(self.cmb_unit.count() - 1, TIPS.get(tip, ''), Qt.ToolTipRole)
        self.cmb_unit.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_unit.setMinimumContentsLength(8)
        self.cmb_unit.currentIndexChanged.connect(lambda _i: self._sync_flow_ck())
        r.addWidget(self.cmb_unit, 1)
        gl.addLayout(r)
        self.ck_short = QCheckBox('精简文件名')
        self.ck_short.setChecked(True)
        gl.addWidget(self.ck_short)
        cb = QCheckBox('疑似空值单独放')
        cb.setChecked(True)
        self._ck['empty_detect'] = cb
        gl.addWidget(cb)
        cb = QCheckBox('重复的踢出去(同一人名下内容相同的只留一份)')
        cb.setChecked(True)
        cb.setToolTip('不看文件名,看内容:\n'
                      '· 和已有文件完全相同的不再存放(列进《重复资料清单》);\n'
                      '· 内容相同、只是格式或标记不同的(另存过、涂了颜色、加了批注),放进同一位置的「重复副本」子文件夹;\n'
                      '· 同一份银行流水的副本 / 节选也挪进「重复副本」,只整理原件。\n'
                      '都不删除。')
        self._ck['kick_dups'] = cb
        gl.addWidget(cb)
        cb = QCheckBox('大流水先搁置(2 万笔以上只记下来,以后再整理)')
        cb.setChecked(False)
        cb.setToolTip('大流水整理(加整理页、透视表)几万笔要一两分钟一份。勾上后归档时先不整理它们,\n'
                      '只记进待整理清单,账户汇总照常算进去;以后在「工作台」或「🩺 整理已有文件夹」里接着整理。\n'
                      '不勾也可以在处理过程中点「⏸ 大流水先搁置」。')
        self._ck['defer_big'] = cb
        gl.addWidget(cb)
        cb = QCheckBox('流水表里长的内容自动换行')
        cb.setChecked(True)
        cb.setToolTip('勾上:摘要、对方户名、提示说明放不下的折成几行,全部看得见,行会变高。\n'
                      '不勾:一笔一行,放不下的内容点格子能看全。\n'
                      '改了以后,对以前整理过的再点一次「🩺 整理已有文件夹」就会跟着变。')
        cb.toggled.connect(screen.set_wrap)
        self._ck['wrap_text'] = cb
        gl.addWidget(cb)
        gl.addWidget(self._hint('账户汇总表、流水整理、人员信息表、先预览清单这几项在主界面右边直接勾。'))
        r = QHBoxLayout(); r.setSpacing(6)
        self.btn_more = QPushButton('高级设置…')
        self.btn_more.setToolTip('命中多人、内容匹配、按人拆分、去重、识别阈值、密码本、分类规则、模板……')
        self.btn_more.clicked.connect(lambda: self._set_tabs.setCurrentIndex(1))
        r.addWidget(self.btn_more)
        self.lbl_more = self._hint('')
        r.addWidget(self.lbl_more, 1)
        gl.addLayout(r)
        lay.addWidget(gb)
        return page

    def _build_organize_settings(self):
        page = QWidget()
        lay = QVBoxLayout(page); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        gb = QGroupBox('怎么整理')
        gl = QVBoxLayout(gb); gl.setSpacing(5)
        gl.addWidget(self._hint('把下载目录 / 移动硬盘里的杂乱文件按类型 + 时间整理好,'
                                '同时挑出重复、旧版本和垃圾文件。全过程记入台账,可一键撤销。'))
        lr = QHBoxLayout(); lr.setSpacing(6)
        lr.addWidget(QLabel('目录布局:'))
        self.cmb_layout = QComboBox()
        self.cmb_layout.setEditable(True)
        for tpl, desc in LAYOUT_PRESETS:
            self.cmb_layout.addItem(f'{tpl}      — {desc}', tpl)
        self.cmb_layout.setCurrentIndex(1)
        # 可编辑下拉框:文字太长时从头显示(否则只看见末尾的半个「}」)
        self.cmb_layout.currentIndexChanged.connect(
            lambda _i: self.cmb_layout.lineEdit().setCursorPosition(0))
        self.cmb_layout.lineEdit().setCursorPosition(0)
        self.cmb_layout.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_layout.setMinimumContentsLength(10)
        lr.addWidget(self.cmb_layout, 1)
        gl.addLayout(lr)
        gl.addWidget(self._hint('可用占位符: {类别} {年} {年月} {来源} {扩展名}(可直接编辑组合)'))
        opr = QHBoxLayout(); opr.setSpacing(12)
        self._rg_op = QButtonGroup(self)
        rb_mv = QRadioButton('移动(推荐)'); rb_mv.setChecked(True)
        self._rg_op.addButton(rb_mv, 0); opr.addWidget(rb_mv)
        rb_cp = QRadioButton('复制(保留原件)')
        self._rg_op.addButton(rb_cp, 1); opr.addWidget(rb_cp)
        opr.addStretch()
        gl.addLayout(opr)
        self._ckg = {}
        for key, label, default in [
                ('org_preview', '先预览清单,确认后再执行', True),
                ('org_smart_date', '按真实日期归类(拍摄时间 / 文件名日期)', True),
                ('org_keep_proj', '保护代码/工程目录(整体搬运不打散)', True),
                ('org_scan_only', '只出体检报告,不动文件', False)]:
            cb = QCheckBox(label); cb.setChecked(default); self._ckg[key] = cb
            gl.addWidget(cb)
        r = QHBoxLayout(); r.setSpacing(6)
        self.btn_more_org = QPushButton('⚙ 设置…')
        self.btn_more_org.setToolTip('挑出重复 / 旧版本 / 垃圾文件、清理空文件夹、大文件、解压、隐藏文件、分类规则……'
                                     '(在左侧「设置」页)')
        self.btn_more_org.clicked.connect(lambda: self._open_settings(0))
        r.addWidget(self.btn_more_org)
        r.addStretch()
        gl.addLayout(r)
        lay.addWidget(gb)
        lay.addStretch()
        return self._scroll_plain(page)

    # ---------- 对话框:名单 / 规则 ----------

    def _dialog(self, title, w, h):
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        roomy_dialog(dlg, w, h)
        return dlg

    @staticmethod
    def _close_row(dlg, lay):
        box = QDialogButtonBox()
        b = box.addButton('完成', QDialogButtonBox.AcceptRole)
        b.setDefault(True)
        box.rejected.connect(dlg.accept)
        box.accepted.connect(dlg.accept)
        lay.addWidget(box)

    def _build_roster_dialog(self):
        dlg = self._dlg_roster = self._dialog('人员名单', 760, 560)
        tl = QVBoxLayout(dlg); tl.setSpacing(6)
        tl.addWidget(self._hint(
            '归档库里已有的人会自动认,这里只需补充:第一次出现、文件名只写姓名的人;'
            '曾用名 / 小名;同名不同人(写上证号区分)。'))
        rb = QHBoxLayout()
        for txt, slot in [('从 Excel 导入...', self._import_roster)]:
            b = QPushButton(txt); b.clicked.connect(slot)
            rb.addWidget(b)
        rb.addStretch()
        self.lbl_roster = QLabel('')
        self.lbl_roster.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        rb.addWidget(self.lbl_roster)
        tl.addLayout(rb)
        self.txt_roster = QPlainTextEdit()
        self.txt_roster.setPlaceholderText(
            '# 每行一个人:姓名,身份证号,曾用名…\n'
            '# 同一个人的姓名、证号、曾用名任一命中,文件都归入 TA 的文件夹。\n'
            '# 企业:公司名称,统一社会信用代码(名称或代码任一命中都归同一文件夹)\n'
            '# 示例(去掉开头的#即生效):\n张三\n李四,110101199003078515\n王五,王小五,老王\n'
            '某某科技有限公司,91110108MA01AB2C3T')
        self.txt_roster.textChanged.connect(self._refresh_roster_summary)
        tl.addWidget(self.txt_roster, 1)
        self._close_row(dlg, tl)

    def _build_rules_dialog(self):
        dlg = self._dlg_rules = self._dialog('高级分类规则', 760, 420)
        al = QVBoxLayout(dlg); al.setSpacing(6)
        al.addWidget(self._hint('名单 / 智能识别都没认出时,按规则从上到下依次匹配,'
                                '命中的放进「归入」写的文件夹。按人归档和文件整理都用。'))
        self._rule_area = QScrollArea()
        self._rule_area.setWidgetResizable(True)
        self._rule_inner = QWidget()
        self._rule_layout = QVBoxLayout(self._rule_inner)
        self._rule_layout.setSpacing(2); self._rule_layout.setContentsMargins(0, 2, 0, 2)
        self._rule_layout.addStretch()
        self._rule_area.setWidget(self._rule_inner)
        self._rule_area.setMinimumHeight(100)
        al.addWidget(self._rule_area, 1)
        rb2 = QHBoxLayout(); rb2.setSpacing(8)
        b = QPushButton('+ 添加规则'); b.clicked.connect(self._add_rule)
        rb2.addWidget(b)
        rb2.addWidget(self._hint('每条规则前的勾 = 启用;不要的规则点它右边的 ✕ 删除。'))
        rb2.addStretch(); al.addLayout(rb2)
        self._close_row(dlg, al)
        dlg.finished.connect(lambda _r: self._refresh_rule_buttons())

    def _rules_button(self):
        b = QPushButton('高级分类规则…')
        b.clicked.connect(lambda: self._dlg_rules.exec())
        self._rule_btns = getattr(self, '_rule_btns', []) + [b]
        return b

    def _refresh_rule_buttons(self):
        n = len(self._get_rules())
        for b in getattr(self, '_rule_btns', []):
            b.setText(f'高级分类规则({n} 条)…' if n else '高级分类规则…')

    # ---------- 设置页(左侧导航「设置」):常用 / 高级设置 两个页签 ----------

    @staticmethod
    def _section(title, sub=''):
        gb = QGroupBox(title)
        lay = QVBoxLayout(gb); lay.setSpacing(6)
        if sub:
            h = QLabel(sub)
            h.setWordWrap(True)
            h.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
            lay.addWidget(h)
        return gb, lay

    def _build_settings_page(self):
        page = QWidget()
        lay = QVBoxLayout(page); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(6)
        lay.addWidget(self._hint('改动立即生效,下次开始时按这里的设置做;关掉软件也记住。'
                                 '一般不用改 —— 每次都要看的几项在「材料归档」右边直接勾。'))
        self._set_tabs = QTabWidget()
        lay.addWidget(self._set_tabs, 1)

        # 常用
        c = QWidget(); cl = QVBoxLayout(c); cl.setSpacing(8); cl.setContentsMargins(4, 8, 4, 8)
        cl.addWidget(self._group_label('按人归档'))
        cl.addWidget(self._build_person_settings())
        cl.addWidget(self._group_label('文件整理'))
        gb, gl = self._section('挑出什么、整理后清理')
        self._ckg = getattr(self, '_ckg', {})
        for key, label, default in [
                ('org_dup', '挑出重复文件(内容相同的只留一份,其余归入「重复文件」)', True),
                ('org_versions', '挑出旧版本(报告(1)/副本/最终版,旧的归入「旧版本」)', True),
                ('org_junk', '挑出垃圾文件(Thumbs.db/临时文件/未完成下载/空文件)', True),
                ('org_empty', '整理后清理空文件夹', True)]:
            cb = QCheckBox(label); cb.setChecked(default); self._ckg[key] = cb
            gl.addWidget(cb)
        cl.addWidget(gb)
        cl.addStretch()
        self._set_tabs.addTab(self._scroll_plain(c), '常用')

        # 高级设置
        a = QWidget(); al = QVBoxLayout(a); al.setSpacing(8); al.setContentsMargins(4, 8, 4, 8)
        al.addWidget(self._group_label('按人归档'))
        gb, ol = self._section('一个文件同时写了多个人时')
        self._rb_multi = QButtonGroup(self)
        r1 = QRadioButton('只放进最匹配的那个人(名字最长的优先)')
        r1.setChecked(True)
        self._rb_multi.addButton(r1, 0)
        ol.addWidget(r1)
        r2 = QRadioButton('每个人的文件夹各放一份')
        self._rb_multi.addButton(r2, 1)
        ol.addWidget(r2)
        al.addWidget(gb)

        gb, ol = self._section('深度处理', '比较慢,材料多时会拖长时间;一般不用开。')
        for key, label, default in [
                ('content_match', '内容匹配:读 Excel/Word/PDF/文本查人', False),
                ('split_excel', 'Excel 按人拆分:多人表按行拆每人一份(原表保留)', False),
                ('dedup', '内容去重:同文件夹内文件只留一份', False),
                ('auto_pw_txt', '把输入文件夹里的 .txt 也当候选密码本(txt 仍照常分类)', False)]:
            cb = QCheckBox(label); cb.setChecked(default); self._ck[key] = cb
            ol.addWidget(cb)
        al.addWidget(gb)

        gb, ol = self._section('识别阈值')
        ir = QHBoxLayout(); ir.setSpacing(6)
        ir.addWidget(QLabel('智能识别:同一姓名出现在'))
        self.spin_minfreq = QSpinBox()
        self.spin_minfreq.setRange(2, 999)
        self.spin_minfreq.setValue(10)
        self.spin_minfreq.setFixedWidth(64)
        ir.addWidget(self.spin_minfreq)
        ir.addWidget(QLabel('个以上文件才算人名'))
        ir.addStretch()
        ol.addLayout(ir)
        ir = QHBoxLayout(); ir.setSpacing(6)
        ir.addWidget(QLabel('智能识别额外排除词:'))
        self.txt_iexclude = QLineEdit()
        self.txt_iexclude.setPlaceholderText('逗号分隔,如:某某专案,某某工程(常见机构/地名已内置排除)')
        ir.addWidget(self.txt_iexclude, 1)
        ol.addLayout(ir)
        er = QHBoxLayout(); er.setSpacing(6)
        er.addWidget(QLabel('疑似空值:小于'))
        self.spin_emptykb = QSpinBox()
        self.spin_emptykb.setRange(1, 1024)
        self.spin_emptykb.setValue(10)
        self.spin_emptykb.setSuffix(' KB')
        self.spin_emptykb.setFixedWidth(84)
        er.addWidget(self.spin_emptykb)
        er.addStretch()
        ol.addLayout(er)
        ol.addWidget(self._hint('且无实质内容的银行交易流水(只有表头、"查无账户"等)才放「疑似空值」;'
                                '"查无"回函是 Word(十几 KB)时可调到 30 左右'))
        al.addWidget(gb)

        gb, ol = self._section('可疑交易粗筛', '账户汇总表「可疑交易」页、流水查看页「粗筛提示」的门槛;'
                                            '案件体量大的可调高,免得列出太多。改了以后重新清洗(或体检补做)才更新汇总表。')
        from .suspicious import DEFAULTS as _SD
        self.spin_sus = {}
        grid = QGridLayout(); grid.setHorizontalSpacing(6); grid.setVerticalSpacing(4)
        for i, (key, label, suffix, lo, hi, step) in enumerate([
                ('big', '大额存取现、和个人大额转账:单笔', ' 元以上', 1000, 100000000, 10000),
                ('consume', '大额消费(房产、车辆等):单笔', ' 元以上', 1000, 100000000, 10000),
                ('festival', '节日前后给个人转账:单笔', ' 元以上', 100, 10000000, 500),
                ('rare', '"不常往来":全部流水里只往来', ' 笔以内', 1, 100, 1),
                ('birthday', '生日转账(本人或对方生日前后,给个人 / 收个人):单笔', ' 元以上', 100, 10000000, 500),
                ('birthday_before', '生日转账:从生日前几天算起(含当天)', ' 天', 0, 30, 1),
                ('birthday_after', '生日转账:生日后几天也算', ' 天', 0, 30, 1),
                ('max_per_kind', '每类最多列', ' 笔', 10, 100000, 100)]):
            sp = QSpinBox()
            sp.setRange(lo, hi); sp.setSingleStep(step); sp.setValue(_SD[key])
            sp.setSuffix(suffix); sp.setGroupSeparatorShown(True)
            sp.setMinimumWidth(150)
            sp.setToolTip(f'默认 {_SD[key]:,}{suffix.strip()}')
            sp.valueChanged.connect(lambda _v: self._save_cfg_quiet())
            self.spin_sus[key] = sp
            lb = QLabel(label); lb.setWordWrap(True)
            grid.addWidget(lb, i, 0)
            grid.addWidget(sp, i, 1)
        grid.setColumnStretch(0, 1)
        ol.addLayout(grid)
        b = QPushButton('恢复默认门槛')
        b.setToolTip('5 万元 / 5 万元 / 2000 元 / 3 笔 / 生日 2000 元、前 3 天到当天 / 500 笔'
                     '(和 Case Intel 资金审查的默认值一致)')
        b.clicked.connect(lambda: [sp.setValue(_SD[k]) for k, sp in self.spin_sus.items()])
        ol.addWidget(b, 0, Qt.AlignLeft)
        al.addWidget(gb)

        gb, ol = self._section('解压上限', '防止异常压缩包(很小的包解出几百 GB)写满磁盘。超过上限的包不解压,'
                                         '放进「解压超限」并写明原因,其余照常。正常的大包被拦下时在这里调高,再导入一次。')
        from .extract_limits import DEFAULTS as _LD
        self.spin_lim, self._limits_cfg = {}, {}
        grid = QGridLayout(); grid.setHorizontalSpacing(6); grid.setVerticalSpacing(4)
        for i, (key, label, suffix, lo, hi, step) in enumerate([
                ('total_gb', '一个压缩包(含里面套的包)解压后最多', ' GB', 1, 10000, 10),
                ('file_gb', '单个文件最大', ' GB', 1, 10000, 1),
                ('files', '文件总数最多', ' 个', 1000, 10000000, 10000),
                ('ratio', '压缩比最高(正常材料很少超过 100)', ' 倍', 50, 100000, 100)]):
            sp = QSpinBox()
            sp.setRange(lo, hi); sp.setSingleStep(step); sp.setValue(_LD[key])
            sp.setSuffix(suffix); sp.setGroupSeparatorShown(True)
            sp.setMinimumWidth(150)
            sp.setToolTip(f'默认 {_LD[key]:,}{suffix}')
            sp.valueChanged.connect(lambda _v: self._save_cfg_quiet())
            self.spin_lim[key] = sp
            lb = QLabel(label); lb.setWordWrap(True)
            grid.addWidget(lb, i, 0)
            grid.addWidget(sp, i, 1)
        grid.setColumnStretch(0, 1)
        ol.addLayout(grid)
        ol.addWidget(self._hint('另外,磁盘剩余空间不到 1 GB 时会自动停止解压。'))
        b = QPushButton('恢复默认上限')
        b.setToolTip('总量 20 GB / 单个文件 2 GB / 10 万个文件 / 压缩比 500 倍')
        b.clicked.connect(lambda: [sp.setValue(_LD[k]) for k, sp in self.spin_lim.items()])
        ol.addWidget(b, 0, Qt.AlignLeft)
        al.addWidget(gb)

        gb, ol = self._section('密码本', '加密压缩包先用其中的密码自动尝试,不行再问你。'
                                         '主界面「🔑 密码本…」按钮也能选。')
        pwf = QHBoxLayout(); pwf.setSpacing(6)
        self.txt_pwfile = QLineEdit()
        self.txt_pwfile.setPlaceholderText('可选:含解压密码的 txt(每行一个,或「文件名: 密码」)')
        self.txt_pwfile.textChanged.connect(lambda _t: self._refresh_pw_button())
        pwf.addWidget(self.txt_pwfile, 1)
        b = QPushButton('选择密码本'); b.clicked.connect(self._choose_pw)
        pwf.addWidget(b)
        ol.addLayout(pwf)
        al.addWidget(gb)

        al.addWidget(self._group_label('文件整理'))
        gb, gl = self._section('文件整理专属')
        for key, label, default in [
                ('org_large', '把大文件单独归入「大文件」文件夹', False),
                ('org_extract', '顺带解开压缩包:把 zip/rar/7z 里的文件也一起整理', False),
                ('org_hidden', '包含隐藏文件(以 . 开头的文件)', False)]:
            cb = QCheckBox(label); cb.setChecked(default); self._ckg[key] = cb
            gl.addWidget(cb)
        sr = QHBoxLayout(); sr.setSpacing(6)
        sr.addWidget(QLabel('大文件阈值:'))
        self.spin_large = QSpinBox()
        self.spin_large.setRange(1, 100000)
        self.spin_large.setValue(100)
        self.spin_large.setSuffix(' MB')
        self.spin_large.setFixedWidth(110)
        sr.addWidget(self.spin_large)
        sr.addStretch()
        gl.addLayout(sr)
        dr = QHBoxLayout(); dr.setSpacing(6)
        dr.addWidget(QLabel('小于此体积不查重:'))
        self.spin_mindup = QSpinBox()
        self.spin_mindup.setRange(0, 1024 * 1024)
        self.spin_mindup.setValue(10)
        self.spin_mindup.setSuffix(' KB')
        self.spin_mindup.setFixedWidth(110)
        dr.addWidget(self.spin_mindup)
        dr.addStretch()
        gl.addLayout(dr)
        gl.addWidget(self._hint('空模板 / 配置文件内容相同是常态,太小的不查重免得误判;填 0 则不限。'))
        al.addWidget(gb)

        al.addWidget(self._group_label('两种模式共用'))
        gb, ol = self._section('分类规则与模板', '分类规则:名单 / 智能识别都没认出时,按扩展名、大小、日期、'
                                                 '文件名归入指定文件夹。模板 = 名单 + 全部选项,换个案子时一键切换。')
        r = QHBoxLayout(); r.setSpacing(8)
        r.addWidget(self._rules_button())
        for txt, slot in [('保存模板...', self._save_tpl), ('加载模板...', self._load_tpl)]:
            b = QPushButton(txt); b.clicked.connect(slot)
            r.addWidget(b)
        r.addStretch()
        ol.addLayout(r)
        al.addWidget(gb)

        gb, ol = self._section('⚠ 危险区', '会删东西的选项单独放在这里;默认都关。')
        gb.setStyleSheet('QGroupBox{background:#FEF2F2;border:1px solid #FCA5A5;}')
        cb = QCheckBox('⚠ 成功后删除压缩包(移入回收站)'); cb.setChecked(False); self._ck['delete_ok'] = cb
        ol.addWidget(cb)
        al.addWidget(gb)
        al.addStretch()
        self._set_tabs.addTab(self._scroll_plain(a), '高级设置')
        self._set_tabs.currentChanged.connect(lambda _i: self._refresh_plan())
        return page

    def _group_label(self, text):
        t = QLabel(text)
        t.setStyleSheet(f'color:{PRIMARY};font-weight:700;font-size:13px;margin-top:4px;')
        return t

    def _sep(self):
        f = QFrame()
        f.setFrameShape(QFrame.HLine)
        f.setStyleSheet(f'QFrame{{color:{BORDER};}}')
        f.setFixedHeight(1)
        return f

    # ---------- 名单摘要 / 归档库信息 / 密码本按钮 ----------

    def _library_people(self):
        out = self.txt_lib.text().strip()
        if not out or not os.path.isdir(out):
            return []
        try:
            from .pipeline import library_people
            return library_people(out)
        except Exception:
            return []

    def _refresh_lib_info(self):
        out = self.txt_lib.text().strip()
        if not out:
            self.lbl_lib_info.setText('选好后一直记住,以后的新反馈都并进来。')
        elif not os.path.isdir(out):
            self.lbl_lib_info.setText('新的归档库(开始归档时自动创建)。')
        elif keep.has_ledger(out):
            n = len(self._library_people())
            self.lbl_lib_info.setText(f'已有归档库 · {n} 个人员/企业 · 新反馈会并进原文件夹,导入过的自动跳过')
        else:
            self.lbl_lib_info.setText('这个文件夹还不是归档库(开始归档后就是)。')
        self._refresh_pending()
        self._refresh_roster_summary()
        if hasattr(self, 'txt_fix'):
            self._fix_default()
        if hasattr(self, '_pages') and self._pages.currentIndex() == 0:
            self._refresh_workbench()

    def _res_paths(self):
        """结果栏按钮作用的归档库:刚归档完的那个,否则左边显示的归档库。"""
        lib = self.txt_lib.text().strip() or getattr(self, '_last_out', '')
        unc = os.path.join(lib, '未分类') if lib else ''
        rep = marks.find(lib, '反馈核对表.xlsx') if lib else ''
        if not (rep and os.path.isfile(rep)):
            rep = getattr(self, '_last_report', '')
        return lib, unc, rep

    def _refresh_res_btns(self):
        """结果栏的按钮位置固定:按人归档时一直显示,用不上时变灰(悬停写明为什么);文件整理时不显示。"""
        if not hasattr(self, 'btn_res_pending'):
            return
        organize = self._mode() == 'organize'
        lib, unc, rep = self._res_paths()
        try:
            has_unc = bool(unc) and os.path.isdir(unc) and any(
                not n.startswith('.') for n in os.listdir(unc))
        except OSError:
            has_unc = False
        n = self._pending_count()
        state = [(self.btn_res_unclassified, has_unc, '归档库里没有未分类的文件'),
                 (self.btn_res_claim, has_unc and self._unit_mode() == 'category',
                  '归档库里没有未分类的文件' if not has_unc else '每人文件夹不是「按资料类型分」时不能认领'),
                 (self.btn_res_pending, bool(n), '没有跳过没整理的大流水'),
                 (self.btn_res_report, bool(rep) and os.path.isfile(rep), '归档库里还没有《反馈核对表》')]
        for b, ok, why in state:
            b.setVisible(not organize)
            b.setEnabled(ok)
            tip = b.property('tip0')
            if tip is None:
                tip = b.toolTip()
                b.setProperty('tip0', tip)
            b.setToolTip(tip if ok else (f'{tip}\n\n(现在不可用:{why})' if tip else f'现在不可用:{why}'))

    def _pending_count(self):
        out = self.txt_lib.text().strip()
        if not out or not keep.has(out, '待整理流水.json'):
            return 0
        try:
            from . import accounts
            return len(accounts.load_pending(out))
        except Exception:
            return 0

    def _refresh_pending(self):
        """归档库里有跳过没整理的大流水:按钮、菜单、结果栏都提示,点一下接着整理。"""
        n = self._pending_count()
        self.btn_accounts.setText('🏦 清洗银行流水' + (f'(待整理 {n})' if n else ''))
        self.btn_res_pending.setText(f'整理跳过的大流水({n})' if n else '整理跳过的大流水')
        self._refresh_res_btns()
        base = self.lbl_lib_info.text().split(' · <span style="color:#B45309;">')[0]
        self.lbl_lib_info.setText(base)
        if n:
            self.lbl_lib_info.setText(base +
                                      f' · <span style="color:#B45309;">有 {n} 份大流水还没整理'
                                      f'(点结果栏「整理跳过的大流水」,或「🩺 整理已有文件夹」)</span>')

    # ---------- 认领未分类 ----------

    def _claim_unclassified(self, d=None):
        """读「未分类」里的开户信息和流水,按户名 / 证号 / 卡号认出是谁;先列清单,确认后移过去并清洗。"""
        from . import tidyup
        d = d or self.txt_lib.text().strip()
        unc = os.path.join(d, '未分类') if d else ''
        if not unc or not os.path.isdir(unc):
            QMessageBox.information(self, '认领未分类', f'归档库里没有「未分类」文件夹:\n{d or "(没填)"}')
            return
        self._begin_job()
        self.lbl_result.setText('正在重新识别「未分类」里的文件(只出清单,不改动)……')

        def work():
            try:
                pl = tidyup.plan(d, log=self._log, progress=self._on_progress, cancel=self._cancel, roster=self._fix_roster(),
                                 everything=False)
            except Exception as e:
                self._log(f'读未分类失败: {e}')
                pl = None
            self._ui_call(lambda: self._claim_review(d, pl))

        threading.Thread(target=work, daemon=True).start()

    def _fix_roster(self):
        return Roster.from_text(self.txt_roster.toPlainText()) if hasattr(self, 'txt_roster') else None

    def _claim_review(self, d, pl, keys=None):
        """重新识别的清单:确认后才动。keys:体检里一起勾的其他事项(确认后接着做);None = 只认领「未分类」。"""
        from . import tidyup
        idle = {'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [], 'cancelled': True}
        if pl is None:
            self._on_accounts_done(d, idle)
            return
        only = None
        if pl['items'] or pl['renames']:
            only = self._claim_ask(pl)
            if only is None or (not only and not pl['renames'] and not keys):
                self._on_accounts_done(d, idle)
                return
        elif keys is None:
            self._on_accounts_done(d, idle)
            why = '\n'.join(f'  · {os.path.basename(x["rel"])}:{x["why"]}' for x in pl['left'][:15])
            QMessageBox.information(self, '认领未分类',
                                    f'「未分类」里看了 {pl["scanned"]} 份文件,没有能认出是谁的。'
                                    + (f'\n\n{why}' if why else ''))
            return
        summ, tidy = self._flow_opts()

        def work():
            try:
                res = tidyup.run(d, keys or set(), the_plan=pl, only=only or set(), summary=summ, tidy=tidy or bool(keys), log=self._log,
                                 progress=self._on_progress, cancel=self._cancel, monitor=self._flow_mon)
            except Exception as e:
                self._log(f'处理失败: {e}')
                res = {'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [d], 'cancelled': False,
                       'kind': 'checkup', 'moved': 0}
            self._ui_call(lambda: self._on_accounts_done(d, res))

        threading.Thread(target=work, daemon=True).start()

    def _claim_ask(self, pl):
        """列清单让人勾。返回勾选的相对位置集合;点「取消」返回 None。"""
        dlg = self._dialog('重新识别:确认后再动', 1080, 640)
        lay = QVBoxLayout(dlg)
        n_on = sum(1 for it in pl['items'] if it['on'])
        lay.addWidget(self._hint(
            f'重新看了 {pl["scanned"]} 份文件,有 {len(pl["items"])} 份和现在放的不一样,默认勾了 {n_on} 份。勾选的会挪到新位置'
            '(归档记录和流水原件跟着走),几个人的汇总表按人拆开、原表放「原始反馈」,文件名前面写着压缩包名的去掉,接着给涉及的人重新清洗流水、更新各种表。'
            '「要核对」里写了原因的请看一眼;不确定的去掉勾选。做完不满意,可以在体检窗口「↩ 退回上次整理」。'))
        if pl['renames']:
            t = '、'.join(f'「{a}」改为「{b}」' for a, b in pl['renames'][:6])
            h = QLabel(f'<b>补全文件夹名({len(pl["renames"])} 个)</b>:{t}' + (' 等' if len(pl['renames']) > 6 else ''))
            h.setWordWrap(True)
            lay.addWidget(h)
        t = self._claim_tree = QTreeWidget()
        t.setHeaderLabels(['文件', '现在在', '放到', '类型', '依据', '要核对'])
        t.setRootIsDecorated(False)
        for it in pl['items']:
            row = QTreeWidgetItem(t, [os.path.basename(it['rel']), it['from'], ('改名为 ' + it['newname']) if it['action'] == 'name' else ('拆给 ' if it['action'] == 'split' else '') + it['folder'],
                                      it['kind'], it['basis'], it['why']])
            row.setCheckState(0, Qt.Checked if it['on'] else Qt.Unchecked)
            row.setData(0, Qt.UserRole, it['rel'])
            row.setToolTip(0, it['rel'])
            row.setToolTip(2, row.text(2))
            row.setToolTip(5, it['why'])
        for j, w in enumerate((250, 130, 210, 90, 150, 230)):
            t.setColumnWidth(j, w)
        lay.addWidget(t, 1)
        if pl['left']:
            lay.addWidget(QLabel(f'<b>留在「未分类」的({len(pl["left"])} 份)</b>'))
            lt = QTreeWidget()
            lt.setHeaderLabels(['文件', '原因'])
            lt.setRootIsDecorated(False)
            for x in pl['left']:
                QTreeWidgetItem(lt, [os.path.basename(x['rel']), x['why']]).setToolTip(0, x['rel'])
            lt.setColumnWidth(0, 300)
            lt.setMaximumHeight(150)
            lay.addWidget(lt)
        box = QDialogButtonBox()
        ok = box.addButton('按勾选的处理', QDialogButtonBox.AcceptRole)
        box.addButton('取消', QDialogButtonBox.RejectRole)
        ok.setDefault(True)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        self._claim_dlg = dlg
        if dlg.exec() != QDialog.Accepted:
            return None
        return {t.topLevelItem(i).data(0, Qt.UserRole) for i in range(t.topLevelItemCount())
                if t.topLevelItem(i).checkState(0) == Qt.Checked}

    def _accounts_pending(self):
        """只整理待整理清单里的大流水(上次跳过 / 没整理成的),别的流水不动。"""
        from . import accounts
        d = self.txt_lib.text().strip()
        entries = accounts.load_pending(d) if d and os.path.isdir(d) else []
        if not entries:
            self._refresh_pending()
            QMessageBox.information(self, '整理跳过的大流水', '没有待整理的大流水:跳过的都已经整理好了。')
            return
        summ, _tidy = self._flow_opts()
        lines = '\n'.join(f'  · {e["file"]}({e.get("rows", 0):,} 笔,{e.get("why", "")} 于 {e.get("at", "")})'
                          for e in entries[:12]) + (f'\n  …… 共 {len(entries)} 份' if len(entries) > 12 else '')
        r = QMessageBox.question(
            self, '整理跳过的大流水',
            f'接着整理上次跳过或没整理成的 {len(entries)} 份大流水:\n\n{lines}\n\n'
            '只整理这几份,别的流水不动;' + ('涉及的人员顺带重新生成账户汇总表;' if summ else '') +
            '整理时同样会显示预计用时,还可以再跳过(跳过的继续留在清单里)。继续?',
            QMessageBox.Yes | QMessageBox.No)
        if r != QMessageBox.Yes:
            return
        self._begin_job()

        def work():
            try:
                res = accounts.run_pending(d, summary=summ, log=self._log, progress=self._on_progress,
                                           cancel=self._cancel, monitor=self._flow_mon)
            except Exception as e:
                self._log(f'整理失败: {e}')
                res = {'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [d],
                       'cancelled': False, 'kind': 'pending'}
            self._ui_call(lambda: self._on_accounts_done(d, res))

        threading.Thread(target=work, daemon=True).start()

    def _refresh_roster_summary(self):
        if not hasattr(self, 'lbl_roster_sum'):
            return
        roster = Roster.from_text(self.txt_roster.toPlainText()) \
            if hasattr(self, 'txt_roster') else Roster([])
        lib = self._library_people() if self._ck.get('lib_roster') is not None \
            and self._ck['lib_roster'].isChecked() else []
        # 名单里已经写了的不重复算(和归档时一致)
        known = {p.name for p in roster.persons} | {x for p in roster.persons for x in p.aliases}
        ids = {i for p in roster.persons for i in p.ids}
        lib = [(n, c) for n, c in lib if n not in known and not (c and c in ids)]
        parts = []
        if lib:
            parts.append(f'归档库已有 <b>{len(lib)}</b> 人')
        parts.append(f'名单 <b>{len(roster)}</b> 人')
        self.lbl_roster_sum.setText(' + '.join(parts))
        self._refresh_settings_sum()
        names = [p.name + (f'({"、".join(p.aliases)})' if p.aliases else '')
                 for p in roster.persons]
        names += [n for n, _c in lib]
        if names:
            shown = '、'.join(names[:8]) + (f' …共 {len(names)} 个' if len(names) > 8 else '')
            self.lbl_roster_names.setText(shown)
        else:
            self.lbl_roster_names.setText('没有名单也能用:身份证号、企业、智能识别、文件夹名都会认人。')

    def _edit_roster(self):
        self._dlg_roster.exec()
        self._refresh_roster_summary()

    def _refresh_pw_button(self):
        pf = self.txt_pwfile.text().strip()
        risk = ''
        if pf:
            from .pipeline import pw_book_risk
            try:
                risk = pw_book_risk(pf, self.txt_lib.text().strip(),
                                    list(self.inputs))
            except Exception:
                risk = ''
        self.btn_pw.setText((('⚠ ' if risk else '🔑 ') + f'密码本:{os.path.basename(pf)}') if pf
                            else '🔑 密码本…')
        self.btn_pw.setToolTip(risk or (pf or '加密压缩包先用密码本里的密码自动尝试'))
        self.btn_pw.setStyleSheet('color:#B45309;' if risk else '')

    def _pw_menu(self):
        m = QMenu(self)
        m.addAction('选择密码本…', self._choose_pw)
        if self.txt_pwfile.text().strip():
            m.addAction('不用密码本', lambda: self.txt_pwfile.setText(''))
        m.exec(self.btn_pw.mapToGlobal(self.btn_pw.rect().bottomLeft()))

    # ---------- 详细日志:单独的窗口(不挤占主界面,可拉大、可筛选) ----------

    def _build_log_window(self):
        self._log_lines = []                 # 原始日志行(筛选时按它重画)
        dlg = QDialog(self, Qt.Window)
        dlg.setWindowTitle('详细日志')
        dlg.resize(860, 520)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(10, 10, 10, 10)
        bar = QHBoxLayout(); bar.setSpacing(8)
        self.ck_log_brief = QCheckBox('只看提示和错误')
        self.ck_log_brief.setToolTip('只显示红色的错误和橙色的提示,其余的先藏起来(不会丢)')
        self.ck_log_brief.toggled.connect(lambda _v: self._redraw_log())
        bar.addWidget(self.ck_log_brief)
        self.ck_log_follow = QCheckBox('自动滚到最新')
        self.ck_log_follow.setChecked(True)
        self.ck_log_follow.setToolTip('取消后可以停在上面慢慢看,新日志照常记下')
        bar.addWidget(self.ck_log_follow)
        bar.addStretch()
        b = QPushButton('复制全部')
        b.setToolTip('把这次的全部日志复制到剪贴板(发给开发看时用)')
        b.clicked.connect(lambda: QApplication.clipboard().setText('\n'.join(self._log_lines)))
        bar.addWidget(b)
        b = QPushButton('打开日志文件夹')
        b.setToolTip('每次运行的完整日志另存在归档库的「软件记录/日志」里')
        b.clicked.connect(self._open_out)
        bar.addWidget(b)
        lay.addLayout(bar)
        hint = QLabel('最新的在最下面。红色是错误,橙色是提示,灰色是跳过 / 重复的文件。')
        hint.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        lay.addWidget(hint)
        # QPlainTextEdit + 行数上限:文件特别多时日志也不会把界面拖慢
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.log.setStyleSheet(
            f'QPlainTextEdit{{font-family:"Microsoft YaHei UI","PingFang SC",sans-serif;'
            f'font-size:13px;background:{CARD_BG};border:1px solid {BORDER};'
            f'border-radius:6px;padding:8px;}}')
        lay.addWidget(self.log, 1)
        dlg.finished.connect(lambda _r: self.btn_log.setChecked(False))
        self._log_dlg = dlg

    _LOG_STYLES = (
        (re.compile(r'\[错误\]|失败|出错|Error|Traceback'), 'color:#B91C1C;font-weight:600;'),
        (re.compile(r'\[提示\]|⚠|注意|跳过了整理|没整理成'), 'color:#B45309;'),
        (re.compile(r'\[重复\]|\[已导入过\]|\[去重\]|跳过$'), 'color:#6B7280;'),
        (re.compile(r'^(分类完成|完成|已生成|已整理|重复的踢出去)'), 'color:#15803D;font-weight:600;'),
    )

    def _log_html(self, line):
        import html
        esc = html.escape(line).replace('  ', '&nbsp;&nbsp;')
        for rx, css in self._LOG_STYLES:
            if rx.search(line):
                return f'<span style="{css}">{esc}</span>'
        return esc

    def _log_brief(self, line):
        return bool(self._LOG_STYLES[0][0].search(line) or self._LOG_STYLES[1][0].search(line))

    def _append_log_lines(self, lines):
        self._log_lines.extend(lines)
        if len(self._log_lines) > 20000:
            del self._log_lines[:len(self._log_lines) - 20000]
        if self.ck_log_brief.isChecked():
            lines = [x for x in lines if self._log_brief(x)]
        if not lines:
            return
        sb = self.log.verticalScrollBar()
        at_end = sb.value() >= sb.maximum() - 4
        self.log.appendHtml('<br>'.join(self._log_html(x) for x in lines))
        if self.ck_log_follow.isChecked() or at_end:
            sb.setValue(sb.maximum())

    def _redraw_log(self):
        lines = self._log_lines
        if self.ck_log_brief.isChecked():
            lines = [x for x in lines if self._log_brief(x)]
        self.log.clear()
        if lines:
            self.log.appendHtml('<br>'.join(self._log_html(x) for x in lines[-5000:]))
        sb = self.log.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _clear_log(self):
        self._log_lines = []
        self.log.clear()

    def _toggle_log(self, on):
        self.btn_log.setText('详细日志 ✕' if on else '详细日志 ↗')
        if on:
            self._log_dlg.show()
            self._log_dlg.raise_()
            self._log_dlg.activateWindow()
        else:
            self._log_dlg.hide()

    def _defer_big(self):
        mon = getattr(self, '_flow_mon', None)
        if mon is None:
            return
        n = mon.defer_all_now()
        self.btn_defer.setEnabled(False)
        self.btn_defer.setText('⏸ 已搁置大流水')
        self._log(f'[提示] 大流水先搁置:{n} 份正在等 / 正在整理的停下,后面再遇到的也不整理;'
                  '其余照常做完。以后在「工作台」或「🩺 整理已有文件夹」里接着整理。')

    # ---------- 输入操作 ----------

    def _add_input(self, path):
        path = (path or '').strip()
        if path:
            path = os.path.normpath(path)
        if not path or path in self.inputs:
            return
        if os.path.isdir(path):
            self.inputs.append(path)
            self.lst_inputs.addItem(f'📁 {path}')
        elif os.path.isfile(path):
            self.inputs.append(path)
            self.lst_inputs.addItem(f'📄 {path}')
        else:
            return
        self._auto_out()
        # 在工作台 / 设置页拖进来:转到「材料归档」页(工作台上拖的就是案件材料)
        if hasattr(self, '_pages') and not getattr(self, '_loading', False) and self._pages.currentIndex() != 1:
            if self._pages.currentIndex() == 0 and self._mode() == 'organize':
                self.cmb_mode.setCurrentIndex(0)
            self._goto_page(1)

    def _auto_out(self):
        """结果目录默认跟随「最后添加」的压缩包/文件所在目录(文件夹则放在该文件夹里);
        归档库、整理结果各自记:你选过(更换 / 手动输入)的那个不再自动变。"""
        if not self.inputs:
            return
        last = self.inputs[-1]
        base = last if os.path.isdir(last) else os.path.dirname(last)
        # 按人归档不带日期:同一收件目录里后续的反馈会自动合并到同一个结果目录
        if not self._manual['person']:
            self.txt_lib.setText(os.path.join(base, '分类结果'))
        if not self._manual['organize']:
            self.txt_org.setText(os.path.join(base, f'整理结果_{datetime.datetime.now():%Y%m%d}'))

    # 当前模式的结果目录(按人归档 = 归档库,文件整理 = 整理结果)
    @property
    def txt_out(self):
        return self.txt_org if self._mode() == 'organize' else self.txt_lib

    @property
    def _out_manual(self):
        return self._manual['organize' if self._mode() == 'organize' else 'person']

    @_out_manual.setter
    def _out_manual(self, v):
        self._manual['organize' if self._mode() == 'organize' else 'person'] = bool(v)

    def _set_manual(self, mode, on):
        self._manual[mode] = bool(on)
        if not on:                       # 清空 = 恢复跟随最后添加的材料
            self._auto_out()

    def _sync_library(self):
        """把你在结果目录里手动做的调整(挪动/改名/删除)写进归档记录,
        并刷新反馈核对表与文件名对照表。"""
        from .library import Library
        from .report import write_matrix_report, write_name_map
        out = self.txt_out.text().strip()
        if not out or not keep.has_ledger(out):
            QMessageBox.information(
                self, '提示', '输出目录里没有归档记录(归档记录.jsonl)。\n'
                              '请先选择按人归档的结果目录。')
            return
        self._begin_job()

        summ, tidy = self._flow_opts()

        def work():
            lib = Library(out, log=self._log)
            st = lib.sync(self._cancel)
            cum, cum_empty = lib.cumulative_matrix()
            write_matrix_report(out, cum, self._log, empty=cum_empty)
            from . import query_check
            query_check.update(out, log=self._log, cancel=self._cancel)
            write_name_map(out, lib.file_records(), self._log)
            # 挪动 / 删除过文件的人:账户汇总按现在的文件重做
            st['accounts'] = 0
            if (summ or tidy) and st.get('folders'):
                from . import accounts
                for f in sorted(st['folders']):
                    d = os.path.join(out, f)
                    if not os.path.isdir(os.path.join(d, accounts.FLOW_SUB)):
                        continue
                    try:
                        o, _r, _n = accounts.build(d, summary=summ, tidy=tidy, log=self._log)
                        st['accounts'] += bool(o)
                    except Exception as e:
                        self._log(f'  [提示] {f} 的账户汇总生成失败: {e}')
            self._ui_call(lambda: self._on_sync_done(st))

        threading.Thread(target=work, daemon=True).start()

    def _on_sync_done(self, st):
        self.btn_run.setEnabled(True)
        self._on_mode_changed()
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.lbl_prog.setVisible(False)
        self.lbl_plan.setVisible(True)
        QMessageBox.information(
            self, '同步完成',
            f'已核对 {st["checked"]} 个已归档文件:\n'
            f'· 你挪动/改名过的 {st["moved"]} 个,已更新到新位置\n'
            f'· 已不在归档库里的 {st["gone"]} 个,记为已删除\n'
            f'· 你手动放进来、未登记的 {st["unregistered"]} 个,保持原样\n\n'
            f'反馈核对表、文件名对照表已同步更新。以后导入新反馈前也会自动同步。'
            + (f'\n涉及的 {st["accounts"]} 人的账户汇总表已按现在的文件重新生成。'
               if st.get('accounts') else ''))

    def _flow_opts(self):
        """(账户汇总表, 流水整理版) 两个勾选。"""
        return (self._flow_ck['account_summary'].isChecked(),
                self._flow_ck['tidy_flows'].isChecked())

    def _accounts_only(self, d=None):
        """对已经分好的文件夹补做账户汇总 / 流水整理(不写归档记录)。
        不指定时就是上面显示的归档库;别的文件夹从按钮右边的小箭头选。"""
        from . import accounts
        summ, tidy = self._flow_opts()
        if not (summ or tidy):
            QMessageBox.information(self, '提示', '「怎么放」里的「账户汇总表」「流水整理」都没勾选。')
            return
        what = '、'.join(x for x, on in (('生成账户汇总表', summ),
                                          ('整理流水(加整理页、对手透视、透视表,原件留底在「流水原件」)', tidy)) if on)
        if d is None:
            d = self.txt_lib.text().strip()
            if not d or not os.path.isdir(d):
                r = QMessageBox.question(
                    self, '清洗银行流水',
                    f'上面的归档库还不存在:\n{d or "(没填)"}\n\n'
                    '要另选一个文件夹来清洗吗?(可以是之前的归档库、某个人的文件夹,或任意放着流水的文件夹)',
                    QMessageBox.Yes | QMessageBox.No)
                if r == QMessageBox.Yes:
                    self._accounts_pick(person=False)
                return
        kind, items = accounts.plan_folder(d)
        if kind == 'library':
            if not items:
                QMessageBox.information(self, '清洗银行流水',
                                        f'归档库里还没有「银行流水」:\n{d}\n\n先归档一批银行反馈再来清洗。')
                return
            ppl = [p for p, sub, _f in items if sub]
            unc = len(ppl) < len(items)
            names = '、'.join(os.path.basename(p) for p in ppl[:5]) + \
                (f' 等 {len(ppl)} 个' if len(ppl) > 5 else '')
            r = QMessageBox.question(
                self, '清洗银行流水',
                f'清洗这个归档库里的银行流水:\n{d}\n\n'
                f'共 {len(ppl)} 个人员/企业有「银行流水」:{names}\n'
                + ('另有「未分类」里的流水:也整理(加整理页、透视表),没认出是谁,不写账户汇总表。\n'
                   if unc and tidy else '') +
                f'将读取他们历次导入的全部流水,{what}。\n\n文件多时需要一些时间,可随时取消。继续?',
                QMessageBox.Yes | QMessageBox.No)
            if r != QMessageBox.Yes:
                return
        elif kind == 'person':
            r = QMessageBox.question(
                self, '清洗银行流水',
                f'清洗这个人的银行流水:\n{items[0][0]}\n\n将{what}。继续?',
                QMessageBox.Yes | QMessageBox.No)
            if r != QMessageBox.Yes:
                return
        else:
            r = QMessageBox.question(
                self, '清洗银行流水',
                f'清洗这个文件夹里的流水(不是归档库):\n{d}\n\n'
                f'里面的全部流水当作同一个对象,{what};汇总表放在这个文件夹里。继续?',
                QMessageBox.Yes | QMessageBox.No)
            if r != QMessageBox.Yes:
                return
        self._begin_job()

        def work():
            try:
                res = accounts.run_on_folder(d, summary=summ, tidy=tidy, log=self._log,
                                             progress=self._on_progress, cancel=self._cancel,
                                             monitor=self._flow_mon)
            except Exception as e:
                self._log(f'生成失败: {e}')
                res = {'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [d],
                       'cancelled': False, 'kind': kind}
            self._ui_call(lambda: self._on_accounts_done(d, res))

        threading.Thread(target=work, daemon=True).start()

    # ---------- 人员往来 ----------

    def _person_flows(self):
        """甲方、乙方各选一个人或一家几口,按名下全部银行卡统计互相转了多少。"""
        from . import person_flows as PF
        lib = self.txt_lib.text().strip()
        people = PF.people_in_library(lib) if lib and os.path.isdir(lib) else []
        if not people:
            QMessageBox.information(self, '提示', '上面的归档库里还没有带「银行流水」的人员。\n'
                                                  '请先「更换…」选已有的归档库,或先归档一批银行反馈。')
            return
        dlg = self._dialog('人员往来:甲方、乙方之间互相转了多少', 900, 600)
        lay = QVBoxLayout(dlg)
        lay.addWidget(self._hint(
            '两边各勾一个人,或勾一家几口(按名下全部银行卡统计)。归档库里没有的人,在下面填户名或账号。'
            '两边流水都有的同一笔(金额相同、3 天内)只算一次。结果存成 Excel 放在归档库里。'))
        cols = QHBoxLayout()
        lists, extras = {}, {}
        for key, title in (('A', '甲方(如张三一家)'), ('B', '乙方(如李四一家)')):
            v = QVBoxLayout()
            v.addWidget(QLabel(f'<b>{title}</b>'))
            lw = QListWidget()
            for f in people:
                it = QListWidgetItem(f)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Unchecked)
                lw.addItem(it)
            v.addWidget(lw, 1)
            ed = QLineEdit()
            ed.setPlaceholderText('归档库里没有的人:户名或账号,逗号分隔(可不填)')
            v.addWidget(ed)
            lists[key], extras[key] = lw, ed
            cols.addLayout(v, 1)
        lay.addLayout(cols, 1)
        dr = QHBoxLayout()
        from PySide6.QtCore import QDate
        from PySide6.QtWidgets import QDateEdit
        ck_date = QCheckBox('只看这段时间')
        ck_date.setToolTip('不勾 = 不限时间,统计全部流水')
        dr.addWidget(ck_date)
        d_from, d_to = QDateEdit(), QDateEdit()
        today = QDate.currentDate()
        for e, d0, lab in ((d_from, today.addYears(-3), '从'), (d_to, today, '到')):
            e.setCalendarPopup(True)
            e.setDisplayFormat('yyyy-MM-dd')
            e.setDate(d0)
            e.setEnabled(False)
            dr.addWidget(QLabel(lab))
            dr.addWidget(e)
        ck_date.toggled.connect(d_from.setEnabled)
        ck_date.toggled.connect(d_to.setEnabled)
        dr.addWidget(self._hint('(不勾 = 不限时间)'))
        dr.addStretch()
        lay.addLayout(dr)
        box = QDialogButtonBox()
        ok = box.addButton('统计', QDialogButtonBox.AcceptRole)
        ok.setToolTip('按两方名下全部银行卡统计往来,生成 Excel(汇总 / 按账户 / 逐笔明细 / 按月 / 依据流水)。')
        cancel = box.addButton('取消', QDialogButtonBox.RejectRole)
        cancel.setToolTip('不统计,关闭这个窗口。')
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        self._pf_dialog = (dlg, lists, extras, d_from, d_to, ck_date)   # 测试用
        while True:
            if dlg.exec() != QDialog.Accepted:
                return
            sel = {k: [lw.item(i).text() for i in range(lw.count())
                       if lw.item(i).checkState() == Qt.Checked] for k, lw in lists.items()}
            ext = {k: [e.text()] if e.text().strip() else [] for k, e in extras.items()}
            if set(sel['A']) & set(sel['B']):
                QMessageBox.warning(dlg, '提示', '同一个人不能同时在两方。')
                continue
            if not (sel['A'] or ext['A']) or not (sel['B'] or ext['B']):
                QMessageBox.warning(dlg, '提示', '两方都要至少勾一个人(或填户名 / 账号)。')
                continue
            dates = ['', '']
            if ck_date.isChecked():
                if d_from.date() > d_to.date():
                    QMessageBox.warning(dlg, '提示', '开始日期晚于结束日期,请改一下。')
                    continue
                dates = [d_from.date().toString('yyyy-MM-dd'), d_to.date().toString('yyyy-MM-dd')]
            break
        dlg.deleteLater()
        self._run_person_flows(lib, sel, ext, dates[0], dates[1])

    def _run_person_flows(self, lib, sel, ext, date_from='', date_to=''):
        from . import person_flows as PF
        self._begin_job()

        def work():
            res, err, out = None, '', ''
            try:
                self._log('人员往来:读取两方流水…')
                res = PF.run(lib, sel['A'], sel['B'], ext['A'], ext['B'], date_from, date_to,
                             log=self._log, cancel=self._cancel)
                out = PF.to_xlsx(res, PF.out_path(lib, res))
                self._log(res['summary']['text'])
                self._log(f'已生成:{out}')
            except InterruptedError:
                err = '已取消。'
            except Exception as e:
                err = str(e)
                self._log(f'人员往来统计失败: {e}')
            self._ui_call(lambda: self._on_person_flows_done(res, out, err))

        threading.Thread(target=work, daemon=True).start()

    def _on_person_flows_done(self, res, out, err):
        self.btn_run.setEnabled(True)
        self._on_mode_changed()
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.lbl_prog.setVisible(False)
        self.lbl_plan.setVisible(True)
        if err:
            self.lbl_result.setText(f'人员往来:{err}')
            QMessageBox.warning(self, '人员往来', err)
            return
        s = res['summary']
        self.lbl_result.setText(self._stamp() + ' '.join([
            self._chip(s['a2b'], f'元 甲→乙({s["a2b_count"]} 笔)'),
            self._chip(s['b2a'], f'元 乙→甲({s["b2a_count"]} 笔)')]))
        box = QMessageBox(self)
        box.setWindowTitle('人员往来')
        box.setText(s['text'] + f'\n\n共 {len(res["transfers"])} 笔,其中 {res["paired"]} 笔两边流水都有、'
                    f'已配成一笔。\n明细(按账户、逐笔、按月、依据流水、来源去向)见:\n{out}')
        b_open = box.addButton('打开 Excel', QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is b_open:
            self._open_path(out)

    def _accounts_pick(self, person=True):
        """「只做某个人…」(从归档库里选)/「其他放流水的文件夹…」。"""
        lib = self.txt_lib.text().strip()
        start = lib if person and os.path.isdir(lib) else ''
        if not person:
            dirs = [x for x in self.inputs if os.path.isdir(x)]
            start = dirs[-1] if dirs else start
        d = QFileDialog.getExistingDirectory(
            self, '选择某人的文件夹' if person else '选择放着流水的文件夹', start)
        if d:
            self._accounts_only(os.path.normpath(d))

    def _on_accounts_done(self, d, res):
        self.btn_run.setEnabled(True)
        self._on_mode_changed()
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.lbl_prog.setVisible(False)
        self.lbl_plan.setVisible(True)
        self._refresh_pending()
        try:
            self._show_accounts_msg(d, res)
        finally:
            self._fix_after_job()

    def _show_accounts_msg(self, d, res):
        if res.get('cancelled'):
            return
        msg = f'账户汇总表 {len(res["summaries"])} 份'
        if res.get('kind') == 'checkup':
            st = res.get('synced')
            msg = ((f'同步归档记录:挪动 / 改名 {st["moved"]} 个,记为已删除 {st["gone"]} 个。\n' if st else '')
                   + f'整理流水 {res["tidied"]} 份,账户汇总表 {len(res["summaries"])} 份')
            if not res['tidied'] and not res['summaries'] and st:
                msg = msg.split('\n')[0]
            res = dict(res, tidied=0)
        if res.get('moved') is not None and res.get('kind') == 'checkup':
            msg = f'重新识别:处理 {res["moved"]} 份,涉及 {res.get("claimed_people", 0)} 个人员/企业。\n' + msg
        if res.get('by_hand') and res.get('kind') == 'checkup':
            msg = f'按你改的处理了 {res.get("moved") or 0} 份文件。\n' + msg.split('\n', 1)[-1]
        if res.get('kind') == 'claim':
            msg = (f'从「未分类」移出 {res.get("moved", 0)} 份,放到 {res.get("people", 0)} 个人员/企业;'
                   f'留在未分类 {len(res.get("left") or [])} 份。\n' + msg)
        if res['tidied']:
            msg += f',新整理流水 {res["tidied"]} 份(原件在「流水原件」)'
        if res.get('skipped'):
            msg += f';{len(res["skipped"])} 份大流水按你的选择跳过了整理'
        msg += '。'
        if res.get('pending'):
            msg += (f'\n\n还有 {res["pending"]} 份大流水没整理,已记在待整理清单里。以后点「🩺 整理已有文件夹」'
                    '或结果栏的「整理跳过的大流水」,只整理这几份。')
        elif res.get('kind') == 'pending':
            msg += '\n\n待整理清单已清空。'
        if res.get('ask'):
            msg += (f'\n\n有 {res["ask"]} 对账号、卡号不全的账户可能是同一个,没有合并。到「流水查看」页选这个人,点黄色的'
                    '「🔗 是不是同一账户」确认。')
        left = res.get('left_loose')
        if left:
            from .library import LOOSE_DIR
            msg += (f'\n\n「{LOOSE_DIR}」里还剩 {len(left)} 个文件没有归档:' + '、'.join(os.path.basename(f) for f in left[:5])
                    + (' 等' if len(left) > 5 else '') + '。关掉正在打开它们的程序,再整理一次;子文件夹里的请自己挪到要放的位置。')
        if res['no_flow']:
            msg += f'\n{len(res["no_flow"])} 个没有认出流水(可能是 PDF / 扫描件 / 回函)。'
        if res['failed']:
            msg += f'\n{len(res["failed"])} 个生成失败,详见日志。'
        if res.get('backup'):
            msg += f'\n\n改写前的文件存在「软件记录」里;不满意可以在「🩺 整理已有文件夹」里点「↩ 退回上次整理」。'
        if len(res['summaries']) == 1:
            msg += f'\n\n{res["summaries"][0]}'
        elif res['summaries']:
            msg += f'\n\n在各人「银行流水」目录下,文件名以「账户汇总_」开头。'
        box = QMessageBox(self)
        box.setWindowTitle('生成完成')
        box.setText(msg)
        b_open = box.addButton('打开文件夹', QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is b_open:
            target = os.path.dirname(res['summaries'][0]) if len(res['summaries']) == 1 else d
            target = os.path.normpath(target)
            try:
                os.startfile(target)
            except Exception:
                QMessageBox.information(self, '提示', target)

    def _unit_mode(self):
        return self.cmb_unit.currentData() or 'category'

    def _set_unit_mode(self, mode):
        i = self.cmb_unit.findData(mode)
        self.cmb_unit.setCurrentIndex(i if i >= 0 else 0)

    def _add_archives(self):
        fs, _ = QFileDialog.getOpenFileNames(
            self, '选择压缩包', '',
            '压缩包 (*.zip *.7z *.rar *.tar *.gz *.tgz *.001);;所有文件 (*.*)')
        for f in fs:
            self._add_input(f)

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, '选择文件夹')
        if d:
            self._add_input(d)

    def _add_files(self):
        fs, _ = QFileDialog.getOpenFileNames(self, '选择文件', '', '所有文件 (*.*)')
        for f in fs:
            self._add_input(f)

    def _rm_inputs(self):
        for item in self.lst_inputs.selectedItems():
            row = self.lst_inputs.row(item)
            if row < len(self.inputs):
                del self.inputs[row]
            self.lst_inputs.takeItem(row)

    def _clr_inputs(self):
        self.inputs.clear()
        self.lst_inputs.clear()

    def _input_menu(self, pos):
        item = self.lst_inputs.itemAt(pos)
        if item:
            self.lst_inputs.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction('移除选中', self._rm_inputs)
        menu.addAction('清空全部', self._clr_inputs)
        menu.exec(self.lst_inputs.viewport().mapToGlobal(pos))

    def _setup_drop(self):
        """拖拽:拖到本窗口任意位置都可以(日志区、名单框、设置页、输出框……)。

        输入框、文本框等子控件默认会"吃掉"拖进来的文件(把路径当文字插入,
        或直接拒绝),所以在应用层装一个事件过滤器,凡是拖进本窗口的本地文件
        一律当作"添加输入"处理。"""
        self.setAcceptDrops(True)     # 列表本身见 _DropList
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _set_drop_hint(self, on):
        lst = self.lst_inputs
        lst.setStyleSheet(
            f'QListWidget{{border:2px dashed {PRIMARY};background:#EFF6FF;}}' if on else '')

    def eventFilter(self, obj, ev):
        t = ev.type()
        # 滚轮滑过下拉框 / 数字框时不改它的值(以前滚动设置栏时会把「每人文件夹」悄悄改成
        # 「按单位建子文件夹」):没点进去就把滚轮交给外面的滚动区
        if t == QEvent.Wheel and isinstance(obj, (QComboBox, QAbstractSpinBox)) and not obj.hasFocus():
            p = obj.parentWidget()
            while p is not None and not isinstance(p, QAbstractScrollArea):
                p = p.parentWidget()
            if p is not None:
                QApplication.sendEvent(p.verticalScrollBar(), ev)
            return True
        if t in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop, QEvent.DragLeave) \
                and isinstance(obj, QWidget) and (obj.window() is self or
                                                  obj.window().parent() is self):
            if t == QEvent.DragLeave:
                self._set_drop_hint(False)
                return False
            md = ev.mimeData()
            if md is not None and md.hasUrls() and \
                    any(u.isLocalFile() for u in md.urls()):
                if t == QEvent.Drop:
                    self._set_drop_hint(False)
                    _drop_urls(ev, self._task_drop)
                else:
                    self._set_drop_hint(True)
                    ev.acceptProposedAction()
                return True
        return super().eventFilter(obj, ev)

    def dragEnterEvent(self, e):
        _accept_urls(e)

    def dragMoveEvent(self, e):
        _accept_urls(e)

    def dropEvent(self, e):
        _drop_urls(e, self._task_drop)

    def _choose_out(self, mode=None):
        mode = mode or self._mode()
        edit = self.txt_org if mode == 'organize' else self.txt_lib
        title = '选择整理结果放到哪里' if mode == 'organize' else \
            '选择归档库(已有的归档库,或新建一个空文件夹)'
        d = QFileDialog.getExistingDirectory(self, title, edit.text().strip())
        if d:
            edit.setText(os.path.normpath(d))
            self._manual[mode] = True

    def _choose_pw(self):
        f, _ = QFileDialog.getOpenFileName(
            self, '选择密码本 txt', '', '文本 (*.txt);;所有文件 (*.*)')
        if f:
            self.txt_pwfile.setText(f)

    def _open_out(self):
        out = self.txt_out.text().strip()
        if out and os.path.isdir(out):
            try:
                os.startfile(out)
            except Exception:
                QMessageBox.information(self, '提示', f'结果目录:\n{out}')
        else:
            QMessageBox.warning(self, '提示', '这个目录还不存在(开始运行后才会创建)。')

    def _open_path(self, path):
        try:
            os.startfile(os.path.normpath(path))
        except Exception:
            QMessageBox.information(self, '提示', path)

    def _open_unclassified(self):
        d = self._res_paths()[1]
        if os.path.isdir(d):
            self._open_path(d)

    def _open_report(self):
        f = self._res_paths()[2]
        if f and os.path.isfile(f):
            self._open_path(f)

    # ---------- 名单导入 ----------

    def _import_roster(self):
        f, _ = QFileDialog.getOpenFileName(
            self, '选择名单 Excel', '',
            'Excel (*.xlsx *.xlsm);;所有文件 (*.*)')
        if not f:
            return
        try:
            roster = Roster.from_excel(f)
        except ImportError:
            QMessageBox.critical(self, '缺少依赖', '需安装 openpyxl:\npip install openpyxl')
            return
        except Exception as e:
            QMessageBox.critical(self, '导入失败', str(e))
            return
        if not roster.persons:
            QMessageBox.warning(self, '提示', '未识别到人员。')
            return
        lines = []
        for p in roster.persons:
            parts = [p.name] + p.ids + p.aliases
            lines.append(','.join(parts))
        self.txt_roster.appendPlainText('\n'.join(lines))
        self.lbl_roster.setText(f'已导入 {len(roster.persons)} 人')

    def _save_tpl(self):
        f, _ = QFileDialog.getSaveFileName(
            self, '保存任务模板', conf.template_dir(), '任务模板 (*.json)')
        if f:
            try:
                conf.save_template(f, self._gather_cfg())
            except Exception as e:
                QMessageBox.critical(self, '保存失败', str(e))

    def _load_tpl(self):
        f, _ = QFileDialog.getOpenFileName(
            self, '加载任务模板', conf.template_dir(),
            '任务模板 (*.json);;所有文件 (*.*)')
        if f:
            try:
                self._apply_cfg(conf.load_template(f))
            except Exception as e:
                QMessageBox.critical(self, '加载失败', str(e))

    # ---------- 高级规则 ----------

    def _add_rule(self):
        row_ct = len(self._rule_rows)
        row_w = QWidget()
        hl = QHBoxLayout(row_w); hl.setSpacing(6); hl.setContentsMargins(0, 2, 0, 2)
        ck = QCheckBox(); ck.setChecked(True); hl.addWidget(ck)
        ck.setToolTip('勾上 = 启用这条规则;不勾 = 暂时不用(规则保留)')
        cmb = QComboBox(); cmb.setFixedWidth(150)
        for v, label in [('ext', '扩展名'), ('size_gt', '文件大于'),
                          ('size_lt', '文件小于'), ('date_before', '修改早于'),
                          ('date_after', '修改晚于'), ('contains', '包含文字'),
                          ('regex', '正则匹配')]:
            cmb.addItem(label, v)
        hl.addWidget(cmb)
        hl.addWidget(QLabel('值'))
        val = QLineEdit(); val.setFixedWidth(120)
        hl.addWidget(val)
        hl.addWidget(QLabel('归入'))
        tgt = QLineEdit(); tgt.setFixedWidth(100)
        tgt.setPlaceholderText('文件夹名')
        hl.addWidget(tgt)
        warn = QLabel('')
        warn.setStyleSheet('color:#DC2626;font-size:12px;')
        hl.addWidget(warn)
        hl.addStretch()
        rm = QPushButton('✕')
        rm.setFixedWidth(28)
        rm.setToolTip('删除这条规则')
        hl.addWidget(rm)
        row = (ck, cmb, val, tgt)
        rm.clicked.connect(lambda: self._del_rule(row))
        cmb.currentIndexChanged.connect(lambda _i: self._check_rule_value(cmb, val, warn, hint=True))
        val.textChanged.connect(lambda _t: self._check_rule_value(cmb, val, warn))
        self._check_rule_value(cmb, val, warn, hint=True)
        self._rule_rows.append(row)
        # 插入到 stretch 前
        self._rule_layout.insertWidget(self._rule_layout.count() - 1, row_w)

    # 各类规则「值」的写法:示例(占位提示)+ 能不能用的检查
    _RULE_HINT = {'ext': ('如 pdf', '扩展名,不带点也行:pdf、docx'),
                  'size_gt': ('如 10MB', '数字加单位:500KB、10MB、1GB(不写单位按字节)'),
                  'size_lt': ('如 10KB', '数字加单位:500KB、10MB、1GB(不写单位按字节)'),
                  'date_before': ('如 2024-01-01', '日期:2024-01-01、20240101 或 2024'),
                  'date_after': ('如 2024-01-01', '日期:2024-01-01、20240101 或 2024'),
                  'contains': ('如 回执', '文件名里包含这些字(不分大小写)'),
                  'regex': ('如 ^回执\\d+', '正则表达式,匹配文件名(不分大小写)')}

    @staticmethod
    def _rule_value_error(t, v):
        """值写得对不对:对返回 '',不对返回原因。空值不算错(这条规则不生效)。"""
        import re as _re
        from .rules import _parse_date
        v = (v or '').strip()
        if not v:
            return ''
        if t in ('size_gt', 'size_lt'):
            if not _re.match(r'^\d+(\.\d+)?\s*(B|KB|MB|GB|K|M|G)?$', v.upper().replace(' ', '')):
                return '写法不对,如 10MB'
        elif t in ('date_before', 'date_after'):
            if _parse_date(v) is None:
                return '日期不对,如 2024-01-01'
        elif t == 'regex':
            try:
                _re.compile(v)
            except _re.error:
                return '正则写法有误'
        return ''

    def _check_rule_value(self, cmb, val, warn, hint=False):
        t = cmb.currentData()
        ph, tip = self._RULE_HINT.get(t, ('', ''))
        if hint:
            val.setPlaceholderText(ph)
            val.setToolTip(tip)
        err = self._rule_value_error(t, val.text())
        warn.setText(('⚠ ' + err + '(这条不生效)') if err else '')
        val.setStyleSheet('QLineEdit{border:1px solid #DC2626;}' if err else '')

    def _del_rule(self, row=None):
        """删除一条规则(每行右边的 ✕)。"""
        if row is None or row not in self._rule_rows:
            return
        row_w = row[0].parentWidget()
        self._rule_layout.removeWidget(row_w)
        row_w.deleteLater()
        self._rule_rows.remove(row)

    def _get_rules(self):
        rules = []
        for _ck, cmb, val, tgt in self._rule_rows:
            t = cmb.currentData()
            v = val.text().strip()
            if t and v and not self._rule_value_error(t, v):
                rules.append(Rule(t, v, tgt.text().strip(),
                                  cmb.parentWidget().findChild(QCheckBox).isChecked()))
        return rules

    # ---------- 点「开始」会做什么 / 会怎么分 ----------

    _PLACEHOLDER = {
        'person': ('把压缩包、装压缩包的文件夹,或自己解压过的材料文件夹拖到这里,\n'
                   '然后点下面的「▶ 开始归档」就行 —— 解压、按人归档、清洗银行流水、人员信息表一次做完。\n\n'
                   '新收到的材料也一样拖进来:在下面「结果放到」选以前的归档库,会并进去,导入过的自动跳过。\n'
                   '会得到什么见右边;点「❓ 会得到什么?」看示例。'),
        'organize': ('把要整理的文件夹(下载目录、移动硬盘……)拖到这里,\n'
                     '点「开始整理」:按类型、时间分好,挑出重复、旧版本、垃圾文件;默认移动,全程可撤销。'),
    }

    def _wire_plan(self):
        for cb in list(self._ck.values()) + list(self._ckg.values()) + [self.ck_short]:
            cb.toggled.connect(lambda _v: self._refresh_plan())
        self.cmb_unit.currentIndexChanged.connect(lambda _i: self._refresh_plan())
        self.cmb_layout.currentIndexChanged.connect(lambda _i: self._refresh_plan())
        self._rg_op.buttonToggled.connect(lambda *_: self._refresh_plan())
        self._refresh_plan()

    def _refresh_plan(self):
        if not hasattr(self, 'lbl_plan'):
            return
        organize = self._mode() == 'organize'
        self.lst_inputs.placeholder = self._PLACEHOLDER['organize' if organize else 'person']
        self.lst_inputs.viewport().update()
        if organize:
            g = self._ckg
            picks = '、'.join(n for k, n in (('org_dup', '重复'), ('org_versions', '旧版本'),
                                             ('org_junk', '垃圾文件'), ('org_large', '大文件')) if g[k].isChecked())
            lay = self.cmb_layout.currentText().split('—')[0].strip()
            if g['org_scan_only'].isChecked():
                text = '点「开始整理」:<b>只出体检报告,不动文件</b> —— 出一份报告(重复、垃圾、旧版本、各类型占用),不动任何文件。'
            else:
                text = (f'点「开始整理」:按 <b>{lay}</b> 把文件'
                        f'{"<b>复制</b>" if self._rg_op.checkedId() == 1 else "<b>移动</b>"}到「整理结果」'
                        + (f',挑出{picks}' if picks else '') + ';全程记台账,可一键撤销。')
            if g['org_preview'].isChecked():
                text += ' 先弹出预览清单,确认后才动文件。'
            self.lbl_plan.setText(text)
            return
        steps = ['解压(已解压的直接用)', '按人归档']
        unit = self._unit_mode()
        summ, tidy = self._flow_opts()
        if unit == 'category':
            steps += [x for x, on in (('账户汇总表', summ), ('流水整理 + 透视表', tidy)) if on]
        if self._ck['extract_info'].isChecked():
            steps.append('人员信息表')
        text = '点「开始归档」一次做完:' + ' → '.join(steps)
        if unit == 'category' and not (summ or tidy):
            text += '<span style="color:#B45309;">(银行流水不清洗)</span>'
        elif unit != 'category':
            text += ('<span style="color:#B45309;">(每人文件夹是「' + self.cmb_unit.currentText()
                     + '」,银行流水清洗只在「按资料类型分」时有)</span>')
        if self._ck['preview'].isChecked():
            text += '。先弹出预览清单,确认后才动文件'
        self._refresh_settings_sum()
        self.lbl_plan.setText(text + '。')

    def _show_howto(self):
        dlg = self._dialog('会得到什么?', 760, 620)
        lay = QVBoxLayout(dlg)
        if self._mode() == 'organize':
            html = ('<h3>文件整理:按类型、时间分</h3>'
                    '<p>目录布局按「怎么整理」里选的,例如 {类别}/{年}:</p><pre>'
                    '整理结果_20261209/\n  文档/2024/年度报告.docx\n  图片/2023/IMG_0001.jpg\n'
                    '  压缩包/2022/资料.zip\n  重复文件/…   旧版本/…   可清理/…\n</pre>'
                    '<p>默认<b>移动</b>,每一步记入台账,不满意点「↩ 撤销上次整理」全部还原。</p>')
        else:
            html = ('<h3>按人归档:每人 / 每个企业一个文件夹</h3>'
                    '<p><b>怎么认人</b>:文件名或所在文件夹里的身份证号、统一社会信用代码、公司名称,'
                    '名单里的姓名 / 曾用名,归档库里已有的人,同一姓名出现在很多文件里的人。'
                    '都认不出的放「未分类」,不会丢。</p>'
                    '<p><b>怎么放</b>(认得出的银行、单位写在文件名前面,压缩包名不写):</p><pre>'
                    '分类结果/                         ← 归档库\n'
                    '  张三_110101…851X/\n'
                    '    银行流水/                     ← 银行、支付机构的全部反馈\n'
                    '      【建设银行】交易明细_张三.xlsx   ← 原工作表 + 整理后流水 + 对手透视 + 透视表\n'
                    '      账户汇总_张三_软件生成.xlsx   ← 几个账户、各卡流水多大、当前余额、合计余额、按月收支、对手合计\n'
                    '      流水总表_张三_软件生成.xlsx   ← 几家银行的流水按时间排在一张表里\n'
                    '      流水原件/                   ← 清洗前的原件留底\n'
                    '    其他数据/                     ← 户籍、出入境、不动产、社保、税务……\n'
                    '      【公安局】户籍信息_张三.pdf\n'
                    '    疑似空值/                     ← 只有表头、"查无账户"的小流水回函\n'
                    '  某某科技有限公司_9111…/            ← 企业同样处理(含对公账户流水清洗)\n'
                    '  未分类/\n'
                    '  反馈核对表_软件生成.xlsx        ← 人 × 单位:哪个单位还没反馈谁\n'
                    '  人员信息表_软件生成.xlsx        ← 人员信息表:姓名、证件号、手机号、住址、单位信息、关联人、行程\n'
                    '  资产信息表_软件生成.xlsx        ← 房产、土地、车辆、保险、理财、股权、银行账户\n'
                    '  共同对手_软件生成.xlsx          ← 同时和案内几个人往来的对手\n'
                    '  补充调取线索_软件生成.xlsx      ← 可能没调取的账户、余额接不上的日期、起止时间不齐的账户\n'
                    '  案件数据包/                    ← 给 Case Intel 导入用,每次归档自动更新\n'
                    '  软件记录/                      ← 日志、备份、归档记录,平时不用看,别删\n'
                    '</pre>'
                    '<p><b>银行流水清洗</b>(右边可取消勾选):每人的银行流水做账户汇总表,'
                    '并在流水文件里加「整理后流水」「对手透视」和可拖动的「透视表」;理财等反复买进赎回不算收支。</p>'
                    '<p><b>人员信息表</b>(右边可取消勾选):从开户信息、户籍、工商登记、通讯录这类表格里摘出'
                    '姓名、证件号、手机号、住址、工作单位、职业,单位的信用代码、法定代表人、联系人、邮箱;'
                    '每人一行(手机号、住址去重,注明来源),另有逐条明细和「号码反查」'
                    '(同一个手机号 / 住址登记在几个人名下)。在别人材料里出现的家属、法定代表人等单独列为关联人。</p>'
                    '<p><b>以后</b>:收到新材料,拖进来再点「开始归档」,并进同一个归档库,导入过的自动跳过,'
                    '账户汇总表和人员信息表按累计的材料重做。旧版整理的、自己分好的文件夹,或手动往归档库里放了文件的,点「🩺 整理已有文件夹」:先体检,确认后再动。'
                    '「👥 人员往来」要你选人,所以不自动做。</p>'
                    '<p>勾着「先预览清单」时,开始后先弹出「哪个文件 → 哪个文件夹」的清单,确认后才动文件,'
                    '分错的可以在清单里直接改;归档以后发现不对,点「✏ 改归类 / 改名字」。</p>')
        t = QTextEdit()
        t.setReadOnly(True)
        t.setHtml(html)
        lay.addWidget(t, 1)
        self._close_row(dlg, lay)
        self._howto_dlg = dlg
        dlg.exec()
        dlg.deleteLater()

    def _sync_flow_ck(self):
        on = self._unit_mode() == 'category'
        for cb in self._flow_ck.values():
            cb.setEnabled(on)
            cb.setToolTip(cb.toolTip().split('\n(只在')[0] + ('' if on else
                          '\n(只在「按资料类型分」时有「银行流水」目录,现在不可用)'))

    # ---------- 配置 ----------

    def _gather_cfg(self):
        cfg = {
            'out_dir': self.txt_lib.text().strip(),
            'out_fixed': self._manual['person'],
            'org_out_dir': self.txt_org.text().strip(),
            'org_out_fixed': self._manual['organize'],
            'log_open': self.btn_log.isChecked(),
            'roster_text': self.txt_roster.toPlainText().rstrip('\n'),
            'multi_hit': 'first' if self._rb_multi.checkedId() == 0 else 'each',
            'unit_mode': self._unit_mode(),
            'short_names': self.ck_short.isChecked(),
            'layout_v46': True,
            'pw_txt_v502': True,
            'pw_file': self.txt_pwfile.text().strip(),
            'rules': [r.to_dict() for r in self._get_rules()],
            'intelligent_min_freq': self.spin_minfreq.value(),
            'intelligent_exclude': self.txt_iexclude.text().strip(),
            'empty_max_kb': self.spin_emptykb.value(),
            'sus_rules': {k: sp.value() for k, sp in self.spin_sus.items()},
            'extract_limits': dict(self._limits_cfg, **{k: sp.value() for k, sp in self.spin_lim.items()}),
            'work_mode': self._mode(),
            'page': self._pages.currentIndex() if hasattr(self, '_pages') else 0,
            'person_task': self._task(),
            'org_layout': self.cmb_layout.currentText().split('—')[0].strip(),
            'org_op_mode': 'copy' if self._rg_op.checkedId() == 1 else 'move',
            'org_large_mb': self.spin_large.value(),
            'org_min_dup_kb': self.spin_mindup.value(),
        }
        for k, cb in self._ckg.items():
            cfg[k] = cb.isChecked()
        for ck_key, cb in self._ck.items():
            cfg[ck_key] = cb.isChecked()
        return cfg

    def _save_cfg_quiet(self):
        """设置页上改了就存(清洗、体检在后台读配置里的门槛);打开软件恢复设置时不存。"""
        if getattr(self, '_loading', True):
            return
        try:
            conf.save_config(self._gather_cfg())
        except Exception:
            pass

    def _apply_cfg(self, cfg):
        try:
            mode = cfg.get('work_mode', 'person')
            if cfg.get('out_dir'):
                self.txt_lib.setText(cfg['out_dir'])
            org_dir = cfg.get('org_out_dir') or \
                (cfg.get('out_dir', '') if mode == 'organize' and 'org_out_dir' not in cfg else '')
            if org_dir:
                self.txt_org.setText(org_dir)
            # 已经是归档库的目录:当作你选定的,添加新材料时不再跟着变
            self._manual['person'] = bool(cfg.get('out_fixed', False)) or bool(
                cfg.get('out_dir') and keep.has_ledger(cfg['out_dir']))
            self._manual['organize'] = bool(cfg.get('org_out_fixed', False))
            pass                    # 详细日志改成单独窗口后,打开软件时不自动弹出
            if cfg.get('roster_text'):
                self.txt_roster.setPlainText(cfg['roster_text'] + '\n')
            self._rb_multi.button(0).setChecked(cfg.get('multi_hit','first')=='first')
            self._rb_multi.button(1).setChecked(cfg.get('multi_hit','first')=='each')
            self._set_unit_mode(cfg.get('unit_mode', 'category'))
            self.ck_short.setChecked(bool(cfg.get('short_names', True)))
            self.txt_pwfile.setText(cfg.get('pw_file', ''))
            self.spin_minfreq.setValue(int(cfg.get('intelligent_min_freq', 10)))
            self.spin_emptykb.setValue(int(cfg.get('empty_max_kb', 10)))
            from .suspicious import DEFAULTS as _SD
            for k, sp in self.spin_sus.items():
                try:
                    v = (cfg.get('sus_rules') or {}).get(k)
                    sp.setValue(int(_SD[k] if v in (None, '') else v))
                except (TypeError, ValueError):
                    sp.setValue(_SD[k])
            from .extract_limits import DEFAULTS as _LD
            got = cfg.get('extract_limits') or {}
            self._limits_cfg = {k: v for k, v in got.items() if k not in self.spin_lim}
            for k, sp in self.spin_lim.items():
                try:
                    sp.setValue(int(got.get(k) or _LD[k]))
                except (TypeError, ValueError):
                    sp.setValue(_LD[k])
            self.txt_iexclude.setText(str(cfg.get('intelligent_exclude', '')))
            self.cmb_mode.setCurrentIndex(1 if mode == 'organize' else 0)
            lay_txt = cfg.get('org_layout', '')
            if lay_txt:
                idx = self.cmb_layout.findData(lay_txt)
                if idx >= 0:
                    self.cmb_layout.setCurrentIndex(idx)
                else:
                    self.cmb_layout.setEditText(lay_txt)
            self._rg_op.button(1 if cfg.get('org_op_mode') == 'copy'
                               else 0).setChecked(True)
            self.spin_large.setValue(int(cfg.get('org_large_mb', 100)))
            self.spin_mindup.setValue(int(cfg.get('org_min_dup_kb', 10)))
            for k, cb in self._ckg.items():
                cb.setChecked(bool(cfg.get(k, cb.isChecked())))
            self._task_idx = int(cfg.get('person_task', 0)) if cfg.get('person_task') in (0, 1, 2) else 0
            self._on_mode_changed()
            # 所有 checkbox 统一迭代设置
            for ck_key, cb in self._ck.items():
                cb.setChecked(bool(cfg.get(ck_key, cb.isChecked())))
            # 加载规则(先清掉现有的,加载模板时不叠加)
            for _ck2, _cmb, _val, _tgt in list(self._rule_rows):
                row_w = _ck2.parentWidget()
                self._rule_layout.removeWidget(row_w)
                row_w.deleteLater()
            self._rule_rows.clear()
            for d in cfg.get('rules', []):
                self._add_rule()
                _ck, cmb, val, tgt = self._rule_rows[-1]
                idx = cmb.findData(d.get('rule_type', 'ext'))
                if idx >= 0:
                    cmb.setCurrentIndex(idx)
                val.setText(d.get('value', ''))
                tgt.setText(d.get('target', ''))
                cmb.parentWidget().findChild(QCheckBox).setChecked(
                    bool(d.get('enabled', True)))
            self._refresh_rule_buttons()
            self._sync_flow_ck()
            self._refresh_lib_info()
        except Exception:
            pass

    # ---------- 日志 / 进度 ----------

    def _log(self, msg):
        """可在任意线程调用:先进缓冲,由主线程每 100ms 批量刷到日志框。"""
        with self._log_lock:
            self._log_buf.append(str(msg))
        if in_main_thread():
            self._flush_ui()

    # ---------- 大流水清洗小窗:预计用时、选择跳过 ----------

    def _show_big_dialog(self):
        if getattr(self, '_big_dlg', None) is None:
            if getattr(self, '_flow_mon', None) is not None and self._flow_mon.has_jobs():
                self._open_big_dialog()
            return
        self._refresh_big_dialog()
        self._big_dlg.show()
        self._big_dlg.raise_()

    def _check_big_flows(self):
        if not self.btn_cancel.isEnabled():
            self.btn_defer.setVisible(False)
        mon = getattr(self, '_flow_mon', None)
        if mon is None or not mon.has_jobs():
            self.btn_big.setVisible(False)
            return
        rows, _left = mon.snapshot()
        active = sum(1 for r in rows if r[5] in ('等待', '进行中', '跳过中'))
        self.btn_big.setVisible(True)
        self.btn_big.setText(f'⏳ 大流水(还剩 {active} 份)' if active else '⏳ 大流水(已完成)')
        dlg = getattr(self, '_big_dlg', None)
        if dlg is None and not self._big_seen:
            self._big_seen = True
            self._open_big_dialog()
        elif dlg is not None and dlg.isVisible():
            self._refresh_big_dialog()

    def _open_big_dialog(self):
        from .accounts import _fmt_secs  # noqa: F401
        dlg = self._big_dlg = QDialog(self)
        dlg.setWindowTitle('大流水清洗(在后台进行)')
        dlg.setModal(False)
        roomy_dialog(dlg, 860, 420)
        lay = QVBoxLayout(dlg)
        self._big_lbl = QLabel('')
        self._big_lbl.setWordWrap(True)
        lay.addWidget(self._big_lbl)
        t = self._big_tree = QTreeWidget()
        t.setHeaderLabels(['状态', '笔数', '预计用时', '已用', '人员 / 企业', '文件'])
        t.setRootIsDecorated(False)
        t.setAlternatingRowColors(True)
        lay.addWidget(t, 1)
        lay.addWidget(self._hint('跳过的流水不整理(原文件不动;正在做的会停下并恢复原样),账户汇总照常把它算进去;'
                                 '以后想整理,点「🩺 整理已有文件夹」,会列出来。'))
        box = QDialogButtonBox()
        b1 = box.addButton('跳过勾选的', QDialogButtonBox.ActionRole)
        b1.setToolTip('勾选的大流水不整理了:还没开始的直接跳过,正在做的停下来、文件恢复原样。')
        b1.clicked.connect(lambda: self._skip_big(False))
        b2 = box.addButton('剩下的大流水全部跳过', QDialogButtonBox.ActionRole)
        b2.setToolTip('还没做完的大流水全部不整理了(账户汇总照常)。')
        b2.clicked.connect(lambda: self._skip_big(True))
        b3 = box.addButton('关闭(后台继续)', QDialogButtonBox.RejectRole)
        b3.setToolTip('关掉这个小窗,大流水在后台照常整理。')
        box.rejected.connect(dlg.hide)
        lay.addWidget(box)
        self._big_rows = {}
        self._big_ver = -1
        self._refresh_big_dialog()
        dlg.show()

    def _refresh_big_dialog(self):
        from .accounts import _fmt_secs
        mon = self._flow_mon
        rows, left = mon.snapshot()
        t = self._big_tree
        for path, person, fname, nrec, est, status, used in rows:
            it = self._big_rows.get(path)
            if it is None:
                from .library import parse_folder
                it = QTreeWidgetItem(t, ['', f'{nrec:,}', '', '', parse_folder(person)[0] or person, fname])
                it.setData(0, Qt.UserRole, path)
                it.setToolTip(5, path)
                it.setToolTip(4, person)
                it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                self._big_rows[path] = it
            it.setText(0, status)
            it.setText(2, _fmt_secs(est))
            it.setText(3, _fmt_secs(used) if used else '')
            can = status in ('等待', '进行中')
            if can:
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                if it.data(0, Qt.CheckStateRole) is None:
                    it.setCheckState(0, Qt.Unchecked)
            elif it.data(0, Qt.CheckStateRole) is not None:
                it.setData(0, Qt.CheckStateRole, None)
        if self._big_ver != mon.version:
            self._big_ver = mon.version
            fit_tree_columns(t)
        active = [r for r in rows if r[5] in ('等待', '进行中', '跳过中')]
        if active:
            self._big_lbl.setText(
                f'有 {len(rows)} 份大流水,在后台整理(同时最多 {mon.workers} 份),其他流水照常先做。'
                f'<br>还剩 {len(active)} 份,<b>预计还需约 {_fmt_secs(left)}</b>(按这台电脑的实际速度校准)。'
                '不想等可以勾选后跳过。')
        else:
            self._big_lbl.setText(f'{len(rows)} 份大流水都处理完了(完成 '
                                  f'{sum(1 for r in rows if r[5] == "完成")} 份,跳过 '
                                  f'{sum(1 for r in rows if r[5] == "已跳过")} 份)。')

    def _skip_big(self, all_left):
        paths = []
        for path, it in self._big_rows.items():
            if all_left or it.checkState(0) == Qt.Checked:
                paths.append(path)
        if not paths:
            QMessageBox.information(self._big_dlg, '提示', '先勾选要跳过的大流水。')
            return
        self._flow_mon.request_skip(paths)
        self._refresh_big_dialog()

    def _flush_ui(self):
        """(主线程)把缓冲的日志和最新进度刷到界面。"""
        with self._log_lock:
            buf, self._log_buf = self._log_buf, []
            prog, self._prog_state = self._prog_state, None
        if buf:
            if len(buf) > 5000:          # 一次涌入太多:只显示最后一段
                buf = [f'…(省略 {len(buf) - 5000} 行,完整内容见输出目录的日志文件)'] \
                    + buf[-5000:]
            self._append_log_lines(buf)
        if prog:
            self._apply_progress(*prog)

    _PHASES = {'extract': ('解压', 0, 0.5), 'classify': ('匹配', 0.5, 0.2),
               'scan': ('扫描', 0.0, 0.15), 'health': ('体检', 0.15, 0.45),
               'place': ('归档', 0.7, 0.3), 'accounts': ('账户汇总', 0.0, 1.0)}

    def _on_progress(self, phase, cur, total):
        """可在任意线程调用:只记下最新进度,由主线程定时刷新。"""
        with self._log_lock:
            self._prog_state = (phase, cur, total)

    def _apply_progress(self, phase, cur, total):
        name, base, span = self._PHASES.get(phase, (phase, 0, 1))
        pct = int((base + cur / total * span if total else base) * 100)
        self.progress.setVisible(True)
        self.lbl_plan.setVisible(False)
        self.progress.setValue(pct)
        self.lbl_prog.setVisible(True)
        self.lbl_prog.setText(f'{pct}% · {name} {cur}/{total}')
        self.link_progress(phase, cur, total)

    # ---------- 后台交互 ----------

    def _ask_password(self, archive_name, attempt):
        """后台线程调用:在主线程弹密码框,阻塞等待用户输入。"""
        def _prompt():
            if attempt > 1:
                msg = f'密码错误,请重新输入。\n\n'
            else:
                msg = f'该压缩包有密码。\n\n'
            msg += f'「{archive_name}」需要解压密码:\n(取消→放入"暂未解压")'
            self._flush_ui()
            pwd, ok = QInputDialog.getText(
                self, '需要解压密码', msg,
                QLineEdit.Password, '')
            return pwd if ok else None

        return self._bridge.call_sync(lambda: self.link_wait('password', _prompt))

    def _confirm_plan(self, plan):
        """后台线程调用:在主线程弹预览对话框,阻塞等待确认。"""
        def _show():
            self._flush_ui()
            dlg = QDialog(self)
            dlg.setWindowTitle(f'预览归档计划(共 {len(plan)} 个文件)')
            roomy_dialog(dlg, 1180, 640)
            lay = QVBoxLayout(dlg)
            tip = QLabel('双击「归入文件夹」「存为」可直接改;选中多行(Ctrl/Shift)后'
                         '点「改归到…」可批量改。改动只影响本次归档。')
            tip.setStyleSheet(f'color:{TEXT_SEC};')
            lay.addWidget(tip)
            tree = QTreeWidget()
            show_new = any(getattr(i, 'new_name', '') for i in plan)
            tree.setHeaderLabels(['文件名', '来源单位', '归入文件夹', '命中方式']
                                 + (['存为(精简后的文件名)'] if show_new else []))
            tree.setAlternatingRowColors(True)
            tree.setRootIsDecorated(False)
            tree.setSelectionMode(QTreeWidget.ExtendedSelection)
            tree.setEditTriggers(QTreeWidget.NoEditTriggers)
            rows = []       # (QTreeWidgetItem, PlanItem)
            # 需要核对的(不是靠名单 / 证号直接认出来的)排在最前,标黄;不拦流程
            n_doubt = sum(1 for i in plan if getattr(i, 'doubt', ''))
            if n_doubt:
                warn = QLabel(f'⚠ 需要核对 {n_doubt} 个:不是靠名单或文件名里的证号直接认出来的,'
                              f'已排在最前并标黄,看「命中方式」一列的原因。不改也可以直接执行,'
                              f'事后在反馈核对表的「本次需要核对」页还能查到。')
                warn.setWordWrap(True)
                warn.setStyleSheet('background:#FEF3C7;color:#92400E;border:1px solid #FCD34D;'
                                   'border-radius:6px;padding:6px 10px;font-weight:bold;')
                lay.addWidget(warn)
            ordered = sorted(plan, key=lambda i: 0 if getattr(i, 'doubt', '') else 1)
            doubt_bg = QColor('#FEF3C7')
            for item in ordered:
                cols = [item.fname, item.unit, item.display_target(),
                        getattr(item, 'preview_via', lambda: item.via)()]
                if show_new:
                    cols.append(getattr(item, 'new_name', '') or item.fname)
                it = QTreeWidgetItem(tree, cols)
                it.setToolTip(0, item.fname)    # 鼠标停留看完整文件名
                if show_new:
                    it.setToolTip(4, cols[4])
                if item.action == 'place':      # 拆分行不支持手改
                    it.setFlags(it.flags() | Qt.ItemIsEditable)
                if getattr(item, 'doubt', ''):
                    for c in range(len(cols)):
                        it.setBackground(c, doubt_bg)
                    it.setToolTip(3, '需要核对:' + item.doubt)
                rows.append((it, item))
            # 列宽按内容定,文字多时出现横向滚动条,不再被截成省略号
            fit_tree_columns(tree)

            from . import adjust
            lib_dir = self.txt_lib.text().strip()
            have = adjust.folders(lib_dir) if lib_dir and os.path.isdir(lib_dir) else []

            def _dbl(it, col):
                if col in (2, 4) and (it.flags() & Qt.ItemIsEditable):
                    tree.editItem(it, col)
            tree.itemDoubleClicked.connect(_dbl)
            lay.addWidget(tree)

            btn_box = QDialogButtonBox()
            btn_re = btn_box.addButton('改归到…', QDialogButtonBox.ActionRole)

            def _reassign():
                sel = [s for s in tree.selectedItems()
                       if s.flags() & Qt.ItemIsEditable]
                if not sel:
                    QMessageBox.information(dlg, '提示',
                                            '请先选中要改的行(拆分行不可改)。')
                    return
                folders = sorted({t for _it, pi in rows
                                  for t in pi.targets} | {'未分类'} | set(have))
                choice, ok = QInputDialog.getItem(
                    dlg, '改归到', '目标文件夹(可直接输入新名称):',
                    folders, 0, True)
                if ok and choice.strip():
                    for s in sel:
                        s.setText(2, choice.strip())
            btn_re.clicked.connect(_reassign)

            btn_ok = btn_box.addButton('确认执行', QDialogButtonBox.AcceptRole)
            btn_no = btn_box.addButton('取消', QDialogButtonBox.RejectRole)
            n_un = sum(1 for i in plan if i.targets == ['未分类'])
            lbl = QLabel(f'未分类: {n_un} 个' + (f' · 需要核对: {n_doubt} 个' if n_doubt else ''))
            lbl.setStyleSheet(f'color:{TEXT_SEC};')
            btn_box.layout().insertWidget(0, lbl)
            btn_box.accepted.connect(lambda: (setattr(dlg, '_ok', True), dlg.accept()))
            btn_box.rejected.connect(lambda: (setattr(dlg, '_ok', False), dlg.reject()))
            lay.addWidget(btn_box)
            dlg._ok = False
            dlg.exec()
            dlg.deleteLater()           # 在主线程销毁,见 __init__ 中 gc 的说明
            # 确认后把界面上的修改写回归档计划
            if dlg._ok:
                for it, pi in rows:
                    if pi.action != 'place':
                        continue
                    if show_new and it.text(4).strip() != (pi.new_name or pi.fname):
                        name, err = adjust.check_name(it.text(4), pi.fname)
                        if not err:
                            pi.hand_name = pi.new_name = name
                    txt = it.text(2).strip()
                    if txt and txt != pi.display_target():
                        new_targets = [safe_rel_path(t.strip())
                                       for t in re.split(r'[、,，;；]', txt)
                                       if t.strip()]
                        if new_targets:
                            pi.targets = new_targets
                            pi.via += '·手改'
            return dlg._ok

        if self.link_skip_review(plan):
            return True
        return self._bridge.call_sync(lambda: self.link_wait('review', _show))

    # ---------- 运行 ----------

    def _cancel_job(self):
        self._cancel.set()
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setText('正在取消...')

    # ---------- 工作模式 ----------

    def _mode(self):
        return self.cmb_mode.currentData() or 'person'

    def _on_mode_changed(self, _idx=0):
        organize = (self._mode() == 'organize')
        self.btn_run.setText('▶  开始整理' if organize else '▶  开始归档')
        self.btn_run.setToolTip(TIPS['▶  开始整理' if organize else '▶  开始归档'])
        self._show_mode(organize)
        self._refresh_plan()
        # 换模式 = 去那个模式的工作页(打开软件恢复设置时不跳)
        if not getattr(self, '_loading', False):
            self._goto_page(1)
        else:
            self._sync_nav()

    def _show_mode(self, organize):
        self._sync_nav()
        self._stack_out.setCurrentIndex(1 if organize else 0)
        self._refresh_res_btns()
        self._stack_settings.setCurrentIndex(1 if organize else 0)
        self._gb_input.setTitle('要整理的文件夹' if organize else '要归档的材料')
        self.btn_add_archives.setVisible(not organize)
        self.btn_pw.setVisible(not organize)
        # 开始按钮:按人归档蓝色,文件整理橙色
        self.btn_run.setProperty('mode', 'organize' if organize else 'person')
        self.btn_run.style().unpolish(self.btn_run)
        self.btn_run.style().polish(self.btn_run)
        self.setWindowTitle(f'{APP_NAME} {VERSION} —— '
                            f'{"文件整理模式" if organize else "按人归档模式"}')

    def _begin_job(self):
        self.btn_run.setEnabled(False)
        self.btn_run.setText('处理中...')
        self.btn_cancel.setEnabled(True)
        self.btn_cancel.setVisible(True)
        self.btn_cancel.setText('取消')
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.lbl_plan.setVisible(False)
        self.lbl_prog.setVisible(True)
        self._clear_log()
        self._cancel.clear()
        # 大流水清洗进度:清洗时有大流水就弹出「大流水清洗」小窗,显示预计用时、可选跳过
        from .accounts import FlowMonitor
        self._flow_mon = FlowMonitor()
        self._flow_mon.defer_all = self._ck['defer_big'].isChecked()
        self.btn_defer.setVisible(True)
        self.btn_defer.setEnabled(not self._flow_mon.defer_all)
        self.btn_defer.setText('⏸ 已搁置大流水' if self._flow_mon.defer_all else '⏸ 大流水先搁置')
        self._big_seen = False
        if getattr(self, '_big_dlg', None) is not None:
            self._big_dlg.hide()
            self._big_dlg.deleteLater()
        self._big_dlg = None
        self.lbl_result.setText('正在处理……(进度见上方;点「详细日志」看每一步)')

    def _start(self):
        if not self.inputs:
            QMessageBox.warning(self, '提示', '请先添加压缩包/文件夹/文件。')
            return
        out = self.txt_out.text().strip()
        if not out:
            QMessageBox.warning(self, '提示', '请先选择输出目录。')
            return
        os.makedirs(out, exist_ok=True)

        if self._mode() == 'organize':
            self._start_organize(out)
            return

        if len(Roster.from_text(self.txt_roster.toPlainText())) == 0 and not self._ck['auto_id'].isChecked() \
                and not self._ck['auto_company'].isChecked():
            QMessageBox.warning(self, '提示',
                                '请至少输入名单,或勾选"自动识别身份证号/企业"。')
            return

        pf = self.txt_pwfile.text().strip()
        if pf and not os.path.isfile(pf):
            QMessageBox.warning(self, '提示', '密码本文件不存在,已忽略。')
        if self._ck['delete_ok'].isChecked():
            r = QMessageBox.question(
                self, '确认删除',
                '分类完成后将把【已成功解压】的压缩包移入回收站。\n确定继续?',
                QMessageBox.Yes | QMessageBox.No)
            if r != QMessageBox.Yes:
                return

        conf.save_config(self._gather_cfg())
        opts = self._job_opts(list(self.inputs), out)

        self._begin_job()
        opts.flow_monitor = self._flow_mon

        summary = {}

        def done(s):
            summary.update(s)
            self._ui_call(lambda: self._on_done(summary))

        t = threading.Thread(
            target=run_job,
            args=(opts, self._log, self._on_progress, self._ask_password,
                  self._confirm_plan, self._cancel, done),
            daemon=True)
        t.start()

    def _job_opts(self, inputs, out, preview=None):
        """按当前界面设置组 JobOptions(开始归档、体检里归档手动放进来的材料都用它)。"""
        pf = self.txt_pwfile.text().strip()
        opts = JobOptions(
            inputs=list(inputs), out_dir=out, roster=Roster.from_text(self.txt_roster.toPlainText()),
            copy_to_each=(self._rb_multi.checkedId() == 1),
            unit_mode=self._unit_mode(),
            pw_files=[pf] if pf and os.path.isfile(pf) else [],
            rules=self._get_rules(),
            intelligent_min_freq=self.spin_minfreq.value(),
            empty_max_kb=self.spin_emptykb.value(),
            short_names=self.ck_short.isChecked(),
            intelligent_exclude=[t for t in re.split(
                r'[,，;；\s]+', self.txt_iexclude.text()) if t.strip()],
            **{k: cb.isChecked() for k, cb in self._ck.items()})
        if preview is not None:
            opts.preview = preview
        opts.auto_claim = True       # 未分类里的开户信息 / 流水按户名证号、卡号放到人
        opts.flow_monitor = getattr(self, '_flow_mon', None)
        return self.link_opts(opts)

    def _on_done(self, summary):
        self.btn_run.setEnabled(True)
        self._on_mode_changed()
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setText('取消')
        self.progress.setValue(0 if summary.get('cancelled') else 100)
        self.lbl_prog.setText('已取消' if summary.get('cancelled') else '完成')
        linked = self.link_done(summary)
        if summary.get('cancelled'):
            self.lbl_result.setText('已取消。已处理的部分保留,详见日志。')
            return
        # 文件整理(含只体检 —— 只体检不写台账,不能只凭台账判断)
        if summary.get('journal') or summary.get('scan_only') \
                or 'health' in summary:
            self._show_result_org(summary)
            self._on_organize_done(summary)
            return
        self._show_result_person(summary)
        if linked:
            return
        if not summary.get('files') and not summary.get('stats'):
            QMessageBox.information(self, '完成', '没有归档任何文件(详见「详细日志」)。')
            return
        self._result_dialog('归档完成', self._person_result_rows(summary),
                            '以后收到新材料:拖进来再点「开始归档」,会并进同一个归档库,导入过的自动跳过。'
                            '手动往归档库里放了文件、挪动过的,点「🩺 整理已有文件夹」。')

    @staticmethod
    def _chip(n, label, color='#1D4ED8'):
        return (f'<span style="background:#F1F5F9;border-radius:4px;">&nbsp;'
                f'<b style="color:{color};font-size:15px;">{n}</b> {label}&nbsp;</span>')

    def _stamp(self):
        return f'<span style="color:{TEXT_SEC};">{datetime.datetime.now():%m-%d %H:%M}</span>&nbsp; '

    def _show_result_person(self, summary):
        self._last_out = self.txt_lib.text().strip()
        files = summary.get('files', 0)
        skipped = summary.get('reimport_skipped', 0)
        people = [k for k in (summary.get('stats') or {}) if k not in
                  ('未分类', '解压失败', '暂未解压', '解压超限', '原始反馈')]
        unc = (summary.get('stats') or {}).get('未分类', 0)
        chips = [self._chip(files, '个文件')]
        if skipped:
            chips.append(self._chip(skipped, '个导入过已跳过', TEXT_SEC))
        chips.append(self._chip(len(people), '人/企业'))
        if summary.get('empty'):
            chips.append(self._chip(summary['empty'], '疑似空值', TEXT_SEC))
        chips.append(self._chip(unc, '未分类', '#DC2626' if unc else '#16A34A'))
        if summary.get('doubts'):
            # 不是靠名单 / 证号直接认出来的:核对表「本次需要核对」页有清单
            chips.append(self._chip(len(summary['doubts']), '需要核对(见核对表)', '#B45309'))
        if summary.get('same_ask'):
            chips.append(self._chip(summary['same_ask'], '对账户要确认是不是同一个(见流水查看)', '#B45309'))
        if summary.get('account_summaries'):
            chips.append(self._chip(len(summary['account_summaries']), '份账户汇总'))
        if summary.get('tidied'):
            chips.append(self._chip(summary['tidied'], '份流水已清洗'))
        if summary.get('flow_skipped'):
            chips.append(self._chip(len(summary['flow_skipped']), '份大流水跳过', TEXT_SEC))
        bad = summary.get('failed', 0) + summary.get('skipped_pw', 0) + len(summary.get('over_limit') or [])
        if bad:
            chips.append(self._chip(bad, '个包未解开', '#DC2626'))
        if summary.get('backups'):
            chips.append('&nbsp;原文件已备份')
        if summary.get('pw_risk'):
            chips.append('&nbsp;<span style="color:#B45309;">⚠ 密码本放在归档库 / 材料文件夹里,建议挪走(详见日志)</span>')
        self.lbl_result.setText(self._stamp() + ' '.join(chips))
        reps = [r for r in summary.get('reports') or [] if r.endswith('.xlsx')]
        self._last_report = reps[0] if reps else ''
        self._refresh_lib_info()

    def _show_result_org(self, summary):
        hs = summary.get('health', {})
        if summary.get('scan_only'):
            chips = [self._chip(summary.get('scanned', 0), '个文件已体检(未移动)')]
        else:
            chips = [self._chip(summary.get('files', 0), '个文件已整理')]
        for k, label in (('dup_extra', '重复'), ('junk', '垃圾/临时'), ('old_versions', '旧版本')):
            if hs.get(k):
                chips.append(self._chip(hs[k], label, '#C2410C'))
        if summary.get('failed'):
            chips.append(self._chip(summary['failed'], '失败', '#DC2626'))
        self.lbl_result.setText(self._stamp() + ' '.join(chips))
        self._refresh_res_btns()

    def _ui_call(self, fn):
        """可在任意线程调用:先刷完日志/进度,再在主线程执行 fn。"""
        def run():
            self._flush_ui()
            fn()
        self._bridge.post(run)

    def closeEvent(self, event):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        try:
            self._big_timer.stop()
            self._ui_timer.stop()
            self._gc_timer.stop()
        except Exception:
            pass
        gc.collect()
        gc.enable()
        conf.save_config(self._gather_cfg())
        self.link_close()
        event.accept()


# ---------- HIDPI + 入口 ----------

def _enable_hidpi():
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def main(handoff=False):
    from PySide6.QtCore import QTimer
    from . import handoff as HO
    _enable_hidpi()
    app = QApplication(sys.argv)
    apply_theme(app)
    HO.register()
    link = None
    if handoff:
        try:
            link = HO.Link.from_env()
            link.take()
        except HO.LinkError as e:
            QMessageBox.warning(None, APP_NAME, str(e))
            sys.exit(3)
    win = MainWindow()
    win.show()
    if link is not None:
        QTimer.singleShot(0, lambda: win.link_start(link))
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
