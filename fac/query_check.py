# -*- coding: utf-8 -*-
"""查询情况汇总表 ↔ 收到的材料:写「没有结果」的证实疑似空值确实是空的;写「有结果」文件却是空的要突出提醒;没反馈的单独列。

结果写进《反馈核对表》的三页:查询情况核对、等反馈、疑似空值核对。只按同一个人、协查单位、查询项对应,对不上的写明没对上,不猜。
结论用语和 Case Intel 的「查询情况核对」一致。
"""

import os
import re

from . import keep, marks
from .library import UNCLS_DIR
from .util import long_path

OK, LOST, VOID, NONE, ODD, BACK, WAIT, BLANK = (
    '已收到内容', '有结果,没看到内容', '有结果,文件却是空的', '没有结果', '写没有结果,却有内容', '已反馈,没写有没有结果', '等反馈', '没写状态')
FILED = '有结果,收到文件但软件没读出内容'
PLAIN = '有结果,没有核对'
PROBLEMS = (VOID, LOST, ODD)
ORDER = (*PROBLEMS, FILED, BACK, WAIT, BLANK, PLAIN, OK, NONE)
SHEETS = ('查询情况核对', '等反馈', '疑似空值核对')
SURE, CLASH, MIXED, UNSAID, ABSENT = '确实没有结果', '汇总表写有结果,请核对', '几项查询结果不一样,请核对', '汇总表没写有没有结果', '汇总表里没找到对应的查询'
_RANK = {'有结果': 4, '无结果': 4, '已反馈': 3, '等反馈': 2, '没写': 1}
_WALLET = {'wechat': ('财付通', '微信'), 'alipay': ('支付宝',)}
_DETAIL = re.compile(r'交易|流水|明细')
_SKIP = {'流水原件', '流水整理版', '重复副本'}


class _File:
    __slots__ = ('rel', 'name', 'unit', 'empty', 'bank', 'guide', 'read')

    def __init__(self, rel, name, unit, empty):
        from .flowcore import materials as M
        self.rel, self.name, self.unit, self.empty, self.read = rel, name, unit, empty, False
        self.bank = _bank(name) or _bank(unit)
        self.guide = M.query_item('', os.path.splitext(name)[0])[0]


def _bank(s):
    from .flowcore.bankname import canonical_bank
    return canonical_bank(s) or ''


def _files(root, folder, known, texts, read):
    """这个人名下的文件(原件和副本不重复算,生成的表不算)。"""
    from .accounts import is_generated
    from .emptyfile import BUCKET_EMPTY, empty_reason
    from .layout import dir_of, walk
    from .assets import id_of, name_of
    out = []
    for r, dirs, files in walk(dir_of(root, folder)):
        dirs[:] = [d for d in dirs if d not in _SKIP and not d.startswith('.')]
        for f in sorted(files):
            if f.startswith(('~$', '.')) or is_generated(f):
                continue
            p = os.path.join(r, f)
            rel = os.path.relpath(p, long_path(root)).replace('\\', '/')
            if rel in texts:                                      # 查询清单自己
                continue
            name, unit, _sha = known.get(os.path.normcase(os.path.normpath(rel)), (f, '', ''))
            empty = os.path.basename(r) == BUCKET_EMPTY or (
                rel not in read and bool(empty_reason(p, keywords=[name_of(folder), id_of(folder)])))
            x = _File(rel, name, unit, empty)
            x.read = rel in read
            out.append(x)
    return out


def _accounts(root, folder):
    """{银行: 有没有流水}:先看账户汇总表,没有就读流水。"""
    from .layout import dir_of, flow_dir
    from .own_account import summary_accounts
    d = dir_of(root, folder)
    got = {}
    rows = [(a.get('银行') or '', a.get('笔数') or 0) for a in summary_accounts(flow_dir(d))]
    if not rows:
        from .flow_view import load_person
        try:
            rows = [(a.get('bank') or '', a.get('count') or 0) for a in load_person(d)['accounts']]
        except Exception:  # noqa: BLE001 —— 流水读不了:当作没看到,结论里会写「没读出内容」
            rows = []
    for b, n in rows:
        b = _bank(b) or b
        try:
            got[b] = got.get(b, False) or float(n) > 0
        except ValueError:
            got[b] = got.get(b, False)
    return got


