# -*- coding: utf-8 -*-
"""「整理已有文件夹」里要搬动、改写文件的部分:按现在的规则重新识别、先列清单、能退回。

重新识别用的就是归档时的那一套:把归档库里的原件按当初的文件名、来源单位摆进临时文件夹(硬链接,不占空间),
走一遍归档计划(只要计划,不执行),再和现在的位置比。只列有变化的:
  - 「未分类」里现在认得出是谁的(包括几个人的汇总表按人拆开);
  - 文件夹只写了证号、现在知道姓名的,补上姓名;
  - 放错资料类型的(比如公安档案放进了「银行流水」)。
你自己挪动、改过的文件不动;新结果和现在放的人不一样的只列出来,默认不勾。

退回:每次处理前把会改写的文件存一份在「原文件备份_整理前_时间」,搬动、改名、新增的都记在里面的「整理记录.jsonl」。
"""
import datetime
import json
import os
import shutil
import tempfile

from . import keep, layout, marks
from .library import LEDGER_NAME, SPECIAL_FOLDERS, UNCLS_DIR, Library, parse_folder
from .util import long_path, safe_folder_name, sha1_of, unique_path

RULES = 3                               # 识别规则的版次:归档记录里记着这个库按哪一版整理过
BACKUP = '原文件备份_整理前_'
LOG = '整理记录.jsonl'
RAW = '原始反馈'
AHEAD = {'loose', 'own', 'regroup', 'sync', 'dup'}      # 先做的几项:各有自己的备份或清单,不在「退回」范围里


# ---------- 这个库是不是旧版整理的 ----------

def rules_of(lib):
    v = 0
    for r in lib._read_ledger():
        if r.get('type') == 'rules':
            v = int(r.get('v') or 0)
    return v


def is_old(root):
    """归档库里的文件是旧版规则归的。没有归档记录的不算。"""
    if not keep.has_ledger(root):
        return False
    lib = Library(root)
    return rules_of(lib) < RULES and any(not st['gone'] for st in lib.current_files().values())


def set_rules(root, v=RULES):
    lib = Library(root)
    if os.path.isfile(long_path(lib.ledger_path)) and rules_of(lib) != v:
        lib._append({'type': 'rules', 'v': v})


# ---------- 重新识别:出清单 ----------

def _n(rel):
    return os.path.normcase(os.path.normpath(rel))


def _hand_moved(lib):
    """你自己挪过、预览里改归过的记录 id。程序挪的(认领、改分类、xls 转 xlsx)不算。"""
    out, state = set(), {}
    for r in lib._read_ledger():
        if r.get('type') == 'file':
            rid = r.get('id') or r.get('path')
            state[rid] = r.get('path') or ''
            if r.get('auto'):
                out.add(rid)
        elif r.get('type') == 'move' and r.get('id') in state:
            old, new = state[r['id']], r.get('path') or ''
            state[r['id']] = new
            same = _n(marks.stems(old)[0]) == _n(marks.stems(new)[0])
            if r.get('hand') or not (r.get('claimed') or r.get('by') or r.get('regroup') or same):
                out.add(r['id'])
    return out


def _raw_of(root, path):
    """整理过的流水 → 留底的原件;没整理过的就是它自己。"""
    from .export_pkg import _original
    top = os.path.join(root, os.path.relpath(path, root).split(os.sep)[0])
    if os.path.basename(top) == UNCLS_DIR:
        from .accounts import FLOW_EXTS, ORIG_DIR
        bases = marks.stems(os.path.join(top, ORIG_DIR, os.path.relpath(path, top)))
        return next((b + e for b in bases for e in FLOW_EXTS if os.path.isfile(long_path(b + e))), path) \
            if path.lower().endswith('.xlsx') else path
    return _original(top, path)


def _link(src, dst):
    os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
    try:
        os.link(long_path(src), long_path(dst))
    except OSError:
        shutil.copy2(long_path(src), long_path(dst))


def _roster(lib, roster):
    """名单:界面里的 + 归档库里带证号的人(只有姓名的不加,免得挡住文件里写着的证号)。"""
    from .pipeline import library_people
    from .roster import Person, Roster
    have = list(roster.persons) if roster is not None else []
    names, ids = {p.name for p in have}, {i for p in have for i in p.ids}
    extra = [Person(n, [c]) for n, c in library_people(lib) if c and n not in names and c not in ids]
    for p in extra:
        p.from_lib = True
    return Roster(have + extra)


