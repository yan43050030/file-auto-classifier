# -*- coding: utf-8 -*-
"""重复流水文件:同一份流水存了几份(改了名、加了标记、另存了格式、筛选后另存一部分),在文件这一层认出来。

不看文件名,看内容:每份流水认出的每一笔取「账号 + 日期 + 金额 + 余额 + 对方」做指纹,两两比重合多少。
  - 每一笔、每个字段都一样 → 同一份流水的副本(核查时自己加的「标注」「核查结果」这类列不算);
  - 笔数少、每一笔每个字段都在另一份里 → 节选(筛选后另存的,或先调的一段);
  - 同一账户两个平台各反馈一份、字段不一样的(哪怕只多出一个备注)→ 不是重复,都留着,流水合并时互相补;
  - 只是时间段部分重叠 → 分次调取,不算重复(交易层面的去重照旧)。
每组挑一份当原件:笔数最全、没做过标记、按时间排列、已经整理过的、文件名没有「副本」字样、文件时间早的优先。
其余的写明是副本 / 节选,以及看出了哪些标记(多出的列、涂色、批注、顺序打乱……)。
"""
import hashlib
import os
import re
from collections import Counter
from decimal import Decimal

from .accounts import COPY_DIR, DUP_KIND  # noqa: F401
from .util import long_path

MIN_ROWS = 3                 # 笔数太少的不比(几笔碰巧一样很常见)
_MARK_COL = re.compile(r'核查|核实|复核|已核|标注|标记|批注|疑点|重点')
_STYLE_MAX = 10 * 1024 * 1024
_STYLE_ROWS = 5000
_NAME_HINT = re.compile(r'副本|copy|[(（]\d+[)）]|标注|标记|已核|核查|核实|修改|筛选|节选|备份|另存', re.I)


def _norm(a):
    from .flowcore import statement_parser as SP
    return SP._norm_acct(a or '')


def _dec(v):
    if v in (None, ''):
        return ''
    try:
        return str(Decimal(str(v)).normalize())
    except Exception:
        return str(v)


def fingerprint(r):
    own = _norm(r.get('own_account')) or _norm(r.get('own_card'))
    cp = _norm(r.get('counterpart_account')) or re.sub(r'\s+', '', r.get('counterpart') or '')
    return (own, r.get('_fx') or '', r.get('tx_date') or '', _dec(r.get('amount')),
            _dec(r.get('balance_after')), cp)


def fingerprints(records):
    return Counter(fingerprint(r) for r in records)


def content_digest(fp):
    """一份流水交易内容的摘要:交易完全相同的两份(不管文件名、格式、标记)摘要相同。"""
    h = hashlib.sha1()
    for k, n in sorted(fp.items()):
        h.update(repr((k, n)).encode('utf-8'))
    return h.hexdigest()[:12]


def _order_broken(records):
    """日期既不是从早到晚也不是从晚到早(排过序或筛选打乱过)。"""
    ds = [r.get('tx_date') or '' for r in records if r.get('tx_date')]
    if len(ds) < 10:
        return False
    up = sum(1 for a, b in zip(ds, ds[1:]) if b < a)
    down = sum(1 for a, b in zip(ds, ds[1:]) if b > a)
    return min(up, down) > max(2, len(ds) * 0.05)


def _style_counts(path, sheet, header_row):
    """xlsx 里数据区涂了底色 / 改了字体颜色的单元格数、批注数。读不了返回 None。"""
    if not path.lower().endswith(('.xlsx', '.xlsm')):
        return None
    try:
        if os.path.getsize(long_path(path)) > _STYLE_MAX:
            return None
        import openpyxl
        wb = openpyxl.load_workbook(long_path(path))
    except Exception:
        return None
    try:
        ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[0]
        fill = font = notes = 0
        start = int(header_row or 1) + 1
        for row in ws.iter_rows(min_row=start, max_row=start + _STYLE_ROWS):
            for c in row:
                if c.comment is not None:
                    notes += 1
                f = c.fill
                if f is not None and f.fill_type == 'solid' and _colored(f.fgColor, ('FFFFFF', '000000')):
                    fill += 1
                if c.font is not None and _colored(c.font.color, ('000000',)):
                    font += 1
        return fill, font, notes
    except Exception:
        return None
    finally:
        try:
            wb.close()
        except Exception:
            pass


def _colored(color, plain):
    if color is None:
        return False
    t = getattr(color, 'type', None)
    if t == 'rgb':
        v = color.rgb
        return isinstance(v, str) and v[-6:].upper() not in plain
    if t == 'theme':
        return color.theme not in (0, 1)
    if t == 'indexed':
        return color.indexed not in (8, 9, 64)
    return False


def _plain(records):
    """核查时自己加的列(核查结果、标注……)不算流水本身的内容。"""
    out = []
    for r in records:
        raw = r.get('raw')
        if isinstance(raw, dict) and any(_MARK_COL.search(str(k)) for k in raw):
            r = dict(r, raw={k: v for k, v in raw.items() if not _MARK_COL.search(str(k))})
        out.append(r)
    return out


