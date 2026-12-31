# -*- coding: utf-8 -*-
"""一个文件夹里谁是谁:哪些子文件夹各算一个人,每个人的银行流水在哪。

- 归档库(有「归档记录.jsonl」,或各人有「银行流水」子文件夹):每个人员文件夹里分 银行流水 / 其他数据;
- 就地整理的文件夹(有「就地整理.json」):你自己分好的,不搬动、不改名。每个子文件夹算一个人(或一组),
  流水散在里面任何一层;没有子文件夹、或这个文件夹本身就是一个人的,整个文件夹算一个人;
  直接放在最外层的文件另算一组。
"""
import json
import os
import re

from . import keep
from .util import long_path

MARKER = '就地整理.json'
_SKIP = ('.', '~$', '原文件备份_', '案件数据包', keep.DIR)
_assume = set()                       # 还没写标记、这次先按就地整理看的(体检时用)


def _norm(p):
    return os.path.normcase(os.path.abspath(p))


class assume:
    """with assume(文件夹): 先按就地整理看,不写任何东西。"""

    def __init__(self, root):
        self.root = _norm(root)

    def __enter__(self):
        self.had = self.root in _assume
        _assume.add(self.root)

    def __exit__(self, *_a):
        if not self.had:
            _assume.discard(self.root)


def in_place(root):
    if keep.has_ledger(root):
        return False
    return _norm(root) in _assume or keep.has(root, MARKER)


def is_root(root):
    """归档库,或就地整理的文件夹。"""
    return keep.has_ledger(root) or in_place(root)


def mark(root):
    if not keep.has(root, MARKER):
        with open(long_path(keep.dest(root, MARKER)), 'w', encoding='utf-8') as fp:
            json.dump({'说明': '文件自动分类工具:这个文件夹按你自己的分法就地整理,不搬动、不改名。删掉这个文件不影响材料。', 'format': 1},
                      fp, ensure_ascii=False)


def own_dirs(root):
    """归档库最外层你自己建的文件夹:归档记录里没有登记,里面也不是「银行流水 / 其他数据」这种放法。哪里都不搬动它们。"""
    from .doctype import CAT_FLOW, CAT_OTHER
    from .emptyfile import BUCKET_EMPTY
    from .library import SPECIAL_FOLDERS, Library
    if in_place(root):
        return []
    tops = {os.path.normcase(st['path'].replace('\\', '/').split('/')[0]) for st in Library(root).current_files().values()}
    out = []
    for n in _subs(root):
        p = os.path.join(root, n)
        if n in SPECIAL_FOLDERS or os.path.normcase(n) in tops or \
                any(os.path.isdir(long_path(os.path.join(p, c))) for c in (CAT_FLOW, CAT_OTHER, BUCKET_EMPTY)):
            continue
        out.append(p)
    return out


def _is_tool(name):
    from .library import _TOOL_FILES
    return name.startswith(_TOOL_FILES) or name == MARKER


def _material(name):
    return not name.startswith(('~$', '.')) and name not in ('Thumbs.db', 'desktop.ini') and not name.endswith('.tmp')


def _has_files(d):
    for _r, dirs, files in os.walk(long_path(d)):
        dirs[:] = [x for x in dirs if not x.startswith('.')]
        if any(_material(f) for f in files):
            return True
    return False


def like_person(name):
    """文件夹名像一个人 / 一家企业:带证号或信用代码、是人名、是公司名。"""
    from .flowcore.names import is_person_name
    from .library import parse_folder
    n, code = parse_folder(name)
    if code:
        return True
    n = re.sub(r'^\d+[\s.、_-]*', '', n)                 # 「1.张三」
    n = re.sub(r'[((].*?[))]$', '', n).strip()
    first = re.split(r'[_\-\s]', n)[0]
    return is_person_name(first) or (bool(re.search(r'(?:公司|集团|合作社|经营部|商行|厂|店)$', n)) and '银行' not in n)