def _replan(files, roster, tmp, log, progress, cancel):
    """files: {键: (原件, 原文件名, 来源单位)} → {键: PlanItem}"""
    from .pipeline import JobOptions, run_job
    src, at = os.path.join(tmp, '材料'), {}
    for k, (raw, name, unit) in files.items():
        d = os.path.join(src, safe_folder_name(unit) if unit else '归档库', str(k))
        p = os.path.join(d, safe_folder_name(os.path.splitext(name)[0])[:150] + os.path.splitext(name)[1])
        try:
            _link(raw, p)
        except OSError as e:
            log(f'  [提示] {name} 读不了,没有重新识别:{e}')
            continue
        at[os.path.normcase(os.path.abspath(p))] = k
    plans = {}

    def grab(plan):
        for it in plan:
            k = at.get(os.path.normcase(os.path.abspath(it.src)))
            if k is not None:
                plans[k] = it
        return False                    # 只要计划,不执行
    if at:
        run_job(JobOptions([src], os.path.join(tmp, '计划'), roster, unit_mode='category', preview=True, short_names=True,
                           auto_id=True, content_match=True, empty_detect=True, lib_roster=False),
                log=lambda *_a: None, progress=lambda what, i, n: progress and progress('重新识别', i, n),
                ask_password=lambda *_a: None, confirm_cb=grab, cancel_event=cancel)
    return plans


