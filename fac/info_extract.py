# -*- coding: utf-8 -*-
"""人员信息表(旧名「涉案信息摘录」):从归档库各人的开户信息里摘出姓名、证件号、各银行预留的手机号、住址、工作单位、账号卡号,
写成《人员信息表》(放在归档库根目录):

- 按人汇总:每人一行,手机号 / 住址 / 工作单位去重,注明来自哪几家银行
- 逐条明细:每家银行登记的每条开户信息一行,附来源文件和行号,方便核对各家登记的是否一致
- 号码反查:同一个手机号 / 地址 / 工作单位出现在几个人名下的,列出来(发现关系人)

只读开户信息:账户汇总表「文件情况」里记作「交易流水」的文件不读(流水大、又没有这些字段)。
"""

import os
import re

from . import leftover
from .accounts import (FLOW_SUB, SUMMARY_PREFIX, MADE, UNCLS, _SKIP_DIRS, _is_tidied_path, _read, plan_folder)
from .company import valid_uscc
from .idcard import id15_to_18, valid_id15, valid_id18
from . import keep
from .marks import find
from .util import long_path

OUT_NAME = '人员信息表_软件生成.xlsx'
# 旧版本的文件名:重新生成时删掉,免得归档库里留两份
OLD_NAMES = ('涉案信息摘录.xlsx', '人员信息表.xlsx')
SHEET_EXTS = ('.xlsx', '.xls', '.xlsm', '.csv', '.txt', '.htm', '.html', '.et')
DOC_EXTS = ('.docx', '.pdf')        # 登记表常是 Word / PDF:读里面的表格
_PDF_PAGES = 5
_MAX = 30 * 1024 * 1024


def _phones(s):
    out = []
    for tok in re.split(r'[、,，;；/\s]+', str(s or '')):
        d = re.sub(r'[^\d-]', '', tok).strip('-')
        digits = d.replace('-', '')
        if len(digits) < 7 or set(digits) == {'0'}:
            continue
        if len(digits) == 13 and digits.startswith('86') and digits[2] == '1':
            digits = digits[2:]
        if len(digits) == 13 and digits.startswith('860'):       # +86 010… 之类
            digits = digits[2:]
            d = digits
        if len(digits) == 11 and digits[0] == '1':
            d = digits                                  # 手机号去掉分隔符,不同写法算同一个
        else:
            d = _landline(digits, d)
        if d not in out:
            out.append(d)
    return out


def _landline(digits, raw):
    """座机统一写成「区号-号码」:01012345678、010 12345678、010-1234-5678 算同一个。"""
    if digits.startswith('0') and 10 <= len(digits) <= 12:
        n = 3 if digits[1] in '12' else 4
        return f'{digits[:n]}-{digits[n:]}'
    return raw if digits.startswith('0') or len(digits) > 8 else digits


def _clean(s):
    s = re.sub(r'\s+', '', str(s or ''))
    return '' if s in ('-', '--', '无', '/', 'null', 'NULL', 'None', 'nan') else s


def _flow_names(flow_dir):
    """账户汇总表「文件情况」里记作「交易流水」的文件名(这些不用读)。"""
    try:
        names = [f for f in os.listdir(long_path(flow_dir)) if f.startswith(SUMMARY_PREFIX) and f.endswith('.xlsx')]
    except OSError:
        return set()
    if not names:
        return set()
    from openpyxl import load_workbook
    try:
        wb = load_workbook(long_path(os.path.join(flow_dir, names[0])), read_only=True)
        got = {str(r[0]) for r in wb['文件情况'].iter_rows(min_row=2, values_only=True)
               if r and r[0] and r[1] == '交易流水'}
        wb.close()
        return got
    except Exception:
        return set()


def _tables(folder):
    """一个人员文件夹(或未分类)里要看的表格:跳过生成文件、整理过的流水、汇总表里记作流水的。"""
    from .layout import walk
    out, flows = [], {}
    for r, dirs, files in walk(folder):
        flows[r] = flows.get(os.path.dirname(r), set()) | (_flow_names(r) if any(f.startswith(MADE) for f in files) else set())
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith(('.', keep.BACKUP_PREFIX)))
        for f in sorted(files):
            p = os.path.join(r, f)
            if f.startswith(('~$', '.', *MADE)) or not f.lower().endswith(SHEET_EXTS + DOC_EXTS) or f in flows[r]:
                continue
            try:
                if os.path.getsize(p) > _MAX:
                    continue
            except OSError:
                continue
            if _is_tidied_path(p):
                continue
            out.append(p)
    return out


# ---------- 通用表格:户籍、工商登记、通讯录、车辆、社保……凡是有姓名 / 证号 + 联系方式等列的 ----------

_ALIASES = {
    'name': ['姓名', '户名', '客户名称', '客户姓名', '名称', '单位名称', '企业名称', '公司名称', '账户名称', '账户名',
             '当事人', '人员姓名', '持卡人', '持卡人姓名', '机构名称', '主体名称', '纳税人名称', '开户名称', '市场主体名称'],
    'id': ['证件号码', '身份证号', '身份证号码', '公民身份号码', '证件号', '身份证', '统一社会信用代码', '社会信用代码',
           '信用代码', '注册号', '组织机构代码', '纳税人识别号', '证照号码', '证件编号'],
    'phone': ['手机号', '手机号码', '联系电话', '电话', '移动电话', '联系方式', '电话号码', '预留手机号', '预留手机号码',
              '联系手机', '手机', '固定电话', '办公电话', '联系人电话', '联系人手机', '负责人电话', '法定代表人电话'],
    'address': ['住址', '地址', '户籍地址', '现住址', '居住地址', '联系地址', '注册地址', '经营地址', '通讯地址',
                '家庭住址', '户籍地', '住所', '证件地址', '常住地址', '办公地址', '经营场所', '实际居住地', '户籍所在地'],
    'work': ['工作单位', '服务处所', '任职单位', '工作单位名称', '单位'],
    'job': ['职业', '职务', '职业类别'],
    'legal': ['法定代表人', '法人代表', '法人', '负责人', '法定代表人姓名', '经营者'],
    'contact': ['联系人', '联系人姓名', '财务负责人'],
    'email': ['邮箱', '电子邮箱', 'email', 'e-mail', '电子邮件'],
    'gender': ['性别'],
    'birth': ['出生日期', '出生年月'],
}
_HEAD = {re.sub(r'\s', '', a).lower(): k for k, lst in _ALIASES.items() for a in lst}
# 这些列说明是交易流水 / 明细类大表,不是人员信息
_FLOWISH = ('交易金额', '借方', '贷方', '发生额', '余额', '交易日期', '交易时间', '通话时长', '起始时间')
_MAX_ROWS = 300
_HEAD_ROWS = 30


