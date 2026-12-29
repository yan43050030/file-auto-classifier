# -*- coding: utf-8 -*-
"""左侧导航 + 「工作台」页。

导航:工作台 / 材料归档 / 文件整理 / 设置。「材料归档」「文件整理」共用一个工作页,点哪个就切到哪种模式
(cmb_mode 仍是"当前模式"的唯一来源)。工作台只显示归档库的现状和快捷入口,不另做功能。
"""

import os
import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QWidget, QSizePolicy,
                               QListWidget, QListWidgetItem, QGridLayout, QButtonGroup)

from .gui_style import TEXT_SEC, CARD_BG, BORDER, PRIMARY

# (图标, 名字, 页面序号, 模式)
NAV_ITEMS = [('🏠', '工作台', 0, None),
             ('📋', '材料归档', 1, 'person'),
             ('📁', '文件整理', 1, 'organize'),
             ('💳', '流水查看', 3, None),
             ('🪪', '人员信息', 4, None),
             ('⚙', '设置', 2, None)]
# 页面序号 → 导航序号(材料归档 / 文件整理共用页面 1,按模式区分)
PAGE_NAV = {0: 0, 3: 3, 4: 4, 2: 5}
NAV_DESC = {0: '归档库现状一览;把材料拖进来就能开始',
            3: '逐笔看一个人、或几个人放在一起的全部流水;按月、按对手合计;对方在资料里出现过的会标出来',
            4: '各人的登记信息、关联人、财产、行程和名下账户;只看,不改文件',
            5: '常用 / 高级设置;改动立即生效,关掉软件也记住'}


