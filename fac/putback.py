# -*- coding: utf-8 -*-
"""放回原样:V5.14.0 及以前,「整理已有文件夹」会把你在归档库里自己建的文件夹当新材料拆开归档,这里把它们恢复。

当时每份原件都按原来的结构留了备份,归档日志写着备份在「手动放入的材料」里:
  - 备份里的文件夹照原样复制回归档库最外层(备份不动;原处已有同名文件的不覆盖);
  - 当时归到别处的那几份(归档记录里时间、内容都对得上的)收进这次整理的备份,不留两份;
  - 没进备份的压缩包从「手动放入的材料」搬回来。
走的是「整理已有文件夹」同一套记录,不满意可以「退回上次整理」。
"""
import datetime
import os
import re
import shutil

from . import keep
from .library import Library
from .util import long_path, sha1_of

from .library import LOOSE_DIR  # noqa: E402
ASIDE = '当时归到别处的'
_STAMP = re.compile(r'(\d{8}_\d{6})')


def _time(name):
    m = _STAMP.search(name)
    try:
        return datetime.datetime.strptime(m.group(1), '%Y%m%d_%H%M%S') if m else None
    except ValueError:
        return None


def _runs(root):
    """归档手动放入材料的那几次:[开始时间]。"""
    out = []
    for p in keep.logs(root):
        if '体检' in os.path.basename(p) or _time(os.path.basename(p)) is None:
            continue
        try:
            with open(long_path(p), encoding='utf-8', errors='replace') as fp:
                if re.search(LOOSE_DIR + r'[^/\\\n]*[/\\]' + keep.BACKUP_PREFIX, fp.read()):
                    out.append(_time(os.path.basename(p)))
        except OSError:
            continue
    return sorted(out)


def _files(d):
    for r, dirs, files in os.walk(long_path(d)):
        dirs.sort()
        for f in sorted(files):
            if f not in ('Thumbs.db', 'desktop.ini'):
                yield os.path.relpath(os.path.join(r, f), long_path(d))


def plan(root):
    """→ {'tops': [文件夹名], 'files': [(备份, 相对位置)], 'placed': [记录 id], 'zips': [(现在, 相对位置或 '')], 'backups': [备份名]}"""
    out = {'tops': [], 'files': [], 'placed': [], 'zips': [], 'backups': []}
    backs = [b for b in keep.backups(root) if '整理前' not in b and '归档前' not in os.path.basename(b)]
    if not backs:
        return out
    lib, runs = Library(root), _runs(root)
    done = set()
    for r in lib._read_ledger():
        if r.get('type') == 'putback':
            (done.discard if r.get('undo') else done.add)(r.get('backup'))
    state = None
    for b in sorted(backs, key=os.path.basename):
        end = _time(os.path.basename(b))
        start = max((t for t in runs if end and t <= end), default=None)
        rels = [r for r in _files(b) if os.sep in r]              # 直接放在最外层的单个文件本来就是新材料
        if start is None or not rels or os.path.basename(b) in done:
            continue
        out['backups'].append(os.path.basename(b))
        out['tops'] += [t for t in dict.fromkeys(r.split(os.sep)[0] for r in rels) if t not in out['tops']]
        out['files'] += [(b, r) for r in rels if not os.path.exists(long_path(os.path.join(root, r)))]
        if state is None:
            state = {k: st for k, st in lib.current_files().items() if not st['gone']}
        want = {(sha1_of(os.path.join(b, r)), os.path.basename(r)) for r in rels}
        lo, hi = start.isoformat(), (end + datetime.timedelta(seconds=2)).isoformat()
        out['placed'] += [k for k, st in state.items() if (st['sha1'], st['name']) in want and lo <= st['time'] <= hi]
    if out['tops']:
        from .extract import archive_kind
        for n in sorted(os.listdir(long_path(root))):
            if not re.fullmatch(LOOSE_DIR + r'(?: ?\(\d+\)|_\d+)?', n) or not os.path.isdir(long_path(os.path.join(root, n))):
                continue
            for r in _files(os.path.join(root, n)):
                if not archive_kind(os.path.basename(r)):
                    continue
                parts = r.split(os.sep)
                same = parts[0] in out['tops'] and len(parts) > 1      # 还在原来的结构里
                to = r if same else os.path.join(out['tops'][0], parts[-1]) if len(out['tops']) == 1 else ''
                out['zips'].append((os.path.join(root, n, r), to))
    if not (out['files'] or out['placed']):
        return {k: [] for k in out}
    return out


def flattened(root):
    """旧版「改成按资料类型分」跑过的话,可能是从你在人员文件夹里建的子文件夹挪出来的文件:归档记录里没有、又放在资料类型文件夹里的。
    当时没记原来的位置,只能列出来。返回 [相对位置]。"""
    from .accounts import is_generated
    from .library import SPECIAL_FOLDERS
    hit = False
    for p in keep.logs(root):
        if '体检' in os.path.basename(p) and not hit:
            try:
                with open(long_path(p), encoding='utf-8', errors='replace') as fp:
                    hit = bool(re.search(r'按资料类型重新放好:挪了 [1-9]', fp.read()))
            except OSError:
                pass
    if not hit:
        return []
    lib = Library(root)
    norm = lambda r: os.path.normcase(os.path.normpath(r))  # noqa: E731
    known = {norm(st['path']) for st in lib.current_files().values() if not st['gone']}
    out = []
    for d in sorted(lib.existing):
        if d in SPECIAL_FOLDERS or d.startswith(LOOSE_DIR):
            continue
        for sub in ('银行流水', '其他数据'):
            for r in _files(os.path.join(root, d, sub)):
                rel = os.path.join(d, sub, r)
                if norm(rel) not in known and not is_generated(rel) and not r.startswith('~$'):
                    out.append(rel)
    return out


