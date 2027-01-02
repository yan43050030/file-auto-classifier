# -*- coding: utf-8 -*-
"""导出「案件数据包」:把归档库里已经认好的东西存成 CSV + JSON,给 Case Intel 或别的工具直接用,
不用再从原始流水重新识别一遍。

包里有(都是 UTF-8 带 BOM 的 CSV,Excel 直接打开不乱码;另有一份 JSON 汇总):
  manifest.json      说明:哪个软件哪个版本、什么时候、从哪个归档库导出,各文件有几行、字段说明
  人员.csv           各人员 / 企业的登记信息(和《人员信息表》「按人汇总」同一套)
  账户.csv           每人名下账户(有流水的来自流水,只在开户信息里出现的也列出)
  交易.csv           每人全部交易,已跨文件去重(和账户汇总、流水查看同一口径),附来源文件和行号
  可疑交易.csv       粗筛结果(和账户汇总表「可疑交易」页同一套规则、同样的门槛)
  文件情况.csv       每份文件的识别情况:笔数、余额对得上几笔、收支方向从哪来、认列来源、重复情况
  登记明细.csv       每条登记一行(和《人员信息表》「逐条明细」同一套,前面加了人员文件夹)
  归档文件.csv       归档库里每份材料一行:归档编号、sha1、来源单位、资料类型、有没有计入流水
  协查资料.csv       房产、车辆、保险、理财、企业登记、出行、话单、征信……的原表,一行一条,原样(同一个人几份文件里一样的行只写一次)
  疑似重复.csv       模糊去重判为同一笔、只算了一次的交易,两边的文件和行号
  交易_另一份.csv    同一账户几份反馈里的同一笔,没写进 交易.csv 的那几行原样(没有就没有这个文件)
  同一账户.csv       账号不全、你确认过是不是同一账户的(没确认过就没有这个文件)
  流水组合.csv       存过的流水组合:哪几个人、哪几张卡放在一起看(没存过就没有这个文件)
不改动归档的材料;数据包放在归档库里时,顺带更新《流水总表》《共同对手》《补充调取线索》。数据包里有流水和身份信息,请和归档库一样保管。
"""

import csv
import json
import os
import shutil
import time

from . import VERSION
from .own_account import plain
from .util import long_path

FORMAT = 'fac-case-package/1'
PKG_DIR = '案件数据包'            # 归档库里固定叫这个名字,每次整体重写,Case Intel 选归档库就能找到


def _w(path, head, rows):
    with open(path, 'w', encoding='utf-8-sig', newline='') as fp:
        w = csv.writer(fp)
        w.writerow(head)
        n = 0
        for r in rows:
            w.writerow(['' if v is None else str(v) for v in r])
            n += 1
    return n


class _Spool:
    """交易先写到旁边的临时文件,补全户名后再写成正式的:几十万、上百万笔不全放在内存里。"""

    live = []

    def __init__(self, path):
        self.path, self.n = path, 0
        self.live.append(self)
        self._fp = open(path, 'w', encoding='utf-8', newline='')
        self._w = csv.writer(self._fp)

    def append(self, row):
        self._w.writerow(['' if v is None else str(v) for v in row])
        self.n += 1

    def rows(self):
        self._fp.close()
        csv.field_size_limit(1 << 30)
        with open(self.path, encoding='utf-8', newline='') as fp:
            yield from csv.reader(fp)

    def drop(self):
        self._fp.close()
        if self in self.live:
            self.live.remove(self)
        try:
            os.remove(self.path)
        except OSError:
            pass


FILE_HEAD = ['人员文件夹', '归档编号', 'sha1', '来源单位', '资料类型', '文件名', '归档路径', '情况', '说明']


def _norm(rel):
    return os.path.normcase(os.path.normpath(rel))


def _original(person_dir, path):
    """整理过的流水 → 「流水原件」里的原件(内容不随整理变,Case Intel 按它认是不是同一份);没有就是文件自己。"""
    from .accounts import FLOW_EXTS, ORIG_DIR
    from .layout import flow_dir
    fd = flow_dir(person_dir)
    from .marks import stems
    if not path.lower().endswith('.xlsx'):
        return path
    bases = stems(os.path.join(fd, ORIG_DIR, os.path.relpath(path, long_path(fd))))
    return next((b + e for b in bases for e in FLOW_EXTS if os.path.isfile(long_path(b + e))), path)


