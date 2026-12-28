# -*- coding: utf-8 -*-
"""协查反馈资料:房产土地、车辆、保险、理财信托、证券、企业出资、出行、通信、税务、征信……逐行读出来。

认表用 Case Intel 同一套规则(flowcore/materials.py,按列名认,不看文件名)。得出:
  《资产信息表.xlsx》(归档库根目录):按人汇总、财产明细、抵押查封、银行账户;
  《人员信息表.xlsx》里的「关联人」「行程」两页,以及电话、住址、单位等(见 info_extract);
  案件数据包的 协查资料.csv(见 export_pkg)。
只读,不改动材料。金额按原表写的,不换算、不取整。
"""

import os
from decimal import Decimal, InvalidOperation

from .util import long_path

OUT_NAME = '资产信息表.xlsx'
SHEET_EXTS = ('.xlsx', '.xlsm', '.xls', '.csv', '.et')
_MAX = 100 * 1024 * 1024
KINDS = {'house': '房产', 'land': '土地', 'vehicle': '车辆', 'insurance': '保险', 'trust': '信托', 'wealth': '理财',
         'securities': '证券', 'equity': '企业股权', 'fund': '公积金'}


class Item:
    """一份材料:person 人员文件夹('' = 未分类 / 不是归档库),rel 归档路径,name / unit / sha1 归档记录里的原名等。"""
    __slots__ = ('person', 'path', 'rel', 'name', 'unit', 'sha1', 'records', 'unknown')

    def __init__(self, person, path, rel, name, unit, sha1, records, unknown):
        self.person, self.path, self.rel = person, path, rel
        self.name, self.unit, self.sha1 = name, unit, sha1
        self.records, self.unknown = records, unknown


def ledger_files(root):
    """归档记录:{归档路径(统一写法): (原文件名, 来源单位, sha1)}。"""
    from .library import LEDGER_NAME, Library
    if not os.path.isfile(long_path(os.path.join(root, LEDGER_NAME))):
        return {}
    try:
        return {os.path.normcase(os.path.normpath(st['path'])): (st['name'], st['unit'], st.get('sha1') or '')
                for st in Library(root).current_files().values() if not st['gone']}
    except Exception:
        return {}


def _one_sheet_flow(path):
    """只有一张原始表的流水文件:没有别的资料可读。"""
    from .flowcore import statement_parser as SP
    if not path.lower().endswith(('.xlsx', '.xlsm')):
        return True
    try:
        import openpyxl
        wb = openpyxl.load_workbook(long_path(path), read_only=True)
        try:
            return sum(1 for n in wb.sheetnames if not SP.is_generated_sheet(n)) <= 1
        finally:
            wb.close()
    except Exception:
        return True


def _files(folder):
    from .accounts import _SKIP_DIRS, COPY_DIR, FLOW_SUB, SUMMARY_PREFIX
    from .info_extract import _flow_names
    for r, dirs, files in os.walk(long_path(folder)):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and d != COPY_DIR and not d.startswith('.'))
        flows = _flow_names(r) if os.path.basename(r) == FLOW_SUB else set()
        for f in sorted(files):
            p = os.path.join(r, f)
            if f.startswith(('~$', '.', SUMMARY_PREFIX)) or not f.lower().endswith(SHEET_EXTS):
                continue
            try:
                if os.path.getsize(p) > _MAX:
                    continue
            except OSError:
                continue
            if f in flows and _one_sheet_flow(p):
                continue
            yield p


def book_of(raw, name):
    """一份表格 → 识别结果。name:原文件名(协查平台的文件名写着查的是谁)。"""
    from . import parse_cache
    from .flowcore import materials as M
    book = parse_cache.cached('mat', raw, lambda: M.read_book(raw, ''))
    fn, fid = M.name_from_file(name)
    if fn or fid:
        for r in book.records:
            r.file_name, r.file_id = fn, fid
    return book


