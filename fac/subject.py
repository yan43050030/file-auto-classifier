# -*- coding: utf-8 -*-
"""一份协查反馈说的是谁:从规范的文件名、表格里的「姓名 / 证件号码」列认,不靠在正文里碰号码。

1. 协查平台导出的文件名:「张三_1101…_某查【2021】第000001号_保险信息.xlsx」
   前面是查询对象(姓名 + 证号 / 组织机构代码 / 手机号,或单独一个手机号、卡号),后面是资料类型;
   「商户代码_8214…」「保险保单号_…」查的是东西不是人,不能把号码当成人。
2. 表格里写明的查询对象列(查询对象名称、客户名称、姓名、证照号码……)。
   一张银行表里有好几个人的(汇总导出),按人拆开。
3. 有表头、但没写是谁的银行 / 话单 / 商户表:返回 UNKNOWN,留在「未分类」等账号、手机号来认,
   不拿正文里对方的证号、15 位的商户号 / IMSI、反馈单位的名称来猜。
"""

import os
import re

from .company import valid_uscc
from .idcard import _plausible17, valid_id15, valid_id18
from .naming import _DOCNO
from .util import long_path, safe_folder_name

UNKNOWN = 'unknown'
_OBJECT = re.compile(r'(?:编码|代码|单号|订单号|签购单|账卡号|账号|卡号|保单号|流水号|手机号|号码)$')
_SHEETS = ('.xlsx', '.xlsm', '.xls', '.csv')
_MAX = 60 * 1024 * 1024


def phone_key(v):
    """手机 / 座机统一写法(去掉 +86、86、区号横线);不像电话的返回 ''。"""
    d = re.sub(r'\D', '', str(v or ''))
    if len(d) == 13 and d.startswith('861'):
        d = d[2:]
    return d if re.fullmatch(r'1[3-9]\d{9}|0\d{9,11}', d) else ''


def is_code(v):
    v = str(v or '').strip().upper()
    return valid_id18(v) or valid_id15(v) or valid_uscc(v)


def id_like(v):
    """18 位、地区码和出生日期都对,只是校验位对不上的号码。只在写明是证号的位置(文件名里紧挨姓名、证件号码列)才当证号。"""
    v = str(v or '').strip().upper()
    return bool(re.fullmatch(r'\d{17}[\dX]', v)) and _plausible17(v)


# 公安情报导出、支付和寄递平台给的文件,名字里只写姓名(有的带证号)和资料类型
_CLOUD = re.compile(r'^\s*云搜[\-_—\s]*(?:综合分析)?[\-_—\s]+([一-龥·]{2,12})[\-_—\s]+(\d{17}[\dXx])?')
_KIND_WORD = re.compile(
    r'微信支付|微信|财付通|支付宝|美团外卖|美团|饿了么|外卖|寄递|快递|物流|顺丰|京东|滴滴|网约车|公安情报|情报|电子档案|档案|'
    r'交易流水|流水|交易明细|账单|明细|订单|记录|信息|数据|资料|查询结果|查询|反馈|结果|表')


def is_dossier(path):
    """公安情报平台导出的「姓名_证号.xls」:一个工作簿里有「人员电子档案」「档案_铁路售票信息」……,文件名看不出是什么。"""
    stem, ext = os.path.splitext(os.path.basename(path))
    if ext.lower() not in ('.xls', '.xlsx') or not re.fullmatch(r'[一-龥·]{2,12}[_\-\s]*\d{17}[\dXx](?:\s*\(\d+\))?', stem):
        return False
    try:
        if ext.lower() == '.xls':
            import xlrd
            names = xlrd.open_workbook(long_path(path), on_demand=True).sheet_names()
        else:
            import openpyxl
            wb = openpyxl.load_workbook(long_path(path), read_only=True)
            names = wb.sheetnames
            wb.close()
    except Exception:
        return False
    return any(n == '人员电子档案' or n.startswith('档案_') for n in names)


