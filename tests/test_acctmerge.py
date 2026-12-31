# -*- coding: utf-8 -*-
"""同一账户由两个平台各反馈一份:原件都留,流水合成一份,互相补;账号不全的确认后才合并。数据全部是编造的。"""
import csv
import io
import json
import os

import openpyxl
import pytest

from fac import accounts as A, acctmerge as AM, export_pkg as EP, flow_view as FV
from fac.library import LEDGER_NAME

Q = lambda *a, **k: None  # noqa: E731
ACCT = '1202023900012345678'
HA = ['交易账号', '交易户名', '交易时间', '收付标志', '交易金额', '交易余额', '对手账号', '对手户名', '摘要说明', '交易流水号', '终端号']
HB = ['账号', '户名', '交易日期', '交易时间', '借贷标志', '发生额', '账户余额', '对方名称', '对方账号', '备注', 'IP地址']


def _tx(n=8):
    """(日期, 时刻, 金额, 余额, 对方, 对方账号)"""
    bal, out = 1000, []
    for i in range(n):
        amt = (100 + i * 7) * (1 if i % 3 else -1)
        bal += amt
        out.append((f'2024-03-{i + 1:02d}', f'10:{i:02d}:11', amt, bal, f'对手{"甲乙丙丁戊己庚辛"[i % 8]}商行', f'62220200000000{i:05d}'))
    return out


