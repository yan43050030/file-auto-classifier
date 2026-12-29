# -*- coding: utf-8 -*-
"""银行流水目录里的「账户汇总」表和「流水整理」。

分类完成后,对本次有新银行反馈的人员 / 企业:
- 读 <人员>/银行流水/ 下全部文件(历次导入累计;不含疑似空值、不含本工具生成的文件),
  用 Case Intel 同一套流水识别(fac/flowcore)认出交易流水和开户信息;
- 生成《账户汇总_<人员>.xlsx》:每个账户一行(银行、卡号、起止、笔数、收支、交易量、
  当前余额……),最后是账户数和合计余额;
  只在开户信息 / 人民银行账户信息里出现、没调到流水的账户也列上,余额取开户信息里的;
- 可选:流水整理 —— 每份流水文件里加两个工作表(原工作表原样保留):
  「整理后流水」(列按 时间/金额/余额/对方… 排好、去掉空列)、「对手透视」
  (按对方户名 + 账号汇总转入转出次数金额、进出相抵;理财等往返标注),以及
  Excel 原生数据透视表「透视表」(数据在「透视数据」,字段可拖动,见 fac/pivot.py);
  xls / csv / 网页表格转成 xlsx(原内容放「原始流水」)。改动之前的原件按原路径
  移到 银行流水/流水原件/ 里留底(改名移动,不额外占空间)。

生成的文件不写进归档记录,也不会被当成反馈材料再次导入。
"""

import copy
import hashlib
import os
import re
import tempfile
from collections import Counter
from decimal import Decimal, InvalidOperation

from .util import long_path

SUMMARY_PREFIX = '账户汇总_'
BOOK_PREFIX = '流水总表_'            # 见 flow_book
MADE = (SUMMARY_PREFIX, BOOK_PREFIX)  # 本工具在「银行流水」里生成的表,不当流水读
TIDY_DIR = '流水整理版'          # V5.1 的整理版文件夹(旧结果,照样不读)
TIDY_SUFFIX = '_整理'
ORIG_DIR = '流水原件'            # 流水整理前的原件留底
UNCLS = '未分类'                 # 归档库里没认出是谁的文件:里面的流水也整理,但不写账户汇总表
GEN_SHEETS = ('整理后流水', '对手透视', '透视数据', '透视表')
DUP_KIND = '重复流水'           # 「文件情况」页里副本 / 节选的类型(不再整理)
COPY_DIR = '重复副本'           # 体检里挪副本去的子文件夹(不读、不整理)
_SKIP_DIRS = (TIDY_DIR, ORIG_DIR, COPY_DIR)


class Cancelled(Exception):
    """清洗过程中点了「取消」(在两份文件之间停下,正在写的文件不会写一半)。"""
FLOW_EXTS = ('.xlsx', '.xlsm', '.xls', '.csv', '.txt', '.htm', '.html', '.et', '.pdf')
_MAX_BYTES = 200 * 1024 * 1024


def is_generated(rel_path):
    """归档库里本工具生成 / 留底的文件(账户汇总表、流水整理版、流水原件)。"""
    parts = re.split(r'[\\/]+', os.path.normpath(rel_path))
    return any(d in parts[:-1] for d in _SKIP_DIRS) or parts[-1].startswith(MADE)


def _available():
    try:
        from .flowcore import quick_tools  # noqa: F401
        return True
    except Exception:
        return False


def flow_files(flow_dir):
    """银行流水目录下要读的文件(递归;跳过生成文件和 Office 临时文件)。"""
    out = []
    from .layout import walk
    for root, dirs, files in walk(flow_dir):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith('.'))
        for f in sorted(files):
            if f.startswith(('~$', '.', *MADE)):
                continue
            if f.lower().endswith(FLOW_EXTS):
                out.append(os.path.join(root, f))
    return out


def _read(path):
    try:
        if os.path.getsize(long_path(path)) > _MAX_BYTES:
            return None
        with open(long_path(path), 'rb') as fp:
            return fp.read()
    except OSError:
        return None


def _tidied_sheets(b):
    """xlsx 里本工具加的工作表名(「整理后流水」「对手透视」);不是 xlsx 或没有返回 []。"""
    if not b or b[:4] != b'PK\x03\x04':
        return []
    try:
        import io
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(b), read_only=True)
        try:
            return [n for n in wb.sheetnames if n.startswith(GEN_SHEETS)]
        finally:
            wb.close()
    except Exception:
        return []


def _sheet_parts(z, names):
    """这些工作表在压缩包里的文件(xl/worksheets/sheetN.xml)。"""
    import posixpath
    from xml.etree import ElementTree as ET
    ns = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
    rel = {r.get('Id'): r.get('Target') or '' for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
    out = set()
    for e in ET.fromstring(z.read('xl/workbook.xml')).iter():
        if e.tag.endswith('}sheet') and e.get('name') in names and rel.get(e.get(ns)):
            t = rel[e.get(ns)]
            out.add(t.lstrip('/') if t.startswith('/') else posixpath.normpath(posixpath.join('xl', t)))
    return out


_EMPTY_SHEET = b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>'


def without_pivots(b, empty=()):
    """去掉工作簿里的透视表定义再读:透视表带着一份全部数据的缓存,openpyxl 读它比读正文还慢。
    只用在反正要去掉透视表的地方(只读流水内容,或透视表要重做)。
    empty:这些工作表反正要删,内容换成空的,省得读一遍。"""
    import io
    import zipfile
    out = io.BytesIO()
    try:
        with zipfile.ZipFile(io.BytesIO(b)) as src, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as dst:
            blank = _sheet_parts(src, set(empty)) if empty else set()
            rels = {n.replace('worksheets/', 'worksheets/_rels/') + '.rels' for n in blank}
            for info in src.infolist():
                n = info.filename
                if n.startswith(('xl/pivotTables/', 'xl/pivotCache/')) or n in rels:
                    continue
                if n in blank:
                    dst.writestr(n, _EMPTY_SHEET)
                    continue
                x = src.read(n)
                if n == 'xl/workbook.xml':
                    x = re.sub(rb'<pivotCaches\b.*?</pivotCaches>', b'', x, flags=re.S)
                elif n.endswith('.rels'):
                    x = re.sub(rb'<Relationship\b[^>]*/pivot(?:Table|CacheDefinition)"[^>]*/>', b'', x)
                elif n == '[Content_Types].xml':
                    x = re.sub(rb'<Override\b[^>]*/xl/pivot[^>]*/>', b'', x)
                dst.writestr(n, x)
        return out.getvalue()
    except Exception:
        return b


def _strip_generated(b):
    """读流水前去掉本工具加的工作表,免得「整理后流水」被当成同一份流水再算一遍。"""
    gen = _tidied_sheets(b)
    if not gen:
        return b
    import io
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(without_pivots(b, gen)))
    for n in gen:
        del wb[n]
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def own_from_header(p):
    """对公账户明细常把账号、户名写在表头上面几行(「账号:1202…」)、另一张表或文件名里,表里没有本方账号列:
    补进识别结果,汇总表才有账号,人员往来也才认得出这个账户。"""
    from .own_account import fill_own
    if p.res:
        fill_own(p.res, p.filename)


class _ParsedView:
    """一份流水的识别结果(meta + 全部交易),给整理 / 透视表复用。"""
    __slots__ = ('meta', 'records', 'skipped')

    def __init__(self, meta, records, skipped=None):
        self.meta, self.records, self.skipped = meta, records, dict(skipped or {})


# ---------- 读流水 + 跨文件去重 ----------

def _rec_key(r):
    return (r.get('own_account') or '', r.get('_fx') or '', r['tx_date'], r.get('tx_time') or '',
            str(r['amount']), str(r.get('balance_after')), r.get('counterpart_account') or '',
            r.get('counterpart') or '')


def _card_accounts(parsed, opened):
    """{卡号: 账号}:开户登记、流水里同时写着账号和卡号的。一张卡对着几个账号(活期、定期、外币)的说不准,不要。"""
    pairs = {}
    rows = [(r.get('account_no'), r.get('card_no')) for recs in opened for r in recs or []]
    for p in parsed:
        if p.res:
            rows += [(o.get('account'), o.get('card')) for o in p.res.meta.get('own_accounts') or [] if not o.get('sub_of')]
            rows += {(r.get('own_account'), r.get('own_card')) for r in p.res.records if r.get('own_card')}
    accts = set()
    for a, c in rows:
        a, c = _norm_acct(a), _norm_acct(c)
        if a and c and a != c and '*' not in a + c:
            pairs.setdefault(c, set()).add(a)
            accts.add(a)
    return {c: next(iter(v)) for c, v in pairs.items() if len(v) == 1 and c not in accts}


def _unify_own(parsed, opened):
    """协查平台导出的写着账号 + 卡号,银行自己给的账单往往只写卡号:同一个账户,换成同一个账号再去重、汇总。
    只换 parsed 里的(新的记录),各文件自己的识别结果不动。"""
    to = _card_accounts(parsed, opened)
    if not to:
        return
    for p in parsed:
        if not p.res:
            continue
        own = p.res.meta.get('own_accounts') or []
        if not any(_norm_acct(o.get('account')) in to for o in own):
            continue
        new = []
        for o in own:
            a = to.get(_norm_acct(o.get('account')))
            new.append(dict(o, account=a, card=o.get('card') or o['account']) if a else o)
        recs = []
        for r in p.res.records:
            a = to.get(_norm_acct(r.get('own_account')))
            recs.append(dict(r, own_account=a, own_card=r.get('own_card') or r['own_account']) if a else r)
        p.res = copy.copy(p.res)
        p.res.meta, p.res.records = dict(p.res.meta, own_accounts=new), recs


def _cp_agree(a, b):
    """对方的写法不矛盾:都写了账号的要一样;都写了名字的要一样(「张*」和「张三」算一样)。"""
    x, y = _norm_acct(a.get('counterpart_account')), _norm_acct(b.get('counterpart_account'))
    if x and y and '*' not in x + y:
        return x == y
    from .fillin import _merge
    m, n = (re.sub(r'\s+', '', r.get('counterpart') or '') for r in (a, b))
    return not (m and n) or m == n or bool(_merge([m, n]))


def _bal_key(r):
    k, b = _fz_key(r), r.get('balance_after')
    if k is None or b is None or b == '':
        return None
    try:
        return k[:4] + (Decimal(str(b)).normalize(),)
    except InvalidOperation:
        return None


