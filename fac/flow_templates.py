# -*- coding: utf-8 -*-
"""流水「认列模板」:某家银行 / 平台的格式自动认错了列,纠正一次存成模板,以后同样表头的文件都照它认。

- 按表头签名(表头各列名合起来的指纹)存;表头一样的文件都套用,不管文件名、哪个人;
- 存在本机配置目录 flow_templates.json,不进归档库;
- 识别程序(flowcore,和 Case Intel 同一套)本来就支持模板参数,这里只是把本机存的模板交给它:
  装上后 statement_parser.parse_statement 没传模板时自动用本机模板(账户汇总、整理页、对手透视、透视表、
  人员往来、流水查看都走它)。
- 识别缓存(parse_cache)读出旧结果时,会核对当时用的模板和现在的是否一致,不一致就重新识别。
"""

import contextlib
import threading
import hashlib
import json
import os
import time

_lock = threading.Lock()
_cache = {'mtime': None, 'path': None, 'data': {}}
_installed = False


def store_path():
    d = os.environ.get('FAC_TEMPLATE_FILE')
    if d:
        return d
    from . import config as conf
    return os.path.join(conf.CONF_DIR, 'flow_templates.json')


def _tid(tpl):
    """模板的内容指纹(列映射 + 金额方向),缓存靠它判断模板改过没有。"""
    body = json.dumps({'mapping': tpl.get('mapping') or {}, 'sign': tpl.get('sign') or 'auto'},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(body.encode('utf-8')).hexdigest()[:12]


def load():
    """{签名: 模板};模板里有 id(内容指纹)、name、mapping、sign、headers、saved。读不了当没有。"""
    p = store_path()
    try:
        mt = os.path.getmtime(p)
    except OSError:
        with _lock:
            _cache.update(mtime=None, path=p, data={})
        return {}
    with _lock:
        if _cache['path'] == p and _cache['mtime'] == mt:
            return _cache['data']
    try:
        with open(p, encoding='utf-8') as fp:
            data = json.load(fp)
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    for sig, t in data.items():
        t['id'] = _tid(t)
    with _lock:
        _cache.update(mtime=mt, path=p, data=data)
    return data


def _write(data):
    p = store_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fp:
        json.dump({k: {kk: vv for kk, vv in v.items() if kk != 'id'} for k, v in data.items()},
                  fp, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    with _lock:
        _cache['mtime'] = None


def save(sig, mapping, sign='auto', name='', headers=None):
    """存(或覆盖)一个模板。mapping:{原始列名: 标准字段 或 ""(忽略)}。"""
    data = dict(load())
    data[sig] = {'name': name or '', 'mapping': {h: f for h, f in mapping.items()},
                 'sign': sign or 'auto', 'headers': list(headers or []),
                 'saved': time.strftime('%Y-%m-%d %H:%M')}
    _write(data)
    return _tid(data[sig])


def delete(sig):
    data = dict(load())
    if data.pop(sig, None) is not None:
        _write(data)
        return True
    return False


def current_id(sig):
    t = load().get(sig or '')
    return t['id'] if t else None


_have = threading.local()


@contextlib.contextmanager
def known_result(b, res):
    """这份文件刚识别过:这段时间里再要识别同样的内容,直接用现成的结果(大流水识别一遍要十几秒)。"""
    _have.v = (b, res) if res is not None else None
    try:
        yield
    finally:
        _have.v = None


def install():
    """让 flowcore 的 parse_statement 没传模板时用本机模板。重复调用无妨。"""
    global _installed
    if _installed:
        return
    from . import pdf_flow
    pdf_flow.install()                    # 带文字层的 PDF 流水也能识别
    from .flowcore import statement_parser as SP
    orig = SP.parse_statement

    def parse_statement(file_bytes, filename='', options=None, templates=None):
        got = getattr(_have, 'v', None)
        if got is not None and got[0] is file_bytes and templates is None:
            res = got[1]
            if not options or (set(options) == {'sheet'} and options['sheet'] == res.meta.get('sheet')
                               and not any(isinstance(r.get('row_no'), str) for r in res.records)):
                return res
        if templates is None:
            try:
                templates = load() or None
            except Exception:
                templates = None
        return orig(file_bytes, filename, options, templates)

    parse_statement.__wrapped__ = orig
    parse_statement.__doc__ = orig.__doc__
    SP.parse_statement = parse_statement
    _installed = True


def parse_raw(file_bytes, filename, options=None):
    """纠正认列对话框用:按给定选项识别(不用缓存),返回 ParseResult;mapping 给了就以它为准。"""
    install()
    from .flowcore import statement_parser as SP
    return SP.parse_statement(file_bytes, filename, options or {})
