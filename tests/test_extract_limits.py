# -*- coding: utf-8 -*-
"""解压用量上限、分卷、中文名、密码验证。数据全部是编造的。"""
import gzip
import io
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import threading
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fac import extract as ex  # noqa: E402
from fac import extract_limits as EL  # noqa: E402
from fac.password import PasswordManager  # noqa: E402

MB = 1 << 20


def pm(*seeds):
    return PasswordManager(lambda n, a: None, seeds=list(seeds))


def lim(**kw):
    return dict(EL.DEFAULTS, reserve_gb=0.001, **kw)


def run(arc, tmp_path, cancel=None, seeds=(), keep_times=False, **kw):
    """→ (结果, 输出目录, 日志, budget, 失败的包)。"""
    out = tmp_path / '临时' / 'arc_1'
    out.mkdir(parents=True)
    logs, fails = [], []
    b = EL.Budget(str(out), logs.append, cancel, lim(**kw))
    r = ex.extract_all_recursive(str(arc), str(out), logs.append, pm(*seeds), fails, [], cancel=cancel, budget=b,
                                 keep_times=keep_times)
    return r, out, '\n'.join(logs), b, fails


def files_in(d):
    return sorted(os.path.relpath(os.path.join(r, f), d).replace(os.sep, '/') for r, _d, fs in os.walk(d) for f in fs)


def size_in(d):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _d, fs in os.walk(d) for f in fs)


def mkzip(path, items, comp=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, 'w', comp) as z:
        for n, b in items:
            z.writestr(n, b)
    return path


# ---------- 上限 ----------

def test_ratio_bomb_blocked_before_writing(tmp_path):
    a = mkzip(tmp_path / '炸弹.zip', [('零.txt', b'\0' * (30 * MB))])
    r, out, log, b, _ = run(a, tmp_path)
    assert r == 'over_limit' and '压缩比异常' in str(b.over) and '[超限]' in log
    assert files_in(out) == []


def test_small_high_ratio_file_is_fine(tmp_path):
    a = mkzip(tmp_path / 'a.zip', [('流水.csv', b'0' * (5 * MB))])
    assert run(a, tmp_path)[0] == 'ok'


def test_total_file_and_count_limits(tmp_path):
    blob = os.urandom(2 * MB)
    a = mkzip(tmp_path / 'a.zip', [(f'{i}.bin', blob) for i in range(4)], zipfile.ZIP_STORED)
    for k, kw in enumerate([dict(total_gb=5 / 1024), dict(file_gb=1 / 1024), dict(files=3)]):
        d = tmp_path / str(k)
        d.mkdir()
        r, out, _log, b, _ = run(a, d, **kw)
        assert r == 'over_limit' and files_in(out) == [], (kw, b.over)
    ok = tmp_path / 'ok'
    ok.mkdir()
    r, out, *_ = run(a, ok, total_gb=9 / 1024, files=4)
    assert r == 'ok' and len(files_in(out)) == 4


def test_faked_size_in_header_still_stopped(tmp_path):
    """包里写的大小造假(写小):预先算账拦不住,边解边数要拦住。"""
    a = tmp_path / 'a.tar.gz'
    with tarfile.open(a, 'w:gz') as t:
        for i in range(6):
            ti = tarfile.TarInfo(f'{i}.bin')
            ti.size = MB
            t.addfile(ti, io.BytesIO(os.urandom(MB)))
    r, out, _log, b, _ = run(a, tmp_path, total_gb=3 / 1024)
    assert r == 'over_limit' and size_in(out) <= 3 * MB
    # gz 不写真实大小,全靠边解边数
    g = tmp_path / '日志.txt.gz'
    with gzip.open(g, 'wb') as f:
        f.write(b'\0' * (40 * MB))
    d = tmp_path / 'gz'
    d.mkdir()
    r, out, _log, b, _ = run(g, d)
    assert r == 'over_limit' and '压缩比' in str(b.over) and files_in(out) == []


