# -*- coding: utf-8 -*-
"""主流程调度:收集压缩包 → 解压(嵌套/密码)→ 匹配人员 → (可选预览确认)
→ 归档(来源单位标注/去重/Excel 拆分)→ 反馈核对表 → 可选删除原包。

全程在后台线程运行,通过回调与界面交互;支持取消。
"""

import os
import re
import shutil
import tempfile
import datetime
import traceback

from .unitlabel import label_of as source_label
from .util import unique_path, safe_folder_name, long_path, delete_to_trash, sha1_of, retry_io
from .password import PasswordManager, load_password_candidates
from .idcard import find_content_ids, find_ids, tidy_name_ids
from .rules import Rule, match_rules
from .intelligent import detect_names, build_name_id_map, IntelligentMatcher
from .company import build_company_map, CompanyMatcher, known_names_from_files
from .emptyfile import empty_reason, BUCKET_EMPTY, DEFAULT_MAX_KB
from .doctype import detect_category, is_bank_related, is_bank_flow, is_pboc, CAT_FLOW
from .library import Library, SPECIAL_FOLDERS, OVER_DIR, parse_folder
from .naming import shorten_name, shorten_unit, with_date
from . import extract as ex
from . import keep
from .marks import is_made
from .report import write_matrix_report, write_name_map

_RULE_CN = {
    'ext': '扩展名', 'size_gt': '文件大于', 'size_lt': '文件小于',
    'date_before': '修改时间早于', 'date_after': '修改时间晚于',
    'contains': '包含文字', 'regex': '正则匹配',
}


class Cancelled(Exception):
    pass


class JobOptions:
    """一次分类任务的全部参数。"""

    def __init__(self, inputs, out_dir, roster,
                 copy_to_each=False, auto_id=True,
                 unit_mode='subfolder',          # category | subfolder | prefix | none
                 preview=False,
                 content_match=False, split_excel=False, dedup=False,
                 auto_pw_txt=False, pw_files=None, delete_ok=False,
                 rules=None, intelligent=True,
                 intelligent_min_freq=10, intelligent_exclude=None,
                 auto_company=True, empty_detect=False,
                 empty_max_kb=DEFAULT_MAX_KB, short_names=False,
                 account_summary=False, tidy_flows=False, lib_roster=False,
                 extract_info=False, case_package=False, auto_claim=False, kick_dups=False,
                 defer_big=False, batch_mark=False, wrap_text=True):
        self.inputs = list(inputs)
        self.out_dir = out_dir
        self.roster = roster
        self.copy_to_each = copy_to_each
        self.auto_id = auto_id
        self.unit_mode = unit_mode
        self.preview = preview
        self.content_match = content_match
        self.split_excel = split_excel
        self.dedup = dedup
        self.kick_dups = kick_dups      # 重复的踢出去(见 kickdup)
        self.wrap_text = wrap_text      # 只跟着设置存取;实际由 screen 的环境变量决定(要传给子进程)
        self.batch_mark = batch_mark    # 新放进来的文件名末尾标「_第3批」
        self.keep_source = False        # 材料只读、只复制,也不在材料文件夹里留备份(Case Intel 联动时用)
        self.lean = False               # 只解压、分类、出数据包,不生成给人看的表(Case Intel 联动时用)
        self.defer_big = defer_big      # 大流水先搁置:不整理,记进待整理清单
        self.auto_pw_txt = auto_pw_txt
        self.pw_files = list(pw_files or [])
        self.delete_ok = delete_ok
        self.rules = list(rules or [])    # 高级分类规则列表
        self.intelligent = intelligent
        self.intelligent_min_freq = max(2, int(intelligent_min_freq or 10))
        self.intelligent_exclude = list(intelligent_exclude or [])
        # 未命中名单时按 公司名称 / 统一社会信用代码 自动归档
        self.auto_company = auto_company
        # 小于阈值且无实质内容的反馈 → 此人目录下「疑似空值」子文件夹
        # (界面/命令行/配置默认开启;库接口默认关闭以保持旧行为)
        self.empty_detect = empty_detect
        self.empty_max_kb = max(1, int(empty_max_kb or DEFAULT_MAX_KB))
        # 文件名精简:「【单位】信息_姓名_证号」,去掉文号/批次号等噪音
        # (界面/命令行/配置默认开启;库接口默认关闭以保持旧行为)
        self.short_names = short_names
        # 银行流水目录里的《账户汇总_姓名》、流水整理(仅 unit_mode=category)
        # (界面/命令行/配置默认开启;库接口默认关闭以保持旧行为)
        self.account_summary = account_summary
        self.tidy_flows = tidy_flows
        # 归档库里已有的人员 / 企业自动算进名单(只写了姓名的新文件也能并进去)
        # (界面/命令行/配置默认开启;库接口默认关闭以保持旧行为)
        self.lib_roster = lib_roster
        # 归档库根目录的《人员信息表》(姓名、证号、电话、住址、单位信息……)
        # (界面/命令行/配置默认开启;库接口默认关闭以保持旧行为)
        self.extract_info = extract_info
        # 归档库根目录的「案件数据包」文件夹:Case Intel 选中归档库就能直接导入
        self.case_package = case_package
        # 「未分类」里的开户信息 / 流水:按开户信息的户名证号、账号卡号自动放到人
        # (同一人的开户信息和各家银行流水放进同一个文件夹;界面/命令行默认开启)
        self.auto_claim = auto_claim
        # 同时清洗几份银行流水(None = 自动:CPU 核数 - 1,最多 4,并按内存控制)
        self.flow_workers = None
        # 大流水清洗进度(界面传进来:显示预计用时、让人选跳过)
        self.flow_monitor = None


class PlanItem:
    __slots__ = ('src', 'fname', 'unit', 'action', 'targets', 'persons', 'via',
                 'empty', 'category', 'new_name', 'hand_name', 'auto_targets', 'doubt', 'by_subject')

    def __init__(self, src, fname, unit, action, targets, persons=None, via=''):
        self.src = src            # 临时目录里的文件路径
        self.fname = fname        # 原始文件名
        self.unit = unit          # 来源单位(顶层压缩包名)
        self.action = action      # 'place' | 'split'
        self.targets = targets    # 目标文件夹名列表
        self.persons = persons or []
        self.via = via            # 命中方式: 文件名/内容/身份证号/未分类
        self.empty = ''           # 非空 = 疑似空值的原因(放入 目标/疑似空值/)
        self.category = ''        # 资料类型(银行流水/其他数据),unit_mode=category 时用
        self.new_name = ''        # 精简后的文件名(预览显示用;实际以存放时为准)
        self.hand_name = ''       # 预览里手改的文件名
        self.auto_targets = []    # 预览手改之前的自动分类结果(防重复导入用)
        self.by_subject = False   # 拆分时按表里写的姓名 / 证号拆(不是按名单)
        self.doubt = ''           # 非空 = 需要核对的原因(不是靠名单 / 证号直接认出来的)

    def display_target(self):
        if self.action == 'split':
            return '拆分 → ' + '、'.join(t for t in self.targets)
        return '、'.join(self.targets)

    def preview_via(self):
        if self.doubt and '手改' not in self.via:
            return f'{self.via} · ⚠ {self.doubt}'
        if self.empty:
            return f'{self.via} · 疑似空值({self.empty})'
        if self.category:
            return f'{self.via} · {self.category}'
        return self.via


BACKUP_PREFIX = keep.BACKUP_PREFIX
_JUNK_FILES = {'thumbs.db', 'desktop.ini', '.ds_store'}


def _is_junk(f):
    return f.lower() in _JUNK_FILES or f.startswith(('~$', '._'))


def _looks_like_person(part):
    """文件夹名像人名 / 证号(「张三」「张三_1101…」),不适合当来源单位。"""
    return bool(re.fullmatch(r'[\u4e00-\u9fa5·]{2,4}', part) or find_ids(part)
                or re.search(r'\d{15,18}', part))


# 来源单位名里常见的机构字样(文件名前面写什么来源见 unitlabel)
_UNIT_WORD = re.compile(r'单位|局|厅|委|院|所|署|队|站|中心|公司|集团|行|社|保险|证券|基金|平台|支付|'
                        r'反馈|回函|回复|回执|协查|调证|调取结果|查询结果')


def _unit_like(s):
    """像来源单位(银行、某某局、某某公司、某某反馈……);「台账」「案件材料」「汇总」这类不算。"""
    if not s or find_ids(s) or re.search(r'\d{15,18}', s):       # 「张三_1101…」是人,不是单位
        return False
    from .doctype import _source_says
    return bool(_source_says(s) or _UNIT_WORD.search(s))


def _unit_from_path(parts, root_name):
    """散放材料的来源单位:路径里哪一层写着来源(银行、某某局……)就用哪层;
    都没写的用第一层不像人名的子文件夹(通常就是当初的压缩包名,和导入压缩包时一致);
    直接放在所选文件夹里的用所选文件夹名。"""
    from .doctype import _source_says
    for x in parts:
        if _source_says(x):
            return x
    for x in parts:
        if not _looks_like_person(x):
            return x
    return root_name