def _book(head, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '交易明细'
    ws.append(head)
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _a(txs, acct=ACCT, name='张三', blank_cp=()):
    return _book(HA, [[acct, name, f'{d} {t}', '进' if m > 0 else '出', str(abs(m)), str(b), '' if i in blank_cp else ca, '' if i in blank_cp else c, '转账',
                       f'LS2024{i:06d}', f'T{i:03d}'] for i, (d, t, m, b, c, ca) in enumerate(txs)])


def _b(txs, acct=ACCT, name='张三', cp=None):
    return _book(HB, [[acct, name, d, t, '贷' if m > 0 else '借', str(abs(m)), str(b), (cp or {}).get(i, c), ca, f'货款{i}号', f'10.0.0.{i}']
                      for i, (d, t, m, b, c, ca) in enumerate(txs)])


def _lib(tmp_path, **files):
    lib = tmp_path / 'lib'
    flow = lib / '张三_110101199001012336' / '银行流水'
    flow.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    for n, b in files.items():
        (flow / f'{n}.xlsx').write_bytes(b)
    return lib, flow.parent, flow


def _csv(p):
    csv.field_size_limit(10 ** 8)
    with open(p, encoding='utf-8-sig', newline='') as fp:
        return list(csv.DictReader(fp))


def test_two_platforms_become_one(tmp_path):
    txs = _tx()
    clash = {4: '完全不同的贸易公司'}
    lib, person, flow = _lib(tmp_path, 平台甲工行=_a(txs[:7], blank_cp={2}), 平台乙工行=_b(txs[1:], cp=clash))
    _out, r, n = A.build(str(person), summary=True, tidy=True, log=Q)
    assert not r['dup_groups'] and n == 2                         # 不是重复,两份都整理、都留着
    assert {p.name for p in flow.glob('平台*')} == {'平台甲工行_软件整理.xlsx', '平台乙工行_软件整理.xlsx'}
    assert len(r['accounts']) == 1 and r['accounts'][0]['count'] == 8
    assert float(r['total']['in']) == sum(t[2] for t in txs if t[2] > 0)
    assert not r['maybe_dups'] and not r['likely']

    d = FV.load_person(str(person))
    assert len(d['records']) == 8
    third = d['records'][2]
    assert third['counterpart'] == txs[2][4] and '货款' in third['remark']           # 甲空着的对方、备注用乙的补
    assert '转账' in third['remark'] and '来自「平台甲工行_软件整理.xlsx」' in third['merged']
    bad = [x for x in d['records'] if x['clash']]
    assert len(bad) == 1 and '完全不同的贸易公司' in bad[0]['clash'] and AM.CLASH_TAG in bad[0]['tags']      # 两边对方写得不同

    EP.export(str(lib), log=Q)
    pkg = lib / '案件数据包'
    tx, other = _csv(pkg / '交易.csv'), _csv(pkg / AM.OTHER_CSV)
    assert len(tx) == 8 and len(other) == 6 and list(tx[0]) == list(other[0])
    refs = {f'{x["来源文件"]}!{x["原表行号"]}' for x in tx}
    assert {x['同一笔'] for x in other} <= refs and sum(1 for x in tx if x['同一笔']) == 6
    ip = [x for x in tx + other if 'IP地址' in x['原表各列(JSON)']]
    assert len(ip) == 7 and not any('合并说明' in x['原表各列(JSON)'] for x in tx + other)       # 都是原始行
    assert json.loads((pkg / 'manifest.json').read_text(encoding='utf-8'))['files'][AM.OTHER_CSV] == 6
    book = openpyxl.load_workbook(flow / '流水总表_张三_软件生成.xlsx')
    ws = next(book[n] for n in book.sheetnames if n.startswith('合并-'))
    head = [c.value for c in ws[1]]
    assert 'IP地址' in head and '终端号' in head and ws.cell(2, 1).value == '2024-03-01'
    book.close()


def test_order_does_not_matter(tmp_path):
    txs = _tx()
    got = []
    for k, (x, y) in enumerate((('甲', '乙'), ('乙', '甲'))):
        lib, person, _f = _lib(tmp_path / str(k), **{f'1{x}': _a(txs) if x == '甲' else _b(txs), f'2{y}': _a(txs) if y == '甲' else _b(txs)})
        got.append([(d['date'], d['amount'], d['counterpart'], d['remark']) for d in FV.load_person(str(person))['records']])
    assert got[0] == got[1] and len(got[0]) == 8


def test_exact_copy_still_a_copy_and_extra_note_is_not(tmp_path):
    txs = _tx()
    noted = _book(HB[:-1], [[ACCT, '张三', d, t, '贷' if m > 0 else '借', str(abs(m)), str(b), c, ca, ''] for d, t, m, b, c, ca in txs])
    full = _book(HB[:-1], [[ACCT, '张三', d, t, '贷' if m > 0 else '借', str(abs(m)), str(b), c, ca, '备注甲'] for d, t, m, b, c, ca in txs])
    _l, person, _f = _lib(tmp_path / 'a', 原=noted, 多一个备注=full)
    assert not A.build(str(person), log=Q)[1]['dup_groups']
    _l, person, _f = _lib(tmp_path / 'b', 原=full, 另存=_book(HB[:-1], [[ACCT, '张三', d, t, '贷' if m > 0 else '借', str(abs(m)), str(b), c, ca, '备注甲']
                                                             for d, t, m, b, c, ca in txs]))
    assert len(A.build(str(person), log=Q)[1]['dup_groups']) == 1


@pytest.mark.parametrize('masked', ['120202*********5678', '5678'])
def test_masked_account_is_asked_then_merged(tmp_path, masked):
    txs = _tx()
    lib, person, _f = _lib(tmp_path, 平台甲工行=_a(txs), 平台乙工行=_b(txs, acct=masked))
    r = A.build(str(person), log=Q)[1]
    assert sum(a['count'] for a in r['accounts']) == 16 and len(r['likely']) == 1, r['likely']        # 没确认:分开
    x = r['likely'][0]
    assert x['matched'] == 8 and '8 笔' in x['why']
    ans = {'folder': person.name, 'same': True, **{k: x[k] for k in ('a', 'fa', 'b', 'fb', 'why')}}
    AM.save(str(lib), [ans])
    r = A.build(str(person), log=Q)[1]
    assert [a['count'] for a in r['accounts']] == [8] and r['accounts'][0]['account'] == ACCT and not r['likely']
    EP.export(str(lib), log=Q)
    row = _csv(lib / '案件数据包' / AM.CSV_NAME)
    assert len(row) == 1 and row[0]['结论'] == AM.YES and list(row[0]) == AM.CSV_HEAD
    AM.save(str(lib), [dict(ans, same=False)])                    # 改主意:分开,也不再问
    r = A.build(str(person), log=Q)[1]
    assert sum(a['count'] for a in r['accounts']) == 16 and not r['likely'] and len(AM.load(str(lib))) == 1


def test_same_masked_number_not_merged_silently(tmp_path):
    m = '120202*********5678'
    txs = _tx()
    lib, person, _f = _lib(tmp_path, 平台甲工行=_a(txs, acct=m), 平台乙工行=_b(txs, acct=m))
    r = A.build(str(person), log=Q)[1]
    assert sum(a['count'] for a in r['accounts']) == 16 and len(r['maybe_dups']) == 8 and len(r['likely']) == 1
    tot = AM.maybe_total([dict(x, amount=x['amount']) for x in FV.load_person(str(person))['records']], fx=lambda x: x['fx'])
    assert tot['人民币'][0] == 8 and tot['人民币'][1] == sum(t[2] for t in txs if t[2] > 0)
    x = r['likely'][0]
    AM.save(str(lib), [{'folder': person.name, 'same': True, **{k: x[k] for k in ('a', 'fa', 'b', 'fb', 'why')}}])
    r = A.build(str(person), log=Q)[1]
    assert sum(a['count'] for a in r['accounts']) == 8 and not r['maybe_dups'] and not r['likely']


def test_different_accounts_stay_apart(tmp_path):
    """尾号一样、流水对不上:不合并也不问。"""
    other = [(d, t, m + 1, b + 500, c, a) for d, t, m, b, c, a in _tx()]
    _l, person, _f = _lib(tmp_path, 平台甲工行=_a(_tx()), 平台乙工行=_b(other, acct='5678'))
    r = A.build(str(person), log=Q)[1]
    assert sum(a['count'] for a in r['accounts']) == 16 and not r['likely'] and not r['maybe_dups']


def test_unsure_pair_kept_and_totalled(tmp_path):
    """没有余额、没有时刻:拿不准,两笔都留,合计旁写明可能重复多少。"""
    h1, h2 = ['账号', '户名', '交易日期', '借贷标志', '发生额', '对方名称', '备注'], ['账号', '户名', '交易日期', '借贷标志', '发生额', '用途']
    a = _book(h1, [[ACCT, '张三', f'2024-05-{i:02d}', '贷', str(100 * i), '李四', '借款'] for i in range(1, 6)])
    b = _book(h2, [[ACCT, '张三', f'2024-05-{i:02d}', '贷', str(100 * i), '往来'] for i in range(1, 3)])
    _l, person, flow = _lib(tmp_path, 甲=a, 乙=b)
    out, r, _n = A.build(str(person), summary=True, log=Q)
    assert len(r['maybe_dups']) == 2 and r['accounts'][0]['count'] == 7
    wb = openpyxl.load_workbook(out)
    assert AM.MAYBE_TAG in wb.sheetnames
    text = ' '.join(str(c.value) for row in wb['账户汇总'].iter_rows() for c in row if c.value)
    assert '其中 2 笔可能重复:收入 300.00' in text
    wb.close()


def test_big_files_fast(tmp_path):
    import time
    from decimal import Decimal
    from fac.accounts import _ParsedView
    from fac.flow_view import _P

    def recs(src):
        bal, out = Decimal(0), []
        for i in range(50000):
            a = Decimal(i % 997 + 1)
            bal += a
            out.append({'own_account': ACCT, 'tx_date': f'20{10 + i // 5000}-01-{i % 28 + 1:02d}', 'tx_time': f'{i % 24:02d}:{i % 60:02d}:{i % 59:02d}',
                        'amount': a, 'balance_after': bal, 'counterpart': f'对手{i}', 'counterpart_account': '', 'remark': src, 'row_no': i + 2, 'raw': {'备注': src}})
        return _P(f'{src}.xlsx', _ParsedView({'own_accounts': []}, out, {}), '')
    ps = [recs('甲'), recs('乙')]
    t = time.time()
    AM.combine(ps)
    assert sum(len(p.res.records) for p in ps) == 50000 and time.time() - t < 60


def test_cli_and_folder_names(tmp_path):
    lib = tmp_path / 'x'
    lib.mkdir()
    AM.save(str(lib), [{'folder': '张三', 'a': '1', 'fa': 'a.csv', 'b': '2', 'fb': 'b.xls', 'same': True, 'why': ''}])
    AM.save(str(lib), [{'folder': '张三', 'a': '2', 'fa': 'b.xlsx', 'b': '1', 'fb': 'a_软件整理.xlsx', 'same': False, 'why': ''}])     # 甲乙换位、转过格式,算同一条
    assert len(AM.load(str(lib))) == 1 and not AM.load(str(lib))[0]['same']
    assert os.path.isfile(lib / '软件记录' / AM.FILE)


def test_old_library_wrong_copy_comes_back(tmp_path):
    """以前按 98% 一样当成重复挪开的,其实多出备注:整理已有文件夹时放回去合并;真的副本留在原处。"""
    from fac import tidyup
    from fac.library import Library
    txs = _tx()
    lib, person, flow = _lib(tmp_path, 平台甲工行=_a(txs))
    (flow / '重复副本').mkdir()
    (flow / '重复副本' / '平台乙工行.xlsx').write_bytes(_b(txs))
    (flow / '重复副本' / '平台甲工行.xlsx').write_bytes(_a(txs))
    recs = [{'type': 'file', 'id': f'r{i}', 'path': os.path.join(person.name, '银行流水', *p), 'folder': person.name, 'name': p[-1], 'unit': '', 'sha1': '',
             'category': '银行流水', 'empty': False} for i, p in enumerate((['平台甲工行.xlsx'], ['重复副本', '平台乙工行.xlsx'], ['重复副本', '平台甲工行.xlsx']))]
    (lib / LEDGER_NAME).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in recs), encoding='utf-8')
    pl = tidyup.plan(str(lib), log=Q)
    back = [x for x in pl['items'] if '重复副本' in x['rel']]
    assert [os.path.basename(x['rel']) for x in back] == ['平台乙工行.xlsx'] and back[0]['on']
    res = tidyup.run(str(lib), set(), the_plan=pl, only={x['rel'] for x in pl['items'] if x['on']}, log=Q, workers=1)
    assert not res['failed'] and (flow / '平台乙工行_软件整理.xlsx').is_file() and (flow / '重复副本' / '平台甲工行.xlsx').is_file()
    assert not tidyup.is_old(str(lib))
    recs = FV.load_person(str(person))['records']
    assert len(recs) == 8 and all('货款' in x['remark'] for x in recs)
    assert Library(str(lib)).current_files()['r1']['path'] == os.path.join(person.name, '银行流水', '平台乙工行_软件整理.xlsx')
    tidyup.undo(str(lib), log=Q)
    assert (flow / '重复副本' / '平台乙工行.xlsx').is_file() and not list(flow.glob('平台乙*'))