def _norm_head(v):
    return re.sub(r'[\s:：*()()]', '', str(v or '')).lower()


def _doc_tables(b, fname):
    """Word / PDF 里的表格 → [(表名, [[单元格…]…])]。合并单元格在 Word 里会重复出现,相邻相同的只留一个。"""
    import io
    out = []
    if fname.lower().endswith('.docx'):
        import docx
        for k, t in enumerate(docx.Document(io.BytesIO(b)).tables, 1):
            rows = []
            for r in t.rows:
                cells, last = [], None
                for c in r.cells:
                    if c._tc is not last:
                        cells.append(c.text.strip())
                    last = c._tc
                rows.append(cells)
            out.append((f'表{k}', rows))
        return out
    import pdfplumber
    with pdfplumber.open(io.BytesIO(b)) as pdf:
        for n, page in enumerate(pdf.pages[:_PDF_PAGES], 1):
            text = page.extract_text() or ''
            if not re.search(r'姓\s*名|证\s*件|身份证|信用代码|名\s*称', text):
                continue
            for t in page.extract_tables() or []:
                out.append((f'第{n}页', [[re.sub(r'\s*\n\s*', '', c or '').strip() for c in r] for r in t]))
    return out


def _is_value(c):
    """单元格里是具体的值(证号、电话、日期、男女),不是表头文字。"""
    s = re.sub(r'[\s-]', '', str(c or ''))
    return s in ('男', '女') or len(re.findall(r'\d', s)) >= 6


def _form_rows(sname, rows):
    """一格写栏目、旁边一格写内容的登记表(「姓名 | 张三 | 性别 | 男」)→ 每人一条。"""
    out, rec, at = [], {}, 0

    def flush():
        if (rec.get('name') or rec.get('id')) and len(rec) >= 2:
            out.append((sname, at, dict(rec)))
        rec.clear()
    for i, row in enumerate(rows, 1):
        cells = [str(c).strip() for c in row if str(c or '').strip()]
        j = 0
        while j < len(cells):
            k = _HEAD.get(_norm_head(cells[j]))
            if k and j + 1 < len(cells) and _norm_head(cells[j + 1]) not in _HEAD:
                if k == 'name' and rec.get('name'):       # 又来一个姓名:下一个人
                    flush()
                if not rec:
                    at = i
                rec.setdefault(k, cells[j + 1])
                j += 2
            else:
                j += 1
    flush()
    return out


def _generic_rows(b, fname, notes=None):
    """[(sheet, row_no, {field: value})];找不到像人员 / 单位信息的表就返回 []。
    notes: 传列表进来,行数过多没读的表会记一句进去。"""
    from .flowcore import statement_parser as SP
    try:
        if fname.lower().endswith(DOC_EXTS):
            from . import parse_cache
            tables = parse_cache.cached('doc', b, lambda: _doc_tables(b, fname))
        else:
            sheets, _meta = SP.read_sheets(b, fname)
            tables = [(sname, df.fillna('').astype(str).values.tolist())
                      for sname, df in sheets if df is not None and not df.empty]
    except Exception:
        return []
    out = []
    for sname, rows in tables:
        hdr, cols = None, {}
        for i, row in enumerate(rows[:_HEAD_ROWS]):
            heads = [_norm_head(c) for c in row]
            if any(h and any(f in h for f in _FLOWISH) for h in heads):
                hdr = 'flow'
                break
            m = {}
            for j, h in enumerate(heads):
                k = _HEAD.get(h)
                if k and k not in m:
                    m[k] = j
            if ('name' in m or 'id' in m) and len(m) >= 2:
                nxt = next((r for r in rows[i + 1:] if any(str(c).strip() for c in r)), None)
                if any(_is_value(c) for c in row) or \
                        (nxt and any(j < len(nxt) and _norm_head(nxt[j]) in _HEAD for j in m.values())):
                    continue              # 「姓名 | 张三 | 性别 | 男」这种一行一对的,不是表头
                hdr, cols = i, m
                break
        if hdr == 'flow':
            continue
        if hdr is None:
            if len(rows) <= _MAX_ROWS:
                out.extend(_form_rows(sname, rows))
            continue
        body = [r for r in rows[hdr + 1:] if any(str(c).strip() for c in r)]
        if len(body) > _MAX_ROWS:
            # 几百行以上:多半是明细表,不当人员信息;但要说一声,不能悄悄少了
            if notes is not None:
                notes.append(f'{fname}「{sname}」有 {len(body)} 行,超过 {_MAX_ROWS} 行,没有摘录')
            continue
        for k, r in enumerate(rows[hdr + 1:], start=hdr + 2):
            if not any(str(c).strip() for c in r):
                continue
            rec = {f: str(r[j]).strip() if j < len(r) else '' for f, j in cols.items()}
            out.append((sname, k, rec))
    return out