def _skip_dir(path, name, out_abs):
    """遍历输入文件夹时跳过:输出目录 / 归档库、原文件备份、临时目录、流水整理版 / 流水原件。"""
    if name.startswith(('.', BACKUP_PREFIX, '案件数据包')) or name in ('流水整理版', '流水原件', keep.DIR):
        return True
    ap = os.path.normcase(os.path.abspath(path))
    if out_abs and (ap == out_abs or ap.startswith(out_abs + os.sep)):
        return True
    return keep.has_ledger(path)


class Inputs:
    """收集结果。loose 每项 (文件路径, 来源单位, 找人用的路径上下文, 所选文件夹)。"""

    def __init__(self):
        self.archives = []
        self.loose = []
        self.txt_paths = []
        self.pre_extracted = []      # (压缩包, 所选文件夹):旁边已有同名的解压文件夹
        self.junk = []               # (系统/临时文件, 所选文件夹)
        self.orphans = []            # 分卷的后续卷,旁边没有首卷


def _collect_inputs(inputs, auto_pw_txt, log, out_dir=None):
    """收集压缩包、非压缩包文件(含之前自己解压、散放的材料)、候选密码本 txt。"""
    res = Inputs()
    txt_dirs = set()
    out_abs = os.path.normcase(os.path.abspath(out_dir)) if out_dir else ''
    for p in inputs:
        if os.path.isdir(p):
            root_abs = os.path.abspath(p)
            if keep.has_ledger(p):
                log(f'  [提示] {p} 是归档库(分类结果),不能当输入,已跳过。')
                continue
            root_name = os.path.basename(root_abs)
            if root_name.startswith('手动放入的材料'):
                root_name = ''               # 整理时的临时文件夹,不是人名也不是来源
            from . import layout
            tool_top = layout._is_tool if layout.in_place(p) else (lambda _f: False)     # 就地整理时生成的表不是材料
            # 输入本身在归档库里(体检时手动放进来的材料):下面的子文件夹不能按「输出目录」跳过
            ra = os.path.normcase(root_abs)
            skip_out = '' if out_abs and ra.startswith(out_abs + os.sep) else out_abs
            for root, dirs, files in os.walk(p):
                names = set(dirs)
                dirs[:] = sorted(d for d in dirs
                                 if not _skip_dir(os.path.join(root, d), d, skip_out))
                rel = os.path.relpath(root, p)
                parts = [] if rel == '.' else rel.split(os.sep)
                unit = _unit_from_path(parts, root_name)
                ctx = ' '.join(parts + [root_name])
                for f in sorted(files):
                    if f.startswith(('账户汇总_', '流水总表_')) or is_made(f) or (not parts and tool_top(f)):
                        continue
                    if _is_junk(f):
                        res.junk.append((os.path.join(root, f), root_abs))
                        continue
                    kind = ex.archive_kind(f)
                    fp = os.path.join(root, f)
                    if kind == 'volume-later':
                        if not ex.has_volume_head(fp):
                            res.orphans.append(fp)
                        continue
                    if kind:
                        if ex.unit_name(f) in names and os.listdir(os.path.join(root, ex.unit_name(f))):
                            res.pre_extracted.append((fp, root_abs))     # 已经解压过
                        else:
                            res.archives.append(fp)
                    else:
                        # 非压缩包的直接文件照常分类;txt 同时当候选密码本
                        # (txt 也可能就是反馈材料,不能因为当了密码本就不分类)
                        if auto_pw_txt and f.lower().endswith('.txt'):
                            res.txt_paths.append(fp)
                        res.loose.append((fp, unit, ctx, root_abs))
        elif os.path.isfile(p) and ex.is_archive(os.path.basename(p)):
            if ex.archive_kind(os.path.basename(p)) == 'volume-later':
                if ex.has_volume_head(p):
                    log(f'  [提示] {os.path.basename(p)} 是分卷的后续卷,'
                        f'将由首卷自动带出,已跳过。')
                    head = ex.volume_head(p)      # 只选了后面几卷:首卷也在旁边,一起带上
                    if os.path.isfile(head):
                        res.archives.append(head)
                else:
                    res.orphans.append(p)
                continue
            res.archives.append(p)
            if auto_pw_txt:
                txt_dirs.add(os.path.dirname(p))
        elif os.path.isfile(p):
            # 单独选中的非压缩包文件也直接分类
            d = os.path.dirname(os.path.abspath(p))
            unit = os.path.basename(d)
            res.loose.append((p, unit, unit, d))
        else:
            log(f'  [提示] 跳过无法识别的输入: {p}')
    for d in txt_dirs:
        try:
            for f in os.listdir(d):
                if f.lower().endswith('.txt'):
                    res.txt_paths.append(os.path.join(d, f))
        except Exception:
            pass
    seen = set()
    res.archives = [x for x in res.archives if not (x in seen or seen.add(x))]
    seen = set()
    res.txt_paths = [x for x in res.txt_paths if not (x in seen or seen.add(x))]
    return res


def _backup_dir(root, stamp):
    keep.settle(root)
    return os.path.join(root, keep.DIR, BACKUP_PREFIX + stamp)


def _backup_original(src, root, bk_dirs, stamp):
    """散放的原文件先在「所选文件夹/软件记录/原文件备份_时间/原相对路径」留一份:
    同一磁盘用硬链接(不占空间、瞬间完成),不行再复制。返回备份路径,失败返回 None。"""
    bk_root = bk_dirs.setdefault(root, _backup_dir(root, stamp))
    rel = os.path.relpath(os.path.abspath(src), root)
    if rel.startswith('..'):
        rel = os.path.basename(src)
    dst = os.path.join(bk_root, rel)
    try:
        os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
        if os.path.exists(long_path(dst)):
            dst = unique_path(os.path.dirname(dst), os.path.basename(dst))
        try:
            os.link(long_path(src), long_path(dst))
        except OSError:
            shutil.copy2(long_path(src), long_path(dst))
        return dst
    except OSError:
        return None


def _prune_empty_dirs(root, keep):
    """把搬空了的子文件夹删掉(所选文件夹本身、备份、输出目录不动)。"""
    keep = {os.path.normcase(os.path.abspath(k)) for k in keep}
    for d, _dirs, _files in sorted(os.walk(root), key=lambda x: -len(x[0])):
        ad = os.path.normcase(os.path.abspath(d))
        if ad in keep or any(ad.startswith(k + os.sep) for k in keep):
            continue
        try:
            if not os.listdir(d):
                os.rmdir(d)
        except OSError:
            pass


