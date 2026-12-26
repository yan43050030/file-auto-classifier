# -*- coding: utf-8 -*-
"""解压模块:zip(含 AES)/7z/rar/tar/gz,多级嵌套,分卷识别,路径穿越防护,长路径,解压用量上限。"""

import io
import os
import re
import gzip
import shutil
import struct
import time
import zipfile
import tarfile

from .extract_limits import Budget, ExtractCancelled, OverLimit
from .util import long_path, resource_path, unique_path

# ---------- 可选依赖(缺失时自动降级) ----------
try:
    import pyzipper                    # zip AES 加密支持
    _ZipOpen = pyzipper.AESZipFile
    HAS_AES = True
except Exception:
    _ZipOpen = zipfile.ZipFile
    HAS_AES = False

try:
    import py7zr
    HAS_7Z = True
except Exception:
    HAS_7Z = False

try:
    import multivolumefile             # .7z.001 分卷
    HAS_MV = True
except Exception:
    HAS_MV = False

try:
    import rarfile
    HAS_RAR = True
except Exception:
    HAS_RAR = False

# 让 rarfile 使用随程序一起打包的 UnRAR.exe,目标电脑无需安装 WinRAR/unrar。
if HAS_RAR:
    try:
        _bundled_unrar = resource_path('UnRAR.exe')
        if os.path.exists(_bundled_unrar):
            rarfile.UNRAR_TOOL = _bundled_unrar
    except Exception:
        pass


_TAR_EXTS = ('.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tbz2', '.tar.xz', '.txz')
_PART_RAR_RE = re.compile(r'\.part(\d+)\.rar$', re.I)
_7Z_VOL_RE = re.compile(r'\.7z\.(\d{3})$', re.I)
_ZIP_VOL_RE = re.compile(r'\.zip\.(\d{3})$', re.I)
_OLD_VOL_RE = re.compile(r'\.[rz]\d{2}$', re.I)   # .r00 / .z01 老式分卷


def archive_kind(fname: str):
    """识别文件是什么压缩包。
    返回: 'zip'/'7z'/'rar'/'tar'/'gz'/'7z-vol'(7z 首卷)/'zip-vol'(.zip.001 首卷)
          'volume-later'(分卷的后续卷,由首卷带出,跳过即可)
          None(不是压缩包)"""
    low = fname.lower()
    m = _PART_RAR_RE.search(low)
    if m:
        return 'rar' if int(m.group(1)) == 1 else 'volume-later'
    m = _7Z_VOL_RE.search(low)
    if m:
        return '7z-vol' if int(m.group(1)) == 1 else 'volume-later'
    m = _ZIP_VOL_RE.search(low)
    if m:
        return 'zip-vol' if int(m.group(1)) == 1 else 'volume-later'
    if _OLD_VOL_RE.search(low):
        return 'volume-later'
    if low.endswith('.zip'):
        return 'zip'
    if low.endswith('.7z'):
        return '7z'
    if low.endswith('.rar'):
        return 'rar'
    if low.endswith(_TAR_EXTS):
        return 'tar'
    if low.endswith('.gz'):
        return 'gz'
    return None


def is_archive(fname: str) -> bool:
    return archive_kind(fname) is not None


def unit_name(archive_path: str) -> str:
    """从顶层压缩包名推出"来源单位"名:去扩展名、去分卷序号。"""
    base = os.path.basename(archive_path)
    for pat in (_PART_RAR_RE, _7Z_VOL_RE, _ZIP_VOL_RE):
        m = pat.search(base)
        if m:
            return base[:m.start()]
    stem = base
    low = base.lower()
    for ext in _TAR_EXTS + ('.zip', '.7z', '.rar', '.gz'):
        if low.endswith(ext):
            stem = base[:len(base) - len(ext)]
            break
    return stem or base


# ---------- 分卷 ----------

