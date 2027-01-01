# -*- coding: utf-8 -*-
"""流水总表:把几家银行、几个文件、几个人的流水按时间排在一张表里看。

- 每人一份:「银行流水/流水总表_姓名.xlsx」,更新案件数据包时一起更新;
- 组合:勾选几个人(一家人、本人加代持卡的持卡人……),或只选其中几张卡,放在一起看,
  存成归档库根目录的「流水总表_组合名.xlsx」;组合记在「流水组合.json」,以后跟着更新;
- 共同对手:全案里同时和几个人往来的对手,「共同对手.xlsx」。

组内互转:对方账号是所选账户之一,或没写对方账号、对方户名是所选账户的户名。单独标出,不算整组的收入、支出。
只写整理好的列,原表的列不带(看原表按「来源文件」「行号」找),几万笔也只有几 MB;
超过 10 万笔的按年分工作表。内容没变的不重写。
"""
import hashlib
import json
import os
import re
from collections import Counter, OrderedDict
from decimal import Decimal

from . import acctmerge as AM
from . import flow_tags as FT
from .flowcore import flow_layout as FL
from . import keep, screen
from .accounts import BOOK_PREFIX, FLOW_SUB
from .own_account import plain
from .util import long_path

GROUPS = '流水组合.json'
COMMON = '共同对手_软件生成.xlsx'
PER_SHEET = 100_000
_FMT = '6'                         # 表的样子变了就加一,旧表会重写
_MARK = 'FAC流水总表'

# _row 里各项的顺序;表里的顺序见 HEAD
_FIELDS = ['日期', '时间', '人员', '户名', '银行', '本方账户', '收付', '收入', '支出', '余额', '币种', '对方户名', '对方类型',
           '对方账号', '摘要', '提示', '资料对照', '来源文件', '行号', '合并说明', '两份不一致', '本方账号', '实际对手']
# 要紧的在前,普通屏幕不左右滑动就能看到(和 flow_layout 同一个顺序);有外币时币种跟在余额后面
_WIDTHS = {'人员': 9, '本方账户': 21, '日期': 11, '时间': 9, '收付': 6, '收入': 14, '支出': 14, '余额': 15, '对方户名': 22, '对方账号': 21, '摘要': 28,
           '提示': 16, '实际对手': 22, '资料对照': 18, '币种': 8, '对方类型': 10, '户名': 14, '银行': 12, '来源文件': 30, '行号': 7,
           '合并说明': 30, '两份不一致': 30, '本方账号': 24}
HEAD = list(_WIDTHS)
_FOLD = ('对方户名', '摘要', '提示', '实际对手', '资料对照')


# ---------- 几个人、几张卡合在一起 ----------

def accounts_of(data):
    """load_person 的结果 → 有流水的账户 [{'key', 'bank', 'name', 'account', 'card', 'count'}]。"""
    out = []
    for a in data.get('accounts') or []:
        if a.get('status') == '有流水':
            out.append({'key': FT.norm(a.get('account') or a.get('card')), 'bank': a.get('bank') or '', 'name': a.get('name') or '',
                        'account': a.get('account') or '', 'card': a.get('card') or '', 'count': a.get('count') or 0,
                        'currency': a.get('currency') or ''})
    return out


def _wanted(x, picked):
    return picked is None or FT.norm(x['own']) in picked