def run_job(opts: JobOptions, log, progress, ask_password,
            confirm_cb=None, cancel_event=None, done_cb=None):
    """执行一次分类任务(应在后台线程调用)。

    log(msg)                       日志(pipeline 会同时写入日志文件)
    progress(phase, cur, total)    进度: phase = extract / classify / place
    ask_password(name, attempt)    请求密码,取消返回 None
    confirm_cb(plan_items) -> bool 预览确认(opts.preview 时调用)
    cancel_event                   threading.Event,置位即取消
    done_cb(summary)               完成回调
    """
    summary = {'stats': {}, 'matrix': {}, 'files': 0, 'failed': 0,
               'dedup_skipped': 0, 'cancelled': False, 'reports': [],
               'empty_matrix': {}, 'empty': 0, 'reimport_skipped': 0,
               'merged_into': 0, 'doubts': [], 'manual': 0, 'unclassified': 0,
               'over_limit': []}
    stats, matrix = summary['stats'], summary['matrix']
    empty_matrix = summary['empty_matrix']

    os.makedirs(opts.out_dir, exist_ok=True)
    keep.settle(opts.out_dir, log)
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
    ck.event = cancel_event

    seen_hashes = {}     # (folder, sha1) -> 已放入的文件名
    flow_touched = set()  # 本次放入了银行流水的人员 / 企业文件夹(之后重做账户汇总)
    # 归档库:输出目录里已有的人员/企业文件夹 + 历次归档记录(支持反复导入新反馈)
    lib = Library(opts.out_dir, log=tee)
    from . import batch
    lib.batch = batch.following(lib)
    new_lib = [not lib.current_files()]                 # 新建的归档库:记下是按哪一版规则归的

    kicker = None
    if opts.kick_dups:
        from .kickdup import Kicker
        kicker = Kicker(lib, opts.out_dir, tee)
    label_of = {}        # 文件 → 文件名前面加的【单位】(压缩包名不像来源单位时看里面的文件夹,都不像就不加)

    def marked(name):
        return batch.mark(name, lib.batch) if opts.batch_mark else name

    def place(src, fname, unit, folder, move, sub='', category='', auto='', hand=''):
        """把 src 放入 out/folder[/…],按 unit_mode 组织。返回是否实际放入。

        unit_mode=category:  人员/企业/【疑似空值|银行流水|其他数据】/【单位】文件名
        unit_mode=subfolder: 人员/[疑似空值/]单位/文件名(旧方式)
        核对表始终计在 folder(此人)名下。"""
        folder = lib.resolve(folder)
        name, label, date = _target_name(fname, unit, folder, opts, label_of.get(src, unit))
        if opts.unit_mode == 'subfolder':
            label = (shorten_unit(unit) if opts.short_names else '') or unit      # 子文件夹要有个名字,仍用压缩包名
        cat = ''
        if opts.unit_mode == 'category':
            if folder in SPECIAL_FOLDERS:
                base = os.path.join(opts.out_dir, folder)
            else:
                cat = sub or category or detect_category(src, fname, unit)
                base = os.path.join(opts.out_dir, folder, cat)
        else:
            base = os.path.join(opts.out_dir, folder, sub) if sub else \
                os.path.join(opts.out_dir, folder)
            cat = sub
            if unit and opts.unit_mode == 'subfolder':
                base = os.path.join(base, safe_folder_name(label or unit))
        # 重复导入:同一单位、同名、同内容的文件已经在归档库里 → 跳过
        auto = lib.resolve(auto) if auto else ''
        dup, digest = lib.already_imported(folder, unit or '', fname, src,
                                           os.path.join(base, name),
                                           auto_folder=auto)
        if dup:
            summary['reimport_skipped'] += 1
            if summary['reimport_skipped'] <= 20:
                tee(f'  [已导入过] {fname} 跳过(同一单位的相同文件已在「{folder}」)')
            return False
        if opts.dedup:
            try:
                from .samecontent import no_data, same_source
                seen = seen_hashes.setdefault((folder, digest or sha1_of(src)), [])
                who = [w for w in parse_folder(folder) if w]
                blank = bool(seen) and no_data(src, who)
                twin = next((s for s in seen if same_source((fname, unit or ''), s, blank, who)), None)
                if twin:
                    summary['dedup_skipped'] += 1
                    tee(f'  [去重] {fname} 与 {twin[0]} 内容相同,跳过')
                    return False
                seen.append((fname, unit or ''))
            except Exception:
                pass
        ckey, kick, kept = '', 'new', ''
        if kicker is not None:
            from .kickdup import HOW_FMT, HOW_SAME
            from .accounts import COPY_DIR
            try:
                kick, kept, ckey = kicker.check(folder, src, digest, fname, unit or '')
            except Exception as e:
                tee(f'  [提示] {fname} 查重出错,按新文件存放:{e}')
                kick = 'new'
            if kick == 'skip':
                summary['kicked'] = summary.get('kicked', 0) + 1
                if summary['kicked'] <= 20:
                    tee(f'  [重复] {fname} 和「{kept}」完全相同,不再存放')
                kicker.note(folder, fname, unit or '', HOW_SAME, kept)
                return False
            if kick == 'copy':
                base = os.path.join(base, COPY_DIR)
        name = hand or marked(name)
        os.makedirs(long_path(base), exist_ok=True)
        # 精简后重名(内容不同,如两批保险信息):先补上原文号块里的日期,再不行加 (1)
        if date and os.path.exists(long_path(os.path.join(base, name))):
            name = with_date(name, date)
        dst = unique_path(base, name)
        if move:
            retry_io(shutil.move, long_path(src), long_path(dst))
        else:
            retry_io(shutil.copy2, long_path(src), long_path(dst))
        rel = os.path.relpath(dst, opts.out_dir)
        if new_lib[0]:
            from .tidyup import RULES
            new_lib[0] = False
            lib._append({'type': 'rules', 'v': RULES})
        lib.record(folder, unit or '', fname, digest, cat, sub == BUCKET_EMPTY,
                   rel, auto_folder=auto, ckey=ckey)
        if kicker is not None:
            kicker.added(folder, digest, ckey, rel, fname, unit or '')
            if kick == 'copy':
                summary['kicked_copy'] = summary.get('kicked_copy', 0) + 1
                tee(f'  [重复] {fname} 和「{kept}」内容相同(格式 / 标记不同),放进「{os.path.dirname(rel)}」')
                kicker.note(folder, fname, unit or '', HOW_FMT, kept, rel)
        key = (folder, unit or '')
        matrix[key] = matrix.get(key, 0) + 1
        if sub == BUCKET_EMPTY:
            empty_matrix[key] = empty_matrix.get(key, 0) + 1
            summary['empty'] += 1
        stats[folder] = stats.get(folder, 0) + 1
        if cat == CAT_FLOW:
            flow_touched.add(folder)
        return True

    tmp = None
    try:
        if opts.lib_roster and lib.has_existing:
            opts.roster, n = _roster_with_library(opts.roster, lib)
            if n:
                tee(f'归档库里已有的 {n} 个人员/企业已自动算进名单'
                    f'(文件名只写了姓名的新文件也能并进原文件夹)。')

        # ---- 1. 收集输入(压缩包 + 非压缩包直接文件)与密码本 ----
        got = _collect_inputs(opts.inputs, opts.auto_pw_txt, tee, opts.out_dir)
        archives, txt_paths = got.archives, got.txt_paths
        loose_files = got.loose
        if got.pre_extracted:
            tee(f'有 {len(got.pre_extracted)} 个压缩包旁边已有同名的解压文件夹,视为已解压过,'
                f'直接用文件夹里的文件,不再重复解压。')
        if got.junk:
            tee(f'跳过 {len(got.junk)} 个系统 / 临时文件(Thumbs.db、desktop.ini、~$ 开头的 Office 临时文件等)。')
        # 你专门指定的密码本文件不当作材料归档
        pw_abs = {os.path.normcase(os.path.abspath(p)) for p in opts.pw_files}
        loose_files = [x for x in loose_files
                       if os.path.normcase(os.path.abspath(x[0])) not in pw_abs]
        for pwp in opts.pw_files:
            risk = pw_book_risk(pwp, opts.out_dir, opts.inputs)
            if risk:
                tee(f'  [提醒] {os.path.basename(pwp)}:{risk}')
                summary.setdefault('pw_risk', []).append(risk)
        txt_paths = list(opts.pw_files) + \
            [t for t in txt_paths if t not in opts.pw_files]
        if not archives and not loose_files:
            tee('未找到任何压缩包或文件。请检查所选路径。')
            if got.orphans:
                summary['orphans'] = list(got.orphans)
                tee('只有分卷的后续卷,找不到首卷:' + '、'.join(os.path.basename(p) for p in got.orphans[:10]))
            return
        if loose_files:
            tee(f'发现 {len(loose_files)} 个非压缩包文件(含之前已解压、散放的材料),将直接分类(不经过解压);'
                + ('原文件只读、不改动。' if opts.keep_source else f'原文件归档前会先在所选文件夹的「{keep.DIR}」里留一份备份。'))
        if not archives:
            tee('未找到压缩包,将仅对直接文件分类。')

        seeds = load_password_candidates(txt_paths, tee) if txt_paths else []
        if seeds:
            tee(f'已从 {len(txt_paths)} 个 txt 读取 {len(seeds)} 个候选密码,'
                f'遇到加密包将自动尝试。')
        pm = PasswordManager(ask_password, seeds=seeds)

        # ---- 2. 解压(临时目录放在输出盘,之后用"移动"归档,少写一遍盘) ----
        tmp = tempfile.mkdtemp(prefix='.分类tmp_', dir=opts.out_dir)
        failed_dir = os.path.join(opts.out_dir, '解压失败')
        skipped_pw_dir = os.path.join(opts.out_dir, '暂未解压')
        over_dir = os.path.join(opts.out_dir, OVER_DIR)

        def stash(arc_path, folder):
            """没解开的包(分卷连同其余各卷)复制到 folder。"""
            os.makedirs(folder, exist_ok=True)
            for p in ex.volume_files(arc_path):
                try:
                    had = os.path.join(folder, os.path.basename(p))
                    if os.path.isfile(long_path(had)) and \
                            os.path.getsize(long_path(had)) == os.path.getsize(long_path(p)) and \
                            sha1_of(had) == sha1_of(p):
                        continue             # 上次导入时已经放过同一个包
                    dst = unique_path(folder, os.path.basename(p))
                    shutil.copy2(long_path(p), long_path(dst))
                except Exception as e:
                    tee(f'  [提示] 复制失败包出错 {os.path.basename(p)}: {e}')

        def stash_over(arc_path, budget):
            """超限的包:磁盘还宽裕就复制一份到「解压超限」,不宽裕就只记下原位置。"""
            free, need = budget.free(), ex.packed_size(arc_path)
            if free is None or free > need + 2 * budget.lim['reserve_gb'] * (1 << 30):
                stash(arc_path, over_dir)
                where = f'已复制到「{OVER_DIR}」'
            else:
                where = f'磁盘空间紧张,没有复制,原包在 {arc_path}'
            tee(f'  [超限] {os.path.basename(arc_path)} 没有解压({budget.over});{where}')
            summary['over_limit'].append({'name': os.path.basename(arc_path), 'path': arc_path,
                                          'reason': str(budget.over)})

        if got.orphans:
            tee(f'有 {len(got.orphans)} 个分卷找不到首卷,没有解压:'
                + '、'.join(os.path.basename(p) for p in got.orphans[:10])
                + '。请把同一套分卷放在一起再导入。')
            summary['orphans'] = list(got.orphans)

        tee(f'共发现 {len(archives)} 个压缩包,开始解压(支持多级嵌套)...')
        success_archives = []
        extracted = []            # (解压目录, 来源单位)
        for i, arc in enumerate(archives, 1):
            ck()
            tee(f'[{i}/{len(archives)}] 解压: {os.path.basename(arc)}')
            progress('extract', i - 1, len(archives))
            sub = os.path.join(tmp, f'arc_{i}')
            os.makedirs(sub, exist_ok=True)
            failures = []
            skip_pws = []
            budget = ex.Budget(sub, tee, cancel_event)
            result = ex.extract_all_recursive(
                arc, sub, tee, pm, failures, skip_pws, cancel=cancel_event, budget=budget)
            ck()
            if result == 'over_limit':
                # 解了一半的不留:缺哪些文件说不清,不能拿去分类
                ex.discard(sub, tmp)
                stash_over(arc, budget)
                continue
            if result == 'ok' and not failures and not skip_pws:
                success_archives.append(arc)
            for fa in failures:
                stash(fa, failed_dir)
                summary['failed'] += 1
            for sp in skip_pws:
                stash(sp, skipped_pw_dir)
                summary['skipped_pw'] = summary.get('skipped_pw', 0) + 1
            if result == 'ok' or result == 'skip_pw':
                extracted.append((sub, ex.unit_name(arc)))
        progress('extract', len(archives), len(archives))

        # ---- 3. 匹配人员,生成归档计划 ----
        tee('解压完成,开始匹配人员...')
        all_files = []
        # 文件所在的上下文:压缩包里的文件夹路径(含内层压缩包名)+ 压缩包名。
        # 只写「工商银行.xlsx」的文件,常常放在「张三/」文件夹或「张三.zip」里
        ctx_of = {}
        dir_of = {}     # 只有文件夹路径(不含压缩包名:银行、公安局这类单位名不能当人 / 企业来认)
        n_junk = 0      # 包里夹带的系统文件(苹果电脑打包的 __MACOSX、Thumbs.db 等)
        for sub, unit in extracted:
            for root, _, files in os.walk(sub):
                rel_dir = os.path.relpath(root, sub)
                if '__MACOSX' in rel_dir.split(os.sep):
                    n_junk += len(files)
                    continue
                for f in files:
                    if ex.is_archive(f):
                        continue   # 只分类最终解压出的文件
                    if _is_junk(f):
                        n_junk += 1
                        continue
                    fp = os.path.join(root, f)
                    all_files.append((fp, f, unit))
                    ctx_of[fp] = ' '.join(x for x in (rel_dir if rel_dir != '.' else '', unit) if x)
                    label_of[fp] = source_label(unit, rel_dir)
                    dir_of[fp] = rel_dir if rel_dir != '.' else ''
        if n_junk:
            tee(f'压缩包里有 {n_junk} 个系统 / 临时文件(__MACOSX、Thumbs.db 等),已跳过。')
        # 非压缩包的直接文件也加入分类
        loose_root = {}
        for fp, unit, ctx, root in loose_files:
            all_files.append((fp, os.path.basename(fp), unit))
            ctx_of[fp] = ' '.join(x for x in (ctx, unit) if x)
            dir_of[fp] = ctx or ''
            label_of[fp] = source_label('', os.path.join(os.path.basename(root), os.path.relpath(os.path.dirname(fp), root)))
            loose_root[fp] = root

        # 文件名里写得不规整的证号先整理好(带空格、和日期连着、错一位……),后面各步按整理后的名字认;
        # 存放时仍用原来的文件名
        known_ids = {i for p in opts.roster.persons for i in p.ids} | set(lib.by_code)
        known_ids.update(i for _fp, f, _u in all_files for i in find_ids(f))
        tidy_of = {}
        for fp, f, _u in all_files:
            got_id = tidy_name_ids(f, known_ids)
            if got_id[0] != f or got_id[1]:
                tidy_of[fp] = got_id
        if tidy_of:
            tee(f'有 {len(tidy_of)} 个文件名里的证号写得不规整(带空格、和别的数字连着、错一位……),已按能认出的证号归。')
        match_files = [(fp, tidy_of[fp][0] if fp in tidy_of else f, u) for fp, f, u in all_files]

        # 内容匹配对"名单 + 智能识别 + 证号兜底"都有用,不再要求名单非空
        use_content = opts.content_match
        use_split = opts.split_excel
        if use_content or use_split:
            from .content_match import extract_text, HAS_XLSX
            if use_split and not HAS_XLSX:
                tee('  [提示] 未安装 openpyxl,Excel 拆分功能不可用,已忽略。')
                use_split = False

        rules = [r for r in (opts.rules or []) if r.enabled]
        if rules:
            tee(f'已启用 {len(rules)} 条高级分类规则。')

        # ---- 3.5 智能识别 ----
        imatch = None
        if opts.intelligent:
            detected = detect_names(match_files,
                                    min_freq=opts.intelligent_min_freq,
                                    exclude=opts.intelligent_exclude,
                                    log=tee)
            # 已知姓名 = 名单中的姓名/曾用名 + 智能发现的高频候选姓名
            known_names = set()
            for p in opts.roster.persons:
                known_names.add(p.name)
                for a in p.aliases:
                    known_names.add(a)
            for d in detected:
                known_names.add(d['name'])
            n2i, i2n = build_name_id_map(match_files, known_names, log=tee)
            detected_only = {d['name'] for d in detected}
            imatch = IntelligentMatcher(opts.roster, n2i, i2n, detected_only)

        # ---- 3.6 企业识别:公司名称 ↔ 统一社会信用代码 ----
        cmatch = None
        if opts.auto_company:
            n2c, c2n = build_company_map(match_files,
                                         exclude=opts.intelligent_exclude,
                                         log=tee)
            cmatch = CompanyMatcher(
                n2c, c2n, exclude=opts.intelligent_exclude,
                known_names=known_names_from_files(match_files,
                                                   opts.intelligent_exclude))

        from .subject import is_query_list
        # ---- 3.7 查询对象:协查平台的规范文件名、表格里写明的姓名 / 证件号码 ----
        subjects = None
        if opts.auto_id:
            from .subject import Subjects, is_dossier
            subjects = Subjects([(fp, tidy_of[fp][0] if fp in tidy_of else f) for fp, f, _u in all_files])
            # 「2.张三户籍信息和银行交易流水等」这样按人放的文件夹不是来源单位:来源看文件名写的,也不加在文件名前面
            from .doctype import source_of
            for k, (fp, f, u) in enumerate(all_files):
                if any(n in x for x in (label_of.get(fp) or '', u if _unit_like(u) else '') for n in subjects.names):
                    all_files[k] = (fp, f, source_of(f) or '其他来源')
                    label_of[fp] = ''
            for fp, _f, _u in all_files:
                if is_dossier(fp):
                    label_of[fp] = '公安电子档案'

        plan = []
        id_off = 0
        for i, (fp, fname, unit) in enumerate(all_files, 1):
            ck()
            mname, id_note, odd_id = tidy_of.get(fp, (fname, '', ''))
            progress('classify', i, len(all_files))

            # 每个文件的内容文本只提取一次,各级匹配复用
            _text_cache = []

            def get_text():
                if not _text_cache:
                    _text_cache.append(extract_text(fp) if use_content else '')
                return _text_cache[0]

            # 查询情况汇总表:按表里写的人归,几个人的拆开;正文里全是银行名,不拿来碰运气
            if opts.auto_id and is_query_list(fp, fname):
                pi = _query_item(PlanItem(fp, fname, unit, 'place', ['未分类'], via='查询情况汇总表'), opts.roster)
                plan.append(pi)
                continue

            persons = opts.roster.match(mname)
            via = '文件名'
            # 文件名里写着别人的 18 位证号:按证号归,不再按所在文件夹 / 正文里的姓名猜
            other_id = not persons and opts.auto_id and (odd_id or any(len(i) == 18 for i in find_ids(mname)))
            if not persons and not other_id and len(opts.roster) > 0 and ctx_of.get(fp):
                # 文件名里没人名(如只写「工商银行」):看所在文件夹 / 压缩包名,只认唯一的一个人
                cp = opts.roster.match(ctx_of[fp])
                if len(cp) == 1:
                    persons, via = cp, '所在文件夹/压缩包名'
            if not persons and not other_id and use_content and len(opts.roster) > 0:
                text = get_text()
                if text:
                    persons = opts.roster.match(text)
                    via = '内容'
            if persons:
                is_xlsx = fname.lower().endswith(('.xlsx', '.xlsm'))
                if use_split and is_xlsx and len(persons) >= 2:
                    plan.append(PlanItem(fp, fname, unit, 'split',
                                         [p.folder for p in persons],
                                         persons, via))
                    continue
                doubt = _roster_doubt(persons, via, mname, opts.copy_to_each)
                if via == '文件名' and any(i in mname and i not in fname for i in persons[0].ids):
                    doubt = doubt or id_note
                if len(persons) > 1 and not opts.copy_to_each:
                    persons = persons[:1]
                pi = PlanItem(fp, fname, unit, 'place',
                              [p.folder for p in persons], persons, via)
                pi.doubt = doubt
                plan.append(pi)
                continue
            # 规范的协查文件名(姓名_证号_文号_类型):写明了查的是谁
            fixed = False                    # 固定格式的反馈表,但没写是谁:不在正文里碰运气
            if subjects is not None and fp in subjects.by_file:
                got_s = subjects.match(fp, read_table=False)
                if got_s:
                    pi = PlanItem(fp, fname, unit, 'place', [got_s[0]], via=got_s[1])
                    pi.doubt = got_s[2] or ('' if subjects.by_file[fp]['code'] else id_note)
                    plan.append(pi)
                    continue
            # 智能识别:name↔ID 映射(先按文件名,再按内容兜底)
            in_name = cmatch.match(mname) if cmatch is not None else None
            if in_name and _BANK_AS_COMPANY.search(in_name[0]) and in_name[1] == '企业(名称)':
                in_name = None               # 「省农村信用联合社模板.xlsx」:是来源,不是查询对象
            named = bool(find_ids(mname) or odd_id or in_name)
            if imatch is not None:
                m = imatch.match(mname)
                if m is None and not named and subjects is not None and use_content:
                    got_s = subjects.match(fp)
                    if got_s and got_s[0] == 'split':
                        pi = PlanItem(fp, fname, unit, 'split', got_s[1], via='内容(表内有几个人)')
                        pi.by_subject = True
                        plan.append(pi)
                        continue
                    if got_s and got_s[0]:
                        pi = PlanItem(fp, fname, unit, 'place', [got_s[0]], via=got_s[1])
                        pi.doubt = got_s[2]
                        plan.append(pi)
                        continue
                    fixed = bool(got_s)
                if m is None and use_content and not fixed:
                    m = imatch.match_content(get_text())
                if m:
                    folder, sm_via = m
                    pi = PlanItem(fp, fname, unit, 'place', [folder], via=sm_via)
                    pi.doubt = _DOUBT_VIA.get(sm_via, '') or (id_note if '证' in sm_via else '')
                    plan.append(pi)
                    continue
            # 高级分类规则(名单/智能识别未命中 → 按文件类型/大小/时间/自定义字符/正则)
            if rules:
                r = match_rules(fp, rules)
                if r is not None:
                    plan.append(PlanItem(fp, fname, unit, 'place',
                                         [r.folder()], via=f'规则:{_RULE_CN.get(r.rule_type, r.rule_type)}'))
                    continue
            # 文件名里的线索优先于正文:证号 → 企业 → 正文证号 → 正文企业
            if opts.auto_id:
                ids = find_ids(mname) or ([odd_id] if odd_id else [])
                if ids:
                    pi = PlanItem(fp, fname, unit, 'place', [safe_folder_name(ids[0])], via='身份证号')
                    pi.doubt = id_note or _id_doubt(ids)
                    plan.append(pi)
                    continue
            if cmatch is not None:
                m = in_name
                if m:
                    pi = PlanItem(fp, fname, unit, 'place', [m[0]], via=m[1])
                    more = cmatch.others(mname)
                    if more:
                        pi.doubt = f'文件名里有几家企业,只放到了第一家,另有:{"、".join(more[:3])}'
                    plan.append(pi)
                    continue
            if opts.auto_id and use_content and not fixed:
                # 文件名没有证号 → 内容里找(如"回执001.pdf"正文含证号)
                ids = find_content_ids(get_text())
                if ids:
                    pi = PlanItem(fp, fname, unit, 'place',
                                  [safe_folder_name(ids[0])], via='内容证号')
                    pi.doubt = _DOUBT_VIA['内容证号']
                    plan.append(pi)
                    continue
            if cmatch is not None and use_content and not fixed:
                m = cmatch.match_content(get_text())
                if m:
                    pi = PlanItem(fp, fname, unit, 'place', [m[0]], via=m[1])
                    pi.doubt = _DOUBT_VIA.get(m[1], '')
                    plan.append(pi)
                    continue
            # 文件名里什么都没有:看所在文件夹(如压缩包里的「张三_1101…/交易明细.xlsx」)
            d = dir_of.get(fp, '')
            hit = None
            if d:
                ids = sorted(set(find_ids(d))) if opts.auto_id else []
                if len(ids) == 1:
                    hit = safe_folder_name(ids[0])
                elif imatch is not None:
                    m = imatch.match(d)
                    hit = m[0] if m else None
                if hit is None and cmatch is not None:
                    m = cmatch.match(d)
                    hit = m[0] if m else None
            if hit:
                pi = PlanItem(fp, fname, unit, 'place', [hit], via='所在文件夹/压缩包名')
                pi.doubt = _DOUBT_VIA['所在文件夹/压缩包名']
                plan.append(pi)
                continue
            if not opts.auto_id and find_ids(mname):
                id_off += 1
            plan.append(PlanItem(fp, fname, unit, 'place', ['未分类'],
                                 via='未分类'))
        # 表格里只写了姓名、没写证号的:这批里同名的只有一个人有证号,就并过去
        coded = {}
        for pi in plan:
            for t in pi.targets:
                n, c = parse_folder(t)
                if n and c:
                    coded.setdefault(n, set()).add(t)
        for pi in plan:
            if pi.via == '内容(表内户名)' and not parse_folder(pi.targets[0])[1] and len(coded.get(pi.targets[0], ())) == 1:
                pi.targets = list(coded[pi.targets[0]])
                pi.doubt = '文件里只有姓名没有证号,按同名的人归的'
        if id_off:
            summary['id_off'] = id_off
            tee(f'[提醒] 未分类里有 {id_off} 个文件名写着身份证号,但「自动识别身份证号」关着,所以没归。'
                '到「设置」里打开,再点一次「认领未分类」就会放到人。')

        # ---- 3.9 疑似空值:小文件且无实质内容 → 此人目录下单独子文件夹 ----
        if opts.empty_detect:
            _mark_empty(plan, opts, tee)

        # ---- 3.95 资料类型 + 对齐归档库里已有的文件夹 ----
        if lib.has_existing:
            tee(f'输出目录里已有 {len(lib.existing)} 个人员/企业文件夹:'
                f'本次结果将合并进去(同一人/企业并入原文件夹,已导入过的相同文件自动跳过)。')
            # 先把你在结果目录里手动做的调整(挪动/改名/删除)同步进归档记录
            summary['sync'] = lib.sync(cancel_event)
            # 你挪动 / 删除过文件的人,账户汇总也要按现在的文件重做
            flow_touched.update(f for f in summary['sync'].get('folders', ())
                                if f not in SPECIAL_FOLDERS)
        for item in plan:                    # 按人拆的汇总表写着姓名和证号:先对上,别的文件只有证号的也用同一个文件夹
            if item.by_subject:
                for t in item.targets:
                    lib.resolve(t)
        for item in plan:
            if item.action != 'place':
                continue
            before = list(item.targets)
            item.targets = [lib.resolve(t) for t in item.targets]
            item.auto_targets = list(item.targets)
            if item.targets != before:
                summary['merged_into'] += 1
            if opts.unit_mode == 'category' and not item.empty and \
                    not all(t in SPECIAL_FOLDERS for t in item.targets):
                item.category = detect_category(item.src, item.fname, item.unit)
            if (opts.short_names or opts.batch_mark) and item.targets:
                item.new_name = marked(_target_name(item.fname, item.unit,
                                                    item.targets[0], opts, label_of.get(item.src, item.unit))[0])

        # ---- 4. 预览确认(试运行) ----
        if opts.preview and confirm_cb is not None:
            tee(f'已生成归档计划(共 {len(plan)} 个文件),等待确认...')
            if not confirm_cb(plan):
                tee('已取消:未执行任何归档,输出目录未改动。')
                summary['cancelled'] = True
                return

        # 本次统计:预览里手改几份、未分类几份、需要核对几份(不拦流程,只醒目列出)
        summary['manual'] = sum(1 for i in plan if '手改' in i.via)
        summary['unclassified'] = sum(1 for i in plan if i.targets == ['未分类'])
        summary['doubts'] = [
            {'fname': i.fname, 'unit': i.unit, 'target': i.display_target(),
             'new_name': i.new_name or i.fname, 'via': i.via, 'reason': i.doubt,
             'category': i.category}
            for i in plan if i.doubt and '手改' not in i.via and i.targets != ['未分类']]

        # ---- 5. 执行归档 ----
        tee('开始归档文件...')
        lib.apply_renames()
        stamp = f'{datetime.datetime.now():%Y%m%d_%H%M%S}'
        bk_dirs = {}            # 所选文件夹 → 原文件备份目录
        n_loose = 0
        for i, item in enumerate(plan, 1):
            ck()
            progress('place', i, len(plan))
            root = loose_root.get(item.src)
            bk = cp = None
            if root and opts.keep_source:
                # 先复制一份到临时目录,后面当成解压出来的文件处理
                try:
                    cp = os.path.join(tempfile.mkdtemp(dir=tmp), os.path.basename(item.src))
                    retry_io(shutil.copy2, long_path(item.src), long_path(cp))
                except OSError as e:
                    tee(f'  [错误] 归档失败 {item.fname}: {e}')
                    summary['failed'] += 1
                    continue
                label_of[cp] = label_of.get(item.src, item.unit)
                item.src, root = cp, None
            if root:
                # 之前自己解压、散放的原文件:先留备份再搬,分错了可以从备份找回
                bk = _backup_original(item.src, root, bk_dirs, stamp)
                if bk is None:
                    tee(f'  [提示] {item.fname} 备份失败,为稳妥起见原文件留在原处,只复制一份归档')
            try:
                if root and bk is None:
                    autos = item.auto_targets or item.targets
                    for j, t in enumerate(item.targets if item.action != 'split' else []):
                        place(item.src, item.fname, item.unit, t, move=False,
                              sub=BUCKET_EMPTY if item.empty else '', category=item.category,
                              auto=autos[min(j, len(autos) - 1)] if autos else '', hand=item.hand_name)
                    summary['files'] += 1
                    continue
                if item.action == 'split':
                    _do_split(item, opts, place, tee, tmp)
                else:
                    sub = BUCKET_EMPTY if item.empty else ''
                    autos = item.auto_targets or []
                    for j, t in enumerate(item.targets):
                        last = (j == len(item.targets) - 1)
                        place(item.src, item.fname, item.unit, t, move=last,
                              sub=sub, category=item.category,
                              auto=autos[j] if j < len(autos) else
                              (autos[0] if autos else ''), hand=item.hand_name)
                summary['files'] += 1
                if cp and os.path.exists(long_path(cp)):
                    os.remove(long_path(cp))           # 导入过而跳过的:临时那份不占地方
                if bk and os.path.exists(long_path(item.src)):
                    # 已导入过 / 去重跳过的:原处那份也收进备份(备份里已有),原文件夹才清爽
                    os.remove(long_path(item.src))
                if bk:
                    n_loose += 1
            except Exception as e:
                tee(f'  [错误] 归档失败 {item.fname}: {e}')

        # 散放材料:已解压过的压缩包也收进备份,搬空的子文件夹删掉
        if (loose_root or got.pre_extracted) and not opts.keep_source:
            # 系统/临时文件(Thumbs.db 等)也收进备份,免得原文件夹删不空
            leftovers = got.pre_extracted + [(f, r) for f, r in got.junk if r in bk_dirs]
            for arc, root in leftovers:
                bk_root = bk_dirs.setdefault(root, _backup_dir(root, stamp))
                dst = os.path.join(bk_root, os.path.relpath(arc, root))
                try:
                    os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
                    shutil.move(long_path(arc), long_path(unique_path(os.path.dirname(dst),
                                                                      os.path.basename(dst))))
                except OSError as e:
                    tee(f'  [提示] 已解压过的压缩包 {os.path.basename(arc)} 未能移入备份: {e}')
            single = {os.path.dirname(os.path.abspath(f)) for f in opts.inputs if os.path.isfile(f)}
            for root in set(loose_root.values()):
                if os.path.isdir(root) and root not in single:
                    _prune_empty_dirs(root, list(bk_dirs.values()) + [opts.out_dir])
            summary['backups'] = sorted(bk_dirs.values())
            if bk_dirs:
                tee(f'\n散放的原文件 {n_loose} 个已归档,原文件备份在:')
                for d in summary['backups']:
                    tee(f'  {d}')
                tee('  (按原来的文件夹结构保存;确认新分的没问题后,可手动删除备份文件夹。)')

        # ---- 5.5 「未分类」里的开户信息 / 流水 → 按户名证号、账号卡号放到人 ----
        if opts.auto_claim and opts.unit_mode == 'category' and \
                (summary.get('unclassified') or (opts.auto_id and _uncls_with_ids(opts.out_dir))) and \
                os.path.isdir(long_path(os.path.join(opts.out_dir, '未分类'))):
            ck()
            _auto_claim(opts, tee, stats, summary, flow_touched)

        if summary['files'] > summary['reimport_skipped']:
            summary['batch'] = lib.batch

        # ---- 6. 汇总 + 反馈核对表 ----
        new = summary['files'] - summary['reimport_skipped']
        if summary['reimport_skipped']:
            tee(f'\n分类完成!共处理 {summary["files"]} 个文件:新放入 {new} 个,'
                f'已导入过跳过 {summary["reimport_skipped"]} 个。')
        else:
            tee(f'\n分类完成!共处理 {summary["files"]} 个文件。')
        if summary.get('skipped_pw'):
            tee(f'有 {summary["skipped_pw"]} 个加密压缩包因未提供密码,'
                f'已放入「暂未解压」文件夹(可稍后单独处理)。')
        if summary['failed']:
            tee(f'有 {summary["failed"]} 个压缩包解压失败,'
                f'已放入「解压失败」文件夹。')
        if summary['over_limit']:
            tee(f'有 {len(summary["over_limit"])} 个压缩包超过解压上限,没有解压:')
            for o in summary['over_limit']:
                tee(f'  {o["name"]}:{o["reason"]}')
            tee('  确认是正常材料的:到「设置 → 高级设置 → 解压上限」调高(磁盘不够的先腾空间),再把这个包导入一次。')
        if summary['dedup_skipped']:
            tee(f'按内容去重跳过 {summary["dedup_skipped"]} 个重复文件。')
        if summary['reimport_skipped']:
            tee(f'有 {summary["reimport_skipped"]} 个文件之前已导入过(同一单位的相同文件),'
                f'本次跳过,未重复存放。')
        if summary['empty']:
            tee(f'疑似空值 {summary["empty"]} 个(小于 {opts.empty_max_kb} KB 且无实质'
                f'内容),已放入各人目录下的「{BUCKET_EMPTY}」,需要时可进去核对。')
        tee('各文件夹文件数:')
        for k in sorted(stats):
            tee(f'  {k} : {stats[k]} 个')
        tee(f'本次统计:需要核对 {len(summary["doubts"])} 个(不是靠名单或证号直接认出的),'
            f'预览中手改 {summary["manual"]} 个,未分类 {summary["unclassified"]} 个。')
        for d in summary['doubts'][:30]:
            tee(f'  [需核对] {d["fname"]} → {d["target"]}:{d["reason"]}')
        if len(summary['doubts']) > 30:
            tee(f'  …… 共 {len(summary["doubts"])} 个,完整清单见反馈核对表.xlsx 的「本次需要核对」页')

        # 核对表按归档记录累计:历次导入的反馈都在一张表里
        cum, cum_empty = lib.cumulative_matrix()
        reports = write_matrix_report(opts.out_dir, cum or matrix, tee,
                                      empty=cum_empty if cum else empty_matrix,
                                      doubts=summary['doubts'],
                                      run_stats={'files': summary['files'],
                                                 'doubts': len(summary['doubts']),
                                                 'manual': summary['manual'],
                                                 'unclassified': summary['unclassified']})
        if opts.short_names or summary.get('sync', {}).get('moved'):
            nm = write_name_map(opts.out_dir, lib.file_records(), tee)
            if nm:
                reports.append(nm)
        summary['reports'] = reports
        for r in reports:
            tee(f'已生成反馈核对表: {os.path.basename(r)}')

        # ---- 6.5 银行流水目录:账户汇总表 / 流水整理版 ----
        if opts.unit_mode == 'category' and (flow_touched or (opts.tidy_flows and summary.get('unclassified'))) and \
                (opts.account_summary or opts.tidy_flows or opts.lean):
            _flow_reports(sorted(flow_touched), opts, tee, progress, ck, summary)

        # ---- 6.55 重复资料清单 ----
        if summary.get('kicked') or summary.get('kicked_copy') or summary.get('kicked_flow'):
            from .kickdup import write_report
            rp = write_report(lib, opts.out_dir, tee)
            summary['dup_report'] = rp
            tee(f'\n重复的踢出去:完全相同不再存放 {summary.get("kicked", 0)} 个,'
                f'内容相同放进「重复副本」{summary.get("kicked_copy", 0)} 个,'
                f'银行流水的副本 / 节选挪进「重复副本」{summary.get("kicked_flow", 0)} 份'
                + (f';清单见《{os.path.basename(rp)}》' if rp else '') + '。')

        # ---- 6.6 人员信息表(按整个归档库重做,累计) ----
        if opts.extract_info and not opts.lean and summary.get('files') and not summary.get('cancelled'):
            try:
                from . import info_extract
                tee('\n生成人员信息表...')
                summary['info'] = info_extract.run(opts.out_dir, log=tee, progress=progress, cancel=cancel_event)
            except Cancelled:
                raise
            except Exception as e:
                tee(f'[提示] 人员信息表没生成:{e}')

        # ---- 6.7 案件数据包(给 Case Intel,整体重写) ----
        if opts.case_package and summary.get('files') and not summary.get('cancelled'):
            try:
                from . import export_pkg
                tee('\n更新案件数据包...')
                summary['package'] = export_pkg.export(opts.out_dir, log=tee, progress=progress, cancel=cancel_event, books=not opts.lean)
            except Cancelled:
                raise
            except Exception as e:
                tee(f'[提示] 案件数据包没更新:{e}')

        # ---- 7. 可选:删除已成功解压的原始压缩包 ----
        if opts.delete_ok and not opts.keep_source and success_archives:
            tee(f'\n开始删除 {len(success_archives)} 个已成功解压的压缩包...')
            for arc in success_archives:
                try:
                    way = ''
                    for part in ex.volume_files(arc):        # 分卷连同后面几卷
                        way = delete_to_trash(part)
                    tee(f'  已删除({way}): {os.path.basename(arc)}')
                except Exception as e:
                    tee(f'  [提示] 删除失败 {os.path.basename(arc)}: {e}')

    except Cancelled:
        summary['cancelled'] = True
        tee('\n已取消。已归档的文件保留在输出目录,未处理的部分未改动。')
    except Exception as e:
        summary['error'] = f'{type(e).__name__}: {e}'
        tee('运行出错:\n' + traceback.format_exc())
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        if log_fp:
            try:
                log_fp.close()
            except Exception:
                pass
        if done_cb:
            done_cb(summary)