def _covers(a, b):
    """b 的每一笔、每个字段都在 a 里(多出一个备注就不算)。a、b 是 find_groups 里的一份文件。"""
    from .flowcore import tx_merge as TM
    if a['light'] & b['light'] != b['light']:
        return False
    if a['records'] is b['records']:
        return True

    def by_acct(x):
        out = {}
        for r in _plain(x['records']):
            out.setdefault(fingerprint(r)[:2], []).append(r)
        return out
    fa, fb = by_acct(a), by_acct(b)
    return all(k in fa and TM.contains(fa[k], rows)[0] for k, rows in fb.items())


def _relation(a, b):
    """(两份重合的笔数, 关系):'副本' / 'a⊃b' / 'b⊃a' / None。

    内容完全一样才是副本;笔数少、每一笔每个字段都在另一份里的是节选。
    两份笔数一样、一份多出备注之类的:是两个平台各反馈的一份,都留着,流水合并时互相补。"""
    na, nb = a['rows'], b['rows']
    if min(na, nb) < MIN_ROWS:
        return 0, None
    inter = sum((a['light'] & b['light']).values())
    if na == nb:
        return inter, '副本' if _covers(a, b) and _covers(b, a) else None
    if na > nb:
        return inter, 'a⊃b' if _covers(a, b) else None
    return inter, 'b⊃a' if _covers(b, a) else None


def find_groups(files):
    """files: [{'path', 'name', 'records'(这份文件自己的全部交易), 'meta', 'tidied'?, 'same_bytes_as'?}]
    'same_bytes_as':字节完全相同的文件(记录用同一份)。
    返回 [{'original': {...}, 'members': [{'path', 'name', 'relation', 'same', 'rows', 'marks': [...]}]}]。"""
    info = []
    for f in files:
        fp = fingerprints(f['records'])
        ds = [k[2] for k in fp if k[2]]
        info.append(dict(f, fp=fp, light=Counter(k[:5] for k in fp.elements()), rows=sum(fp.values()), accts={k[0] for k in fp}, mtime=_mtime(f['path']),
                         span=(min(ds), max(ds)) if ds else ('', '')))
    n = len(info)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            if not (info[i]['accts'] & info[j]['accts']):
                continue
            (a0, a1), (b0, b1) = info[i]['span'], info[j]['span']
            if a0 and b0 and (a1 < b0 or b1 < a0):          # 时间段不挨着,不可能是同一份
                continue
            _, rel = _relation(info[i], info[j])
            if rel:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(info[i])
    out = []
    for g in groups.values():
        if len(g) < 2:
            continue
        _mark_group(g)
        g.sort(key=lambda x: (-x['rows'], len(x['marks']), not x.get('tidied'),
                              bool(_NAME_HINT.search(os.path.splitext(x['name'])[0])), x['mtime'], x['name']))
        orig = g[0]
        members = []
        for x in g[1:]:
            inter, rel = _relation(orig, x)
            if (x.get('same_bytes_as') or x['path']) == (orig.get('same_bytes_as') or orig['path']):
                kind = '副本(文件内容完全相同)'
            elif rel == '副本':
                kind = '副本'
            elif rel == 'a⊃b':
                kind = '节选'
            else:
                kind = '部分重复'
            members.append({'path': x['path'], 'name': x['name'], 'relation': kind, 'same': inter,
                            'rows': x['rows'], 'marks': x['marks']})
        out.append({'original': {'path': orig['path'], 'name': orig['name'], 'rows': orig['rows'],
                                 'marks': orig['marks']},
                    'members': members})
    out.sort(key=lambda d: d['original']['name'])
    return out


def _mtime(p):
    try:
        return os.path.getmtime(long_path(p))
    except OSError:
        return 0


def _mark_group(g):
    """同组里互相比:多出 / 少了的列、涂色、批注、顺序打乱、文件名字样。"""
    heads = [set(x['meta'].get('headers') or []) for x in g]
    common = set.intersection(*heads) if heads else set()
    union = set.union(*heads) if heads else set()
    styles = [None if x.get('same_bytes_as') else _style_counts(x['path'], x['meta'].get('sheet'),
                                                                  x['meta'].get('header_row')) for x in g]
    base = [s for s in styles if s is not None]
    # 有两份以上 xlsx 时互相比(银行导出本身带颜色的不算标记);只有一份 xlsx 时按 0 算
    low = tuple(min(s[i] for s in base) for i in range(3)) if len(base) > 1 else (0, 0, 0)
    for x, h, st in zip(g, heads, styles):
        m = []
        extra = sorted(h - common)
        if extra and len(h) > len(common):
            m.append('多出列:' + '、'.join(str(e) for e in extra[:5]) + (' 等' if len(extra) > 5 else ''))
        miss = sorted(union - h)
        if miss:
            m.append('少了列:' + '、'.join(str(e) for e in miss[:5]) + (' 等' if len(miss) > 5 else ''))
        if st is not None:
            fill, font, notes = st
            if fill > low[0] + 3:
                m.append(f'有 {fill - low[0]} 个单元格涂了底色')
            if font > low[1] + 3:
                m.append(f'有 {font - low[1]} 个单元格改了字体颜色')
            if notes > low[2]:
                m.append(f'有 {notes - low[2]} 条批注')
        if _order_broken(x['records']):
            m.append('交易顺序被打乱(排过序或筛选过)')
        if _NAME_HINT.search(os.path.splitext(x['name'])[0]):
            m.append('文件名带「' + _NAME_HINT.search(os.path.splitext(x['name'])[0]).group(0) + '」字样')
        x['marks'] = m