def volume_head(path: str):
    """后续卷 → 应有的首卷路径(.part2.rar → .part1.rar,.7z.002 → .7z.001,.z01 → .zip,.r00 → .rar)。
    不是后续卷返回 None。首卷的位数写法可能不同(part1 / part01),由调用方用 has_volume_head 判断。"""
    if archive_kind(os.path.basename(path)) != 'volume-later':
        return None
    m = _PART_RAR_RE.search(path)
    if m:
        return f'{path[:m.start()]}.part{"1".zfill(len(m.group(1)))}.rar'
    if _7Z_VOL_RE.search(path) or _ZIP_VOL_RE.search(path):
        return path[:-3] + '001'
    return path[:-4] + ('.rar' if path[-3] in 'rR' else '.zip')


def has_volume_head(path: str) -> bool:
    """这个后续卷的首卷在不在同一个文件夹里(不分大小写)。"""
    head = volume_head(path)
    if head is None:
        return True
    try:
        names = {n.lower() for n in os.listdir(os.path.dirname(path) or '.')}
    except OSError:
        return True
    return os.path.basename(head).lower() in names


def volume_files(path: str):
    """这个压缩包的全部分卷(含自己,按顺序);不是分卷就只有自己。"""
    d, base = os.path.split(path)
    pats = []
    for rx, fmt in ((_PART_RAR_RE, r'\.part\d+\.rar$'), (_7Z_VOL_RE, r'\.7z\.\d{3}$'),
                    (_ZIP_VOL_RE, r'\.zip\.\d{3}$')):
        m = rx.search(base)
        if m:
            pats.append(re.compile(re.escape(base[:m.start()]) + fmt, re.I))
    low = base.lower()
    if not pats and low.endswith(('.zip', '.rar')):
        pats.append(re.compile(re.escape(base[:-4]) + (r'\.z\d{2}$' if low.endswith('.zip') else r'\.r\d{2}$'), re.I))
    try:
        more = [n for n in os.listdir(d or '.') if n != base and any(p.match(n) for p in pats)] if pats else []
    except OSError:
        more = []

    def order(n):
        m = re.search(r'(\d+)(\.rar)?$', n)
        return int(m.group(1)) if m else 0
    more.sort(key=order)
    tail = [os.path.join(d, n) for n in more]
    # .z01 + .zip:.zip 是最后一卷;其余格式首卷在前
    return tail + [path] if low.endswith('.zip') else [path] + tail


def packed_size(path: str) -> int:
    """压缩包大小(分卷的合计)。"""
    n = 0
    for p in volume_files(path):
        try:
            n += os.path.getsize(long_path(p))
        except OSError:
            pass
    return n


class _JoinedFile(io.RawIOBase):
    """把几个分卷文件当成一个连续的只读文件。"""

    def __init__(self, paths):
        super().__init__()
        self._fps, self.starts, pos = [], [], 0
        try:
            for p in paths:
                fp = open(long_path(p), 'rb')
                self._fps.append(fp)
                self.starts.append(pos)
                pos += os.fstat(fp.fileno()).st_size
        except Exception:
            self.close()
            raise
        self._size, self._pos = pos, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, off, whence=0):
        self._pos = max(0, off + (0, self._pos, self._size)[whence])
        return self._pos

    def readinto(self, buf):
        if self._pos >= self._size:
            return 0
        k = len(self.starts) - 1
        while self.starts[k] > self._pos:
            k -= 1
        end = self.starts[k + 1] if k + 1 < len(self.starts) else self._size
        fp = self._fps[k]
        fp.seek(self._pos - self.starts[k])
        b = fp.read(min(len(buf), end - self._pos))
        buf[:len(b)] = b
        self._pos += len(b)
        return len(b)

    def read(self, n=-1):
        """要多少读多少:跨卷时接着读下一卷(zip 库以为一次就能读够)。"""
        left = self._size - self._pos if n is None or n < 0 else min(n, self._size - self._pos)
        out = []
        while left > 0:
            buf = bytearray(min(left, 1 << 20))
            k = self.readinto(buf)
            if not k:
                break
            out.append(bytes(buf[:k]))
            left -= k
        return b''.join(out)

    def close(self):
        for fp in self._fps:
            fp.close()
        super().close()