def merge(members, index=None):
    """members:[(人员文件夹, load_person 的结果, 选中的账号卡号集合 或 None = 全部)]。
    index:profile.Index,给了就对照人身资料。
    → {'records', 'accounts', 'names'}。同一账户的流水放在两个人文件夹里的,只算一次。"""
    recs, accts, nums, names = [], [], set(), set()
    seen = {}                                    # 账户 → {交易: 已经放进去几笔}
    for folder, data, picked in members:
        if picked is not None:
            picked = {FT.norm(n) for n in picked}
            have = {FT.norm(a.get(k)) for a in data.get('accounts') or [] for k in ('account', 'card') if a.get(k)}
            lost = {n.split('@')[0] for n in picked - have}      # 号码不全的确认前后写法不同:按号码找回来
            picked |= {n for n in have if n.split('@')[0] in lost}
            for a in data.get('accounts') or []:     # 选了卡号也认它的账号
                pair = {FT.norm(a.get(k)) for k in ('account', 'card') if a.get(k)}
                if pair & picked:
                    picked |= pair
        who = data.get('name') or folder
        info = {}
        for a in data.get('accounts') or []:
            pair = [FT.norm(a.get(k)) for k in ('account', 'card') if a.get(k)]
            if picked is not None and not set(pair) & picked:
                continue
            for n in pair:
                info[n] = a
            nums |= set(pair)
            if a.get('name'):
                names.add(FT.plain_name(a['name']))
            if a.get('status') == '有流水':
                accts.append(dict(a, person=who, folder=folder))
        if picked is None:
            names.add(FT.plain_name(who))
        mine = Counter()
        for x in data['records']:
            if not _wanted(x, picked):
                continue
            own = FT.norm(x['own'])
            k = (own, x['date'], x['time'], x['amount'], str(x['balance'] or ''), FT.norm(x['cp_account']))
            mine[k] += 1
            if own and mine[k] <= seen.get(k, 0):
                continue
            src = x.get('_src') or {}
            recs.append(dict(x, person=who, folder=folder, holder=(info.get(own) or {}).get('name') or '', fx=src.get('_fx') or ''))
        for k, n in mine.items():
            seen[k] = max(n, seen.get(k, 0))
    FT.annotate(recs, nums, names)
    several = len(members) > 1
    for x in recs:
        if x['cptype'] != FT.SELF:
            continue
        by_acct = bool(x['cp_account']) and FT.norm(x['cp_account']) in nums
        if by_acct or not x['cp_account']:
            x['inner'] = True
            t = FT.GROUP if several else '本人互转'
            x['tags'] = [t + ('' if by_acct else '(按户名)')] + [y for y in x['tags'] if y != '本人互转']
        elif several or any(m[2] is not None for m in members):
            # 对方账户没选、没调取:照常算收支,只提醒一句
            x['cptype'] = FT.PERSON if len(x['counterpart']) <= 4 else FT.ORG
            x['tags'] = ['组内人员的其他账户'] + [y for y in x['tags'] if y != '本人互转']
        else:
            x['tags'] = ['本人其他账户'] + [y for y in x['tags'] if y != '本人互转']
    AM.mark(recs)
    if index is not None:
        for x in recs:
            x['seen'] = FT.seen(index, x['folder'], x)
    recs.sort(key=lambda x: (x['date'], x['time']))
    return {'records': recs, 'accounts': accts, 'names': names}


def totals(recs):
    """[(币种, 笔数, 收入, 支出, 互转笔数, 互转转入, 互转转出, 理财往返转入, 转出)]"""
    z = Decimal(0)
    out = OrderedDict()
    for x in recs:
        t = out.setdefault(x.get('fx') or '人民币', [0, z, z, 0, z, z, z, z])
        j, a = (0 if x['amount'] > 0 else 1), abs(x['amount'])
        t[0] += 1
        if x['round']:
            t[6 + j] += a
        elif not FT.outside(x):
            t[3] += 1
            t[4 + j] += a
        else:
            t[1 + j] += a
    return [(k, *v) for k, v in out.items()]


# ---------- 写表 ----------

def _digest(rows):
    h = hashlib.sha1((_FMT + ('w' if screen.wrap_on() else '')).encode())
    for r in rows:
        h.update(repr(r).encode('utf-8', 'replace'))
    return h.hexdigest()


def _same(path, digest):
    """已有的表内容是不是一样(看写在自定义属性里的指纹,不整本读)。"""
    import zipfile
    try:
        with zipfile.ZipFile(long_path(path)) as z:
            return digest.encode() in z.read('docProps/custom.xml')
    except Exception:
        return False


