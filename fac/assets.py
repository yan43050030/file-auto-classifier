# -*- coding: utf-8 -*-
"""协查反馈资料:房产土地、车辆、保险、理财信托、证券、企业出资、出行、通信、税务、征信……逐行读出来。

认表用 Case Intel 同一套规则(flowcore/materials.py,按列名认,不看文件名)。得出:
  《资产信息表》(归档库根目录):按人汇总、财产明细、抵押查封、银行账户;
  《人员信息表》里的「关联人」「行程」「交通违章」「寄递外卖」几页,以及电话、住址、单位等(见 info_extract);
  案件数据包的 协查资料.csv(见 export_pkg)。
只读,不改动材料。金额按原表写的,不换算、不取整。
"""

import os
import re
from decimal import Decimal, InvalidOperation

from .util import long_path

OUT_NAME = '资产信息表_软件生成.xlsx'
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
    from . import keep
    from .library import Library
    if not keep.has_ledger(root):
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
    from .accounts import _SKIP_DIRS, COPY_DIR, MADE
    from .info_extract import _flow_names
    from .keep import BACKUP_PREFIX
    from .layout import walk
    below = {}
    for r, dirs, files in walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and d != COPY_DIR and not d.startswith(('.', BACKUP_PREFIX)))
        flows = below[r] = below.get(os.path.dirname(r), set()) | (_flow_names(r) if any(f.startswith(MADE) for f in files) else set())
        for f in sorted(files):
            p = os.path.join(r, f)
            if f.startswith(('~$', '.', *MADE)) or not f.lower().endswith(SHEET_EXTS):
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
    from . import keep, leftover
    from .library import UNCLS_DIR
    root = os.path.normpath(root)
    unc = os.path.join(root, UNCLS_DIR)
    lib = keep.has_ledger(root) or plan_folder(root)[0] == 'library'
    loose = leftover.dirs(root) if lib else []
    folders = (_person_folders(root) + ([unc] if os.path.isdir(long_path(unc)) else []) + loose) if lib else [root]
    whose = leftover.Whose(root) if loose else None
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
            out.append(Item(whose(p) if d in loose else os.path.basename(d) if lib and d != unc else '', p, rel.replace('\\', '/'), name, unit, sha,
                            book.records, book.unknown))
    return out


def facts_of(items, flow_people=None):
    """→ {assets, limits, relations, trips, info, sends, pool, pool_note}:每条多了 person(人员文件夹)和 file(归档路径)。
    同一行放在几份文件里的只算一次。
    pool 是云搜关系人的整份名单(可能几千人,绝大部分没用),只有挑出来的才进 relations,见 _pick_pool。
    flow_people(人员文件夹) → 这个人流水里的对手 [{name, id_no, phone, src}],给了就一起对照。"""
    from .flowcore import materials as M
    out = {k: [] for k in ('assets', 'limits', 'relations', 'trips', 'info', 'sends', 'pool', 'queries')}
    seen = set()
    for it in items:
        got = M.facts(it.records)
        if it.person:                               # 文件名里证号写错了位、没写证号的:名字就是文件夹的人,用文件夹的证号
            fname, fid = name_of(it.person), id_of(it.person)
            for x in (x for k in ('relations', 'trips', 'info', 'sends', 'pool') for x in got.get(k, ())):
                if fid and not x['id_no'] and x['name'] == fname:
                    x['id_no'] = fid
        mine = set()
        for k, lst in got.items():
            for x in lst:
                key = (it.person, k, x.get('key'), x.get('row') if k == 'queries' else None, x.get('field'), x.get('value'), x.get('relation'), x.get('other'))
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
    _pick_pool(out, flow_people)
    return out


POOL = '云搜关系人'


