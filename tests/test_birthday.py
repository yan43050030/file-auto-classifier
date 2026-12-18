# -*- coding: utf-8 -*-
"""粗筛第 5 类「生日转账」:本人(及家属)生日收个人、对方生日转个人;阳历 / 阴历、窗口边界、家属排除、证件号校验。

数据全是编的。张三 1990-03-07 出生(阴历二月十一,2024 年是 3 月 20 日)。
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fac import accounts, suspicious

ZS = '110101199003078515'            # 张三:1990-03-07
CP18 = '320102198512120014'          # 对方:1985-12-12
CP15 = '110101851212001'             # 15 位老号码:1985-12-12
BAD = '320102198512120015'           # 校验位不对

HEAD = '户名,账号,交易日期,交易时间,收入金额,支出金额,余额,对方户名,对方账号,对方证件号,摘要\n'


def _csv(rows):
    bal, lines = 100000.0, [HEAD]
    for d, inc, exp, cp, acct, cid in rows:
        bal += float(inc or 0) - float(exp or 0)
        lines.append(f'张三,6222111122223333,{d},10:00:00,{inc},{exp},{bal:.2f},{cp},{acct},{cid},转账\n')
    return ''.join(lines).encode('utf-8')


ROWS = [
    ('2024-03-05', '5000.00', '', '李四', '6222000000000001', ''),      # 阳历生日前 2 天:列
    ('2024-03-03', '5000.00', '', '吴五', '6222000000000002', ''),      # 前 4 天:不列
    ('2024-03-20', '3000.00', '', '郑六', '6222000000000003', ''),      # 阴历生日当天:列
    ('2024-03-07', '1000.00', '', '冯七', '6222000000000004', ''),      # 不到 2000:不列
    ('2024-03-07', '60000.00', '', '王芳', '6222000000000005', ''),     # 家属(有户籍表时排除)
    ('2024-03-07', '8000.00', '', '某某有限公司', '1234567890', ''),     # 单位:不列
    ('2024-12-10', '', '6000.00', '赵八', '6222000000000006', CP18),   # 对方生日前 2 天:列
    ('2024-12-12', '', '3000.00', '钱九', '6222000000000007', CP15),   # 15 位:列,标待核
    ('2024-12-12', '', '3000.00', '孙十', '6222000000000008', BAD),    # 证件号校验不过:不列
    ('2024-12-12', '', '3000.00', '周一', '6222000000000009', ''),     # 没有对方证件号:不列
]


def _person(tmp_path, family_table=False):
    d = tmp_path / f'张三_{ZS}'
    (d / '银行流水').mkdir(parents=True)
    (d / '银行流水' / '【工商银行】流水.csv').write_bytes(_csv(ROWS))
    if family_table:
        (d / '其他数据').mkdir()
        (d / '其他数据' / '【公安】户籍信息.csv').write_bytes(
            ('姓名,公民身份号码,与户主关系,住址\n张三,%s,户主,某市某路1号\n王芳,,配偶,某市某路1号\n' % ZS).encode('utf-8'))
    return d


def _bday(r):
    return {x['counterpart']: x['why'] for x in r['suspicious'] if x['kind'] == '生日转账'}


def test_birthday_without_family_table(tmp_path):
    d = _person(tmp_path)
    r = accounts.summarize(accounts.flow_files(str(d / '银行流水')), who_name='张三', person_dir=str(d))
    got = _bday(r)
    assert set(got) == {'李四', '郑六', '王芳', '赵八', '钱九'}, got
    assert '本人张三阳历生日前 2 天' in got['李四'] and '关系未核' in got['李四']
    assert '阴历生日（二月十一）当天' in got['郑六']
    assert '大额' in got['王芳']
    assert '1985-12-12 出生' in got['赵八'] and '前 2 天' in got['赵八']
    assert '15 位,待核' in got['钱九']
    assert r['suspicious_counts']['生日转账'] == 5


def test_birthday_family_excluded(tmp_path):
    d = _person(tmp_path, family_table=True)
    r = accounts.summarize(accounts.flow_files(str(d / '银行流水')), who_name='张三', person_dir=str(d))
    got = _bday(r)
    assert '王芳' not in got and '李四' in got
    assert '关系未核' not in got['李四']


def test_birthday_window_and_threshold_configurable(tmp_path):
    d = _person(tmp_path)
    rl = {**suspicious.DEFAULTS, 'birthday_before': 4, 'birthday': 6000}
    from fac import parse_cache
    p = parse_cache.parse_flow('流水.csv', _csv(ROWS))
    rows, counts = suspicious.screen([p], ['6222111122223333'], ['张三'], rl=rl,
                                     births=suspicious.birth_list([ZS], '本人张三'), family=None)
    names = {x['counterpart'] for x in rows if x['kind'] == '生日转账'}
    assert names == {'王芳', '赵八'}                   # 门槛 6000:李四、郑六、钱九不够;吴五前 4 天但只有 5000
    rl['birthday'] = 2000
    rows, _ = suspicious.screen([p], ['6222111122223333'], ['张三'], rl=rl,
                                births=suspicious.birth_list([ZS], '本人张三'), family=None)
    assert '吴五' in {x['counterpart'] for x in rows if x['kind'] == '生日转账'}   # 前 4 天放进来了


def test_no_births_no_crash(tmp_path):
    from fac import parse_cache
    p = parse_cache.parse_flow('流水.csv', _csv(ROWS))
    rows, counts = suspicious.screen([p], [], ['张三'])
    assert {x['counterpart'] for x in rows if x['kind'] == '生日转账'} == {'赵八', '钱九'}   # 只剩付方方向
    assert 'birthday' in suspicious.rules() and '生日' in suspicious.rules_text()
