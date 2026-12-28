# -*- coding: utf-8 -*-
"""「整理已有文件夹」:先体检,再按勾选一键处理。

体检只看目录、文件名和压缩包里的工作表名,不重读流水,几十个人的归档库几秒钟出结果:
- 是不是本软件的归档库(有「归档记录.jsonl」;或下面各人有「银行流水」的旧版归档库);
  不是 → 'material':当作材料归档(原件先备份),由界面转给「开始归档」;
- 归档库里还没做完的事:
  sync      你手动挪动 / 改名 / 删除的文件,归档记录还没跟上
  pending   跳过 / 没整理成的大流水(待整理清单)
  untidied  流水还没清洗(手工放进来的、以前版本没清洗的)
  pivot     透视表是旧版(没有收支笔数、差额、原表全部列)
  stale     账户汇总表过期(银行流水文件夹里的文件和汇总表对不上)
  unc_tidy  「未分类」里的表格还没清洗
  claim     「未分类」里的表格可以按开户信息 / 卡号认领(界面先列清单再移动)
  loose     直接放在归档库根目录的文件 / 文件夹(手动放进来的新材料):按人归档进去
  extract   人员信息表还没有,或比归档库里的表格旧
  pw        密码本放在归档库里

每一项都返回(n=0 表示 ✓ 正常),界面列出全部检查项。
"""

import os

from .accounts import (FLOW_SUB, SUMMARY_PREFIX, UNCLS, _is_tidied_path, flow_files, load_pending,
                       plan_folder)
from .library import LEDGER_NAME, Library
from .util import long_path

KEYS = ('loose', 'regroup', 'sync', 'pending', 'untidied', 'pivot', 'stale', 'dup', 'unc_tidy', 'extract', 'claim')
DEFAULT_ON = {'loose', 'regroup', 'sync', 'pending', 'untidied', 'pivot', 'stale', 'unc_tidy', 'extract'}
# 认领要先看清单,默认不勾
LOOSE_DIR = '手动放入的材料'


def _loose_items(root):
    """归档库根目录下手动放进来的东西:不是本软件生成的文件,也不是人员文件夹 / 特殊文件夹。"""
    from .doctype import CAT_FLOW, CAT_OTHER
    from .emptyfile import BUCKET_EMPTY
    from .library import _TOOL_FILES, SPECIAL_FOLDERS
    tops = set()
    try:
        for st in Library(root).current_files().values():
            tops.add(os.path.normcase(st['path'].replace('\\', '/').split('/')[0]))
    except Exception:
        pass
    out = []
    try:
        names = sorted(os.listdir(long_path(root)))
    except OSError:
        return out
    for n in names:
        p = os.path.join(root, n)
        if n.startswith(('.', '~$', '原文件备份', '案件数据包')) or n in ('Thumbs.db', 'desktop.ini'):
            continue
        if os.path.isdir(long_path(p)):
            if n in SPECIAL_FOLDERS or os.path.normcase(n) in tops:
                continue
            if any(os.path.isdir(long_path(os.path.join(p, c))) for c in (CAT_FLOW, CAT_OTHER, BUCKET_EMPTY)):
                continue
            try:
                if not any(True for _ in os.scandir(long_path(p))):
                    continue
            except OSError:
                continue
            out.append(p)
        elif n != LEDGER_NAME and not n.startswith(_TOOL_FILES) and not n.endswith('.tmp'):
            out.append(p)
    return out


def _ledger_root(path):
    path = os.path.normpath(path)
    for d in (path, os.path.dirname(path), os.path.dirname(os.path.dirname(path))):
        if d and os.path.isfile(long_path(os.path.join(d, LEDGER_NAME))):
            return d
    return ''


def _summary_files(flow_dir, detail=None):
    """账户汇总表里「文件情况」页列着的文件名 → 类型;没有汇总表返回 None。
    detail 给一个 dict 时顺带填 {文件名: (说明, 内容指纹)}。"""
    try:
        names = [f for f in os.listdir(long_path(flow_dir))
                 if f.startswith(SUMMARY_PREFIX) and f.endswith('.xlsx')]
    except OSError:
        return None
    if not names:
        return None
    from openpyxl import load_workbook
    try:
        wb = load_workbook(long_path(os.path.join(flow_dir, names[0])), read_only=True)
        rows = wb['文件情况'].iter_rows(min_row=2, values_only=True)
        got = {}
        for r in rows:
            if r and r[0]:
                got[str(r[0])] = str(r[1] or '')
                if detail is not None:
                    detail[str(r[0])] = (str(r[6] or '') if len(r) > 6 else '',
                                         str(r[7] or '') if len(r) > 7 else '')
        wb.close()
        return got
    except Exception:
        return {}