def _save(wb, path, digest):
    from openpyxl.packaging.custom import StringProperty
    wb.custom_doc_props.append(StringProperty(name=_MARK, value=digest))
    tmp = path + '.tmp'
    wb.save(long_path(tmp))
    try:
        os.replace(long_path(tmp), long_path(path))
    except PermissionError:
        os.remove(long_path(tmp))
        raise PermissionError(f'{os.path.basename(path)} 可能正在 Excel 里打开,这次没有更新;关掉后重做一次即可') from None


def _sheet(wb, title, head, widths, note='', fold=None):
    """只写模式的一页:表头、列宽、冻结。fold:哪几列的长内容折行,不给就都折。返回 (工作表, 写一行, 写完收尾)。"""
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter as L
    ws = wb.create_sheet(title)
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[L(j)].width = w
    ws.freeze_panes = 'A2'
    fill = PatternFill('solid', fgColor='DCE6F1')
    cells = []
    for h in head:
        c = WriteOnlyCell(ws, h)
        c.font, c.fill, c.alignment = Font(bold=True), fill, Alignment(horizontal='center', vertical='top', wrap_text=True)
        cells.append(c)
    ws.row_dimensions[1].height = FL.head_height(head, widths)
    ws.append(cells)
    n = [1]
    wrap = screen.wrap_on()
    folded, top = screen.aligned(True), screen.aligned(False)
    may = {j for j, h in enumerate(head) if j < len(widths) and (fold is None or h in fold)}

    def put(row, money=(), style=None):
        out, high = [], 1
        for j, v in enumerate(row):
            if j in money and v is not None and v != '':
                c = WriteOnlyCell(ws, _num(v))
                c.number_format = '#,##0.00_ '               # 右边留一点空,不贴着后面的文字
                v = c
            elif isinstance(v, str):
                v = _text(v)
                if v[:1] == '=':
                    c = WriteOnlyCell(ws, v)
                    c.data_type = 's'
                    v = c
                elif v and wrap and j in may and len(v) * 2 > widths[j] - 1:
                    k = FL.lines(v, widths[j])
                    if k > 1:
                        high = max(high, k)
            out.append(v)
        n[0] += 1
        if high > 1:
            for j, v in enumerate(out):                      # 折行的那一笔,各列都靠上对齐
                if v is not None and v != '':
                    if not hasattr(v, 'number_format'):
                        v = out[j] = WriteOnlyCell(ws, v)
                    v.alignment = folded if j in may else top
            ws.row_dimensions[n[0]].height = screen.LINE * min(high, FL.MAX_LINES) + 4
        ws.append(out)

    def done():
        ws.auto_filter.ref = f'A1:{L(len(head))}{n[0]}'
        if note:
            ws.append([])
            c = WriteOnlyCell(ws, note)
            c.font = Font(color='808080')
            ws.append([c])
    return ws, put, done


def _num(v):
    from .flowcore import quick_tools as QT
    d = v if isinstance(v, Decimal) else QT.as_decimal(str(v))
    return QT._num(d) if d is not None else v


def _text(v):
    from .pivot import _clean_text
    return _clean_text(v)[:32000]


def _row(x, cards=None):
    a = x['amount']
    card = (x.get('_src') or {}).get('own_card') or (cards or {}).get(FT.norm(x['own'])) or ''
    return [x['date'][:10], x['time'], x['person'], x['holder'], x['bank'], card or x['own'], '收' if a > 0 else '付',
            a if a > 0 else None, -a if a < 0 else None, x['balance'] if x['balance'] not in (None, '') else None,
            x.get('fx') or '人民币', x['counterpart'], x['cptype'], x['cp_account'], x.get('memo') or x['remark'], '、'.join(x['tags']), x.get('seen') or '', x.get('files') or x['file'],
            str(x['row'] or ''), x.get('merged') or '', x.get('clash') or '',
            x['own'] if card and FT.norm(card) != FT.norm(x['own']) else '', x.get('real') or '']