def _dedupe(parsed, fuzzy_out=None):
    """同一账户的流水分几次调取、时间段有重叠时,重叠部分只算一次。
    同一文件里完全相同的几笔照常保留(可能真有),后面的文件只去掉前面已经有过的。

    两道:
      1. 完全相同(账号、日期、时间、金额、余额、对方都一样)→ 后面文件里的去掉;
      2. 模糊:账号、日期、金额、对方相同,时间 / 余额一边空着或写法不同但不矛盾(比如一份时间到秒、
         一份只有日期;一份有余额列、一份没有)→ 也是同一笔,后面文件里的去掉,并记进 fuzzy_out
         (账户汇总「疑似重复」页逐笔列出两边的文件和行号,方便核对)。
         账号、日期、金额、交易后余额都一样,只是一份写了对方账号、一份只写了对方名字或没写的,也算。
    返回 {文件名: (去掉的笔数, 原笔数)}。"""
    seen = Counter()
    orig = {id(p): len(p.res.records) for p in parsed if p.res}
    for p in parsed:
        if not p.res:
            continue
        c = Counter()
        keep = []
        for r in p.res.records:
            if not r.get('own_account'):
                keep.append(r)
                continue
            k = _rec_key(r)
            c[k] += 1
            if c[k] > seen[k]:
                keep.append(r)
        for k, v in c.items():
            seen[k] = max(seen[k], v)
        p.res.records = keep

    # 第二道:模糊比对(只在不同文件之间;前面文件里每一笔最多抵掉后面文件里的一笔)
    pool = {}                               # 模糊键 → [(文件名, 记录, 已抵掉?)]
    by_bal = {}                             # (账号、日期、金额、余额) → 同上
    for p in parsed:
        if not p.res:
            continue
        keep, mine = [], []
        for r in p.res.records:
            k = _fz_key(r)
            if k is None:
                keep.append(r)
                continue
            hit = None
            for cand in pool.get(k, ()):
                if not cand[2] and cand[0] != p.filename and _fz_compatible(cand[1], r):
                    hit = cand
                    break
            if hit is None:
                hit = next((x for x in by_bal.get(_bal_key(r), ()) if not x[2] and x[0] != p.filename
                            and _fz_compatible(x[1], r) and _cp_agree(x[1], r)), None)
            if hit is None:
                keep.append(r)
                mine.append((k, r))
                continue
            hit[2] = True
            if fuzzy_out is not None:
                fuzzy_out.append({'kept_file': hit[0], 'kept_row': hit[1].get('row_no') or '',
                                  'file': p.filename, 'row': r.get('row_no') or '',
                                  'account': r.get('own_account') or '', 'date': r['tx_date'],
                                  'time': f"{hit[1].get('tx_time') or '-'} / {r.get('tx_time') or '-'}",
                                  'amount': r['amount'], 'counterpart': r.get('counterpart') or '',
                                  'cp_account': r.get('counterpart_account') or '',
                                  'balance': f"{_bal_s(hit[1])} / {_bal_s(r)}"})
        for k, r in mine:
            entry = [p.filename, r, False]
            pool.setdefault(k, []).append(entry)
            if _bal_key(r):
                by_bal.setdefault(_bal_key(r), []).append(entry)
        p.res.records = keep
    dropped = {}
    for p in parsed:
        if p.res and len(p.res.records) < orig[id(p)]:
            dropped[p.filename] = (orig[id(p)] - len(p.res.records), orig[id(p)])
    return dropped


def _norm_acct(a):
    from .flowcore import statement_parser as SP
    return SP._norm_acct(a or '')


def _fz_key(r):
    own = _norm_acct(r.get('own_account'))
    if not own:
        return None
    cp = _norm_acct(r.get('counterpart_account')) or re.sub(r'\s+', '', r.get('counterpart') or '')
    try:
        amt = Decimal(str(r['amount'])).normalize()
    except Exception:
        amt = str(r['amount'])
    return (own, r.get('_fx') or '', r['tx_date'], amt, cp)


def _digits(t):
    return re.sub(r'\D', '', t or '')


def _fz_compatible(a, b):
    """时间、余额不矛盾:一边空着可以;都有时,时间按较短的那个比(10:15 和 10:15:30 算一样),余额按数值比。"""
    ta, tb = _digits(a.get('tx_time')), _digits(b.get('tx_time'))
    if ta and tb:
        n = min(len(ta), len(tb))
        if ta[:n] != tb[:n]:
            return False
    ba, bb = a.get('balance_after'), b.get('balance_after')
    if ba is not None and bb is not None and str(ba) != '' and str(bb) != '':
        try:
            if Decimal(str(ba)) != Decimal(str(bb)):
                return False
        except Exception:
            if str(ba) != str(bb):
                return False
    return True


def _bal_s(r):
    v = r.get('balance_after')
    return '-' if v is None or v == '' else str(v)


def _inner_dups(records):
    """同一文件里完全相同的行有几组(银行分页导出、重复打印常见;也可能真有两笔一样的,只提示不删)。"""
    c = Counter(_rec_key(r) for r in records)
    groups = [v for v in c.values() if v > 1]
    return len(groups), sum(groups) - len(groups)


def _quality(meta, records):
    """一份流水的识别质量:余额对得上几笔、方向从哪来、认列来源。给「文件情况」页和数据包用。"""
    chk = meta.get('balance_check') or {}
    q = {'balance_ok': chk.get('consistent'), 'balance_checked': chk.get('checked'),
         'direction_source': meta.get('direction_source') or '',
         'direction_unsure': chk.get('direction_unsure') or 0,
         'mapping_source': {'auto': '自动', 'template': '模板', 'manual': '手动'}.get(
             meta.get('mapping_source') or 'auto', meta.get('mapping_source') or ''),
         'signature': meta.get('signature') or ''}
    q['inner_dup_groups'], q['inner_dup_rows'] = _inner_dups(records)
    q['pdf_image_pages'] = list(meta.get('pdf_image_pages') or [])
    n, ok = q['balance_checked'] or 0, q['balance_ok'] or 0
    q['doubtful'] = bool(n >= 5 and ok < n * 0.8 and not chk.get('gaps_between_days'))
    return q


def _pages_text(pages):
    """[1, 2, 3, 5] → '1-3、5'。"""
    out, i = [], 0
    while i < len(pages):
        j = i
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
            j += 1
        out.append(str(pages[i]) if i == j else f'{pages[i]}-{pages[j]}')
        i = j + 1
    return '、'.join(out)


# ---------- 开户信息 ----------

def _cny(cur):
    c = (cur or '').strip().upper()
    return c in ('', '人民币', 'CNY', 'RMB', '156', '人民币元', '本币')


def _dec(v):
    try:
        return Decimal(str(v).replace(',', ''))
    except (InvalidOperation, ValueError):
        return None


def _open_info(parsed_open, SP):
    """开户记录按账号 / 卡号合并:{归一账号: 记录}。同一账户有几条时优先有余额、日期新的。"""
    by = {}
    for fname, recs in parsed_open:
        for r in recs:
            nums = [SP._norm_acct(r.get(k) or '') for k in ('account_no', 'card_no')]
            nums = [n for n in nums if n and len(n.strip('*')) >= 6]
            if not nums:
                continue
            r = dict(r, _file=fname)
            cur = next((by[n] for n in nums if n in by), None)
            if cur is not None:
                better = (bool(r.get('balance')), r.get('last_tx_date') or '') > \
                         (bool(cur.get('balance')), cur.get('last_tx_date') or '')
                if better:
                    for k, v in cur.items():
                        r.setdefault(k, v)
                    cur = r
                else:
                    for k, v in r.items():
                        if v and not cur.get(k):
                            cur[k] = v
                r = cur
            for n in nums:
                by[n] = r
    uniq, seen = [], set()
    for r in by.values():
        if id(r) not in seen:
            seen.add(id(r))
            uniq.append(r)
    return uniq


# ---------- 汇总 ----------

# 「线下银行模板」「商业银行账户信息」:说的是渠道、统称,不是哪家银行
_NO_BANK = re.compile(r'(?:^|(?<=[【】_\s(（]))(?:线上|线下|网上|手机|商业)银行|银行业|银行数据')


def _bank_of(text):
    from .flowcore.bankname import canonical_bank
    try:
        return canonical_bank(_NO_BANK.sub(' ', text or '')) or ''
    except Exception:
        return ''