def _kind_of(name, pid):
    if pid and re.match(r'\d{6,}', pid) and re.search(r'X{3,}|\*', pid):       # 打了码的身份证号
        pid = ''
        if not re.search(r'(公司|厂|店|中心|合作社|事务所|协会|集团|商行)', name or ''):
            return '个人'
    if pid and (valid_uscc(pid) or (len(pid) == 18 and not pid[:17].isdigit())):
        return '单位'
    if pid and valid_id18(pid):
        return '个人'
    if re.search(r'公司|合作社|事务所', name or '') or re.search(r'(厂|店|部|中心|合作社|事务所|医院|学校|协会|集团|商行|工作室)$', name or ''):
        return '单位'
    return '个人' if name else ''


def _new_rec(person, path, root, row, sheet=''):
    return {'person': person, 'name': '', 'id': '', 'bank': '', 'branch': '', 'account': '', 'card': '',
            'phones': [], 'address': '', 'work': '', 'job': '', 'legal': '', 'contact': '', 'email': '',
            'gender': '', 'birth': '', 'open_date': '', 'status': '', 'source': '',
            'file': os.path.relpath(path, root), 'row': row, 'sheet': sheet}


def _person_folders(root):
    from . import layout
    from .regroup import _person_dirs
    if layout.in_place(root):
        return [d for d in layout.people(root) if os.path.basename(d) != UNCLS]
    return _person_dirs(root)


def collect(root, log=print, progress=None, cancel=None, notes=None, materials=None):
    """返回逐条记录 list[dict]:person(文件夹名)、name、id、bank、account、card、phones、address、work、job、
    legal、contact、email、gender、birth、open_date、status、source(银行开户 / 文件名)、file、row。"""
    from .flowcore import statement_parser as SP
    kind, _items = plan_folder(root)
    unc = os.path.join(root, UNCLS)
    if kind == 'library' or keep.has_ledger(root):
        kind = 'library'
        folders = _person_folders(root)
        if os.path.isdir(long_path(unc)):
            folders.append(unc)
        loose = leftover.dirs(root)
        folders += loose
    else:
        folders, loose = [root], []
    whose = leftover.Whose(root) if loose else None
    from . import assets
    items = {it.path: it for it in materials} if materials is not None else \
        {it.path: it for it in assets.collect(root, cancel=cancel)}
    jobs = [(d, f) for d in folders for f in _tables(d)]
    recs = []
    n_bank = n_other = 0
    notes = [] if notes is None else notes
    for k, (d, path) in enumerate(jobs):
        if cancel is not None and cancel.is_set():
            break
        if progress:
            progress(f'人员信息:{os.path.basename(path)}', k, len(jobs))
        b = _read(path)
        if not b:
            continue
        person = whose(path) if d in loose else '' if d == unc or kind != 'library' else os.path.basename(d)
        from . import parse_cache
        rows = [] if path.lower().endswith(DOC_EXTS) else parse_cache.parse_opening(os.path.basename(path), b)
        # 没有账号 / 卡号 / 银行的不算银行开户信息(户籍表、通讯录也有姓名证号),交给通用摘录
        if not any(r.get('account_no') or r.get('card_no') or r.get('bank_name') for r in rows):
            rows = []
        got = []
        for r in rows:
            rec = _new_rec(person, path, root, r.get('_row') or '', r.get('_sheet') or '')
            rec.update({'name': _clean(r.get('open_name')), 'id': _clean(r.get('open_id')).upper(),
                        'bank': _clean(r.get('bank_name')), 'branch': _clean(r.get('branch')),
                        'account': _clean(r.get('account_no')), 'card': _clean(r.get('card_no')),
                        'phones': _phones(r.get('open_phone')), 'address': _clean_addr(r.get('open_address')),
                        'work': _clean(r.get('open_work_unit')), 'job': _clean(r.get('open_occupation')),
                        'open_date': _clean(r.get('open_date')), 'status': _clean(r.get('account_status')),
                        'source': '银行开户信息'})
            got.append(rec)
        if got:
            n_bank += 1
        it = items.pop(path, None)
        info = assets.info_groups(it) if it is not None else None
        if info is None and it is not None and it.records and all(r.type == 'query_list' for r in it.records):
            continue                                 # 查询情况汇总表只说查了什么,不是人员登记
        if info is not None:
            got += _material_recs(info, person, path, root, bool(got))
        elif not got:
            for sheet, row, r in _generic_rows(b, os.path.basename(path), notes):
                rec = _new_rec(person, path, root, row, sheet)
                rec.update({'name': _clean(r.get('name')), 'id': _clean(r.get('id')).upper(),
                            'phones': _phones(r.get('phone')), 'address': _clean_addr(r.get('address')),
                            'work': _clean(r.get('work')), 'job': _clean(r.get('job')),
                            'legal': _clean(r.get('legal')), 'contact': _clean(r.get('contact')),
                            'email': _clean(r.get('email')), 'gender': _clean(r.get('gender')),
                            'birth': _clean(r.get('birth')), 'source': _source_of(path)})
                got.append(rec)
            if got:
                n_other += 1
        for rec in got:
            if _NOT_NAME.search(rec['name']):
                continue
            if rec['name'] or rec['id'] or rec['phones'] or rec['address']:
                recs.append(rec)
    for path, it in items.items():               # 流水文件里另外的客户信息表
        info = assets.info_groups(it)
        if info:
            recs.extend(_material_recs(info, it.person, path, root, False))
    _merge_people(recs)
    _mark_thin(recs)
    if progress:
        progress('人员信息完成', len(jobs), len(jobs))
    log(f'人员信息表:看了 {len(jobs)} 份表格(银行开户信息 {n_bank} 份,其他登记表 {n_other} 份),'
        f'摘出 {count(recs)} 条。')
    for n in notes:
        log(f'  [提示] {n}')
    return recs