def plan(root, log=print, progress=None, cancel=None, roster=None, everything=None):
    """出清单,不改动任何文件。everything:连已经归好的一起看(默认:旧版整理的库才看)。

    → {'items', 'left', 'scanned', 'lib', 'renames', 'old'}
    item:{'rel','src','kind','name','id','basis','folder','category','action','on','why'}
    action:move 挪到这个人 / split 按人拆开 / name 只改文件名。newname:文件名前面写的是压缩包名的,改成什么。
    rename 的单列在 'renames':[(旧文件夹名, 新文件夹名)]。"""
    from . import claim
    from .accounts import FLOW_SUB
    root = os.path.normpath(root)
    old = is_old(root)
    everything = old if everything is None else everything
    lib = Library(root, log)
    state = {rid: st for rid, st in lib.current_files().items()
             if not st['gone'] and os.path.isfile(long_path(os.path.join(root, st['path'])))}
    by_rel = {_n(st['path']): (rid, st) for rid, st in state.items()}
    hand = _hand_moved(lib)
    files, info = {}, {}

    def take(path, rid, st):
        k = len(files)
        rel = os.path.relpath(path, root)
        raw = _raw_of(root, path)
        files[k] = (raw, st['name'] if st else os.path.basename(path), st['unit'] if st else '')
        info[k] = (rel, path, rid, st)
    for p in claim._uncls_files(root, any_type=True):
        rid, st = by_rel.get(_n(os.path.relpath(p, long_path(root))), ('', None))
        if rid not in hand:
            take(os.path.join(root, os.path.relpath(p, long_path(root))), rid, st)
    n_unc = len(files)
    if everything:
        from .accounts import COPY_DIR
        for rid, st in state.items():
            if st['folder'] not in SPECIAL_FOLDERS and rid not in hand and COPY_DIR not in st['path'].replace('\\', '/').split('/'):
                take(os.path.join(root, st['path']), rid, st)
    items, left, done = [], [], set()
    tmp = tempfile.mkdtemp(prefix='.分类tmp_', dir=long_path(root))
    try:
        plans = _replan(files, _roster(lib, roster), tmp, log, progress, cancel)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if cancel is not None and cancel.is_set():
        return None
    for k in sorted(plans, key=lambda k: (info[k][0].split(os.sep)[0] == UNCLS_DIR, k)):
        it, (rel, path, rid, st) = plans[k], info[k]
        parts = rel.split(os.sep)
        here = parts[0]
        base = {'rel': rel, 'src': path, 'raw': files[k][0], 'rid': rid, 'unit': files[k][2], 'orig': files[k][1],
                'basis': it.via, 'on': True, 'why': it.doubt or '', 'from': here}
        if it.action == 'split':
            if here != UNCLS_DIR and not (st and st['folder'] == here):
                continue
            items.append(dict(base, action='split', kind='几个人的汇总表', name='、'.join(parse_folder(t)[0] or t for t in it.targets),
                              id='', folder='、'.join(it.targets), category=FLOW_SUB,
                              why=base['why'] or ('' if here == UNCLS_DIR else f'现在整份放在「{here}」名下')))
            done.add(k)
            continue
        want = it.targets[0]
        if want in SPECIAL_FOLDERS:
            continue
        done.add(k)
        folder = lib.resolve(want)
        cat = '疑似空值' if it.empty else it.category or '其他数据'
        n, c = parse_folder(folder)
        row = dict(base, action='move', kind=cat, name=n, id=c, folder=folder, category=cat)
        if here == UNCLS_DIR:
            items.append(row)
            continue
        now = lib.renames.get(here, here)
        sub = parts[1] if len(parts) > 2 else ''
        if now == folder:
            if sub in ('银行流水', '其他数据') and cat != sub and cat != '疑似空值':
                items.append(dict(row, basis=f'资料类型是「{cat}」'))
        elif Library._who(now) != Library._who(folder):
            same = parse_folder(now)[0] == n and not parse_folder(now)[1]      # 原来只有姓名,现在知道证号
            items.append(dict(row, on=same, why=row['why'] or ('' if same else f'和现在放的「{here}」不是一个人,请核对')))
    # 规则认不出的,再按账号、卡号对开户信息
    got = {_n(info[k][0]) for k in done}
    pl = claim.plan(root, log=log, lib=lib)
    for it in pl['items']:
        if _n(it['rel']) not in got:
            rid, st = by_rel.get(_n(it['rel']), ('', None))
            if rid in hand:
                continue
            items.append(dict(it, action='move', category=it.get('category') or FLOW_SUB, rid=rid, on=True, why='',
                              raw=_raw_of(root, it['src']), unit=st['unit'] if st else '', orig=st['name'] if st else '',
                              **{'from': UNCLS_DIR}))
            got.add(_n(it['rel']))
    why = {_n(x['rel']): x['why'] for x in pl['left']}
    for k in range(n_unc):
        rel = info[k][0]
        if _n(rel) not in got:
            left.append({'rel': rel, 'why': why.get(_n(rel)) or '文件名和内容里都没认出是谁的'})
    # 两份规则都想补名的,以归档计划为准;只列真的会改的
    renames = [(a, b) for a, b in lib.renames.items()
               if os.path.isdir(long_path(os.path.join(root, a))) and not os.path.exists(long_path(os.path.join(root, b)))]
    # 旧规则当成重复挪开的流水,其实比留下的那份多出字段的:放回去,合并时互相补
    if everything:
        from .dupfiles import wrong_copies
        for folder in lib.existing:
            for p in wrong_copies(os.path.join(root, folder)):
                rel = os.path.relpath(p, root)
                rid, st = by_rel.get(_n(rel), ('', None))
                items.append({'rel': rel, 'src': p, 'raw': p, 'rid': rid, 'unit': st['unit'] if st else '', 'orig': st['name'] if st else '',
                              'action': 'move', 'kind': '银行流水', 'name': parse_folder(folder)[0], 'id': '', 'folder': folder, 'category': FLOW_SUB,
                              'from': folder, 'on': True, 'why': '', 'basis': '不是重复:有留下的那份没有的内容'})
    # 文件名前面的【】是压缩包名的:改成认得出的来源,认不出就去掉
    from .unitlabel import relabel
    todo = {_n(x['rel']): x for x in items}
    for rid, st in state.items():
        base = os.path.basename(st['path'])
        got = None if rid in hand else relabel(base, st['unit'])
        if not got:
            continue
        it = todo.get(_n(st['path']))
        if it is not None:
            it['newname'] = got[0]
            continue
        path = os.path.join(root, st['path'])
        items.append({'rel': os.path.normpath(st['path']), 'src': path, 'raw': _raw_of(root, path), 'rid': rid, 'unit': st['unit'], 'orig': st['name'],
                      'action': 'name', 'newname': got[0], 'kind': '改文件名', 'name': '', 'id': '', 'folder': st['folder'],
                      'category': st['category'], 'from': st['path'].replace('\\', '/').split('/')[0], 'on': not got[1],
                      'basis': '文件名前面写的是压缩包名', 'why': '像是单位名,是来源就不用勾' if got[1] else ''})
    items.sort(key=lambda x: (x['from'] != UNCLS_DIR, not x['on'], x['folder'], x['rel']))
    return {'items': items, 'left': left, 'scanned': len(files), 'lib': lib, 'renames': renames, 'old': old and everything}