def summarize(paths, log=None, who_name='', step=None, cancel=None, person_dir=None):
    """读一组文件,返回汇总 dict:accounts(有流水的 + 仅开户信息的)、total、files。
    who_name:户名空着时补上的名字(文件都在此人文件夹里)。
    person_dir:人员文件夹(粗筛「生日转账」从这里取本人证号和户籍 / 家庭登记表里的家属)。"""
    from .flowcore import quick_tools as QT
    from .flowcore import statement_parser as SP

    parsed, opened, file_rows, flow_paths, dup_paths = [], [], [], [], []
    seen_digest = {}
    seen_path = {}
    same_bytes = {}                # 字节完全相同的文件 → 先读到的那份
    flow_digest = {}               # sha1 → 这份流水的识别结果(整理 / 透视表直接用,不再读一遍)
    by_path = {}
    for k, path in enumerate(paths):
        if cancel is not None and cancel.is_set():
            raise Cancelled
        name = os.path.basename(path)
        if step:
            step(f'读取流水:{name}', k, len(paths))
        b = _read(path)
        if b is None:
            file_rows.append({'file': name, 'ok': False, 'error': '读取失败或文件过大'})
            continue
        h = hashlib.sha1(b).hexdigest()
        if h in seen_digest:
            file_rows.append({'file': name, 'ok': False,
                              'error': f'与 {seen_digest[h]} 内容相同,未重复计算'})
            if h in flow_digest:
                dup_paths.append(path)        # 同样是流水:不重复计算,也不单独整理(见「重复流水文件」页)
                by_path[path] = flow_digest[h]
                same_bytes[path] = seen_path[h]
            continue
        seen_digest[h] = name
        seen_path[h] = path
        from . import parse_cache
        p = parse_cache.parse_flow(name, b, h)
        if p.res:
            own_from_header(p)
            parsed.append(p)
            lost = {k: v for k, v in (p.res.skipped or {}).items() if k in ('no_date', 'no_amount') and v}
            if lost and log:                 # 日期、金额写坏的行没算进去:说清楚是哪几行
                from .pivot import skipped_note
                log(f'  [提示] {name} 有 {sum(map(len, lost.values()))} 行没算进流水:{skipped_note(_ParsedView({}, [], lost))}。请看原表')
            flow_paths.append(path)
            # 跨文件去重会删掉这份里与别的文件重叠的交易;透视表要这份文件自己的全部交易,先留一份
            flow_digest[h] = by_path[path] = _ParsedView(p.res.meta, list(p.res.records), p.res.skipped)
            recs = p.res.meta.get('opening_records') or []
            if recs:
                opened.append((name, recs))
            continue
        recs = parse_cache.parse_opening(name, b, h)
        if recs:
            opened.append((name, recs))
            file_rows.append({'file': name, 'ok': True, 'kind': '开户信息', 'rows': len(recs)})
        else:
            why = p.error or ''
            if not why or '没认出' in why or '表头' in why:
                why = '不是流水表格(回函、说明、扫描件,或表头认不出)'
            file_rows.append({'file': name, 'ok': False, 'error': why})

    from .fillin import Facts, clean_acct
    facts = Facts()                # 各账号的户名、开户行:补空着的格子用
    for _n, recs in opened:
        facts.add_opening(recs)
    for p in parsed:
        facts.add_flow(p.res.meta, p.res.records)
    quality = {p.filename: _quality(p.res.meta, p.res.records) for p in parsed if p.res}
    dup_groups, copy_of, digests = _dup_groups(flow_paths + dup_paths, by_path, same_bytes, log)
    fuzzy = []
    _unify_own(parsed, [recs for _n, recs in opened])
    dropped = _dedupe(parsed, fuzzy)
    fz_n = Counter(x['file'] for x in fuzzy)
    r = QT.stats_from_parsed(parsed)
    for f in r['files']:
        f['kind'] = '交易流水'
        if dropped.get(f['file']):
            f['dup'], f['rows'] = dropped[f['file']]
            f['fuzzy_dup'] = fz_n.get(f['file'], 0)
        if f['file'] in quality:
            f['quality'] = quality[f['file']]
    for f in r['files'] + file_rows:
        if f['file'] in digests:
            f['digest'] = digests[f['file']]
        if f['file'] in copy_of:
            f['copy_of'] = copy_of[f['file']]
    for p_ in dup_paths:              # 字节相同的副本:「文件情况」页照样列出,写明是谁的副本
        nm = os.path.basename(p_)
        if nm in copy_of:
            for f in file_rows:
                if f['file'] == nm and not f['ok']:
                    f['ok'], f['kind'], f['rows'] = True, DUP_KIND, len(by_path[p_].records)
    files = r['files'] + file_rows

    accts = r['accounts']
    for a in accts:
        if not a['bank']:           # 流水里没写银行:看文件名(含【单位】前缀)
            a['bank'] = next((b for b in (_bank_of(f) for f in a['files']) if b), '')
        a['bank'] = _bank_of(a['bank']) or a['bank']
        if not a['name'] and who_name:
            a['name'] = who_name
        a['status'] = '有流水'
        a['balance'] = a['closing']
        a['balance_date'] = a['last'] if a['closing'] else ''
        a['balance_from'] = '流水最后一笔' if a['closing'] else ''
        a['open_balance'] = a['open_balance_date'] = a['account_status'] = ''

    index = {}
    for i, a in enumerate(accts):
        for n in (a['account'], a['card']):
            if n:
                index.setdefault(SP._norm_acct(n), i)

    for o in _open_info(opened, SP):
        nums = [SP._norm_acct(o.get(k) or '') for k in ('account_no', 'card_no')]
        hit = next((index[n] for n in nums if n in index), None)
        if hit is not None:
            a = accts[hit]
            a['open_balance'] = o.get('balance') or ''
            a['open_balance_date'] = o.get('last_tx_date') or ''
            a['account_status'] = o.get('account_status') or ''
            if not a['name'] and o.get('open_name'):
                a['name'] = o['open_name']
            if not a['balance'] and o.get('balance'):       # 流水里没有余额列
                a['balance'] = o['balance']
                a['balance_date'] = o.get('last_tx_date') or ''
                a['balance_from'] = '开户信息'
            if o['_file'] not in a['files']:
                a['files'].append(o['_file'])
            continue
        acc, card = (clean_acct(o.get(k))[0] if o.get(k) else '' for k in ('account_no', 'card_no'))
        if acc and card and SP._norm_acct(acc) == SP._norm_acct(card):
            card = ''
        cur = o.get('currency') or ''
        accts.append({
            'status': '未调取流水', 'name': o.get('open_name') or who_name,
            'bank': _bank_of(o.get('bank_name')) or _bank_of(o['_file']) or o.get('bank_name') or '',
            'account': acc, 'card': card, 'currency': '人民币' if _cny(cur) else cur,
            'first': '', 'last': '', 'count': '', 'in_count': '', 'in': '', 'out_count': '', 'out': '',
            'volume': '', 'net': '', 'opening': '', 'closing': '', 'max_balance': '', 'max_balance_at': '',
            'min_balance': '', 'cash_in': '', 'cash_out': '', 'self_in': '', 'self_out': '',
            'in_ext': '', 'out_ext': '', 'rt_in': '', 'rt_out': '', 'rt_detail': '',
            'raw_in': '', 'raw_out': '',
            'balance': o.get('balance') or '', 'balance_date': o.get('last_tx_date') or '',
            'balance_from': '开户信息' if o.get('balance') else '',
            'open_balance': o.get('balance') or '', 'open_balance_date': o.get('last_tx_date') or '',
            'account_status': o.get('account_status') or '', 'files': [o['_file']],
        })

    t = dict(r['total'])
    cny = [a for a in accts if _cny(a['currency'])]
    flow_bal = sum((_dec(a['balance']) for a in cny
                    if a['balance'] and a['balance_from'] == '流水最后一笔'), Decimal(0))
    open_bal = sum((_dec(a['balance']) for a in cny
                    if a['balance'] and a['balance_from'] == '开户信息'), Decimal(0))
    t.update({
        'accounts': len(cny),
        'with_flow': sum(1 for a in cny if a['status'] == '有流水'),
        'open_only': sum(1 for a in cny if a['status'] != '有流水'),
        'no_balance': sum(1 for a in cny if not a['balance']),
        'balance': f'{flow_bal + open_bal:.2f}', 'balance_flow': f'{flow_bal:.2f}',
        'balance_open': f'{open_bal:.2f}',
        'foreign': sum(1 for a in accts if not _cny(a['currency'])),
    })
    accts.sort(key=lambda a: (not _cny(a['currency']), a['status'] != '有流水',
                              a['bank'], a['account'] or a['card']))
    sus, sus_counts = [], {}
    try:
        from . import suspicious
        births, family = _birthdays(person_dir, who_name, opened, log)
        sus, sus_counts = suspicious.screen(
            parsed, [n for a in accts for n in (a['account'], a['card']) if n],
            [a['name'] for a in accts if a['name']] + ([who_name] if who_name else []),
            births=births, family=family)
    except Exception as e:          # 粗筛出错不影响汇总表本身
        if log:
            log(f'  [提示] 可疑交易粗筛出错,已跳过:{e}')
    by_month, by_cp = _month_and_cp(parsed, accts, who_name, facts, log)
    return {'accounts': accts, 'total': t, 'files': files, 'by_month': by_month, 'by_cp': by_cp, 'flow_paths': flow_paths, 'fuzzy_dups': fuzzy,
            'suspicious': sus, 'suspicious_counts': sus_counts,
            'parsed_by_path': by_path, 'facts': facts, 'opened': [recs for _n, recs in opened],
            'dup_paths': dup_paths, 'dup_groups': dup_groups,
            'tidy_paths': [p_ for p_ in flow_paths + dup_paths if os.path.basename(p_) not in copy_of],
            'between': r.get('between') or []}


def _month_and_cp(parsed, accts, who_name, facts, log=None):
    """此人全部流水(已去重)按月收支、按对手合计。"""
    from . import flow_tags as FT
    from .fillin import view
    try:
        label, recs = {}, []
        for a in accts:
            for n in (a['account'], a['card']):
                if n:
                    label.setdefault(FT.norm(n), f'{a["bank"]} {a["card"] or a["account"]}'.strip())
        for p in parsed:
            recs += [FT.of_record(r) for r in view(p.res, facts)[0].records if r.get('amount') is not None]
        recs.sort(key=lambda x: (x['date'], x['time']))
        FT.annotate(recs, [n for a in accts for n in (a['account'], a['card'])], [who_name] + [a['name'] for a in accts])
        return FT.by_month(recs), FT.by_counterpart(recs, lambda x: label.get(FT.norm(x['own'])) or x['own'])
    except Exception as e:          # 不影响汇总表本身
        if log:
            log(f'  [提示] 按月收支、对手合计没算出来:{e}')
        return [], []


def _dup_groups(paths, by_path, same_bytes, log=None):
    """同一个人的几份流水里,哪几份其实是同一份(副本 / 节选)。
    返回 (分组, {副本文件名: 原件文件名}, {文件名: 内容指纹})。出错不影响汇总。"""
    from . import dupfiles
    files, digests = [], {}
    for p_ in paths:
        v = by_path.get(p_)
        if v is None:
            continue
        digests[os.path.basename(p_)] = dupfiles.content_digest(dupfiles.fingerprints(v.records))
        if v.meta.get('pdf_image_pages'):
            continue                # 有扫描页没读进来:看到的只是一部分,不能说它是别人的副本 / 节选
        files.append({'path': p_, 'name': os.path.basename(p_), 'records': v.records, 'meta': v.meta,
                      'tidied': _is_tidied_path(p_), 'same_bytes_as': same_bytes.get(p_)})
    try:
        groups = dupfiles.find_groups(files) if len(files) > 1 else []
    except Exception as e:
        if log:
            log(f'  [提示] 重复流水文件比对出错,已跳过:{e}')
        groups = []
    copy_of = {}
    for g in groups:
        for m in g['members']:
            copy_of[m['name']] = dupfiles.describe(m, g['original']['name'])
    return groups, copy_of, digests


def _birthdays(person_dir, who_name, opened, log=None):
    """粗筛「生日转账」要的本人 / 家属生日和家属名单。拿不到就是空的,不影响别的。"""
    from . import suspicious
    ids, family = [], None
    if person_dir:
        try:
            from .info_extract import household
            h = household(person_dir, who_name)
            ids = list(h['self_ids'])
            family = h['family'] if h['family_known'] else None
        except Exception as e:
            if log:
                log(f'  [提示] 读家属登记表出错,生日转账不排除家属:{e}')
    for _n, recs in opened:              # 开户信息里户名是本人的证号
        for o in recs:
            pid = str(o.get('open_id') or '').strip().upper()
            if pid and (not who_name or (o.get('open_name') or '').strip() == who_name) and pid not in ids:
                ids.append(pid)
    label = f'本人{who_name}' if who_name else '本人'
    births = suspicious.birth_list(ids, label)
    for nm, pid in (family or []):
        births += suspicious.birth_list([pid], f'家属{nm}') if pid else []
    return births, family


COLS = [('status', '情况'), ('name', '户名'), ('bank', '银行'), ('account', '账号'), ('card', '卡号'),
        ('currency', '币种'), ('first', '起始日期'), ('last', '截止日期'), ('count', '笔数'),
        ('in', '收入金额'), ('out', '支出金额'), ('volume', '交易量(收+支)'), ('net', '净额(收-支)'),
        ('rt_out', '理财证券定期·转出'), ('rt_in', '理财证券定期·转回'),
        ('balance', '当前余额'), ('balance_date', '余额日期'), ('balance_from', '余额来源'),
        ('open_balance', '开户信息余额(对照)'), ('open_balance_date', '开户信息余额日期'),
        ('account_status', '账户状态'),
        ('opening', '期初余额'), ('max_balance', '最高余额'), ('max_balance_at', '最高余额时间'),
        ('min_balance', '最低余额'), ('cash_in', '存现金额'), ('cash_out', '取现金额'),
        ('in_ext', '剔除互转后收入'), ('out_ext', '剔除互转后支出'),
        ('rt_detail', '理财等往返明细'), ('raw_in', '原始流入(含往返)'), ('raw_out', '原始流出(含往返)')]
_MONEY = {'in', 'out', 'volume', 'net', 'balance', 'open_balance', 'opening', 'max_balance',
          'min_balance', 'cash_in', 'cash_out', 'in_ext', 'out_ext', 'rt_in', 'rt_out',
          'raw_in', 'raw_out'}


def _table_sheet(wb, title, head, rows, money, note):
    from openpyxl.styles import Font
    from .flowcore import quick_tools as QT
    ws = wb.create_sheet(title)
    ws.append(head)
    for r in rows:
        ws.append([QT._num(v) if j in money and v is not None else v for j, v in enumerate(r)])
    ref = f'A1:{ws.cell(1, len(head)).column_letter}{ws.max_row}'
    QT._style(ws, money_cols={j + 1 for j in money}, text_cols={head.index('对方账号') + 1} if '对方账号' in head else set(),
              max_width=40)
    ws.auto_filter.ref = ref
    ws.append([])
    ws.append([note])
    ws.cell(ws.max_row, 1).font = Font(color='808080')
    return ws