def _same_unit(q, f, alone):
    """这份文件是不是这一项查询的反馈。alone:这个人在这个单位只查了一项。"""
    u = q['unit']
    if q['guide'] in ('bank', *_WALLET):
        if q['guide'] in _WALLET:
            return any(w in f.name or w in f.unit for w in _WALLET[q['guide']])
        return bool(f.bank) and f.bank == (_bank(u) or u)
    if q['guide'] and f.guide:
        return q['guide'] == f.guide
    near = len(f.unit) >= 3 and f.unit != '其他来源' and (f.unit in u or u in f.unit) or (len(u) >= 3 and u in f.name)
    return near and alone


def _narrow(q, files):
    """同一家单位有几份的:文件名写着查询号码的、同是流水或同是账户信息的优先。"""
    num = re.sub(r'\W', '', q['number'] or '')
    if num and num != q['id_no']:
        hit = [f for f in files if num in re.sub(r'\W', '', f.name)]
        if hit:
            return hit
    if q['guide'] == 'bank':
        want = bool(_DETAIL.search(q['item']))
        hit = [f for f in files if bool(_DETAIL.search(f.name)) == want]
        return hit or files
    return files


def rows_of(root, items, facts=None):
    """→ (查询 [{…, folder, check, note, files}], 疑似空值 [{folder, file, unit, check, note}])。没有查询清单时都是空的。"""
    from . import assets
    from .flowcore import materials as M
    mine = [it for it in items if any(r.type == 'query_list' for r in it.records)]
    if not mine:
        return [], []
    qs = (facts or assets.facts_of(mine))['queries']
    folders = {}
    from .info_extract import _person_folders
    for d in _person_folders(root):
        folders[os.path.basename(d)] = d
    by_id = {assets.id_of(f): f for f in folders if assets.id_of(f)}
    by_name = {}
    for f in folders:
        by_name.setdefault(assets.name_of(f), []).append(f)
    last = {}
    for q in qs:
        same = by_name.get(q['name'], [])
        folder = by_id.get(q['id_no']) or (q['person'] if q['person'] in folders and not q['id_no'] else '') or \
            (same[0] if len(same) == 1 and (not q['id_no'] or not assets.id_of(same[0])) else '')
        if not folder and q['person'] in folders and q['name'] in ('', assets.name_of(q['person'])):
            folder = q['person']
        k = (folder or q['name'] or q['id_no'], q['doc'], q['number'], q['unit'], q['item'], q['start'], q['end'])
        rank = (_RANK.get(q['state'], 0), q['replied'], q['row'])
        if k not in last or rank > last[k]['_rank']:
            last[k] = dict(q, folder=folder, _rank=rank)
    known = assets.ledger_files(root)
    texts = {it.rel for it in mine}
    read = {it.rel for it in items if it.records}
    have, taxes = {}, {}
    for it in items:
        for r in it.records:
            if r.type != 'query_list':
                have.setdefault(it.person, set()).add(r.type)
                if r.type == 'tax':
                    taxes.setdefault(it.person, set()).add(r.get('税种名称') or '')
    out, voids = [], []
    by_folder = {}
    for q in last.values():
        by_folder.setdefault(q['folder'], []).append(q)
    for folder, lst in by_folder.items():
        files = _files(root, folder, known, texts, read) if folder else []
        flows = _accounts(root, folder) if folder and any(q['guide'] in ('bank', *_WALLET) for q in lst) else {}
        units = {}
        for q in lst:
            units.setdefault(q['unit'], set()).add(q['item'])
        links = {}
        for q in lst:
            near = [f for f in files if _same_unit(q, f, len(units[q['unit']]) == 1)]
            empty = _narrow(q, [f for f in near if f.empty])
            full = [f for f in near if not f.empty]
            for f in empty:
                links.setdefault(f.rel, []).append(q)
            got = _seen(q, flows, have.get(folder, set()), taxes.get(folder, set()), M)
            q['check'], q['note'], q['files'] = _judge(q, got, empty, full)
            out.append(q)
        for f in files:
            if f.empty:
                voids.append(_void(folder, f, links.get(f.rel, [])))
    out.sort(key=lambda x: (ORDER.index(x['check']), x['folder'] or x['name'], x['unit'], x['item']))
    rank = [CLASH, MIXED, ABSENT, UNSAID, SURE]
    voids.sort(key=lambda x: (rank.index(x['check']), x['folder'], x['file']))
    return out, voids


