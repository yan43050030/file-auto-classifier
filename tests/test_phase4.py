# -*- coding: utf-8 -*-
"""第四期:模糊去重 + 文件质量、认列模板、案件数据包。"""
import csv
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import openpyxl
import pytest

from flow_samples import simple_csv, opening_xlsx
from fac import accounts as A

ACCT = '6217000000000000001'


def _two_pulls(d):
    r1 = [('2024-01-02', '10:15:30', '1000', '', '1000', '李四', '6222000011', '转账'),
          ('2024-01-03', '09:00:00', '', '200', '800', '某超市', '', '消费')]
    r2 = [('2024-01-02', '', '1000', '', '', '李四', '6222000011', '转账'),        # 同一笔:时间只有日期、没余额
          ('2024-01-05', '', '500', '', '', '王五', '6222000022', '转账')]
    (d / 'a.csv').write_bytes(simple_csv('张三', ACCT, r1))
    (d / 'b.csv').write_bytes(simple_csv('张三', ACCT, r2))
    return [str(d / 'a.csv'), str(d / 'b.csv')]


def test_fuzzy_dedupe_counts_once_and_lists(tmp_path):
    r = A.summarize(_two_pulls(tmp_path), who_name='张三')
    a = r['accounts'][0]
    assert a['count'] == 3 and a['in'] == '1500.00'
    assert len(r['fuzzy_dups']) == 1 and r['fuzzy_dups'][0]['kept_file'] == 'a.csv'
    fb = next(f for f in r['files'] if f['file'] == 'b.csv')
    assert fb['dup'] == 1 and fb['fuzzy_dup'] == 1
    out = tmp_path / 's.xlsx'
    A.write_xlsx(r, str(out), '张三')
    wb = openpyxl.load_workbook(out)
    assert '疑似重复' in wb.sheetnames
    rows = list(wb['文件情况'].iter_rows(values_only=True))
    assert rows[0][:6] == ('文件', '类型', '结果', '余额对得上', '收支方向来自', '认列')
    assert any('疑似重复' in str(x[6]) for x in rows[1:])


def test_fuzzy_needs_no_conflict(tmp_path):
    """时间都有且不同、或余额都有且不同:是两笔,不合并。"""
    (tmp_path / 'a.csv').write_bytes(simple_csv('张三', ACCT, [
        ('2024-01-02', '10:15:30', '1000', '', '1000', '李四', '6222000011', '转账')]))
    (tmp_path / 'b.csv').write_bytes(simple_csv('张三', ACCT, [
        ('2024-01-02', '16:00:00', '1000', '', '', '李四', '6222000011', '转账')]))
    r = A.summarize([str(tmp_path / 'a.csv'), str(tmp_path / 'b.csv')])
    assert r['accounts'][0]['count'] == 2 and not r['fuzzy_dups']


def test_inner_duplicate_rows_reported_not_removed(tmp_path):
    row = ('2024-01-02', '10:00:00', '100', '', '100', '李四', '6222000011', '转账')
    (tmp_path / 'a.csv').write_bytes(simple_csv('张三', ACCT, [row, row]))
    r = A.summarize([str(tmp_path / 'a.csv')])
    assert r['accounts'][0]['count'] == 2
    f = r['files'][0]
    assert f['quality']['inner_dup_groups'] == 1 and f['quality']['inner_dup_rows'] == 1


def test_template_changes_mapping_and_invalidates_cache(tmp_path):
    from fac import flow_templates as FT
    from fac.flowcore import statement_parser as SP
    paths = _two_pulls(tmp_path)
    r = A.summarize(paths[:1])
    assert r['accounts'][0]['in'] == '1000.00' and r['accounts'][0]['out'] == '200.00'
    raw = (tmp_path / 'a.csv').read_bytes()
    res = FT.parse_raw(raw, 'a.csv')
    m = dict(res.meta['mapping'])
    inv = {f: h for h, f in m.items()}
    m[inv['amount_in']], m[inv['amount_out']] = 'amount_out', 'amount_in'      # 故意把收支两列对调
    sig = res.meta['signature']
    FT.save(sig, m, 'auto', name='a.csv', headers=res.meta['headers'])
    try:
        r = A.summarize(paths[:1])                       # 缓存里是旧认法:应重新识别
        assert r['accounts'][0]['in'] == '200.00' and r['accounts'][0]['out'] == '1000.00'
        assert r['files'][0]['quality']['mapping_source'] == '模板'
        assert SP.parse_statement(raw, 'a.csv').meta['mapping_source'] == 'template'
    finally:
        FT.delete(sig)
    r = A.summarize(paths[:1])
    assert r['accounts'][0]['in'] == '1000.00'


def test_export_package(tmp_path):
    from fac import export_pkg
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'
    d = lib / '张三_110101199001012336' / '银行流水'
    d.mkdir(parents=True)
    _two_pulls(d)
    (d / '开户信息.xlsx').write_bytes(opening_xlsx())
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    before = sorted(p.name for p in d.iterdir())
    res = export_pkg.export(str(lib), log=lambda *_a: None)
    out = res['out']
    assert os.path.basename(out) == '案件数据包'
    assert res['transactions'] == 3 and res['accounts'] >= 3
    for f in ('人员.csv', '账户.csv', '交易.csv', '可疑交易.csv', '文件情况.csv', '疑似重复.csv', 'manifest.json'):
        assert os.path.isfile(os.path.join(out, f)), f
    with open(os.path.join(out, '交易.csv'), encoding='utf-8-sig') as fp:
        rows = list(csv.reader(fp))
    assert rows[0][0] == '人员文件夹' and len(rows) == 4
    man = json.load(open(os.path.join(out, 'manifest.json'), encoding='utf-8'))
    assert man['format'] == export_pkg.FORMAT and man['files']['疑似重复.csv'] == 1
    assert sorted(p.name for p in d.iterdir()) == sorted(before + ['流水总表_张三_软件生成.xlsx'])    # 只多了流水总表
    # 数据包文件夹不会被体检当成手动放进来的材料
    from fac import checkup
    scan = checkup.inspect(str(lib))
    assert scan['kind'] == 'library'
    assert not {i['key']: i['n'] for i in scan['items'] if i['n']}.get('loose'), scan['items']


def test_cli_export_package(tmp_path):
    from fac import cli
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'
    d = lib / '张三_110101199001012336' / '银行流水'
    d.mkdir(parents=True)
    _two_pulls(d)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    with pytest.raises(SystemExit) as e:
        cli.main(['--export-package', str(lib), '-o', str(tmp_path / 'pkg')])
    assert e.value.code == 0 and (tmp_path / 'pkg' / 'manifest.json').is_file()