def write_xlsx(r, path, who=''):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from .flowcore import quick_tools as QT

    wb = Workbook()
    ws = wb.active
    ws.title = '账户汇总'
    ws.append(['序号'] + [t for _, t in COLS] + ['来源文件'])
    for i, a in enumerate(r['accounts'], 1):
        ws.append([i] + [QT._cell(a.get(k, ''), k in _MONEY) for k, _ in COLS] + ['、'.join(a['files'])])
    t = r['total']
    pos = {k: j + 2 for j, (k, _) in enumerate(COLS)}
    row = [''] * (len(COLS) + 2)
    row[0] = '合计'
    row[pos['status'] - 1] = '人民币'
    row[pos['bank'] - 1] = f'{t["accounts"]} 个账户'
    row[pos['account'] - 1] = f'有流水 {t["with_flow"]} 个,仅开户信息 {t["open_only"]} 个'
    row[pos['count'] - 1] = t['count']
    for k in ('in', 'out', 'volume', 'net', 'cash_in', 'cash_out', 'in_ext', 'out_ext',
              'rt_in', 'rt_out', 'raw_in', 'raw_out'):
        if t.get(k) not in (None, ''):
            row[pos[k] - 1] = QT._cell(t[k], True)
    row[pos['balance'] - 1] = QT._cell(t['balance'], True)
    row[pos['balance_date'] - 1] = '合计余额'
    ws.append([])
    ws.append(row)
    total_row = ws.max_row
    ws.append([])
    notes = [
        f'合计余额 {Decimal(t["balance"]):,.2f} 元 = 有流水账户的最后一笔余额 {Decimal(t["balance_flow"]):,.2f}'
        f' + 仅有开户信息账户的余额 {Decimal(t["balance_open"]):,.2f}'
        + (f';另有 {t["no_balance"]} 个账户查不到余额,未计入' if t['no_balance'] else '') + '。',
        '当前余额:有流水的取流水最后一笔交易后的余额(余额日期即最后交易日);'
        '只在开户信息 / 人民银行账户信息里出现、没调到流水的账户,取开户信息里的账户余额。',
        '开户信息余额(对照):开户信息里写的余额,与流水对不上时请核实调取时间段。',
        '同一账户分几次调取、时间段重叠的,重叠部分只算一次;内容完全相同的文件只算一次。',
        '收入、支出、交易量不含理财 / 基金 / 证券 / 定期的买入和赎回:同一笔钱反复买进去、赎回来,'
        '流水里每次都记一进一出,常买理财的卡会"流过"几亿元,实际还是那笔钱。这部分单列在「理财证券定期」两列'
        '(往返明细写明各类各多少),结息等实际收益照算;「原始流入 / 流出」是全部交易的合计,供对照。',
        '剔除互转:对方账号是本表另一个账户的收支不算(互转明细见「账户之间往来」页);'
        '外币账户单列,不计入人民币合计。',
        '本表由「文件自动分类工具」按银行流水目录里的文件自动生成,每次导入新反馈后重新生成,请勿在此表上手改。',
    ]
    if r.get('suspicious_counts'):
        n = sum(r['suspicious_counts'].values())
        notes.insert(0, f'可疑交易粗筛:{n} 笔(大额存取现、和不常往来个人的大额转账、节日前后给个人的转账、大额消费),'
                        f'见「可疑交易」页。')
    for n in notes:
        ws.append([n])
    money_cols = {pos[k] for k in _MONEY}
    QT._style(ws, header_row=1, money_cols=money_cols, text_cols={pos['account'], pos['card']},
              key_cols=pos['balance'])
    ws.column_dimensions['A'].width = 6           # 说明行写在 A 列,向右溢出显示即可
    bold = Font(bold=True)
    fill = PatternFill('solid', fgColor='FFF2CC')
    for c in ws[total_row]:
        c.font = bold
        c.fill = fill
    gray = Font(color='808080')
    for i, a in enumerate(r['accounts'], 2):
        if a['status'] != '有流水':
            for c in ws[i]:
                if c.column not in (pos['balance'],):
                    c.font = gray
    for rr in range(total_row + 2, ws.max_row + 1):
        ws.cell(rr, 1).font = gray
    ws.auto_filter.ref = f'A1:{ws.cell(1, ws.max_column).column_letter}{1 + len(r["accounts"])}'

    if r.get('suspicious_counts'):
        from . import suspicious
        suspicious.write_sheet(wb, r.get('suspicious') or [], r['suspicious_counts'], r['accounts'])

    from . import flow_tags as FT
    note = ('收入、支出不含理财证券定期的买进赎回和本人账户之间互转;几家银行、几个文件合在一起算,重叠的交易只算一次。')
    for title, head, rows, money, more in (
            ('按月收支', FT.MONTH_HEAD, r.get('by_month'), FT.MONTH_MONEY, '月末余额合计 = 各账户到这个月为止最后一笔的余额相加。'),
            ('对手合计', FT.CP_HEAD, r.get('by_cp'), FT.CP_MONEY, '同名的合在一起,不一定是同一个人,请看对方账号。')):
        if rows:
            _table_sheet(wb, title, head, rows, money, note + more)

    if r.get('between'):
        bw = wb.create_sheet('账户之间往来')
        bw.append(['付款人', '付款账户', '收款人', '收款账户', '笔数', '金额', '首次', '末次'])
        for x in r['between']:
            bw.append([x['from'], x['from_account'], x['to'], x['to_account'], x['count'],
                       QT._cell(x['amount'], True), x['first'], x['last']])
        bw.append([])
        bw.append(['表中所列账户之间谁转给谁:两边流水都有的同一笔(金额相同、3 天内)只算一次。'])
        QT._style(bw, money_cols={6}, text_cols={2, 4})

    if r.get('fuzzy_dups'):
        dw = wb.create_sheet('疑似重复')
        dw.append(['留下的(文件)', '行号', '没算的(文件)', '行号', '本方账号', '日期', '时间(两边)', '金额',
                   '对方户名', '对方账号', '余额(两边)'])
        for x in r['fuzzy_dups']:
            dw.append([x['kept_file'], x['kept_row'], x['file'], x['row'], x['account'], x['date'], x['time'],
                       QT._cell(x['amount'], True), x['counterpart'], x['cp_account'], x['balance']])
        dw.append([])
        dw.append(['两份流水里账号、日期、金额、对方都相同,时间 / 余额一边空着或精度不同但不矛盾(例如一份时间到秒、一份只有日期),'
                   '判为同一笔,只算一次(只在不同文件之间比)。如果其实是两笔不同的交易,请告知以便调整。'])
        QT._style(dw, money_cols={8}, text_cols={5, 10}, wrap_cols={1, 3})

    if r.get('dup_groups'):
        from . import dupfiles
        dupfiles.write_sheet(wb, r['dup_groups'])

    fs = wb.create_sheet('文件情况')
    fs.append(['文件', '类型', '结果', '余额对得上', '收支方向来自', '认列', '说明', '内容指纹'])
    for f in r['files']:
        if f['ok'] and f.get('copy_of'):
            fs.append([f['file'], DUP_KIND, f'{f["rows"]} 笔', '', '', '', f['copy_of'], f.get('digest', '')])
        elif f['ok']:
            if f.get('kind') == '开户信息':
                fs.append([f['file'], '开户信息', f'{f["rows"]} 条', '', '', '', ''])
            else:
                q = f.get('quality') or {}
                sk = ';'.join(f'{k} {v} 行' for k, v in (f.get('skipped') or {}).items())
                fz = f.get('fuzzy_dup') or 0
                note = [f.get('format') or '', sk and f'跳过 {sk}',
                        f.get('dup') and (f'与其他文件重叠 {f["dup"]} 笔,未重复计算'
                                          + (f'(其中 {fz} 笔是时间 / 余额写法不同的同一笔,见「疑似重复」页)'
                                             if fz else '')),
                        q.get('inner_dup_groups') and
                        f'文件里有 {q["inner_dup_groups"]} 组完全相同的行(多出 {q["inner_dup_rows"]} 笔),照常计入;'
                        '可能是银行分页导出重复,也可能真有几笔一样的,请核对',
                        q.get('direction_unsure') and f'{q["direction_unsure"]} 笔推断不出收支方向,暂按收入计',
                        q.get('doubtful') and '余额大多对不上,可能认错了列:在「流水查看」页选中这份流水的一笔,点「🛠 纠正认列」',
                        q.get('pdf_image_pages') and
                        f'PDF 第 {_pages_text(q["pdf_image_pages"])} 页是图片(扫描页),没有文字层,这几页的交易未计入'
                        ] + (f.get('warnings') or [])
                bal = (f'{q["balance_ok"]}/{q["balance_checked"]}' if q.get('balance_checked') else '')
                fs.append([f['file'], '交易流水', f'{f["rows"]} 笔', bal, q.get('direction_source') or '',
                           q.get('mapping_source') or '', ';'.join(x for x in note if x), f.get('digest', '')])
        else:
            fs.append([f['file'], '', '未计入', '', '', '', f['error']])
    QT._style(fs, wrap_cols={7}, max_width=90)
    tmp = path + '.tmp'
    wb.save(long_path(tmp))
    os.replace(long_path(tmp), long_path(path))


def build(person_dir, summary=True, tidy=False, flow_sub='银行流水', log=print, fill_name=True,
          progress=None, cancel=None):
    """为一个人员 / 企业文件夹生成(覆盖)账户汇总表,并按需做流水整理。
    flow_sub='' 时直接读 person_dir 本身(普通文件夹);fill_name=False 时户名不拿文件夹名补。
    返回 (汇总表路径或 None, 汇总 dict 或 None, 新整理的流水份数)。"""
    flow_dir = os.path.join(person_dir, flow_sub) if flow_sub else person_dir
    from .layout import holder_name
    who_name = holder_name(person_dir)
    who = who_name or os.path.basename(os.path.normpath(person_dir))
    out = os.path.join(flow_dir, f'{SUMMARY_PREFIX}{who}.xlsx')
    paths = flow_files(flow_dir)
    short = who_name or os.path.basename(os.path.normpath(person_dir))

    def step(what, k, n):
        if progress:
            progress(f'清洗银行流水 · {short} · {what}', k, n)
    r = summarize(paths, log, who_name if fill_name else '', step, cancel,
                  person_dir=person_dir if flow_sub else None) if paths else None
    n = 0
    if tidy and r:
        renamed = {}
        todo = r['tidy_paths']
        from .own_account import pairs_from_accounts
        pairs = pairs_from_accounts(r['accounts'])
        facts = r['facts']
        for k, fp in enumerate(todo):
            if cancel is not None and cancel.is_set():
                raise Cancelled
            pv = r.get('parsed_by_path', {}).get(fp)
            nrec = len(pv.records) if pv is not None else 0
            big = nrec >= 20000
            step(f'整理 {os.path.basename(fp)}({nrec:,} 笔' + (',较大,请稍候' if big else '') + ')',
                 k, len(todo))
            if big and log:
                log(f'  {short}:{os.path.basename(fp)} 有 {nrec:,} 笔,整理加透视表约需 '
                    f'{max(1, nrec // 40000)} 分钟,请稍候……')
            st, dst = tidy_file(fp, flow_dir, log=log, parsed=pv, pairs=pairs, facts=facts)
            if st == 'pivot':
                n += 1
            if st == 'new':
                n += 1
                if dst != fp:
                    renamed[os.path.basename(fp)] = os.path.basename(dst)
                    _ledger_moved(person_dir, fp, dst)
        if renamed:                     # xls / csv 转成了 xlsx:汇总表里写新文件名
            for a in r['accounts']:
                a['files'] = [renamed.get(f, f) for f in a['files']]
            for f in r['files']:
                f['file'] = renamed.get(f['file'], f['file'])
    if summary and r and r['accounts']:
        write_xlsx(r, out, who)
    else:
        if summary and os.path.isfile(long_path(out)):    # 流水都没了:旧汇总表不能留着误导
            try:
                os.remove(long_path(out))
            except OSError:
                pass
        out = None
    if r is None:
        return None, None, 0
    return out, r, n


