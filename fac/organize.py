# -*- coding: utf-8 -*-
"""「文件整理」模式:把下载目录/移动硬盘里积攒的杂乱文件按类型+时间整理好,
同时做一次文件体检(重复、旧版本、垃圾、大文件、空文件夹)。

与「按人归档」共用同一套回调契约(log / progress / confirm_cb / cancel_event /
done_cb),因此界面的预览、手动改分、进度、取消、日志全部原样复用。

默认是"移动"(整理硬盘用复制要双倍空间),每一步都写进撤销台账,可一键还原。
"""

import os
import shutil
import datetime
import traceback

from .util import long_path, unique_path, safe_rel_path
from .filetypes import categorize, detect_source, ext_of
from .filedate import best_date
from .rules import match_rules
from . import health
from . import keep
from .health import _safe_mtime
from .undo import Journal, default_journal_path
from .report import write_organize_report
from . import history
from . import project as proj

# 体检专用文件夹(优先级高于常规布局)
BUCKET_JUNK = '可清理'
BUCKET_DUP = '重复文件'
BUCKET_OLD = '旧版本'
BUCKET_LARGE = '大文件'
BUCKET_PROJECT = proj.BUCKET_PROJECT

LAYOUT_PRESETS = [
    ('{类别}', '只按类型(文档/图片/视频…)'),
    ('{类别}/{年}', '类型 → 年份(推荐:找特定类型的东西)'),
    ('{年}/{类别}', '年份 → 类型(推荐:回忆某年做过什么)'),
    ('{类别}/{年月}', '类型 → 年月(文件特别多时)'),
    ('{来源}/{类别}', '来源(微信/截图/相机…) → 类型'),
    ('{原目录}/{类别}', '保留原来的文件夹名 → 类型(项目/课程资料适用)'),
    ('{类别}/{大小档}', '类型 → 大小档(找占空间的东西)'),
]


class Cancelled(Exception):
    pass


class OrganizeOptions:
    """一次文件整理任务的全部参数。"""

    def __init__(self, inputs, out_dir,
                 layout='{类别}/{年}',
                 op_mode='move',                # move | copy
                 preview=True,
                 rules=None,
                 find_dup=True, find_versions=True, find_junk=True,
                 separate_large=False, large_threshold=100 * 1024 * 1024,
                 clean_empty_dirs=True,
                 skip_hidden=True,
                 date_source='auto',       # auto=拍摄/文件名日期优先 | mtime
                 scan_only=False,          # 只体检出报告,不移动任何文件
                 purge=None,               # 完成后删到回收站的桶名集合
                 extract_archives=False,   # 先把压缩包解开再一起整理
                 keep_projects=True,       # 代码/工程目录整体保留不打散
                 min_dup_size=None,        # 查重最小体积(None=用默认 10KB)
                 keep_origin_dir=True,     # 体检桶里保留原目录名一层,便于核对
                 library_mode='keep'):     # 遇到「按人归档」的归档库:keep|organize|ask
        self.inputs = list(inputs)
        self.out_dir = out_dir
        self.layout = layout or '{类别}/{年}'
        self.op_mode = 'copy' if op_mode == 'copy' else 'move'
        self.preview = preview
        self.rules = list(rules or [])
        self.find_dup = find_dup
        self.find_versions = find_versions
        self.find_junk = find_junk
        self.separate_large = separate_large
        self.large_threshold = int(large_threshold or 0)
        self.clean_empty_dirs = clean_empty_dirs
        self.skip_hidden = skip_hidden
        self.date_source = date_source if date_source in ('auto', 'mtime') \
            else 'auto'
        self.scan_only = scan_only
        # 可选值:'可清理' / '重复文件' / '旧版本'
        self.purge = set(purge or ())
        self.extract_archives = extract_archives
        self.keep_projects = keep_projects
        self.min_dup_size = (health.DEFAULT_MIN_DUP_SIZE
                             if min_dup_size is None else int(min_dup_size))
        self.keep_origin_dir = keep_origin_dir
        self.library_mode = library_mode if library_mode in ('keep', 'organize', 'ask') \
            else 'keep'


