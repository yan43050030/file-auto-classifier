# -*- coding: utf-8 -*-
"""Case Intel 打开本软件时的界面部分:自动开始、报进度、做完交回去(取任务、报进度在 handoff)。"""
import html
import os
import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton

from . import config as conf
from . import handoff as HO

_SPAN = {'extract': (0, 30, '解压'), 'classify': (30, 10, '认人、分类'), 'place': (40, 15, '归档'), 'accounts': (55, 25, '识别流水')}
_ON = ('auto_id', 'auto_company', 'lib_roster', 'case_package', 'kick_dups')


class LinkMixin:
    """MainWindow 的联动。平常打开时 _link 是 None,什么都不变。"""

    _link = None
    _link_closing = None

    def link_start(self, link):
        """link 已经取到任务。界面显示出来以后调用。"""
        self._link, job = link, link.job
        conf.LOCKED = True                       # 这次的名单、位置只用这一次,不写进平时的设置
        link.on_cancel = lambda: self._ui_call(self._link_cancel)
        self.cmb_mode.setCurrentIndex(0)
        self._manual['person'] = True
        self.txt_lib.setText(job['out_dir'])
        self.txt_roster.setPlainText('\n'.join(','.join(p) for p in job['people']))
        self._set_unit_mode('category')
        for k in _ON:
            if k in self._ck:
                self._ck[k].setChecked(True)
        for k in ('account_summary', 'tidy_flows', 'extract_info'):
            if k in self._ck:
                self._ck[k].setChecked(False)               # 给人看的表不做
        self._ck['delete_ok'].setChecked(False)
        self._ck['preview'].setChecked(job['review'] != 'none')
        self._clr_inputs()
        for p in job['inputs']:
            self._add_input(p)
        self.txt_lib.setText(job['out_dir'])
        self._link_banner()
        self._goto_page(1)
        link.start()
        self._start()

    def _link_banner(self):
        fr = QFrame()
        fr.setObjectName('linkBar')
        fr.setStyleSheet('QFrame#linkBar{background:#EFF6FF;border:1px solid #BFDBFE;border-radius:8px;}'
                         'QFrame#linkBar QLabel{border:none;background:transparent;color:#1E3A8A;}')
        r = QHBoxLayout(fr)
        r.setContentsMargins(12, 6, 12, 6)
        self.lbl_link = QLabel('')
        self.lbl_link.setWordWrap(True)
        r.addWidget(self.lbl_link, 1)
        self.btn_link = QPushButton('重新交给 Case Intel')
        self.btn_link.setToolTip('改过归类、补了材料以后点这里:重新生成案件数据包,Case Intel 再导入一次,已有的不会重复')
        self.btn_link.setVisible(False)
        self.btn_link.clicked.connect(self._link_again)
        r.addWidget(self.btn_link)
        self.btn_books = QPushButton('补做表格')
        self.btn_books.setToolTip('给 Case Intel 用的不带这些表;要自己看,点这里补做:整理后流水、透视表、账户汇总、流水总表、人员信息表。不用重新分类')
        self.btn_books.setVisible(False)
        self.btn_books.clicked.connect(self._link_books)
        r.addWidget(self.btn_books)
        self.centralWidget().layout().insertWidget(1, fr)
        self._link_say('正在整理,做完自动交回去。原始材料只读、不改动。')

    def _link_say(self, text):
        name = html.escape(self._link.job['case_name'] or '当前案件')
        self.lbl_link.setText(f'<b>为 Case Intel 整理:{name}</b>&nbsp;&nbsp;{html.escape(text)}')

    def link_opts(self, opts):
        """联动时固定的几项:原件不动,数据包一定要出。"""
        if self._link is not None:
            opts.keep_source, opts.delete_ok = True, False
            opts.case_package = opts.lean = True
            opts.tidy_flows = opts.account_summary = opts.extract_info = False      # 给人看的表不做,要的时候点「补做表格」
            opts.unit_mode = 'category'
        return opts

    def link_progress(self, phase, cur, total):
        if self._link is not None:
            base, span, name = _SPAN.get(phase, (80, 19, '生成数据包'))
            self._link.progress(name, base + (span * cur / total if total else 0), f'{name} {cur}/{total}' if total else name)

    def link_wait(self, need, fn):
        """要用户处理:告诉 Case Intel,把窗口提到前面,处理完接着报「正在做」。在主线程里调用。"""
        if self._link is None:
            return fn()
        if self._cancel.is_set():
            return None
        self._link.say('need_user', need=need)
        self._link_say('要输解压密码,请在弹出的窗口里处理。' if need == 'password' else '有认不准的文件,请在弹出的窗口里看一下。')
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        QApplication.alert(self)
        try:
            return fn()
        finally:
            self._link.say('running')
            self._link_say('正在整理,做完自动交回去。原始材料只读、不改动。')

    def link_skip_review(self, plan):
        """每份都认准了就不停下来。"""
        return self._link is not None and self._link.job['review'] == 'doubt' and \
            not any(getattr(i, 'doubt', '') or i.targets == ['未分类'] for i in plan)

    def _link_cancel(self):
        """Case Intel 那边点了取消。"""
        self._cancel_job()
        w = QApplication.activeModalWidget()
        if w is not None and hasattr(w, 'reject'):
            w.reject()
            QTimer.singleShot(50, self._link_cancel)        # 对话框上面还开着对话框的,一层层关掉

    def link_done(self, summary):
        """→ True:联动的,结果已经交回去,不弹平时的结果窗口。"""
        if self._link is None:
            return False
        link = self._link
        self.btn_link.setVisible(True)
        self.btn_books.setVisible(True)
        if summary.get('cancelled'):
            link.say('cancelled', text='已取消,归好的保留', summary=HO.counts(summary))
            self._link_say('已取消,归好的保留。要接着做,在 Case Intel 里点「接着做」,或在这里点「开始归档」。')
            return True
        pk = summary.get('package') or {}
        if summary.get('error') or not pk.get('out'):
            why = summary.get('error') or ('没有找到材料,或者里面没有文件' if not summary.get('files') else '案件数据包没有生成')
            link.say('failed', text=why, summary=HO.counts(summary))
            self._link_say(f'没有做成:{why}。详见「详细日志」。')
            return True
        n = HO.counts(summary)
        link.finish(n)
        left = [t for t in (n['unclassified'] and f'未分类 {n["unclassified"]} 份', n['no_password'] and f'没给密码的包 {n["no_password"]} 个',
                            n['failed'] and f'解不开的包 {n["failed"]} 个', n['over_limit'] and f'超过解压上限的包 {n["over_limit"]} 个',
                            summary.get('same_ask') and f'要确认是不是同一账户的 {summary["same_ask"]} 对') if t]
        if left:
            self._link_say(f'已交给 Case Intel。还有{"、".join(left)},处理完点右边的按钮再交一次。')
        else:
            self._link_say('已交给 Case Intel,没有要处理的,这个窗口几秒后自己关。')
            self._link_closing = QTimer(self)
            self._link_closing.setSingleShot(True)
            self._link_closing.timeout.connect(self._link_auto_close)
            self._link_closing.start(6000)
        return True

    def _link_auto_close(self):
        """用户已经在用这个窗口(开着对话框、又在做别的、换了页)就不关。"""
        if self.btn_run.isEnabled() and self._pages.currentIndex() == 1 \
                and not any(w.isVisible() and w is not self for w in QApplication.topLevelWidgets()):
            self.close()

    def _link_again(self):
        """改过归类以后:重做数据包,再交一次。"""
        if self._link is None or not self.btn_run.isEnabled():
            return
        if self._link.importing:
            self._link_say('Case Intel 正在导入上一次的数据包,等它导完再点。')
            return
        lib = self.txt_lib.text().strip()
        if self._link_closing is not None:
            self._link_closing.stop()
        self._link.begin()
        self._begin_job()
        self._link_say('正在重新生成数据包……')

        def work():
            s = {'files': 0, 'stats': {}}
            try:
                from . import export_pkg
                from .library import Library
                Library(lib, log=self._log).sync(self._cancel)
                s['package'] = export_pkg.export(lib, log=self._log, progress=self._on_progress, cancel=self._cancel, books=False)
                s['cancelled'] = bool(s['package'].get('cancelled')) or self._cancel.is_set()
                s['stats'] = {d: 1 for d in os.listdir(lib) if os.path.isdir(os.path.join(lib, d)) and not d.startswith('.')}
                un = os.path.join(lib, '未分类')
                s['stats'].pop('未分类', None)
                n = sum(len(f) for _r, _d, f in os.walk(un)) if os.path.isdir(un) else 0
                if n:
                    s['stats']['未分类'] = n
            except Exception as e:  # noqa: BLE001
                if self._cancel.is_set():
                    s['cancelled'] = True
                else:
                    s['error'] = str(e) or type(e).__name__
                    self._log(f'[错误] 重新生成数据包失败:{e}')
            self._ui_call(lambda: self._on_done(s))
        threading.Thread(target=work, daemon=True).start()

    def _link_books(self):
        """补做给人看的表:就是「整理已有文件夹」,先列出要做的,确认了再做。"""
        if not self.btn_run.isEnabled():
            return
        if self._link_closing is not None:
            self._link_closing.stop()
        self._open_fix(self.txt_lib.text().strip())

    def link_close(self):
        if self._link is not None:
            self._link.close()