# 征信报告里「配偶信息正处在异议处理期。」「数据发生机构名称」这种提示语、栏目名,不是人名
_NOT_NAME = re.compile(r'[。;；!！]|(?:标注|名称|标识类型|证件号码|数据报送机构.{0,2})$')


def _material_recs(info, person, path, root, has_bank):
    """协查资料读出来的电话、住址、单位…… → 逐条记录。开户信息已经读过的文件,客户信息表不再列一遍。"""
    out = []
    for row, sheet, kind, name, pid, v in info:
        if has_bank and kind == '银行客户信息':
            continue
        if _NOT_NAME.search(_clean(name)):
            continue
        rec = _new_rec(person, path, root, row, sheet)
        rec.update({'name': _clean(name), 'id': _clean(pid).upper(), 'phones': _phones(v.get('phones')),
                    'address': _clean_addr(v.get('address')), 'work': _clean(v.get('work')), 'job': _clean(v.get('job')),
                    'legal': _clean(v.get('legal')), 'email': _clean(v.get('email')), 'gender': _clean(v.get('gender')),
                    'birth': _clean(v.get('birth')), 'source': kind})
        if any(rec[k] for k in _SUBSTANCE + ('gender', 'birth')):
            out.append(rec)
    return out


_SUBSTANCE = ('bank', 'branch', 'account', 'card', 'phones', 'address', 'work', 'job', 'legal', 'contact', 'email',
              'open_date', 'status')


def _mark_thin(recs):
    """除了姓名、证件号只摘到性别 / 出生日期的登记(出入境、车辆这类表里很多):不单独占一条(thin)。
    这个人没有别的登记时留一条;性别、出生日期、出现在谁的材料里照样并进「按人汇总」。"""
    solid = {_who(r) for r in recs if any(r[k] for k in _SUBSTANCE)}
    for r in recs:
        if any(r[k] for k in _SUBSTANCE):
            continue
        who = _who(r)
        r['thin'] = who in solid
        solid.add(who)


def count(recs):
    return sum(1 for r in recs if not r.get('thin'))


def _source_of(path):
    """来源:文件名里的【单位】,没有就用文件名。"""
    f = os.path.basename(path)
    m = re.match(r'【([^】]+)】', f)
    return m.group(1) if m else os.path.splitext(f)[0][:20]


def _clean_addr(v):
    a = re.sub(r'\s+', '', str(v or ''))
    return '' if a in ('-', '--', '无', '/', 'null', 'NULL', 'None', 'nan') else a


def people_of(recs):
    """归档库里有文件夹的人:[(人员文件夹, 姓名)]。"""
    from .library import parse_folder
    out = {r['person']: parse_folder(r['person'])[0] for r in recs if r.get('person') and r['person'] != UNCLS}
    return [(f, n) for f, n in out.items() if n]


def _who(rec):
    return rec.get('who') or _who_raw(rec)


def _id18(pid):
    """有效的身份证号(15 位升成 18 位)或信用代码;打了码的、别的证件返回 ''。"""
    pid = (pid or '').upper()
    if valid_id15(pid):
        return id15_to_18(pid)
    return pid if valid_id18(pid) or valid_uscc(pid) else ''


def _masked_fits(masked, full):
    """「张*」「1101**********2336」这种打了码的,和完整的对不对得上。"""
    if '*' not in masked or '*' in full:
        return False
    return bool(re.fullmatch('.*'.join(re.escape(x) for x in re.split(r'\*+', masked)), full))


def _merge_people(recs):
    """同一个人在各份文件里登记得不一样(有的没写证号、证号打了码、15 位老号,有的还在「未分类」):并成一个人,
    写进 rec['who']。证号相同的直接并;证号没写全的,要姓名对得上、而且手机号 / 账号 / 邮箱 / 地址也有相同的才并,
    只是同名的不并。"""
    from .address import group as addr_group
    from .library import parse_folder
    same = addr_group([r['address'] for r in recs if r['address']], strict=True)
    info = {}
    for r in recs:
        who = _who_raw(r)
        x = info.setdefault(who, {'ids': set(), 'odd': set(), 'names': set(), 'keys': set(), 'folder': False})
        name, pid = r['name'], r['id']
        if who == r['person']:
            x['folder'] = True
            fname, fid = parse_folder(who)
            name, pid = name or fname, pid or fid
        if pid:
            (x['ids'] if _id18(pid) else x['odd']).add(_id18(pid) or pid)
        if name:
            x['names'].add(re.sub(r'\s', '', name))
        x['keys'].update(('p', re.sub(r'\D', '', v)) for v in r['phones'])
        x['keys'].update(('a', a) for a in (r['account'], r['card']) if a)
        if r['email']:
            x['keys'].add(('e', r['email'].lower()))
        if r['address'] and re.search(r'\d', r['address']):
            x['keys'].add(('d', same[r['address']]))
    parent = {w: w for w in info}

    def find(w):
        while parent[w] != w:
            w = parent[w]
        return w

    def join(a, b):
        a, b = find(a), find(b)
        if a != b:
            # 有自己文件夹的优先当代表,其次是有完整证号的
            a, b = sorted((a, b), key=lambda w: (not info[w]['folder'], not info[w]['ids'], '(未分类)' in w, w))
            parent[b] = a
            for k in ('ids', 'odd', 'names', 'keys'):
                info[a][k] |= info[b][k]

    by_id = {}
    for w, x in list(info.items()):
        for i in sorted(x['ids']):
            if i in by_id:
                join(by_id[i], w)
            by_id.setdefault(i, w)

    def names_fit(a, b):
        return bool(a & b) or any(_masked_fits(m, n) or _masked_fits(n, m) for m in a for n in b)
    by_key = {}
    for w, x in info.items():
        for k in x['keys']:
            by_key.setdefault(k, []).append(w)
    for ws in by_key.values():
        ws = sorted({find(w) for w in ws}, key=lambda w: (not info[w]['ids'], w))
        for w in ws:
            if info[find(w)]['ids']:
                continue                       # 有完整证号的不靠姓名并
            hits = {find(o) for o in ws if find(o) != find(w) and names_fit(info[find(o)]['names'], info[find(w)]['names'])
                    and all(_masked_fits(m, i) for m in info[find(w)]['odd'] if '*' in m for i in info[find(o)]['ids'])}
            sure = {h for h in hits if info[h]['ids']}
            if len(sure) == 1:                 # 对得上几个有证号的人时分不清,不并
                join(sure.pop(), w)
            elif not sure:
                for h in sorted(hits):
                    join(h, w)
    for r in recs:
        r['who'] = find(_who_raw(r))