# ---------- 处理前存一份、记一笔 ----------

class Keeper:
    """一次处理的备份和记录。op:rename / move / save(改写前存了一份)/ new(新增的文件)。"""

    def __init__(self, root):
        self.root = root
        self.dir = unique_path(keep.folder(root), f'{BACKUP}{datetime.datetime.now():%Y%m%d_%H%M%S}')
        os.makedirs(long_path(self.dir))
        self._w({'op': 'start', 'package': os.path.isdir(long_path(os.path.join(root, '案件数据包'))), 'rules': rules_of(Library(root)), 'marker': layout.in_place(root),
                 'time': datetime.datetime.now().isoformat(timespec='seconds')})
        self.saved = set()

    def _w(self, rec):
        with open(long_path(os.path.join(self.dir, LOG)), 'a', encoding='utf-8') as fp:
            fp.write(json.dumps(rec, ensure_ascii=False) + '\n')

    def rename(self, old, new):
        self._w({'op': 'rename', 'from': old, 'to': new})

    def move(self, a, b, rid='', folder='', category=''):
        self._w({'op': 'move', 'from': self._rel(a), 'to': self._rel(b), 'id': rid, 'folder': folder, 'category': category})

    def new(self, path, rid=''):
        self._w({'op': 'new', 'path': self._rel(path), 'id': rid})

    def _rel(self, p):
        return os.path.relpath(p, self.root).replace(os.sep, '/')

    def save(self, path):
        rel = self._rel(path)
        if _n(rel) in self.saved or not os.path.isfile(long_path(path)):
            return
        dst = os.path.join(self.dir, '改写前', *rel.split('/'))
        os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
        self._copy(path, dst, rel)
        self.saved.add(_n(rel))
        self._w({'op': 'save', 'path': rel})

    def _copy(self, path, dst, rel):
        """以前备份过一模一样的,链接到那一份,不再多占空间(备份里的文件不会再被改写)。"""
        size, digest = os.path.getsize(long_path(path)), None
        for b in [x for x in keep.backups(self.root, BACKUP) if _n(x) != _n(self.dir)][:5]:
            old = os.path.join(b, '改写前', *rel.split('/'))
            try:
                if os.path.getsize(long_path(old)) != size:
                    continue
                digest = digest or sha1_of(path)
                if sha1_of(old) == digest:
                    os.link(long_path(old), long_path(dst))
                    return
            except OSError:
                continue
        shutil.copy2(long_path(path), long_path(dst))

    def _drop_same(self):
        """处理完发现其实没改动的,备份里不留。"""
        for r in _read(self.dir):
            if r['op'] != 'save':
                continue
            src, now = os.path.join(self.dir, '改写前', *r['path'].split('/')), os.path.join(self.root, *r['path'].split('/'))
            try:
                if os.path.getsize(long_path(src)) == os.path.getsize(long_path(now)) and sha1_of(src) == sha1_of(now):
                    self._w({'op': 'same', 'path': r['path']})
                    os.remove(long_path(src))
                    d = os.path.dirname(src)
                    while _n(d) != _n(self.dir) and not os.listdir(long_path(d)):
                        os.rmdir(long_path(d))
                        d = os.path.dirname(d)
            except OSError:
                continue

    def snapshot(self):
        """现在有哪些文件(处理完对照,多出来的记成 new)。数据包每次整体重写,不记。"""
        out = {}
        for r, dirs, files in os.walk(long_path(self.root)):
            dirs[:] = [d for d in dirs if not d.startswith(('.', '原文件备份', '案件数据包')) and d != keep.LOGS]
            for f in files:
                if not f.startswith(('分类日志_', LEDGER_NAME, layout.MARKER, '~$')):
                    p = os.path.join(r, f)
                    out[_n(os.path.relpath(p, long_path(self.root)))] = p
        return out

    def finish(self, before, led):
        for rid, st in Library(self.root).current_files().items():      # xls 转 xlsx 的,归档记录里的位置也变了
            if rid in led and _n(led[rid]) != _n(st['path']):
                self._w({'op': 'led', 'id': rid, 'path': led[rid]})
        gone = set(before) - set(self.snapshot())
        for k, p in self.snapshot().items():
            if k not in before:
                self._w({'op': 'new', 'path': os.path.relpath(p, long_path(self.root)).replace(os.sep, '/'), 'id': ''})
        self._drop_same()
        self._w({'op': 'done', 'lost': len([k for k in gone if k not in self.saved])})

    def empty(self):
        return not any(r['op'] in ('rename', 'move', 'save', 'new') for r in _read(self.dir))