class OrganizeItem:
    """一个文件的整理计划。字段与「按人归档」的 PlanItem 对齐,
    以便复用界面的预览表格与手动改分。"""

    __slots__ = ('src', 'fname', 'unit', 'action', 'targets', 'via', 'size',
                 'date', 'from_archive')

    def __init__(self, src, fname, unit, targets, via, size=0, date=0.0,
                 from_archive=False, action='place'):
        self.src = src
        self.fname = fname
        self.unit = unit          # 来源:原目录名(或识别出的微信/截图等)
        self.action = action      # place=单个文件 | project=整个项目目录
        self.targets = targets    # 相对目标路径列表,如 ['文档/2023']
        self.via = via            # 分类依据
        self.size = size
        self.date = date          # 判定出的文件日期(时间戳)
        self.from_archive = from_archive   # 解压产生的新文件

    def display_target(self):
        if self.action == 'project':
            return '整体保留 → ' + '、'.join(self.targets)
        return '、'.join(self.targets)


# ---------- 布局模板 ----------

def size_bucket(size: int) -> str:
    """把文件大小归入档位,便于快速找出占空间的东西。"""
    mb = (size or 0) / (1024 * 1024)
    if mb >= 1024:
        return '超大(1GB以上)'
    if mb >= 100:
        return '大(100MB-1GB)'
    if mb >= 10:
        return '中(10-100MB)'
    if mb >= 1:
        return '小(1-10MB)'
    return '微(1MB以下)'


def render_layout(layout: str, fname: str, mtime: float, source=None,
                  src_path=None, size=0, origin_dir=None) -> str:
    """把模板渲染成相对路径,如 '文档/2023'。"""
    try:
        dt = datetime.datetime.fromtimestamp(mtime)
    except (OSError, OverflowError, ValueError):
        dt = datetime.datetime.now()
    ext = ext_of(fname)
    values = {
        '{类别}': categorize(fname),
        '{年}': f'{dt.year}',
        '{年月}': f'{dt.year}-{dt.month:02d}',
        '{来源}': source or '其他来源',
        '{扩展名}': ext.upper() if ext else '无扩展名',
        '{大小档}': size_bucket(size),
        '{原目录}': (origin_dir or
                     (os.path.basename(os.path.dirname(src_path))
                      if src_path else '')) or '根目录',
    }
    out = layout
    for k, v in values.items():
        out = out.replace(k, v)
    return safe_rel_path(out)


# ---------- 收集文件 ----------

def find_libraries(inputs, out_dir=None):
    """找出输入里的「按人归档」归档库(含 归档记录.jsonl 的文件夹),最外层为准。"""
    from .library import LEDGER_NAME
    found = []
    for p in inputs:
        p_abs = os.path.abspath(p)
        if not os.path.isdir(p_abs):
            continue
        for root, dirs, names in os.walk(p_abs):
            if LEDGER_NAME in names or keep.has_ledger(root):
                found.append(os.path.abspath(root))
                dirs[:] = []
    return found


def _within(path, roots):
    ap = os.path.abspath(path)
    return any(ap == r or ap.startswith(r + os.sep) for r in roots)


def collect_files(inputs, out_dir, skip_hidden=True, log=None,
                  project_roots=None, skip_roots=None):
    """遍历输入目录收集文件。返回 [(path, size, mtime), …]。

    整理结果目录本身会被跳过(除非它就是输入目录 —— 即"原地整理")。"""
    out_abs = os.path.abspath(out_dir)
    project_roots = set(project_roots or ())
    skip_roots = [os.path.abspath(r) for r in (skip_roots or ())]
    in_roots = {os.path.abspath(p) for p in inputs}
    in_place = out_abs in in_roots        # 原地整理:不能把输出目录整个跳过
    files, seen = [], set()

    def _hidden(name):
        return skip_hidden and (name.startswith('.') or name.startswith('~$'))

    for p in inputs:
        p_abs = os.path.abspath(p)
        if skip_roots and _within(p_abs, skip_roots):
            continue                      # 归档库:保持不动
        if os.path.isfile(p_abs):
            _add(files, seen, p_abs)
            continue
        if not os.path.isdir(p_abs):
            if log:
                log(f'  [提示] 跳过无法识别的输入: {p}')
            continue
        for root, dirs, names in os.walk(p_abs):
            root_abs = os.path.abspath(root)
            if not in_place and (root_abs == out_abs or
                                 root_abs.startswith(out_abs + os.sep)):
                dirs[:] = []
                continue
            if root_abs in project_roots:
                dirs[:] = []          # 项目目录整体搬运,内部不逐个收集
                continue
            if skip_roots and _within(root_abs, skip_roots):
                dirs[:] = []          # 归档库:保持不动
                continue
            dirs[:] = [d for d in dirs if d != keep.DIR]
            if skip_hidden:
                dirs[:] = [d for d in dirs if not d.startswith('.')]
            for n in names:
                if _hidden(n) and not n.startswith('~$'):
                    continue      # 隐藏文件跳过;~$ 临时文件留给体检环节处理
                _add(files, seen, os.path.join(root_abs, n))
    return files


