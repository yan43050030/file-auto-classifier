# -*- coding: utf-8 -*-
"""PDF 流水(带文字层的)进流水识别 —— 扫描版 PDF 分期方案的第 0 期(Issue #14)。

逐页看有没有文字层:能抽出的字符不到 CHAR_MIN 个算「图像页」(扫描页常带页眉、水印的零星几个字,不能用 0 做界线);
文字页用 pdfplumber 抽表格,拼成一张表交给现有的表头识别 / 认列 / 认列模板,后面的链路一行不改。
同一个 PDF 里文字页、图像页混着的,文字页照常识别,图像页记在识别信息里(第 1 期 OCR 只处理这些页)。
整份都是图像页的,报「扫描版 PDF」,在账户汇总「文件情况」页写明未计入。

只在本机读,不上传任何地方。
"""
from __future__ import annotations

import io
import re

CHAR_MIN = 50          # 一页能抽出的字符少于这个数:当图像页(扫描页)
_installed = False


class ScannedPDF(ValueError):
    """整份 PDF 都是图像页(扫描件),没有可读的文字层。"""


def _clean(v):
    s = '' if v is None else str(v)
    return ' '.join(s.split())            # 单元格里折行的文字合成一行


def _page_tables(page):
    """一页里的表格 → 行列表。先按框线抽;没有框线(无线表)再按文字对齐抽。"""
    rows = []
    tables = page.extract_tables() or []
    if not any(len(t) > 1 for t in tables):
        tables = page.extract_tables({'vertical_strategy': 'text', 'horizontal_strategy': 'text'}) or []
    for t in tables:
        for r in t:
            cells = [_clean(c) for c in r]
            if any(cells):
                rows.append(cells)
    return rows


_PAGE_NO = re.compile(r'第\s*\d+\s*页(\s*/?\s*共\s*\d+\s*页)?|共\s*\d+\s*页|page\s*\d+(\s*of\s*\d+)?', re.I)
_KV_SPLIT = re.compile(r'\s+(?=[\u4e00-\u9fa5A-Za-z()（）/]{1,10}[:：])')


def _lines_above_table(page):
    """第一页表格上方的文字(标题、户名、账号……)。一行里写了几项的(「户名:张三 账号:6222…」)拆成几格,
    交给现有的「表头上方的账号、户名」识别。"""
    try:
        found = page.find_tables() or page.find_tables({'vertical_strategy': 'text',
                                                        'horizontal_strategy': 'text'})
        if not found:
            return []
        top = min(t.bbox[1] for t in found)
        if top <= 1:
            return []
        text = page.within_bbox((0, 0, page.width, top)).extract_text() or ''
    except Exception:
        return []
    out = []
    for line in text.splitlines():
        line = _PAGE_NO.sub(' ', line)
        cells = [_clean(x) for x in _KV_SPLIT.split(line) if _clean(x)]
        if cells:
            out.append(cells)
    return out


def read_pdf(file_bytes: bytes):
    """→ ([(工作表名, DataFrame)], meta)。整份没有文字层时抛 ScannedPDF。"""
    import pandas as pd
    import pdfplumber

    text_pages, image_pages, rows = [], [], []
    header = None
    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        n = len(pdf.pages)
        for i, page in enumerate(pdf.pages, start=1):
            if len(page.chars) < CHAR_MIN:
                image_pages.append(i)
                continue
            text_pages.append(i)
            if len(text_pages) == 1:
                rows.extend(_lines_above_table(page))     # 表格上方的户名、账号这类说明行
            got = _page_tables(page)
            for cells in got:
                # 每页重复的表头只留第一次(跨页靠重复表头拼起来)
                if header is not None and cells == header:
                    continue
                rows.append(cells)
            if header is None:
                header = next((c for c in got if sum(1 for x in c if x) >= 3), None)
    meta = {'format': 'PDF(文字层)', 'pdf_pages': n, 'pdf_text_pages': text_pages,
            'pdf_image_pages': image_pages}
    if not text_pages:
        raise ScannedPDF(f'扫描版 PDF(共 {n} 页都是图片,没有文字层),现在还读不了,要等 OCR 识别;'
                         '可以先找银行要电子版(Excel)流水')
    if not rows:
        raise ValueError(f'PDF 里没找到表格(文字页 {len(text_pages)} 页)')
    width = max(len(r) for r in rows)
    df = pd.DataFrame([r + [''] * (width - len(r)) for r in rows])
    return [('PDF', df)], meta


def install():
    """让 flowcore 的 read_sheets 认 PDF(按文件头 %PDF 判断,不看扩展名)。重复调用无妨。"""
    global _installed
    if _installed:
        return
    from .flowcore import statement_parser as SP
    orig = SP._read_sheets_uncached

    def _read_sheets_uncached(file_bytes, filename=''):
        if file_bytes[:1024].lstrip().startswith(b'%PDF'):
            sheets, meta = read_pdf(file_bytes)
            out = []
            for name, df in sheets:
                df = df.fillna('').astype(str)
                df = df.loc[(df != '').any(axis=1), (df != '').any(axis=0)]
                df.columns = range(df.shape[1])
                out.append((name, df))
            return out, meta
        return orig(file_bytes, filename)

    _read_sheets_uncached.__wrapped__ = orig
    SP._read_sheets_uncached = _read_sheets_uncached
    _installed = True