def _subs(root):
    try:
        names = sorted(os.listdir(long_path(root)))
    except OSError:
        return []
    return [n for n in names if not n.startswith(_SKIP) and n not in ('流水原件', '流水整理版', '重复副本')
            and os.path.isdir(long_path(os.path.join(root, n))) and _has_files(os.path.join(root, n))]


def split_by_sub(root):
    """就地整理时要不要按子文件夹分人。"""
    subs = _subs(root)
    if not subs:
        return False
    return any(like_person(n) for n in subs) or not like_person(os.path.basename(os.path.normpath(root)))


def people(root):
    """就地整理的文件夹里,各人的文件夹(最外层散放的文件算在 root 自己名下)。"""
    if not split_by_sub(root):
        return [root]
    out = [os.path.join(root, n) for n in _subs(root)]
    loose = [n for n in os.listdir(long_path(root)) if _material(n) and not _is_tool(n)
             and os.path.isfile(long_path(os.path.join(root, n)))]
    return out + ([root] if loose else [])


def walk(folder):
    """和 os.walk 一样;就地整理的最外层不看本工具生成的表和数据包,按子文件夹分了人的只看最外层散放的文件。"""
    top = in_place(folder)
    only_top = top and split_by_sub(folder)
    for r, dirs, files in os.walk(long_path(folder)):
        if top:
            dirs[:] = [d for d in dirs if not d.startswith(_SKIP)]
            files = [f for f in files if not _is_tool(f) and f != '待整理流水.json']
            top = False
        yield r, dirs, files
        if only_top:
            return


def flow_sub(person_dir):
    """这个人的流水在哪个子文件夹:'银行流水';没分类的是 ''(就在这个人的文件夹里)。"""
    from .accounts import FLOW_SUB
    if os.path.isdir(long_path(os.path.join(person_dir, FLOW_SUB))):
        return FLOW_SUB
    return '' if in_place(person_dir) or in_place(os.path.dirname(os.path.normpath(person_dir))) else FLOW_SUB


def flow_dir(person_dir):
    sub = flow_sub(person_dir)
    return os.path.join(person_dir, sub) if sub else person_dir


def label(person_dir):
    return os.path.basename(os.path.normpath(person_dir))


def dir_of(root, folder):
    """人员文件夹名 → 路径(最外层散放的那一组,名字就是整个文件夹的名字)。"""
    d = os.path.join(root, folder)
    if folder == label(root) and in_place(root) and not os.path.isdir(long_path(d)):
        return root
    return d


def folders(root):
    """有银行流水可看的人员文件夹名。"""
    from .library import SPECIAL_FOLDERS, UNCLS_DIR
    from .accounts import FLOW_SUB, SUMMARY_PREFIX
    if in_place(root):
        return [label(d) for d in people(root) if label(d) != UNCLS_DIR
                and any(f.startswith(SUMMARY_PREFIX) for f in os.listdir(long_path(flow_dir(d))))]
    try:
        names = sorted(os.listdir(long_path(root)))
    except OSError:
        return []
    return [n for n in names if n not in SPECIAL_FOLDERS and not n.startswith(_SKIP)
            and os.path.isdir(long_path(os.path.join(root, n, FLOW_SUB)))]


def holder_name(person_dir):
    """文件夹名里的姓名 / 单位名;就地整理的去掉你加的编号、「的材料」这类字样,看不出是谁的返回 ''。"""
    from .library import parse_folder
    base = label(person_dir)
    name = parse_folder(base)[0]
    if not (in_place(person_dir) or in_place(os.path.dirname(os.path.normpath(person_dir)))):
        return name
    if not like_person(base):
        short = re.sub(r'(?:的)?(?:全部|相关)?(?:银行)?(?:材料|资料|流水|反馈|数据|信息|情况|明细)+$', '', base)
        return holder_name(os.path.join(os.path.dirname(person_dir), short)) if short and short != base else ''
    name = re.sub(r'^\d+[\s.、_-]*', '', name)
    return re.split(r'[_\-\s]', re.sub(r'[((].*?[))]$', '', name).strip())[0]
