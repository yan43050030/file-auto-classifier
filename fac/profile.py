# -*- coding: utf-8 -*-
"""一个人的人身、财产资料归拢:给「人员信息表」的几列概况、「人员信息」页的分类查看、看流水时的对照用。

只把资料里写着的摆在一起,不下结论:同名不一定是同一个人,跨资料的研判在 Case Intel 里做。
"""
import re
from collections import Counter, OrderedDict

from . import assets
from .flow_tags import norm, plain_name

# 每类资料挑几列放进概况;别的类型给条数
COLUMNS = ('关联人', '财产', '出行', '寄递外卖', '信贷', '纳税和发票')


def _add(out, who, col, text):
    lst = out.setdefault(who, {}).setdefault(col, OrderedDict())
    lst[text] = lst.get(text, 0) + 1


def _join(d, n):
    items = [t + (f' ×{c}' if c > 1 else '') for t, c in d.items()]
    return '\n'.join(items[:n]) + (f'\n…… 共 {len(items)} 项' if len(items) > n else '')


def _whos():
    """没写姓名的条目归到人员文件夹;写了的按姓名、证号。"""
    def who(person, name, pid):
        return assets.who_of(person, name, pid) if (name or pid) else person or '未分类'
    return who


def briefs(items, facts):
    """→ {人员 / 企业: {COLUMNS 里的列: 文字}}。"""
    who = _whos()
    out = {}
    for p, text in _ties(facts, who):
        _add(out, p, '关联人', text)
    for a in facts['assets']:
        kind = assets.KINDS.get(a['kind'], a['kind'])
        _add(out, who(a['person'], a['owner'], a['owner_id']), '财产',
             f'{kind}:{a["title"]}' + (f' {a["amount"]}' if a['amount'] else '') + ('(有抵押或查封)' if a['limit'] else ''))
    fines = Counter((who(t['person'], t['name'], t['id_no']), t['no']) for t in facts['trips'] if t['kind'] == '交通违章')
    for (p, plate), n in fines.most_common():
        _add(out, p, '出行', f'{plate} 交通违章 {n} 条'.strip())
    for t in sorted(assets.merged_trips(facts), key=lambda t: str(t['start']), reverse=True):
        off = next((s for s in ('订票取消', '已退票', '未成行') if s in t['status'] and '已成行' not in t['status']), '')
        way = f'{t["from"]}→{t["to"]}' if t['from'] or t['to'] else ''
        _add(out, who(t['person'], t['name'], t['id_no']), '出行',
             ' '.join(str(v) for v in (str(t['start'])[:10], *(('住宿', t['to']) if t['kind'] == '住宿' else (t['no'], way)),
                                       off and f'({off})') if v))
    boxes = {}
    for x in facts.get('sends', ()):
        p = who(x['person'], x['name'], x['id_no'])
        boxes.setdefault(p, Counter())[x['kind']] += 1
        if x['to']['address']:
            boxes[p]['收件地址:' + x['to']['address']] += 1
    for p, c in boxes.items():
        for kind in ('寄递', '外卖'):
            if c.pop(kind, 0):
                _add(out, p, '寄递外卖', f'{kind} {sum(1 for x in facts.get("sends", ()) if x["kind"] == kind and who(x["person"], x["name"], x["id_no"]) == p)} 单')
        for a, n in c.most_common(5):
            _add(out, p, '寄递外卖', f'{a}({n} 单)')
    credit = {}
    for it in items:
        for r in it.records:
            k = r.spec.key
            p = who(it.person, r.name, r.id_no)
            if k == 'tax':
                kind = r.get('税种名称', '征收项目名称')
                item = r.get('征收品目名称')
                _add(out, p, '纳税和发票', ' '.join(v for v in (
                    r.get('入库日期')[:10], kind, item if item != kind else '', r.get('应纳税额', '应补（退）税额')) if v))
            elif k == 'invoice':
                _add(out, p, '纳税和发票', ' '.join(v for v in ('发票', r.get('开票日期')[:10], r.get('销货方名称'), '开给',
                                                          r.get('购货方名称'), r.get('价税合计')) if v))
            elif r.spec.group == '征信':
                credit.setdefault(p, Counter())[r.spec.name] += 1
    for p, c in credit.items():
        for name, n in c.most_common():
            _add(out, p, '信贷', f'{name} {n} 条')
    limit = {'关联人': 15, '财产': 12, '出行': 7, '寄递外卖': 7, '信贷': 6, '纳税和发票': 8}
    return {p: {c: _join(v, limit[c]) for c, v in cols.items()} for p, cols in out.items()}


def _ties(facts, who):
    """[(人员, '某某(配偶、铁路同行 ×3、评分 86)')]:同一个关联人的几种关系并成一项,疑似近亲属、几种资料里都有的、评分高的在前。"""
    got = {}
    for x in facts['relations']:
        p, other = who(x['person'], x['name'], x['id_no']), x['other']
        if x['relation'] == '寄递' and p != x['person'] and x['person']:      # 别人寄给他的,也算他的往来
            if plain_name(other) != plain_name(assets.name_of(x['person'])):
                continue
            p, other = x['person'], x['name']
        d = got.setdefault(p, {}).setdefault(other, {'rel': Counter(), 'score': -1.0, 'kin': False})
        d['rel'][x['relation']] += 1
        d['kin'] |= 1 <= x.get('rank', 0) <= 3
        d['score'] = max(d['score'], assets.score_of(x['note']))
    for p, others in got.items():
        for other, d in sorted(others.items(), key=lambda t: (not t[1]['kin'], -len(t[1]['rel']), t[1]['score'] >= 0, -t[1]['score'])):
            said = [f'{k} ×{n}' if n > 1 else k for k, n in d['rel'].items()] + ([f'评分 {d["score"]:g}'] if d['score'] >= 0 else [])
            yield p, f'{other}({"、".join(said)})'