def _read(d):
    out = []
    try:
        with open(long_path(os.path.join(d, LOG)), encoding='utf-8') as fp:
            for line in fp:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue                 # 断电时写了一半的最后一行
    except OSError:
        pass
    same = {r['path'] for r in out if r.get('op') == 'same'}
    return [r for r in out if r.get('op') != 'same' and not (r.get('op') == 'save' and r['path'] in same)]


def last(root):
    """最近一次还能退回的处理:{'dir', 'time', 'moves', 'saves', 'news'};没有返回 None。"""
    for d in keep.backups(root, BACKUP):
        recs = _read(d)
        if recs and not any(r['op'] == 'undone' for r in recs):
            c = {k: sum(1 for r in recs if r['op'] == k) for k in ('rename', 'move', 'save', 'new')}
            return {'dir': d, 'time': recs[0].get('time', '').replace('T', ' '), 'moves': c['move'] + c['rename'],
                    'saves': c['save'], 'news': c['new']}
    return None


def undo(root, log=print):
    """退回最近一次处理。处理之后你又改过的文件,现在的样子先收进备份的「退回前」再换回去,不会丢。"""
    root = os.path.normpath(root)
    keep.settle(root, log)
    b = last(root)
    if b is None:
        log('没有可以退回的整理。')
        return None
    d, recs, lib = b['dir'], _read(b['dir']), Library(root)
    aside = os.path.join(d, '退回前')
    n = {'moved': 0, 'restored': 0, 'removed': 0, 'failed': 0}

    def full(rel):
        if rel in keep.NAMES:                  # 收进「软件记录」之前做的整理
            return keep.find(root, rel)
        return marks.now(os.path.join(root, *rel.split('/')))

    def stash(rel):
        p, q = full(rel), os.path.join(aside, *rel.split('/'))
        os.makedirs(long_path(os.path.dirname(q)), exist_ok=True)
        shutil.move(long_path(p), long_path(unique_path(os.path.dirname(q), os.path.basename(q))))

    def prune(p):
        p = os.path.dirname(p)
        while _n(p) != _n(root) and os.path.isdir(long_path(p)) and not os.listdir(long_path(p)):
            os.rmdir(long_path(p))
            p = os.path.dirname(p)
    for r in reversed(recs):
        op = r['op']
        try:
            if op == 'new' and os.path.isfile(long_path(full(r['path']))):
                stash(r['path'])
                prune(full(r['path']))
                n['removed'] += 1
                if r.get('id'):
                    lib._append({'type': 'gone', 'id': r['id']})
            elif op == 'save':
                src = os.path.join(d, '改写前', *r['path'].split('/'))
                if os.path.isfile(long_path(full(r['path']))):
                    stash(r['path'])
                dst = os.path.join(root, *r['path'].split('/'))
                os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
                shutil.copy2(long_path(src), long_path(dst if r['path'] not in keep.NAMES else full(r['path'])))
                n['restored'] += 1
            elif op == 'move':
                a, z = full(r['from']), full(r['to'])
                if not os.path.isfile(long_path(z)):
                    n['failed'] += 1
                    log(f'  [提示] {r["to"]} 不在原处了,没有退回')
                    continue
                os.makedirs(long_path(os.path.dirname(a)), exist_ok=True)
                if os.path.exists(long_path(a)):
                    a = unique_path(os.path.dirname(a), os.path.basename(a))
                shutil.move(long_path(z), long_path(a))
                prune(z)
                n['moved'] += 1
                if r.get('id'):
                    lib._append({'type': 'move', 'id': r['id'], 'path': os.path.relpath(a, root), 'folder': r.get('folder') or '',
                                 'category': r.get('category') or '', 'by': 'undo'})
            elif op == 'rename':
                a, z = os.path.join(root, r['from']), os.path.join(root, r['to'])
                if os.path.isdir(long_path(z)) and not os.path.exists(long_path(a)):
                    os.rename(long_path(z), long_path(a))
                    lib._append({'type': 'rename', 'from': r['to'], 'to': r['from']})
                    n['moved'] += 1
            elif op == 'led':
                lib._append({'type': 'move', 'id': r['id'], 'path': r['path'], 'folder': r['path'].replace('\\', '/').split('/')[0],
                             'by': 'undo'})
            elif op == 'putback':
                for x in r['backups']:
                    lib._append({'type': 'putback', 'backup': x, 'undo': True})
            elif op == 'start':
                if os.path.isfile(long_path(lib.ledger_path)):
                    lib._append({'type': 'rules', 'v': r.get('rules') or 0})
        except OSError as e:
            n['failed'] += 1
            log(f'  [提示] 有一处没退回(文件是否正打开着?):{e}')
    with open(long_path(os.path.join(d, LOG)), 'a', encoding='utf-8') as fp:
        fp.write(json.dumps({'op': 'undone', 'time': datetime.datetime.now().isoformat(timespec='seconds')}) + '\n')
    log(f'已退回 {b["time"]} 的整理:搬回、改回名 {n["moved"]} 处,恢复 {n["restored"]} 份,拿掉当时新增的 {n["removed"]} 份'
        + (f',{n["failed"]} 处没退回' if n['failed'] else '') + f'。换下来的都收在「{os.path.basename(d)}」里。')
    from . import export_pkg
    if recs[0].get('package'):
        export_pkg.refresh(root, log=log)
    elif os.path.isdir(long_path(os.path.join(root, export_pkg.PKG_DIR))):         # 当时才有的数据包
        shutil.rmtree(long_path(os.path.join(root, export_pkg.PKG_DIR)), ignore_errors=True)
    if not recs[0].get('marker') and layout.in_place(root):
        os.remove(long_path(keep.find(root, layout.MARKER)))
    return dict(n, dir=d)


