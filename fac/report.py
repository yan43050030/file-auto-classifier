# -*- coding: utf-8 -*-
"""反馈核对表:人员 × 来源单位 矩阵,空格即"该单位未反馈",可直接当催办清单。"""

import csv
import os
import datetime

from . import keep
from .util import unique_path


MATRIX = '反馈核对表_软件生成.xlsx'


def _fixed_path(out_dir, name):
    """核对表是累计的,每次覆盖同一个文件;文件正被 Excel 打开(锁定)时另存一份。"""
    p = os.path.join(out_dir, name)
    if os.path.exists(p):
        try:
            with open(p, 'a'):
                pass
        except OSError:
            return unique_path(out_dir, name)
    return p


def write_name_map(out_dir, records, log=None):
    """《文件名对照表》:原文件名 ↔ 现在存放的位置与名称(按历次导入累计)。"""
    rows = [[r['time'].replace('T', ' '), r['unit'], r['name'],
             os.path.basename(r['path']), os.path.dirname(r['path']),
             '已删除/找不到' if r.get('gone') else '']
            for r in records]
    if not rows:
        return None
    header = ['导入时间', '来源单位(压缩包)', '原文件名', '现文件名', '所在文件夹', '状态']
    try:
        import openpyxl
        from openpyxl.styles import Font
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = '文件名对照表'
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append(r)
        for col, w in zip('ABCDEF', (18, 24, 60, 40, 40, 14)):
            ws.column_dimensions[col].width = w
        ws.freeze_panes = 'A2'
        p = _fixed_path(keep.folder(out_dir), os.path.basename(keep.dest(out_dir, '文件名对照表.xlsx')))
        wb.save(p)
    except ImportError:
        p = _fixed_path(keep.folder(out_dir), '文件名对照表.csv')
        with open(p, 'w', newline='', encoding='utf-8-sig') as fp:
            w = csv.writer(fp)
            w.writerow(header)
            w.writerows(rows)
    if log:
        log(f'已更新文件名对照表: {os.path.basename(p)}(可按原文件名查到现在的位置)')
    return p


def write_matrix_report(out_dir: str, matrix: dict, log, empty=None, doubts=None, run_stats=None):
    """matrix: {(folder, unit): count}。生成 CSV(Excel 可直接打开);
    装了 openpyxl 时同时生成 xlsx。返回生成的文件路径列表。

    empty: {(folder, unit): 疑似空值个数}。格子里全是疑似空值时写「疑似空」
    (= 单位已反馈但无信息,区别于空白 = 未反馈);部分是时写「3(空2)」。"""
    empty = empty or {}

    def cell(f, u):
        n = matrix.get((f, u), 0)
        e = empty.get((f, u), 0)
        if not n:
            return ''
        if e and e >= n:
            return '疑似空'
        if e:
            return f'{n}(空{e})'
        return n
    if not matrix:
        return []
    units = sorted({u for (_f, u) in matrix})
    folders = []
    for (f, _u) in matrix:
        if f not in folders:
            folders.append(f)
    # 未分类放最后
    folders.sort(key=lambda f: (f == '未分类', f))

    header = ['人员/文件夹'] + units + ['合计']
    rows = []
    for f in folders:
        counts = [matrix.get((f, u), 0) for u in units]
        rows.append([f] + [cell(f, u) for u in units] + [sum(counts)])
    total_row = ['合计'] + \
        [sum(matrix.get((f, u), 0) for f in folders) for u in units] + \
        [sum(matrix.values())]

    written = []
    csv_path = _fixed_path(keep.folder(out_dir), os.path.basename(keep.dest(out_dir, '反馈核对表.csv')))
    with open(csv_path, 'w', newline='', encoding='utf-8-sig') as fp:
        w = csv.writer(fp)
        w.writerow(header)
        w.writerows(rows)
        w.writerow(total_row)
    written.append(csv_path)

    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = '反馈核对表'
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True)
        miss_fill = PatternFill('solid', fgColor='FFF2CC')   # 空格标黄提醒
        empty_fill = PatternFill('solid', fgColor='E2E8F0')  # 疑似空值标灰
        for r in rows:
            ws.append(r)
            row_idx = ws.max_row
            for col in range(2, 2 + len(units)):
                v = ws.cell(row=row_idx, column=col).value
                if v in ('', None):
                    ws.cell(row=row_idx, column=col).fill = miss_fill
                elif v == '疑似空':
                    ws.cell(row=row_idx, column=col).fill = empty_fill
        ws.append(total_row)
        for c in ws[ws.max_row]:
            c.font = Font(bold=True)
        ws.column_dimensions['A'].width = 22
        if empty:
            ws.append([])
            ws.append(['说明:空白(黄)= 该单位未反馈此人;「疑似空」(灰)= 已反馈但文件很小、'
                       '看起来无信息(文件在此人目录的「疑似空值」里);'
                       '「3(空2)」= 共 3 个文件,其中 2 个疑似空值。'])
        if run_stats is not None:
            _doubt_sheet(wb, doubts or [], run_stats)
        xlsx_path = _fixed_path(out_dir, MATRIX)
        wb.save(xlsx_path)
        written.append(xlsx_path)
    except ImportError:
        pass
    except Exception as e:
        log(f'  [提示] 生成 xlsx 核对表失败(已生成 CSV): {e}')
    return written