def test_partial_account_is_asked_once(tmp_path):
    """写全的账号有两份文件:不全的那份只问一次,回答一次对两份都算。"""
    txs = _tx()
    lib, person, flow = _lib(tmp_path, 平台甲工行=_a(txs), 平台乙工行=_b(txs), 线下工行=_b(txs, acct='5678'))
    for same, n in ((False, 16), (True, 8)):
        d = FV.load_person(str(person))
        if not same:
            assert len(d['records']) == 16 and len(d['likely']) == 1
            x = d['likely'][0]
        AM.save(str(lib), [dict({k: x[k] for k in ('a', 'fa', 'b', 'fb', 'why')}, folder=person.name, same=same)])
        d = FV.load_person(str(person))
        assert len(d['records']) == n and not d['likely']
    assert len(AM.load(str(lib))) == 1


def _other(txs, day=0):
    """另一个账户的流水:金额、余额都不一样;day:整体往后挪几天(时间不重叠)。"""
    return [(f'2024-03-{int(d[-2:]) + day:02d}', t, m + 3, b + 5000, c, ca) for d, t, m, b, c, ca in txs]


@pytest.mark.parametrize('acct', ['5678', '6222****5678', ''])
@pytest.mark.parametrize('bank', ['建设银行', '工商银行'])
def test_partial_number_in_two_files_is_two_accounts(tmp_path, acct, bank):
    """号码不全:写法、户主一样(银行也一样)都先分开算;流水重叠却对不上的不问。导出时号码照原样写。"""
    lib, person, flow = _lib(tmp_path, 甲2024工商银行=_b(_tx(), acct=acct), **{f'乙{bank}': _b(_other(_tx()), acct=acct)})
    _out, r, _n = A.build(str(person), summary=True, tidy=True, log=Q)
    assert sorted(a['bank'] for a in r['accounts']) == sorted(['工商银行', bank]) and [a['count'] for a in r['accounts']] == [8, 8]
    assert not r['likely'] and not r['maybe_dups']
    d = FV.load_person(str(person))
    owns = {x['own'] for x in d['records']}
    assert len(owns) == (2 if acct else 1) and all(len(FV.filter_records(d['records'], own=o)) == 8 for o in owns if o)
    EP.export(str(lib), log=Q)
    pkg = lib / '案件数据包'
    tx, ac = _csv(pkg / '交易.csv'), _csv(pkg / '账户.csv')
    assert len(tx) == 16 and len(ac) == 2 and {x['账号'] for x in ac} == {acct}
    assert sorted(x['来源文件'] for x in ac) == sorted(['甲2024工商银行_软件整理.xlsx', f'乙{bank}_软件整理.xlsx'])
    assert {x['本方账号/卡号'] for x in tx} == {acct} and not any('〔' in ''.join(x.values()) for x in tx + ac)