def _pages(rows):
    """→ [(工作表名, 行)]。10 万笔以内一页;多的按年分,一年还多的再分。"""
    if len(rows) <= PER_SHEET:
        return [('流水总表', rows)]
    years = OrderedDict()
    for r in rows:
        years.setdefault(r[0][:4] or '无日期', []).append(r)
    out = []
    for y, lst in years.items():
        parts = [lst[i:i + 5 * PER_SHEET] for i in range(0, len(lst), 5 * PER_SHEET)]
        out += [(f'流水总表-{y}' + (f'({i})' if len(parts) > 1 else ''), p) for i, p in enumerate(parts, 1)]
    return out


_BOOK = ['日期', '时间', '收付', '收入', '支出', '余额', '对方户名', '对方账号', '摘要', '来源', '行号', '合并说明', '两份不一致', '可能是同一笔']
_BOOK_W = [11, 9, 5, 14, 14, 15, 24, 22, 34, 24, 12, 30, 30, 26]


def _merged_accounts(recs, label):
    """几份反馈合成一份的账户,每个单独一页:对齐的列 + 对不上的原表列。只是一字不差重叠的不用另列。→ [(页名, 表头, 行)]"""
    by = OrderedDict()
    for x in recs:
        by.setdefault((FT.norm(x['own']), x.get('fx') or ''), []).append(x)
    out, used = [], set()
    for (own, fx), lst in by.items():
        ms = [(x.get('_src') or {}).get('_merge') or {} for x in lst]
        if not own or len(lst) > PER_SHEET or not any(m.get('filled') or m.get('clashes') or len(m.get('others') or {}) > 1 for m in ms) \
                and not any((x.get('_src') or {}).get('_maybe') for x in lst):
            continue
        cols = OrderedDict()
        more = []
        for x, m in zip(lst, ms):
            src = x.get('_src') or {}
            got = m.get('others') if m else AM.other_columns(src, x['file'])
            row = {}
            for f, d in (got or {}).items():
                for c, v in d.items():
                    cols.setdefault(c)
                    row.setdefault(c, OrderedDict()).setdefault(str(v), []).append(f)
            more.append({c: next(iter(vs)) if len(vs) == 1 else ';'.join(f'「{"、".join(fs)}」{v}' for v, fs in vs.items()) for c, vs in row.items()})
        rows = []
        for x, m, e in zip(lst, ms, more):
            a, src = x['amount'], x.get('_src') or {}
            at = m.get('rows') or [{'src': x['file'], 'row_no': x['row']}]
            rows.append([x['date'][:10], x['time'], '收' if a > 0 else '付', a if a > 0 else None, -a if a < 0 else None,
                         x['balance'] if x['balance'] not in (None, '') else None, x['counterpart'], x['cp_account'], x.get('memo') or x['remark'],
                         '、'.join(v['src'] for v in at), '、'.join(str(v.get('row_no') or '') for v in at), AM.note(src), x.get('clash') or '',
                         AM.maybe_note(src)] + [e.get(c, '') for c in cols])
        bank = re.sub(r'[\\/*?:\[\]]', '', lst[0].get('bank') or '')[:10]
        name = base = f'合并-{bank}{own[-4:]}' + (f'-{fx}' if fx else '')
        k = 2
        while name in used:
            name, k = f'{base}({k})', k + 1
        used.add(name)
        out.append((name, _BOOK + list(cols), rows))
    return out


