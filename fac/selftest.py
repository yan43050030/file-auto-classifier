# -*- coding: utf-8 -*-
"""打包后的自检:`exe --selftest 结果文件`。构建流程打好 exe 后先跑一次,启动不了就不发布。

检查:程序能启动、界面能搭起来(不显示)、各依赖能加载、能解压、能认流水、并行清洗的工作进程能起来。
结果写进文件(--windowed 的 exe 没有控制台),第一行 OK / FAIL。
"""

import io
import os
import sys
import tempfile
import traceback
import zipfile


def _square(x):
    return x * x


def run(out_path):
    lines, ok = [], True

    def step(name, fn):
        nonlocal ok
        try:
            r = fn()
            lines.append(f'OK   {name}' + (f': {r}' if r else ''))
        except Exception:
            ok = False
            lines.append(f'FAIL {name}\n' + traceback.format_exc())

    def gui():
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from . import config as conf
        conf.CONF_FILE = os.path.join(tempfile.mkdtemp(), 'cfg.json')     # 不碰真实配置
        app = QApplication.instance() or QApplication([])
        from .gui_style import apply_theme
        from .gui import MainWindow
        apply_theme(app)
        w = MainWindow()
        title = w.windowTitle()
        w.close()
        return title

    def deps():
        import openpyxl, pandas, py7zr, pyzipper, rarfile, python_calamine  # noqa: F401,E401
        return f'pandas {pandas.__version__}'

    def unzip():
        from . import extract as ex
        from .password import PasswordManager
        d = tempfile.mkdtemp()
        z = os.path.join(d, 't.zip')
        with zipfile.ZipFile(z, 'w') as f:
            f.writestr('张三_材料.txt', 'x')
        out = os.path.join(d, 'out')
        os.makedirs(out)
        ex.extract_archive(z, out, lambda *a: None, PasswordManager(lambda *a: None))
        got = os.listdir(out)
        if got != ['张三_材料.txt']:
            raise RuntimeError(got)
        return got[0]

    def unrar():
        import rarfile
        if getattr(sys, 'frozen', False) and not os.path.isfile(str(rarfile.UNRAR_TOOL)):
            raise RuntimeError(f'没找到随程序打包的 UnRAR.exe:{rarfile.UNRAR_TOOL}')
        return str(rarfile.UNRAR_TOOL)

    def flow():
        from openpyxl import Workbook
        from .flowcore import quick_tools as QT
        wb = Workbook()
        ws = wb.active
        ws.append(['交易日期', '交易金额', '余额', '对方户名', '对方账号', '摘要'])
        ws.append(['2024-01-02', '100.00', '1100.00', '李四', '6222000000000001', '转账'])
        ws.append(['2024-01-03', '-50.00', '1050.00', '王五', '6222000000000002', '消费'])
        b = io.BytesIO()
        wb.save(b)
        sample[0] = b.getvalue()
        p = QT.parse_all([('流水.xlsx', b.getvalue())])[0]
        n = len(p.res.records) if p.res else 0
        if n != 2:
            raise RuntimeError(f'认出 {n} 笔,应为 2 笔:{p.error}')
        return f'{n} 笔'

    def workers():
        import multiprocessing as mp
        ctx = mp.get_context('spawn')
        with ctx.Pool(2) as pool:
            r = pool.map(_square, [2, 3])
        if r != [4, 9]:
            raise RuntimeError(r)
        return '2 个工作进程'

    def clean():
        # 真正的并行清洗:进程池做账户汇总,大流水单独进程整理(和用户电脑上走同一条路);不许退回一份一份做
        import tempfile
        from . import accounts as A
        if not sample[0]:
            raise RuntimeError('上一步没生成样例流水')
        old = A.BIG_ROWS, A.PROBE_SECS
        A.BIG_ROWS, A.PROBE_SECS = 1, 90
        try:
            with tempfile.TemporaryDirectory() as d:
                logs = []
                items = []
                for k in range(2):
                    fd = os.path.join(d, f'人{k}', A.FLOW_SUB)
                    os.makedirs(fd)
                    with open(os.path.join(fd, '流水.xlsx'), 'wb') as f:
                        f.write(sample[0])
                    items.append((os.path.dirname(fd), A.FLOW_SUB, True))
                got = A.clean_many(items, log=logs.append, workers=2)
                bad = [m for m in logs if '一份一份做' in m or '失败' in m or '还没做完' in m]
                if bad:
                    raise RuntimeError(bad[0])
                n = sum(g['tidied'] for g in got.values())
                if n != 2 or not all(g['out'] for g in got.values()):
                    raise RuntimeError(f'整理了 {n} 份,应为 2 份')
        finally:
            A.BIG_ROWS, A.PROBE_SECS = old
        return '进程池 + 大流水单独进程'

    sample = [b'']
    for name, fn in (('依赖', deps), ('界面', gui), ('解压', unzip), ('UnRAR', unrar), ('认流水', flow),
                     ('并行工作进程', workers), ('并行清洗', clean)):
        step(name, fn)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(('OK' if ok else 'FAIL') + '\n' + '\n'.join(lines) + '\n')
    return 0 if ok else 1


def main_if_selftest():
    if len(sys.argv) >= 3 and sys.argv[1] == '--selftest':
        sys.exit(run(sys.argv[2]))