def _add(files, seen, path):
    if path in seen:
        return
    # 工具自己产生的台账/报告/日志不参与整理
    base = os.path.basename(path)
    if base.startswith(('整理台账_', '整理报告', '分类日志_', '反馈核对表',
                        '文件名对照表')) \
            or base in ('整理历史.db', '归档记录.jsonl'):
        return
    try:
        st = os.stat(long_path(path))
    except OSError:
        return
    seen.add(path)
    files.append((path, st.st_size, st.st_mtime))


# ---------- 生成整理计划 ----------

def build_plan(files, opts, log=None, cancel=None, progress=None,
               from_archive=None, projects=None):
    """体检 + 分类,生成整理计划。返回 (plan, health_stats)。

    from_archive: {解压出的文件路径: 来源压缩包名},用于正确标注来源。"""
    hs = {'dup_groups': 0, 'dup_extra': 0, 'dup_bytes': 0,
          'junk': 0, 'junk_bytes': 0, 'old_versions': 0,
          'large': 0, 'total_bytes': sum(s for _p, s, _m in files)}

    size_pairs = [(p, s) for p, s, _m in files]
    special = {}      # path -> (bucket相对路径, via)

    def _bucket(bucket, path):
        """体检桶里再分一层原目录名,方便核对文件是从哪来的。"""
        if not opts.keep_origin_dir:
            return bucket
        d = os.path.basename(os.path.dirname(path))
        return os.path.join(bucket, d) if d else bucket

    if opts.find_junk:
        for p, reason in health.find_junk(size_pairs, log=log):
            special[p] = (os.path.join(BUCKET_JUNK, reason), f'体检:{reason}')
            hs['junk'] += 1
        hs['junk_bytes'] = sum(s for p, s in size_pairs if p in special)

    if opts.find_dup:
        if progress:
            progress('health', 1, 3)
        # 解压出来的文件不优先当"原件"保留:它们常带压缩包里更早的时间,
        # 否则用户原本散放的那份反而会被挪进「重复文件」
        groups = health.find_duplicates(size_pairs, log=log, cancel=cancel,
                                        min_size=opts.min_dup_size,
                                        avoid_keep=set(from_archive or ()))
        hs['dup_groups'] = len(groups)
        for g in groups:
            keep = g[0]
            try:
                per = os.path.getsize(long_path(keep))
            except OSError:
                per = 0
            for dup in g[1:]:
                if dup in special:
                    continue
                special[dup] = (_bucket(BUCKET_DUP, dup),
                                f'体检:与「{os.path.basename(keep)}」重复')
                hs['dup_extra'] += 1
                hs['dup_bytes'] += per

    if opts.find_versions:
        if progress:
            progress('health', 2, 3)
        for _base, paths in health.find_version_families(size_pairs, log=log):
            # 已被判为重复/垃圾的成员先剔除:否则"正本"会因为副本的时间更新
            # 而被误判成旧版本,导致整个版本族都离开了正常分类目录
            rest = [p for p in paths if p not in special]
            if len(rest) < 2:
                continue
            newest = rest[0]
            for old in rest[1:]:
                special[old] = (_bucket(BUCKET_OLD, old),
                                f'体检:旧版本(最新为「{os.path.basename(newest)}」)')
                hs['old_versions'] += 1

    if progress:
        progress('health', 3, 3)

    plan = []
    date_stats = {}
    from_archive = from_archive or {}

    # 项目/工程目录:整体一个条目,内部结构原样保留
    for root, (kind, n_files, total) in sorted((projects or {}).items()):
        plan.append(OrganizeItem(
            root, os.path.basename(root), kind,
            [os.path.join(BUCKET_PROJECT, safe_rel_path(kind))],
            f'项目:{kind}({n_files} 个文件)', total,
            _safe_mtime(root), False, action='project'))

    for i, (path, size, mtime) in enumerate(files, 1):
        if cancel is not None and cancel.is_set():
            raise Cancelled
        if progress and i % 50 == 0:
            progress('classify', i, len(files))
        fname = os.path.basename(path)
        source = detect_source(fname)
        # 解压出来的文件:归属算作它所在的压缩包,而不是临时解压目录
        arc_name = from_archive.get(path)
        origin_dir = arc_name or os.path.basename(os.path.dirname(path))
        unit = source or origin_dir or '根目录'
        # 真实日期:拍摄时间 → 文件名里的日期 → 修改时间
        fdate, dsrc = best_date(path, fname, mtime, opts.date_source)
        date_stats[dsrc] = date_stats.get(dsrc, 0) + 1

        sp = special.get(path)
        if sp:
            plan.append(OrganizeItem(path, fname, unit, [sp[0]], sp[1],
                                     size, fdate, path in from_archive))
            continue

        if opts.separate_large and opts.large_threshold and \
                size >= opts.large_threshold:
            plan.append(OrganizeItem(
                path, fname, unit, [BUCKET_LARGE],
                f'体检:大文件({health.human_size(size)})', size, fdate,
                path in from_archive))
            hs['large'] += 1
            continue

        if opts.rules:
            r = match_rules(path, opts.rules)
            if r is not None:
                plan.append(OrganizeItem(path, fname, unit, [r.folder()],
                                         f'规则:{r.value}', size, fdate,
                                         path in from_archive))
                continue

        rel = render_layout(opts.layout, fname, fdate, source,
                            src_path=path, size=size, origin_dir=origin_dir)
        plan.append(OrganizeItem(path, fname, unit, [rel],
                                 f'类型:{categorize(fname)}', size, fdate,
                                 path in from_archive))
    if progress:
        progress('classify', len(files), len(files))

    if log and date_stats:
        parts = [f'{k} {v} 个' for k, v in sorted(date_stats.items(),
                                                  key=lambda x: -x[1])]
        log('[日期] 归类依据: ' + '、'.join(parts))

    if opts.separate_large and not opts.find_dup:
        hs['large'] = sum(1 for it in plan if it.targets == [BUCKET_LARGE])
    return plan, hs


