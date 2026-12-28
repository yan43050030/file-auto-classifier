# -*- coding: utf-8 -*-
"""流水识别结果的磁盘缓存。

同一份文件(按内容 sha1 认)识别过一次,结果存在本机的缓存目录里;以后再出账户汇总、清洗、人员往来、
查看流水时直接取,不再从头读表、认表头、逐行解析 —— 老案件重新汇总从几分钟降到几秒。

- 键 = 文件内容的 sha1 + 识别程序的版本(程序升级、识别规则变了,旧缓存自动不用);
- 只存在本机(默认 ~/.file_auto_classifier/parse_cache),不写进归档库,归档库拷给别人不会带上;
- 总量超过上限时删掉最久没用的;缓存坏了 / 读不了就当没有,照常重新识别。
环境变量 FAC_CACHE_DIR 可改位置,FAC_NO_CACHE=1 关掉。
"""

import gzip
import hashlib
import os
import pickle
import threading
import time

LIMIT_BYTES = 2 << 30            # 缓存总量上限 2 GB
_PRUNE_EVERY = 50                # 每写这么多份检查一次总量
_lock = threading.Lock()
_writes = 0
_tag = None
stats = {'hit': 0, 'miss': 0}


def cache_dir():
    d = os.environ.get('FAC_CACHE_DIR')
    if d:
        return d
    from . import config as conf
    return os.path.join(conf.CONF_DIR, 'parse_cache')


def enabled():
    return os.environ.get('FAC_NO_CACHE', '') not in ('1', 'true', 'yes')


def engine_tag():
    """识别程序的版本:软件版本号 + 识别代码的内容(源码运行时改了识别规则也会换)。"""
    global _tag
    if _tag is None:
        from . import VERSION
        h = hashlib.sha1(VERSION.encode('utf-8'))
        here = os.path.dirname(os.path.abspath(__file__))
        for rel in ('flowcore/statement_parser.py', 'flowcore/quick_tools.py', 'flowcore/materials.py', 'parse_cache.py', 'pdf_flow.py',
                    'info_extract.py'):
            try:
                with open(os.path.join(here, rel), 'rb') as fp:
                    h.update(fp.read())
            except OSError:
                pass
        _tag = h.hexdigest()[:12]
    return _tag


def _path(kind, digest):
    return os.path.join(cache_dir(), engine_tag(), digest[:2], f'{digest}.{kind}.pkl.gz')


def _load(kind, digest):
    if not enabled():
        return None, False
    p = _path(kind, digest)
    try:
        with gzip.open(p, 'rb') as fp:
            obj = pickle.load(fp)
        try:
            os.utime(p, None)          # 记下最近用过,清理时留着
        except OSError:
            pass
        stats['hit'] += 1
        return obj, True
    except FileNotFoundError:
        return None, False
    except Exception:                  # 坏了:删掉,重新识别
        try:
            os.remove(p)
        except OSError:
            pass
        return None, False


def _save(kind, digest, obj):
    global _writes
    if not enabled():
        return
    p = _path(kind, digest)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f'{p}.{os.getpid()}.{threading.get_ident()}.tmp'
        with gzip.open(tmp, 'wb', compresslevel=1) as fp:
            pickle.dump(obj, fp, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, p)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return
    with _lock:
        _writes += 1
        due = _writes % _PRUNE_EVERY == 1
    if due:
        prune()


def prune(limit=LIMIT_BYTES):
    """删掉旧版本程序留下的缓存;总量超上限时从最久没用的删起。"""
    root = cache_dir()
    try:
        tags = os.listdir(root)
    except OSError:
        return
    files = []
    for t in tags:
        d = os.path.join(root, t)
        if not os.path.isdir(d):
            continue
        for r, _dirs, fs in os.walk(d):
            for f in fs:
                fp = os.path.join(r, f)
                try:
                    st = os.stat(fp)
                except OSError:
                    continue
                old_tag = t != engine_tag()
                stale_tmp = f.endswith('.tmp') and time.time() - st.st_mtime > 3600
                if old_tag or stale_tmp:
                    try:
                        os.remove(fp)
                    except OSError:
                        pass
                    continue
                files.append((st.st_mtime, st.st_size, fp))
    total = sum(s for _m, s, _f in files)
    for _m, s, fp in sorted(files):
        if total <= limit:
            break
        try:
            os.remove(fp)
            total -= s
        except OSError:
            pass