def collect(root, log=None, progress=None, cancel=None):
    """整个归档库(或一个文件夹)的协查资料 → [Item],只列读出了内容、或有没认出的表的。"""
    from .accounts import _read, plan_folder
    from .info_extract import _person_folders
    from .library import LEDGER_NAME, UNCLS_DIR
    root = os.path.normpath(root)
    unc = os.path.join(root, UNCLS_DIR)
    lib = os.path.isfile(long_path(os.path.join(root, LEDGER_NAME))) or plan_folder(root)[0] == 'library'
    folders = (_person_folders(root) + ([unc] if os.path.isdir(long_path(unc)) else [])) if lib else [root]
    known = ledger_files(root)
    jobs = [(d, p) for d in folders for p in _files(d)]
    out = []
    for k, (d, p) in enumerate(jobs):
        if cancel is not None and cancel.is_set():
            break
        if progress:
            progress(f'协查资料:{os.path.basename(p)}', k, len(jobs))
        raw = _read(p)
        if not raw:
            continue
        rel = os.path.relpath(p, long_path(root))
        name, unit, sha = known.get(os.path.normcase(os.path.normpath(rel)), (os.path.basename(p), '', ''))
        try:
            book = book_of(raw, name)
        except Exception as e:  # noqa: BLE001 —— 一份读不了不影响别的
            if log:
                log(f'  [提示] {os.path.basename(p)} 没读出资料:{e}')
            continue
        if book.records or book.unknown:
            out.append(Item(os.path.basename(d) if lib and d != unc else '', p, rel.replace('\\', '/'), name, unit, sha,
                            book.records, book.unknown))
    return out


def facts_of(items):
    """→ {assets, limits, relations, trips, info}:每条多了 person(人员文件夹)和 file(归档路径)。
    同一行放在几份文件里的只算一次。"""
    from .flowcore import materials as M
    out = {k: [] for k in ('assets', 'limits', 'relations', 'trips', 'info')}
    seen = set()
    for it in items:
        got = M.facts(it.records)
        mine = set()
        for k, lst in got.items():
            for x in lst:
                key = (it.person, k, x.get('key'), x.get('field'), x.get('value'), x.get('relation'), x.get('other'))
                if key in seen:
                    continue
                mine.add(key)
                out[k].append(dict(x, person=it.person, file=it.rel))
        seen |= mine
    limits = {}
    for x in out['limits']:
        if x['unit_no']:
            limits.setdefault(x['unit_no'], []).append(f'{x["what"]}:{x["text"]}' if x['text'] else x['what'])
    for a in out['assets']:
        a['limit'] = '\n'.join(dict.fromkeys(limits.get(a.get('unit_no') or '-', [])))
    return out


def who_of(person, name, pid):
    """这条记的是谁:就是文件夹的人 → 文件夹名;别的人 → 姓名_证号。"""
    from .info_extract import _who_raw
    return _who_raw({'person': person, 'name': name or '', 'id': pid or ''})


HEAD = ['人员 / 企业', '类别', '名称 / 坐落 / 号牌', '编号(证号 / 保单号 / 识别代号)', '机构', '规格 / 用途', '数量 / 面积 / 比例', '金额', '币种',
        '起始日期', '截止日期', '数据日期', '状态', '抵押 / 查封', '说明', '权利人', '权利人证件号', '在谁的材料里', '来源文件', '工作表', '行号']
HEAD_LIMIT = ['人员 / 企业', '类别', '坐落', '不动产单元号', '内容', '来源文件', '工作表', '行号']
HEAD_REL = ['人员 / 企业', '证件号', '关系', '关联人 / 单位', '关联人证件号 / 信用代码', '电话', '说明', '资料类型', '在谁的材料里', '来源文件',
            '工作表', '行号']
HEAD_TRIP = ['人员', '证件号', '类别', '班次 / 房号', '出发 / 口岸', '到达 / 地点', '开始时间', '结束时间', '座位', '状态', '说明', '在谁的材料里',
             '来源文件', '工作表', '行号']
HEAD_BANK = ['人员 / 企业', '银行', '户名', '账号', '卡号', '币种', '情况', '当前余额', '余额日期', '账户状态']
NOTE = '备注'


def asset_rows(facts):
    rows = []
    for a in facts['assets']:
        note = a.get('note') or ''
        if a.get('amount_name') and a['amount']:
            note = '；'.join(x for x in (f'金额是{a["amount_name"]}',
                                       a.get('premium') and a['amount_name'] != '累计保费' and f'累计保费 {a["premium"]}', note) if x)
        rows.append([who_of(a['person'], a['owner'], a['owner_id']), KINDS.get(a['kind'], a['kind']), a['title'], a['no'], a['place'],
                     a.get('model', ''), a['quantity'], a['amount'], a['currency'], a['start'], a['end'], a.get('as_of', ''),
                     a['status'], a['limit'], note, a['owner'], a['owner_id'], a['person'] or '未分类', a['file'], a['sheet'], a['row']])
    order = list(KINDS.values())
    rows.sort(key=lambda r: (r[17] == '未分类', r[17], r[0], order.index(r[1]) if r[1] in order else 99, r[2]))
    return rows