def _check_volumes(paths, first=1):
    """分卷中间缺了一卷就说清楚缺哪卷(不然只会报一句看不懂的「文件损坏」)。"""
    nums = [int(re.search(r'(\d+)(\.rar)?$', p, re.I).group(1)) for p in paths]
    miss = [n for n in range(first, max(nums) + 1) if n not in nums] if nums else []
    if miss:
        raise RuntimeError('分卷不全,缺第 ' + '、'.join(str(n) for n in miss[:10]) + ' 卷')


_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_RESERVED = re.compile(r'(con|prn|aux|nul|com\d|lpt\d)(\..*)?$', re.I)


def _safe_part(x):
    """一层文件夹名 / 文件名换成 Windows 允许的(苹果、Linux 打的包里可能有 : ? * 或末尾的点、空格)。"""
    if x in ('', '.', '..'):
        return x
    x = _BAD_CHARS.sub('_', x).rstrip(' .') or '_'
    return '_' + x if _RESERVED.match(x) else x


def safe_target(dest_dir: str, member_name: str):
    """把压缩包成员名安全地映射到目标目录内的路径。
    越界(绝对路径 / ..)返回 None —— 防 zip slip 路径穿越。"""
    name = str(member_name).replace('\\', '/')
    name = re.sub(r'^[A-Za-z]:(?=/|$)', '', name).lstrip('/')
    dest_abs = os.path.abspath(dest_dir)
    name = '/'.join(_safe_part(x) for x in name.split('/'))
    target = os.path.normpath(os.path.join(dest_abs, name))
    if target != dest_abs and not target.startswith(dest_abs + os.sep):
        return None
    return target


def _find_password(name, pm, log, test):
    """按 已验证→密码本→询问用户 的顺序找可用密码。
    test(pwd:str)->bool 只验证一个最小文件,避免整包试错。
    返回密码字符串;用户取消或超次数返回 False。"""
    for c in pm.candidates():
        if test(c):
            pm.add(c)
            return c
    for attempt in range(1, 4):
        pwd = pm.prompt(name, attempt)
        if pwd is None:
            return False
        if test(pwd):
            pm.add(pwd)
            return pwd
        log(f'  [提示] 密码错误: {name}')
    log(f'  [跳过] 密码尝试次数过多: {name}')
    return False


_TEST_MAX = 16 << 20      # 验证密码最多读这么多(读完能核对校验值,只读开头会把错密码当成对的)


def _read_some(fp, budget, limit=_TEST_MAX):
    n = 0
    while n < limit:
        budget.check_cancel()
        b = fp.read(1 << 20)
        if not b:
            break
        n += len(b)


def _smallest(items, size):
    """验证密码用的文件:最小的非空文件(空文件不用密码也能「解开」,验不出来)。"""
    got = [i for i in items if (size(i) or 0) > 0]
    return min(got, key=size) if got else None


# ---------- 写出文件 ----------

def _new_path(dest_dir, name, log):
    """包里的文件应写到哪里(建好上级目录);越界返回 None。
    包里有同名文件(或只差大小写、非法字符替换后撞名)时加 (1),不覆盖。"""
    target = safe_target(dest_dir, name)
    if target is None or target == os.path.abspath(dest_dir):
        log(f'  [安全] 跳过越界路径: {name}')
        return None
    d = os.path.dirname(target)
    os.makedirs(long_path(d), exist_ok=True)
    return unique_path(d, os.path.basename(target)) if os.path.exists(long_path(target)) else target


def _write_member(dest_dir, name, opener, budget, log, packed=None, mtime=None):
    """把包里的一个文件写到 dest_dir 下(边写边记账)。"""
    target = _new_path(dest_dir, name, log)
    if target is None:
        return
    budget.new_file()
    try:
        with opener() as src, open(long_path(target), 'wb') as out:
            budget.copy(src, out, os.path.basename(target), packed)
    except BaseException:
        _drop(target)            # 只写了一半的文件不留,免得被当成完整的去分类
        raise
    _set_mtime(target, mtime)


def _drop(path):
    try:
        os.remove(long_path(path))
    except OSError:
        pass


def _set_mtime(path, t):
    if t:
        try:
            os.utime(long_path(path), (t, t))
        except (OSError, ValueError, OverflowError):
            pass


# ---------- zip ----------