def _ledger_moved(person_dir, old, new):
    """归档库里的流水从 xls / csv 转成了 xlsx:归档记录里记一笔"挪到新位置"。"""
    from .library import LEDGER_NAME, Library
    root = os.path.dirname(os.path.normpath(person_dir))
    if not os.path.isfile(os.path.join(root, LEDGER_NAME)):
        return
    try:
        lib = Library(root)
        rel_old = os.path.normcase(os.path.normpath(os.path.relpath(old, root)))
        rel_new = os.path.normpath(os.path.relpath(new, root))
        for rid, st in lib.current_files().items():
            if not st['gone'] and os.path.normcase(os.path.normpath(st['path'])) == rel_old:
                lib._append({'type': 'move', 'id': rid, 'path': rel_new,
                             'folder': rel_new.split(os.sep)[0]})
                break
    except Exception:
        pass


def tidy_file(path, flow_dir, log=None, parsed=None, pairs=None, facts=None):
    """流水整理,结果写回这份流水文件:原工作表原样保留,加「整理后流水」「对手透视」;
    xls / csv / 网页表格转成同名 .xlsx(原内容放「原始流水」)。
    动手之前,原件按原路径移到 流水原件/ 留底(改名移动,不额外占空间)。
    另加 Excel 原生数据透视表(「透视数据」+「透视表」,字段可拖动)。
    返回 (状态, 结果路径):'new' 新整理 / 'pivot' 之前整理过、这次补上透视表 /
    'kept' 早就整理过 / None 认不出流水表或失败。
    ('pivot' 也包括旧版透视表换成新版:按对手列收支笔数、金额、差额;以及给以前的整理页补上本方账号、卡号。)
    pairs:这个人已知的账户 [(银行, 账号, 卡号, 户名)],不给就从账户汇总表里读。
    facts:各账号已知的户名、开户行(fillin.Facts),用来补空着的格子。"""
    from . import fillin as FI
    from . import own_account as OA
    from . import pivot as PV
    from . import flow_templates as FT
    FT.install()                      # 整理页、对手透视也按本机认列模板认
    from .flowcore import quick_tools as QT
    from .util import unique_path
    b = _read(path)
    if b is None:
        return None, path
    name = os.path.basename(path)
    gen = _tidied_sheets(b)
    if gen:
        if any(n.startswith(PV.PIVOT_SHEET) for n in gen) and PV.pivot_is_current(b) and OA.is_current(b):
            from . import parse_cache
            if not facts or not OA._mark_of(b).endswith('?') or \
                    not OA.can_fill_more(b, parsed or parse_cache.parse_flow(name, b).res, facts):
                return 'kept', path
    if pairs is None:
        pairs = OA.pairs_from_summary(flow_dir)
    flow = _strip_generated(b) if gen else b
    if parsed is None:
        from . import parse_cache
        p = parse_cache.parse_flow(name, flow)
        own_from_header(p)
        parsed = p.res
    if gen:      # 5.3 整理过的补上透视表;5.4 / 5.5 的换成新版;5.13 及以前的整理页补本方账号、卡号
        return _upgrade_in_place(path, b, flow, name, parsed, pairs, log, facts)
    facts = facts or FI.Facts()
    seen = FI.view(parsed, facts)[0] if parsed is not None else None
    pivot_book, pv = PV.hook(b, name, _bank_of(name), parsed=seen, own_info=_own_info(pairs))
    st = {}

    def on_book(wb):
        OA.finish_book(wb, st.get('tables'), facts)
        pivot_book(wb)
        OA.mark(wb, OA.has_unknown(seen))
    try:
        body, _rep = QT.tidy_one(name, b, on_book=on_book,
                                 on_tables=OA.tables_hook(b, name, _bank_of(name), parsed, pairs, facts, st))
    except Exception as e:
        if log:
            log(f'  [提示] {name} 整理失败: {e}')
        return None, path
    if not body:
        return None, path
    if pv['added']:
        body = PV.clean_package(body, pv.get('records'))
    elif pv['error'] and log:
        log(f'  [提示] {name} 透视表没做出来(整理照常): {pv["error"]}')
    d = os.path.dirname(path)
    stem, ext = os.path.splitext(name)
    dst = path if ext.lower() == '.xlsx' else os.path.join(d, stem + '.xlsx')
    if dst != path and os.path.exists(long_path(dst)):
        dst = unique_path(d, stem + '.xlsx')
    rel = os.path.relpath(path, flow_dir)
    orig = os.path.join(flow_dir, ORIG_DIR, rel)
    tmp = dst + '.整理中.tmp'
    try:
        with open(long_path(tmp), 'wb') as fp:
            fp.write(body)
        os.makedirs(long_path(os.path.dirname(orig)), exist_ok=True)
        if os.path.exists(long_path(orig)):
            orig = unique_path(os.path.dirname(orig), os.path.basename(orig))
        os.replace(long_path(path), long_path(orig))          # 原件留底
        try:
            os.replace(long_path(tmp), long_path(dst))
        except OSError:
            os.replace(long_path(orig), long_path(path))      # 写不进去:原件放回原处
            raise
    except OSError as e:
        try:
            os.remove(long_path(tmp))
        except OSError:
            pass
        if log:
            log(f'  [提示] {name} 整理结果没写进去(文件是否正在 Excel 里打开?): {e}')
        return None, path
    return 'new', dst


def _own_info(pairs):
    return [n for p in pairs or () for n in p[1:3] if n], [p[3] for p in pairs or () if p[3]]


def _upgrade_in_place(path, b, flow, name, parsed, pairs, log=None, facts=None):
    """已经整理过(有「整理后流水」)的流水:整理页补本方账号、卡号,透视表补上或换成新版,其余不动。
    原件早在第一次整理时留底在 流水原件/ 里。"""
    from . import fillin as FI
    from . import own_account as OA
    from . import pivot as PV
    facts = facts or FI.Facts()
    seen = FI.view(parsed, facts)[0] if parsed is not None else None

    def add_own(wb):
        OA.add_to_book(wb, flow, name, _bank_of(name), parsed, pairs, facts)
        OA.mark(wb, OA.has_unknown(seen))
    try:
        redo = not OA.is_current(b) or OA.can_fill_more(b, parsed, facts)
        body = PV.add_pivot_to_bytes(b, flow, name, _bank_of(name), res=seen, before=add_own if redo else None,
                                     own_info=_own_info(pairs))
    except Exception as e:
        if log:
            log(f'  [提示] {name} 升级整理页 / 透视表没做成: {e}')
        return None, path
    if not body:
        return 'kept', path
    tmp = path + '.整理中.tmp'
    try:
        with open(long_path(tmp), 'wb') as fp:
            fp.write(body)
        os.replace(long_path(tmp), long_path(path))
    except OSError as e:
        try:
            os.remove(long_path(tmp))
        except OSError:
            pass
        if log:
            log(f'  [提示] {name} 升级后的内容没写进去(文件是否正在 Excel 里打开?): {e}')
        return None, path
    return 'pivot', path


# ---------- 对已经分好的文件夹单独生成 ----------

FLOW_SUB = '银行流水'


def plan_folder(path):
    """看选中的是什么文件夹,返回 (类型, [(人员文件夹, flow_sub, fill_name)])。
    类型:'library' 归档库(下面各人有「银行流水」)/ 'person' 某个人 / 'plain' 普通文件夹。"""
    path = os.path.normpath(path)
    from . import layout
    if layout.in_place(path):
        return 'library', [(d, layout.flow_sub(d), bool(layout.holder_name(d))) for d in layout.people(path)]
    if layout.in_place(os.path.dirname(path)) and layout.flow_sub(path) == '':
        return 'person', [(path, '', bool(layout.holder_name(path)))]
    if os.path.basename(path) == FLOW_SUB:              # 直接选了某人的「银行流水」
        return 'person', [(os.path.dirname(path), FLOW_SUB, True)]
    if os.path.isdir(long_path(os.path.join(path, FLOW_SUB))):
        return 'person', [(path, FLOW_SUB, True)]
    people = []
    try:
        names = sorted(os.listdir(long_path(path)))
    except OSError:
        names = []
    for n in names:
        sub = os.path.join(path, n)
        if not n.startswith('.') and os.path.isdir(long_path(os.path.join(sub, FLOW_SUB))):
            people.append((sub, FLOW_SUB, True))
    from .library import LEDGER_NAME
    if people or os.path.isfile(long_path(os.path.join(path, LEDGER_NAME))):
        unc = os.path.join(path, UNCLS)
        if flow_files(unc) if os.path.isdir(long_path(unc)) else False:
            people.append((unc, '', False))  # 未分类里的流水:只整理(没认出是谁,不写账户汇总表)
        return 'library', people             # 归档库(哪怕还没有银行流水)不能当普通文件夹整个读
    return 'plain', [(path, '', False)]


def _uncls_dirs(items):
    return {pdir for pdir, sub, _f in items if not sub and os.path.basename(os.path.normpath(pdir)) == UNCLS}


def run_on_folder(path, summary=True, tidy=True, log=print, progress=None, cancel=None, workers=None,
                  monitor=None):
    """对已经分类好的文件夹补做账户汇总 / 流水整理(不写归档记录;整理时原件留底在「流水原件」)。
    返回 {'kind', 'people', 'summaries': [...], 'tidied', 'no_flow': [...], 'failed': [...],
          'cancelled'}。"""
    kind, items = plan_folder(path)
    res = {'kind': kind, 'people': len(items), 'summaries': [], 'tidied': 0,
           'no_flow': [], 'failed': [], 'cancelled': False}
    if not _available():
        log('缺少流水识别组件(pandas),无法生成账户汇总表 / 流水整理版。')
        res['failed'].append(path)
        return res
    what = '、'.join(x for x, on in (('账户汇总表', summary), ('流水整理', tidy)) if on)
    unc = _uncls_dirs(items)
    if not tidy:
        items = [it for it in items if it[0] not in unc]     # 只做汇总表时,未分类不用读
        unc = set()
    n_people = len(items) - len(unc)
    res['people'] = n_people
    desc = {'library': f'归档库,共 {n_people} 个人员/企业有「银行流水」'
                       + (',另有「未分类」里的流水(只整理,不写账户汇总表)' if unc else ''),
            'person': '单个人员/企业', 'plain': '普通文件夹(里面的流水当作同一个对象汇总)'}[kind]
    log(f'生成{what}:{path}\n  识别为{desc}')
    try:
        got = clean_many(items, summary=summary, tidy=tidy, log=log, progress=progress,
                         cancel=cancel, workers=workers, monitor=monitor, no_summary=unc)
    except Cancelled:
        res['cancelled'] = True
        log('已取消。已清洗的保留,没做完的流水没有改动。')
        return res
    if tidy:
        res['pending'] = record_pending(pending_root(path), items, got)
    for pdir, _sub, _fill in items:
        g = got[pdir]
        who = os.path.basename(pdir)
        res['tidied'] += g['tidied']
        res.setdefault('skipped', []).extend(fp for fp, *_ in g['skipped'])
        if g['error']:
            res['failed'].append(who)
        elif not g['r'] or not (g['r']['accounts'] or g['r']['flow_paths']):
            res['no_flow'].append(who)
            log(f'  {who}: 没有认出流水或开户信息')
        if g['out']:
            res['summaries'].append(g['out'])
    log(f'完成:账户汇总表 {len(res["summaries"])} 份' + (f',新整理流水 {res["tidied"]} 份' if tidy else '')
        + (f';{len(res["no_flow"])} 个没认出流水' if res['no_flow'] else '')
        + (f';{len(res["failed"])} 个失败' if res['failed'] else '') + '。'
        + (f'\n待整理清单里有 {res["pending"]} 份大流水,以后点「🏦 清洗银行流水」旁的小箭头 →'
           f'「整理上次跳过的大流水」接着整理。' if res.get('pending') else ''))
    return res


# ---------- 并行清洗:多份流水同时处理,大流水不挡住其他的 ----------