# 不是靠名单 / 文件名里的证号直接认出来的:醒目列出,请人核对(不拦流程)
_DOUBT_VIA = {
    '所在文件夹/压缩包名': '文件名里没有人名,按所在文件夹 / 压缩包名推测',
    '内容': '文件名里没有人名,是在文件内容里找到的',
    '内容证号': '文件名里没有证号,是在文件内容里找到的证号',
    '智能(候选姓名)': '智能识别出的人名,没有证号印证',
    '智能(姓名→证号)': '文件名只有姓名,证号是从其他文件对上的',
    '智能(内容证号)': '文件名里没有证号,是在文件内容里找到的证号',
    '智能(内容姓名)': '文件名里没有人名,是在文件内容里找到的人名',
    '企业(内容信用代码)': '文件名里没有企业信息,是在文件内容里找到的信用代码',
    '企业(内容名称)': '文件名里没有企业信息,是在文件内容里找到的企业名称',
}


def _id_doubt(ids):
    """只凭文件名里的证号归的:几个证号、或只有 15 位老号码(没有校验位,容易和账号、单据号撞上)要核对。"""
    from .idcard import id15_to_18
    people = {id15_to_18(i) if len(i) == 15 else i for i in ids}
    if len(people) > 1:
        return f'文件名里有 {len(people)} 个证号,只放到了第一个({ids[0]})'
    if all(len(i) == 15 for i in ids):
        return '文件名里是 15 位号码,按老身份证号归的;也可能是账号、单据号'
    return ''