def _file_rows(lib, recs, used):
    """归档文件.csv:归档记录里还在的文件,加上手动放进来、没有记录的(编号留空)。"""
    from .accounts import COPY_DIR, DUP_KIND, FLOW_SUB, is_generated
    from .doctype import CAT_OTHER
    from .emptyfile import BUCKET_EMPTY
    from .library import Library, SPECIAL_FOLDERS, UNCLS_DIR
    from .util import sha1_of
    opened = {_norm(r['file']) for r in recs if r.get('source') == '银行开户信息'}
    from . import layout, leftover
    from .keep import BACKUP_PREFIX
    L, in_place = Library(lib), layout.in_place(lib)
    items, seen = [], set()
    for rid, st in L.current_files().items():
        rel = _norm(st['path'])
        if st['gone'] or rel in seen or (st['folder'] in SPECIAL_FOLDERS and st['folder'] != UNCLS_DIR) \
                or not os.path.isfile(long_path(os.path.join(lib, st['path']))):
            continue
        seen.add(rel)
        items.append((st['folder'], rid, st.get('sha1') or '', st['unit'], st['name'], st['path']))
    if layout.in_place(lib):
        dirs_ = [(layout.label(d), d) for d in layout.people(lib)]
    else:
        dirs_ = [(f, os.path.join(lib, f)) for f in sorted(L.existing) + [UNCLS_DIR]] + [('', d) for d in leftover.dirs(lib)]
    whose = leftover.Whose(lib)
    for folder, pdir in dirs_:
        for root, dirs, files in layout.walk(pdir):
            dirs[:] = sorted(d for d in dirs if not d.startswith(('.', BACKUP_PREFIX)))
            for f in sorted(files):
                rel = os.path.relpath(os.path.join(root, f), long_path(lib))
                if f.startswith(('~$', '.')) or is_generated(rel) or _norm(rel) in seen:
                    continue
                try:
                    p = os.path.join(root, f)
                    items.append((folder or whose(p) or UNCLS_DIR, '', sha1_of(_original(pdir, p)), '', f, rel))
                except OSError:
                    continue
    out = []
    for folder, rid, sha, unit, name, path in items:
        parts = path.replace('\\', '/').split('/')
        kind = next((k for k in (FLOW_SUB, BUCKET_EMPTY) if k in parts[1:-1]), CAT_OTHER)
        fi = used.get(_norm(path))
        why = ''
        fkind = (fi or {}).get('kind', '')
        if in_place and kind == CAT_OTHER and (fkind in ('交易流水', DUP_KIND, '开户信息') or _norm(path) in opened):
            kind = FLOW_SUB
        if COPY_DIR in parts[1:-1] or fkind == DUP_KIND:
            state = '重复副本'
        elif kind == BUCKET_EMPTY:
            state = '疑似空值'
        elif fkind == '交易流水' and fi.get('ok') and fi.get('rows'):
            state = '已计入流水'
        elif fkind == '开户信息' or _norm(path) in opened:
            state = '开户信息'
        elif kind == FLOW_SUB:
            state = '未计入'
            why = ((fi or {}).get('error') or ';'.join((fi or {}).get('warnings') or [])) or '没有认出交易'
        else:
            state = '其他资料'
        out.append([folder, rid, sha, unit, kind, name, '/'.join(parts), state, why])
    return out


def export(lib, out_dir=None, log=print, progress=None, cancel=None, books=True):
    """→ {'kind': 'package', 'out': 目录, 'people': n, 'accounts': n, 'transactions': n, ...}"""
    # books=False:只出数据包,不更新流水总表、共同对手这些给人看的表
    lib = os.path.normpath(lib)
    final = out_dir or os.path.join(lib, PKG_DIR)
    # 先写到旁边,全部写好再换上去:中途取消、出错时旧的还在
    out = os.path.normpath(final) + '.未完成'
    shutil.rmtree(long_path(out), ignore_errors=True)
    os.makedirs(long_path(out))
    try:
        res = _export(lib, out, log, progress, cancel, books=books and os.path.dirname(os.path.normpath(final)) == lib)
        if res.get('cancelled'):
            return res
        _swap(out, final)
    finally:
        for x in [x for x in _Spool.live if os.path.dirname(x.path) == out]:       # 中途停下的:先关上,Windows 才删得掉
            x.drop()
        shutil.rmtree(long_path(out), ignore_errors=True)
    res['out'] = final
    log(f'已导出案件数据包:{final}(人员 {res["people"]} 行,账户 {res["accounts"]} 个,'
        f'交易 {res["transactions"]} 笔,协查资料 {res["materials"]} 行,可疑交易 {res["suspicious"]} 笔)')
    return res