def _pick_pool(facts, flow_people=None):
    """云搜关系人名单里只挑两种人放进 relations:疑似近亲属(写明依据),和在别的资料里也出现过的(写明在哪)。
    其余的不列,pool_note 记下 {人员文件夹: (名单共几人, 列出几人)}。"""
    from .flowcore import materials as M
    facts['pool_note'] = {}
    by = {}
    for x in facts['pool']:
        by.setdefault(x['person'], []).append(x)
    if not by:
        return
    folders = {x['person'] for k in ('relations', 'trips', 'info', 'sends', 'pool', 'assets') for x in facts[k] if x['person']}
    for person, pool in by.items():
        M.mark_kin(pool)
        others = [{'name': name_of(f), 'id_no': id_of(f), 'phone': '', 'src': '本案人员'} for f in sorted(folders) if f != person]
        for x in facts['relations']:
            if x['person'] == person:
                others.append({'name': x['other'], 'id_no': x['other_id'], 'phone': x['phone'], 'src': x['type']})
                others.append({'name': x['name'], 'id_no': x['id_no'], 'phone': '', 'src': x['type']})
        for x in facts['sends']:
            if x['person'] == person:
                others += [{'name': x[s]['name'], 'id_no': '', 'phone': x[s]['phone'], 'src': x['kind']}
                           for s in ('from', 'to') if s == 'to' or x['kind'] == '寄递']
        if flow_people and person:
            others += flow_people(person)
        me = name_of(person) if person else ''
        got = M.pool_pick(pool, [o for o in others if o['name'] != me])
        for x in got['kin'] + got['seen']:
            sure = any(h['by'] != '仅同名' for h in x['hits'])
            seen = '、'.join(dict.fromkeys(h['src'] + ('(仅同名,待核实)' if h['by'] == '仅同名' else f'({h["by"]}相同)') for h in x['hits']))
            ties = '、'.join(f'{k} {v}' for k, v in x['ties'].items())
            note = ';'.join(t for t in (f'评分 {x["score"]}' + (f':{ties}' if ties else ''), x['kin'] and f'依据:{x["kin_why"]}',
                                        seen and f'别处出现:{seen}', x['bg'] and f'背景 {x["bg"]}') if t)
            facts['relations'].append({
                'name': x['name'], 'id_no': x['id_no'], 'relation': x['kin'] or POOL, 'other': x['other'], 'other_id': x['other_id'],
                'phone': x['phone'], 'note': note, 'company': False, 'rank': x['kin_rank'] or (4 if sure else 5),
                **{k: x[k] for k in ('key', 'type', 'sheet', 'row', 'person', 'file')}})
        facts['pool_note'][person] = (got['total'], len(got['kin']) + len(got['seen']))


def pool_text(facts):
    """名单没有全列的说明:[一句话]。"""
    return [f'{p or "未分类"}:{POOL}名单共 {n} 人,这里只列疑似近亲属和在别的资料里也出现过的 {k} 人,其余 {n - k} 人请看原文件'
            for p, (n, k) in sorted(facts.get('pool_note', {}).items())]


def who_of(person, name, pid):
    """这条记的是谁:就是文件夹的人 → 文件夹名;别的人 → 姓名_证号。"""
    from .info_extract import _who_raw
    return _who_raw({'person': person, 'name': name or '', 'id': pid or ''})


def name_of(folder):
    from .library import parse_folder
    return parse_folder(folder)[0] or folder


def id_of(folder):
    from .library import parse_folder
    code = parse_folder(folder)[1] or ''
    return '' if '*' in code else code


HEAD = ['人员 / 企业', '类别', '名称 / 坐落 / 号牌', '编号(证号 / 保单号 / 识别代号)', '机构', '规格 / 用途', '数量 / 面积 / 比例', '金额', '币种',
        '起始日期', '截止日期', '数据日期', '状态', '抵押 / 查封', '说明', '权利人', '权利人证件号', '在谁的材料里', '来源文件', '工作表', '行号']