def _doubt_sheet(wb, doubts, st):
    """「本次需要核对」页:不是靠名单或证号直接认出来的文件,方便事后抽查。"""
    from openpyxl.styles import Font, PatternFill, Alignment
    ws = wb.create_sheet('本次需要核对')
    ws.append([f'本次归档 {st.get("files", 0)} 个文件:需要核对 {st.get("doubts", 0)} 个,'
               f'预览中手改 {st.get("manual", 0)} 个,未分类 {st.get("unclassified", 0)} 个。'])
    ws['A1'].font = Font(bold=True)
    ws.append(['「需要核对」= 不是靠名单或文件名里的证号直接认出来的(按文件夹名推测、内容里找到、'
               '智能识别、只凭姓名并入归档库、同时出现几个人只放了第一个)。'
               '已经按自动结果归档,请抽查;放错的直接在归档库里挪,再点「同步归档记录」。'])
    ws.append([])
    head = ['文件名', '来源单位', '归入文件夹', '资料类型', '存为', '命中方式', '为什么要核对']
    ws.append(head)
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
        c.fill = PatternFill('solid', fgColor='FDE68A')
    if not doubts:
        ws.append(['本次没有需要核对的文件。'])
    for d in doubts:
        ws.append([d.get('fname', ''), d.get('unit', ''), d.get('target', ''),
                   d.get('category', ''), d.get('new_name', ''), d.get('via', ''),
                   d.get('reason', '')])
    for col, w in zip('ABCDEFG', (40, 22, 26, 10, 40, 18, 50)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=5):
        row[6].alignment = Alignment(wrap_text=True, vertical='top')
    ws.freeze_panes = 'A5'
    if doubts:
        wb.move_sheet(ws, offset=-(len(wb.sheetnames) - 1) + 1)


# ==================== 「文件整理」模式的整理报告 ====================

def write_organize_report(out_dir: str, plan, hs: dict, log):
    """整理报告:总览 + 各文件夹占用 + 类型分布 + 年份分布 + 大文件 Top20。
    返回生成的文件路径列表。"""
    from .health import human_size
    from .filetypes import categorize

    folder_stat, cat_stat, year_stat = {}, {}, {}
    for it in plan:
        rel = it.targets[0] if it.targets else '未分类'
        c, b = folder_stat.get(rel, (0, 0))
        folder_stat[rel] = (c + 1, b + it.size)
        cat = categorize(it.fname)
        c, b = cat_stat.get(cat, (0, 0))
        cat_stat[cat] = (c + 1, b + it.size)
        # 用计划里记下的日期:此刻文件已被移走,再 stat 源路径必然失败
        try:
            y = str(datetime.datetime.fromtimestamp(it.date).year) \
                if getattr(it, 'date', 0) else '未知'
        except (OSError, OverflowError, ValueError):
            y = '未知'
        c, b = year_stat.get(y, (0, 0))
        year_stat[y] = (c + 1, b + it.size)

    top_large = sorted(plan, key=lambda i: -i.size)[:20]

    sections = [
        ('总览', ['项目', '数值'], [
            ['文件总数', len(plan)],
            ['占用空间', human_size(hs.get('total_bytes', 0))],
            ['重复文件组', hs.get('dup_groups', 0)],
            ['多余的重复文件', hs.get('dup_extra', 0)],
            ['删除重复可省出', human_size(hs.get('dup_bytes', 0))],
            ['垃圾/临时文件', hs.get('junk', 0)],
            ['垃圾文件占用', human_size(hs.get('junk_bytes', 0))],
            ['旧版本文件', hs.get('old_versions', 0)],
        ]),
        ('各文件夹', ['目标文件夹', '文件数', '占用'],
         [[k, v[0], human_size(v[1])]
          for k, v in sorted(folder_stat.items(), key=lambda x: -x[1][1])]),
        ('类型分布', ['类型', '文件数', '占用'],
         [[k, v[0], human_size(v[1])]
          for k, v in sorted(cat_stat.items(), key=lambda x: -x[1][1])]),
        ('年份分布', ['年份', '文件数', '占用'],
         [[k, v[0], human_size(v[1])]
          for k, v in sorted(year_stat.items(), reverse=True)]),
        ('最大的文件', ['文件名', '大小', '归入'],
         [[i.fname, human_size(i.size), i.display_target()]
          for i in top_large]),
    ]

    written = []
    csv_path = unique_path(out_dir, '整理报告.csv')
    with open(csv_path, 'w', newline='', encoding='utf-8-sig') as fp:
        w = csv.writer(fp)
        for title, header, rows in sections:
            w.writerow([f'【{title}】'])
            w.writerow(header)
            w.writerows(rows)
            w.writerow([])
    written.append(csv_path)

    try:
        import openpyxl
        from openpyxl.styles import Font
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for title, header, rows in sections:
            ws = wb.create_sheet(title=title[:31])
            ws.append(header)
            for c in ws[1]:
                c.font = Font(bold=True)
            for r in rows:
                ws.append(r)
            ws.column_dimensions['A'].width = 32
            ws.column_dimensions['B'].width = 14
            ws.column_dimensions['C'].width = 16
        xlsx_path = unique_path(out_dir, '整理报告.xlsx')
        wb.save(xlsx_path)
        written.append(xlsx_path)
    except ImportError:
        pass
    except Exception as e:
        log(f'  [提示] 生成 xlsx 整理报告失败(已生成 CSV): {e}')
    return written