def test_no_overlap_is_asked_and_can_be_taken_back(tmp_path):
    """同一家银行、写法一样、时间没有重叠:列出来请用户判断,不说很可能;确认了合成一个,改回来又分开。"""
    txs = _tx()
    lib, person, _f = _lib(tmp_path, 一季度工行=_b(txs, acct='5678'), 二季度工行=_b(_other(txs, 10), acct='5678'), 三季度工行=_b(_other(_other(txs), 20), acct='5678'))
    d = FV.load_person(str(person))
    assert len(d['accounts']) == 3 and [x['weak'] for x in d['likely']] == [True, True] and '没有重叠' in d['likely'][0]['why']
    ans = [{'folder': person.name, 'same': True, **{k: x[k] for k in ('a', 'fa', 'b', 'fb', 'why')}} for x in d['likely']]
    assert {x['a'] for x in ans} == {'5678'}
    AM.save(str(lib), ans)
    d = FV.load_person(str(person))
    assert [a['account'] for a in d['accounts']] == ['5678'] and len(d['records']) == 24 and not d['likely'] and len(d['decided']) == 2
    AM.save(str(lib), [dict(ans[0], same=None)])                       # 撤回:重新问
    d = FV.load_person(str(person))
    assert len(d['accounts']) == 2 and len(d['likely']) == 1
    AM.save(str(lib), [dict(ans[0], same=False)])
    assert len(FV.load_person(str(person))['accounts']) == 2


