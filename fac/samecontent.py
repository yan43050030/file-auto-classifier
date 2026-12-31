# -*- coding: utf-8 -*-
"""「内容相同」的判断:不看文件名、不看格式和标记,只看内容。

  - Excel(xlsx / xlsm / xls / et)、csv:全部工作表的单元格值(本工具加的整理页、透视页不算;
    涂色、批注、列宽、字体都不看);
  - Word(docx)、PDF(有文字层的)、txt / 网页:正文文字(空白统一);
  - 其他文件,或读不出内容的(扫描件、图片、加密文件):按整个文件的字节。
content_key() 返回一个短摘要:两份文件摘要相同就是内容相同。
"""
import hashlib
import io
import os
import re
import zipfile

from .marks import split
from .util import long_path

_MAX = 8 * 1024 * 1024        # 再大的(几万笔的流水)只按字节比:读内容太慢;流水的副本另按交易比(dupfiles)
_EXCEL = ('.xlsx', '.xlsm')
_XLS = ('.xls', '.et')
_TEXT = ('.txt', '.csv', '.htm', '.html', '.xml', '.json', '.md')
SUPPORTED = _EXCEL + _XLS + _TEXT + ('.docx', '.pdf')


_COPY_MARK = re.compile(r'副本|copy|[(（]\d+[)）]|已核|核查|核实|标注|标记|备份|另存', re.I)


def _bank_of(name, unit, who):
    """文件名(其次来源单位)里写的银行;都没写返回 ''。"""
    from .flowcore.bankname import canonical_bank
    for t in (split(name or '')[0], unit or ''):
        for w in who:
            t = t.replace(w, ' ')
        t = re.sub(r'[\d_\-—()（）【】\[\].,，、]+', ' ', t)
        for piece in t.split():                   # 逐段看,免得把前面的字也算进银行名
            b = canonical_bank(piece)
            if b:
                return b
    return ''


def _same_bank(a, b):
    return a == b or a.endswith(b) or b.endswith(a)


def no_data(path, who=()):
    """像不像「没数据」的反馈(只有表头、写着查无记录……)。拿不准的算有数据。"""
    from .emptyfile import empty_reason
    r = empty_reason(path, max_bytes=200 * 1024, keywords=who)
    return bool(r) and not r.startswith(('小于', '正文几乎没有'))


def same_source(a, b, empty, who=()):
    """两份内容相同的文件是不是同一家反馈的(是才算重复)。a、b:(文件名, 来源单位)。

    文件名或来源单位写着不同的银行 → 不是;没数据的反馈各家都长一个样,还要文件名相同、来源也对得上才算。"""
    from .library import unit_key
    who = [w for w in who if w and len(w) >= 2]
    ba, bb = _bank_of(*a, who), _bank_of(*b, who)
    if ba and bb and not _same_bank(ba, bb):
        return False
    if not empty:
        return True

    def norm(n):
        return re.sub(r'[\s_\-—()（）【】.]+', '', _COPY_MARK.sub('', split(n or '')[0]))
    return norm(a[0]) == norm(b[0]) and (bool(ba and bb) or unit_key(a[1]) == unit_key(b[1]))


def _h(parts):
    h = hashlib.sha1()
    for p in parts:
        h.update(p.encode('utf-8', 'ignore'))
        h.update(b'\x1f')
    return h.hexdigest()[:16]


def _cell(v):
    if v is None:
        return ''
    if isinstance(v, float):
        if v == int(v):
            return str(int(v))
        return repr(v)
    if hasattr(v, 'isoformat'):
        s = v.isoformat()
        return s[:-9] if s.endswith('T00:00:00') else s
    return re.sub(r'\s+', ' ', str(v)).strip()


def _rows_key(sheets):
    parts = []
    for name, rows in sheets:
        body = []
        for r in rows:
            vals = [_cell(v) for v in r]
            while vals and vals[-1] == '':
                vals.pop()
            if vals:
                body.append('\x1e'.join(vals))
        if body:
            parts.append('\x1d'.join(body))
    return parts


def _excel_parts(raw):
    import openpyxl
    from .accounts import GEN_SHEETS
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        return _rows_key((ws.title, ws.iter_rows(values_only=True)) for ws in wb.worksheets
                         if ws.title not in GEN_SHEETS)      # 本工具加的整理页、透视页不算
    finally:
        wb.close()


def _xls_parts(raw):
    import pandas as pd
    books = pd.read_excel(io.BytesIO(raw), sheet_name=None, header=None, dtype=object)
    return _rows_key((n, df.itertuples(index=False, name=None)) for n, df in books.items())


def _decode(raw):
    for enc in ('utf-8-sig', 'gb18030'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'ignore')


def _norm_text(t):
    t = re.sub(r'<[^>]+>', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def _csv_parts(raw):
    lines = [re.sub(r'\s*,\s*', ',', ln).strip().rstrip(',') for ln in _decode(raw).splitlines()]
    return ['\x1d'.join(ln for ln in lines if ln.strip(', '))]


def _docx_parts(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        xml = z.read('word/document.xml').decode('utf-8', 'ignore')
    xml = re.sub(r'</w:p>', '\n', xml)
    return [_norm_text(xml)]


def _pdf_parts(raw):
    import pdfplumber
    out = []
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        for page in pdf.pages[:200]:
            out.append(_norm_text(page.extract_text() or ''))
    return [x for x in out if x]


def content_key(path):
    """内容摘要;读不了返回 None。读得出内容的以 'c:' 开头,其余按字节以 'b:' 开头。"""
    try:
        size = os.path.getsize(long_path(path))
        with open(long_path(path), 'rb') as fp:
            raw = fp.read() if size <= _MAX else None
        if raw is None:
            import hashlib as _hl
            h = _hl.sha1()
            with open(long_path(path), 'rb') as fp:
                for chunk in iter(lambda: fp.read(1 << 20), b''):
                    h.update(chunk)
            return 'b:' + h.hexdigest()[:16]
    except OSError:
        return None
    ext = os.path.splitext(path)[1].lower()
    parts = None
    try:
        if ext in _EXCEL and raw[:4] == b'PK\x03\x04':
            parts = _excel_parts(raw)
        elif ext in _XLS:
            parts = _xls_parts(raw)
        elif ext == '.csv':
            parts = _csv_parts(raw)
        elif ext in _TEXT:
            parts = [_norm_text(_decode(raw))]
        elif ext == '.docx':
            parts = _docx_parts(raw)
        elif ext == '.pdf':
            parts = _pdf_parts(raw)
    except Exception:
        parts = None
    if parts and sum(len(p) for p in parts) >= 20:       # 读出的内容太少(扫描件、空表)不能拿来比
        return 'c:' + _h(parts)
    return 'b:' + hashlib.sha1(raw).hexdigest()[:16]
