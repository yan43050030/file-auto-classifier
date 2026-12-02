# -*- coding: utf-8 -*-
"""人员 / 家庭之间往来(归档库文件版,口径同 Case Intel)。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

pytest.importorskip('pandas')

from flow_samples import simple_csv  # noqa: E402
from fac import person_flows as PF  # noqa: E402

ZS, ZS_WIFE, LS = '6222000000000000001', '6222000000000000009', '6228480000000000003'


def _lib(tmp_path, with_lisi_flow=True):
    lib = tmp_path / 'lib'
    zs = lib / '张三_110101199003078515' / '银行流水'; zs.mkdir(parents=True)
    wf = lib / '王芳' / '银行流水'; wf.mkdir(parents=True)
    ls = lib / '李四' / '银行流水'; ls.mkdir(parents=True)
    (zs / '工商银行.csv').write_bytes(simple_csv('张三', ZS, [
        ('2024-03-01', '09:00:00', '500000.00', '', '500000.00', '某公司', '1111', '货款'),
        ('2024-03-02', '10:00:00', '', '300000.00', '200000.00', '李四', LS, '借款'),          # 两边都有
        ('2024-04-05', '11:00:00', '', '5.00', '199995.00', '', '', '手续费'),
        ('2024-05-10', '14:00:00', '700000.00', '', '899995.00', '李四', LS, '还款'),           # 两边都有
        ('2024-05-11', '09:30:00', '', '650000.00', '249995.00', '某房地产公司', '3333', '购房款'),
    ]))
    (wf / '建设银行.csv').write_bytes(simple_csv('王芳', ZS_WIFE, [
        ('2024-03-20', '09:00:00', '', '200000.00', '0.00', '李四', '', '转账'),               # 只凭户名
    ]))
    if with_lisi_flow:
        (ls / '农业银行.csv').write_bytes(simple_csv('李四', LS, [
            ('2024-03-02', '10:00:05', '300000.00', '', '300000.00', '张三', ZS, '借款'),
            ('2024-05-09', '16:00:00', '800000.00', '', '1100000.00', '赵六', '5555', '回款'),
            ('2024-05-10', '14:00:01', '', '700000.00', '400000.00', '张三', ZS, '还款'),
        ]))
    return lib


def test_family_to_person_paired_and_totals(tmp_path):
    lib = _lib(tmp_path)
    r = PF.run(str(lib), ['张三_110101199003078515', '王芳'], ['李四'])
    s = r['summary']
    assert s['a2b'] == '500000.00' and s['a2b_count'] == 2          # 30 万 + 王芳 20 万
    assert s['b2a'] == '700000.00' and s['b2a_count'] == 1
    assert '甲方净收回 200,000.00 元' in s['text']
    assert r['paired'] == 2                                         # 两边都有的只算一次
    srcs = {t['amount']: t['source'] for t in r['transfers']}
    assert srcs['200000.00'] == '只见付款方流水'
    accts = {(x['from'], x['to']): x for x in r['by_account']}
    assert accts[('张三', '李四')]['from_account'].endswith(ZS)
    # 手续费不算;来源 / 去向线索
    back = next(t for t in r['transfers'] if t['dir'] == 'B2A')
    assert '赵六' in back['trace_in'] and '某房地产公司' in back['trace_out']


def test_only_one_side_has_flows_and_extra_names(tmp_path):
    lib = _lib(tmp_path, with_lisi_flow=False)
    r = PF.run(str(lib), ['张三_110101199003078515'], [], b_extra=['李四'])
    assert r['summary']['a2b'] == '300000.00' and r['summary']['b2a'] == '700000.00'
    assert all(t['source'] != '两边流水都有,已配成一笔' for t in r['transfers'])
    with pytest.raises(ValueError):
        PF.run(str(lib), ['李四'], ['李四'])


def test_date_range_and_xlsx(tmp_path):
    import openpyxl
    lib = _lib(tmp_path)
    r = PF.run(str(lib), ['张三_110101199003078515', '王芳'], ['李四'], date_from='2024-04-01')
    assert r['summary']['a2b'] == '0.00' and r['summary']['b2a'] == '700000.00'
    r = PF.run(str(lib), ['张三_110101199003078515', '王芳'], ['李四'])
    out = PF.to_xlsx(r, PF.out_path(str(lib), r))
    assert os.path.basename(out).startswith('人员往来_张三、王芳_与_李四_')
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ['汇总', '按账户', '逐笔明细', '按月', '依据流水', '说明']
    rows = list(wb['依据流水'].iter_rows(min_row=2, values_only=True))
    assert len(rows) == 5                                           # 2 笔配对(各两条)+ 王芳 1 条
    from fac.library import _TOOL_FILES
    assert os.path.basename(out).startswith(_TOOL_FILES)          # 归档库同步时当工具文件跳过


def test_resolve_side(tmp_path):
    lib = _lib(tmp_path)
    assert PF.resolve_side(str(lib), ['张三', '王芳', '6222111122223333']) == \
        (['张三_110101199003078515', '王芳'], ['6222111122223333'])


def test_cli_between(tmp_path, capsys):
    from fac.cli import main
    lib = _lib(tmp_path)
    with pytest.raises(SystemExit) as e:
        main(['--between', '张三,王芳', '李四', '-o', str(lib)])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert '甲方净收回 200,000.00 元' in out
    assert list(lib.glob('人员往来_*.xlsx'))