# ---------- 执行 ----------

def run_organize(opts: OrganizeOptions, log, progress,
                 confirm_cb=None, cancel_event=None, done_cb=None,
                 ask_password=None, ask_library=None):
    """执行一次文件整理(应在后台线程调用)。"""
    summary = {'files': 0, 'moved': 0, 'copied': 0, 'failed': 0,
               'cancelled': False, 'reports': [], 'journal': '',
               'stats': {}, 'health': {}, 'empty_dirs': 0}
    os.makedirs(opts.out_dir, exist_ok=True)
    log_fp = None
    try:
        log_fp = open(keep.log_path(opts.out_dir, f'分类日志_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt'), 'a', encoding='utf-8')
    except Exception:
        pass

    def tee(msg):
        if log_fp:
            try:
                log_fp.write(msg + '\n')
                log_fp.flush()
            except Exception:
                pass
        log(msg)

    def ck():
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled

    journal = None
    tmp_extract = None
    try:
        # ---- 1. 扫描 ----
        tee('开始扫描文件...')
        progress('scan', 0, 1)
        # 「按人归档」的归档库(含 归档记录.jsonl):默认保持不动,界面上会先询问
        skip_roots = []
        libs = find_libraries(opts.inputs, opts.out_dir)
        if libs:
            decision = opts.library_mode
            if decision == 'ask':
                decision = ask_library(libs) if ask_library else 'keep'
            if decision is None:
                tee('已取消:未移动任何文件。')
                summary['cancelled'] = True
                return
            if decision == 'organize':
                tee(f'[归档库] 发现 {len(libs)} 个按人归档的归档库,按你的选择一起整理。')
            else:
                skip_roots = libs
                tee(f'[归档库] 发现 {len(libs)} 个按人归档的归档库,保持不动、不参与整理:')
                for lp in libs[:10]:
                    tee(f'  {lp}')
        summary['libraries_kept'] = len(skip_roots)
        projects = {}
        if opts.keep_projects:
            projects = proj.find_projects(opts.inputs, opts.out_dir, log=tee)
            projects = {k: v for k, v in projects.items()
                        if not _within(k, skip_roots)}
        files = collect_files(opts.inputs, opts.out_dir,
                              skip_hidden=opts.skip_hidden, log=tee,
                              project_roots=set(projects),
                              skip_roots=skip_roots)
        progress('scan', 1, 1)
        if not files and not projects:
            tee('未找到任何文件。请检查所选路径。')
            return
        tee(f'共发现 {len(files)} 个文件,'
            f'合计 {health.human_size(sum(s for _p, s, _m in files))}。')
        ck()

        # ---- 1b. 可选:先把压缩包解开,内容物一并参与整理 ----
        from_archive = {}
        if opts.extract_archives and not opts.scan_only:
            files, from_archive, tmp_extract = _extract_archives(
                files, opts, tee, ask_password, cancel_event)
            ck()

        # ---- 2. 体检 + 生成计划 ----
        tee('开始文件体检与分类...')
        plan, hs = build_plan(files, opts, log=tee, cancel=cancel_event,
                              progress=progress, from_archive=from_archive,
                              projects=projects)
        summary['health'] = hs
        ck()

        # ---- 3a. 只体检:出一份"有什么问题"的报告,一个文件都不动 ----
        if opts.scan_only:
            tee('\n【只体检模式】不移动任何文件,仅生成报告:')
            tee(f'  文件总数 {len(plan)},'
                f'占用 {health.human_size(hs["total_bytes"])}')
            if hs['dup_extra']:
                tee(f'  重复文件 {hs["dup_extra"]} 个(共 {hs["dup_groups"]} 组),'
                    f'删除可省出 {health.human_size(hs["dup_bytes"])}')
            if hs['junk']:
                tee(f'  垃圾/临时文件 {hs["junk"]} 个,'
                    f'占用 {health.human_size(hs["junk_bytes"])}')
            if hs['old_versions']:
                tee(f'  旧版本文件 {hs["old_versions"]} 个')
            if not (hs['dup_extra'] or hs['junk'] or hs['old_versions']):
                tee('  没有发现重复、垃圾或旧版本文件。')
            reports = write_organize_report(opts.out_dir, plan, hs, tee)
            summary['reports'] = reports
            summary['scan_only'] = True
            summary['scanned'] = len(plan)
            for r in reports:
                tee(f'已生成体检报告: {os.path.basename(r)}')
            tee('如需真正整理,去掉「只体检」勾选后再运行一次。')
            return

        # ---- 3. 预览确认(可手动改分) ----
        if opts.preview and confirm_cb is not None:
            tee(f'已生成整理计划(共 {len(plan)} 个文件),等待确认...')
            if not confirm_cb(plan):
                tee('已取消:未移动任何文件,原目录未改动。')
                summary['cancelled'] = True
                return

        # ---- 4. 执行(边做边写撤销台账) ----
        move = (opts.op_mode == 'move')
        tee(f'开始整理({"移动" if move else "复制"}),'
            f'全过程记入台账,可随时撤销...')
        journal = Journal(default_journal_path(opts.out_dir)).open(
            {'op_mode': opts.op_mode, 'out_dir': os.path.abspath(opts.out_dir),
             'inputs': [os.path.abspath(p) for p in opts.inputs],
             'layout': opts.layout})
        summary['journal'] = journal.path
        stats = summary['stats']
        index_rows = []

        for i, item in enumerate(plan, 1):
            ck()
            progress('place', i, len(plan))
            rel = safe_rel_path(item.targets[0]) if item.targets else '未分类'
            folder = os.path.join(opts.out_dir, rel)
            try:
                if item.action == 'project':
                    _ensure_dir(folder, journal)
                    # 与单文件同理:先判断是否已在目标位置,否则 unique_path
                    # 会因为目标名被自己占着而不断加 (1),重复整理越加越多
                    if os.path.abspath(item.src) == \
                            os.path.abspath(os.path.join(folder, item.fname)):
                        stats[rel] = stats.get(rel, 0) + 1
                        summary['files'] += 1
                        summary['projects'] = summary.get('projects', 0) + 1
                        continue
                    dst = unique_path(folder, item.fname)
                    if move:
                        shutil.move(long_path(item.src), long_path(dst))
                        journal.record('move', item.src, dst)
                        summary['moved'] += 1
                    else:
                        shutil.copytree(item.src, dst)
                        journal.record('copy_tree', item.src, dst)
                        summary['copied'] += 1
                    stats[rel] = stats.get(rel, 0) + 1
                    summary['files'] += 1
                    summary['projects'] = summary.get('projects', 0) + 1
                    index_rows.append((item.fname, item.src, dst, item.size,
                                       rel, item.via))
                    continue
                _ensure_dir(folder, journal)
                # 先判断是否已在目标位置:否则 unique_path 会因为"目标名被
                # 文件自己占着"而加序号,重复整理同一目录时不断产生 (1)(2)
                if os.path.abspath(item.src) == \
                        os.path.abspath(os.path.join(folder, item.fname)):
                    stats[rel] = stats.get(rel, 0) + 1
                    summary['files'] += 1
                    continue          # 已经在正确位置,无需搬动
                dst = unique_path(folder, item.fname)
                if move or item.from_archive:
                    shutil.move(long_path(item.src), long_path(dst))
                    # 解压出来的是新文件:撤销时删掉即可回到原状
                    journal.record('copy' if item.from_archive else 'move',
                                   item.src, dst)
                    summary['moved'] += 1
                else:
                    shutil.copy2(long_path(item.src), long_path(dst))
                    journal.record('copy', item.src, dst)
                    summary['copied'] += 1
                stats[rel] = stats.get(rel, 0) + 1
                summary['files'] += 1
                index_rows.append((item.fname, item.src, dst, item.size,
                                   rel, item.via))
            except Exception as e:
                summary['failed'] += 1
                tee(f'  [错误] 整理失败 {item.fname}: {e}')

        # ---- 5. 清理空文件夹 ----
        if opts.clean_empty_dirs and move:
            roots = [p for p in opts.inputs if os.path.isdir(p)]
            empties = [d for d in health.find_empty_dirs(roots, log=tee)
                       if not _within(d, skip_roots)]
            for d in empties:
                try:
                    os.rmdir(long_path(d))
                    journal.record('rmdir', d, '')
                    summary['empty_dirs'] += 1
                except OSError:
                    pass
            if summary['empty_dirs']:
                tee(f'已清理 {summary["empty_dirs"]} 个空文件夹。')

        # ---- 5b. 可选:把体检挑出来的文件删到回收站 ----
        if opts.purge:
            # 只清理本次整理放进体检桶的文件,并补记进本次台账
            summary['purged'] = _purge_buckets(
                opts, tee, cancel_event, journal_paths=[journal.path],
                writers={journal.path: journal})

        # ---- 6. 汇总 + 整理报告 ----
        tee(f'\n整理完成!共处理 {summary["files"]} 个文件'
            f'({"移动" if move else "复制"} {summary["moved"] or summary["copied"]} 个)。')
        if summary.get('projects'):
            tee(f'{summary["projects"]} 个项目/工程目录已整体保留在'
                f'「{BUCKET_PROJECT}」下(内部结构未打散)。')
        if hs['dup_extra']:
            tee(f'重复文件 {hs["dup_extra"]} 个已归入「{BUCKET_DUP}」,'
                f'确认后删除可省出 {health.human_size(hs["dup_bytes"])}。')
        if hs['junk']:
            tee(f'垃圾/临时文件 {hs["junk"]} 个已归入「{BUCKET_JUNK}」,'
                f'占用 {health.human_size(hs["junk_bytes"])}。')
        if hs['old_versions']:
            tee(f'旧版本文件 {hs["old_versions"]} 个已归入「{BUCKET_OLD}」。')
        if summary.get('purged'):
            tee(f'已删除(移入回收站){summary["purged"]} 个文件,'
                f'来自: {"、".join(sorted(opts.purge))}。')
        if summary['failed']:
            tee(f'有 {summary["failed"]} 个文件整理失败(见上方日志)。')
        tee('各目标文件夹文件数:')
        for k in sorted(stats):
            tee(f'  {k} : {stats[k]} 个')

        if index_rows:
            n_idx = history.record_run(opts.out_dir, journal.path,
                                       index_rows, log=tee)
            if n_idx:
                tee(f'已记入整理历史({history.DB_NAME}),'
                    f'以后可按文件名查"这个文件当初在哪"。')

        reports = write_organize_report(opts.out_dir, plan, hs, tee)
        summary['reports'] = reports
        for r in reports:
            tee(f'已生成整理报告: {os.path.basename(r)}')
        tee(f'撤销台账: {os.path.basename(journal.path)}'
            f'(如需还原,在界面点「撤销上次整理」或用 --undo 指定该文件)')

    except Cancelled:
        summary['cancelled'] = True
        tee('\n已取消。已整理的文件保留在结果目录,'
            '如需全部还原请使用撤销台账。')
    except Exception:
        tee('运行出错:\n' + traceback.format_exc())
    finally:
        if tmp_extract:
            shutil.rmtree(tmp_extract, ignore_errors=True)
        if journal:
            journal.close()
        if log_fp:
            try:
                log_fp.close()
            except Exception:
                pass
        if done_cb:
            done_cb(summary)