def _avail_ram():
    """当前可用物理内存(字节);拿不到时按 4 GB 算。"""
    try:
        if os.name == 'nt':
            import ctypes

            class _MS(ctypes.Structure):
                _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                            ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                            ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                            ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                            ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
            m = _MS()
            m.dwLength = ctypes.sizeof(_MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.ullAvailPhys)
        return os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    except Exception:
        return 4 << 30


def auto_workers():
    """同时清洗几份:CPU 核数 - 1,最多 4。"""
    return max(1, min(4, (os.cpu_count() or 2) - 1))


def _fsize(p):
    try:
        return os.path.getsize(long_path(p))
    except OSError:
        return 0


# 内存估算:整理时整份工作簿要读进内存,实测 5 MB 的 xlsx(5 万笔)峰值约 1.6 GB
def _tidy_cost(size):
    return max(200 << 20, size * 330)


def _summary_cost(size):
    return max(150 << 20, size * 60)


def _job_summary(person_dir, flow_sub, fill_name, summary):
    """(在工作进程里)读一个人的全部流水,写账户汇总表。返回 (汇总表路径, 精简汇总, 待整理清单, 日志)。"""
    logs = []
    flow_dir = os.path.join(person_dir, flow_sub) if flow_sub else person_dir
    from .layout import holder_name
    who_name = holder_name(person_dir)
    who = who_name or os.path.basename(os.path.normpath(person_dir))
    out = os.path.join(flow_dir, f'{SUMMARY_PREFIX}{who}.xlsx')
    paths = flow_files(flow_dir)
    r = summarize(paths, logs.append, who_name if fill_name else '',
                  person_dir=person_dir if flow_sub else None) if paths else None
    if summary and r and r['accounts']:
        write_xlsx(r, out, who)
    else:
        if summary and os.path.isfile(long_path(out)):
            try:
                os.remove(long_path(out))
            except OSError:
                pass
        out = None
    if r is None:
        return None, None, [], logs
    pv = r.get('parsed_by_path', {})
    jobs = [(fp, len(pv[fp].records) if fp in pv else 0, _fsize(fp))
            for fp in r['tidy_paths']]
    light = {k: r[k] for k in ('accounts', 'total', 'files', 'between', 'flow_paths', 'fuzzy_dups', 'dup_groups', 'by_month', 'by_cp')
             if k in r}
    light['facts'] = r['facts'].data
    return out, light, jobs, logs


def _job_tidy(path, flow_dir, facts=''):
    """(在工作进程里)整理一份流水。返回 (状态, 结果路径, 日志)。"""
    logs = []
    from .fillin import Facts
    st, dst = tidy_file(path, flow_dir, log=logs.append, facts=Facts.load(facts))
    return st, dst, logs


# ---------- 大流水:预估时间、可跳过 ----------

BIG_ROWS = 20000                 # 这么多笔以上(或文件 3 MB 以上)算大流水:单独进程整理,可跳过
BIG_SIZE = 3 << 20


def _is_big(nrec, size):
    return nrec >= BIG_ROWS or size >= BIG_SIZE


class FlowMonitor:
    """大流水的清洗进度(给界面看、让人选跳过)。清洗线程和界面线程都会用,内部加锁。

    每份大流水:人员、文件、笔数、预计用时、状态(等待 / 进行中 / 完成 / 已跳过 / 失败)、已用时间。
    预计用时按笔数估(每笔约 1.5 毫秒 + 几秒启动),做完一份就按这台电脑实际的速度校准。"""

    def __init__(self):
        import threading
        self._lock = threading.Lock()
        self._jobs = {}               # 路径 → dict
        self._order = []
        self._skip = set()
        self.per_row = 0.0015         # 秒 / 笔,随实际速度校准
        self.workers = 1
        self.version = 0
        self.defer_all = False        # 大流水先搁置:新来的大流水一律跳过(记进待整理清单)

    def estimate(self, nrec):
        return 4 + nrec * self.per_row

    def add(self, path, person, nrec, size):
        import time
        with self._lock:
            self._jobs[path] = {'path': path, 'person': person, 'file': os.path.basename(path),
                                'rows': nrec, 'size': size, 'status': '等待', 'start': None,
                                'end': None, 'added': time.time()}
            self._order.append(path)
            if self.defer_all:
                self._skip.add(path)
            self.version += 1

    def set(self, path, status):
        import time
        with self._lock:
            j = self._jobs.get(path)
            if not j:
                return
            j['status'] = status
            if status == '进行中':
                j['start'] = time.time()
            elif status in ('完成', '已跳过', '失败') and j['end'] is None:
                j['end'] = time.time()
                if status == '完成' and j['start'] and j['rows'] >= 5000:
                    actual = (j['end'] - j['start']) / j['rows']
                    self.per_row = 0.5 * self.per_row + 0.5 * actual
            self.version += 1

    def request_skip(self, paths):
        with self._lock:
            for p in paths:
                j = self._jobs.get(p)
                if j and j['status'] in ('等待', '进行中'):
                    self._skip.add(p)
                    j['status'] = '跳过中' if j['status'] == '进行中' else j['status']
            self.version += 1

    def defer_all_now(self):
        """界面点「大流水先搁置」:正在等 / 正在整理的都跳过,之后再来的也跳过。返回这次跳过几份。"""
        with self._lock:
            self.defer_all = True
            n = 0
            for p, j in self._jobs.items():
                if j['status'] in ('等待', '进行中'):
                    self._skip.add(p)
                    if j['status'] == '进行中':
                        j['status'] = '跳过中'
                    n += 1
            self.version += 1
            return n

    def take_skips(self):
        with self._lock:
            s, self._skip = self._skip, set()
            return s

    def snapshot(self):
        """[(路径, 人员, 文件, 笔数, 预计秒, 状态, 已用秒)] 和 剩余总预计秒。"""
        import time
        with self._lock:
            rows, left = [], 0.0
            now = time.time()
            for p in self._order:
                j = self._jobs[p]
                est = self.estimate(j['rows'])
                used = ((j['end'] or now) - j['start']) if j['start'] else 0.0
                rows.append((p, j['person'], j['file'], j['rows'], est, j['status'], used))
                if j['status'] in ('等待', '进行中', '跳过中'):
                    left += max(est - used, 2.0)
            return rows, left / max(1, self.workers)

    def has_jobs(self):
        with self._lock:
            return bool(self._order)


def recover_tidy(path, flow_dir):
    """整理到一半被停下(跳过正在做的大流水):清掉半成品;原件已挪进「流水原件」而新文件没写成的,放回原处。
    返回 True 表示已经整理完成(停得太晚,结果已写好)。"""
    d = os.path.dirname(path)
    stem, ext = os.path.splitext(os.path.basename(path))
    dst = path if ext.lower() == '.xlsx' else os.path.join(d, stem + '.xlsx')
    try:
        os.remove(long_path(dst + '.整理中.tmp'))
    except OSError:
        pass
    orig = os.path.join(flow_dir, ORIG_DIR, os.path.relpath(path, flow_dir))
    done = os.path.exists(long_path(dst)) and bool(_tidied_sheets(_read(dst) or b''))
    if done:
        return True
    if not os.path.exists(long_path(path)) and os.path.exists(long_path(orig)):
        os.replace(long_path(orig), long_path(path))
    return False


PROBE_SECS = 120                 # 工作进程多久没报到算开不起来(第一次启动 exe 要解包,安全软件还要扫描)
JOB_TIMEOUT = 30 * 60            # 一份最少等这么久;再大的流水按大小 / 笔数放宽,超过就停下记入待整理
TIMEOUT_EST_FACTOR = 4           # 大流水:预计用时的几倍
TIMEOUT_SEC_PER_MB = 120         # 每 MB 再放宽多少秒


def _probe():
    return os.getpid()


def _proc_tidy(conn, path, flow_dir, facts=''):
    """(单独进程里)整理一份大流水,结果从管道送回。"""
    try:
        conn.send(('start', os.getpid()))
        conn.send(('ok', _job_tidy(path, flow_dir, facts)))
    except Exception as e:  # noqa: BLE001
        conn.send(('err', str(e)[:200]))
    finally:
        conn.close()