def _swap(new, final):
    """用写好的换掉旧的。旧的里有文件正被 Excel 打开时换不了:旧的原样留着,说一声。"""
    if not os.path.isdir(long_path(final)):
        os.rename(long_path(new), long_path(final))
        return
    names = set(os.listdir(long_path(final)))
    if names - set(os.listdir(long_path(new))) - {'manifest.json'}:      # 有不是本工具写的文件:不动它们,只换同名的
        for f in sorted(os.listdir(long_path(new)), key=lambda x: x == 'manifest.json'):
            os.replace(long_path(os.path.join(new, f)), long_path(os.path.join(final, f)))
        return
    old = os.path.normpath(final) + '.旧'
    shutil.rmtree(long_path(old), ignore_errors=True)
    try:
        os.rename(long_path(final), long_path(old))
    except OSError:
        raise PermissionError(f'「{os.path.basename(final)}」里有文件正在别的程序里打开,这次没有更新;关掉后重做一次即可') from None
    os.rename(long_path(new), long_path(final))
    shutil.rmtree(long_path(old), ignore_errors=True)


def made_at(lib):
    """归档库里的数据包是什么时候导出的;没有返回 0。"""
    try:
        return os.path.getmtime(long_path(os.path.join(lib, PKG_DIR, 'manifest.json')))
    except OSError:
        return 0


def no_books(lib):
    """这份数据包是只给 Case Intel 做的,没有同时做给人看的表。"""
    try:
        with open(long_path(os.path.join(lib, PKG_DIR, 'manifest.json')), encoding='utf-8') as fp:
            return json.load(fp).get('books') is False
    except (OSError, ValueError, AttributeError):
        return False


def is_stale(lib):
    """数据包和归档库对不上了(文件有增减、改名、改动)。没有数据包的返回 (True, '还没有案件数据包')。"""
    import csv
    from . import layout
    from .accounts import is_generated
    from .info_extract import _person_folders, newest
    from .library import UNCLS_DIR
    t = made_at(lib)
    if not t:
        return True, '还没有案件数据包'
    try:
        with open(long_path(os.path.join(lib, PKG_DIR, '归档文件.csv')), encoding='utf-8-sig', newline='') as fp:
            had = {_norm(r['归档路径']) for r in csv.DictReader(fp) if not is_generated(r['归档路径'])}
    except (OSError, KeyError, csv.Error):
        return True, '案件数据包是旧格式'
    now, unc = set(), os.path.join(lib, UNCLS_DIR)
    for d in _person_folders(lib) + ([unc] if os.path.isdir(long_path(unc)) else []):
        for r, dirs, files in layout.walk(d):
            dirs[:] = [x for x in dirs if not x.startswith('.')]
            now |= {_norm(rel) for rel in (os.path.relpath(os.path.join(r, f), long_path(lib)) for f in files if not f.startswith(('~$', '.')))
                    if not is_generated(rel)}
    if now != had:
        return True, f'上次导出以后,多了 {len(now - had)} 个文件,少了 {len(had - now)} 个(改名的两边都算)'
    if newest(lib) > t + 1:
        return True, '上次导出以后有文件改动过'
    return False, ''


def refresh(lib, log=print, progress=None, cancel=None):
    """归档库变了:以前导出过数据包的,跟着更新。"""
    if os.path.isdir(long_path(os.path.join(lib, PKG_DIR))):
        try:
            return export(lib, log=log, progress=progress, cancel=cancel)
        except Exception as e:  # noqa: BLE001
            log(f'[提示] 案件数据包没更新:{e}')
    return None