def from_loose_name(fname):
    """「姓名_证号」「某银行_证号_姓名_…」「云搜-综合分析-姓名-证号」「微信-姓名」「姓名寄递信息」→ 同 from_name;看不出返回 None。

    证号校验位对的由后面各步认,这里管校验位对不上的、只写姓名的。"""
    from .flowcore.names import is_person_name
    stem = os.path.splitext(os.path.basename(fname))[0]
    out = {'name': '', 'code': '', 'phone': '', 'number': '', 'object': '', 'kind': ''}
    m = _CLOUD.match(stem)
    if m:
        code = (m.group(2) or '').upper()
        return dict(out, name=m.group(1), code=code if is_code(code) or id_like(code) else '', kind='关系人评分')
    toks = [t for t in re.split(r'[_\-—\s]+', stem) if t]
    at = [i for i, t in enumerate(toks) if id_like(t) and not is_code(t)]
    if len(at) == 1 and not any(is_code(t) for t in toks):
        for j in (at[0] - 1, at[0] + 1):
            if 0 <= j < len(toks) and is_person_name(toks[j]):
                return dict(out, name=toks[j], code=toks[at[0]].upper())
    if re.search(r'微信|支付宝|财付通|美团|饿了么|外卖|寄递|快递|物流|电子档案|情报', stem):
        rest = _KIND_WORD.sub(' ', stem)
        rest = re.sub(r'[^一-龥·]+', ' ', rest).split()
        if len(rest) == 1 and is_person_name(rest[0]) and rest[0] in stem:
            return dict(out, name=rest[0], loose=True)
    return None


def from_name(fname):
    """规范的协查文件名 → {'name','code','phone','number','object','kind'};不是这种文件名返回 None。"""
    stem = os.path.splitext(os.path.basename(fname))[0]
    m = None
    for m in _DOCNO.finditer(stem):
        break
    if not m or m.start() == 0 or stem[m.start() - 1] != '_':
        return None
    head = [t.strip() for t in stem[:m.start()].split('_') if t.strip()]
    kind = stem[m.end():].strip('_ ')
    if not head or not kind:
        return None
    out = {'name': '', 'code': '', 'phone': '', 'number': '', 'object': '', 'kind': kind}
    if len(head) == 1:
        v = head[0]
        if is_code(v) or id_like(v):
            out['code'] = v.upper()
        elif phone_key(v):
            out['phone'] = phone_key(v)
        elif re.fullmatch(r'[\dA-Za-z\-]+', v):
            out['number'] = v
        else:
            out['name'] = v
        return out
    if _OBJECT.search(head[0]):
        out['object'], out['number'] = head[0], '_'.join(head[1:])
        return out
    name, code = '_'.join(head[:-1]), head[-1].upper()
    if not re.search(r'[一-龥A-Za-z]', name):
        return None
    out['name'] = name
    if is_code(code) or id_like(code):
        out['code'] = code
    elif phone_key(code):
        out['phone'] = phone_key(code)
    else:
        out['number'] = code                      # 组织机构代码、护照号等
    return out


# ---------- 表格里写明的查询对象 ----------

_NAME = ('被查询人姓名', '查询对象名称', '自然人对象名称', '客户名称', '客户中文名称', '客户姓名', '姓名', '户名', '账户名称', '使用人姓名',
         '被查询者姓名', '用户侧账号名称', '纳税人名称', '机构名称', '名称')
_CODE = ('证件号码', '证照号码', '身份证号', '身份证号码', '公民身份号码', '身份证', '证件号', '自然人证件号码', '机构证件号码',
         '使用人证件号码', '被查询者证件号码', '统一社会信用代码', '社会信用代码')
_ABOVE = re.compile(r'(?:客户名称|客户名|户名|账户名称|姓名)\s*[::]\s*([^\s::,,;;|]{2,40})')
# 表头里有这些列的,是银行 / 支付 / 话单 / 商户 / 保单这类有固定格式的反馈
_BANK = {'交易金额', '发生额', '账号', '帐号', '卡号', '查询账号', '查询卡号', '本方账号', '交易卡号', '客户账号', '存款账户',
         '账户余额', '付款人账号'}
_FIXED = _BANK | {'商户代码', '银行卡号', '本机号码', '号码类别', '保单号', '保单序号', '信托登记系统产品编码', '产品登记编码',
                  '理财账号', '合约号'}
_QUERY = ({'协查单位', '查询单位'}, {'查询项'}, {'查询状态', '是否有结果'})      # 协查平台的查询情况汇总表
_QUERY_FILE = re.compile(r'查询|协查|反馈|汇总|清单|情况|调取|调证')
_BLANK = {'', '-', '--', '无', '空', '/', 'null', 'none', 'nan'}


def _h(v):
    return re.sub(r'[\s*]', '', str(v or '')).replace('(', '(').replace(')', ')')