def limit_rows(facts):
    return [[who_of(x['person'], x['owner'], x['owner_id']), x['what'], x['place'], x['unit_no'], x['text'], x['file'], x['sheet'],
             x['row']] for x in facts['limits']]


def relation_rows(facts):
    rows = [[x['name'], x['id_no'], x['relation'], x['other'], x['other_id'], x['phone'], x['note'], x['type'], x['person'] or '未分类',
             x['file'], x['sheet'], x['row']] for x in facts['relations']]
    # 同一对人、同一种关系只列一行:同行、代买票往往几十条,说明合在一起
    out = {}
    for r in rows:
        k = (r[0], r[1], r[2], r[3], r[4], r[8])
        if k in out:
            o = out[k]
            o[5] = '、'.join(dict.fromkeys(x for x in o[5].split('、') + [r[5]] if x))
            if r[6] and r[6] not in o[6].split('\n'):
                o[6] = '\n'.join(x for x in (o[6], r[6]) if x)
        else:
            out[k] = r
    return sorted(out.values(), key=lambda r: (r[8], r[0], r[2], r[3]))


def trip_rows(facts):
    return sorted([[x['name'], x['id_no'], x['kind'], x['no'], x['from'], x['to'], x['start'], x['end'], x['seat'], x['status'], x['note'],
                    x['person'] or '未分类', x['file'], x['sheet'], x['row']] for x in facts['trips']], key=lambda r: (r[11], r[0], r[6]))


def bank_accounts(root, folders):
    """各人《账户汇总》里的账户 → HEAD_BANK 的行。"""
    from .accounts import FLOW_SUB
    from .own_account import summary_accounts
    return [[f, a.get('银行', ''), a.get('户名', ''), a.get('账号', ''), a.get('卡号', ''), a.get('币种', ''), a.get('情况', ''),
             a.get('当前余额', ''), a.get('余额日期', ''), a.get('账户状态', '')]
            for f in folders for a in summary_accounts(os.path.join(root, f, FLOW_SUB))]


def _dec(v):
    try:
        return Decimal(str(v).replace(',', ''))
    except InvalidOperation:
        return None


def _old_notes(path):
    """上次填的备注:{(人, 类别, 名称, 编号): 备注}。"""
    from openpyxl import load_workbook
    out = {}
    try:
        wb = load_workbook(long_path(path), read_only=True)
        rows = wb['财产明细'].iter_rows(values_only=True)
        j = list(next(rows)).index(NOTE)
        for r in rows:
            if len(r) > j and r[j] not in (None, ''):
                out.setdefault(tuple(str(x or '') for x in r[:4]), str(r[j]))
        wb.close()
    except Exception:
        pass
    return out