def test_nested_archives_share_one_budget(tmp_path):
    """每个内层包都不大,合起来超限:整棵树一本账才数得住。"""
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('x.bin', b'ab' * (MB // 2) + os.urandom(1000))
    a = mkzip(tmp_path / 'a.zip', [(f'{i}.zip', inner.getvalue()) for i in range(10)])
    r, _out, _log, b, _ = run(a, tmp_path, total_gb=5 / 1024)
    assert r == 'over_limit' and b.bytes <= 6 * MB
    d = tmp_path / '2'
    d.mkdir()
    assert run(a, d, total_gb=20 / 1024)[0] == 'ok'


def test_disk_space_checked_before_and_during(tmp_path, monkeypatch):
    a = mkzip(tmp_path / 'a.zip', [('a.bin', os.urandom(3 * MB))])
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(EL.shutil, 'disk_usage', lambda p: usage._replace(free=3 * MB))
    r, out, _log, b, _ = run(a, tmp_path)
    assert r == 'over_limit' and '磁盘空间不够' in str(b.over) and files_in(out) == []
    # 解压途中磁盘被别的程序占满
    g = tmp_path / 'b.bin.gz'
    with gzip.open(g, 'wb') as f:
        f.write(os.urandom(4 * MB))
    monkeypatch.setattr(EL, 'DISK_EVERY', MB)
    monkeypatch.setattr(EL.shutil, 'disk_usage', lambda p: usage._replace(free=1000))
    d = tmp_path / '2'
    d.mkdir()
    r, out, _log, b, _ = run(g, d)
    assert r == 'over_limit' and '磁盘只剩' in str(b.over) and files_in(out) == []


def _mk7z(path, items, **kw):
    py7zr = pytest.importorskip('py7zr')
    with py7zr.SevenZipFile(str(path), 'w', **kw) as z:
        for n, b in items:
            z.writestr(b, n)
    return path


def test_7z_limits_checked_while_extracting(tmp_path, monkeypatch):
    a = _mk7z(tmp_path / 'a.7z', [(f'{i}.bin', os.urandom(2 * MB)) for i in range(4)])
    monkeypatch.setattr(EL.Budget, 'precheck', lambda *k: None)       # 当作包里写的大小造了假
    r, out, _log, b, _ = run(a, tmp_path, total_gb=5 / 1024)
    assert r == 'over_limit' and size_in(out) <= 5 * MB


def test_7z_bomb_and_normal(tmp_path):
    a = _mk7z(tmp_path / 'a.7z', [('零.bin', b'\0' * (40 * MB))])
    r, out, _log, b, _ = run(a, tmp_path)
    assert r == 'over_limit' and files_in(out) == []
    a = _mk7z(tmp_path / 'b.7z', [('张三/流水.txt', b'x' * 10), ('空.txt', b'')])
    d = tmp_path / '2'
    d.mkdir()
    r, out, *_ = run(a, d)
    assert r == 'ok' and files_in(out) == ['张三/流水.txt', '空.txt']


@pytest.mark.parametrize('kind', ['zip', '7z', 'tar.gz'])
def test_cancel_in_the_middle_of_one_big_file(tmp_path, monkeypatch, kind):
    blob = os.urandom(8 * MB)
    a = tmp_path / f'a.{kind}'
    if kind == 'zip':
        mkzip(a, [('a.bin', blob)])
    elif kind == '7z':
        _mk7z(a, [('a.bin', blob)])
    else:
        with tarfile.open(a, 'w:gz') as t:
            ti = tarfile.TarInfo('a.bin')
            ti.size = len(blob)
            t.addfile(ti, io.BytesIO(blob))
    ev = threading.Event()
    real = EL.Budget.add

    def add(self, *k):
        real(self, *k)
        if self.bytes > 2 * MB:
            ev.set()
    monkeypatch.setattr(EL.Budget, 'add', add)
    r, out, log, b, fails = run(a, tmp_path, cancel=ev)
    assert r == 'fail' and not fails and b.bytes < 6 * MB and '[错误]' not in log


def test_discard_only_inside_temp(tmp_path):
    keep = tmp_path / '别的'
    keep.mkdir()
    t = tmp_path / 'tmp'
    (t / 'arc_1').mkdir(parents=True)
    for bad in (keep, t, tmp_path):
        with pytest.raises(ValueError):
            ex.discard(str(bad), str(t))
    ex.discard(str(t / 'arc_1'), str(t))
    assert keep.exists() and t.exists() and not (t / 'arc_1').exists()


def test_limits_from_config(tmp_path, monkeypatch):
    from fac import config as conf
    monkeypatch.setattr(conf, 'CONF_DIR', str(tmp_path))
    monkeypatch.setattr(conf, 'CONF_FILE', str(tmp_path / 'c.json'))
    conf.save_config({'extract_limits': {'total_gb': 50, 'files': 'x', 'ratio': 0}})
    got = EL.limits()
    assert got['total_gb'] == 50 or got == EL.DEFAULTS      # 写坏的配置退回默认,不报错
    conf.save_config({'extract_limits': {'total_gb': 50, 'ratio': 0}})
    assert EL.limits()['total_gb'] == 50 and EL.limits()['ratio'] == 500


# ---------- 不丢、不覆盖 ----------

def test_same_name_members_all_kept(tmp_path):
    with pytest.warns(UserWarning):
        a = mkzip(tmp_path / 'a.zip', [('回执.txt', b'1'), ('回执.txt', b'2'), ('a:b?.txt', b'3'), ('a_b_.txt', b'4')])
    r, out, *_ = run(a, tmp_path)
    assert r == 'ok' and set(files_in(out)) == {'a_b_(1).txt', 'a_b_.txt', '回执(1).txt', '回执.txt'}


def test_windows_unsafe_names():
    d = os.path.abspath('/x') if os.sep == '/' else 'C:\\x'
    assert ex.safe_target(d, '材料. /CON.txt') == os.path.join(d, '材料', '_CON.txt')
    assert ex.safe_target(d, '../a') is None


def test_too_deep_archive_reported_not_lost(tmp_path):
    b = b'deep'
    name = '最里层.txt'
    for i in range(8):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr(name, b)
        b, name = buf.getvalue(), f'{i}.zip'
    a = tmp_path / 'a.zip'
    a.write_bytes(b)
    r, _out, log, _b, fails = run(a, tmp_path)
    assert r == 'ok' and len(fails) == 1 and '嵌套层数过深' in log


def test_nested_broken_archive_leaves_no_partial(tmp_path):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, 'w') as z:
        z.writestr('a.txt', b'AAAA')
        z.writestr('b.txt', b'BBBB')
    bad = inner.getvalue().replace(b'BBBB', b'BxBB')        # 第二个文件校验不对
    a = mkzip(tmp_path / 'a.zip', [('里面.zip', bad), ('好的.txt', b'ok')])
    r, out, _log, _b, fails = run(a, tmp_path)
    assert r == 'ok' and len(fails) == 1 and files_in(out) == ['好的.txt', '里面.zip']


# ---------- 分卷 ----------

def split(path, n):
    b = path.read_bytes()
    k = -(-len(b) // n)
    out = []
    for i in range(n):
        p = path.with_name(f'{path.name}.{i + 1:03d}')
        p.write_bytes(b[i * k:(i + 1) * k])
        out.append(p)
    path.unlink()
    return out


def test_zip_001_volumes(tmp_path):
    a = mkzip(tmp_path / '某银行.zip', [('张三.bin', os.urandom(3000)), ('李四.txt', b'x')])
    v = split(a, 3)
    assert ex.unit_name(str(v[0])) == '某银行' and ex.volume_files(str(v[0])) == [str(p) for p in v]
    r, out, *_ = run(v[0], tmp_path)
    assert r == 'ok' and files_in(out) == ['张三.bin', '李四.txt']
    v[1].unlink()
    d = tmp_path / '2'
    d.mkdir()
    r, _o, log, _b, fails = run(v[0], d)
    assert r == 'fail' and fails and '缺第 2 卷' in log
    v[0].unlink()
    assert not ex.has_volume_head(str(v[2]))


@pytest.mark.skipif(not shutil.which('zip'), reason='没有 zip 命令')
def test_z01_volumes(tmp_path):
    src = tmp_path / 's'
    src.mkdir()
    for i in range(4):
        (src / f'f{i}.bin').write_bytes(bytes([i]) + os.urandom(60000))
    subprocess.run(['zip', '-q', '-r', '-s', '64k', str(tmp_path / 'a.zip'), '.'], cwd=src, check=True)
    vols = ex.volume_files(str(tmp_path / 'a.zip'))
    assert len(vols) == 4 and vols[-1].endswith('a.zip')
    r, out, log, *_ = run(tmp_path / 'a.zip', tmp_path)
    assert r == 'ok', log
    assert all((out / f'f{i}.bin').read_bytes() == (src / f'f{i}.bin').read_bytes() for i in range(4))
    os.remove(vols[1])
    d = tmp_path / '2'
    d.mkdir()
    r, _o, log, *_ = run(tmp_path / 'a.zip', d)
    assert r == 'fail' and '分卷不全' in log


def test_volume_head_names():
    assert ex.volume_head('/x/a.part02.rar') == '/x/a.part01.rar'
    assert ex.volume_head('/x/a.7z.003') == '/x/a.7z.001'
    assert ex.volume_head('/x/a.z01') == '/x/a.zip' and ex.volume_head('/x/a.r00') == '/x/a.rar'
    assert ex.volume_head('/x/a.zip') is None


# ---------- 中文名、密码、时间 ----------

def _raw_name_zip(path, raw):
    """文件名按给定字节写进 zip、不标 UTF-8(苹果电脑、老式 Windows 软件打的包)。"""
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr('N' * len(raw), b'x')
    path.write_bytes(b.getvalue().replace(b'N' * len(raw), raw))
    return path


@pytest.mark.parametrize('enc', ['utf-8', 'gbk'])
def test_zip_chinese_names_without_utf8_flag(tmp_path, enc):
    a = _raw_name_zip(tmp_path / 'a.zip', '张三_户籍信息.txt'.encode(enc))
    assert files_in(run(a, tmp_path)[1]) == ['张三_户籍信息.txt']


def test_tar_gbk_names(tmp_path):
    a = tmp_path / 'a.tar'
    with tarfile.open(a, 'w', format=tarfile.GNU_FORMAT, encoding='gbk') as t:
        ti = tarfile.TarInfo('李四/流水.txt')
        ti.size = 1
        t.addfile(ti, io.BytesIO(b'x'))
    assert files_in(run(a, tmp_path)[1]) == ['李四/流水.txt']


def _legacy_zip(path, pwd):
    """老式 ZipCrypto 加密(只有 1 个字节能验密码,错密码每 256 个就有 1 个混过去)。"""
    import zlib
    data = b'secret-content-0123456789' * 4
    crc = zlib.crc32(data)
    tab = [0] * 256
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
        tab[i] = c
    k = [0x12345678, 0x23456789, 0x34567890]

    def upd(ch):
        k[0] = (k[0] >> 8) ^ tab[(k[0] ^ ch) & 255]
        k[1] = ((k[1] + (k[0] & 255)) * 134775813 + 1) & 0xffffffff
        k[2] = (k[2] >> 8) ^ tab[(k[2] ^ (k[1] >> 24)) & 255]
    for ch in pwd:
        upd(ch)
    enc = bytearray()
    for ch in b'\x07' * 11 + bytes([crc >> 24]) + data:
        t = (k[2] | 2) & 0xffff
        enc.append(ch ^ (((t * (t ^ 1)) >> 8) & 255))
        upd(ch)
    n = b'a.txt'
    common = struct.pack('<HHHHHLLLHH', 20, 1, 0, 0, 0x21, crc, len(enc), len(data), len(n), 0)
    local = b'PK\x03\x04' + common + n + bytes(enc)
    cd = b'PK\x01\x02' + struct.pack('<H', 20) + common + struct.pack('<HHHLL', 0, 0, 0, 0, 0) + n
    path.write_bytes(local + cd + b'PK\x05\x06' + struct.pack('<HHHHLLH', 0, 0, 1, 1, len(cd), len(local), 0))
    return path


def test_wrong_password_not_mistaken(tmp_path):
    a = _legacy_zip(tmp_path / 'a.zip', b'right-one')
    r, out, log, *_ = run(a, tmp_path, seeds=[f'wrong{i}' for i in range(800)] + ['right-one'])
    assert r == 'ok', log
    assert (out / 'a.txt').read_bytes().startswith(b'secret')


def test_chinese_password_gbk(tmp_path):
    a = _legacy_zip(tmp_path / 'a.zip', '专案一'.encode('gbk'))
    assert run(a, tmp_path, seeds=['专案一'])[0] == 'ok'


def test_7z_wrong_password_with_empty_file(tmp_path):
    a = _mk7z(tmp_path / 'a.7z', [('空.txt', b''), ('b.txt', b'data')], password='right')
    r, out, *_ = run(a, tmp_path, seeds=['wrong', 'right'])
    assert r == 'ok' and (out / 'b.txt').read_bytes() == b'data' and (out / '空.txt').exists()


def test_wrong_extension(tmp_path):
    a = _mk7z(tmp_path / 'a.7z', [('b.txt', b'data')])
    z = a.rename(tmp_path / 'a.zip')
    r, out, log, *_ = run(z, tmp_path)
    assert r == 'ok' and files_in(out) == ['b.txt'] and '实际是 7z' in log


def test_keep_times(tmp_path):
    a = tmp_path / 'a.zip'
    with zipfile.ZipFile(a, 'w') as z:
        z.writestr(zipfile.ZipInfo('旧.txt', (2019, 5, 6, 7, 8, 10)), b'x')
    import datetime
    _r, out, *_ = run(a, tmp_path, keep_times=True)
    assert datetime.datetime.fromtimestamp(os.path.getmtime(out / '旧.txt')).year == 2019


# ---------- rar(在非 Windows 上要有 unrar / rar 命令才跑) ----------

RAR_FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'rar')


@pytest.mark.skipif(os.name != 'nt' and not shutil.which('unrar'), reason='没有 unrar 命令')
def test_rar_fixture(tmp_path, unrar_here):
    """现成的小样例(编造内容):加密(密码 abc)、分 2 卷、含空文件。Windows 上用的是随程序打包的 UnRAR.exe。"""
    r, out, log, *_ = run(os.path.join(RAR_FIX, 'sample.part1.rar'), tmp_path, seeds=['xx', 'abc'])
    assert r == 'ok', log
    assert files_in(out) == ['张三/流水.txt', '空.txt']
    assert (out / '张三' / '流水.txt').read_bytes()[:4] == b'0000'


need_rar = pytest.mark.skipif(not (shutil.which('rar') and shutil.which('unrar') and ex.HAS_RAR), reason='没有 rar 命令')


@pytest.fixture
def unrar_here(monkeypatch):
    if os.name != 'nt':
        monkeypatch.setattr(ex.rarfile, 'UNRAR_TOOL', 'unrar')
        monkeypatch.setattr(ex.rarfile, 'CURRENT_SETUP', None)


def _rar(tmp_path, items, *args):
    s = tmp_path / 'rs'
    s.mkdir()
    for n, b in items:
        (s / n).write_bytes(b)
    subprocess.run(['rar', 'a', '-idq', *args, str(tmp_path / 'a.rar'), '.'], cwd=s, check=True)


@need_rar
def test_rar_normal_password_and_volumes(tmp_path, unrar_here):
    items = [('张三.bin', os.urandom(150000)), ('空.txt', b'')]
    _rar(tmp_path, items, '-hpabc', '-v64k')
    first = tmp_path / 'a.part1.rar'
    r, out, log, *_ = run(first, tmp_path, seeds=['xx', 'abc'])
    assert r == 'ok', log
    assert files_in(out) == ['张三.bin', '空.txt'] and (out / '张三.bin').read_bytes() == items[0][1]
    (tmp_path / 'a.part2.rar').unlink()
    d = tmp_path / '2'
    d.mkdir()
    r, _o, log, *_ = run(first, d, seeds=['abc'])
    assert r == 'fail' and '缺第 2 卷' in log


@pytest.mark.skipif(not ex.HAS_RAR, reason='没有 rarfile')
def test_broken_rar_does_not_ask_password(tmp_path):
    a = tmp_path / 'a.rar'
    a.write_bytes(b'not a rar')
    asked, fails, logs = [], [], []
    out = tmp_path / 'o'
    out.mkdir()
    p = PasswordManager(lambda n, k: asked.append(n))
    assert ex.extract_all_recursive(str(a), str(out), logs.append, p, fails, []) == 'fail'
    assert not asked and fails


@need_rar
def test_rar_bomb(tmp_path, unrar_here):
    _rar(tmp_path, [('零.bin', b'\0' * (30 * MB))])
    r, out, _log, b, _ = run(tmp_path / 'a.rar', tmp_path)
    assert r == 'over_limit' and files_in(out) == []


# ---------- 接到归档、文件整理里 ----------

def test_person_job_isolates_bomb_and_continues(tmp_path, monkeypatch):
    from fac.pipeline import JobOptions, run_job
    from fac.roster import Roster
    src = tmp_path / '收件'
    src.mkdir()
    mkzip(src / '坏包.zip', [('张三_a.txt', b'half'), ('零.txt', b'\0' * (30 * MB))])
    mkzip(src / '好包.zip', [('张三_b.txt', b'good'), ('__MACOSX/._张三_b.txt', b'junk'), ('Thumbs.db', b'j')])
    (src / '缺首卷.7z.002').write_bytes(b'x')
    out = tmp_path / '结果'
    got, logs = {}, []
    run_job(JobOptions([str(src)], str(out), Roster.from_text('张三'), unit_mode='none'),
            logs.append, lambda *a: None, lambda n, a: None, done_cb=got.update)
    assert [o['name'] for o in got['over_limit']] == ['坏包.zip'] and '压缩比' in got['over_limit'][0]['reason']
    assert (out / '解压超限' / '坏包.zip').exists() and (src / '坏包.zip').exists()
    assert os.listdir(out / '张三') == ['张三_b.txt'] and got['files'] == 1
    assert len(got['orphans']) == 1 and any('找不到首卷' in m for m in logs)
    assert not [n for n in os.listdir(out) if n.startswith('.分类tmp_')]
    run_job(JobOptions([str(src)], str(out), Roster.from_text('张三'), unit_mode='none'),
            logs.append, lambda *a: None, lambda n, a: None)
    assert os.listdir(out / '解压超限') == ['坏包.zip']          # 再导入一次不重复放
    from fac.library import Library
    assert '解压超限' not in Library(str(out)).existing


def test_delete_ok_removes_all_volumes_only_when_done(tmp_path, monkeypatch):
    from fac import pipeline as P
    from fac.roster import Roster
    v = split(mkzip(tmp_path / 'a.zip', [('张三.txt', b'x' * 500)]), 2)
    monkeypatch.setattr(P, 'delete_to_trash', lambda p: os.remove(p) or '回收站')
    P.run_job(P.JobOptions([str(v[0])], str(tmp_path / 'o'), Roster.from_text('张三'), delete_ok=True),
              lambda m: None, lambda *a: None, lambda n, a: None)
    assert not any(p.exists() for p in v)


def test_organize_skips_bomb_and_uses_real_year(tmp_path):
    from fac.organize import OrganizeOptions, run_organize
    src = tmp_path / 's'
    src.mkdir()
    mkzip(src / '炸弹.zip', [('零.txt', b'\0' * (30 * MB))])
    with zipfile.ZipFile(src / '旧资料.zip', 'w') as z:
        z.writestr(zipfile.ZipInfo('说明.txt', (2019, 5, 6, 7, 8, 10)), b'x')
    out = tmp_path / 'o'
    logs = []
    run_organize(OrganizeOptions([str(src)], str(out), extract_archives=True), logs.append, lambda *a: None)
    fs = files_in(out)
    assert any('/2019/' in f and f.endswith('说明.txt') for f in fs), fs
    assert any(f.endswith('炸弹.zip') for f in fs) and not any(f.endswith('零.txt') for f in fs)
    assert any('[超限]' in m for m in logs)