HEAD_LIMIT = ['人员 / 企业', '类别', '坐落', '不动产单元号', '内容', '来源文件', '工作表', '行号']
HEAD_REL = ['人员 / 企业', '证件号', '关系', '关联人 / 单位', '关联人证件号 / 信用代码', '电话', '说明', '资料类型', '在谁的材料里', '来源文件',
            '工作表', '行号']
HEAD_TRIP = ['人员', '证件号', '类别', '班次 / 房号', '出发 / 口岸', '到达 / 地点', '开始时间', '结束时间', '座位', '状态', '说明', '在谁的材料里',
             '来源文件', '工作表', '行号']
HEAD_FINE = ['人员', '证件号', '号牌', '时间', '地点', '违章行为', '处理机关', '在谁的材料里', '来源文件', '工作表', '行号']
HEAD_SEND = ['人员', '类别', '时间', '寄出人 / 商家', '寄出电话', '寄出地址', '收件人', '收件电话', '收件地址', '物品 / 菜品', '快递公司 / 平台',
             '金额', '状态', '单号', '说明', '在谁的材料里', '来源文件', '工作表', '行号']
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


def score_of(note):
    """云搜关系人的综合评分(写在说明开头),没有就是 -1。"""
    m = re.search(r'评分 (\d+(?:\.\d+)?)', note or '')
    return float(m.group(1)) if m else -1.0


def relation_rows(facts):
    rows = [[x['name'], x['id_no'], x['relation'], x['other'], x['other_id'], x['phone'], x['note'], x['type'], x['person'] or '未分类',
             x['file'], x['sheet'], x['row'], x.get('rank', 0)] for x in facts['relations']]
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
    # 云搜名单里挑出来的排在一起:近亲属按把握大小在前,同样的按评分从高到低
    return [r[:-1] for r in sorted(out.values(), key=lambda r: (r[8], r[0], r[-1], -score_of(r[6]), r[2], r[3]))]


_DONE = ('已成行', '未成行', '已订票', '订票取消')


def merged_trips(facts):
    """行程:同一个人同一天同一个航班(铁路还要同一段、同样状态),订票、离港、进出港、票面各有一条的
    并成一条,sources 写明几处。交通违章不在里面。"""
    out, flights = [], {}
    for t in facts['trips']:
        if t['kind'] == '交通违章':
            continue
        x = dict(t, sources=[t['type']])
        no = re.sub(r'\W', '', str(t['no'])).upper()
        if t['kind'] in ('航班', '铁路') and no and str(t['start'])[:10]:
            k = (t['person'], t['id_no'] or t['name'], no, str(t['start'])[:10])
            if t['kind'] == '铁路':
                k += (t['from'], t['to'], t['status'])
            o = flights.get(k)
            if o is not None:
                for f in ('start', 'end'):                     # 写到几点几分的比只写日期的好
                    if len(str(x[f])) > len(str(o[f])):
                        o[f] = x[f]
                for f in ('from', 'to'):                       # 写站名的比三字码好
                    if x[f] and (not o[f] or re.fullmatch(r'[A-Z]{3}', o[f])):
                        o[f] = x[f]
                o['seat'] = o['seat'] or x['seat']
                for f, sep in (('status', '、'), ('note', ';')):
                    o[f] = sep.join(dict.fromkeys(v for v in o[f].split(sep) + x[f].split(sep) if v))
                o['status'] = '、'.join(sorted(filter(None, o['status'].split('、')), key=lambda v: _DONE.index(v) if v in _DONE else 9))
                o['sources'] = list(dict.fromkeys(o['sources'] + x['sources']))
                continue
            flights[k] = x
        out.append(x)
    return out


def trip_rows(facts):
    rows = []
    for x in merged_trips(facts):
        note = ';'.join(v for v in (x['note'], x['kind'] == '住宿' and x.get('place'),
                                    len(x['sources']) > 1 and f'{"、".join(x["sources"])}都有') if v)
        rows.append([x['name'], x['id_no'], x['kind'], x['no'], x['from'], x['to'], x['start'], x['end'], x['seat'], x['status'], note,
                     x['person'] or '未分类', x['file'], x['sheet'], x['row']])
    return sorted(rows, key=lambda r: (r[11], r[0], r[6]))