def _who_raw(rec):
    """按人归并的键:记录就是这个文件夹的人 → 文件夹名;是表里出现的别的人(家属、法定代表人……)→ 单独一行。"""
    from .library import parse_folder
    name, pid = rec['name'], rec['id']
    if rec['person']:
        fname, fid = parse_folder(rec['person'])
        if pid and fid:
            if pid == fid.upper():
                return rec['person']
        elif pid and not fid:
            if not name or name == fname:
                return rec['person']
        elif not pid:
            if not name or not fname or name == fname or (fname and name in fname):
                return rec['person']
        # 别的人:按证号(没证号按姓名)单独成行
        return f'{name}_{pid}' if pid and name else (pid or name)
    return f'(未分类){name}_{pid}' if pid else f'(未分类){name}'


def _bank_short(b):
    b = re.sub(r'(股份有限公司|有限责任公司|有限公司)', '', b or '')
    m = re.match(r'(中国[^\s]{2,6}?银行|[^\s]{2,10}?银行|[^\s]{2,10}?信用社|[^\s]{2,10}?合作社)', b)
    return m.group(1) if m else (b[:10] or '?')


def _src(r):
    return _bank_short(r['bank']) if r['bank'] else (r.get('source') or '?')


def summarize(recs):
    """→ (people rows, reverse rows)。"""
    from .library import parse_folder
    people = {}
    for r in recs:
        who = _who(r)
        p = people.setdefault(who, {'names': [], 'ids': [], 'banks': [], 'accts': [], 'phones': {}, 'address': {},
                                    'work': {}, 'job': {}, 'legal': {}, 'contact': {}, 'email': {}, 'gender': [],
                                    'birth': [], 'n': 0, 'in': [], 'own': False})
        p['n'] += not r.get('thin')
        if r['person'] and who == r['person']:
            p['own'] = True
        elif r['person'] and r['person'] not in p['in']:
            p['in'].append(r['person'])
        src = _src(r)
        for key, val in (('names', r['name']), ('ids', r['id']), ('gender', r['gender']), ('birth', r['birth'])):
            if val and val not in p[key]:
                p[key].append(val)
        if r['bank']:
            b = _bank_short(r['bank'])
            if b not in p['banks']:
                p['banks'].append(b)
        for a in (r['account'], r['card']):
            if a and a not in p['accts']:
                p['accts'].append(a)
        for key in ('phones', 'address', 'work', 'job', 'legal', 'contact', 'email'):
            vals = r[key] if key == 'phones' else ([r[key]] if r[key] else [])
            for v in vals:
                lst = p[key].setdefault(v, [])
                if src not in lst:
                    lst.append(src)

    from .address import group as addr_group
    for p in people.values():                 # 同一个人的地址:写法不同的并成写得最全的那个
        same, merged = addr_group(p['address']), {}
        for v, src in p['address'].items():
            lst = merged.setdefault(same[v], [])
            lst.extend(s for s in src if s not in lst)
        p['address'] = merged

    def fmt(d):
        # 登记来源多的排前面
        return '\n'.join(f'{v}({"、".join(b)})' for v, b in sorted(d.items(), key=lambda kv: -len(kv[1])))
    rows = []
    for who, p in sorted(people.items(), key=lambda kv: (kv[0].startswith('(未分类)'), not kv[1]['own'], kv[0])):
        name = p['names'][0] if p['names'] else ''
        pid = p['ids'][0] if p['ids'] else ''
        kind = _kind_of(name, pid)
        if not p['own'] and not who.startswith('(未分类)'):
            kind = f'关联{kind or "人"}'
        rows.append([who, kind, '、'.join(p['names']), '、'.join(p['ids']), fmt(p['work']), fmt(p['job']),
                     fmt(p['phones']), fmt(p['address']), fmt(p['legal']), fmt(p['contact']), fmt(p['email']),
                     '、'.join(p['gender']), '、'.join(p['birth']), len(p['banks']), '、'.join(p['banks']),
                     len(p['accts']), p['n'], '、'.join(p['in'])])
    vague = re.compile(r'[xX*]{2,}|^(?:联系|通讯|家庭|居住)?地址$|不详|未知|其他|待业|自由职业|个体$')
    rev = []
    for key, label in (('phones', '手机号 / 电话'), ('address', '地址'), ('email', '邮箱'), ('work', '工作单位')):
        idx = {}
        same = addr_group([v for p in people.values() for v in p[key]], strict=True) if key == 'address' else {}
        for who, p in people.items():
            if who == '(未分类)':              # 没写姓名、证号,不知道是谁的,不能算一个人
                continue
            for v, banks in p[key].items():
                if key in ('address', 'work') and (vague.search(v) or (key == 'address' and len(v) < 6)):      # 打了码的、没写清的,相同也说明不了什么
                    continue
                v = same.get(v, v)
                k = re.sub(r'[\s-]', '', v)
                got = idx.setdefault(k, {'v': v, 'who': {}})['who'].setdefault(who, [])
                got.extend(b for b in banks if b not in got)
        for k, x in sorted(idx.items()):
            if len(x['who']) >= 2:
                rev.append([label, x['v'], len(x['who']), '\n'.join(x['who']),
                            '\n'.join(f'{parse_folder(w)[0] or w}:{"、".join(b)}' for w, b in x['who'].items())])
    rev.sort(key=lambda r: (r[0], -r[2]))
    return rows, rev