def clean_many(items, summary=True, tidy=True, log=print, progress=None, cancel=None, workers=None,
               monitor=None, only=None, no_summary=()):
    """多个人员 / 企业的银行流水一起清洗。items:[(人员文件夹, 'banks子目录' 或 '', 户名可补)]。

    - 先给每个人写账户汇总表(小的人先做),再整理各份流水:小文件先整理,几份同时进行;
    - 大流水(2 万笔以上或 3 MB 以上)各用单独的进程整理,预估用时记在 monitor 里,
      界面可以选跳过(还没开始的不做;正在做的停下来,文件恢复原样);
    - 同时做几份看 CPU 核数(最多 4),并按可用内存控制(大流水整理时 5 万笔约 1.6 GB);
    - 取消:不再开始新的,正在做的做完为止(不会写一半)。
    - only:只整理这些流水(路径集合),用于「整理上次跳过的大流水」。
    - no_summary:这些文件夹只整理流水、不写账户汇总表(「未分类」:里面的流水不是同一个人的)。
    返回 {人员文件夹: {'out', 'r', 'tidied', 'skipped', 'done', 'failed_tidy', 'error'}};
    skipped / failed_tidy 是 [(路径, 笔数, 大小)],done 是整理好(或早已整理)的路径。取消时抛 Cancelled。"""
    import heapq
    import time
    workers = workers or auto_workers()
    monitor = monitor or FlowMonitor()
    monitor.workers = workers
    results = {pdir: {'out': None, 'r': None, 'tidied': 0, 'skipped': [], 'done': [], 'failed_tidy': [],
                      'error': ''} for pdir, _s, _f in items}
    only = {os.path.normcase(os.path.normpath(x)) for x in only} if only is not None else None
    no_summary = set(no_summary or ())
    job_info = {}                            # 路径 → (笔数, 大小)
    flow_dir_of = {pdir: (os.path.join(pdir, sub) if sub else pdir) for pdir, sub, _f in items}
    item_of = {it[0]: it for it in items}
    renamed = {pdir: {} for pdir, _s, _f in items}
    pending_tidy = {pdir: 0 for pdir, _s, _f in items}
    tidy_heap = []                           # (大小, 序号, 人员, 路径, 笔数)
    seq = [0]
    sizes = {it[0]: sum(_fsize(f) for f in flow_files(flow_dir_of[it[0]])) for it in items}
    sum_queue = [(it, sizes[it[0]]) for it in sorted(items, key=lambda it: sizes[it[0]])]
    total_jobs = [len(items)]
    done = [0]
    budget = max(1 << 30, int(_avail_ram() * 0.6))
    running = {}                             # 句柄 → (种类, 键, 说明, 估算内存);句柄是 future 或 (进程, 管道)
    started = {}                             # 句柄 → 开始时间(看有没有卡住、给界面显示已用多久)

    from .fillin import Facts
    facts, facts_file = Facts(), ['']        # 全部账户汇总做完,才有完整的「账号 → 户名」,这时才开始整理

    def facts_path():
        if not facts_file[0]:
            for pairs in _other_accounts(items):
                facts.add_accounts(pairs)
            fd, facts_file[0] = tempfile.mkstemp(prefix='fac_facts_', suffix='.json')
            os.close(fd)
            facts.save(facts_file[0])
        return facts_file[0]

    def short(pdir):
        return os.path.basename(os.path.normpath(pdir))

    def report():
        if progress:
            t0 = time.time()
            parts = []
            for h, x in list(running.items())[:3]:
                el = t0 - started.get(h, t0)
                parts.append(x[2] + (f'(已用 {_fmt_secs(el)})' if el >= 60 else ''))
            now = '、'.join(parts)
            left = ''
            if monitor.has_jobs():
                _rows, secs = monitor.snapshot()
                if secs >= 20:
                    left = f' · 大流水预计还需约 {_fmt_secs(secs)}'
            progress(f'清洗银行流水:已完成 {done[0]}/{total_jobs[0]} 项' + (f' · 正在处理 {now}' if now else '') + left,
                     done[0], max(1, total_jobs[0]))

    def on_summary(pdir, out, light, jobs, logs):
        for m in logs:
            log(m)
        if light:
            facts.merge(light.pop('facts', None))
        results[pdir]['out'], results[pdir]['r'] = out, light
        if light and pdir in no_summary:
            log(f'  {short(pdir)}:认出 {len(light.get("flow_paths") or [])} 份流水(没认出是谁,只整理,不写账户汇总表)')
        elif light:
            t = light['total']
            bad = sum(1 for f in light['files'] if not f['ok'])
            log(f'  {short(pdir)}: {t["accounts"]} 个账户(有流水 {t["with_flow"]} 个),'
                f'合计余额 {float(t["balance"]):,.2f} 元'
                + (f';{bad} 个文件不是流水表格,未计入' if bad else ''))
        if tidy:
            for fp, nrec, size in jobs:
                if only is not None and os.path.normcase(os.path.normpath(fp)) not in only:
                    continue
                job_info[fp] = (nrec, size)
                seq[0] += 1
                heapq.heappush(tidy_heap, (size, seq[0], pdir, fp, nrec))
                pending_tidy[pdir] += 1
                total_jobs[0] += 1
                if _is_big(nrec, size):
                    monitor.add(fp, short(pdir), nrec, size)
                    log(f'  {short(pdir)}:{os.path.basename(fp)} 有 {nrec:,} 笔,较大,预计整理约 '
                        f'{_fmt_secs(monitor.estimate(nrec))};在后台做,其他流水照常先做,不想等可以跳过')

    def finish_tidy(pdir, fp, st, dst, logs):
        for m in logs:
            log(m)
        if st in ('new', 'pivot'):
            results[pdir]['tidied'] += 1
            if dst != fp:
                renamed[pdir][os.path.basename(fp)] = os.path.basename(dst)
                _ledger_moved(pdir, fp, dst)
        if st:
            results[pdir]['done'].append(fp)
        elif _is_big(*job_info.get(fp, (0, 0))):
            results[pdir]['failed_tidy'].append((fp, *job_info.get(fp, (0, 0))))
        monitor.set(fp, '完成' if st else '失败')
        close_person(pdir)

    def skipped_tidy(pdir, fp, why):
        results[pdir]['skipped'].append((fp, *job_info.get(fp, (0, 0))))
        monitor.set(fp, '已跳过')
        log(f'  跳过整理:{os.path.basename(fp)}({why};账户汇总照常算进去。已记入待整理清单,'
            f'以后点「🏦 清洗银行流水」旁的小箭头 →「整理上次跳过的大流水」即可)')
        close_person(pdir)

    def close_person(pdir):
        pending_tidy[pdir] -= 1
        if pending_tidy[pdir] == 0 and renamed[pdir] and results[pdir]['out'] and results[pdir]['r']:
            _rewrite_summary_names(results[pdir]['out'], results[pdir]['r'], renamed[pdir])

    def drop_skipped_waiting(skips):
        """还没开始的大流水:从队列里拿掉。"""
        keep = []
        for job in tidy_heap:
            if job[3] in skips:
                done[0] += 1
                skipped_tidy(job[2], job[3], '你选了跳过')
            else:
                keep.append(job)
        tidy_heap[:] = keep
        heapq.heapify(tidy_heap)

    def run_inline():
        """一份一份做(只开 1 个,或开不了工作进程时)。大流水只能跳过还没开始的。"""
        while sum_queue or tidy_heap:
            if cancel is not None and cancel.is_set():
                raise Cancelled
            drop_skipped_waiting(monitor.take_skips())
            if sum_queue:
                (pdir, sub, fill), _sz = sum_queue.pop(0)
                h = object()
                running[h] = ('s', pdir, f'{short(pdir)} 账户汇总', 0)
                started[h] = time.time()
                report()
                try:
                    on_summary(pdir, *_job_summary(pdir, sub, fill, summary and pdir not in no_summary))
                except Exception as e:
                    results[pdir]['error'] = str(e)[:200]
                    log(f'  [提示] {short(pdir)} 的账户汇总生成失败: {e}')
            elif tidy_heap:
                _sz, _n, pdir, fp, nrec = heapq.heappop(tidy_heap)
                h = object()
                running[h] = ('t', (pdir, fp), f'{short(pdir)} · {os.path.basename(fp)}({nrec:,} 笔)', 0)
                started[h] = time.time()
                monitor.set(fp, '进行中')
                report()
                try:
                    finish_tidy(pdir, fp, *_job_tidy(fp, flow_dir_of[pdir], facts_path()))
                except Exception as e:
                    monitor.set(fp, '失败')
                    close_person(pdir)
                    log(f'  [提示] {os.path.basename(fp)} 整理失败: {e}')
            running.clear()
            started.clear()
            done[0] += 1
        report()

    if workers <= 1:
        try:
            run_inline()
        finally:
            _forget(facts_file[0])
        return results

    import concurrent.futures as cf
    import multiprocessing as mp
    ctx = mp.get_context('spawn')
    used = 0
    stopping = False
    pool = None
    big_ok = set()                           # 已经报到的大流水进程

    class _NoProc(Exception):
        """这台电脑上工作进程开不起来(或开起来不干活,多半是安全软件拦了)。"""

    def kill_pool():
        """直接结束工作进程(取消 / 卡住时),不等正在做的做完。"""
        nonlocal pool
        if pool is None:
            return
        procs = list((getattr(pool, '_processes', None) or {}).values())
        for pr in procs:
            try:
                pr.terminate()
            except Exception:
                pass
        try:
            pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        for pr in procs:
            try:
                pr.join(5)
            except Exception:
                pass
        pool = None

    def get_pool():
        """开工作进程;第一次开时先试一下能不能干活,PROBE_SECS 秒没回音就当开不了。"""
        nonlocal pool
        if pool is not None:
            return pool
        try:
            pool = cf.ProcessPoolExecutor(max_workers=workers, mp_context=ctx)
            f = pool.submit(_probe)
            f.result(timeout=PROBE_SECS)
        except Exception as e:  # noqa: BLE001
            kill_pool()
            raise _NoProc(str(e) or '工作进程没有响应')
        return pool

    def start_big(pdir, fp, nrec, cost):
        a, b = ctx.Pipe(duplex=False)
        pr = ctx.Process(target=_proc_tidy, args=(b, fp, flow_dir_of[pdir], facts_path()), daemon=True)
        pr.start()
        b.close()
        h = (pr, a)
        running[h] = ('b', (pdir, fp), f'{short(pdir)} · {os.path.basename(fp)}({nrec:,} 笔)', cost)
        started[h] = time.time()
        monitor.set(fp, '进行中')

    def limit_of(kind, key):
        """最多等多久(秒):远超正常用时,只为防止一直卡着。"""
        if kind == 's':
            return max(JOB_TIMEOUT, sizes.get(key, 0) / (1 << 20) * TIMEOUT_SEC_PER_MB)
        nrec, size = job_info.get(key[1], (0, 0))
        return max(JOB_TIMEOUT, TIMEOUT_EST_FACTOR * monitor.estimate(nrec),
                   size / (1 << 20) * TIMEOUT_SEC_PER_MB)

    def stop_running(requeue):
        """停下正在做的全部(取消 / 卡住 / 换成一份一份做):整理到一半的恢复原样;requeue 时放回队列。"""
        nonlocal used
        kill_pool()
        for h, (kind, key, _label, _cost) in list(running.items()):
            if kind == 'b':
                pr, conn = h
                try:
                    pr.terminate()
                    pr.join(5)
                    conn.close()
                except Exception:
                    pass
            if kind in ('b', 't'):
                try:
                    recover_tidy(key[1], flow_dir_of[key[0]])
                except OSError:
                    pass
            if requeue:
                if kind == 's':
                    sum_queue.insert(0, (item_of[key], 0))
                else:
                    nrec, size = job_info.get(key[1], (0, 0))
                    heapq.heappush(tidy_heap, (size, 0, key[0], key[1], nrec))
                    monitor.set(key[1], '等待')
            else:
                if kind != 's':
                    monitor.set(key[1], '已跳过')
        running.clear()
        started.clear()
        used = 0

    def timed_out(h, kind, key, label):
        """这一份做得太久(卡住了):停下,记下来,别的接着做。"""
        nonlocal used
        mins = int((time.time() - started.get(h, time.time())) // 60)
        log(f'  [提示] {label} 做了 {mins} 分钟还没做完,已停下'
            + ('(账户汇总表没生成)' if kind == 's' else ',文件恢复原样,记入待整理清单,以后可以单独再整理') + '。')
        if kind == 'b':
            pr, conn = h
            pr.terminate()
            pr.join(5)
            conn.close()
            used -= running.pop(h)[3]
            started.pop(h, None)
        else:
            # 进程池里的一份卡住:只能把整个池子停掉,别的正在做的放回队列重做
            others = {x: v for x, v in running.items() if x is not h and v[0] != 'b'}
            used -= running.pop(h)[3]
            started.pop(h, None)
            kill_pool()
            for x, (k2, key2, _l, c2) in others.items():
                running.pop(x)
                started.pop(x, None)
                used -= c2
                if k2 == 's':
                    sum_queue.insert(0, (item_of[key2], 0))
                else:
                    recover_tidy(key2[1], flow_dir_of[key2[0]])
                    nrec, size = job_info.get(key2[1], (0, 0))
                    heapq.heappush(tidy_heap, (size, 0, key2[0], key2[1], nrec))
        done[0] += 1
        if kind == 's':
            results[key]['error'] = '账户汇总超时'
            return
        recover_tidy(key[1], flow_dir_of[key[0]])
        monitor.set(key[1], '失败')
        results[key[0]]['failed_tidy'].append((key[1], *job_info.get(key[1], (0, 0))))
        close_person(key[0])

    try:
        while sum_queue or tidy_heap or running:
            if cancel is not None and cancel.is_set():
                stopping = True
                log('正在取消:停下正在处理的,整理到一半的恢复原样……')
                stop_running(requeue=False)
                break
            skips = monitor.take_skips()
            if skips:
                drop_skipped_waiting(skips)
                for h, (kind, key, label, cost) in list(running.items()):
                    if kind == 'b' and key[1] in skips:          # 正在做的大流水:停下,恢复原样
                        pr, conn = h
                        pr.terminate()
                        pr.join(5)
                        conn.close()
                        running.pop(h)
                        started.pop(h, None)
                        used -= cost
                        done[0] += 1
                        if recover_tidy(key[1], flow_dir_of[key[0]]):
                            finish_tidy(key[0], key[1], 'new', key[1], [])      # 停晚了,其实已经整理好
                        else:
                            skipped_tidy(key[0], key[1], '你选了跳过,已停下,文件恢复原样')
            # 能开就开:先做账户汇总,再按从小到大整理;内存不够时等
            while len(running) < workers and (sum_queue or tidy_heap):
                if sum_queue:
                    cost = _summary_cost(sum_queue[0][1])
                    if running and used + cost > budget:
                        break
                    (pdir, sub, fill), _sz = sum_queue[0]
                    f = get_pool().submit(_job_summary, pdir, sub, fill, summary and pdir not in no_summary)
                    sum_queue.pop(0)
                    running[f] = ('s', pdir, f'{short(pdir)} 账户汇总', cost)
                    started[f] = time.time()
                elif any(x[0] == 's' for x in running.values()):
                    break                                    # 还有账户汇总没做完:等它,户名才补得全
                else:
                    size, _n, pdir, fp, nrec = tidy_heap[0]
                    cost = _tidy_cost(size)
                    if running and used + cost > budget:
                        break
                    if _is_big(nrec, size):
                        heapq.heappop(tidy_heap)
                        start_big(pdir, fp, nrec, cost)          # 大流水单独进程:可以单独停下
                    else:
                        f = get_pool().submit(_job_tidy, fp, flow_dir_of[pdir], facts_path())
                        heapq.heappop(tidy_heap)
                        running[f] = ('t', (pdir, fp), f'{short(pdir)} · {os.path.basename(fp)}({nrec:,} 笔)', cost)
                        started[f] = time.time()
                used += cost
            report()
            if not running:
                break
            futs = [h for h in running if isinstance(h, cf.Future)]
            if futs:
                cf.wait(futs, timeout=0.5, return_when=cf.FIRST_COMPLETED)
            else:
                time.sleep(0.3)
            now = time.time()
            for h in list(running):
                if h not in running:
                    continue
                kind, key, label, cost = running[h]
                if kind == 'b':
                    pr, conn = h
                    tag = None
                    try:
                        while conn.poll():
                            tag, val = conn.recv()
                            if tag == 'start':
                                big_ok.add(h)
                                tag = None
                                continue
                            break
                    except (EOFError, OSError):
                        tag, val = 'err', '进程意外退出'
                    if tag is None:
                        if not pr.is_alive():
                            tag, val = 'err', '进程意外退出(可能内存不够)'
                        elif h not in big_ok and now - started.get(h, now) > PROBE_SECS:
                            raise _NoProc('整理大流水的进程开不起来')
                        elif now - started.get(h, now) > limit_of(kind, key):
                            timed_out(h, kind, key, label)
                            continue
                        else:
                            continue
                    running.pop(h)
                    started.pop(h, None)
                    used -= cost
                    done[0] += 1
                    pr.join(5)
                    conn.close()
                    if tag == 'ok':
                        finish_tidy(key[0], key[1], *val)
                    else:
                        recover_tidy(key[1], flow_dir_of[key[0]])
                        monitor.set(key[1], '失败')
                        results[key[0]]['failed_tidy'].append((key[1], *job_info.get(key[1], (0, 0))))
                        close_person(key[0])
                        log(f'  [提示] {os.path.basename(key[1])} 整理失败: {val}')
                    continue
                if not h.done():
                    if now - started.get(h, now) > limit_of(kind, key):
                        timed_out(h, kind, key, label)
                    continue
                running.pop(h)
                started.pop(h, None)
                used -= cost
                done[0] += 1
                try:
                    out = h.result()
                except cf.process.BrokenProcessPool:
                    running[h] = (kind, key, label, cost)     # 这份没做成:放回去,下面改为一份一份做
                    done[0] -= 1
                    raise
                except Exception as e:
                    if kind == 's':
                        results[key]['error'] = str(e)[:200]
                        log(f'  [提示] {short(key)} 的账户汇总生成失败: {e}')
                    else:
                        monitor.set(key[1], '失败')
                        close_person(key[0])
                        log(f'  [提示] {os.path.basename(key[1])} 整理失败: {e}')
                    continue
                if kind == 's':
                    on_summary(key, *out)
                else:
                    finish_tidy(key[0], key[1], *out)
        report()
    except (cf.process.BrokenProcessPool, _NoProc) as e:
        if isinstance(e, _NoProc):
            log(f'  [提示] 不能同时清洗多份({e};可能被安全软件拦了),改为一份一份做。')
        else:
            log('  [提示] 同时清洗的进程意外退出(可能内存不够),剩下的改为一份一份做。')
        stop_running(requeue=True)
        run_inline()
    finally:
        kill_pool()
        _forget(facts_file[0])
    if stopping:
        raise Cancelled
    return results


def _forget(path):
    if path:
        try:
            os.remove(path)
        except OSError:
            pass


def _other_accounts(items):
    """同一个归档库里,这次没动到的人的账户:从他们的《账户汇总》里读(按文件时间缓存)。"""
    from . import parse_cache
    from . import layout
    from .own_account import pairs_from_summary
    mine = {os.path.normcase(os.path.normpath(p)) for p, _s, _f in items}
    for root in {r for p, _s, _f in items for r in (os.path.normpath(p), os.path.dirname(os.path.normpath(p)))}:
        if not layout.is_root(root):
            continue
        for n in sorted(os.listdir(long_path(root))):
            d = os.path.join(root, n)
            flow = layout.flow_dir(d)
            if os.path.normcase(d) in mine or not os.path.isdir(long_path(flow)):
                continue
            sig = [(f, _fsize(os.path.join(flow, f)), os.path.getmtime(long_path(os.path.join(flow, f))))
                   for f in sorted(os.listdir(long_path(flow))) if f.startswith(SUMMARY_PREFIX) and f.endswith('.xlsx')]
            if not sig:
                continue
            key = hashlib.sha1(repr((d, sig)).encode('utf-8')).hexdigest()
            got, ok = parse_cache._load('pairs', key)
            if not ok:
                got = pairs_from_summary(flow)
                parse_cache._save('pairs', key, got)
            yield got


def _fmt_secs(s):
    s = int(round(s))
    if s < 60:
        return f'{s} 秒'
    m, s = divmod(s, 60)
    if m < 60:
        return f'{m} 分 {s} 秒' if s and m < 10 else f'{m} 分钟'
    h, m = divmod(m, 60)
    return f'{h} 小时 {m} 分'


def _rewrite_summary_names(out, light, renamed):
    """csv / xls 整理后变成了 xlsx:汇总表里的来源文件名跟着改。"""
    try:
        for a in light['accounts']:
            a['files'] = [renamed.get(f, f) for f in a['files']]
        for f in light['files']:
            f['file'] = renamed.get(f['file'], f['file'])
        write_xlsx(light, out)
    except Exception:
        pass


# ---------- 待整理清单:跳过 / 没整理成的大流水,下次一键接着整理 ----------

PENDING_NAME = '待整理流水.json'


def pending_root(path):
    """待整理清单放哪:归档库 / 普通文件夹放在它自己下面;选的是某个人时放在所在归档库(没有就放这个人下面)。"""
    from .layout import is_root
    path = os.path.normpath(path)
    kind, items = plan_folder(path)
    if kind == 'person':
        pdir = items[0][0]
        up = os.path.dirname(pdir)
        return up if is_root(up) else pdir
    return path


def _is_tidied_path(path):
    """只看工作簿目录,不整本读:有「整理后流水」就算整理过。"""
    import zipfile
    if not path.lower().endswith('.xlsx'):
        return False
    try:
        with zipfile.ZipFile(long_path(path)) as z:
            return '整理后流水' in z.read('xl/workbook.xml').decode('utf-8', 'ignore')
    except Exception:
        return False


def _pending_file(root):
    return os.path.join(root, PENDING_NAME)


def load_pending(root):
    """待整理清单(去掉已经不在、或已经整理好的)。每项:{'path', 'person', 'sub', 'rows', 'size', 'why', 'at'}。"""
    import json
    try:
        with open(long_path(_pending_file(root)), encoding='utf-8') as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        return []
    out = []
    for e in data.get('files', []):
        p = os.path.join(root, *e['file'].split('/'))
        if os.path.isfile(long_path(p)) and not _is_tidied_path(p):
            out.append(dict(e, path=p))
    return out


def _save_pending(root, entries):
    import json
    f = _pending_file(root)
    if not entries:
        try:
            os.remove(long_path(f))
        except OSError:
            pass
        return
    rows = [{k: v for k, v in e.items() if k != 'path'} for e in entries]
    tmp = f + '.tmp'
    with open(long_path(tmp), 'w', encoding='utf-8') as fp:
        json.dump({'说明': '跳过或没整理成的大流水。在「🏦 清洗银行流水」小箭头里点「整理上次跳过的大流水」接着整理;'
                           '整理好的会自动从这里去掉。', 'files': rows}, fp, ensure_ascii=False, indent=1)
    os.replace(long_path(tmp), long_path(f))


def record_pending(root, items, got):
    """一次清洗结束后更新待整理清单:整理好的去掉,跳过 / 失败的大流水加进来。返回清单里现在有几份。"""
    import time
    try:
        old = {os.path.normcase(e['path']): e for e in load_pending(root)}
        sub_of = {pdir: sub for pdir, sub, _f in items}
        for pdir, g in got.items():
            for fp in g.get('done', []):
                old.pop(os.path.normcase(os.path.normpath(fp)), None)
            for why, lst in (('跳过', g.get('skipped', [])), ('没整理成', g.get('failed_tidy', []))):
                for fp, nrec, size in lst:
                    fp = os.path.normpath(fp)
                    old[os.path.normcase(fp)] = {
                        'file': os.path.relpath(fp, root).replace(os.sep, '/'),
                        'person': os.path.relpath(pdir, root).replace(os.sep, '/') if pdir != root else '',
                        'sub': sub_of.get(pdir, FLOW_SUB), 'rows': nrec, 'size': size, 'why': why,
                        'at': time.strftime('%Y-%m-%d %H:%M'), 'path': fp}
        entries = [e for e in old.values() if os.path.isfile(long_path(e['path'])) and not _is_tidied_path(e['path'])]
        _save_pending(root, entries)
        return len(entries)
    except Exception:
        return 0


def run_pending(root, summary=True, log=print, progress=None, cancel=None, workers=None, monitor=None):
    """只整理待整理清单里的流水(大流水照样可以再跳过,跳过的留在清单里)。
    返回和 run_on_folder 一样的结果。"""
    entries = load_pending(root)
    res = {'kind': 'pending', 'people': 0, 'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [],
           'cancelled': False, 'skipped': [], 'pending': 0}
    if not entries:
        _save_pending(root, [])
        log('待整理清单是空的:跳过的大流水都已经整理好了。')
        return res
    items, seen = [], set()
    for e in entries:
        pdir = os.path.join(root, *e['person'].split('/')) if e.get('person') else root
        if pdir not in seen:
            seen.add(pdir)
            items.append((pdir, e.get('sub', FLOW_SUB), bool(e.get('person'))))
    res['people'] = len(items)
    log(f'接着整理上次跳过的大流水:{len(entries)} 份,涉及 {len(items)} 个人员/企业。')
    for e in entries:
        log(f'  {e["file"]}({e.get("rows", 0):,} 笔,{e.get("why", "")} 于 {e.get("at", "")})')
    try:
        got = clean_many(items, summary=summary, tidy=True, log=log, progress=progress, cancel=cancel,
                         workers=workers, monitor=monitor, only=[e['path'] for e in entries],
                         no_summary=_uncls_dirs(items))
    except Cancelled:
        res['cancelled'] = True
        log('已取消。没做完的流水没有改动,仍在待整理清单里。')
        return res
    for pdir, g in got.items():
        res['tidied'] += g['tidied']
        res['skipped'].extend(fp for fp, *_ in g['skipped'])
        if g['out']:
            res['summaries'].append(g['out'])
        if g['error']:
            res['failed'].append(os.path.basename(pdir))
    res['pending'] = record_pending(root, items, got)
    log(f'完成:整理好 {res["tidied"]} 份' + (f';还有 {res["pending"]} 份留在待整理清单' if res['pending'] else
                                          ',待整理清单已清空') + '。')
    return res