def _sync_counts(root):
    """归档记录里有、原位置找不到的文件数(你挪动 / 改名 / 删除了)。手动放进来的不算:同步也只登记不移动。"""
    lib = Library(root)
    state = lib.current_files()
    return sum(1 for st in state.values()
               if not st['gone'] and not os.path.isfile(long_path(os.path.join(root, st['path']))))


def inspect(path, pw_path='', log=None):
    """体检。返回 {'kind', 'root', 'people', 'items': [{key, n, title, detail, on}], 'files': {...}}。
    kind:'library' 本软件的归档库(或其中某个人)/ 'material' 当作材料归档 / 'missing' 不存在。"""
    path = os.path.normpath(path or '')
    if not path or not os.path.isdir(long_path(path)):
        return {'kind': 'missing', 'root': path, 'people': 0, 'items': [], 'files': {}}
    root = _ledger_root(path)
    if root and root != path:
        # 选的是归档库里的某个人(或他的「银行流水」):只看这个人
        kind, items = plan_folder(path)
        persons = [it[0] for it in items if it[1]]
    else:
        kind, items = plan_folder(path)
        if kind != 'library' and not root:
            return {'kind': 'material', 'root': path, 'people': 0, 'items': [], 'files': {}}
        root = path
        persons = [it[0] for it in items if it[1]]
    files = {k: [] for k in KEYS}
    stale = []
    pend = {os.path.normcase(e['path']): e for e in load_pending(root)}
    from . import pivot as PV
    from .accounts import DUP_KIND
    from .own_account import is_current as own_current
    by_digest = {}
    for pdir in persons:
        fd = os.path.join(pdir, FLOW_SUB)
        det = {}
        listed = _summary_files(fd, det)
        flows = flow_files(fd)
        for f in flows:
            nm = os.path.basename(f)
            if (listed or {}).get(nm) == DUP_KIND:
                files['dup'].append(f)
            dg = det.get(nm, ('', ''))[1]
            if dg and (listed or {}).get(nm) != DUP_KIND:
                by_digest.setdefault(dg, []).append(f)
        names = {os.path.basename(f) for f in flows}
        if flows and (listed is None or set(listed) != names):
            stale.append(pdir)
        for f in flows:
            nc = os.path.normcase(f)
            if nc in pend:
                files['pending'].append(f)
            elif _is_tidied_path(f):
                if not PV.pivot_is_current(long_path(f)) or not own_current(long_path(f)):
                    files['pivot'].append(f)
            else:
                # 汇总表里记着是流水的,或汇总表里还没有的(新放进来的,可能是流水);开户信息、认不出的不算
                if (listed or {}).get(os.path.basename(f), '交易流水') == '交易流水':
                    files['untidied'].append(f)
    unc = os.path.join(root, UNCLS)
    if (not persons or root == path) and os.path.isdir(long_path(unc)):
        from .claim import _uncls_files, candidates
        tables = _uncls_files(root)
        for f in tables:
            nc = os.path.normcase(f)
            if nc in pend:
                files['pending'].append(f)
            elif not _is_tidied_path(f) and _maybe_flow(f, len(tables)):
                files['unc_tidy'].append(f)
        files['claim'] = candidates(root)
    files['stale'] = stale
    files['dup_other'] = _ledger_dups(root, [_person_of(root, path)] if root != path else None, set(files['dup']))
    # 同一份流水放进了不同的人的文件夹(交易内容完全相同):只提示,不动 —— 放在谁名下要你定
    cross = [sorted(v) for v in by_digest.values() if len({_person_of(root, f) for f in v}) > 1]
    files['dup_cross'] = cross
    from . import regroup
    only_p = [os.path.join(root, _person_of(root, path))] if root != path else None
    files['regroup'] = regroup.plan(root, only_p)
    if root == path:
        missing = _sync_counts(root)
    else:
        missing = 0
    files['sync'] = missing
    files['loose'] = _loose_items(root) if root == path else []
    from . import info_extract
    ex_stale, ex_why = info_extract.is_stale(root) if root == path else (False, '')
    has_people = bool(persons)
    files['extract'] = 1 if (ex_stale and has_people) else 0

    def people_of(lst):
        return len({_person_of(root, f) for f in lst})
    out = []

    def add(key, n, title, detail, ok=''):
        out.append({'key': key, 'n': n, 'title': title, 'detail': detail if n else ok,
                    'on': bool(n) and key in DEFAULT_ON})
    lz = files['loose']
    add('loose', len(lz), '归档库里有手动放进来的新材料',
        '直接放在归档库根目录的:' + '、'.join(os.path.basename(x) for x in lz[:4]) + (' 等' if len(lz) > 4 else '')
        + '。按人归档进去(压缩包会解压),银行流水接着清洗;原件先备份在「原文件备份_时间」',
        '归档库根目录没有手动放进来的文件')
    rg = files['regroup']
    units = sorted({m['unit'] for m in rg if m['unit']})
    add('regroup', len(rg), '人员文件夹按压缩包 / 单位分了子文件夹,改成按资料类型分',
        f'{people_of([m["src"] for m in rg])} 个人员 / 企业的文件放在'
        + ('「' + '」「'.join(units[:4]) + '」' + (' 等' if len(units) > 4 else '') + '子文件夹里' if units
           else '人员文件夹里,没分类')
        + '(之前选了「按单位建子文件夹」)。改成默认放法:放进 银行流水 / 其他数据 / 疑似空值,'
        '文件名前加【单位】;只挪位置,内容不动,归档记录跟着更新。挪完银行流水会接着清洗',
        '各人员文件夹都是按资料类型分的(银行流水 / 其他数据 / 疑似空值)')
    add('sync', missing, '同步归档记录',
        f'记录里有、原位置找不到的 {missing} 个(你挪动 / 改名 / 删除了):找回新位置,找不到的记为已删除。'
        '只更新记录,不移动任何文件', '归档记录和文件位置一致' if root == path else '只看一个人时不检查')
    big = sorted((pend.get(os.path.normcase(f), {}) for f in files['pending']), key=lambda e: -(e.get('rows') or 0))
    tip = '、'.join(f'{os.path.basename(e.get("file", ""))}({(e.get("rows") or 0):,} 笔)' for e in big[:3])
    add('pending', len(files['pending']), '继续整理跳过的大流水',
        f'{tip}{" 等" if len(big) > 3 else ""};整理时显示预计用时,仍可再跳过', '没有跳过的大流水')
    add('untidied', len(files['untidied']), '流水还没清洗',
        f'{people_of(files["untidied"])} 个人的银行流水里有;手工放进来的、以前版本没清洗的。'
        '加整理页、对手透视、透视表,原件留底在「流水原件」', '银行流水都清洗过了')
    add('pivot', len(files['pivot']), '整理页、透视表升级到新版',
        '以前版本整理的流水:「整理后流水」里补上本方户名、账号、卡号,透视表换成新版;原始流水和你在整理页上的标记不动',
        '整理页和透视表都是新版')
    add('stale', len(stale), '账户汇总表过期',
        '银行流水文件夹里的文件和汇总表对不上(有新增、改名或删除):重新生成'
        + ('(' + '、'.join(os.path.basename(p) for p in stale[:4]) + (' 等' if len(stale) > 4 else '') + ')'
           if stale else ''), '账户汇总表都和流水对得上')
    dp = files['dup']
    do = files['dup_other']
    allp = dp + [x[0] for x in do]
    add('dup', len(allp), '重复的资料',
        f'{people_of(allp)} 个人员 / 企业名下有重复的:'
        + '、'.join(os.path.basename(x) for x in allp[:3]) + (' 等' if len(allp) > 3 else '')
        + '。'
        + (f'其中 {len(dp)} 份是同一份银行流水的副本 / 节选(改了名、加了标记、另存、筛选后另存;哪份是原件见账户汇总表「重复流水文件」页);'
           if dp else '')
        + (f'{len(do)} 个和同一人名下别的文件内容相同;' if do else '')
        + '勾上后挪进同一位置的「重复副本」子文件夹,不删除,列进《重复资料清单》(默认不勾:标记过的副本里可能有你的工作成果)',
        '没有重复的资料')
    add('unc_tidy', len(files['unc_tidy']), '「未分类」里的表格还没清洗',
        '是流水的加整理页和透视表(不知道是谁,不写账户汇总表);不是流水的不动', '「未分类」里没有要清洗的流水')
    add('extract', files['extract'], '人员信息表要更新',
        (ex_why or '') + ':重新摘录姓名、证件号、手机号、住址、工作单位,单位的信用代码、法定代表人、联系人……',
        '人员信息表是最新的' if root == path else '只看一个人时不检查')
    add('claim', len(files['claim']), '认领「未分类」',
        f'「未分类」里有 {len(files["claim"])} 份文件:按开户信息的户名 / 证件号 / 卡号、文件名里的身份证号认出是谁,'
        '放到那个人 —— 会先列清单给你确认', '「未分类」里没有能认领的文件')
    if cross:
        tip = ';'.join('、'.join(f'{_person_of(root, f)}/{os.path.basename(f)}' for f in g[:3]) for g in cross[:2])
        out.append({'key': 'dup_cross', 'n': len(cross), 'title': '同一份流水放进了不同的人的文件夹',
                    'detail': f'{len(cross)} 组交易内容完全相同的流水分在不同的人名下:{tip}'
                              + (' 等' if len(cross) > 2 else '') + '。请核对该放在谁名下,把多余的挪走(不会自动处理)',
                    'on': False, 'info': True})
    if pw_path:
        from .pipeline import pw_book_risk
        risk = pw_book_risk(pw_path, root)
        if risk:
            out.append({'key': 'pw', 'n': 1, 'title': '密码本放在归档库里', 'detail': risk, 'on': False,
                        'info': True})
    return {'kind': 'library', 'root': root, 'only_person': root != path, 'people': len(persons),
            'items': out, 'files': files, 'todo': sum(1 for it in out if it['n'] and not it.get('info'))}