def _name_folders(lib, rows, head, cancel=None):
    """你自己起名的文件夹(「1.张三」「李四的材料」)是谁:姓名、证号写进人员.csv,Case Intel 才能对上人,不会另建一个。

    证号只取材料里和这个姓名写在一起的,而且只有一个;文件夹名看不出是谁的,所有材料说的是同一个人才认。"""
    from . import layout, subject
    from .library import parse_folder
    from .accounts import COPY_DIR, _SKIP_DIRS, is_generated
    from .flowcore.names import is_person_name
    i_name, i_code, i_kind = head.index('姓名 / 名称'), head.index('证件号 / 信用代码'), head.index('类型')
    rows = [list(r) for r in rows]
    mine = {r[0]: r for r in rows if not str(r[i_kind]).startswith('关联')}
    for d in layout.people(lib):
        if cancel is not None and cancel.is_set():
            break
        folder, holder = layout.label(d), layout.holder_name(d)
        code0 = parse_folder(folder)[1]
        who = set()
        for r, dirs, files in (layout.walk(d) if not code0 or not holder else ()):
            dirs[:] = [x for x in dirs if x not in _SKIP_DIRS and x != COPY_DIR and not x.startswith('.')]
            for f in files:
                p = os.path.join(r, f)
                if f.startswith(('~$', '.')) or is_generated(f):
                    continue
                s = subject.from_name(f)
                if s and s['name']:
                    who.add((s['name'], s['code']))
                got = subject.from_table(p) if f.lower().endswith(('.xlsx', '.xls', '.xlsm', '.csv')) else None
                if got and got != subject.UNKNOWN:
                    who |= {(n, c) for _f, n, c in got if n}
        names = {n for n, _c in who}
        name = holder or (next(iter(names)) if len(names) == 1 else '')
        if not name:
            continue
        codes = {c for n, c in who if n == name and subject.is_code(c)}
        code = code0 or (next(iter(codes)) if len(codes) == 1 else '')
        row = mine.get(folder)
        if row is None:
            row = [''] * len(head)
            row[0], row[i_kind] = folder, '个人' if is_person_name(name) else '企业'
            rows.append(row)
        rest = [x for x in str(row[i_name] or '').split('、') if x and x != name]
        row[i_name] = '、'.join([name] + rest)
        if code:
            row[i_code] = '、'.join([code] + [x for x in str(row[i_code] or '').split('、') if x and x != code])
    return rows


def _unsure_names(lib, rows, head):
    """文件夹是你自己建的、名字看不出是谁(「补充反馈」「工行材料」)、里面又不止一个人的:姓名留空,不拿文件夹名顶替,
    也不随便写其中一个人,免得 Case Intel 多建一个人。"""
    from . import layout
    from .library import Library
    i_name, i_code = head.index('姓名 / 名称'), head.index('证件号 / 信用代码')
    made = set() if layout.in_place(lib) else {st['folder'] for st in Library(lib).current_files().values()}
    out = []
    for r in rows:
        r = list(r)
        if r[0] not in made and os.path.isdir(long_path(os.path.join(lib, str(r[0])))) and not layout.like_person(str(r[0])):
            names = [x for x in str(r[i_name] or '').split('、') if x and x != r[0]]
            if len(names) != 1:
                r[i_name] = r[i_code] = ''
        out.append(r)
    return out


def _as_read(x, v):
    """合并前的一笔:取值用这一份原来的。"""
    from .fillin import clean_acct
    acct, cur = clean_acct(v.get('counterpart_account'))
    return dict(v, counterpart_account=acct if cur == 'CNY' else v.get('counterpart_account'), _own=True)


def _tx_row(f, x, src, main):
    try:
        raw = json.dumps(src.get('raw') or {}, ensure_ascii=False, default=str)
    except Exception:
        raw = '{}'
    if src.get('_own'):
        x = dict(x, date=src.get('tx_date') or '', time=src.get('tx_time') or '', balance=src.get('balance_after'),
                 counterpart=src.get('counterpart') or '', cp_account=src.get('counterpart_account') or '',
                 remark=' '.join(t for t in (src.get('remark'), src.get('tx_type'), src.get('channel')) if t))
    return [f, x['date'], x['time'], x['bank'], plain(x['own']), x['dir'], f"{x['amount']:.2f}",
            '' if x['balance'] in (None, '') else x['balance'],
            '' if 'counterpart' in (src.get('_filled') or {}) else x['counterpart'], x['cp_account'],
            x['remark'], x['flag'], x['file'], x['row'],
            src.get('tx_type') or '', src.get('channel') or '', src.get('remark') or '',
            src.get('counterpart_phone') or '', src.get('counterpart_id_card') or '',
            src.get('_fx') or '', src.get('legacy_date') or '', src.get('legacy_time') or '', raw, '', '', main]