def test_partial_copy_inside_another_counts_once(tmp_path):
    """号码不全,但整份都在另一份里、逐字段一样:是节选,直接算一次,数据包里写明依据。"""
    txs = _tx()
    lib, person, _f = _lib(tmp_path, 全部工行=_b(txs, acct='5678'), 节选工行=_b(txs[:5], acct='5678'))
    d = FV.load_person(str(person))
    assert len(d['records']) == 8 and len(d['accounts']) == 1 and not d['likely']
    EP.export(str(lib), log=Q)
    rows = _csv(lib / '案件数据包' / AM.CSV_NAME)
    assert len(rows) == 1 and rows[0]['结论'] == AM.YES and rows[0]['依据'] == AM.INSIDE


def test_partial_accounts_different_writing_joined(tmp_path):
    """两份写法不同、都不全的,确认后用写得多的那个;没写账号的确认后也合得起来。"""
    txs = _tx()
    lib, person, _f = _lib(tmp_path, 甲工行=_a(txs, acct='120202*********5678'), 乙工行=_b(txs, acct=''))
    d = FV.load_person(str(person))
    assert len(d['accounts']) == 2 and len(d['likely']) == 1
    AM.save(str(lib), [{'folder': person.name, 'same': True, **{k: d['likely'][0][k] for k in ('a', 'fa', 'b', 'fb', 'why')}}])
    d = FV.load_person(str(person))
    assert [a['account'] for a in d['accounts']] == ['120202*********5678'] and len(d['records']) == 8 and not d['likely']