# ---------- 按清单处理 ----------

def apply(root, the_plan, only=None, keeper=None, log=print):
    """按清单搬动、拆开。only:只动这些 rel。返回 (处理了几份, 涉及的人员文件夹)。"""
    from .accounts import FLOW_SUB, ORIG_DIR
    lib = the_plan['lib']
    lib.renames = dict(the_plan['renames'])
    for a, b in the_plan['renames']:
        keeper.rename(a, b)
    lib.apply_renames()
    new_name = dict(the_plan['renames'])
    n, touched = 0, []

    def touch(folder):
        d = os.path.join(root, folder)
        if d not in touched:
            touched.append(d)

    def fix(p):                                 # 清单里的路径:所在文件夹刚改了名的跟着改
        parts = os.path.relpath(p, root).split(os.sep)
        return os.path.join(root, new_name.get(parts[0], parts[0]), *parts[1:])

    def put(src, dest_dir, name, rid, folder, category, was, cat0, basis, hand=False):
        os.makedirs(long_path(dest_dir), exist_ok=True)
        dst = unique_path(dest_dir, name) if os.path.exists(long_path(os.path.join(dest_dir, name))) else os.path.join(dest_dir, name)
        shutil.move(long_path(src), long_path(dst))
        keeper.move(src, dst, rid, was, cat0)
        if rid:
            lib._append(dict({'type': 'move', 'id': rid, 'path': os.path.relpath(dst, root), 'folder': folder, 'category': category},
                             **({'hand': True} if hand else {'claimed': basis, 'by': 'tidyup'})))
        return dst
    state = lib.current_files()
    for a, b in the_plan['renames']:
        touch(b)
    for it in the_plan['items']:
        if (only is None and not it['on']) or (only is not None and it['rel'] not in only):
            continue
        src, raw = fix(it['src']), fix(it['raw'])
        if not os.path.isfile(long_path(src)):
            continue
        was, st = os.path.relpath(src, root).split(os.sep)[0], state.get(it.get('rid')) or {}
        cat0 = st.get('category', '')
        try:
            if it['action'] == 'split':
                n += _split(root, it, src, raw, lib, keeper, put, touch, was, cat0, log)
                continue
            if it['action'] == 'name':
                d = os.path.dirname(src)
                dst = put(src, d, it['newname'], it.get('rid'), was, it['category'], was, cat0, it['basis'], it.get('hand'))
                if raw != src and os.path.isfile(long_path(raw)):      # 留底的原件跟着改名
                    put(raw, os.path.dirname(raw), marks.split(os.path.basename(dst))[0] + os.path.splitext(raw)[1], '', '', '', '', '', '')
                log(f'  {it["rel"]} → {os.path.basename(dst)}({it["basis"]})')
                if was not in SPECIAL_FOLDERS:
                    touch(was)
                n += 1
                continue
            folder = new_name.get(it['folder'], it['folder'])
            cat = it['category']
            dst = put(src, os.path.join(root, folder, cat), it.get('newname') or os.path.basename(src), it.get('rid'), folder, cat, was, cat0, it['basis'], it.get('hand'))
            if raw != src and os.path.isfile(long_path(raw)):          # 留底的原件跟着走
                if cat == FLOW_SUB:
                    od = os.path.join(root, folder, cat, ORIG_DIR)
                    put(raw, od, marks.split(os.path.basename(dst))[0] + os.path.splitext(raw)[1], '', '', '', '', '', '')
                else:                                                 # 不是流水:用回原件,整理过的那份收进备份
                    keeper.save(raw)
                    keeper.save(dst)
                    os.replace(long_path(raw), long_path(dst))
            log(f'  {it["rel"]} → {os.path.relpath(dst, root)}({it["basis"]})')
            touch(folder)
            if was not in SPECIAL_FOLDERS:
                touch(was)
            n += 1
        except OSError as e:
            log(f'  [提示] {it["rel"]} 没挪成(文件是否正打开着?):{e}')
    from .accounts import MADE, is_generated
    for d in list(touched):                      # 搬空了的人员文件夹去掉;改了名的,按旧名字生成的表去掉(接着会重做)
        made, other = [], False
        for r, _dirs, fs in os.walk(long_path(d)):
            made += [os.path.join(r, f) for f in fs if f.startswith(MADE)]
            other |= any(not is_generated(os.path.relpath(os.path.join(r, f), long_path(root))) for f in fs)
        if not other or os.path.basename(d) in new_name.values():
            for p in made:
                keeper.save(os.path.join(root, os.path.relpath(p, long_path(root))))
                os.remove(p)
        for r, _dirs, _files in sorted(os.walk(long_path(d)), key=lambda x: -len(x[0])):
            if not os.listdir(r):
                os.rmdir(r)
        if not os.path.isdir(long_path(d)):
            touched.remove(d)
    return n, touched