def write(path, title, got):
    """got:merge 的结果。返回写了没有(内容没变的不重写)。"""
    from openpyxl import Workbook
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter as L
    recs = got['records']
    label = {}
    for a in got['accounts']:
        for k in ('account', 'card'):
            if a.get(k):
                label[FT.norm(a[k])] = ' '.join(x for x in (a['person'], a.get('bank'), a.get('card') or a.get('account')) if x)
    by_acct = {}
    for a in got['accounts']:                 # 账号 → 卡号:只有一张卡的才对得上
        if a.get('account') and a.get('card'):
            by_acct.setdefault(FT.norm(a['account']), set()).add(a['card'])
    cards = {k: next(iter(v)) for k, v in by_acct.items() if len(v) == 1}
    rows = [_row(x, cards) for x in recs]
    tot = totals(recs)
    accts = [[a['person'], a.get('name') or '', a.get('bank') or '', a.get('account') or '', a.get('card') or '', a.get('currency') or '',
              a.get('first') or '', a.get('last') or '', a.get('count') or 0, a.get('balance') or None] for a in got['accounts']]
    dup = AM.maybe_total(recs, fx=lambda x: x.get('fx') or '')
    books = _merged_accounts(recs, label)
    digest = _digest([title, tot, accts, sorted(dup.items()), *rows, *(r for _t, _h, rs in books for r in rs)])
    if _same(path, digest):
        return False
    several = len({a['folder'] for a in got['accounts']}) > 1
    inner = '组内互转' if several else '本人账户互转'
    wb = Workbook(write_only=True)
    _ws, put, done = _sheet(wb, '流水总表说明', ['币种', '笔数', '收入', '支出', '净额(收-支)', f'{inner}笔数', f'{inner}转入', f'{inner}转出',
                                       '理财往返转入', '理财往返转出', '可能重复笔数', '可能重复收入', '可能重复支出'],
                            [16, 14, 18, 24, 22, 22, 16, 16, 16, 16, 14, 16, 16],
                            f'「{title}」:收入、支出不含{inner}和理财证券定期的买进赎回,这两部分单列在右边。两边账户都在里面的互转,转入、转出记的是同一笔钱。'
                            '同一账户有几份反馈的,同一笔只算一次,空着的格子互相补(见「合并说明」),写得不一致的两边都写明(见「两份不一致」)。'
                            '「可能重复」:拿不准是不是同一笔、两笔都算进去了的,这几列是其中一笔的合计,请按「可能是同一笔」筛出来核对。'
                            '「资料对照」:对方的姓名、证件号或电话在同行人、亲属、股东这些资料里出现过;同名不一定是同一个人。'
                            '本表由软件生成,流水有变化时会重写,请不要在这张表上手工记东西(另存一份再改)。')
    for k, n, i, o, sn, si, so, ri, ro in tot:
        put([k, n, i, o, i - o, sn, si, so, ri, ro, *dup.get(k, (None, None, None))], (2, 3, 4, 6, 7, 8, 9, 11, 12))
    done()
    ws, put, done = _sheet(wb, '包含的账户', ['人员', '户名', '银行', '账号', '卡号', '币种', '起始日期', '截止日期', '笔数', '当前余额'],
                           [14, 14, 16, 24, 24, 8, 12, 12, 8, 16])
    for r in accts:
        put(r, (9,))
    done()
    head = list(HEAD)
    if any(r[_FIELDS.index('币种')] != '人民币' for r in rows):
        head.remove('币种')
        head.insert(head.index('余额') + 1, '币种')
    for name, part in _pages(rows):
        ws, put, done = _sheet(wb, name, head, [_WIDTHS[h] for h in head], fold=_FOLD)
        at = {h: j for j, h in enumerate(head)}
        FT.paint_range(ws, at['收付'] + 1, [at['收入'] + 1, at['支出'] + 1], at['提示'] + 1, len(part) + 1, FormulaRule, Font, PatternFill, L)
        take, money = [_FIELDS.index(h) for h in head], (at['收入'], at['支出'], at['余额'])
        for r in part:
            put([r[k] for k in take], money)
        done()
    for name, head, part in books:
        ws, put, done = _sheet(wb, name, head, _BOOK_W + [18] * (len(head) - len(_BOOK_W)),
                               '同一账户的几份反馈合成一份:前面是对齐的列,后面是对不上的原表列(用原来的列名)。每一笔都能按「来源」「行号」找到原表。', fold=_FOLD)
        for r in part:
            put(r, (3, 4, 5))
        done()
    ws, put, done = _sheet(wb, '按月收支', FT.MONTH_HEAD, [8, 10] + [14] * 11, '月末余额合计 = 各账户到这个月为止最后一笔的余额相加。')
    for r in FT.by_month(recs):
        put(r, FT.MONTH_MONEY)
    done()
    ws, put, done = _sheet(wb, '对手合计', FT.CP_HEAD, [28, 10, 9, 15, 9, 15, 15, 9, 12, 12, 30, 40, 8],
                           '同名的合在一起,不一定是同一个人,请看对方账号。经支付平台付的,按摘要附言里写的实际对手算,看不出的写「商户不明」。')
    for r in FT.by_counterpart(recs, lambda x: label.get(FT.norm(x['own'])) or x['own']):
        put(r, FT.CP_MONEY)
    done()
    _save(wb, path, digest)
    return True