class Index:
    """看流水时对照:对方户名、账号、电话在这个人的(及全案的)资料里出现过没有。"""

    def __init__(self, facts, people=()):
        self.by = {}                 # 人员文件夹 → {姓名 / 证号 / 电话: {说法: 是不是只凭姓名}}
        self.pool = {}               # 人员文件夹 → 云搜关系人整份名单 {姓名 / 证号 / 电话: 说法}
        self.all = {}                # 全案的
        self.people = {plain_name(n): f for f, n in people if n}
        for x in facts['relations']:
            for name, pid, phone, said in (
                    (x['other'], x['other_id'], x['phone'], f'{x["name"] or x["person"]}的{x["relation"]}'),
                    (x['name'], x['id_no'], '', f'{x["other"]}是其{x["relation"]}')):
                for k in (plain_name(name), re.sub(r'\s', '', str(pid or '')).upper(), *re.findall(r'\d{7,}', str(phone or ''))):
                    if k and len(k) >= 2:
                        for d in (self.by.setdefault(x['person'], {}), self.all):
                            d.setdefault(k, OrderedDict())[said] = None

        for x in facts.get('pool', ()):            # 整份名单只在流水里碰上了才提示
            for k in (re.sub(r'\s', '', str(x['other_id'] or '')).upper(), *re.findall(r'\d{7,}', str(x['phone'] or '')), plain_name(x['other'])):
                if len(k) >= 2:
                    how = '名单里有同名的' if k == plain_name(x['other']) else '名单里有'
                    d = self.pool.setdefault(x['person'], {})
                    if k not in (self.by.get(x['person']) or {}):
                        d.setdefault(k, f'{assets.POOL}{how}(评分 {x["score"]})')
        for x in facts.get('sends', ()):
            sides = (('from', '寄件人'), ('to', '收件人')) if x['kind'] == '寄递' else (('to', '外卖收货人'),)
            for side, said in sides:
                name = plain_name(x[side]['name'])
                if name == plain_name(x['name']) or '*' in name:
                    name = ''
                for k in (name, *re.findall(r'\d{7,}', str(x[side]['phone'] or ''))):
                    if len(k) >= 2 and (name or side == 'to'):
                        for d in (self.by.setdefault(x['person'], {}), self.all):
                            d.setdefault(k, OrderedDict())[f'{x["name"] or x["person"]}的{said}'] = None

    def look(self, folder, x):
        """x:一笔流水。→ '同行人、王某的配偶'(没有就是空的)。"""
        name = plain_name(x.get('counterpart'))
        src = x.get('_src') or {}
        pid = re.sub(r'\s', '', str(src.get('counterpart_id_card') or '')).upper()
        phone = str(src.get('counterpart_phone') or '').strip()
        said = OrderedDict()
        for d in (self.by.get(folder) or {}, self.all):
            for k in (pid, phone, name):
                if k:
                    said.update(d.get(k) or {})
        if not said:
            hit = next((v for v in ((self.pool.get(folder) or {}).get(k) for k in (pid, phone, name) if k) if v), '')
            if hit:
                said[hit] = None
        f = self.people.get(name)
        if f and f != folder:
            said[f'与归档库里的「{f}」同名'] = None
        return '、'.join(list(said)[:4]) + (' 等' if len(said) > 4 else '')


def sections(items, facts, folder):
    """「人员信息」页按类看原表:[(标题, 表头, 行)]。前面是整理过的几类,后面是协查资料的原表。"""
    out = []
    for title, head, rows, col in (('财产', assets.HEAD, assets.asset_rows(facts), 17),
                                   ('抵押查封', assets.HEAD_LIMIT, assets.limit_rows(facts), None),
                                   ('关联人', assets.HEAD_REL, assets.relation_rows(facts), 8),
                                   ('行程', assets.HEAD_TRIP, assets.trip_rows(facts), 11),
                                   ('交通违章', assets.HEAD_FINE, assets.fine_rows(facts), 7),
                                   ('寄递外卖', assets.HEAD_SEND, assets.send_rows(facts), 15)):
        mine = [r for r in rows if (r[col] if col is not None else r[0]) == folder]
        if mine:
            keep = [j for j in range(len(head)) if any(str(r[j] or '').strip() for r in mine) and head[j] != '在谁的材料里']
            out.append((title, [head[j] for j in keep], [[r[j] for j in keep] for r in mine]))
    raw = OrderedDict()
    for it in items:
        if it.person == folder:
            for r in it.records:
                if r.type == 'closeness':            # 云搜名单可能几千人:有用的已经在「关联人」里,整份看原文件
                    continue
                raw.setdefault((r.spec.group, r.spec.name), []).append((r.data, it.name, r.sheet, r.row))
    from .flowcore.materials import GROUPS
    for (group, name), lst in sorted(raw.items(), key=lambda t: GROUPS.index(t[0][0]) if t[0][0] in GROUPS else 99):
        head = list(OrderedDict((h, None) for d, *_x in lst for h, v in d.items() if str(v or '').strip()))
        out.append((f'{group} · {name}' if group != name else name, head + ['来源文件', '工作表', '行号'],
                    [[d.get(h, '') for h in head] + [f, s, r] for d, f, s, r in lst]))
    return out