def _fix_zip_name(info) -> str:
    """修复 zip 中文文件名乱码:没标 UTF-8 的按原始字节重新认。
    苹果电脑打的包是 UTF-8 却不标明,先按 UTF-8 认(要认出汉字才算),再按 GBK。"""
    raw = info.filename
    if info.flag_bits & 0x800:      # 已标记 UTF-8
        return raw
    try:
        b = raw.encode('cp437')
    except UnicodeError:
        return raw
    return _decode_name(b, raw)


def _decode_name(b, fallback):
    try:
        u = b.decode('utf-8')
        if re.search(r'[\u2e80-\uffef]', u) or u.isascii():
            return u
    except UnicodeError:
        pass
    try:
        return b.decode('gbk')
    except UnicodeError:
        pass
    try:
        return b.decode('utf-8')
    except UnicodeError:
        return fallback


def _open_zip(archive_path):
    """打开 zip(支持 .zip.001 和 .z01 + .zip 分卷)。返回 (ZipFile, 需一并关闭的分卷句柄或 None)。"""
    vols = volume_files(archive_path)
    if len(vols) == 1 and not _ZIP_VOL_RE.search(archive_path):
        return _ZipOpen(long_path(archive_path)), None
    spanned = archive_path.lower().endswith('.zip')
    _check_volumes(vols[:-1] if spanned else vols)
    mv = _JoinedFile(vols)
    try:
        if spanned and _eocd(mv)[0] == 0:
            # 旁边的 .z01 和这个包无关(它自己就是完整的)
            mv.close()
            return _ZipOpen(long_path(archive_path)), None
        zf = _ZipOpen(mv)
        if spanned:
            disk, cd_offset = _eocd(mv)
            if disk != len(vols) - 1:
                raise RuntimeError(f'分卷不全:应有 {disk + 1} 卷,只找到 {len(vols)} 卷')
            # 目录里记的是「第几卷 + 卷内位置」,换算成拼起来以后的位置
            shift = zf.start_dir - cd_offset
            for i in zf.infolist():
                i.header_offset += mv.starts[i.volume] - shift
                if hasattr(i, '_end_offset'):
                    i._end_offset = None
        return zf, mv
    except Exception:
        mv.close()
        raise


def _eocd(fp):
    """zip 末尾的目录记录:(最后一卷的编号, 目录在它所在卷里的位置)。"""
    size = fp.seek(0, 2)
    fp.seek(max(0, size - 66000))
    tail = b''
    while True:
        b = fp.read(66000)
        if not b:
            break
        tail += b
    k = tail.rfind(b'PK\x05\x06')
    if k < 0:
        raise zipfile.BadZipFile('不是完整的 zip(可能缺最后一卷)')
    disk, _cd_disk, _n1, _n2, _cd_size, cd_offset = struct.unpack('<HHHHLL', tail[k + 4:k + 20])
    return disk, cd_offset


def _zip_passwords(p):
    """zip 密码没有规定编码:中文密码在 Windows 上多按 GBK,其他软件按 UTF-8,都试。"""
    out = [p.encode('utf-8')]
    try:
        g = p.encode('gbk')
        if g not in out:
            out.append(g)
    except UnicodeError:
        pass
    return out


def _is_link(info):
    return (info.external_attr >> 16) & 0o170000 == 0o120000