def safe_name(s):
    import re
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', s or '').strip(' .')[:60] or '未命名'


def write_person(person_dir, data, log=print, index=None):
    """一个人的流水总表。没有流水时去掉旧的。"""
    from .layout import flow_dir
    folder = os.path.basename(os.path.normpath(person_dir))
    path = os.path.join(flow_dir(person_dir), f'{BOOK_PREFIX}{safe_name(data.get("name") or folder)}_软件生成.xlsx')
    if not data['records']:
        return ''
    try:
        got = data['_merged'] = merge([(folder, data, None)], index)      # 接着找共同对手还要用
        write(path, data.get('name') or folder, got)
    except Exception as e:  # noqa: BLE001 —— 总表没写成不影响别的
        log(f'  [提示] {folder} 的流水总表没更新:{e}')
        return ''
    return path


# ---------- 组合:存、读、生成 ----------

def load_groups(lib):
    """[{'name': 组合名, 'members': [{'folder': 人员文件夹, 'accounts': [账号 / 卡号] 或 [] = 全部}]}]"""
    try:
        with open(long_path(keep.find(lib, GROUPS)), encoding='utf-8') as fp:
            got = json.load(fp)
        return [{'name': str(g['name']), 'members': [{'folder': str(m['folder']), 'accounts': [str(a) for a in m.get('accounts') or []]}
                                                     for m in g['members']]} for g in got['groups'] if g.get('members')]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def save_groups(lib, groups):
    path = keep.dest(lib, GROUPS)
    tmp = path + '.tmp'
    with open(long_path(tmp), 'w', encoding='utf-8') as fp:
        json.dump({'format': 1, 'groups': groups}, fp, ensure_ascii=False, indent=1)
    os.replace(long_path(tmp), long_path(path))


def put_group(lib, name, members):
    """存一个组合,同名的换掉。"""
    groups = [g for g in load_groups(lib) if g['name'] != name]
    save_groups(lib, groups + [{'name': name, 'members': members}])


def drop_group(lib, name):
    """删掉组合和它的总表。"""
    save_groups(lib, [g for g in load_groups(lib) if g['name'] != name])
    try:
        os.remove(long_path(group_path(lib, name)))
    except OSError:
        pass


def group_path(lib, name):
    return os.path.join(lib, f'{BOOK_PREFIX}{safe_name(name)}_软件生成.xlsx')


def _find_folder(lib, folder):
    """组合里记的人员文件夹;后来改过名的按证号、姓名找。"""
    from . import layout
    from .library import _code_key, parse_folder
    if os.path.isdir(long_path(layout.dir_of(lib, folder))):
        return folder
    name, code = parse_folder(folder)
    dirs = layout.folders(lib)
    same = [d for d in dirs if code and _code_key(*parse_folder(d)) == _code_key(name, code)] or \
        [d for d in dirs if name and not code and parse_folder(d)[0] == name]
    return same[0] if len(same) == 1 else ''


def load_members(lib, members, load=None, cancel=None):
    """→ (merge 要的列表, 找不到的人员文件夹)。load(文件夹) 给了就用它(已经读过的不重读)。"""
    from . import flow_view as FV
    from . import layout
    out, lost = [], []
    for m in members:
        f = _find_folder(lib, m['folder'])
        if not f:
            lost.append(m['folder'])
            continue
        data = load(f) if load else FV.load_person(layout.dir_of(lib, f), cancel=cancel)
        if data:
            out.append((f, data, set(m['accounts']) or None))
    return out, lost