def _roster_doubt(persons, via, fname, copy_to_each):
    """按名单认出来的文件,哪些还需要人核对。"""
    if len(persons) > 1 and not copy_to_each:
        others = '、'.join(p.name for p in persons[1:4])
        return f'{"文件名" if via == "文件名" else "这里"}同时出现了几个人,只放到了第一个({persons[0].name}),另有:{others}'
    if via in _DOUBT_VIA:
        return _DOUBT_VIA[via]
    p = persons[0]
    if p.from_lib and not any(i in fname.upper() for i in p.ids):
        return f'文件名里只有姓名「{p.name}」,按姓名并入了归档库里已有的这个人'
    return ''


def pw_book_risk(pw_path, out_dir='', inputs=()):
    """密码本放在归档库或材料文件夹里时返回提醒(工具不保存密码,但密码本本身是明文)。"""
    if not pw_path:
        return ''
    pw = os.path.normcase(os.path.abspath(pw_path))

    def inside(d):
        if not d:
            return False
        d = os.path.normcase(os.path.abspath(d))
        return pw == d or pw.startswith(d.rstrip(os.sep) + os.sep)
    if out_dir and inside(out_dir):
        return ('密码本放在归档库里:归档库会整体拷给别人或导入 Case Intel,密码会跟着一起流出。'
                '建议挪到只有自己能访问的位置(如个人文档),再重新选一次。')
    for d in inputs or ():
        if os.path.isdir(d) and inside(d):
            return ('密码本放在材料文件夹里:材料文件夹常被整体拷走或删除,密码本容易一起流出或丢失。'
                    '建议挪到只有自己能访问的位置。')
    return ''