def _ledger_dups(root, only, skip):
    """归档记录里同一人名下内容相同的文件(字节相同,或记过的内容摘要相同):留最早的,其余列出。
    返回 [(路径, 留下的那份相对路径, 判断)]。"""
    from .kickdup import HOW_FMT, HOW_SAME, _in_copy_dir
    from .library import parse_folder
    from .samecontent import no_data, same_source
    if not os.path.isfile(os.path.join(root, LEDGER_NAME)):
        return []
    seen, out = {}, []
    skip = {os.path.normcase(x) for x in skip}
    for st in Library(root).current_files().values():
        if st['gone'] or (only and st['folder'] not in only) or _in_copy_dir(st['path']):
            continue
        full = os.path.join(root, st['path'])
        if not os.path.isfile(long_path(full)) or os.path.normcase(full) in skip:
            continue
        who = [w for w in parse_folder(st['folder'] or '') if w]
        me = (st.get('name') or os.path.basename(st['path']), st.get('unit') or '')
        keys = [(kind, k) for kind, k in (('s', st.get('sha1')), ('c', st.get('ckey'))) if k]
        hit = None
        for kind, k in keys:
            cands = seen.get((st['folder'], kind, k))
            if cands:
                blank = st['empty'] or no_data(full, who)
                kept = next((p for p, src in cands if same_source(me, src, blank, who)), None)
                if kept:
                    hit = (kept, HOW_SAME if kind == 's' else HOW_FMT)
                    break
        if hit:
            out.append((full, hit[0], hit[1]))
            continue
        for kind, k in keys:
            seen.setdefault((st['folder'], kind, k), []).append((st['path'], me))
    return out