def clear():
    import shutil
    shutil.rmtree(cache_dir(), ignore_errors=True)


# ---------- 对外:带缓存的识别 ----------

def parse_flow(name, raw, digest=None):
    """识别一份流水(先去掉本工具加的工作表)。返回 quick_tools.Parsed;filename 用这次的文件名。"""
    from .flowcore import quick_tools as QT
    from . import flow_templates as FT
    FT.install()
    digest = digest or hashlib.sha1(raw).hexdigest()
    p, hit = _load('flow', digest)
    if hit:
        # 认列模板改过(新存、改了、删了)的表头格式,旧结果不能用,重新识别
        used = (p.res.meta.get('template') or {}).get('id') if p.res else None
        want = FT.current_id(p.res.meta.get('signature')) if p.res else None
        if used == want:
            p.filename = name
            return p
    stats['miss'] += 1
    from .accounts import _strip_generated
    b = raw
    try:
        b = _strip_generated(raw)
    except Exception:
        pass
    p = QT.parse_all([(name, b)])[0]
    if p.res:
        from .flowcore import materials as M
        _clear_blanks(p.res.meta.get('opening_records'))
        t = M.match_type(p.res.meta.get('headers') or [])
        if t is not None and t.key == 'upay_tx':
            p.res, p.error = None, '银联交易流水:和银行流水记的是同一笔消费,不重复计入账户汇总'
    _save('flow', digest, p)
    return p


def cached(kind, raw, fn):
    """按文件内容缓存 fn() 的结果。"""
    digest = hashlib.sha1(raw).hexdigest()
    obj, hit = _load(kind, digest)
    if not hit:
        stats['miss'] += 1
        obj = fn()
        _save(kind, digest, obj)
    return obj


def _clear_blanks(recs):
    """账号写「空」「-」的是没有账号,不然几张卡会被当成同一个账号。"""
    from .fillin import blank
    for r in recs or []:
        for k, v in r.items():
            if not k.startswith('_') and isinstance(v, str) and v and blank(v):
                r[k] = ''


def _real_openings(recs, raw):
    """协查反馈里查封措施、共有权、企业登记这些表也有「账号」「证件号码」几个字,表头会被当成开户登记读进来:去掉。"""
    import re
    from .flowcore import materials as M
    if not recs:
        return recs
    _clear_blanks(recs)
    book = M.read_book(raw, '')
    other = {r.sheet for r in book.records} | set(book.empty)
    out = []
    for r in recs:
        has_no = any(len(re.sub(r'\D', '', str(r.get(k) or ''))) >= 6 for k in ('account_no', 'card_no'))
        if r.get('_sheet') in other and not has_no:
            continue
        if r.get('open_id') and not re.search(r'\d', str(r['open_id'])):
            r['open_id'] = ''
        if r.get('bank_name') in ('审批表', '反馈单位', '名称'):
            r['bank_name'] = ''
        out.append(r)
    return out


def parse_opening(name, raw, digest=None):
    """识别开户信息表,返回记录列表(认不出返回 [])。"""
    from .flowcore import statement_parser as SP
    from . import flow_templates as FT
    FT.install()
    digest = digest or hashlib.sha1(raw).hexdigest()
    recs, hit = _load('open', digest)
    if hit:
        return recs
    stats['miss'] += 1
    from .accounts import _strip_generated
    b = raw
    try:
        b = _strip_generated(raw)
    except Exception:
        pass
    try:
        recs = _real_openings(SP.parse_opening_file(b, name), b)
    except Exception:
        recs = []
    _save('open', digest, recs)
    return recs