def _seen(q, flows, types, taxes, M):
    if q['guide'] in _WALLET:
        return any(ok for b, ok in flows.items() if any(w in b for w in _WALLET[q['guide']]))
    if q['guide'] == 'bank':
        if '人民银行' in q['unit']:
            return bool(flows)
        detail = bool(_DETAIL.search(q['item']))
        return any(ok or not detail for b, ok in flows.items() if b == (_bank(q['unit']) or q['unit']))
    if q['guide'] == 'tax' and q['item'].endswith('税'):
        return any(q['item'] in t or (t and t in q['item']) for t in taxes)
    return any(t in types for t in M.query_item(q['unit'], q['item'])[1])


def _judge(q, got, empty, full):
    """→ (结论, 说明, 对应的文件)"""
    s, names = q['state'], lambda fs: '、'.join(f.rel for f in fs[:3]) + (f' 等 {len(fs)} 份' if len(fs) > 3 else '')
    if not q['folder']:
        why = '没对应到人员文件夹,没有和材料对照'
        return ({'有结果': PLAIN, '无结果': NONE, '已反馈': BACK, '等反馈': WAIT}.get(s, BLANK), why, '')
    if s == '有结果':
        if got:
            return OK, '另有空文件,见「疑似空值核对」' if empty else '', names(full)
        if empty and not full:
            return VOID, '可能漏了附件、文件损坏或下载不全,建议重新下载或问反馈单位', names(empty)
        if full:
            return FILED, '请打开文件看一眼', names(full)
        if not q['guide']:
            return PLAIN, '看不出对应哪类资料,没找到这个单位的文件,请自己核对', ''
        return LOST, '归档库里没有对应的内容,可能漏了文件', ''
    if s == '无结果':
        if got:
            return ODD, '可能是别的渠道来的,或汇总表写错了,请核对', names(full)
        return NONE, '收到的文件确实是空的' if empty and not full else '收到的文件软件没读出内容,可以打开看一眼' if full else '', names(empty + full)
    if s == '已反馈':
        return (OK, '', names(full)) if got else (BACK, '收到的文件是空的' if empty and not full else '', names(empty + full))
    if s == '等反馈':
        return WAIT, '已经收到内容了,汇总表可能是旧的' if got else '', names(full + empty)
    return BLANK, '已经收到内容' if got else '', names(full + empty)


def _void(folder, f, qs):
    said = {q['state'] for q in qs}
    text = ';'.join(dict.fromkeys(f'{q["unit"]} {q["item"]}:{q["result"] or q["status"] or "没写"}' for q in qs))
    if not qs:
        check = ABSENT
    elif said == {'无结果'}:
        check = SURE
    elif '有结果' in said and '无结果' in said:
        check = MIXED
    elif '有结果' in said:
        check = CLASH
    else:
        check = UNSAID
    return {'folder': folder, 'file': f.rel, 'unit': f.bank or f.unit, 'check': check, 'note': text}


def summary(qs, voids):
    n = {}
    for q in qs:
        n[q['check']] = n.get(q['check'], 0) + 1
    v = {}
    for x in voids:
        v[x['check']] = v.get(x['check'], 0) + 1
    return n, v


# ---------- 写进《反馈核对表》 ----------

HEAD = ['人员 / 企业', '核对结论', '协查单位', '查询项', '查询号码', '查询状态', '是否有结果', '申请时间', '反馈时间', '交易开始', '交易结束', '审批单',
        '说明', '对应的文件', '汇总表', '行号']
WIDE = [24, 30, 24, 26, 22, 12, 12, 20, 20, 12, 12, 18, 40, 50, 36, 7]
HEAD_V = ['人员 / 企业', '核对结论', '来源单位', '疑似空值文件', '汇总表怎么写的']
RED, AMBER, GREEN = 'FECACA', 'FEF3C7', 'DCFCE7'
_COLOR = {**{c: RED for c in PROBLEMS}, **{c: AMBER for c in (FILED, BACK, BLANK, PLAIN, MIXED, UNSAID)}, SURE: GREEN, CLASH: RED}


def _line(q):
    return [q['folder'] or '_'.join(x for x in (q['name'], q['id_no']) if x), q['check'], q['unit'], q['item'], q['number'], q['status'], q['result'],
            q['applied'], q['replied'], q['start'], q['end'], q['doc'], q['note'], q['files'], q['file'], q['row']]