def _extract_zip(archive_path, dest_dir, log, pm, budget, keep_times=False):
    """返回 'ok' | 'skip_pw' | 'fail'。"""
    name = os.path.basename(archive_path)
    zf, mv = _open_zip(archive_path)
    try:
        infos = zf.infolist()
        files = [i for i in infos if not i.is_dir() and not _is_link(i)]
        budget.precheck([(_fix_zip_name(i), i.file_size, i.compress_size) for i in files], packed_size(archive_path))
        enc_infos = [i for i in files if i.flag_bits & 0x1]
        pwd = None
        smallest = _smallest(enc_infos, lambda i: i.file_size)
        if smallest is not None:
            if not HAS_AES:
                log(f'  [提示] 未安装 pyzipper,若 {name} 为 AES 加密将无法解压')
            good = {}

            def test(p):
                for b in _zip_passwords(p):
                    try:
                        with zf.open(smallest, pwd=b) as fp:
                            _read_some(fp, budget)
                        good[p] = b
                        return True
                    except (OverLimit, ExtractCancelled):
                        raise
                    except Exception:
                        continue
                return False

            got = _find_password(name, pm, log, test)
            if got is False:
                log(f'  [跳过] 未提供正确密码: {name}')
                return 'skip_pw'
            pwd = good[got]
        elif enc_infos:
            pwd = b'0'           # 加密的全是空文件:随便给一个,免得库报「要密码」
        for info in infos:
            fname = _fix_zip_name(info)
            if info.is_dir():
                target = safe_target(dest_dir, fname)
                if target is None:
                    log(f'  [安全] 跳过越界路径: {fname}')
                else:
                    os.makedirs(long_path(target), exist_ok=True)
                continue
            if _is_link(info):
                continue
            if info.file_size == 0 and info.flag_bits & 0x1:
                _write_member(dest_dir, fname, io.BytesIO, budget, log)
                continue
            mtime = None
            if keep_times:
                try:
                    mtime = time.mktime(tuple(info.date_time) + (0, 0, -1))
                except (ValueError, OverflowError):
                    pass
            _write_member(dest_dir, fname, lambda: zf.open(info, pwd=pwd), budget, log,
                          info.compress_size, mtime)
    finally:
        zf.close()
        if mv:
            mv.close()
    return 'ok'


# ---------- 7z ----------

def _open_7z(archive_path, pwd=None):
    """打开 7z(支持 .7z.001 分卷)。返回 (SevenZipFile, 需一并关闭的分卷句柄或 None)。"""
    if _7Z_VOL_RE.search(archive_path.lower()):
        if not HAS_MV:
            raise RuntimeError('缺少 multivolumefile,无法处理 .7z.001 分卷')
        _check_volumes(volume_files(archive_path))
        base = archive_path[:-4]      # 去掉 .001
        mv = multivolumefile.open(base, mode='rb')
        try:
            return py7zr.SevenZipFile(mv, mode='r', password=pwd), mv
        except Exception:
            mv.close()
            raise
    return py7zr.SevenZipFile(archive_path, mode='r', password=pwd), None


def _7z_needs_password(archive_path):
    try:
        z, mv = _open_7z(archive_path)
        try:
            return z.needs_password()
        finally:
            z.close()
            if mv:
                mv.close()
    except Exception:
        return True      # 打开即失败,通常是加密头


def _7z_files(z):
    return [f for f in z.files if not f.is_directory and not f.is_symlink and not f.is_socket]


if HAS_7Z:
    from py7zr.io import Py7zIO, WriterFactory

    class _SevenOut(Py7zIO):
        """py7zr 解出的内容交给这里写盘:边写边记账,超限 / 取消时抛异常,中途停下。
        path=None 只解不写(验证密码用)。"""

        def __init__(self, path, budget):
            self.path, self.budget, self.n = path, budget, 0
            if path:
                budget.new_file()
            self.fp = open(long_path(path), 'wb') if path else None

        def write(self, s):
            self.n += len(s)
            if self.fp is None:
                self.budget.check_cancel()
            else:
                self.budget.add(len(s), self.n, os.path.basename(self.path))
                self.fp.write(s)
            return len(s)

        def read(self, size=None):
            return b''

        def seek(self, offset, whence=0):
            return 0

        def flush(self):
            if self.fp:
                self.fp.flush()

        def size(self):
            return self.n

        def close(self):
            if self.fp:
                self.fp.close()

    class _SevenFactory(WriterFactory):
        def __init__(self, dest_dir, budget, log, dry=False):
            self.dest, self.budget, self.log, self.dry = os.path.abspath(dest_dir), budget, log, dry
            self.outs = []
            self.made = {}          # 包里的相对路径 → 实际写到的位置

        def create(self, filename):
            path = None
            if not self.dry:
                rel = os.path.relpath(filename, self.dest).replace('\\', '/')
                with self.budget.naming:         # 几个线程同时建文件:定名和占位要一起做
                    path = _new_path(self.dest, rel, self.log)
                    if path is None:
                        return _SevenOut(None, self.budget)
                    out = _SevenOut(path, self.budget)
                self.made[rel] = path
            else:
                out = _SevenOut(None, self.budget)
            self.outs.append(out)
            return out

        def close(self):
            for o in self.outs:
                o.close()