def _ensure_dir(folder, journal):
    """建目标文件夹,并把新建的每一层记进台账(op=mkdir),
    撤销时据此删掉空了的分类目录,不留一地空文件夹。"""
    lp = long_path(folder)
    if os.path.isdir(lp):
        return
    created, cur = [], os.path.abspath(folder)
    while cur and not os.path.isdir(long_path(cur)):
        created.append(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    os.makedirs(lp, exist_ok=True)
    if journal is not None:
        for d in reversed(created):         # 从外到内记,撤销时倒序先删内层
            journal.record('mkdir', d, '')


def _purge_buckets(opts: OrganizeOptions, tee, cancel_event,
                   journal_paths=None, writers=None):
    """把体检文件夹(可清理/重复文件/旧版本)里**由本工具放进去**的文件删到回收站。

    范围以整理台账为准(见 fac/purge.py),不碰用户自己放进去的东西;
    每删一个都补记台账。返回删除的文件数。"""
    from . import purge as pg
    targets = [b for b in pg.BUCKETS if b in opts.purge]
    if not targets:
        return 0
    tee(f'开始清理「{"、".join(targets)}」...')
    n, _freed = pg.purge(opts.out_dir, targets, tee, cancel_event,
                         journal_paths=journal_paths, writers=writers)
    return n


def _extract_archives(files, opts: OrganizeOptions, tee, ask_password, cancel):
    """把输入里的压缩包解开,解压出的文件加入整理清单。

    返回 (新的文件清单, 解压产生的路径集合, 临时目录)。
    压缩包本身保留并照常按类型归档,所以不会丢东西。"""
    import tempfile
    from . import extract as ex
    from .password import PasswordManager

    archives = [(p, s, m) for p, s, m in files
                if ex.archive_kind(os.path.basename(p)) not in
                (None, 'volume-later')]
    if not archives:
        return files, set(), None

    tee(f'发现 {len(archives)} 个压缩包,先解开再一起整理...')
    tmp = tempfile.mkdtemp(prefix='.解压tmp_', dir=opts.out_dir)
    pm = PasswordManager(ask_password or (lambda n, a: None))
    produced, produced_from, ok_count = [], {}, 0
    for i, (arc, _sz, _mt) in enumerate(archives, 1):
        if cancel is not None and cancel.is_set():
            break
        sub = os.path.join(tmp, f'arc_{i}')
        os.makedirs(sub, exist_ok=True)
        failures, skipped = [], []
        try:
            budget = ex.Budget(sub, tee, cancel)
            if ex.extract_all_recursive(arc, sub, tee, pm, failures, skipped, cancel=cancel,
                                        budget=budget, keep_times=True) == 'over_limit':
                ex.discard(sub, tmp)          # 解了一半的不留;压缩包本身照常归档
                tee(f'  [超限] {os.path.basename(arc)} 没有解开({budget.over});压缩包本身照常归档。'
                    '确认正常的可到「设置 → 高级设置 → 解压上限」调高')
                continue
        except Exception as e:
            tee(f'  [提示] 解压失败 {os.path.basename(arc)}: {e}')
            continue
        for root, _d, names in os.walk(sub):
            for n in names:
                fp = os.path.join(root, n)
                try:
                    st = os.stat(long_path(fp))
                except OSError:
                    continue
                produced.append((fp, st.st_size, st.st_mtime))
                produced_from[fp] = ex.unit_name(arc)
        ok_count += 1

    if produced:
        tee(f'已从 {ok_count} 个压缩包解出 {len(produced)} 个文件,'
            f'将与其他文件一起整理(压缩包本身仍会归档)。')
    return files + produced, produced_from, tmp
