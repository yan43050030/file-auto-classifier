# -*- coding: utf-8 -*-
"""重复流水文件:改了名、加了标记、另存格式、筛选后另存的,认出是同一份;只整理原件,体检可一键挪走。"""
import io
import os
import sys

import pytest

pytest.importorskip('pandas')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flow_samples import simple_csv  # noqa: E402
from fac import accounts as A, checkup as CK  # noqa: E402
from fac.library import LEDGER_NAME  # noqa: E402

Q = lambda m: None  # noqa: E731
ACCT = '6222000011112222'


def _rows(a, b):
    out = []
    for i in range(a, b):
        bal = 10000 + i * 1000           # 每一笔的余额固定,分次调取的重叠部分才是同一笔
        out.append((f'2024-01-{i + 1:02d}', '10:00:00', str(100 + i), '', str(bal), f'某人{i}', f'62{i:04d}', '转账'))
    return out


def _marked_xlsx(rows):
    """「标记过的副本」:同样的交易,另存成 xlsx,多一列「核查结果」,几行涂了黄底,加一条批注。"""
    import openpyxl
    from openpyxl.comments import Comment
    from openpyxl.styles import PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['户名', '账号', '交易日期', '交易时间', '收入金额', '支出金额', '余额', '对方户名', '对方账号', '摘要',
               '核查结果'])
    for r in rows:
        ws.append(['张三', ACCT] + list(r) + [''])
    yellow = PatternFill('solid', fgColor='FFFF00')
    for rr in range(2, 9):
        for c in ws[rr]:
            c.fill = yellow
    ws['K3'] = '重点'
    ws['K3'].comment = Comment('待核', 'x')
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _person(tmp_path, name='张三_110101199001012336'):
    lib = tmp_path / 'lib'
    flow = lib / name / '银行流水'
    flow.mkdir(parents=True)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    return lib, lib / name, flow


def test_copy_excerpt_found_and_only_original_tidied(tmp_path):
    lib, person, flow = _person(tmp_path)
    full = _rows(0, 20)
    (flow / '工行流水.csv').write_bytes(simple_csv('张三', ACCT, full))
    (flow / '工行流水 - 副本.csv').write_bytes(simple_csv('张三', ACCT, full))            # 字节相同
    (flow / '张三工行(已核).xlsx').write_bytes(_marked_xlsx(full))                       # 加了标记
    (flow / '筛选出的大额.csv').write_bytes(simple_csv('张三', ACCT, full[5:12]))         # 节选
    (flow / '后来又调的.csv').write_bytes(simple_csv('张三', ACCT, _rows(15, 28)))        # 分次调取:部分重叠
    out, r, n = A.build(str(person), summary=True, tidy=True, log=Q)
    groups = r['dup_groups']
    assert len(groups) == 1, groups
    g = groups[0]
    assert g['original']['name'] == '工行流水.csv'
    rel = {m['name']: m for m in g['members']}
    assert set(rel) == {'工行流水 - 副本.csv', '张三工行(已核).xlsx', '筛选出的大额.csv'}
    assert rel['工行流水 - 副本.csv']['relation'].startswith('副本(文件内容完全相同')
    assert rel['张三工行(已核).xlsx']['relation'] == '副本'
    marks = ';'.join(rel['张三工行(已核).xlsx']['marks'])
    assert '多出列:核查结果' in marks and '涂了底色' in marks and '批注' in marks, marks
    assert rel['筛选出的大额.csv']['relation'] == '节选'
    # 只整理原件和分次调取的那份;副本 / 节选原样不动
    assert n == 2
    assert (flow / '工行流水_软件整理.xlsx').is_file() and (flow / '后来又调的_软件整理.xlsx').is_file()
    assert (flow / '工行流水 - 副本.csv').is_file() and (flow / '筛选出的大额.csv').is_file()
    assert not A._is_tidied_path(str(flow / '张三工行(已核).xlsx'))
    # 金额不重复:收入 = 0..27 各一笔
    assert sum(a['in_count'] for a in r['accounts'] if a['status'] == '有流水') == 28
    import openpyxl
    wb = openpyxl.load_workbook(out, read_only=True)
    assert '重复流水文件' in wb.sheetnames
    fs = {row[0]: row for row in wb['文件情况'].iter_rows(min_row=2, values_only=True) if row and row[0]}
    assert fs['张三工行(已核).xlsx'][1] == A.DUP_KIND and '工行流水' in fs['张三工行(已核).xlsx'][6]
    assert fs['工行流水 - 副本.csv'][1] == A.DUP_KIND
    assert fs['后来又调的_软件整理.xlsx'][1] == '交易流水'
    wb.close()

    # 体检:列出重复的 3 份,默认不勾;流水「还没清洗」不把副本算进去
    scan = CK.inspect(str(lib))
    it = {i['key']: i for i in scan['items']}
    assert it['dup']['n'] == 3 and not it['dup']['on'], it['dup']
    assert it['untidied']['n'] == 0 and it['stale']['n'] == 0
    CK.run(scan, {'dup'}, log=Q, workers=1)
    cp = flow / '重复副本'
    assert {p.name for p in cp.iterdir()} == {'工行流水 - 副本.csv', '张三工行(已核).xlsx', '筛选出的大额.csv'}
    again = {i['key']: i['n'] for i in CK.inspect(str(lib))['items'] if i['n']}
    assert not again.keys() & {'dup', 'stale', 'untidied'}, again


def test_same_flow_in_two_people_is_reported(tmp_path):
    lib, p1, f1 = _person(tmp_path, '张三_110101199001012336')
    f2 = lib / '李四' / '银行流水'
    f2.mkdir(parents=True)
    rows = _rows(0, 10)
    (f1 / '工行.csv').write_bytes(simple_csv('张三', ACCT, rows))
    (f2 / '李四名下的工行.xlsx').write_bytes(_marked_xlsx(rows))
    for p in (p1, lib / '李四'):
        A.build(str(p), summary=True, tidy=False, log=Q)
    items = {i['key']: i for i in CK.inspect(str(lib))['items']}
    assert items['dup_cross']['info'] and items['dup_cross']['n'] == 1, items.get('dup_cross')


def test_unrelated_and_small_files_not_grouped(tmp_path):
    from fac import dupfiles
    rec = lambda d, a, b: {'own_account': ACCT, 'tx_date': d, 'amount': a, 'balance_after': b,  # noqa: E731
                           'counterpart': 'x'}
    a = [rec(f'2024-02-{i:02d}', 10, i) for i in range(1, 11)]
    b = [rec(f'2024-03-{i:02d}', 10, i) for i in range(1, 11)]
    tiny = a[:2]
    mk = lambda n, r: {'path': n, 'name': n, 'records': r, 'meta': {}}  # noqa: E731
    assert dupfiles.find_groups([mk('a', a), mk('b', b), mk('t', tiny)]) == []