def library_people(lib_or_dir):
    """归档库里已有的人员 / 企业:[(名称, 证号或信用代码)]。只有证号、没有名称的不算
    (证号本来就会自动识别);同名的几个人都不算(只凭姓名分不清是谁)。"""
    lib = lib_or_dir if isinstance(lib_or_dir, Library) else Library(lib_or_dir)
    people = []
    for folder in sorted(lib.existing):
        name, code = parse_folder(folder)
        if not name or len(name) < 2 or name in SPECIAL_FOLDERS:
            continue
        people.append((name, code))
    counts = {}
    for name, _c in people:
        counts[name] = counts.get(name, 0) + 1
    return [(n, c) for n, c in people if counts[n] == 1]


def _roster_with_library(roster, lib):
    """名单 + 归档库里已有的人(名单里已经写了的不重复加)。返回 (新名单, 加了几个)。"""
    from .roster import Roster, Person
    known_names = {p.name for p in roster.persons} | \
        {a for p in roster.persons for a in p.aliases}
    known_ids = {i for p in roster.persons for i in p.ids}
    extra = [Person(n, [c] if c else []) for n, c in library_people(lib)
             if n not in known_names and not (c and c in known_ids)]
    for p in extra:
        p.from_lib = True
    if not extra:
        return roster, 0
    return Roster(list(roster.persons) + extra), len(extra)