def _val(row, j):
    v = re.sub(r'\s+', ' ', str(row[j] if j is not None and j < len(row) else '')).strip()
    return '' if v.lower() in _BLANK else v


def _is_query(heads):
    return all(set(heads) & g for g in _QUERY)


def _fill_down(heads, rows):
    """查询情况汇总表里,同一个人的审批单、名称、号码只写在第一行(或合并单元格),下面空着的接上一行。
    只写了别的审批单、没写名字的说不清是谁,不接。和 flowcore.materials 的读法一致。"""
    from .flowcore import materials as M
    who = [j for j, h in enumerate(heads) if h in M._QUERY_WHO]
    name = [j for j in who if heads[j] in M._QUERY_NAME]
    above, out = None, []
    for row in rows:
        mine = {j: row[j] for j in who if _val(row, j)}
        if any(j in mine for j in name):
            above = mine
        elif above and any(_val(row, j) for j in range(len(row))) and all(above.get(j) == v for j, v in mine.items()):
            row = [above.get(j, v) if j in above else v for j, v in enumerate(row)]
        out.append(row)
    return out


def is_query_list(path, fname=''):
    """是不是查询情况汇总表(查了哪些单位、有没有结果)。先看文件名,免得每份都打开。"""
    if not path.lower().endswith(_SHEETS) or not _QUERY_FILE.search(fname or os.path.basename(path)):
        return False
    try:
        if os.path.getsize(long_path(path)) > 5 * 1024 * 1024:
            return False
        return any(_is_query(h) for _s, _a, h, _d, _i in _tables(path))
    except Exception:
        return False


def _tables(path, raw=None):
    """[(表名, 表头上方的行, 表头, 数据行, 表头所在行号)]:找不到固定表头的工作表不列。"""
    from .flowcore import statement_parser as SP
    if raw is None:
        if not path.lower().endswith(_SHEETS) or os.path.getsize(path) > _MAX:
            return []
        with open(path, 'rb') as fp:
            raw = fp.read()
    sheets, _meta = SP.read_sheets(raw, os.path.basename(path))
    out = []
    for sname, df in sheets:
        if df is None or df.empty:
            continue
        rows = df.fillna('').astype(str).values.tolist()
        for i, r in enumerate(rows[:15]):
            heads = [_h(c) for c in r]
            if _is_query(heads):
                out.append((sname, rows[:i], heads, _fill_down(heads, rows[i + 1:]), i))
                break
            if sum(1 for h in heads if h) >= 3 and set(heads) & _FIXED:
                out.append((sname, rows[:i], heads, rows[i + 1:], i))
                break
    return out


def _row_subject(heads, prefer=None):
    """表头 → 取一行的 (姓名, 证号) 的函数。协查平台的表前几列「名称 / 证件号码」是查询对象,空着时看后面的。"""
    def cols(keys):
        return [j for k in keys for j, h in enumerate(heads) if h == k]
    cp = {j for j, h in enumerate(heads) if re.search(r'对方|对手|代办|法人|法定|受益|委托|担保|共有|权利人', h)}
    names, codes = [j for j in cols(_NAME) if j not in cp], [j for j in cols(_CODE) if j not in cp]
    query = _is_query(heads)
    if query:
        names, codes = cols(('名称', '姓名', '查询对象名称', '查询主体名称')), cols(('查询号码', '证件号码'))

    def get(row):
        name = next((v for v in (_val(row, j) for j in names) if v and not re.fullmatch(r'[\d*\-xX]+', v)), '')
        code = next((v.upper() for v in (_val(row, j) for j in codes) if len(v) >= 8), '')
        if _h(name) in _NAME or _h(code) in _CODE:            # 分页导出、上下叠几段的,中间又来一行表头
            return '', ''
        if query and not is_code(code) and not id_like(code):    # 按手机号、账号查的,号码不是证号
            code = ''
        return name, code
    return get if names or codes else None


def _key(name, code):
    """同一个人的键:完整的证号就按证号;打了码的,不同的人打码后可能一模一样,要连姓名一起看。"""
    return code if is_code(code) or id_like(code) or not name else f'{name}\n{code}' if code else name