def fine_rows(facts):
    return sorted([[x['name'], x['id_no'], x['no'], x['start'], x['to'] or x.get('place', ''), x['note'], x['status'], x['person'] or '未分类',
                    x['file'], x['sheet'], x['row']] for x in facts['trips'] if x['kind'] == '交通违章'], key=lambda r: (r[7], r[0], r[3]))


def send_rows(facts):
    return sorted([[who_of(x['person'], x['name'], x['id_no']), x['kind'], x['time'], x['from']['name'], x['from']['phone'],
                    x['from']['address'] or x['from'].get('city', ''), x['to']['name'], x['to']['phone'], x['to']['address'], x['item'],
                    x['company'], x['amount'], x['status'], x['no'], x['extra'], x['person'] or '未分类', x['file'], x['sheet'], x['row']]
                   for x in facts.get('sends', ())], key=lambda r: (r[15], r[0], r[1], r[2]))


def bank_accounts(root, folders):
    """各人《账户汇总》里的账户 → HEAD_BANK 的行。"""
    from .layout import dir_of, flow_dir
    from .own_account import summary_accounts
    return [[f, a.get('银行', ''), a.get('户名', ''), a.get('账号', ''), a.get('卡号', ''), a.get('币种', ''), a.get('情况', ''),
             a.get('当前余额', ''), a.get('余额日期', ''), a.get('账户状态', '')]
            for f in folders for a in summary_accounts(flow_dir(dir_of(root, f)))]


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
    """写《资产信息表》。什么都没有时不生成,返回 ('', 0)。"""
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
# 这几种虽然在上面的组里,通用摘录会把表里的关系人当成一个个人员来列:按资料识别的结果来
_OURS = ('profile', 'closeness', 'degree', 'exit_doc', 'violation')
_FIELD = {'phone': 'phones', 'tel': 'phones', 'address': 'address', 'mail_address': 'address', 'work_unit': 'work', 'occupation': 'job',
          'legal': 'legal', 'email': 'email', 'gender': 'gender', 'birthdate': 'birth'}


def info_groups(item):
    """一份材料里的人员信息:[(行号, 工作表, 资料类型, 姓名, 证号, {字段: 值})];通用摘录来读的返回 None。"""
    from .flowcore import materials as M
    if all(r.spec.group in _GENERIC and r.type not in _OURS for r in item.records):
        return None
    own = {r.key: r.file_name for r in item.records if r.type == 'express'}
    out = {}
    for x in M.facts(item.records)['info']:
        f = _FIELD.get(x['field'])
        if not f or x['key'] in own and x['name'] != own[x['key']]:       # 寄件人、收件人只在「寄递外卖」页列,不当成登记的人员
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
    """协查资料.csv 的各行。同一个人的两份文件里内容一样的行只写一次。

    Case Intel 按每份文件重新编「#2」,所以一份文件里几行一模一样的,要么都写、要么都不写:
    乙文件比甲文件多一行同样的,乙的几行都留。"""
    import json
    from .util import sha1_of
    seen = {}                                   # 人员文件夹 → 写过的标识
    for it in items:
        sha = it.sha1 or sha1_of(it.path)
        done = seen.setdefault(it.person, set())
        new = {r.key.split('#')[0] for r in it.records if r.key not in done}
        done.update(r.key for r in it.records)
        for r in it.records:
            if r.key.split('#')[0] in new:
                yield [r.key, it.person or '未分类', r.spec.name, it.unit, it.name, it.rel, sha, r.sheet, r.row, r.name, r.id_no,
                       json.dumps(r.data, ensure_ascii=False)]