def write_group(lib, group, load=None, log=print, index=None):
    """按组合写流水总表。返回 (路径, merge 的结果)。"""
    members, lost = load_members(lib, group['members'], load)
    for f in lost:
        log(f'  [提示] 流水组合「{group["name"]}」里的「{f}」找不到了,这次没算进去')
    if not members:
        return '', None
    got = merge(members, index)
    path = group_path(lib, group['name'])
    if not got['records']:
        return '', got
    write(path, group['name'], got)
    return path, got


def write_groups(lib, load=None, log=print, index=None):
    n = 0
    for g in load_groups(lib):
        try:
            n += bool(write_group(lib, g, load, log, index)[0])
        except Exception as e:  # noqa: BLE001
            log(f'  [提示] 流水组合「{g["name"]}」没更新:{e}')
    return n


GROUP_CSV = '流水组合.csv'
GROUP_HEAD = ['组合', '人员文件夹', '账号', '卡号']


def _with_fx(a, k):
    """外币户写成「账号-USD」,和 交易.csv 的外币代码对应。"""
    from .accounts import _cny
    cur = a.get('currency') or ''
    return a[k] + ('' if not a[k] or not cur or _cny(cur) else f'-{cur}')


def group_rows(lib, accounts):
    """给数据包:一行一张卡;整个人都算的,账号、卡号留空。accounts:{人员文件夹: accounts_of 的结果}"""
    out = []
    for g in load_groups(lib):
        for m in g['members']:
            f = _find_folder(lib, m['folder']) or m['folder']
            if not m['accounts']:
                out.append([g['name'], f, '', ''])
            done = set()
            for n in m['accounts']:
                hit = [a for a in accounts.get(f) or [] if FT.norm(n) in (FT.norm(a['account']), FT.norm(a['card']))]
                for r in [(_with_fx(dict(a, account=plain(a['account'])), 'account'), _with_fx(a, 'card')) for a in hit] or [(plain(n), '')]:
                    if r not in done:
                        done.add(r)
                        out.append([g['name'], f, *r])
    return out


# ---------- 共同对手 ----------