class HomeMixin:
    """MainWindow 的导航和工作台。"""

    # ---------- 导航 ----------

    def _build_nav(self):
        nav = QFrame()
        nav.setObjectName('nav')
        nav.setStyleSheet(
            f'QFrame#nav{{background:{CARD_BG};border:1px solid {BORDER};border-radius:10px;}}'
            'QPushButton#navBtn{text-align:left;border:none;border-radius:7px;padding:8px 10px;'
            'font-size:14px;background:transparent;}'
            'QPushButton#navBtn:hover{background:#EEF2F7;color:#0F172A;}'
            f'QPushButton#navBtn:checked{{background:{PRIMARY};color:white;font-weight:600;}}'
            'QPushButton#navBtn[mode="organize"]:checked{background:#EA580C;}')
        lay = QVBoxLayout(nav)
        lay.setContentsMargins(6, 8, 6, 8)
        lay.setSpacing(4)
        self._nav_btns = []
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        for i, (icon, name, _page, mode) in enumerate(NAV_ITEMS):
            b = QPushButton(f'{icon}  {name}')
            b.setObjectName('navBtn')
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setProperty('full', f'{icon}  {name}')
            b.setProperty('icon_only', icon)
            if mode == 'organize':
                b.setProperty('mode', 'organize')
            b.setToolTip({0: '工作台:归档库现状、快速开始',
                          1: '材料归档(按人归档):案件材料、查询反馈 → 每人一个文件夹,清洗银行流水,出人员信息表',
                          2: '文件整理:与案件无关的杂乱文件(下载目录、移动硬盘)→ 按类型 / 时间整理',
                          3: '流水查看:选一个人,逐笔看他名下全部银行流水(跨文件去重),可筛选;只看不改',
                          4: '人员信息:各人登记的证号、手机号、住址、单位和名下账户;只看不改',
                          5: '设置:认人、每人文件夹、命中多人、深度处理、密码本、分类规则、模板……'}[i])
            b.clicked.connect(lambda _c=False, i=i: self._nav_click(i))
            self._nav_group.addButton(b, i)
            lay.addWidget(b)
            self._nav_btns.append(b)
        lay.addStretch()
        # 兼容:以前顶部的两个模式按钮(测试、旧代码用)
        self.btn_mode_person, self.btn_mode_org = self._nav_btns[1], self._nav_btns[2]
        nav.setFixedWidth(128)
        self._nav = nav
        return nav

    def _nav_click(self, i):
        _icon, _name, page, mode = NAV_ITEMS[i]
        if mode:
            idx = 1 if mode == 'organize' else 0
            if self.cmb_mode.currentIndex() != idx:
                self.cmb_mode.setCurrentIndex(idx)   # 会触发 _on_mode_changed → 切到工作页
        self._goto_page(page)

    def _nav_index(self):
        page = self._pages.currentIndex() if hasattr(self, '_pages') else 1
        if page in PAGE_NAV:
            return PAGE_NAV[page]
        return 2 if self._mode() == 'organize' else 1

    def _goto_page(self, page):
        if not hasattr(self, '_pages'):
            return
        self._pages.setCurrentIndex(page)
        self._sync_nav()
        if page == 0:
            self._refresh_workbench()
        elif page == 3:
            self._fv_people()
        elif page == 4:
            self._ip_load()

    def _sync_nav(self):
        if not hasattr(self, '_nav_btns'):
            return
        n = self._nav_index()
        self._nav_btns[n].setChecked(True)
        work = n in (1, 2)
        # 开始按钮只在工作页显示(工作台、设置页上不知道要开始的是哪种);进度、结果栏一直在
        busy = self.btn_cancel.isEnabled()
        for w in (self.btn_run, self.lbl_plan, self.btn_howto):
            w.setVisible(work and not (w is self.lbl_plan and self.progress.isVisible()))
        self.btn_cancel.setVisible(work or busy)
        if hasattr(self, '_fit_texts'):
            self._fit_texts()

    def _page_desc(self):
        n = self._nav_index()
        if n in NAV_DESC:
            return NAV_DESC[n]
        return self._mode_desc[1 if n == 2 else 0]

    def _fit_nav(self):
        """窗口窄时导航只显示图标(鼠标悬停看名字),给右边腾地方。"""
        if not hasattr(self, '_nav'):
            return
        narrow = self.width() < 960
        for b in self._nav_btns:
            b.setText(b.property('icon_only') if narrow else b.property('full'))
        self._nav.setFixedWidth(52 if narrow else 128)

    # ---------- 工作台 ----------

    def _build_workbench(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # 归档库
        top = QFrame()
        top.setObjectName('wbCard')
        top.setStyleSheet(f'QFrame#wbCard{{background:{CARD_BG};border:1px solid {BORDER};border-radius:10px;}}'
                          'QFrame#wbCard QLabel{border:none;background:transparent;}')
        tl = QVBoxLayout(top)
        tl.setContentsMargins(14, 10, 14, 10)
        r = QHBoxLayout()
        t = QLabel('<b style="font-size:15px;">归档库</b>')
        t.setTextFormat(Qt.RichText)
        r.addWidget(t)
        self.lbl_wb_lib = QLabel('')
        self.lbl_wb_lib.setStyleSheet(f'color:{TEXT_SEC};')
        self.lbl_wb_lib.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        r.addWidget(self.lbl_wb_lib, 1)
        b = QPushButton('更换…')
        b.setToolTip('选结果放到哪个归档库(和「材料归档」页的「结果放到」是同一个)')
        b.clicked.connect(lambda: (self._choose_out('person'), self._refresh_workbench()))
        r.addWidget(b)
        b = QPushButton('📂 打开')
        b.setToolTip('在资源管理器里打开归档库')
        b.clicked.connect(lambda: self._open_path(self.txt_lib.text().strip()))
        r.addWidget(b)
        tl.addLayout(r)

        # 现状卡片:点一下直接去处理
        grid = QGridLayout()
        grid.setSpacing(8)
        self._wb_cards = {}
        for col, (key, title, tip) in enumerate([
                ('people', '人员 / 企业', '归档库里的人员 / 企业文件夹数。点一下打开归档库'),
                ('unc', '未分类', '「未分类」里的文件数。点一下打开「未分类」文件夹'),
                ('pending', '跳过的大流水', '跳过或没整理成的大流水份数。点一下只整理这几份'),
                ('todo', '需要补做', '体检发现要补做的事(手动放进来的材料、没清洗的流水、过期的汇总表……)。'
                                   '点一下打开体检窗口')]):
            c = QPushButton()
            c.setObjectName('wbStat')
            c.setCursor(Qt.PointingHandCursor)
            c.setToolTip(tip)
            c.setMinimumHeight(74)
            c.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            cl = QVBoxLayout(c)
            cl.setContentsMargins(12, 6, 12, 6)
            n = QLabel('—')
            n.setAttribute(Qt.WA_TransparentForMouseEvents)
            n.setStyleSheet('font-size:24px;font-weight:700;')
            lbl = QLabel(title)
            lbl.setAttribute(Qt.WA_TransparentForMouseEvents)
            lbl.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
            cl.addWidget(n)
            cl.addWidget(lbl)
            c.clicked.connect(lambda _c=False, k=key: self._wb_card_click(k))
            grid.addWidget(c, 0, col)
            grid.setColumnStretch(col, 1)
            self._wb_cards[key] = (c, n, lbl)
        tl.addLayout(grid)
        self.lbl_wb_note = QLabel('')
        self.lbl_wb_note.setWordWrap(True)
        self.lbl_wb_note.setStyleSheet(f'color:{TEXT_SEC};font-size:12px;')
        tl.addWidget(self.lbl_wb_note)
        lay.addWidget(top)

        # 快速开始
        drop = QFrame()
        drop.setObjectName('wbDrop')
        drop.setStyleSheet(f'QFrame#wbDrop{{background:#F8FAFC;border:2px dashed #CBD5E1;border-radius:10px;}}'
                           'QFrame#wbDrop QLabel{border:none;background:transparent;}')
        dl = QVBoxLayout(drop)
        dl.setContentsMargins(16, 14, 16, 14)
        t = QLabel('<b style="font-size:15px;">快速开始</b>')
        t.setTextFormat(Qt.RichText)
        dl.addWidget(t)
        h = QLabel('把压缩包、装压缩包的文件夹,或自己解压过的材料文件夹拖到这个窗口里,'
                   '会转到「材料归档」页,点「▶ 开始归档」就行 —— 解压、按人归档、清洗银行流水、人员信息表一次做完。')
        h.setWordWrap(True)
        h.setStyleSheet(f'color:{TEXT_SEC};')
        dl.addWidget(h)
        r = QHBoxLayout()
        for txt, slot in (('添加压缩包…', self._add_archives), ('添加文件夹…', self._add_folder)):
            b = QPushButton(txt)
            b.clicked.connect(slot)
            r.addWidget(b)
        r.addStretch()
        dl.addLayout(r)
        lay.addWidget(drop)

        # 最近的记录
        rec = QFrame()
        rec.setObjectName('wbCard2')
        rec.setStyleSheet(f'QFrame#wbCard2{{background:{CARD_BG};border:1px solid {BORDER};border-radius:10px;}}'
                          'QFrame#wbCard2 QLabel{border:none;background:transparent;}')
        rl = QVBoxLayout(rec)
        rl.setContentsMargins(14, 10, 14, 10)
        t = QLabel('<b>最近的处理记录</b>(双击打开日志)')
        t.setTextFormat(Qt.RichText)
        rl.addWidget(t)
        self.lst_recent = QListWidget()
        self.lst_recent.setStyleSheet('QListWidget{border:none;background:transparent;}')
        self.lst_recent.itemDoubleClicked.connect(
            lambda it: self._open_path(it.data(Qt.UserRole) or ''))
        rl.addWidget(self.lst_recent, 1)
        lay.addWidget(rec, 1)
        self._wb_scan_id = 0
        page.setStyleSheet(CARD_QSS)
        return self._scroll_plain(page)

    def _wb_card_click(self, key):
        lib = self.txt_lib.text().strip()
        if key == 'people':
            if lib and os.path.isdir(lib):
                self._open_path(lib)
        elif key == 'unc':
            self._open_unclassified()
        elif key == 'pending':
            if self._pending_count():
                self._accounts_pending()
        elif key == 'todo':
            self._open_fix()

    def _set_card(self, key, value, warn=False, note=''):
        c, n, lbl = self._wb_cards[key]
        n.setText(str(value))
        color = '#B45309' if warn else '#0F172A'
        n.setStyleSheet(f'font-size:24px;font-weight:700;color:{color};')
        if note:
            c.setToolTip(note)

    def _refresh_workbench(self):
        """工作台:人数、未分类、跳过的大流水马上算;「需要补做」在后台体检(只读)后填上。"""
        if not hasattr(self, '_wb_cards'):
            return
        from .library import LEDGER_NAME
        lib = self.txt_lib.text().strip()
        is_lib = bool(lib) and os.path.isfile(os.path.join(lib, LEDGER_NAME))
        if not lib:
            self.lbl_wb_lib.setText('还没选 —— 第一次归档时放在材料旁的「分类结果」,也可以点「更换…」选以前的归档库')
        else:
            fm = self.lbl_wb_lib.fontMetrics()
            self.lbl_wb_lib.setText(fm.elidedText(lib, Qt.ElideMiddle, max(120, self.lbl_wb_lib.width())))
            self.lbl_wb_lib.setToolTip(lib)
        if not is_lib:
            for k in self._wb_cards:
                self._set_card(k, '—')
            self.lbl_wb_note.setText('这个文件夹还不是归档库,开始归档后就有这些统计。' if lib else '')
            self.lst_recent.clear()
            return
        self._set_card('people', len(self._library_people()))
        unc = os.path.join(lib, '未分类')
        n_unc = 0
        if os.path.isdir(unc):
            for _r, dirs, files in os.walk(unc):
                dirs[:] = [d for d in dirs if d != '流水原件' and not d.startswith('.')]
                n_unc += sum(1 for f in files if not f.startswith(('.', '~$')))
        self._set_card('unc', n_unc, warn=bool(n_unc))
        n_pend = self._pending_count()
        self._set_card('pending', n_pend, warn=bool(n_pend))
        self._set_card('todo', '…')
        self.lbl_wb_note.setText('正在体检(只读,不改动文件)……')
        self._refresh_recent(lib)
        self._wb_scan_id += 1
        sid = self._wb_scan_id
        pw = self.txt_pwfile.text().strip()

        def work():
            from . import checkup
            try:
                scan = checkup.inspect(lib, pw_path=pw)
            except Exception as e:  # noqa: BLE001
                scan = {'kind': 'error', 'items': [], 'error': str(e)}
            self._ui_call(lambda: self._wb_scan_done(sid, scan))

        threading.Thread(target=work, daemon=True).start()

    def _wb_scan_done(self, sid, scan):
        if sid != self._wb_scan_id or not hasattr(self, '_wb_cards'):
            return
        if scan.get('kind') == 'error':
            self._set_card('todo', '?')
            self.lbl_wb_note.setText(f'体检没做成:{scan.get("error", "")}')
            return
        items = [it for it in scan.get('items') or [] if it.get('n') and not it.get('info')]
        self._set_card('todo', len(items), warn=bool(items))
        if items:
            self.lbl_wb_note.setText('需要补做:' + '、'.join(it['title'] for it in items[:6])
                                     + ('……' if len(items) > 6 else '') + ' —— 点「需要补做」打开体检窗口处理。')
        else:
            self.lbl_wb_note.setText('体检正常,没有要补做的。')

    def _refresh_recent(self, lib):
        self.lst_recent.clear()
        try:
            logs = [os.path.join(lib, f) for f in os.listdir(lib)
                    if f.startswith('分类日志_') and f.endswith('.txt')]
        except OSError:
            logs = []
        logs.sort(key=lambda f: os.path.getmtime(f), reverse=True)
        import datetime
        for f in logs[:8]:
            name = os.path.basename(f)[len('分类日志_'):-4]
            kind = '整理已有文件夹' if name.startswith('体检') else '归档'
            t = datetime.datetime.fromtimestamp(os.path.getmtime(f)).strftime('%Y-%m-%d %H:%M')
            it = QListWidgetItem(f'{t}   {kind}')
            it.setData(Qt.UserRole, f)
            it.setToolTip(f)
            self.lst_recent.addItem(it)
        if not logs:
            it = QListWidgetItem('还没有记录。')
            it.setFlags(Qt.NoItemFlags)
            self.lst_recent.addItem(it)


# 工作台卡片的样式(放进 QSS 之外,随卡片走)
CARD_QSS = (f'QPushButton#wbStat{{background:#F8FAFC;border:1px solid {BORDER};border-radius:10px;text-align:left;'
            'min-height:62px;padding:0;}'
            f'QPushButton#wbStat:hover{{border-color:{PRIMARY};background:#EFF6FF;}}')