def write(root, facts, out_path=None):
    """写《资产信息表.xlsx》。什么都没有时不生成,返回 ('', 0)。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from .flowcore import quick_tools as QT
    from .info_extract import _grid, _person_folders
    out_path = out_path or os.path.join(root, OUT_NAME)
    rows, limits = asset_rows(facts), limit_rows(facts)
    if not rows and not limits:
        return '', 0
    notes = _old_notes(out_path)
    banks = bank_accounts(root, [os.path.basename(d) for d in _person_folders(root)])
    wb = Workbook()

    def sheet(title, head, data, wrap=(), money=(), text=(), first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(head)
        for r in data:
            ws.append([QT._num(QT.as_decimal(v)) if head[j] in money and QT.as_decimal(v) is not None else v for j, v in enumerate(r)])
        at = {h: j for j, h in enumerate(head, 1)}
        QT._style(ws, text_cols={at[h] for h in text}, wrap_cols={at[h] for h in wrap}, money_cols={at[h] for h in money}, max_width=50)
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(vertical='top', wrap_text=head[c.column - 1] in wrap)
        ws.freeze_panes = 'B2'
        ws.auto_filter.ref = ws.dimensions
        _grid(ws)
        return ws

    by = {}
    for r in rows:
        by.setdefault(r[0], {}).setdefault(r[1], []).append(r)
    bank_by = {}
    for r in banks:
        bank_by.setdefault(r[0], []).append(r)
    lim_by = {}
    for r in limits:
        lim_by[r[0]] = lim_by.get(r[0], 0) + 1
    kinds = [k for k in KINDS.values() if any(k in x for x in by.values())]
    head = ['人员 / 企业'] + kinds + ['抵押查封', '银行账户', '银行余额(人民币)', '财产概要']
    data = []
    for who in sorted(set(by) | set(lim_by) | set(bank_by), key=lambda w: (w not in bank_by, w)):
        mine = by.get(who, {})
        cny = [_dec(r[7]) for r in bank_by.get(who, []) if r[5] in ('', '人民币', 'CNY') and _dec(r[7]) is not None]
        brief = '\n'.join(f'{k}:' + '；'.join(dict.fromkeys(x[2] for x in mine[k][:20])) + ('……' if len(mine[k]) > 20 else '')
                          for k in kinds if k in mine)
        data.append([who] + [len(mine.get(k, ())) or '' for k in kinds]
                    + [lim_by.get(who, ''), len(bank_by.get(who, ())) or '', f'{sum(cny):.2f}' if cny else '', brief])
    ws = sheet('按人汇总', head, data, wrap=('财产概要',), money=('银行余额(人民币)',), first=True)
    ws.append([])
    ws.append(['说明:从归档库里的协查反馈表格读出来的,金额按原表写的,不换算;有没有遗漏请对照原文件。'
               '人寿保险、理财的金额是反馈那天的,可能已经变化。「财产明细」最后一列「备注」给你自己填,重新生成时会带过来。'])
    ws.cell(ws.max_row, 1).font = Font(color='666666')
    ws.cell(ws.max_row, 1).alignment = Alignment(wrap_text=False)
    ws = sheet('财产明细', HEAD + [NOTE], [r + [notes.get(tuple(str(x or '') for x in r[:4]), '')] for r in rows],
               wrap=('抵押 / 查封', '说明', '名称 / 坐落 / 号牌', NOTE), money=('金额',), text=('编号(证号 / 保单号 / 识别代号)', '权利人证件号'))
    ws.column_dimensions[ws.cell(1, len(HEAD) + 1).column_letter].width = 30
    if limits:
        sheet('抵押查封', HEAD_LIMIT, limits, wrap=('内容', '坐落'), text=('不动产单元号',))
    if banks:
        sheet('银行账户', HEAD_BANK, banks, money=('当前余额',), text=('账号', '卡号'))
    tmp = out_path + '.tmp'
    wb.save(long_path(tmp))
    try:
        os.replace(long_path(tmp), long_path(out_path))
    except PermissionError:
        os.remove(long_path(tmp))
        raise PermissionError(f'{OUT_NAME} 可能正在 Excel 里打开,这次没有更新;关掉后重做一次即可') from None
    return out_path, len(rows)


# ---------- 人员信息表用:电话、住址、单位…… ----------

# 户籍、车辆这些表原来的通用摘录读得更全(法定代表人、联系人……),照旧
_GENERIC = ('户籍婚姻社保', '车辆', '其他')
_FIELD = {'phone': 'phones', 'tel': 'phones', 'address': 'address', 'mail_address': 'address', 'work_unit': 'work', 'occupation': 'job',
          'legal': 'legal', 'email': 'email', 'gender': 'gender', 'birthdate': 'birth'}


def info_groups(item):
    """一份材料里的人员信息:[(行号, 工作表, 资料类型, 姓名, 证号, {字段: 值})];通用摘录来读的返回 None。"""
    from .flowcore import materials as M
    recs = [r for r in item.records if r.spec.group not in _GENERIC]
    if not recs:
        return None
    out = {}
    for x in M.facts(recs)['info']:
        f = _FIELD.get(x['field'])
        if not f:
            continue
        base = (x['key'], x['name'], x['id_no'])
        k, n = base + (0,), 0
        while f != 'phones' and f in out.get(k, {'v': {}})['v']:      # 一行里有两个地址:另起一条
            n += 1
            k = base + (n,)
        g = out.setdefault(k, {'x': x, 'v': {}})
        g['v'][f] = f'{g["v"][f]}、{x["value"]}' if f in g['v'] else x['value']
    return [(g['x']['row'], g['x']['sheet'], g['x']['type'], g['x']['name'], g['x']['id_no'], g['v']) for g in out.values()]


CSV_NAME = '协查资料.csv'
CSV_HEAD = ['标识', '人员文件夹', '资料类型', '来源单位', '来源文件', '归档路径', '文件sha1', '工作表', '行号', '名称', '证件号', '内容']


def csv_rows(items):
    import json
    from .util import sha1_of
    for it in items:
        sha = it.sha1 or sha1_of(it.path)
        for r in it.records:
            yield [r.key, it.person or '未分类', r.spec.name, it.unit, it.name, it.rel, sha, r.sheet, r.row, r.name, r.id_no,
                   json.dumps(r.data, ensure_ascii=False)]