def _people(tables):
    """→ {键: (姓名, 证号)},每行的键的函数按表取。证号相同是同一人;只有姓名的行,姓名唯一时并进去。"""
    seen = {}
    for _s, above, heads, data, _i in tables:
        get = _row_subject(heads)
        base = _ABOVE.search(' '.join(str(c) for r in above for c in r if c))
        for row in data:
            name, code = get(row) if get else ('', '')
            if not name and not code and base and any(_val(row, j) for j in range(len(row))):
                name = base.group(1)
            if name or code:
                seen.setdefault((name, code), None)
    by_name = {}
    for name, code in seen:
        if name and code:
            by_name.setdefault(name, set()).add(code)
    people = {}
    for name, code in seen:
        if not code and len(by_name.get(name, ())) == 1:
            code = next(iter(by_name[name]))
        old = people.get(_key(name, code))
        people[_key(name, code)] = (name or (old or ('',))[0], code)
    return people, by_name


def folder_of(name, code):
    """人员文件夹名。证号是规范的或打了码的都带上(两个同名的人才分得开);组织机构代码不带。"""
    keep = code if is_code(code) or id_like(code) or (len(code) >= 15 and re.fullmatch(r'[0-9A-Z*]+', code)) else ''
    return safe_folder_name('_'.join(x for x in (name, keep) if x))


def from_table(path):
    """→ None(不是固定格式的反馈表,按老办法认)/ UNKNOWN / [(文件夹名, 姓名, 证号)…](多于一个 = 几个人的汇总表)。"""
    try:
        tables = _tables(path)
    except Exception:
        return None
    if not tables:
        return None
    people, _bn = _people(tables)
    if not people:
        return UNKNOWN
    if len(people) > 1 and not any(set(h) & _BANK or _is_query(h) for _s, _a, h, _d, _i in tables):
        return None
    return [(folder_of(n, c), n, c) for n, c in people.values()]


def phones_in(path):
    """运营商登记信息 → {电话: (姓名, 证号)};话单 → {'': {本机号码…}}。"""
    reg, own = {}, set()
    try:
        tables = _tables(path)
    except Exception:
        tables = []
    for _s, _a, heads, data, _i in tables:
        if '本机号码' in heads:
            j = heads.index('本机号码')
            own |= {phone_key(_val(r, j)) for r in data} - {''}
        col = next((heads.index(k) for k in ('号码', '电话号码', '手机号码') if k in heads), None)
        if col is not None and '使用人姓名' in heads:
            get = _row_subject(heads)
            for r in data:
                p, who = phone_key(_val(r, col)), get(r)
                if p and any(who):
                    reg.setdefault(p, set()).add(who)
    return {p: next(iter(w)) for p, w in reg.items() if len(w) == 1}, own


def split(path, out_dir):
    """几个人的汇总表按人拆:{文件夹名: 新文件}。每个新文件 = 各工作表的表头 + 这个人的行,单元格原样写成文字。"""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    tables = _tables(path)
    people, by_name = _people(tables)
    parts, lost = {}, 0
    for sname, above, heads, data, _i in tables:
        get = _row_subject(heads)
        for row in data:
            name, code = get(row) if get else ('', '')
            if not code and len(by_name.get(name, ())) == 1:
                code = next(iter(by_name[name]))
            who = people.get(_key(name, code))
            if who is None and [_h(c) for c in row] == heads:       # 中间重复出现的表头
                continue
            if who is None:
                lost += any(_val(row, j) for j in range(len(row)))
                continue
            parts.setdefault(folder_of(*who), {}).setdefault(sname, (heads, []))[1].append(row)
    out = {}
    stem = os.path.splitext(os.path.basename(path))[0]
    for k, (folder, sheets) in enumerate(parts.items()):
        wb = Workbook(write_only=True)
        for sname, (heads, rows) in sheets.items():
            ws = wb.create_sheet(sname[:31])
            for r in [heads] + rows:
                line = []
                for v in r:
                    c = WriteOnlyCell(ws, value=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(v)))
                    c.data_type, c.number_format = 's', '@'
                    line.append(c)
                ws.append(line)
        d = os.path.join(out_dir, str(k))
        os.makedirs(d, exist_ok=True)
        out[folder] = os.path.join(d, stem + '.xlsx')
        wb.save(out[folder])
    return out, lost