def _export(lib, out, log, progress, cancel, books=False):
    from . import assets
    from . import fillin as FI
    from . import flow_book as FB
    from . import leads as LD
    from . import flow_view as FV
    from . import info_extract as IE
    from . import accounts as A
    from . import profile
    from . import layout

    def step(msg, i, n):
        if progress:
            progress(msg, i, max(n, 1))

    # 1. 人员
    log('案件数据包:摘录人员信息……')
    items = assets.collect(lib, progress=progress, cancel=cancel)
    recs = IE.collect(lib, log=lambda *_a: None, materials=items)
    index = profile.Index(assets.facts_of(items), IE.people_of(recs)) if books else None
    people_rows, _rev = IE.summarize(recs) if recs else ([], [])
    if layout.in_place(lib):
        people_rows = _name_folders(lib, people_rows, IE.HEAD_SUM, cancel)
    people_rows = _unsure_names(lib, people_rows, IE.HEAD_SUM)
    n_people = _w(os.path.join(out, '人员.csv'), IE.HEAD_SUM, people_rows)

    det_head = ['人员文件夹'] + IE.HEAD_DETAIL
    j = IE.HEAD_DETAIL.index('所在文件夹')
    n_detail = _w(os.path.join(out, '登记明细.csv'), det_head, [[r[j]] + r for r in IE.detail_rows(recs)])

    # 2. 每人的账户、交易、可疑交易、文件情况
    acc_head = ['人员文件夹', '银行', '户名', '账号', '卡号', '币种', '情况', '起始日期', '截止日期', '笔数',
                '收入', '支出', '当前余额', '余额日期', '来源文件']
    tx_head = ['人员文件夹', '日期', '时间', '银行', '本方账号/卡号', '收付', '金额', '余额', '对方户名', '对方账号',
               '摘要/类型', '粗筛提示', '来源文件', '原表行号',
               # 以下是识别结果的原样字段,给 Case Intel 直接入库用(不用再解析原始流水)
               '交易类型(原)', '渠道(原)', '摘要(原)', '对方手机号', '对方证件号', '外币代码', '原表日期', '原表时间',
               '原表各列(JSON)',
               # 原来空着、按同一账号的其他资料补出来的;前面的列保持原值
               '补全内容', '补全依据',
               # 同一账户几份反馈里都有的同一笔:留作主的那行(来源文件!行号);空着就是单独一笔
               '同一笔']
    sus_head = ['人员文件夹', '类型', '日期', '时间', '本方账户', '收付', '金额', '对方户名', '对方账号', '摘要',
                '为什么列出', '来源文件', '原表行号']
    fq_head = ['人员文件夹', '文件', '类型', '结果', '笔数', '余额对得上', '余额核对笔数', '收支方向来自',
               '推断不出方向笔数', '认列', '与其他文件重叠(未重复计算)', '其中模糊判定', '文件内完全相同行组数', '说明']
    fz_head = ['人员文件夹', '留下的文件', '行号', '没算的文件', '行号', '本方账号', '日期', '时间(两边)', '金额',
               '对方户名', '对方账号', '余额(两边)', '另一份补上的', '两份不一致']
    left_head = ['人员文件夹', '本方账号/卡号', '来源文件', '原表行号', '原因', '原表各列(JSON)']
    left_rows = []
    used = {}                 # 归档库里的相对位置 → 这份流水文件的识别情况
    acc_rows, sus_rows, fq_rows, fz_rows = [], [], [], []
    tx_rows, other_rows = _Spool(os.path.join(out, '交易.tmp')), _Spool(os.path.join(out, '另一份.tmp'))
    known, inside = FI.Facts(), []
    common, own_accts, kept = FB.Common(), {}, {}
    leads = LD.Leads(items) if books else None
    in_group = {m['folder'] for g in FB.load_groups(lib) for m in g['members']} if books else set()
    in_group = {FB._find_folder(lib, f) for f in in_group}
    folders = layout.folders(lib)
    for i, f in enumerate(folders):
        if cancel is not None and cancel.is_set():
            return {'kind': 'package', 'out': '', 'cancelled': True}
        step(f'案件数据包:{f}', i, len(folders))
        try:
            d = FV.load_person(layout.dir_of(lib, f), cancel=cancel)
        except A.Cancelled:
            return {'kind': 'package', 'out': '', 'cancelled': True}
        except Exception as e:  # noqa: BLE001 —— 一个人读不了不影响别人
            log(f'  [提示] {f} 读取失败,跳过:{e}')
            continue
        known.merge(d['facts'])
        inside += [dict(x, folder=f) for x in d.get('inside') or ()]
        own_accts[f] = FB.accounts_of(d)
        if books:                        # 写在归档库里的时候,顺带更新流水总表
            FB.write_person(layout.dir_of(lib, f), d, log, index)
            common.add(f, d)
            leads.add(f, d)
            if f in in_group:
                kept[f] = d
        for a in d['accounts']:
            acc_rows.append([f, a.get('bank', ''), a.get('name', ''), plain(a.get('account')), a.get('card', ''),
                             a.get('currency', ''), a.get('status', ''), a.get('first', ''), a.get('last', ''),
                             a.get('count', ''), a.get('in', ''), a.get('out', ''), a.get('balance', ''),
                             a.get('balance_date', ''), '、'.join(a.get('files') or [])])
        for x in d['records']:
            src = x.get('_src') or {}
            vs = (src.get('_merge') or {}).get('rows') or []
            main = f'{x["file"]}!{x["row"]}' if vs else ''
            keep = next((v for v in vs if v['src'] == x['file'] and str(v.get('row_no') or '') == str(x['row'])), None)
            tx_rows.append(_tx_row(f, x, _as_read(x, keep) if keep else src, main))
            for v in vs:                     # 另一份里的同一笔:原样写进另一个文件,由导入的一方合并
                if v is not keep:
                    other_rows.append(_tx_row(f, dict(x, file=v['src'], row=v.get('row_no') or '', flag=''), _as_read(x, v), main))
        for x in d.get('left') or ():
            left_rows.append([f, plain(x['own']), x['file'], x['row_no'], x['reason'], json.dumps(x['raw'], ensure_ascii=False, default=str)])
        for s in d['suspicious']:
            sus_rows.append([f, s['kind'], s['date'], s['time'], plain(s['own']), s['dir'], f"{s['amount']:.2f}",
                             s['counterpart'], s['cp_account'], s['remark'], s['why'], s['file'], s['row']])
        paths = {os.path.basename(p): p for p in A.flow_files(layout.flow_dir(layout.dir_of(lib, f)))}
        for fi in d['files']:
            if paths.get(fi['file']):
                used[_norm(os.path.relpath(paths[fi['file']], lib))] = fi
            q = fi.get('quality') or {}
            fq_rows.append([f, fi['file'], fi.get('kind', ''), '计入' if fi.get('ok') else '未计入',
                            fi.get('rows', ''), q.get('balance_ok', ''), q.get('balance_checked', ''),
                            q.get('direction_source', ''), q.get('direction_unsure', ''), q.get('mapping_source', ''),
                            fi.get('dup', ''), fi.get('fuzzy_dup', ''), q.get('inner_dup_groups', ''),
                            fi.get('error', '') or ';'.join(fi.get('warnings') or [])])
        for z in d.get('fuzzy_dups') or []:
            fz_rows.append([f, z['kept_file'], z['kept_row'], z['file'], z['row'], plain(z['account']), z['date'],
                            z['time'], z['amount'], z['counterpart'], z['cp_account'], z['balance'], z['filled'], z['clash']])

    if books:
        n_common = common.write(lib, log)[1]
        n_lead = leads.write(lib, log)[1]
        n_group = FB.write_groups(lib, kept.get, log, index)
        kept.clear()
        log(f'流水总表已更新(每人「银行流水」里的《{FB.BOOK_PREFIX}姓名》)' + (f',流水组合 {n_group} 份' if n_group else '')
            + (f';共同对手 {n_common} 个,见《{FB.COMMON}》' if n_common else '')
            + (f';补充调取线索 {n_lead} 条,见《{LD.OUT}》' if n_lead else ''))
    # 全部读完才知道每个账号是谁:空着的对方户名、开户行补上(写在最后两列,不改原值)
    jn, ja = tx_head.index('对方户名'), tx_head.index('对方账号')

    def filled(r):
        more, why = {}, []
        for field, title, empty in (('name', '对方户名', FI.blank(r[jn])), ('bank', '对方开户行', '"cp_bank"' not in r[-4])):
            v, w = known.find(field, r[ja]) if empty and r[ja] else ('', '')
            if v:
                more[title] = v
                why.append(f'{title}({w})')
        if more:
            r[-3], r[-2] = json.dumps(more, ensure_ascii=False), '、'.join(why)
        return r
    file_rows = _file_rows(lib, recs, used)
    counts = {
        '人员.csv': n_people,
        '登记明细.csv': n_detail,
        '归档文件.csv': _w(os.path.join(out, '归档文件.csv'), FILE_HEAD, file_rows),
        '账户.csv': _w(os.path.join(out, '账户.csv'), acc_head, acc_rows),
        '交易.csv': _w(os.path.join(out, '交易.csv'), tx_head, map(filled, tx_rows.rows())),
        '可疑交易.csv': _w(os.path.join(out, '可疑交易.csv'), sus_head, sus_rows),
        '文件情况.csv': _w(os.path.join(out, '文件情况.csv'), fq_head, fq_rows),
        '疑似重复.csv': _w(os.path.join(out, '疑似重复.csv'), fz_head, fz_rows),
        assets.CSV_NAME: _w(os.path.join(out, assets.CSV_NAME), assets.CSV_HEAD, assets.csv_rows(items)),
    }
    groups = FB.group_rows(lib, own_accts)
    if groups:
        counts[FB.GROUP_CSV] = _w(os.path.join(out, FB.GROUP_CSV), FB.GROUP_HEAD, groups)
    from . import acctmerge as AM
    if other_rows.n:
        counts[AM.OTHER_CSV] = _w(os.path.join(out, AM.OTHER_CSV), tx_head, map(filled, other_rows.rows()))
    tx_rows.drop()
    other_rows.drop()
    same = AM.csv_rows(lib, inside)
    if same:
        counts[AM.CSV_NAME] = _w(os.path.join(out, AM.CSV_NAME), AM.CSV_HEAD, same)
    if left_rows:
        counts['没导入的流水.csv'] = _w(os.path.join(out, '没导入的流水.csv'), left_head, left_rows)
    from . import suspicious as SU
    manifest = {
        'format': FORMAT, 'tool': '文件自动分类工具', 'version': VERSION,
        'created': time.strftime('%Y-%m-%d %H:%M:%S'), 'library': lib,
        'people_folders_with_flows': len(folders), 'files': counts, 'books': books,
        'suspicious_rules': SU.rules(),
        'notes': ['金额单位:元;收入为正、支出为负(交易.csv 的「金额」带符号)。',
                  '交易已跨文件去重:同一账户分几次调取、时间段重叠的只算一次(含时间 / 余额写法不同的同一笔,见疑似重复.csv)。',
                  '理财 / 基金 / 证券 / 定期的买进赎回照常在交易.csv 里列出;账户.csv 的收入、支出不含这部分。',
                  '可疑交易只是粗筛,不下结论。',
                  '交易.csv 后几列(交易类型(原)……原表各列(JSON))是识别结果的原样字段,'
                  'Case Intel「从归档库导入 → 导入案件数据包」直接用它们入库,不用再解析原始流水。',
                  '交易.csv 的「补全内容」是原表空着、按同一账号的其他资料补出来的(JSON),「补全依据」写明来自哪里;前面各列保持原值。',
                  '同一账户有几份反馈的:交易.csv 一笔一行,写其中一份的原始行;另一份里的同一笔原样写在 交易_另一份.csv,'
                  '两边的「同一笔」列写着同一个「来源文件!行号」。拿不准是不是同一笔的,两行都在 交易.csv 里。',
                  '话单、银联流水在 协查资料.csv 里,不进 交易.csv:银联和银行流水记的是同一笔消费。'],
        'columns': {'人员.csv': IE.HEAD_SUM, '登记明细.csv': det_head, '归档文件.csv': FILE_HEAD, '账户.csv': acc_head, '交易.csv': tx_head, '可疑交易.csv': sus_head,
                    '文件情况.csv': fq_head, '疑似重复.csv': fz_head, assets.CSV_NAME: assets.CSV_HEAD,
                    **({'没导入的流水.csv': left_head} if left_rows else {}),
                    **({FB.GROUP_CSV: FB.GROUP_HEAD} if groups else {}),
                    **({AM.OTHER_CSV: tx_head} if other_rows.n else {}), **({AM.CSV_NAME: AM.CSV_HEAD} if same else {})},
    }
    with open(os.path.join(out, 'manifest.json'), 'w', encoding='utf-8') as fp:
        json.dump(manifest, fp, ensure_ascii=False, indent=1)
    return {'kind': 'package', 'out': out, 'people': counts['人员.csv'], 'accounts': counts['账户.csv'],
            'transactions': counts['交易.csv'], 'suspicious': counts['可疑交易.csv'], 'materials': counts[assets.CSV_NAME], 'files': counts}