class Common:
    """一边读各人的流水一边记,最后挑出和两个人以上往来的对手。"""

    def __init__(self):
        self.pairs = {}              # (对手键, 人员文件夹) → 合计
        self.acct_name = {}          # 账号 → 户名们
        self.owner = {}              # 案内人员的账号 → 人员文件夹
        self.who = {}

    def add(self, folder, data):
        self.who[folder] = data.get('name') or folder
        got = data.pop('_merged', None) or merge([(folder, data, None)])
        for a in data.get('accounts') or []:
            for k in ('account', 'card'):
                if a.get(k):
                    self.owner.setdefault(FT.norm(a[k]), folder)
        for x in got['records']:
            if not FT.outside(x) or x['cptype'] in (FT.NONE, FT.BANK):
                continue
            if x.get('real') and not x.get('real_name'):         # 只知道经哪个平台,不知道是谁
                continue
            real, typ = x.get('real_name'), x['real_type'] if x.get('real') else x['cptype']
            name, acct = FT.plain_name(real or x['counterpart']), '' if real else FT.norm(x['cp_account'])
            if not name and not acct:
                continue
            if name and acct:
                self.acct_name.setdefault(acct, set()).add(name)
            v = self.pairs.setdefault((name or '#' + acct, folder), {'type': typ, 'in': [0, Decimal(0)], 'out': [0, Decimal(0)],
                                                                    'first': x['date'], 'last': x['date'], 'accts': OrderedDict(), 'fx': set()})
            c = v['in' if x['amount'] > 0 else 'out']
            c[0] += 1
            c[1] += abs(x['amount'])
            v['first'], v['last'] = min(v['first'], x['date']), max(v['last'], x['date'])
            v['fx'].add(x.get('fx') or '人民币')
            if acct:
                v['accts'][acct] = x['cp_account']

    def rows(self):
        """→ (对手一行, 对手 × 人员一行)。只写了账号的,账号别处写过户名就归到那个户名。"""
        by = {}
        for (k, folder), v in self.pairs.items():
            if k[0] == '#':
                names = self.acct_name.get(k[1:]) or ()
                k = next(iter(names)) if len(names) == 1 else k
            by.setdefault(k, {}).setdefault(folder, []).append(v)
        order = {FT.PERSON: 0, FT.ORG: 1, FT.OTHER: 1, FT.NUM: 2, FT.SELF: 0}
        top, det = [], []
        for k, people in by.items():
            if len(people) < 2:
                continue
            vs = [v for lst in people.values() for v in lst]
            accts = OrderedDict((n, a) for v in vs for n, a in v['accts'].items())
            typ = Counter(v['type'] for v in vs).most_common(1)[0][0]
            name = k if k[0] != '#' else f'（无户名）{next(iter(accts.values()))}'
            inside = {self.owner[n] for n in accts if n in self.owner}
            vol = sum((v['in'][1] + v['out'][1] for v in vs), Decimal(0))
            key = (order.get(typ, 3), -len(people), -vol, name)
            cur = '、'.join(sorted({c for v in vs for c in v['fx']}))
            whos = '、'.join(self.who[f] for f in people)
            # 几个人的账号都不一样:可能只是重名
            sets = [{n for v in lst for n in v['accts']} for lst in people.values()]
            linked = any(a & b for i, a in enumerate(sets) for b in sets[i + 1:])
            top.append((key, [name, typ, len(people), whos, '、'.join(self.who[f] for f in inside),
                              '有相同账号' if linked else '只是同名,账号没对上',
                              *_sum(vs), min(v['first'] for v in vs)[:10], max(v['last'] for v in vs)[:10], FT._some(list(accts.values())), cur]))
            for f, lst in people.items():
                det.append((key + (f,), [name, typ, self.who[f], f, *_sum(lst), min(v['first'] for v in lst)[:10],
                                         max(v['last'] for v in lst)[:10], FT._some([a for v in lst for a in v['accts'].values()]),
                                         '、'.join(sorted({c for v in lst for c in v['fx']}))]))
        return [r for _k, r in sorted(top, key=lambda t: t[0])], [r for _k, r in sorted(det, key=lambda t: t[0])]

    def write(self, lib, log=print):
        path = os.path.join(lib, COMMON)
        top, det = self.rows()
        if not top:
            try:
                os.remove(long_path(path))
            except OSError:
                pass
            return '', 0
        from openpyxl import Workbook
        digest = _digest(top + det)
        if not _same(path, digest):
            wb = Workbook(write_only=True)
            _ws, put, done = _sheet(wb, '共同对手', COMMON_HEAD, [24, 10, 8, 36, 16, 20, 9, 15, 9, 15, 15, 12, 12, 34, 8],
                                    '同时和案内几个人往来的对手(人员的收入 / 支出)。个人和单位排在前面。经支付平台付的,按摘要附言里写的实际对手算;看不出是谁的不列。商户、公用收费单位参考意义不大。'
                                    '「只是同名」的要核对是不是同一个人。本人账户互转、理财往返、银行内部的不列。')
            for r in top:
                put(r, (7, 9, 10))
            done()
            _ws, put, done = _sheet(wb, '每人往来', DETAIL_HEAD, [24, 10, 12, 28, 9, 15, 9, 15, 15, 12, 12, 34, 8])
            for r in det:
                put(r, (5, 7, 8))
            done()
            try:
                _save(wb, path, digest)
            except Exception as e:  # noqa: BLE001
                log(f'[提示] 共同对手表没更新:{e}')
                return '', 0
        return path, len(top)


COMMON_HEAD = ['对手', '类型', '往来人数', '和谁往来', '对手是案内谁的账户', '是不是同一账户', '收入笔数', '收入', '支出笔数', '支出', '差额(收-支)',
               '首次', '末次', '对方账号', '币种']
DETAIL_HEAD = ['对手', '类型', '人员', '人员文件夹', '收入笔数', '收入', '支出笔数', '支出', '差额(收-支)', '首次', '末次', '对方账号', '币种']


def _sum(vs):
    i, o = sum((v['in'][1] for v in vs), Decimal(0)), sum((v['out'][1] for v in vs), Decimal(0))
    return sum(v['in'][0] for v in vs), i, sum(v['out'][0] for v in vs), o, i - o