def _split(root, it, src, raw, lib, keeper, put, touch, was, cat0, log):
    """几个人的汇总表按人拆开,原表放「原始反馈」。"""
    from .doctype import detect_category
    from .pipeline import JobOptions, _target_name
    from .roster import Roster
    from .subject import split
    from .unitlabel import from_archive
    from . import batch
    nums = batch.numbers(lib)
    tmp = tempfile.mkdtemp(prefix='.分类tmp_', dir=long_path(root))
    try:
        parts, lost = split(raw, tmp)
        if len(parts) < 2:
            log(f'  [提示] {it["rel"]} 没拆出几个人,没动')
            return 0
        opts = JobOptions([], root, Roster([]), unit_mode='category', short_names=True)
        for folder, path in parts.items():
            folder = lib.resolve(folder)
            name = _target_name(it['orig'] or os.path.basename(path), it['unit'], folder, opts, from_archive(it['unit']))[0]
            name = os.path.splitext(name)[0] + '.xlsx'
            cat = detect_category(path, name, it['unit'])
            d = os.path.join(root, folder, cat)
            os.makedirs(long_path(d), exist_ok=True)
            dst = unique_path(d, name)
            shutil.move(long_path(path), long_path(dst))
            lib.batch = nums.get(it.get('rid')) or lib.batch
            lib.record(folder, it['unit'], os.path.basename(path), sha1_of(dst), cat, False, os.path.relpath(dst, root))
            rid = next((k for k, st in reversed(list(lib.current_files().items())) if _n(st['path']) == _n(os.path.relpath(dst, root))), '')
            keeper.new(dst, rid)
            touch(folder)
        lib.apply_renames()
        if raw != src:                           # 未分类里整理过的那份:存进备份,原件放「原始反馈」
            keeper.save(src)
            os.remove(long_path(src))
        put(raw, os.path.join(root, RAW), marks.split(os.path.basename(src))[0] + os.path.splitext(raw)[1],
            it.get('rid'), RAW, '', was, cat0, it['basis'])
        if was not in SPECIAL_FOLDERS:
            touch(was)
        log(f'  [拆分] {it["rel"]} 里有 {len(parts)} 个人,已按人拆开,原表在「{RAW}」' + (f';有 {lost} 行没写是谁,没有拆给任何人' if lost else ''))
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run(root, keys, the_plan=None, only=None, summary=True, log=print, progress=None, cancel=None, monitor=None,
        workers=None, make_opts=None, scan=None, tidy=True):
    """体检里勾选的,加上重新识别的清单(the_plan,只做 only 里勾的):存一份、处理、记一笔。返回和 checkup.run 一样的结果。

    会挪大批文件的几项(归档新材料、改按资料类型分、同步、踢重复)各有自己的备份或清单,先做,不在「退回」范围里。"""
    from . import checkup
    root, keys = os.path.normpath(root), set(keys)
    kw = dict(summary=summary, log=log, progress=progress, cancel=cancel, monitor=monitor, workers=workers, make_opts=make_opts)
    scan = scan or checkup.inspect(root)
    res = None
    first = keys & AHEAD
    if first and the_plan is None:
        res = checkup.run(scan, first, **kw)
        if res.get('cancelled') or res['failed']:
            return res
        scan = checkup.inspect(scan.get('input') or root)
    keys -= AHEAD | {'claim'}
    if not keys and the_plan is None:
        return res
    top = scan['root']
    keep.settle(top, log)
    keeper = Keeper(top)
    if scan['kind'] == 'folder':
        layout.mark(top)
    moved, touched = 0, []
    if 'putback' in keys:
        from . import putback
        moved, touched = putback.apply(top, keeper, log)
        keys -= {'putback'}
        if moved:
            scan = checkup.inspect(top)
            keys |= {'stale', 'extract', 'package'}
            scan['files']['extract'] = scan['files']['package'] = 1
            scan['files']['stale'] = sorted(set(scan['files']['stale']) | {d for d in touched if os.path.isdir(long_path(layout.flow_dir(d)))})
    if the_plan is not None:
        moved, touched = apply(top, the_plan, only, keeper, log)
        log(f'重新识别:处理 {moved} 份,补全文件夹名 {len(the_plan["renames"])} 个,涉及 {len(touched)} 个人员/企业;'
            f'留在「未分类」{len(the_plan["left"])} 份。')
        table = keep.find(top, '文件名对照表.xlsx')
        if moved and os.path.isfile(long_path(table)):        # 对照表里写现在的名字和位置
            from .report import write_name_map
            keeper.save(table)
            write_name_map(top, Library(top).file_records(), log)
        scan = checkup.inspect(scan.get('input') or top) if not scan.get('only_person') else checkup.inspect(top)
        if the_plan['old'] and summary:             # 流水合并的规则变了:每个人的账户汇总都重算一次
            touched = touched + [d for d in layout.people(top) if d not in touched and os.path.isdir(long_path(layout.flow_dir(d)))]
        if touched:
            keys |= {'stale', 'extract', 'package'} | ({'untidied', 'pivot'} if tidy else set())
            scan['files']['extract'] = scan['files']['package'] = 1
            scan['files']['stale'] = sorted(set(scan['files']['stale']) | {
                d for d in touched if os.path.isdir(long_path(d)) and os.path.isdir(long_path(layout.flow_dir(d)))})
    for p in checkup.will_write(scan, keys):
        keeper.save(p)
    before = keeper.snapshot()
    led = {rid: st['path'] for rid, st in Library(top).current_files().items() if not st['gone']}
    try:
        out = checkup.run(scan, keys, **kw)
    finally:
        keeper.finish(before, led)
        if keeper.empty():
            shutil.rmtree(long_path(keeper.dir), ignore_errors=True)
    if the_plan is not None and the_plan['old'] and not out.get('cancelled') and not out['failed']:
        set_rules(top)
    out.update(moved=moved, claimed_people=len(touched), left=the_plan['left'] if the_plan else [],
               backup=keeper.dir if os.path.isdir(long_path(keeper.dir)) else '')
    for k in ('loose', 'synced', 'dup_report'):
        if res and res.get(k) and not out.get(k):
            out[k] = res[k]
    return out