HEAD_SUM = ['人员 / 企业', '类型', '姓名 / 名称', '证件号 / 信用代码', '工作单位(来源)', '职业(来源)',
            '手机号 / 电话(来源)', '地址(来源)', '法定代表人 / 负责人', '联系人', '邮箱', '性别', '出生日期',
            '银行数', '银行', '账号卡号数', '信息条数', '出现在谁的材料里']


HEAD_DETAIL = ['人员 / 企业', '姓名 / 名称', '证件号 / 信用代码', '工作单位', '职业', '来源', '银行', '开户网点',
               '账号', '卡号', '手机号 / 电话', '地址', '法定代表人 / 负责人', '联系人', '邮箱', '性别', '出生日期',
               '开户日期', '账户状态', '所在文件夹', '来源文件', '工作表', '行号']


def detail_rows(recs):
    """「逐条明细」页的行(和 HEAD_DETAIL 对应);案件数据包的 登记明细.csv 也用它。"""
    return [[_who(r), r['name'], r['id'], r['work'], r['job'], r.get('source', ''), r['bank'], r['branch'],
             r['account'], r['card'], '、'.join(r['phones']), r['address'], r['legal'], r['contact'], r['email'],
             r['gender'], r['birth'], r['open_date'], r['status'], r['person'] or UNCLS, r['file'],
             r.get('sheet', ''), r['row']]
            for r in sorted((r for r in recs if not r.get('thin')),
                            key=lambda r: (_who(r).startswith('(未分类)'), _who(r), r['bank'], r['open_date']))]


def _grid(ws):
    """整张表(表头和数据,空格子也算)加细表格线。"""
    from openpyxl.styles import Border, Side
    line = Side(style='thin', color='A6A6A6')
    box = Border(top=line, bottom=line, left=line, right=line)
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=ws.max_column):
        for c in row:
            c.border = box


_NOT_IN_XLSX = ('性别', '出生日期')      # 人员信息表里不列(案件数据包照样有,Case Intel 要用)
NOTE = '备注'


def _trim(head, rows):
    keep = [j for j, h in enumerate(head) if h not in _NOT_IN_XLSX]
    return [head[j] for j in keep], [[r[j] for j in keep] for r in rows]


def _old_notes(path):
    """旧表「按人汇总」里填过的备注:{人员 / 企业: 备注}。没有旧表、旧版没有这一列的返回 {}。"""
    from openpyxl import load_workbook
    if not os.path.isfile(long_path(path)):
        return {}
    try:
        wb = load_workbook(long_path(path), read_only=True, data_only=True)
    except Exception:
        return {}
    out = {}
    try:
        rows = wb['按人汇总'].iter_rows(values_only=True)
        head = list(next(rows))
        j = head.index(NOTE)
        for r in rows:
            if j < len(r) and r[0] and r[j] not in (None, ''):
                out[str(r[0])] = str(r[j])
            elif r[0] and str(r[0]).startswith(_LOST):       # 上次就已经不在表里的人,接着留
                who, _, note = str(r[0])[len(_LOST):].partition(':')
                out[who] = note
    except (KeyError, ValueError, StopIteration):
        pass
    finally:
        wb.close()
    return out


_LOST = '以前填的备注(这个人现在不在表里)— '


def _match_notes(notes, whos):
    """旧备注对到现在的行:先按名称,文件夹改了名的按证号。返回 ({名称: 备注}, 对不上的)。"""
    from .library import parse_folder
    by_code = {}
    for w in whos:
        code = parse_folder(w)[1]
        if code:
            by_code.setdefault(_id18(code) or code, w)
    got, lost = {}, {}
    names = set(whos)
    for who, note in notes.items():
        code = parse_folder(who)[1]
        w = who if who in names else by_code.get(_id18(code) or code) if code else None
        if w is None:
            lost[who] = note
        else:
            got[w] = note if w not in got else {**note, **got[w]} if isinstance(note, dict) else f'{got[w]}\n{note}'
    return got, lost