def _7z_run(z, dest_dir, names, budget, log, dry=False):
    """解出 names 里的文件。返回 {包里的相对路径: 实际位置}。"""
    fac = _SevenFactory(dest_dir, budget, log, dry)
    try:
        z.extract(path=os.path.abspath(dest_dir), targets=names, factory=fac)
    finally:
        fac.close()
    budget.check_cancel()
    return fac.made


def _test_7z_password(archive_path, pwd, budget):
    """只解其中最小的一个文件验证密码(不写盘),避免大包整体试错。"""
    try:
        z, mv = _open_7z(archive_path, pwd)
        try:
            f = _smallest(_7z_files(z), lambda f: f.uncompressed)
            if f is not None:
                _7z_run(z, os.getcwd(), [f.filename], budget, lambda m: None, dry=True)
        finally:
            z.close()
            if mv:
                mv.close()
        return True
    except (OverLimit, ExtractCancelled):
        raise
    except Exception:
        budget.check_cancel()
        return False


def _7z_extract_all(archive_path, dest_dir, pwd, log, budget):
    z, mv = _open_7z(archive_path, pwd)
    try:
        good, times = [], {}
        files = _7z_files(z)
        for f in files:
            if safe_target(dest_dir, f.filename) is None:
                log(f'  [安全] 跳过越界路径: {f.filename}')
                continue
            good.append(f.filename)
            if f.lastwritetime is not None:
                times[f.filename.replace('\\', '/')] = f.lastwritetime
        budget.precheck([(f.filename, f.uncompressed, None) for f in files], packed_size(archive_path))
        made = _7z_run(z, dest_dir, good, budget, log)
        for rel, path in made.items():
            if rel in times:
                try:
                    _set_mtime(path, py7zr.helpers.ArchiveTimestamp(times[rel]).totimestamp())
                except Exception:
                    pass
        if len(made) < len(good):
            raise RuntimeError(f'应解出 {len(good)} 个文件,只解出 {len(made)} 个')
    finally:
        z.close()
        if mv:
            mv.close()


def _extract_7z(archive_path, dest_dir, log, pm, budget, keep_times=False):
    """返回 'ok' | 'skip_pw' | 'fail'。"""
    name = os.path.basename(archive_path)
    if _7Z_VOL_RE.search(name):
        _check_volumes(volume_files(archive_path))
    if not _7z_needs_password(archive_path):
        try:
            _7z_extract_all(archive_path, dest_dir, None, log, budget)
            return 'ok'
        except py7zr.exceptions.PasswordRequired:
            pass             # 少数包误报「不用密码」,转去试密码
    got = _find_password(name, pm, log,
                         lambda p: _test_7z_password(archive_path, p, budget))
    if got is False:
        log(f'  [跳过] 未提供正确密码: {name}')
        return 'skip_pw'
    _7z_extract_all(archive_path, dest_dir, got, log, budget)
    return 'ok'


# ---------- rar ----------

def _test_rar_password(archive_path, pwd, budget):
    """只读取其中最小的一个文件验证密码。"""
    try:
        rf = rarfile.RarFile(archive_path)
        rf.setpassword(pwd)
        f = _smallest([i for i in rf.infolist() if i.is_file()], lambda i: i.file_size)
        if f is not None:
            with rf.open(f) as fp:
                _read_some(fp, budget)
        return True
    except (OverLimit, ExtractCancelled, rarfile.RarCannotExec):
        raise                    # 解压程序起不来不是密码的问题
    except Exception:
        return False


def _rar_time(i):
    try:
        if i.mtime is not None:
            return i.mtime.timestamp()          # RAR5 带时区;RAR3 是本地时间
        return time.mktime(tuple(i.date_time) + (0, 0, -1))
    except Exception:
        return None