def apply(root, keeper, log=print):
    """返回 (放回几份, 涉及的人员文件夹)。"""
    from .accounts import MADE, is_generated
    from .tidyup import _raw_of
    pl = plan(root)
    if not pl['tops']:
        return 0, []
    flat = flattened(root)
    log('\n把你自己建的文件夹放回原样:' + '、'.join(pl['tops'][:10]))
    n, touched, lib = 0, [], Library(root, log)
    for b, rel in pl['files']:
        dst = os.path.join(root, rel)
        try:
            os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
            shutil.copy2(long_path(os.path.join(b, rel)), long_path(dst))
            keeper.new(dst)
            n += 1
        except OSError as e:
            log(f'  [提示] {rel} 没放回:{e}')
    for src, rel in pl['zips']:
        dst = os.path.join(root, rel) if rel else ''
        if not rel or os.path.exists(long_path(dst)):
            log(f'  [提示] 压缩包 {os.path.basename(src)} 原来在哪个文件夹看不出来,留在「{os.path.relpath(os.path.dirname(src), root)}」')
            continue
        try:
            os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
            shutil.move(long_path(src), long_path(dst))
            keeper.move(src, dst)
            n += 1
            if os.path.basename(src) == rel.split(os.sep, 1)[-1] and os.path.relpath(src, root).split(os.sep, 1)[-1] != rel:
                log(f'  压缩包 {os.path.basename(src)} 放在「{rel.split(os.sep)[0]}」里;原来在哪个子文件夹没有记录,要再放深一层的请自己挪')
        except OSError as e:
            log(f'  [提示] {os.path.basename(src)} 没放回:{e}')
    state = lib.current_files()
    for rid in pl['placed']:
        st = state[rid]
        cur = os.path.join(root, st['path'])
        if not os.path.isfile(long_path(cur)):
            continue
        if not all(os.path.isfile(long_path(os.path.join(root, r))) for r in
                   [r for b, r in pl['files'] if os.path.basename(r) == st['name']]):
            continue                                 # 原处没放回成功的,归档的这份就留着
        raw = _raw_of(root, cur)
        for p in dict.fromkeys((cur, raw)):
            if os.path.isfile(long_path(p)):
                q = os.path.join(keeper.dir, ASIDE, os.path.relpath(p, root))
                try:
                    os.makedirs(long_path(os.path.dirname(q)), exist_ok=True)
                    shutil.move(long_path(p), long_path(q))
                except OSError as e:
                    log(f'  [提示] {os.path.relpath(p, root)} 没收走(是不是正打开着?):{e}')
                    continue
                keeper.move(p, q, rid if p == cur else '', st['folder'], st['category'])
        if not os.path.isfile(long_path(cur)):
            lib._append({'type': 'gone', 'id': rid, 'by': 'putback'})
        d = os.path.join(root, st['folder'])
        if d not in touched:
            touched.append(d)
    for d in list(touched):                          # 只剩生成的表的文件夹去掉
        made, other = [], False
        for r, _dirs, fs in os.walk(long_path(d)):
            made += [os.path.join(r, f) for f in fs if f.startswith(MADE)]
            other |= any(not is_generated(os.path.relpath(os.path.join(r, f), long_path(root))) for f in fs)
        if not other:
            for p in made:
                keeper.save(os.path.join(root, os.path.relpath(p, long_path(root))))
                os.remove(p)
        for r, _dirs, _fs in sorted(os.walk(long_path(d)), key=lambda x: -len(x[0])):
            if not os.listdir(r):
                os.rmdir(r)
        if not os.path.isdir(long_path(d)):
            touched.remove(d)
    for x in os.listdir(long_path(root)):            # 「手动放入的材料」里只剩空文件夹的去掉
        if x.startswith(LOOSE_DIR) and os.path.isdir(long_path(os.path.join(root, x))):
            for r, _dirs, _fs in sorted(os.walk(long_path(os.path.join(root, x))), key=lambda t: -len(t[0])):
                if not os.listdir(r):
                    os.rmdir(r)
    for b in pl['backups']:
        lib._append({'type': 'putback', 'backup': b})
    keeper._w({'op': 'putback', 'backups': pl['backups']})
    log(f'放回 {n} 份;当时归到别处的 {len(pl["placed"])} 份收进「{os.path.basename(keeper.dir)}」。')
    if flat:
        log(f'另有 {len(flat)} 份可能是从你在人员文件夹里建的子文件夹挪出来的,当时没记原来的子文件夹,没有动:')
        for r in flat[:50]:
            log(f'  {r}')
    return n, touched
