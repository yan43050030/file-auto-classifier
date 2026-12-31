# -*- coding: utf-8 -*-
"""通用工具:路径、编码、哈希、回收站。"""

import os
import sys
import hashlib


def resource_path(rel: str) -> str:
    """兼容 PyInstaller 打包:返回资源文件(app.ico / UnRAR.exe)的真实路径。"""
    base = getattr(sys, '_MEIPASS', None)
    if base is None:
        # 包目录的上一级 = 项目根目录
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def long_path(p: str) -> str:
    """Windows 下超长路径加 \\\\?\\ 前缀,突破 260 字符 MAX_PATH 限制。"""
    if sys.platform == 'win32':
        p = os.path.abspath(p)
        if len(p) > 240 and not p.startswith('\\\\?\\'):
            p = '\\\\?\\' + p
    return p


def safe_folder_name(name: str) -> str:
    """把关键字转成合法的文件夹名,去掉 Windows 不允许的字符。"""
    name = str(name).strip()
    for ch in r'\/:*?"<>|':
        name = name.replace(ch, '_')
    return name.strip(' .') or '未命名'


def safe_rel_path(rel: str) -> str:
    """把"文档/2023"这类相对路径逐段变成合法文件夹名(分隔符保留)。"""
    parts = [safe_folder_name(p) for p in str(rel).replace('\\', '/').split('/')
             if p.strip()]
    return os.path.join(*parts) if parts else '未命名'


def unique_path(dst_folder: str, filename: str) -> str:
    """避免同名覆盖:若已存在则加 (1)(2)…"""
    base, ext = os.path.splitext(filename)
    for mark in ('_软件整理', '_软件生成'):          # 序号加在标记前面,标记始终在最后(见 marks)
        if base.endswith(mark):
            base, ext = base[:-len(mark)], mark + ext
    candidate = os.path.join(dst_folder, filename)
    i = 1
    while os.path.exists(long_path(candidate)):
        candidate = os.path.join(dst_folder, f'{base}({i}){ext}')
        i += 1
    return candidate


def read_text_any_encoding(path: str):
    """自动尝试常见中文编码读取文本文件,失败返回 None。"""
    for enc in ('utf-8-sig', 'gbk', 'utf-16', 'utf-8'):
        try:
            with open(long_path(path), 'r', encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return None


def retry_io(fn, *args, tries=8, delay=0.25, **kw):
    """文件操作遇到「被占用」时稍等再试。

    Windows 上刚解压出来的文件常被杀毒软件(Windows Defender 等)扫描,扫描那一下打开 / 移动会报
    PermissionError(WinError 32 / 33,文件被另一进程使用)。以前读不了就当"没导入过"重放一份,
    偶尔会多出重复文件;现在最多等约 2 秒。文件不存在等其他错误照常抛出。"""
    import time
    for k in range(tries):
        try:
            return fn(*args, **kw)
        except PermissionError:
            if k == tries - 1:
                raise
        except OSError as e:
            if getattr(e, 'winerror', None) not in (32, 33) or k == tries - 1:
                raise
        time.sleep(delay)


def _sha1_once(path, chunk):
    h = hashlib.sha1()
    with open(long_path(path), 'rb') as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha1_of(path: str, chunk: int = 1 << 20) -> str:
    """计算文件 SHA-1,用于跨单位重复文件去重(文件暂时被占用时稍等再试)。"""
    return retry_io(_sha1_once, path, chunk)


def delete_to_trash(path: str) -> str:
    """把文件移入回收站;失败时退回永久删除。返回描述用的方式字符串。"""
    try:
        from send2trash import send2trash
        send2trash(os.path.abspath(path))
        return '回收站'
    except Exception:
        os.remove(path)
        return '永久删除'
