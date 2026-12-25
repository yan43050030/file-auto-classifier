# -*- coding: utf-8 -*-
"""解压用量控制:防止异常压缩包(解压炸弹)或过大的包写满磁盘、拖死任务。

一个顶层压缩包(连同里面套的所有压缩包)共用一个 Budget:
  - 解压前按包里写明的大小先算一遍账,明显超限的不落盘;
  - 包里写的大小可以造假,所以解压时按实际写出的字节数再数一遍,同时盯着磁盘剩余空间;
  - 超限就停下并抛 OverLimit,由调用方把这个包已解出的部分整个删掉(不留半份数据),
    写明超了哪一项、超多少,不会悄悄少文件。
"""

import os
import shutil
import threading
import time

GB = 1 << 30
MB = 1 << 20

# 默认值;设置页可改,存在配置 extract_limits 里(空 = 默认)
DEFAULTS = {
    'total_gb': 20,       # 一个压缩包(含里面套的包)解压后总量
    'file_gb': 2,         # 单个文件
    'files': 100000,      # 文件总数
    'ratio': 500,         # 压缩比(只看解压后 10 MB 以上的)
    'reserve_gb': 1,      # 磁盘至少留这么多(不在设置页显示,可改配置文件)
}
RATIO_MIN = 10 * MB       # 小文件的压缩比忽高忽低,不看
RATIO_WARN = 200          # 到这个数只在日志提醒
CHUNK = 1 * MB
DISK_EVERY = 64 * MB      # 每写这么多复查一次磁盘剩余空间
LOG_EVERY = 5             # 大包解压时每隔几秒报一次进度


class OverLimit(Exception):
    """超过解压上限。str(e) 是给人看的原因。"""


class ExtractCancelled(Exception):
    """解压途中点了取消。"""


def limits():
    """当前上限:默认值 + 配置文件里改过的。"""
    out = dict(DEFAULTS)
    try:
        from . import config as conf
        got = (conf.load_config() or {}).get('extract_limits') or {}
        for k in out:
            if k in got and float(got[k]) > 0:
                out[k] = float(got[k]) if k.endswith('_gb') else int(got[k])
    except Exception:
        pass
    return out


def human(n):
    n = float(n)
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024:
            return f'{n:.0f} {u}' if u == 'B' else f'{n:.1f} {u}'
        n /= 1024
    return f'{n:.1f} TB'


class Budget:
    """一个顶层压缩包的用量账本(线程安全:7z 库会开几个线程同时解)。"""

    def __init__(self, dest_dir, log=None, cancel=None, lim=None):
        self.dest = dest_dir
        self.log = log or (lambda m: None)
        self.cancel = cancel
        self.lim = lim or limits()
        self.bytes = 0
        self.files = 0
        self.over = None            # 触发的 OverLimit;解压库可能把异常包一层,以这里为准
        self._since_disk = 0
        self._lock = threading.Lock()
        self.naming = threading.Lock()     # 几个线程同时建文件时,定名和占位一起做
        self._last_log = time.monotonic()

    # ---------- 判断 ----------

    def fail(self, msg):
        e = OverLimit(msg)
        if self.over is None:
            self.over = e
        raise e

    def check_cancel(self):
        if self.cancel is not None and self.cancel.is_set():
            raise ExtractCancelled()
        if self.over is not None:
            raise self.over

    def free(self):
        try:
            return shutil.disk_usage(self.dest).free
        except OSError:
            return None

    def _check_disk(self):
        free = self.free()
        if free is not None and free < self.lim['reserve_gb'] * GB:
            self.fail(f'磁盘只剩 {human(free)},为免写满先停下(至少留 {self.lim["reserve_gb"]:g} GB)')

    def precheck(self, members, archive_size):
        """解压前先算账。members: [(名称, 解压后大小, 压缩后大小或 None)],按包里写明的大小。"""
        lim = self.lim
        total = sum(m[1] or 0 for m in members)
        big = sorted(members, key=lambda m: -(m[1] or 0))[:3]
        top = ';最大的文件:' + '、'.join(
            f'{os.path.basename(str(n).replace(chr(92), "/"))}({human(s or 0)})' for n, s, _c in big) if big else ''
        if self.files + len(members) > lim['files']:
            self.fail(f'文件太多:共 {self.files + len(members):,} 个,上限 {lim["files"]:,} 个')
        if big and (big[0][1] or 0) > lim['file_gb'] * GB:
            self.fail(f'单个文件太大:解压后 {human(big[0][1])},上限 {lim["file_gb"]:g} GB{top}')
        if self.bytes + total > lim['total_gb'] * GB:
            self.fail(f'解压后太大:共 {human(self.bytes + total)},上限 {lim["total_gb"]:g} GB{top}')
        for n, s, c in members:
            if c is not None and (s or 0) > RATIO_MIN:
                self._ratio(s, c, os.path.basename(str(n).replace('\\', '/')))
        if total > RATIO_MIN and archive_size:
            self._ratio(total, archive_size, '整个包', warn=False)
        free = self.free()
        if free is not None and total * 1.2 + lim['reserve_gb'] * GB > free:
            self.fail(f'磁盘空间不够:解压后约 {human(total)},磁盘只剩 {human(free)}'
                      f'(另要留 {lim["reserve_gb"]:g} GB){top}')

    def _ratio(self, size, packed, name, warn=True):
        r = size / max(1, packed)
        if r > self.lim['ratio']:
            self.fail(f'压缩比异常:{name} 从 {human(packed)} 解出 {human(size)} 以上({r:.0f} 倍),'
                      f'上限 {self.lim["ratio"]} 倍')
        if warn and r > RATIO_WARN:
            self.log(f'  [提示] {name} 压缩比偏高({r:.0f} 倍),继续解压')

    # ---------- 记账 ----------

    def new_file(self):
        self.check_cancel()
        with self._lock:
            self.files += 1
            if self.files > self.lim['files']:
                self.fail(f'文件太多:超过上限 {self.lim["files"]:,} 个')

    def add(self, n, written, name=''):
        """又要写出 n 字节;written = 这个文件连这一块一共多少。先记账再写盘。"""
        self.check_cancel()
        if written > self.lim['file_gb'] * GB:
            self.fail(f'单个文件太大:{name} 已超过上限 {self.lim["file_gb"]:g} GB')
        with self._lock:
            self.bytes += n
            self._since_disk += n
            if self.bytes > self.lim['total_gb'] * GB:
                self.fail(f'解压后太大:已超过上限 {self.lim["total_gb"]:g} GB')
            if self._since_disk >= DISK_EVERY:
                self._since_disk = 0
                self._check_disk()
            now = time.monotonic()
            if now - self._last_log >= LOG_EVERY:
                self._last_log = now
                self.log(f'  …… 已解出 {human(self.bytes)} / {self.files:,} 个文件')

    def copy(self, src, out, name='', packed=None):
        """分块写出并记账。packed = 压缩后大小(知道的话边写边看压缩比)。"""
        done = 0
        while True:
            b = src.read(CHUNK)
            if not b:
                return done
            done += len(b)
            self.add(len(b), done, name)
            if packed and done > RATIO_MIN:
                self._ratio(done, packed, name, warn=False)
            out.write(b)