class Subjects:
    """一批文件的查询对象:姓名、手机号在别的文件里能对上证号的,补齐。"""

    def __init__(self, files, lib=None):
        """files: [(路径, 文件名)]"""
        self.by_file, self.ids, self.phone = {}, {}, {}
        self.lib = lib
        self.names, self.seen = set(), {}
        for fp, fname in files:
            s = from_name(fname) or from_loose_name(fname)
            if s:
                self.by_file[fp] = s
                if s['name'] and s['code']:
                    self.ids.setdefault(s['name'], set()).add(s['code'])
                    self.seen[s['code']] = self.seen.get(s['code'], 0) + 1
                self.names.add(s['name'])
            else:                                   # 只写姓名的,也能对上同批里「姓名_规范证号」的文件
                from .idcard import find_ids
                ids = [i for i in find_ids(fname) if len(i) == 18]
                if len(ids) == 1:
                    left = os.path.splitext(fname)[0].split(ids[0])[0]
                    m = re.search(r'([一-龥·]{2,12})[_\-\s]*$', left)
                    if m:
                        self.ids.setdefault(m.group(1), set()).add(ids[0])
        self.same = self._same_people()
        from .flowcore.names import is_person_name
        self.names = {n for n in self.names | set(self.ids) if is_person_name(n)}
        for fp, fname in files:
            if re.search(r'运营商|机主|登记信息|号码', fname) and fname.lower().endswith(_SHEETS):
                for p, who in phones_in(fp)[0].items():
                    self.phone.setdefault(p, set()).add(who)

    def _same_people(self):
        """同名、地区码和出生日期都一样,只有后几位不同,而且有校验位不对的:多半是抄错或改过,算一个人。→ {证号: 用哪个}"""
        out = {}
        for name, codes in self.ids.items():
            groups = {}
            for c in codes:
                if re.fullmatch(r'\d{17}[\dX]', c):
                    groups.setdefault(c[:14], []).append(c)
            for g in groups.values():
                good = [c for c in g if is_code(c)]
                if len(g) < 2 or len(good) > 1:
                    continue
                keep = good[0] if good else max(sorted(g), key=lambda c: self.seen.get(c, 0))
                out.update({c: keep for c in g if c != keep})
                codes -= set(g) - {keep}
        return out

    def _by_phone(self, p):
        who = self.phone.get(p) or ()
        return folder_of(*next(iter(who))) if len(who) == 1 else ''

    def match(self, fp, read_table=True):
        """→ (文件夹, 依据, 要核对的原因) / (None, UNKNOWN, '') / None;几个人的表返回 ('split', [文件夹…], '')。"""
        s = self.by_file.get(fp)
        if s and s['name']:
            if s['code'] in self.same:
                keep = self.same[s['code']]
                return folder_of(s['name'], keep), '文件名(查询对象)', \
                    f'文件名里的证号 {s["code"]} 和同名的 {keep} 后几位不同,出生日期一样,按同一个人归的'
            if s['code']:
                why = ''
                if not is_code(s['code']) and self.seen.get(s['code'], 0) < 2 and \
                        re.fullmatch(r'\d{17}[\dX]', s['code']):
                    why = f'文件名里的证号 {s["code"]} 校验位不对,可能写错了一位'
                return folder_of(s['name'], s['code']), '文件名(查询对象)', why
            f = self._by_phone(s['phone']) if s['phone'] else ''
            if f:
                return f, '文件名(手机号登记人)', ''
            codes = self.ids.get(s['name'], ())
            if len(codes) == 1:
                return folder_of(s['name'], next(iter(codes))), '文件名(查询对象)', \
                    '文件名里没有证号,证号是按同名的其他文件补的'
            return folder_of(s['name'], ''), '文件名(查询对象)', ''
        if s and s['code']:
            return safe_folder_name(s['code']), '身份证号', ''
        if not read_table:
            return None
        got = from_table(fp)
        if got is None:
            return (None, UNKNOWN, '') if s and (s['object'] or s['phone'] or s['number']) else None
        phone = s['phone'] if s else ''
        if got == UNKNOWN or phone:
            own = phones_in(fp)[1] | ({phone} if phone else set())
            f = self._by_phone(next(iter(own))) if len(own) == 1 else ''
            if f:
                return f, '手机号登记人', '按手机号的登记人归的'
            if got == UNKNOWN:
                return None, UNKNOWN, ''
        if len(got) > 1:
            return 'split', [g[0] for g in got], ''
        return got[0][0], '内容(表内户名)', '文件名里没有写是谁,按表格里的姓名 / 证件号码归的'