def write(root, recs, out_path=None, notes=(), facts=None, briefs=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from .flowcore import quick_tools as QT
    out_path = out_path or os.path.join(root, OUT_NAME)
    rows, rev = summarize(recs)
    have = {r[0] for r in rows}                  # 只有纳税、财产这类资料、没有登记信息的人也列一行
    from .library import parse_folder
    for w in sorted(briefs or {}):
        if w not in have and os.path.isdir(long_path(os.path.join(root, w))):
            name, code = parse_folder(w)
            rows.append([w, '人员 / 企业', name, code] + [''] * (len(HEAD_SUM) - 4))
    # 旧版没标「软件生成」的那份:备注一起带过来
    was = os.path.join(os.path.dirname(out_path), '人员信息表.xlsx')
    remarks, lost = _match_notes({**(_old_notes(was) if os.path.basename(out_path) == OUT_NAME else {}), **_old_notes(out_path)}, [r[0] for r in rows])
    head, rows = _trim(HEAD_SUM, rows)
    from .profile import COLUMNS                      # 关联人、财产、出行……的概况,有内容的才加这一列
    more = _match_notes(briefs or {}, [r[0] for r in rows])[0] if briefs else {}
    cols = [c for c in COLUMNS if any(c in v for v in more.values())]
    head += cols + [NOTE]
    rows = [r + [more.get(r[0], {}).get(c, '') for c in cols] + [remarks.get(r[0], '')] for r in rows]
    wb = Workbook()
    ws = wb.active
    ws.title = '按人汇总'
    ws.append(head)
    rel_fill = PatternFill('solid', fgColor='F3F4F6')
    for r in rows:
        ws.append(r)
        if str(r[1]).startswith('关联'):
            for c in ws[ws.max_row]:
                c.fill = rel_fill
    wrap = {j for j, h in enumerate(head, 1) if '来源' in h or h in ('法定代表人 / 负责人', '联系人', '邮箱', '银行',
                                                                '出现在谁的材料里', NOTE, *cols)}
    QT._style(ws, text_cols={4}, wrap_cols=wrap, max_width=60)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical='top', wrap_text=c.column in wrap)
    ws.column_dimensions[ws.cell(1, len(head)).column_letter].width = 30
    for c in cols:
        ws.column_dimensions[ws.cell(1, head.index(c) + 1).column_letter].width = 36
    ws.freeze_panes = 'C2'
    _grid(ws)
    ws.append([])
    ws.append(['说明:本人 / 本企业在前;灰底的「关联人 / 关联单位」是在他们材料里出现的别的人(家属、法定代表人、联系人等),'
               '「出现在谁的材料里」写明出处。括号里是信息来源(登记的银行或反馈单位)。'
               '最后一列「备注」给你自己填,重新生成这张表时会带过来;请只在「备注」列填写,别的列会重新生成。'])
    ws.cell(ws.max_row, 1).font = Font(color='666666')
    for who, note in lost.items():
        ws.append([f'{_LOST}{who}:{note}'])
    for n in notes:
        ws.append([f'没有摘录的大表:{n}。需要的话请直接打开原文件看'])
        ws.cell(ws.max_row, 1).font = Font(color='B45309')

    wd = wb.create_sheet('逐条明细')
    head, details = _trim(HEAD_DETAIL, detail_rows(recs))
    wd.append(head)
    for r in details:
        wd.append(r)
    QT._style(wd, text_cols={3, 9, 10, 11}, wrap_cols={4, 12}, max_width=50)
    wd.freeze_panes = 'C2'
    _grid(wd)
    if rows:
        wd.auto_filter.ref = wd.dimensions

    wr = wb.create_sheet('号码反查')
    wr.append(['类型', '号码 / 地址 / 单位', '出现在几个人名下', '人员 / 企业(一行一个)', '各自登记在哪(银行 / 文件)'])
    for r in rev:
        wr.append(r)
    if not rev:
        wr.append(['', '没有发现同一个手机号、地址、邮箱或工作单位登记在不同人名下', '', '', ''])
    QT._style(wr, text_cols={2}, wrap_cols={2, 4, 5}, max_width=60)
    for row in wr.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical='top', wrap_text=c.column in (2, 4, 5))
    _grid(wr)
    wr.append([])
    wr.append(['说明:工作单位相同是常见的(同事),手机号、住址相同更值得注意;以登记时为准,可能已经过时。'
               '同一个人登记在几份文件里只算一个人;省市没写全、「一号楼」和「1号楼」这类写法不同的地址算同一个。'])
    wr.cell(wr.max_row, 1).font = Font(color='666666')
    if facts:
        from . import assets
        for title, head, data, wrap in (('关联人', assets.HEAD_REL, assets.relation_rows(facts) or ([[''] * len(assets.HEAD_REL)] if facts.get('pool_note') else []), ('说明',)),
                                        ('行程', assets.HEAD_TRIP, assets.trip_rows(facts), ('说明',)),
                                        ('交通违章', assets.HEAD_FINE, assets.fine_rows(facts), ('违章行为',)),
                                        ('寄递外卖', assets.HEAD_SEND, assets.send_rows(facts), ('寄出地址', '收件地址', '物品 / 菜品', '说明'))):
            if not data:
                continue
            w = wb.create_sheet(title)
            w.append(head)
            for r in data:
                w.append(r)
            QT._style(w, text_cols={j for j, h in enumerate(head, 1) if '证件号' in h or '电话' in h or h == '单号'},
                      wrap_cols={head.index(h) + 1 for h in wrap}, max_width=50)
            for row in w.iter_rows(min_row=2):
                for c in row:
                    c.alignment = Alignment(vertical='top', wrap_text=head[c.column - 1] in wrap)
            w.freeze_panes = 'B2'
            w.auto_filter.ref = w.dimensions
            _grid(w)
            tips = assets.pool_text(facts) if title == '关联人' else []
            for t in (tips and ['', *tips, '「疑似」是按证件号年龄差、同户、同住址等推算的,没有核实过。']):
                w.append([t])
                w.cell(w.max_row, 1).font = Font(color='666666')
    tmp = out_path + '.tmp'
    wb.save(long_path(tmp))
    try:
        os.replace(long_path(tmp), long_path(out_path))
    except PermissionError:
        os.remove(long_path(tmp))
        raise PermissionError(f'{os.path.basename(out_path)} 可能正在 Excel 里打开,这次没有更新;关掉后重做一次即可,'
                              '填过的备注都还在') from None
    if os.path.dirname(os.path.abspath(out_path)) == os.path.abspath(root):
        for old in OLD_NAMES:
            try:
                os.remove(long_path(os.path.join(root, old)))
            except OSError:
                pass
    return out_path, len(rows), len(rev)


def newest(root):
    """归档库里的表格、文档最近一次改动的时间(不算本工具生成的)。"""
    from .layout import walk
    t = 0
    unc = os.path.join(root, UNCLS)
    for d in _person_folders(root) + ([unc] if os.path.isdir(long_path(unc)) else []):
        for r, dirs, files in walk(d):
            dirs[:] = [x for x in dirs if x not in _SKIP_DIRS and not x.startswith('.')]
            for f in files:
                if f.lower().endswith(SHEET_EXTS + DOC_EXTS) and not f.startswith(('~$', *MADE)):
                    try:
                        t = max(t, os.path.getmtime(os.path.join(r, f)))
                    except OSError:
                        pass
    return t