def _maybe_flow(path, n_tables):
    """「未分类」里的表格是不是流水(开户信息、说明表不算,免得每次体检都报「没清洗」)。
    只读小文件;大文件、或表格太多时不细看,按流水算。"""
    if n_tables > 300:
        return True
    try:
        if os.path.getsize(long_path(path)) > 8 * 1024 * 1024:
            return True
        from .accounts import _read
        b = _read(path)
        if b is None:
            return False
        from . import parse_cache
        p = parse_cache.parse_flow(os.path.basename(path), b)
        return bool(p.res and p.res.records)
    except Exception:
        return False


def _person_of(root, f):
    rel = os.path.relpath(f, root)
    return rel.split(os.sep)[0]


def _archive_loose(root, items, make_opts, log, progress, cancel):
    """根目录手动放进来的东西:先挪进「手动放入的材料」,当作材料归档进归档库;原件备份挪到根目录。"""
    import datetime
    import shutil
    from .pipeline import BACKUP_PREFIX, JobOptions, run_job
    from .util import unique_path
    stage = unique_path(root, LOOSE_DIR)
    os.makedirs(long_path(stage), exist_ok=True)
    for p in items:
        try:
            shutil.move(long_path(p), long_path(os.path.join(stage, os.path.basename(p))))
        except OSError as e:
            log(f'  [提示] {os.path.basename(p)} 挪不动,跳过:{e}')
    if make_opts:
        opts = make_opts([stage], root)
    else:
        from .roster import Roster
        opts = JobOptions([stage], root, Roster(), unit_mode='category', auto_id=True, empty_detect=True,
                          short_names=True, account_summary=True, tidy_flows=True, lib_roster=True)
    opts.inputs, opts.out_dir, opts.preview, opts.extract_info = [stage], root, False, False
    got = {}
    log(f'\n手动放进来的 {len(items)} 项,按人归档进去...')
    run_job(opts, log, progress or (lambda *a: None), lambda *a: None, cancel_event=cancel,
            done_cb=lambda s: got.update(s))
    # 备份挪到根目录,「手动放入的材料」搬空了就删掉
    stamp = f'{datetime.datetime.now():%Y%m%d_%H%M%S}'
    for b in got.get('backups') or []:
        if os.path.isdir(long_path(b)):
            dst = unique_path(root, BACKUP_PREFIX + stamp)
            shutil.move(long_path(b), long_path(dst))
            got['backups'] = [dst]
    try:
        for r, _d, _f in sorted(os.walk(long_path(stage)), key=lambda x: -len(x[0])):
            if not os.listdir(r):
                os.rmdir(r)
    except OSError:
        pass
    return got