def _rar_extract_all(archive_path, dest_dir, pwd, log, budget):
    rf = rarfile.RarFile(archive_path)
    if pwd:
        rf.setpassword(pwd)
    files = [i for i in rf.infolist() if i.is_file()]      # 目录随文件带出;链接不解
    budget.precheck([(i.filename, i.file_size, i.compress_size) for i in files], packed_size(archive_path))
    for i in files:
        _write_member(dest_dir, i.filename, lambda: rf.open(i), budget, log, i.compress_size, _rar_time(i))


def _extract_rar(archive_path, dest_dir, log, pm, budget, keep_times=False):
    """返回 'ok' | 'skip_pw' | 'fail'。"""
    name = os.path.basename(archive_path)
    if _PART_RAR_RE.search(name):
        _check_volumes(volume_files(archive_path))
    if not rarfile.RarFile(archive_path).needs_password():      # 文件头加密的也认得出;打不开的就是坏包,不去问密码
        _rar_extract_all(archive_path, dest_dir, None, log, budget)
        return 'ok'

    got = _find_password(name, pm, log,
                         lambda p: _test_rar_password(archive_path, p, budget))
    if got is False:
        log(f'  [跳过] 未提供正确密码: {name}')
        return 'skip_pw'
    _rar_extract_all(archive_path, dest_dir, got, log, budget)
    return 'ok'


# ---------- tar / gz ----------

def _tar_name(n):
    """老式 tar 的中文名是 GBK:Python 按 UTF-8 认不出时会留下占位字符,换回来。"""
    try:
        n.encode('utf-8')
        return n
    except UnicodeError:
        return _decode_name(n.encode('utf-8', 'surrogateescape'), n.encode('utf-8', 'replace').decode('utf-8'))


def _extract_tar(archive_path, dest_dir, log, pm, budget, keep_times=False):
    """返回 'ok' (tar 无密码,始终返回 ok 或 raise)。大小不预先算(压缩的 tar 要整个解一遍才知道),边解边数。"""
    size = packed_size(archive_path)
    with tarfile.open(archive_path) as tf:
        for m in tf:
            budget.check_cancel()
            if not m.isreg():
                continue          # 跳过符号链接/设备文件等
            budget.precheck([(m.name, m.size, None)], 0)
            _write_member(dest_dir, _tar_name(m.name), lambda: tf.extractfile(m), budget, log,
                          size, m.mtime if keep_times else None)
    return 'ok'


def _extract_gz(archive_path, dest_dir, log, pm, budget, keep_times=False):
    """返回 'ok'。"""
    out_name = os.path.basename(archive_path)[:-3] or 'gz解压文件'
    os.makedirs(long_path(dest_dir), exist_ok=True)
    _write_member(dest_dir, out_name, lambda: gzip.open(archive_path, 'rb'), budget, log, packed_size(archive_path))
    return 'ok'


# ---------- 统一入口 ----------

_MAGIC = ((b'PK\x03\x04', 'zip'), (b'PK\x05\x06', 'zip'), (b'7z\xbc\xaf\x27\x1c', '7z'), (b'Rar!\x1a\x07', 'rar'))


def _real_kind(path, kind):
    """扩展名和实际格式不符(rar 改名成 zip 之类)时按实际格式解。"""
    if kind not in ('zip', '7z', 'rar'):
        return kind
    try:
        with open(long_path(path), 'rb') as f:
            head = f.read(8)
    except OSError:
        return kind
    return next((k for m, k in _MAGIC if head.startswith(m)), kind)


