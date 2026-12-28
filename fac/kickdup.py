# -*- coding: utf-8 -*-
"""重复的踢出去:归档时同一人名下内容相同的只留一份。

  - 和这个人已有的文件(归档库里以前的,或这次先放进去的)字节完全相同 → 不再存放;
  - 内容相同、只是格式或标记不同(另存过、涂了颜色、加了批注;见 samecontent)→ 放进同一位置的「重复副本」子文件夹;
  - 银行流水的副本 / 节选(按交易比对,见 dupfiles)→ 清洗时挪进「银行流水/重复副本」,只整理原件。
内容相同、但文件名或来源写着不同银行的,以及不同来源的「没数据」反馈,不算重复。
都不删除。每一份踢出去的都记进归档记录(type=dup),归档库根目录的《重复资料清单.xlsx》按记录重做。
"""
import os

from .accounts import COPY_DIR
from .util import long_path

REPORT = '重复资料清单.xlsx'
HOW_SAME = '和留下的那份完全相同'
HOW_FMT = '内容相同,格式 / 标记不同'


def _in_copy_dir(rel):
    return COPY_DIR in os.path.normpath(rel).split(os.sep)[:-1]


class Kicker:
    def __init__(self, lib, out_dir, log=print):
        self.lib = lib
        self.out_dir = out_dir
        self.log = log
        self.idx = {}
        self.n_skip = self.n_copy = 0

    def _index(self, folder):
        """这个人已有的文件:sha1 / 内容摘要 → [{'rel', 'src': (原文件名, 来源单位)}]。"""
        if folder in self.idx:
            return self.idx[folder]
        self.idx[folder] = d = {'sha': {}, 'ck': {}, 'todo': []}
        for st in self.lib.current_files().values():
            if st['gone'] or st['folder'] != folder:
                continue
            rel = st['path']
            if not os.path.isfile(long_path(os.path.join(self.out_dir, rel))):
                continue
            e = {'rel': rel, 'src': (st.get('name') or os.path.basename(rel), st.get('unit') or '')}
            if st.get('sha1'):
                d['sha'].setdefault(st['sha1'], []).append(e)
            if _in_copy_dir(rel):
                continue
            if st.get('ckey'):
                d['ck'].setdefault(st['ckey'], []).append(e)
            else:
                d['todo'].append(e)
        for lst in d['sha'].values():
            lst.sort(key=lambda e: _in_copy_dir(e['rel']))       # 「留下的那份」优先写不在重复副本里的
        return d

    def _ck_index(self, d):
        """以前归档、没记内容摘要的文件:要比内容时才现算(只算这个人的)。"""
        if d['todo']:
            from .samecontent import SUPPORTED, content_key
            for e in d['todo']:
                if os.path.splitext(e['rel'])[1].lower() in SUPPORTED:
                    k = content_key(os.path.join(self.out_dir, e['rel']))
                    if k and k.startswith('c:'):
                        d['ck'].setdefault(k, []).append(e)
            d['todo'] = []
        return d['ck']

    def check(self, folder, src, digest, fname='', unit=''):
        """返回 (判断, 留下的那份的相对路径, 内容摘要)。判断:'skip' 不存放 / 'copy' 进重复副本 / 'new'。

        内容相同、但写着不同银行的,或不同来源的「没数据」反馈,都算新文件(见 samecontent.same_source)。"""
        from .library import parse_folder
        from .samecontent import SUPPORTED, content_key, no_data, same_source
        d = self._index(folder)
        who = [w for w in (*parse_folder(folder), folder) if w]
        me = (fname or os.path.basename(src), unit or '')
        empty = []

        def twin(cands):
            if not cands:
                return None
            if not empty:
                empty.append(no_data(src, who))
            return next((e for e in cands if same_source(me, e['src'], empty[0], who)), None)
        hit = twin(d['sha'].get(digest)) if digest else None
        if hit:
            return 'skip', hit['rel'], ''
        ckey = ''
        if os.path.splitext(src)[1].lower() in SUPPORTED:
            ckey = content_key(src) or ''
        if ckey.startswith('c:'):
            hit = twin(self._ck_index(d).get(ckey))
            if hit:
                return 'copy', hit['rel'], ckey
        return 'new', '', ckey

    def added(self, folder, digest, ckey, rel, fname='', unit=''):
        d = self._index(folder)
        e = {'rel': rel, 'src': (fname or os.path.basename(rel), unit or '')}

        def put(m, k):
            lst = m.setdefault(k, [])
            if all(x['rel'] != rel for x in lst):
                lst.append(e)
        if digest:
            put(d['sha'], digest)
        if ckey and ckey.startswith('c:') and not _in_copy_dir(rel):
            put(d['ck'], ckey)

    def note(self, folder, fname, unit, how, kept, dest=''):
        if dest:
            self.n_copy += 1
        else:
            self.n_skip += 1
        record(self.lib, folder, fname, unit, how, kept, dest)


def record(lib, folder, fname, unit, how, kept, dest=''):
    lib._append({'type': 'dup', 'folder': folder, 'name': fname, 'unit': unit or '', 'how': how,
                 'kept': kept, 'dest': dest})


def write_report(lib, out_dir, log=print):
    """按归档记录重做《重复资料清单.xlsx》。没有记录时不生成。返回路径或 None。"""
    rows = [r for r in lib._read_ledger() if r.get('type') == 'dup']
    if not rows:
        return None
    from openpyxl import Workbook
    from .flowcore import quick_tools as QT
    wb = Workbook()
    ws = wb.active
    ws.title = '重复资料'
    ws.append(['时间', '人员 / 企业', '文件(原名)', '来源(单位 / 压缩包)', '判断', '留下的那份', '这份现在在哪'])
    for r in rows:
        dest = r.get('dest') or ''
        ws.append([r.get('time', ''), r.get('folder', ''), r.get('name', ''), r.get('unit', ''), r.get('how', ''),
                   r.get('kept', ''), dest or '没有存放(和留下的那份一字不差;散放材料的原件在「原文件备份」里)'])
    ws.append([])
    ws.append(['看内容:同一人名下和已有文件完全相同的不再存放;内容相同、只是另存过 / 涂了颜色 / 加了批注的,'
               f'放在同一位置的「{COPY_DIR}」子文件夹;同一份银行流水的副本 / 节选挪进「银行流水/{COPY_DIR}」,只整理原件。'
               '写着不同银行的、不同单位反馈的「没数据」,内容一样也不算重复。'
               '都没删除。判断不对的,从「重复副本」挪回去即可。'])
    QT._style(ws, wrap_cols={3, 6, 7}, max_width=60)
    path = os.path.join(out_dir, REPORT)
    tmp = path + '.tmp'
    try:
        wb.save(long_path(tmp))
        os.replace(long_path(tmp), long_path(path))
    except OSError as e:
        log(f'[提示] {REPORT} 没写成(可能正在 Excel 里打开):{e}')
        return None
    return path
