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
  putback   你自己建的文件夹被旧版拆开过:放回原样(见 putback.py)
  loose     直接放在归档库根目录的文件(手动放进来的新材料):按人归档进去
  own       你自己建的文件夹:默认不动,勾了才按人归档
  extract   人员信息表还没有,或比归档库里的表格旧
  pw        密码本放在归档库里

每一项都返回(n=0 表示 ✓ 正常),界面列出全部检查项。
"""

import os

from . import keep, layout
from .accounts import (FLOW_SUB, BOOK_PREFIX, SUMMARY_PREFIX, UNCLS, _is_tidied_path, flow_files, load_pending,
                       plan_folder)
from .library import Library
from .util import long_path

KEYS = ('putback', 'loose', 'own', 'regroup', 'sync', 'pending', 'untidied', 'pivot', 'stale', 'dup', 'unc_tidy', 'extract', 'package', 'claim')
DEFAULT_ON = {'loose', 'regroup', 'sync', 'pending', 'untidied', 'pivot', 'stale', 'unc_tidy', 'extract', 'package'}
# 认领要先看清单,默认不勾
from .putback import LOOSE_DIR  # noqa: E402


def _loose_items(root):
    """直接放在归档库最外层的单个文件(不是本软件生成的)。你自己建的文件夹不算,见 layout.own_dirs。"""
    from .library import _TOOL_FILES
    try:
        names = sorted(os.listdir(long_path(root)))
    except OSError:
        return []
    from . import leftover
    return leftover.files(root, top=True) + [os.path.join(root, n) for n in names
            if not n.startswith(('.', '~$', *_TOOL_FILES)) and n not in ('Thumbs.db', 'desktop.ini', *keep.NAMES)
            and not n.endswith('.tmp') and os.path.isfile(long_path(os.path.join(root, n)))]


def _ledger_root(path):
    path = os.path.normpath(path)
    up = os.path.dirname(path)
    if layout.in_place(path) or (keep.has_ledger(up) and path in layout.own_dirs(up)):
        return path if layout.is_root(path) else ''       # 归档库里你自己建的文件夹:单独选它就按你的分法就地整理
    for d in (path, os.path.dirname(path), os.path.dirname(os.path.dirname(path))):
        if d and layout.is_root(d):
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
    """体检。不是归档库的文件夹(自己分好的、手工整理的)按就地整理看:kind = 'folder',见 layout。"""
    path = os.path.normpath(path or '')
    if path and os.path.isdir(long_path(path)) and not _ledger_root(path) and plan_folder(path)[0] == 'plain':
        with layout.assume(path):
            return dict(_inspect(path, pw_path), kind='folder')
    return _inspect(path, pw_path)


def will_write(scan, keys):
    """按勾选处理会改写哪些已有的文件(改写前要存一份)。"""
    root, files = scan['root'], scan['files']
    out = [f for k in ('pending', 'untidied', 'pivot', 'unc_tidy') if k in keys for f in files.get(k) or []]
    out += [p for p in (keep.find(root, n) for n in keep.NAMES if n not in (keep.LEDGER, layout.MARKER)) if os.path.isfile(long_path(p))]
    for d in [root] + [layout.flow_dir(p) for p in scan.get('persons') or []]:
        try:
            names = os.listdir(long_path(d))
        except OSError:
            continue
        out += [os.path.join(d, n) for n in names if n.endswith(('.xlsx', '.json')) and
                (n.startswith((SUMMARY_PREFIX, BOOK_PREFIX)) or (d == root and layout._is_tool(n) and n not in keep.NAMES))]
    return out


def _inspect(path, pw_path=''):
    """体检。返回 {'kind', 'root', 'people', 'items': [{key, n, title, detail, on}], 'files': {...}}。
    kind:'library' 本软件的归档库(或其中某个人)/ 'material' 当作材料归档 / 'missing' 不存在。"""
    path = os.path.normpath(path or '')
    if not path or not os.path.isdir(long_path(path)):
        return {'kind': 'missing', 'root': path, 'people': 0, 'items': [], 'files': {}}
    root = _ledger_root(path)
    if root and root != path:
        # 选的是归档库里的某个人(或他的「银行流水」):只看这个人
        kind, items = plan_folder(path)
        persons = [it[0] for it in items if os.path.basename(it[0]) != UNCLS]
    else:
        kind, items = plan_folder(path)
        root = path
        persons = [it[0] for it in items if os.path.basename(it[0]) != UNCLS]
    files = {k: [] for k in KEYS}
    stale = []
    pend = {os.path.normcase(e['path']): e for e in load_pending(root)}
    from . import pivot as PV
    from .accounts import DUP_KIND
    from .own_account import is_current as own_current
    by_digest = {}
    mine = layout.in_place(root)
    for pdir in persons:
        fd = layout.flow_dir(pdir)
        det = {}
        listed = _summary_files(fd, det)
        flows = flow_files(fd)
        if mine and flows:                       # 自己分的文件夹里什么表都有:只管流水和开户信息
            known = set(listed or ())
            flows = [f for f in flows if os.path.basename(f) in known or _is_tidied_path(f) or _bankish(f)]
        for f in flows:
            nm = os.path.basename(f)
            if (listed or {}).get(nm) == DUP_KIND:
                files['dup'].append(f)
            dg = det.get(nm, ('', ''))[1]
            if dg and (listed or {}).get(nm) != DUP_KIND:
                by_digest.setdefault(dg, []).append(f)
        names = {os.path.basename(f) for f in flows}
        if (flows and listed is None) or (listed is not None and set(listed) != {os.path.basename(f) for f in flow_files(fd)}):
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
                if (listed or {}).get(os.path.basename(f), '交易流水' if not mine or _maybe_flow(f, 1) else '') == '交易流水':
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
    files['regroup'] = [] if mine else regroup.plan(root, only_p)
    if root == path:
        missing = _sync_counts(root)
    else:
        missing = 0
    files['sync'] = missing
    top = root == path and not mine
    files['loose'] = _loose_items(root) if top else []
    files['own'] = layout.own_dirs(root) if top else []
    from . import putback
    back = putback.plan(root) if top else {'tops': []}
    flat = putback.flattened(root) if back['tops'] else []
    files['putback'] = back['tops']
    if back['tops']:                            # 要放回原样的:里面的压缩包由放回原样处理,不再归档一遍
        files['loose'] = [f for f in files['loose'] if os.path.dirname(f) == root]
    from . import info_extract
    from . import export_pkg, tidyup
    old = root == path and not mine and tidyup.is_old(root)
    ex_stale, ex_why = info_extract.is_stale(root) if root == path else (False, '')
    pk_stale, pk_why = export_pkg.is_stale(root) if root == path else (False, '')
    if old and pk_stale:                        # 新版数据包还没有的,信息表也是旧版做的
        ex_stale, ex_why = True, '是旧版归档时做的,新版多了关联人、行程、财产等内容'
    if pk_stale and not export_pkg.made_at(root) and not (old or mine):
        pk_stale = False                        # 没导出过、也不是旧版的:是你关掉的,不提醒
    if pk_stale and export_pkg.made_at(root) and not ex_stale:
        ex_stale, ex_why = True, pk_why                 # 拷进来的旧文件,修改时间比表早,按数据包里的文件清单才看得出
    has_people = bool(persons)
    files['package'] = 1 if pk_stale and has_people else 0
    if old:
        known = {os.path.normcase(os.path.join(root, st['path'])): os.path.join(root, st['path'])
                 for st in Library(root).current_files().values() if not st['gone']}
        files['claim'] = list(known.values()) + [f for f in files['claim'] if os.path.normcase(f) not in known]
    files['extract'] = 1 if (ex_stale and has_people) else 0

    def people_of(lst):
        return len({_person_of(root, f) for f in lst})
    out = []

    def add(key, n, title, detail, ok=''):
        out.append({'key': key, 'n': n, 'title': title, 'detail': detail if n else ok,
                    'on': bool(n) and key in DEFAULT_ON, 'quiet': key == 'own'})
    add('putback', len(back['tops']), '你自己建的文件夹被旧版拆开过,放回原样',
        '以前的版本整理时把它们当成新材料归到了别处:' + '、'.join(back['tops'][:4]) + (' 等' if len(back['tops']) > 4 else '')
        + '。勾上就按原来的结构和文件名放回最外层,当时归到别处的那几份收进备份;做完可以退回'
        + (f'。另有 {len(flat)} 份可能是从你在人员文件夹里建的子文件夹挪出来的,原来的子文件夹没有记录,不会动:' + '、'.join(flat[:5])
           + (' 等,全部见日志' if len(flat) > 5 else '') if flat else ''),
        '没有被拆开过的')
    ow = files['own']
    lz = files['loose']
    add('loose', len(lz), '归档库最外层有直接放进来的文件',
        '直接放在归档库根目录的:' + '、'.join(os.path.basename(x) for x in lz[:4]) + (' 等' if len(lz) > 4 else '')
        + '。按人归档进去(压缩包会解压),银行流水接着清洗;原件先备份在「软件记录」里的「原文件备份_时间」',
        '归档库根目录没有手动放进来的文件')
    add('own', len(ow), '你自己建的文件夹(默认不动)',
        '、'.join(os.path.basename(x) for x in ow[:4]) + (' 等' if len(ow) > 4 else '')
        + '。不勾就原样不动。勾上才会把里面的文件拆开、按人归档。只想清洗里面的流水:在上面单独选这个文件夹,会按你的分法就地整理',
        '没有')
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
    add('package', files['package'], '案件数据包要更新', pk_why + ':重新导出「案件数据包」、流水总表、共同对手表,Case Intel 选中这个文件夹就能导入',
        '案件数据包和这里的文件对得上' if export_pkg.made_at(root) else '没有案件数据包' if root == path else '只看一个人时不检查')
    if old:
        add('claim', len(files['claim']), '旧版归档的:按新版规则重新识别',
            f'{len(files["claim"])} 份文件重新认一遍:「未分类」里现在认得出的放到人,几个人的汇总表按人拆开,只有证号的文件夹补上姓名,放错类型的改过来。'
            '先列清单给你确认;你自己挪动过的不动')
        out[-1]['on'] = True
    else:
        add('claim', len(files['claim']), '认领「未分类」',
            f'「未分类」里有 {len(files["claim"])} 份文件:按文件名、表格里写的姓名证号、开户信息的卡号认出是谁,'
            '放到那个人 —— 会先列清单给你确认', '「未分类」里没有能认领的文件')
    if mine:
        zips = _archives(root)
        if zips:
            out.append({'key': 'zip', 'n': len(zips), 'title': '有压缩包没解压', 'on': False, 'info': True,
                        'detail': '、'.join(zips[:4]) + (' 等' if len(zips) > 4 else '') + ':就地整理不解压。先自己解压,或改用「按软件的规则重新归档」'})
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
    return {'kind': 'folder' if mine else 'library', 'root': root, 'only_person': root != path, 'people': len(persons), 'persons': persons,
            'old': old, 'items': out, 'files': files, 'todo': sum(1 for it in out if it['n'] and not it.get('info') and not it.get('quiet'))}


def _ledger_dups(root, only, skip):
    """归档记录里同一人名下内容相同的文件(字节相同,或记过的内容摘要相同):留最早的,其余列出。
    返回 [(路径, 留下的那份相对路径, 判断)]。"""
    from .kickdup import HOW_FMT, HOW_SAME, _in_copy_dir
    from .library import parse_folder
    from .samecontent import no_data, same_source
    if not keep.has_ledger(root):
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


def _bankish(path):
    """是流水或开户信息(自己分的文件夹里什么表都有)。"""
    if _maybe_flow(path, 1):
        return True
    try:
        from . import parse_cache
        from .accounts import _read
        return any(r.get('account_no') or r.get('card_no') for r in parse_cache.parse_opening(os.path.basename(path), _read(path) or b''))
    except Exception:
        return False


def _archives(root):
    from .extract import archive_kind
    out = []
    for d in layout.people(root):
        for _r, dirs, names in layout.walk(d):
            dirs[:] = [x for x in dirs if not x.startswith('.')]
            out += [n for n in names if archive_kind(n)]
    return out


def _person_of(root, f):
    parts = os.path.relpath(f, root).split(os.sep)
    if layout.in_place(root) and (len(parts) == 1 or not layout.split_by_sub(root)):
        return layout.label(root)               # 整个文件夹算一个人的,或最外层散放的
    return parts[0]


def _archive_loose(root, items, make_opts, log, progress, cancel):
    """根目录手动放进来的东西:先挪进「手动放入的材料」,当作材料归档进归档库;原件备份挪到归档库的「软件记录」。"""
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
    # 备份挪到「软件记录」;没轮到处理的搬回原处,解压过的压缩包收进备份
    bk = os.path.join(keep.folder(root), f'{BACKUP_PREFIX}归档前_{datetime.datetime.now():%Y%m%d_%H%M%S}')
    for b in got.get('backups') or keep.backups(stage):
        if os.path.isdir(long_path(b)):
            bk = unique_path(os.path.dirname(bk), os.path.basename(bk))
            shutil.move(long_path(b), long_path(bk))
            got['backups'] = [bk]
    undone = got.get('cancelled') or not got
    for r, dirs, files in os.walk(long_path(stage)):
        dirs[:] = [d for d in dirs if d != keep.DIR]
        for f in files:
            rel = os.path.relpath(os.path.join(r, f), long_path(stage))
            dst = os.path.join(root if undone else bk, rel)
            try:
                os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
                shutil.move(os.path.join(r, f), long_path(unique_path(os.path.dirname(dst), os.path.basename(dst))))
            except OSError as e:
                log(f'  [提示] {rel} 留在了「{os.path.basename(stage)}」:{e}')
    try:
        for r, _d, _f in sorted(os.walk(long_path(stage)), key=lambda x: -len(x[0])):
            if not os.listdir(r):
                os.rmdir(r)
    except OSError:
        pass
    return got


def run(scan, keys, summary=True, log=print, progress=None, cancel=None, monitor=None, workers=None,
        make_opts=None):
    """按勾选处理,日志另存一份在归档库的「软件记录/日志」(卡住、出错时能看到做到哪一步)。"""
    import datetime
    import time
    keep.settle(scan['root'], log)
    try:
        path = keep.log_path(scan['root'], f'分类日志_体检_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt')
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
        res = _run(scan, keys, summary, tee, progress, cancel, monitor, workers, make_opts)
        from . import leftover
        left = res['left_loose'] = leftover.clean(scan['root'])
        if left:
            tee(f'[提示] 「{LOOSE_DIR}」里还剩 {len(left)} 个文件没有归档:' + '、'.join(os.path.basename(f) for f in left[:20])
                + (' 等' if len(left) > 20 else ''))
        return res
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
    todo = [x for k in ('loose', 'own') if k in keys for x in files.get(k) or []]
    if todo:
        res['loose'] = _archive_loose(root, todo, make_opts, log, progress, cancel)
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
        _package(root, keys, files, res, log, progress, cancel)
        return res
    unc = os.path.join(root, UNCLS)
    persons = {}
    for f in only:
        top = layout.dir_of(root, _person_of(root, f))
        persons[top] = '' if top == unc else layout.flow_sub(top)
    for p in stale:
        persons.setdefault(p, layout.flow_sub(p))
    # 有流水要整理的人顺带重做汇总表(csv / xls 转成 xlsx 后汇总表里的文件名要跟着改)
    items = [(p, sub, bool(layout.holder_name(p) if layout.in_place(root) else sub)) for p, sub in sorted(persons.items())]
    no_summary = {unc} | (set(persons) if not summary else set())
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
        res['ask'] = res.get('ask', 0) + len((g['r'] or {}).get('likely') or ())
        res['skipped'].extend(fp for fp, *_ in g['skipped'])
        if g['out']:
            res['summaries'].append(g['out'])
        if g['error']:
            res['failed'].append(g['error'])
    log(f'完成:整理流水 {res["tidied"]} 份,账户汇总表 {len(res["summaries"])} 份'
        + (f';{res["pending"]} 份大流水留在待整理清单' if res.get('pending') else '') + '。')
    _extract(root, keys, files, res, log, progress, cancel)
    _package(root, keys, files, res, log, progress, cancel, True)
    return res


def _package(root, keys, files, res, log, progress, cancel, changed=False):
    """该更新的更新;没勾、但流水或信息表重做过的,已有的数据包也跟着更新。"""
    from . import export_pkg
    if res.get('cancelled'):
        return
    if 'package' in keys and files.get('package'):
        try:
            res['package'] = export_pkg.export(root, log=log, progress=progress, cancel=cancel)
        except Exception as e:  # noqa: BLE001
            log(f'[提示] 案件数据包没更新:{e}')
    elif changed or res.get('info'):
        export_pkg.refresh(root, log=log, progress=progress, cancel=cancel)


def _extract(root, keys, files, res, log, progress, cancel):
    if 'extract' not in keys or (not files.get('extract') and not res.get('loose')) or res.get('cancelled'):
        return
    from . import info_extract
    try:
        res['info'] = info_extract.run(root, log=log, progress=progress, cancel=cancel)
    except Exception as e:
        log(f'[提示] 人员信息表没生成:{e}')
