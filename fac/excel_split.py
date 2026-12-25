# -*- coding: utf-8 -*-
"""Excel 按人拆分:一个表里有多个人的行时,按行匹配人员,拆成每人一个文件。"""

import os


def _header_end(rows, roster):
    """表头到第几行为止(连上面的标题行、第二行表头一起算)。前 10 行找不到栏目名时:
    第一行就写着名单里的人 → 没有表头,否则按第一行是表头。"""
    from .info_extract import _HEAD, _norm_head
    named = None
    for i, row in enumerate(rows[:10]):
        cells = [c for c in row if c is not None and str(c).strip()]
        if sum(1 for c in cells if _norm_head(c) in _HEAD) >= 1 and len(cells) >= 2:
            named = i
            # 两行表头:下一行没有数字、也没有名单里的人
            nxt = rows[i + 1] if i + 1 < len(rows) else ()
            txt = ' '.join(str(c) for c in nxt if c is not None)
            blanks = sum(1 for c in row if c is None or not str(c).strip())
            if blanks and txt and not any(ch.isdigit() for ch in txt) and not roster.match(txt) and \
                    sum(1 for c in nxt if c is not None) < len(row):
                named = i + 1
            break
    if named is None:
        return 0 if roster.match(' '.join(str(c) for c in rows[0] if c is not None)) else 1
    return named + 1


def split_workbook(path: str, roster, out_tmp_dir: str):
    """按行匹配人员并拆分。

    返回 (results, unmatched_rows, shared_rows):
      results: {Person: 新文件路径},每个新文件 = 各工作表的表头行 + 该人命中的行;
      unmatched_rows: 未匹配到任何人的数据行数(不含表头);
      shared_rows: 同时写着几个人、每人都放了一份的行数。
    解析失败抛异常,由调用方决定按普通文件处理。
    """
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)

    # sheet -> (header_row, {person: [rows]})
    sheets = {}
    unmatched = shared = 0
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        k = _header_end(rows, roster)
        header, data = rows[:k], rows[k:]
        per = {}
        for row in data:
            text = ' '.join(str(c) for c in row if c is not None)
            persons = roster.match(text)
            if not persons:
                if any(c is not None for c in row):
                    unmatched += 1
                continue
            shared += len(persons) > 1
            for p in persons:
                per.setdefault(p, []).append(row)
        if per:
            sheets[ws.title] = (header, per)
    wb.close()

    all_persons = []
    for _title, (_h, per) in sheets.items():
        for p in per:
            if p not in all_persons:
                all_persons.append(p)

    stem, _ext = os.path.splitext(os.path.basename(path))
    results = {}
    for p in all_persons:
        new_wb = openpyxl.Workbook()
        new_wb.remove(new_wb.active)
        for title, (header, per) in sheets.items():
            if p not in per:
                continue
            ws = new_wb.create_sheet(title=title[:31])
            for row in header:
                ws.append(list(row))
            for row in per[p]:
                ws.append(list(row))
        out_path = os.path.join(out_tmp_dir, f'{stem}_{p.folder}.xlsx')
        i = 1
        while os.path.exists(out_path):
            out_path = os.path.join(out_tmp_dir, f'{stem}_{p.folder}({i}).xlsx')
            i += 1
        new_wb.save(out_path)
        results[p] = out_path
    return results, unmatched, shared