def is_stale(root):
    """人员信息表没有,或者比归档库里的表格旧(有新放进来 / 改动过的文件)。返回 (要不要重做, 原因)。"""
    from .export_pkg import made_at, no_books
    try:
        t = os.path.getmtime(long_path(find(root, OUT_NAME)))
    except OSError:
        t = made_at(root)                       # 上次做过、但没读到人员信息的,不反复提醒
        if not t or no_books(root):
            return True, '还没有人员信息表'
    if newest(root) > t + 1:
        return True, '归档库里有比人员信息表新的表格(新放进来或改动过)'
    return False, ''


def _flow_people(root, folder, cancel=None):
    """这个人流水里的对手(去重):[{name, id_no, phone, src}],给云搜名单对照用。"""
    from .flow_view import load_person
    from .layout import dir_of
    try:
        recs = load_person(dir_of(root, folder), cancel=cancel)['records']
    except Exception:  # noqa: BLE001 —— 流水读不了,就只和别的资料对照
        return []
    got = {(x['counterpart'], str((x.get('_src') or {}).get('counterpart_id_card') or ''),
            str((x.get('_src') or {}).get('counterpart_phone') or '')) for x in recs}
    return [{'name': n, 'id_no': i, 'phone': p, 'src': '流水对手'} for n, i, p in sorted(got) if n or i or p]


def run(root, log=print, progress=None, cancel=None):
    """摘录并写表。返回 {'out', 'people', 'records', 'reverse', 'kind': 'extract'}。"""
    notes = []
    from . import assets
    items = assets.collect(root, log, progress, cancel)
    recs = collect(root, log, progress, cancel, notes, materials=items)
    if cancel is not None and cancel.is_set():
        return {'kind': 'extract', 'out': '', 'people': 0, 'records': 0, 'reverse': 0, 'cancelled': True}
    facts = assets.facts_of(items, lambda f: _flow_people(root, f, cancel))
    for t in assets.pool_text(facts):
        log(f'  {t}')
    aout, na = '', 0
    try:
        aout, na = assets.write(root, facts)
        if aout:
            log(f'已生成资产信息表:{aout}({na} 项财产)')
    except PermissionError as e:
        log(f'  [提示] {e}')
    from . import query_check
    checked = None
    try:
        checked = query_check.update(root, items, facts, log, cancel)
    except Exception as e:  # noqa: BLE001 —— 核对页没写成,不影响别的表
        log(f'  [提示] 查询情况没有核对成:{e}')
    unknown = [f'{os.path.basename(it.rel)}「{s}」' for it in items for s in it.unknown]
    if unknown:
        log(f'  [提示] 有 {len(unknown)} 张表没认出是什么资料,没有摘录:{"、".join(unknown[:10])}' + ('……' if len(unknown) > 10 else ''))
    if not recs:
        log('没有读到人员信息(姓名、证件号、手机号、地址……),没有生成人员信息表。')
        return {'kind': 'extract', 'out': '', 'people': 0, 'records': 0, 'reverse': 0, 'assets_out': aout, 'assets': na,
                'queries': checked}
    from .profile import briefs
    out, n, nrev = write(root, recs, notes=notes, facts=facts, briefs=briefs(items, facts))
    log(f'已生成人员信息表:{out}({n} 个人员 / 单位,{count(recs)} 条信息,号码反查 {nrev} 条)')
    return {'kind': 'extract', 'out': out, 'people': n, 'records': count(recs), 'reverse': nrev,
            'assets_out': aout, 'assets': na, 'queries': checked, 'relations': len(facts['relations']), 'trips': len(facts['trips'])}


# ---------- 粗筛「生日转账」用:本人和家属 ----------

_FAMILY_TABLE = re.compile(r'户籍|户口|常住人口|家庭|婚姻|亲属|家属|同户')


def household(person_dir, holder_name=''):
    """这个人员文件夹里登记的本人证号和家属。

    返回 {'self_ids': [证号…], 'family': [(姓名, 证号)…], 'family_known': bool}。
    家属只认文件名像户籍 / 家庭 / 婚姻 / 亲属登记表里列出的其他人(同户成员、配偶……);
    没有这类表时 family_known=False,粗筛就不排除家属,只在说明里标「关系未核」。
    银行开户信息里户名就是本人的证号也算本人证号。
    """
    from .library import parse_folder
    from . import parse_cache
    name0, code0 = parse_folder(os.path.basename(os.path.normpath(person_dir)))
    holder = _clean(holder_name or name0)
    self_ids = [code0.upper()] if code0 else []
    family, known = [], False
    try:
        tables = _tables(person_dir)
    except Exception:
        tables = []
    for path in tables:
        b = _read(path)
        if not b:
            continue
        fname = os.path.basename(path)
        rows = [] if fname.lower().endswith(DOC_EXTS) else parse_cache.parse_opening(fname, b)
        if any(r.get('account_no') or r.get('card_no') or r.get('bank_name') for r in rows):
            for r in rows:
                pid = _clean(r.get('open_id')).upper()
                if pid and _clean(r.get('open_name')) == holder and pid not in self_ids:
                    self_ids.append(pid)
            continue
        if not _FAMILY_TABLE.search(fname):
            continue
        got = _generic_rows(b, fname)
        if got:
            known = True
        for _s, _row, r in got:
            nm, pid = _clean(r.get('name')), _clean(r.get('id')).upper()
            if not nm and not pid:
                continue
            if pid and pid in self_ids:
                continue
            if nm == holder and (not pid or not code0):
                if pid and pid not in self_ids:          # 文件夹名里没证号:户籍表里本人那行的证号
                    self_ids.append(pid)
                continue
            if (nm, pid) not in family:
                family.append((nm, pid))
    return {'self_ids': self_ids, 'family': family, 'family_known': known}