def run(scan, keys, summary=True, log=print, progress=None, cancel=None, monitor=None, workers=None,
        make_opts=None):
    """按勾选处理,日志另存一份在归档库「分类日志_体检_时间.txt」(卡住、出错时能看到做到哪一步)。"""
    import datetime
    import time
    path = os.path.join(scan['root'], f'分类日志_体检_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt')
    try:
        fh = open(long_path(path), 'w', encoding='utf-8')
    except OSError:
        fh = None

    def tee(m):
        log(m)
        if fh is not None:
            try:
                fh.write(f'{time.strftime("%H:%M:%S")} {m}\n')
                fh.flush()
            except (OSError, ValueError):
                pass
    try:
        return _run(scan, keys, summary, tee, progress, cancel, monitor, workers, make_opts)
    except Exception as e:
        tee(f'[错误] {e}')
        raise
    finally:
        if fh is not None:
            fh.close()


def _run(scan, keys, summary=True, log=print, progress=None, cancel=None, monitor=None, workers=None,
         make_opts=None):
    """按勾选处理(认领由界面另行先列清单;命令行另调 claim.run)。返回和 run_on_folder 相似的结果。
    make_opts(inputs, out_dir) → JobOptions:归档手动放进来的材料时用(界面传当前设置)。"""
    from . import accounts as A
    root = scan['root']
    keys = set(keys)
    files = scan['files']
    res = {'kind': 'checkup', 'summaries': [], 'tidied': 0, 'no_flow': [], 'failed': [], 'cancelled': False,
           'skipped': [], 'synced': None, 'people': 0, 'loose': None, 'info': None}
    if 'loose' in keys and files.get('loose'):
        res['loose'] = _archive_loose(root, files['loose'], make_opts, log, progress, cancel)
        if res['loose'].get('cancelled'):
            res['cancelled'] = True
            return res
        files = inspect(scan.get('input') or root)['files']
        keys |= {'extract'}
    if 'regroup' in keys and files.get('regroup'):
        from . import regroup
        regroup.apply(root, files['regroup'], log)
        # 挪完重新体检:流水换了位置,接着清洗、重做汇总表
        again = inspect(scan.get('input') or root)
        files = again['files']
        keys |= {'untidied', 'stale'}
    if 'sync' in keys and not scan.get('only_person'):
        st = Library(root, log).sync(cancel)
        res['synced'] = st
        log(f'同步归档记录:挪动 / 改名 {st["moved"]} 个,已删除 {st["gone"]} 个,手动放进来的 {st["unregistered"]} 个。')
    if 'dup' in keys and (files.get('dup') or files.get('dup_other')):
        from . import dupfiles
        from .kickdup import record, write_report
        lib = Library(root)
        moved = list(files.get('dup') or []) + [x[0] for x in files.get('dup_other') or []]
        for f in files.get('dup') or []:
            record(lib, _person_of(root, f), os.path.basename(f), '', '银行流水的副本 / 节选', '',
                   os.path.relpath(os.path.join(os.path.dirname(f), dupfiles.COPY_DIR, os.path.basename(f)), root))
        for f, kept, how in files.get('dup_other') or []:
            record(lib, _person_of(root, f), os.path.basename(f), '', how, kept,
                   os.path.relpath(os.path.join(os.path.dirname(f), dupfiles.COPY_DIR, os.path.basename(f)), root))
        dupfiles.move_copies(root, moved, log)
        res['dup_report'] = write_report(lib, root, log)
        files = dict(files)
        stale_now = set(files.get('stale') or [])
        for f in moved:
            stale_now.add(os.path.join(root, _person_of(root, f)))
        files['stale'] = sorted(stale_now)
        gone = set(moved)
        for k in ('pending', 'untidied', 'pivot', 'unc_tidy'):
            files[k] = [f for f in files.get(k) or [] if f not in gone]
        keys |= {'stale'}
    only = set()
    for k in ('pending', 'untidied', 'pivot', 'unc_tidy'):
        if k in keys:
            only |= set(files.get(k) or [])
    stale = set(files.get('stale') or []) if 'stale' in keys else set()
    if not only and not stale:
        _extract(root, keys, files, res, log, progress, cancel)
        return res
    unc = os.path.join(root, UNCLS)
    persons = {}
    for f in only:
        top = os.path.join(root, _person_of(root, f))
        persons[top] = '' if top == unc else FLOW_SUB
    for p in stale:
        persons.setdefault(p, FLOW_SUB)
    # 有流水要整理的人顺带重做汇总表(csv / xls 转成 xlsx 后汇总表里的文件名要跟着改)
    items = [(p, sub, bool(sub)) for p, sub in sorted(persons.items())]
    no_summary = {unc} | ({p for p, sub in persons.items() if sub} if not summary else set())
    res['people'] = sum(1 for p in persons if p != unc)
    log(f'一键处理:{len(only)} 份流水要整理,{len(stale)} 个人的账户汇总表要重做,涉及 {res["people"]} 个人员/企业'
        + ('和「未分类」' if unc in persons else '') + '。')
    try:
        got = A.clean_many(items, summary=True, tidy=bool(only), log=log, progress=progress, cancel=cancel,
                           workers=workers, monitor=monitor, only=only, no_summary=no_summary)
    except A.Cancelled:
        res['cancelled'] = True
        log('已取消。已处理的保留,没做完的没有改动。')
        return res
    res['pending'] = A.record_pending(root, items, got)
    for g in got.values():
        res['tidied'] += g['tidied']
        res['skipped'].extend(fp for fp, *_ in g['skipped'])
        if g['out']:
            res['summaries'].append(g['out'])
        if g['error']:
            res['failed'].append(g['error'])
    log(f'完成:整理流水 {res["tidied"]} 份,账户汇总表 {len(res["summaries"])} 份'
        + (f';{res["pending"]} 份大流水留在待整理清单' if res.get('pending') else '') + '。')
    _extract(root, keys, files, res, log, progress, cancel)
    if not res.get('cancelled'):
        from . import export_pkg
        export_pkg.refresh(root, log=log, progress=progress, cancel=cancel)
    return res


def _extract(root, keys, files, res, log, progress, cancel):
    if 'extract' not in keys or (not files.get('extract') and not res.get('loose')) or res.get('cancelled'):
        return
    from . import info_extract
    try:
        res['info'] = info_extract.run(root, log=log, progress=progress, cancel=cancel)
    except Exception as e:
        log(f'[提示] 人员信息表没生成:{e}')