def extract_archive(archive_path: str, dest_dir: str, log, pm, budget=None, keep_times=False) -> str:
    """解压一个压缩包到 dest_dir。
    返回 'ok' | 'skip_pw' | 'fail' | 'over_limit'(原因在 budget.over)。pm 为密码管理器。
    点了取消时抛 ExtractCancelled。keep_times=True:zip / tar 解出的文件保留包里记的修改时间(7z / rar 一直保留)。"""
    name = os.path.basename(archive_path)
    kind = archive_kind(name)
    if budget is None:
        budget = Budget(dest_dir, log)
    real = _real_kind(archive_path, kind)
    if real != kind:
        log(f'  [提示] {name} 实际是 {real} 格式,按 {real} 解压')
        kind = real
    try:
        if kind in ('zip', 'zip-vol'):
            return _extract_zip(archive_path, dest_dir, log, pm, budget, keep_times)
        if kind in ('7z', '7z-vol'):
            if not HAS_7Z:
                log(f'  [跳过] 未安装 py7zr,无法解压 7z: {name}')
                return 'fail'
            if kind == '7z-vol' and not HAS_MV:
                log(f'  [跳过] 未安装 multivolumefile,无法解压 7z 分卷: {name}')
                return 'fail'
            return _extract_7z(archive_path, dest_dir, log, pm, budget, keep_times)
        if kind == 'rar':
            if not HAS_RAR:
                log(f'  [跳过] 未安装 rarfile/unrar,无法解压 rar: {name}')
                return 'fail'
            return _extract_rar(archive_path, dest_dir, log, pm, budget, keep_times)
        if kind == 'tar':
            return _extract_tar(archive_path, dest_dir, log, pm, budget, keep_times)
        if kind == 'gz':
            return _extract_gz(archive_path, dest_dir, log, pm, budget, keep_times)
        return 'fail'
    except ExtractCancelled:
        raise
    except Exception as e:
        if budget.over is not None:
            log(f'  [超限] {name}: {budget.over}')
            return 'over_limit'
        if budget.cancel is not None and budget.cancel.is_set():
            raise ExtractCancelled()
        log(f'  [错误] 解压失败 {name}: {e}')
        return 'fail'


def extract_all_recursive(archive_path: str, dest_dir: str, log, pm,
                          failures, skip_pws, depth=0, cancel=None, budget=None, keep_times=False):
    """递归解压(最多 5 层)。
    解压失败追加到 failures,因密码未提供而跳过的追加到 skip_pws。
    整棵树(包里套的包)共用一个 budget;任何一层超限,整个停下返回 'over_limit',
    已解出的是半份数据,调用方要把 dest_dir 整个删掉(见 discard)。
    返回 'ok' | 'skip_pw' | 'fail' | 'over_limit'。"""
    if budget is None:
        budget = Budget(dest_dir, log, cancel)
    if cancel is not None and cancel.is_set():
        return 'fail'
    if depth > 5:
        log(f'  [提示] 嵌套层数过深,停止: {os.path.basename(archive_path)}')
        failures.append(archive_path)
        return 'fail'
    try:
        result = extract_archive(archive_path, dest_dir, log, pm, budget, keep_times)
    except ExtractCancelled:
        return 'fail'
    if result == 'over_limit':
        return result
    if result == 'skip_pw':
        skip_pws.append(archive_path)
        return 'skip_pw'
    if result != 'ok':
        failures.append(archive_path)
        if depth:                # 套在里面的包解到一半坏了:原包会放进「解压失败」,半份内容不拿去分类
            shutil.rmtree(long_path(dest_dir), ignore_errors=True)
        return 'fail'
    # 先快照收集本层解压出的嵌套压缩包,再逐个递归
    nested = []
    for root, _, files in os.walk(long_path(dest_dir)):
        for f in files:
            kind = archive_kind(f)
            fp = os.path.join(root, f)
            if kind and kind != 'volume-later':
                nested.append(fp)
            elif kind and not has_volume_head(fp):
                log(f'  [提示] 只有分卷的后续卷,缺首卷 {os.path.basename(volume_head(fp))}: {f}')
                failures.append(fp)
    for n in nested:
        sub = unique_path(os.path.dirname(n), os.path.basename(n) + '_解压')
        os.makedirs(long_path(sub), exist_ok=True)
        if extract_all_recursive(n, sub, log, pm, failures, skip_pws, depth + 1, cancel,
                                 budget, keep_times) == 'over_limit':
            return 'over_limit'
        if cancel is not None and cancel.is_set():
            break
    return 'ok'


def discard(sub_dir, tmp_root):
    """删掉一个超限包已解出的部分。只删本工具自己建的临时目录下面的,别的一律不碰。"""
    a, r = os.path.abspath(sub_dir), os.path.abspath(tmp_root)
    if a == r or not a.startswith(r + os.sep):
        raise ValueError(f'不在临时目录里,不删: {sub_dir}')
    shutil.rmtree(long_path(a), ignore_errors=True)