def describe(member, orig_name):
    """「文件情况」页的说明。"""
    t = f'与「{orig_name}」是同一份流水的{member["relation"]}'
    if member['relation'].startswith('节选'):
        t = f'是「{orig_name}」的节选({member["rows"]:,} 笔都在那份里)'
    elif member['relation'] == '部分重复':
        t = f'和「{orig_name}」同组的重复流水(相同 {member["same"]:,} 笔)'
    if member['marks']:
        t += ';' + ';'.join(member['marks'])
    return t + ';不再单独整理,金额不重复计算'


def write_sheet(wb, groups):
    from .flowcore import quick_tools as QT
    ws = wb.create_sheet('重复流水文件')
    ws.append(['组', '文件', '判断', '笔数', '与原件相同的笔数', '看出的标记 / 改动'])
    for i, g in enumerate(groups, 1):
        o = g['original']
        ws.append([i, o['name'], '原件(留着整理、出透视表)', o['rows'], '', ';'.join(o['marks'])])
        for m in g['members']:
            ws.append([i, m['name'], m['relation'], m['rows'], m['same'], ';'.join(m['marks'])])
    ws.append([])
    ws.append(['按交易内容比对(账号 + 日期 + 金额 + 余额 + 对方),不看文件名:每一笔、每个字段都相同的是副本,'
               '全部包含在另一份里的是节选;多出一个备注都不算,两份都留着、流水合并时互相补。金额本来就不会重复计算;副本 / 节选不再单独整理。'])
    ws.append(['原件按笔数最全、没做标记、按时间排列、已整理过、文件时间早挑出;判断不对的,'
               '把你要的那份留在「银行流水」、其余挪走即可。体检里可以一键把副本挪进「重复副本」子文件夹(不删除)。'])
    QT._style(ws, text_cols={2}, wrap_cols={2, 6}, max_width=70)


def move_copies(root, paths, log=print):
    """把副本 / 节选挪进同一个「银行流水」下的「重复副本」子文件夹,归档记录跟着更新。返回挪了几份。"""
    from .accounts import _ledger_moved
    n = 0
    for p in paths:
        if not os.path.isfile(long_path(p)):
            continue
        d = os.path.join(os.path.dirname(p), COPY_DIR)
        os.makedirs(long_path(d), exist_ok=True)
        stem, ext = os.path.splitext(os.path.basename(p))
        dst = os.path.join(d, stem + ext)
        k = 2
        while os.path.exists(long_path(dst)):
            dst = os.path.join(d, f'{stem}({k}){ext}')
            k += 1
        try:
            os.replace(long_path(p), long_path(dst))
        except OSError as e:
            log(f'  [提示] {os.path.basename(p)} 没挪动:{e}')
            continue
        rel = os.path.relpath(p, root).split(os.sep)
        _ledger_moved(os.path.join(root, rel[0]), p, dst)
        n += 1
    if n:
        log(f'重复的流水文件:{n} 份挪进了各自「银行流水/{COPY_DIR}」(没删除,要用时从那里拿)。')
    return n


def wrong_copies(person_dir):
    """以前按旧规则(98% 一样就算)挪进「重复副本」、其实多出字段或交易的流水 → [路径]。这些该放回去,合并时互相补。"""
    from . import accounts as A, parse_cache
    from .layout import flow_dir
    fd = os.path.join(flow_dir(person_dir))
    top = os.path.join(fd, COPY_DIR)
    if not os.path.isdir(long_path(top)):
        return []
    copies = [os.path.join(top, f) for f in sorted(os.listdir(long_path(top)))
              if f.lower().endswith(A.FLOW_EXTS) and not f.startswith(('~$', '.', *A.MADE))]
    files, seen = [], {}
    for p in A.flow_files(fd) + copies if copies else ():
        b = A._read(p)
        x = parse_cache.parse_flow(os.path.basename(p), b) if b is not None else None
        if x is None or not x.res or not x.res.records:
            continue
        h = hashlib.sha1(b).hexdigest()
        files.append({'path': p, 'name': os.path.basename(p), 'records': x.res.records, 'meta': x.res.meta, 'tidied': A._is_tidied_path(p),
                      'same_bytes_as': seen.get(h)})
        seen.setdefault(h, p)
    if not files:
        return []
    fine = {m['path'] for g in find_groups(files) for m in g['members'] + [g['original']]}
    return [f['path'] for f in files if f['path'] in copies and f['path'] not in fine and len(f['records']) >= MIN_ROWS]
