# -*- coding: utf-8 -*-
"""账户汇总「可疑交易」页:粗筛大额存取现、和不常往来个人的大额转账、节日前后给个人的转账。"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import openpyxl

from flow_samples import simple_csv, wealth_csv
from fac import accounts


def _rows():
    bal = 1_000_000.0
    out = []

    def tx(d, t, inc, exp, cp, acct, memo):
        nonlocal bal
        bal += float(inc or 0) - float(exp or 0)
        out.append((d, t, inc, exp, f'{bal:.2f}', cp, acct, memo))
    tx('2024-03-01', '09:00:00', '', '80000.00', '', '', 'ATM取现')            # 大额取现
    tx('2024-03-02', '09:00:00', '60000.00', '', '', '', '现金存入')            # 大额存现
    tx('2024-03-03', '09:00:00', '', '3000.00', '', '', 'ATM取现')             # 小额取现:不列
    tx('2024-04-01', '10:00:00', '', '100000.00', '赵六', '6222000011112222', '转账')   # 不常往来个人
    tx('2024-04-02', '10:00:00', '', '200000.00', '某某建筑工程有限公司', '1234567890', '货款')  # 单位:不列
    for i in range(5):                                                          # 常往来个人:不列
        tx(f'2024-05-0{i + 1}', '10:00:00', '', '60000.00', '钱七', '6222000033334444', '转账')
    tx('2024-02-01', '10:00:00', '', '8888.00', '孙八', '6222000055556666', '转账')      # 春节(2024-02-10)前
    tx('2024-05-20', '10:00:00', '', '520.00', '周九', '6222000077778888', '转账')       # 5·20 金额
    tx('2024-06-01', '10:00:00', '', '500000.00', '', '', '购买理财产品')         # 理财:不列
    tx('2024-06-02', '10:00:00', '', '70000.00', '张三', '6222999988887777', '转本人')  # 本人另一张卡:不列
    return out


def test_screen_and_sheet(tmp_path):
    flow = tmp_path / '张三_110' / '银行流水'
    flow.mkdir(parents=True)
    (flow / '工商银行流水.csv').write_bytes(simple_csv('张三', '6222111122223333', _rows()))
    (flow / '建设银行流水.csv').write_bytes(simple_csv('张三', '6222999988887777', [
        ('2024-06-02', '10:00:00', '70000.00', '', '70000.00', '张三', '6222111122223333', '转入')]))
    (flow / '理财卡.csv').write_bytes(wealth_csv())     # 王五的理财往返:不列
    r = accounts.summarize(sorted(str(p) for p in flow.iterdir()), who_name='张三')
    c = r['suspicious_counts']
    assert c == {'大额存取现': 2, '和不常往来个人的大额转账': 1, '节日前后给个人的转账': 2, '大额消费(房产、车辆等)': 0,
                 '生日转账': 0}, c
    whys = {x['counterpart'] or x['why']: x['why'] for x in r['suspicious']}
    assert '赵六' in whys and '只往来 1 笔' in whys['赵六']
    assert '春节前（2024-02-10）' in whys['孙八'] and '8888（吉利数）' in whys['孙八']
    assert '5·20' in whys['周九']
    for bad in ('钱七', '某某建筑工程有限公司', '张三', '某某投资管理有限公司'):
        assert bad not in whys

    out = tmp_path / '汇总.xlsx'
    accounts.write_xlsx(r, str(out), who='张三')
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames[:2] == ['账户汇总', '可疑交易']
    ws = wb['可疑交易']
    assert '粗筛出 5 笔' in ws['A1'].value
    kinds = [ws.cell(i, 1).value for i in range(6, ws.max_row + 1) if ws.cell(i, 1).value]
    assert kinds.count('大额存取现') == 2
    assert any('可疑交易粗筛:5 笔' in str(c.value or '') for c in wb['账户汇总']['A'])


def test_no_hits_still_writes_page(tmp_path):
    flow = tmp_path / 'p' / '银行流水'
    flow.mkdir(parents=True)
    (flow / 'a.csv').write_bytes(simple_csv('李四', '6222000000000001', [
        ('2024-07-01', '10:00:00', '100.00', '', '100.00', '某超市', '1', '消费退款')]))
    r = accounts.summarize([str(flow / 'a.csv')], who_name='李四')
    assert sum(r['suspicious_counts'].values()) == 0
    out = tmp_path / 'x.xlsx'
    accounts.write_xlsx(r, str(out))
    ws = openpyxl.load_workbook(out)['可疑交易']
    assert ws.cell(6, 1).value == '没有符合条件的交易。'


def _rows2():
    bal = 2_000_000.0
    out = []

    def tx(d, t, inc, exp, cp, acct, memo):
        nonlocal bal
        bal += float(inc or 0) - float(exp or 0)
        out.append((d, t, inc, exp, f'{bal:.2f}', cp, acct, memo))
    tx('2024-03-01', '09:00:00', '', '600000.00', '某某房地产开发有限公司', '1100223344', '购房款')   # 大额消费:房产
    tx('2024-03-02', '09:00:00', '', '300000.00', '某某汽车销售服务有限公司', '1100556677', '车款')  # 大额消费:车辆
    tx('2024-03-03', '09:00:00', '', '300000.00', '某某建筑工程有限公司', '1100889900', '货款')     # 普通单位:不列
    tx('2024-03-04', '09:00:00', '', '80000.00', '吴十', '6222000099990000', 'ATM转账')          # ATM 转账给个人:照常查
    # 钱七:有时只写户名、有时只写账号,合起来 4 笔 → 常往来,不列
    tx('2024-04-01', '10:00:00', '', '60000.00', '钱七', '6222000033334444', '转账')
    tx('2024-04-02', '10:00:00', '', '60000.00', '', '6222000033334444', '转账')
    tx('2024-04-03', '10:00:00', '', '60000.00', '钱七', '', '转账')
    tx('2024-04-04', '10:00:00', '', '60000.00', '', '6222000033334444', '转账')
    return out


def test_consume_atm_transfer_and_identity(tmp_path):
    flow = tmp_path / '张三_110' / '银行流水'
    flow.mkdir(parents=True)
    (flow / 'a.csv').write_bytes(simple_csv('张三', '6222111122223333', _rows2()))
    r = accounts.summarize([str(flow / 'a.csv')], who_name='张三')
    c = r['suspicious_counts']
    assert c['大额消费(房产、车辆等)'] == 2, c
    whys = {x['counterpart']: x['why'] for x in r['suspicious']}
    assert '房产类' in whys['某某房地产开发有限公司'] and '车辆类' in whys['某某汽车销售服务有限公司']
    assert '某某建筑工程有限公司' not in whys
    assert '吴十' in whys and c['大额存取现'] == 0           # ATM 转账有对方账号:不是存取现
    assert '钱七' not in whys and '' not in whys             # 户名、账号合在一起数,常往来


def test_thresholds_from_settings(tmp_path, monkeypatch):
    from fac import config as conf, suspicious
    monkeypatch.setattr(conf, 'CONF_FILE', str(tmp_path / 'cfg.json'))
    conf.save_config({'sus_rules': {'big': 1000000, 'consume': 1000000, 'festival': 2000, 'rare': 3,
                                    'max_per_kind': 500}})
    assert suspicious.rules()['big'] == 1000000
    flow = tmp_path / 'p' / '银行流水'
    flow.mkdir(parents=True)
    (flow / 'a.csv').write_bytes(simple_csv('张三', '6222111122223333', _rows2()))
    r = accounts.summarize([str(flow / 'a.csv')], who_name='张三')
    assert r['suspicious_counts']['大额消费(房产、车辆等)'] == 0
    assert r['suspicious_counts']['和不常往来个人的大额转账'] == 0
    assert '100 万元以上' in suspicious.rules_text()