def _sheet(wb, title, note, head, wide, rows):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    ws = wb.create_sheet(title)
    ws.append([note])
    ws['A1'].font = Font(bold=True)
    ws.append(head)
    side = Side(style='thin', color='CBD5E1')
    for c in ws[2]:
        c.font, c.fill = Font(bold=True), PatternFill('solid', fgColor='E2E8F0')
    for r in rows:
        ws.append(r)
        for c in ws[ws.max_row]:
            if isinstance(c.value, str):                # 表里的字原样当文字,不当公式
                c.data_type, c.number_format = 's', '@'
        color = _COLOR.get(r[1])
        if color:
            ws.cell(row=ws.max_row, column=2).fill = PatternFill('solid', fgColor=color)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.border = Border(left=side, right=side, top=side, bottom=side)
            c.alignment = Alignment(vertical='top', wrap_text=c.column > 11 or c.column == 2)
    for i, w in enumerate(wide):
        ws.column_dimensions[ws.cell(row=2, column=i + 1).column_letter].width = w
    ws.freeze_panes = 'C3'
    if rows:
        ws.auto_filter.ref = f'A2:{ws.cell(row=2, column=len(head)).column_letter}{ws.max_row}'
    return ws


def update(root, items=None, facts=None, log=print, cancel=None):
    """在《反馈核对表》里写上(或更新)核对的几页。没有查询清单:以前写的几页去掉。返回 {'queries', 'problems', 'wait', 'none', 'empty_sure'} 或 None。"""
    from openpyxl import Workbook, load_workbook
    from . import assets
    from .report import MATRIX
    if items is None:
        items = assets.collect(root, cancel=cancel)
        if cancel is not None and cancel.is_set():
            return None
    qs, voids = rows_of(root, items, facts)
    path = marks.find(root, MATRIX)
    there = os.path.isfile(long_path(path))
    if not qs and not there:
        return None
    try:
        wb = load_workbook(long_path(path)) if there else Workbook()
    except Exception as e:  # noqa: BLE001
        log(f'  [提示] 反馈核对表打不开,没有写查询情况核对:{e}')
        return None
    if not there:
        wb.remove(wb.active)
    old = [s for s in SHEETS if s in wb.sheetnames]
    if not qs and not old:
        return None
    for s in old:
        wb.remove(wb[s])
    n, v = summary(qs, voids)
    if qs:
        done = [q for q in qs if q['check'] != WAIT]
        wait = [q for q in qs if q['check'] == WAIT]
        bad = sum(n.get(c, 0) for c in PROBLEMS)
        made = [_sheet(wb, SHEETS[0], f'查了 {len(qs)} 项:要核对 {bad} 项,{NONE} {n.get(NONE, 0)} 项,{OK} {n.get(OK, 0)} 项,{WAIT} {len(wait)} 项(在「{SHEETS[1]}」页)。'
                       '红色的先看。', HEAD, WIDE, [_line(q) for q in done])]
        if wait:
            made.append(_sheet(wb, SHEETS[1], f'还没反馈的 {len(wait)} 项。', HEAD, WIDE, [_line(q) for q in wait]))
        if voids:
            made.append(_sheet(wb, SHEETS[2], f'看起来是空的文件 {len(voids)} 份:汇总表证实没有结果的 {v.get(SURE, 0)} 份,汇总表写有结果、要核对的 {v.get(CLASH, 0)} 份。',
                               HEAD_V, [24, 30, 24, 60, 60], [[x['folder'], x['check'], x['unit'], x['file'], x['note']] for x in voids]))
        for k, ws in enumerate(made):                       # 放最前面
            wb.move_sheet(ws, offset=k - wb.sheetnames.index(ws.title))
        wb.active = 0
        for ws in wb.worksheets:
            ws.sheet_view.tabSelected = ws is wb.worksheets[0]
    if not wb.sheetnames:
        return None
    try:
        wb.save(long_path(path))
    except PermissionError:
        log(f'  [提示] 《{os.path.basename(path)}》正开着,查询情况核对没有写进去;关掉后再点一次「整理已有文件夹」')
        return None
    if not qs:
        return None
    res = {'queries': len(qs), 'problems': sum(n.get(c, 0) for c in PROBLEMS), 'wait': n.get(WAIT, 0), 'none': n.get(NONE, 0),
           'empty_sure': v.get(SURE, 0), 'empty_clash': v.get(CLASH, 0)}
    log(f'查询情况核对:查了 {res["queries"]} 项,没有结果 {res["none"]} 项,等反馈 {res["wait"]} 项,要核对 {res["problems"]} 项;'
        f'疑似空值证实没有结果 {res["empty_sure"]} 份' + (f',汇总表却写有结果 {res["empty_clash"]} 份,请先看' if res['empty_clash'] else '')
        + '。详见《反馈核对表》')
    return res