def _uncls_with_ids(out_dir):
    """以前归档留在「未分类」、文件名里写着证号的文件(旧版本认不出的)。"""
    from . import claim
    return bool(claim.files_with_ids(out_dir))


def _auto_claim(opts, tee, stats, summary, flow_touched):
    """按开户信息把「未分类」里的表格放到人:同一人的开户信息、这家银行和别家银行的流水
    (账号 / 卡号对得上)都进他的「银行流水」。拿不准的(一份里有几个人、同名分不清)留在未分类。"""
    from . import claim
    try:
        pl = claim.plan(opts.out_dir, log=tee, by_name=opts.auto_id)
    except Exception as e:
        tee(f'[提示] 未分类里的开户信息 / 流水没能自动认领:{e}')
        return
    if not pl['items']:
        return
    tee(f'\n「未分类」里认出 {len(pl["items"])} 份文件的主人,放到对应的人:')
    moved, touched = claim.apply(opts.out_dir, pl, log=tee)
    if not moved:
        return
    summary['claimed'] = moved
    for it in pl['items']:
        if not os.path.exists(long_path(it['src'])):
            stats['未分类'] = max(0, stats.get('未分类', 0) - 1)
            if not stats.get('未分类'):
                stats.pop('未分类', None)
            stats[it['folder']] = stats.get(it['folder'], 0) + 1
            summary['doubts'].append({
                'fname': os.path.basename(it['src']), 'unit': '', 'target': it['folder'],
                'new_name': os.path.basename(it['src']),
                'via': '按文件名证号认领' if it.get('by_name') else '按开户信息认领',
                'reason': '原本没认出是谁,按' + it['basis'] + '放到这个人',
                'category': it.get('category') or CAT_FLOW})
    summary['unclassified'] = max(0, summary.get('unclassified', 0) - moved)
    for d in touched:
        flow_touched.add(os.path.basename(d))
    if pl['left']:
        tee(f'  另有 {len(pl["left"])} 份表格留在未分类(原因见「认领未分类」清单)。')


def _flow_reports(folders, opts, tee, progress, ck, summary):
    """对本次有新银行反馈的人员 / 企业,按其银行流水目录(历次累计)重做账户汇总表,
    并给认出的流水做整理(整理后流水 + 对手透视)。失败只记日志,不影响分类结果。"""
    from . import accounts
    if not accounts._available():
        tee('[提示] 缺少流水识别组件(pandas),未生成账户汇总表 / 流水整理。')
        return
    what = '、'.join(x for x, on in (('账户汇总表', opts.account_summary),
                                      ('流水整理', opts.tidy_flows)) if on)
    if opts.lean:                # 只识别:几份同时读,结果进缓存,后面出数据包直接取;顺带找出重复的流水
        if not folders:
            return
        tee(f'\n正在识别 {len(folders)} 个人员/企业的银行流水...')
    else:
        tee(f'\n正在为 {len(folders)} 个人员/企业生成{what}(读取各自银行流水目录里的全部流水)...' if folders else
            f'\n正在整理「未分类」里的流水...')
    ck()
    items = [(os.path.join(opts.out_dir, f), CAT_FLOW, True) for f in folders]
    unc = os.path.join(opts.out_dir, accounts.UNCLS)
    if opts.tidy_flows and summary.get('unclassified') and accounts.flow_files(unc):
        items.append((unc, '', False))       # 未分类里的流水也整理(没认出是谁,不写账户汇总表)
    mon = opts.flow_monitor
    if getattr(opts, 'defer_big', False):
        if mon is None:
            mon = accounts.FlowMonitor()
        mon.defer_all = True
        tee('大流水先搁置:2 万笔以上的这次不整理,记进待整理清单(账户汇总照常算进去)。')
    try:
        got = accounts.clean_many(items, summary=opts.account_summary, tidy=opts.tidy_flows,
                                  log=tee, progress=progress, cancel=getattr(ck, 'event', None),
                                  workers=opts.flow_workers, monitor=mon,
                                  no_summary={unc})
    except accounts.Cancelled:
        raise Cancelled
    if getattr(opts, 'kick_dups', False):
        got = _kick_flow_copies(items, got, opts, tee, progress, ck, summary, unc) or got
    made = [g['out'] for g in got.values() if g['out']]
    tidied = sum(g['tidied'] for g in got.values())
    skipped = [p for g in got.values() for p, *_ in g['skipped']]
    if opts.tidy_flows:
        summary['flow_pending'] = accounts.record_pending(opts.out_dir, items, got)
    if skipped:
        summary['flow_skipped'] = skipped
        tee(f'有 {len(skipped)} 份大流水按你的选择跳过了整理(账户汇总照常算进去),已记入待整理清单;'
            f'以后点「🏦 清洗银行流水」旁的小箭头 →「整理上次跳过的大流水」接着整理。')
    summary['account_summaries'] = made
    summary['tidied'] = tidied
    summary['same_ask'] = sum(len((g.get('r') or {}).get('likely') or ()) for g in got.values())
    if summary['same_ask']:
        tee(f'有 {summary["same_ask"]} 对账号、卡号不全的账户可能是同一个,没有合并:到「流水查看」页选这个人,点「🔗 是不是同一账户」确认。')
    if opts.account_summary:
        tee(f'已生成账户汇总表 {len(made)} 份(在各人「{CAT_FLOW}」目录下,文件名以「账户汇总_」开头)。')
    if opts.tidy_flows and tidied:
        tee(f'已整理流水 {tidied} 份:流水文件里加了「整理后流水」「对手透视」和可拖动的「透视表」,'
            f'改动前的原件在各人「{CAT_FLOW}/流水原件」里。')


