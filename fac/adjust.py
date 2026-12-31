# -*- coding: utf-8 -*-
"""归得不对的,自己改:换到别的文件夹、改资料类型、改文件名、改人员文件夹名。

列出归档库里的文件,改好后变成「整理已有文件夹」同一种清单去执行:归档记录、流水原件跟着走,涉及的人重新出表,能退回;
记成你自己改的,以后重新识别不会再改回去。
"""
import os

from . import batch, keep
from .library import SPECIAL_FOLDERS, UNCLS_DIR, Library
from .util import long_path, safe_folder_name

KINDS = ('银行流水', '其他数据', '疑似空值')


def rows(root):
    """[{'rid','rel','name','folder','kind','unit','batch','time','orig'}],新放进来的在前。"""
    from .accounts import COPY_DIR, is_generated
    lib = Library(root)
    nums, out, seen = batch.numbers(lib), [], set()
    for rid, st in lib.current_files().items():
        parts = st['path'].replace('\\', '/').split('/')
        rel = os.path.join(*parts)
        if st['gone'] or COPY_DIR in parts or parts[0] in SPECIAL_FOLDERS - {UNCLS_DIR} or not os.path.isfile(long_path(os.path.join(root, rel))):
            continue
        seen.add(os.path.normcase(rel))
        out.append({'rid': rid, 'rel': rel, 'name': parts[-1], 'folder': parts[0] if len(parts) > 1 else '',
                    'kind': next((k for k in KINDS if k in parts[1:-1]), ''), 'unit': st['unit'], 'batch': nums.get(rid, 0),
                    'time': st['time'].replace('T', ' ')[:16], 'orig': st['name']})
    from . import layout
    own = {os.path.basename(p) for p in layout.own_dirs(root)}
    for d in sorted(lib.existing - own) + [UNCLS_DIR]:                 # 你自己放进去、没有记录的
        for r, dirs, files in os.walk(long_path(os.path.join(root, d))):
            dirs[:] = sorted(x for x in dirs if not x.startswith('.'))
            for f in sorted(files):
                rel = os.path.relpath(os.path.join(r, f), long_path(root))
                parts = rel.split(os.sep)
                if f.startswith(('~$', '.')) or f in ('Thumbs.db', 'desktop.ini') or is_generated(rel) or os.path.normcase(rel) in seen:
                    continue
                out.append({'rid': '', 'rel': rel, 'name': f, 'folder': d, 'kind': next((k for k in KINDS if k in parts[1:-1]), ''),
                            'unit': '', 'batch': 0, 'time': '', 'orig': f})
    out.sort(key=lambda x: (-x['batch'], x['folder'], x['rel']))
    return out


def folders(root):
    """能选的目标:人员 / 企业文件夹(不含你自己建的那些)+ 未分类。"""
    from . import layout
    own = {os.path.basename(p) for p in layout.own_dirs(root)}
    return sorted(Library(root).existing - own) + [UNCLS_DIR]


def check_name(name, old):
    """文件名改得行不行:返回 (新文件名, 出错说明)。扩展名保持原来的。"""
    ext = os.path.splitext(old)[1]
    s = name.strip()
    if s.lower().endswith(ext.lower()) and ext:
        s = s[:-len(ext)]
    s = s.strip()
    if not s:
        return '', '文件名不能是空的'
    if s.startswith(('~$', '.', '账户汇总_', '流水总表_')):
        return '', '这个开头是软件自己用的,换一个'
    from .marks import split                        # 软件整理过的,标记留着
    return split(safe_folder_name(s) + ext)[0] + split(old)[1] + ext, ''


def check_folder(name, root, old=''):
    s = safe_folder_name(name.strip())
    if not name.strip():
        return '', '文件夹名不能是空的'
    if s in SPECIAL_FOLDERS - {UNCLS_DIR} or s.startswith((keep.BACKUP_PREFIX, '案件数据包', '.')) or (old and s == UNCLS_DIR):
        return '', '这个名字是软件自己用的,换一个'
    if old and s != old and os.path.exists(long_path(os.path.join(root, s))) and os.path.normcase(s) != os.path.normcase(old):
        return '', '已经有同名的文件夹了。要合到一起,请选中里面的文件「换到别的文件夹」'
    return s, ''


def make_plan(root, changes, renames=()):
    """changes: [(row, {'folder','kind','name'} 里改了的)] → tidyup.run 用的清单。"""
    from .tidyup import _raw_of
    lib = Library(root)
    items = []
    for row, new in changes:
        folder = new.get('folder') or row['folder']
        kind = new.get('kind') or row['kind'] or ('' if folder == UNCLS_DIR else '其他数据')
        src = os.path.join(root, row['rel'])
        if row['folder'] == UNCLS_DIR and folder != UNCLS_DIR and not new.get('kind'):
            from .doctype import detect_category
            kind = detect_category(src, row['orig'], row['unit'])
        if folder == UNCLS_DIR:
            kind = ''
        it = {'rel': row['rel'], 'src': src, 'raw': _raw_of(root, src), 'rid': row['rid'], 'unit': row['unit'], 'orig': row['orig'],
              'action': 'move', 'kind': kind, 'name': '', 'id': '', 'folder': folder, 'category': kind, 'from': row['folder'], 'on': True, 'why': '',
              'basis': '你手动改的', 'hand': True}
        if new.get('name'):
            it['newname'] = new['name']
        if folder == row['folder'] and kind == row['kind']:
            if not new.get('name'):
                continue
            it['action'] = 'name'
        items.append(it)
    return {'items': items, 'left': [], 'scanned': len(items), 'lib': lib, 'renames': [(a, b) for a, b in renames if a != b], 'old': False}


def run(root, changes, renames=(), **kw):
    from . import tidyup
    pl = make_plan(root, changes, renames)
    return tidyup.run(root, set(), the_plan=pl, only={x['rel'] for x in pl['items']}, **kw)