def _kick_flow_copies(items, got, opts, tee, progress, ck, summary, unc):
    """同一份银行流水的副本 / 节选挪进「银行流水/重复副本」,再按剩下的重做这几个人的账户汇总表。"""
    from . import accounts, dupfiles
    from .kickdup import record
    from .library import Library
    lib = Library(opts.out_dir)
    redo = []
    for pdir, g in got.items():
        groups = (g.get('r') or {}).get('dup_groups') or []
        paths = []
        for grp in groups:
            for m in grp['members']:
                if os.path.isfile(long_path(m['path'])):
                    paths.append(m['path'])
                    record(lib, os.path.basename(pdir), m['name'], '', '银行流水的' + m['relation'],
                           os.path.relpath(grp['original']['path'], opts.out_dir),
                           os.path.relpath(os.path.join(os.path.dirname(m['path']), accounts.COPY_DIR, m['name']),
                                           opts.out_dir))
        if paths and dupfiles.move_copies(opts.out_dir, paths, tee):
            summary['kicked_flow'] = summary.get('kicked_flow', 0) + len(paths)
            if pdir != unc:
                redo.append(next(it for it in items if it[0] == pdir))
    if not redo or not opts.account_summary:
        return None
    try:
        again = accounts.clean_many(redo, summary=True, tidy=False, log=lambda m: None, progress=progress,
                                    cancel=getattr(ck, 'event', None), workers=opts.flow_workers,
                                    monitor=opts.flow_monitor)
    except accounts.Cancelled:
        raise Cancelled
    out = dict(got)
    for pdir, g in again.items():
        g = dict(g)
        g['tidied'] = got[pdir]['tidied']
        g['skipped'] = got[pdir]['skipped']
        g['done'] = got[pdir].get('done', [])
        out[pdir] = g
    return out


def _target_name(fname, unit, folder, opts, label_unit=None):
    """计算存放时的文件名。返回 (文件名, 单位标签, 重名时可补的日期)。

    开启精简:「【精简单位】信息_姓名_证号.ext」;单位精简后为空就不加前缀。
    未开启:原样「【单位】原文件名」(按 unit_mode)。
    label_unit:文件名前面实际加的单位(见 unitlabel);None 时用 unit。"""
    if label_unit is not None:
        unit = label_unit
    label, date = unit or '', ''
    name = fname
    if opts.short_names:
        label = shorten_unit(unit) if unit else ''
        who_name = who_code = ''
        extra = []
        if folder not in SPECIAL_FOLDERS:
            who_name, who_code = parse_folder(folder)
            if who_code and len(who_code) == 18 and who_code[:17].isdigit():
                extra.append(who_code[:6] + who_code[8:17])     # 15 位老证号写法
        if folder == '未分类' and re.search(r'\d{15}', fname):
            pass                       # 没认出是谁、又写着长号码:原名照留,免得把证号当文号精简掉
        else:
            name, date = shorten_name(fname, who_name, who_code, extra)
    if label and opts.unit_mode in ('category', 'prefix'):
        name = f'【{label}】{name}'
    return name, label, date


def _mark_empty(plan, opts: JobOptions, tee):
    """给归到人员/企业名下的小文件做"疑似空值"判定(未分类的不动)。

    只针对银行/支付类反馈里的**交易流水**:机动车、出入境、户籍等信息,
    以及银行的开户信息、理财、基金、保险等资料本来就小,不能当空值。"""
    max_bytes = opts.empty_max_kb * 1024
    n = 0
    for item in plan:
        if item.action != 'place' or item.targets == ['未分类']:
            continue
        try:
            size = os.path.getsize(long_path(item.src))
        except OSError:
            continue
        if size > max_bytes:
            continue
        if not is_bank_related(item.src, item.fname, item.unit):
            continue
        if is_pboc(item.fname, item.unit):
            continue          # 人民银行账户信息:汇总性质,一律当作有效数据
        # 被查询对象的姓名/证号:表格里只出现这些不算"有内容"
        kws = []
        for p in item.persons or []:
            kws.extend(p.keywords())
        for t in item.targets:
            kws.extend(x for x in re.split(r'[_\\/]', t) if len(x) >= 2)
        if not is_bank_flow(item.src, item.fname, item.unit, kws):
            continue          # 开户信息、理财、基金……不是交易流水,本来就小,不判空值
        reason = empty_reason(item.src, size, max_bytes, kws)
        if reason:
            item.empty = reason
            n += 1
    if n:
        tee(f'[疑似空值] {n} 个银行类小文件(≤{opts.empty_max_kb} KB)看起来没有实质内容,'
            f'将放入此人目录下的「{BUCKET_EMPTY}」子文件夹。')


_BANK_AS_COMPANY = re.compile(r'(?:银行|信用联?合?社|联社)(?:股份)?(?:有限)?(?:责任)?(?:公司)?(?:_|$)|银行.*(?:分行|支行)')


def _query_item(pi, roster):
    from .subject import UNKNOWN, from_table

    def folder(f, name, code):
        got = roster.match('_'.join(x for x in (name, code) if x)) if len(roster) else []
        return got[0].folder if len(got) == 1 else f
    got = from_table(pi.src)
    if not got or got == UNKNOWN:
        return pi
    pi.targets = [folder(*g) for g in got]
    if len(got) > 1:
        pi.action, pi.by_subject = 'split', True
    elif not got[0][2]:
        pi.doubt = '查询情况汇总表里没写证件号码,按姓名归的'
    return pi


def _split_subjects(item, place, tee, split_dir):
    """银行汇总表里有几个人的:按表里写的姓名 / 证件号码拆开,原表放「原始反馈」。"""
    from .subject import split
    try:
        parts, lost = split(item.src, split_dir)
    except Exception as e:
        tee(f'  [提示] {item.fname} 里有几个人,拆分失败,先放「未分类」:{e}')
        place(item.src, item.fname, item.unit, '未分类', move=True)
        return
    # 原表先放:已经导入过(同名同内容)的不再拆,免得每人多出一份
    if not place(item.src, item.fname, item.unit, '原始反馈', move=False):
        return
    for folder, path in parts.items():
        place(path, os.path.basename(path), item.unit, folder, move=True)
    if lost:
        tee(f'  [提示] {item.fname} 有 {lost} 行没写姓名和证号,没有拆给任何人,请看「原始反馈」里的原表')
    tee(f'  [拆分] {item.fname} 里有 {len(parts)} 个人,已按人拆开,原表在「原始反馈」')


def _do_split(item: PlanItem, opts: JobOptions, place, tee, tmp):
    """执行 Excel 按人拆分;失败时退回按普通文件归档。"""
    from .excel_split import split_workbook
    split_dir = os.path.join(tmp, '_split')
    os.makedirs(split_dir, exist_ok=True)
    if item.by_subject:
        _split_subjects(item, place, tee, tempfile.mkdtemp(dir=split_dir))
        return
    try:
        results, unmatched, shared = split_workbook(item.src, opts.roster, split_dir)
    except Exception as e:
        tee(f'  [提示] 拆分失败,按整表归档 {item.fname}: {e}')
        targets = item.targets if opts.copy_to_each else item.targets[:1]
        for j, t in enumerate(targets):
            place(item.src, item.fname, item.unit, t, move=(j == len(targets) - 1))
        return
    if not results:
        place(item.src, item.fname, item.unit, '未分类', move=True)
        return
    for p, new_path in results.items():
        place(new_path, os.path.basename(new_path), item.unit, p.folder,
              move=True)
    if unmatched:
        tee(f'  [提示] {item.fname} 有 {unmatched} 行未匹配到人员,'
            f'请在「原始反馈」中的原表复核')
    if shared:
        tee(f'  [提示] {item.fname} 有 {shared} 行同时写着几个人,每人都放了一份,请核对')
    # 原表保留一份备查
    place(item.src, item.fname, item.unit, '原始反馈', move=True)
    tee(f'  [拆分] {item.fname} → {len(results)} 人')
