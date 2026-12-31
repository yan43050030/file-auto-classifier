# -*- coding: utf-8 -*-
"""公安情报导出、微信流水、寄递、美团这类文件归到谁名下、放哪里、叫什么。数据全是编的。"""
import os
import sys

import openpyxl
import pytest

pytest.importorskip('pandas')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fac import subject as S  # noqa: E402
from fac.doctype import source_of  # noqa: E402
from fac.idcard import valid_id18  # noqa: E402
from fac.naming import shorten_name  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402

BAD = '110101198501010022'                 # 地区码、出生日期都对,校验位不对
WRONG = '110101198501018827'               # 同一个人,文件名里后几位抄错
OTHER = '110101198301010019'


def book(path, sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def run(src, out):
    box = {}
    opts = JobOptions([str(src)], str(out), Roster.from_text(''), unit_mode='category', short_names=True, extract_info=False, case_package=False, account_summary=False, tidy_flows=False)
    run_job(opts, log=lambda *_a: None, progress=lambda *_a: None, ask_password=lambda *_a: None, done_cb=box.update)
    return box


def test_loose_names():
    f = S.from_loose_name
    assert not valid_id18(BAD) and S.id_like(BAD) and not S.id_like('999999198513010022')
    assert (f(f'云搜-综合分析-王小芳-{BAD}12.xls')['name'], f(f'云搜-综合分析-王小芳-{BAD}12.xls')['code']) == ('王小芳', BAD)
    assert f(f'王小芳_{BAD}.xls')['code'] == f(f'建设银行_{BAD}_王小芳_20260101.xlsx')['code'] == BAD
    for n in ('微信-王小芳.xlsx', '王小芳微信流水.xlsx', '王小芳寄递信息.xls', '王小芳美团信息.xlsx'):
        assert f(n)['name'] == '王小芳', n
    for n in ('微信流水.xlsx', '寄递信息.xls', '王小芳和李大明微信流水说明.xlsx', '工商银行流水.xlsx', '某某局快递单.xlsx'):
        assert f(n) is None, n
    assert source_of('王小芳_1_铁路总公司票面信息.xlsx') == '铁路' and source_of('建设银行_王小芳.xlsx') == '建设银行' and source_of('说明.docx') == ''
    assert shorten_name(f'云搜-综合分析-王小芳-{BAD}12.xls', '王小芳', BAD)[0] == f'云搜_综合分析_王小芳_{BAD}.xls'


def test_one_person_one_folder(tmp_path):
    d = tmp_path / 'in' / '2.王小芳户籍信息和银行交易流水等'
    book(d / f'王小芳_{BAD}.xlsx', {'人员电子档案': [['姓名:', '王小芳']], '档案_铁路售票信息': [['姓名', '车号'], ['王小芳', 'G1']]})
    book(d / f'云搜-综合分析-王小芳-{BAD}12.xlsx', {'Sheet1': [['姓名', '性别', '综合评分'], ['李大明', '男性', 80]]})
    book(d / f'建设银行_{WRONG}_王小芳_1.xlsx', {'交易明细': [['查询账号', '交易时间', '交易金额', '交易余额'], ['6217', '2024-01-01', 1, 1]]})
    book(d / '王小芳微信流水.xlsx', {'Sheet1': [['用户ID', '用户侧账号名称', '交易时间', '交易金额', '账户余额'], ['a', '王小芳', '2024-01-01', 1, 1]]})
    book(d / '王小芳寄递信息.xlsx', {'Sheet1': [['发货人姓名', '收货人姓名', '运单号'], ['王小芳', '李大明', '1']]})
    book(d / '王小芳美团信息.xlsx', {'Sheet1': [['商家名称', '收货人', '支付账号'], ['某店', '王小芳', '1']]})
    out = tmp_path / 'out'
    res = run(tmp_path / 'in', out)
    who = f'王小芳_{BAD}'
    got = sorted(os.path.relpath(os.path.join(r, f), out / who) for r, _d, fs in os.walk(out / who) for f in fs)
    assert got == sorted([
        os.path.join('其他数据', f'【公安电子档案】王小芳_{BAD}.xlsx'), os.path.join('其他数据', f'云搜_综合分析_王小芳_{BAD}.xlsx'),
        os.path.join('其他数据', f'寄递信息_王小芳_{BAD}.xlsx'), os.path.join('其他数据', f'美团信息_王小芳_{BAD}.xlsx'),
        os.path.join('银行流水', f'建设银行_{WRONG}_1_王小芳_{BAD}.xlsx'), os.path.join('银行流水', f'微信流水_王小芳_{BAD}.xlsx')])
    assert not res['unclassified'] and any('后几位不同' in x['reason'] for x in res['doubts'])


def test_same_name_different_birthday_kept_apart():
    files = [(n, n) for n in (f'王小芳_{BAD}.xls', f'王小芳_{OTHER[:-1]}0.xls', '王小芳微信流水.xlsx')]
    s = S.Subjects(files)
    assert not s.same
    assert s.match(files[2][0], read_table=False)[0] == '王小芳'          # 两个同名的人,不猜是哪个


def dossier(d):
    """一个人的几份资料:电子档案、关系人评分、寄递、美团。"""
    book(d / f'王小芳_{BAD}.xlsx', {
        '人员电子档案': [['姓名:', '王小芳', '性别:', '女'], ['公民身份号码:', BAD, '手机号码:', '13800000001'], ['从业单位:', '某某公司', '职业:', '职员']],
        '档案_民航订票记录': [['旅客中文名', '证件号码', '承运航空公司', '航班号', '起飞机场', '到达机场', '出发日期时间', '客票状态'],
                      ['王小芳', BAD, 'CA', '1234', '甲机场', '乙机场', '2025-01-02', 'OPEN'],
                      ['王小芳', BAD, 'CA', '1299', '甲机场', '乙机场', '2025-03-02', '取消']],
        '档案_民航离港记录': [['旅客姓名', '证件号码', '航空公司', '航班号', '航班日期', '离港时间', '起飞港站', '到达航站', '旅客座位'],
                      ['王小芳', BAD, 'CA', '1234', '2025-01-02', '08:30', '甲机场', '乙机场', '12A']],
        '档案_机动车违章': [['姓名', '身份证号', '号牌号码', '违法时间', '违法地址', '违法行为', '处理机关'],
                     ['王小芳', BAD, '京A00001', '2025-02-03 10:00', '某路口', '违反禁止标线', '某支队']]})
    book(d / f'云搜-综合分析-王小芳-{BAD}12.xlsx', {'Sheet1': [
        ['被查询人姓名', '姓名', '身份证号', '综合评分', '婚姻', '同户号', '背景'],
        ['王小芳', '李大明', '110101198301010019', 38, 1, 1, ''], ['王小芳', '赵小二', '110101197001010017', 2, '', '', ''],
        ['王小芳', '钱小三', '110101197101010012', 9, '', '', '']]})
    book(d / '王小芳寄递信息.xlsx', {'Sheet1': [['发货人姓名', '发货人手机', '发货人地址', '收货人姓名', '收货人手机', '收货人地址', '运单号', '物品名称', '揽件时间', '公司名称'],
                                      ['李大明', '13900000002', '甲市某路1号', '王小芳', '13800000001', '乙市某路2号', 'SF1', '衣服', '2025-01-05', '某快递'],
                                      ['周小五', '13900000005', '甲市某路5号', '王小芳', '13800000001', '乙市某路2号', 'SF2', '书', '2025-01-06', '某快递']]})


def test_people_table_and_profile(tmp_path):
    from fac import assets as A, info_extract as IE, profile as P
    d, out = tmp_path / 'in', tmp_path / 'out'
    dossier(d)
    run(d, out)
    who = f'王小芳_{BAD}'
    items = A.collect(str(out))
    facts = A.facts_of(items)
    trips = [r for r in A.trip_rows(facts) if 'CA1234' in r[3]]
    assert len(trips) == 1 and trips[0][6:10] == ['2025-01-02 08:30', '', '12A', '已成行、已订票'] and '都有' in trips[0][10]
    assert not any(r[2] == '交通违章' for r in A.trip_rows(facts))
    assert [r[2:7] for r in A.fine_rows(facts)] == [['京A00001', '2025-02-03 10:00', '某路口', '违反禁止标线', '某支队']]
    rel = [r for r in A.relation_rows(facts) if '评分' in r[6]]
    assert [r[3] for r in rel] == ['李大明'] and {r[1] for r in rel} == {BAD}      # 没用的两个不列,证号用文件夹的
    assert facts['pool_note'][who] == (3, 1)
    assert len(A.send_rows(facts)) == 2
    b = P.briefs(items, facts)[who]
    assert b['关联人'].startswith('李大明(') and '评分 38' in b['关联人'].split('\n')[0] and '寄递' in b['关联人'].split('\n')[0]
    assert '寄递 2 单' in b['寄递外卖'] and '京A00001 交通违章 1 条' in b['出行'] and 'CA1299 甲机场→乙机场 (订票取消)' in b['出行']
    ix = P.Index(facts)
    assert '寄件人' in ix.look(who, {'counterpart': '周小五'})
    recs = IE.collect(str(out), log=lambda *_a: None)
    people = {r['name'] for r in recs}
    assert people == {'王小芳'}, people                       # 评分表里的关系人、寄件人不当成一个个登记的人员
    assert {t for t, *_x in P.sections(items, facts, who)} >= {'关联人', '行程', '交通违章', '寄递外卖'}


def fake_id(area, ymd, seq):
    from fac.idcard import valid_id18 as ok
    return next(x for x in (f'{area}{ymd}{seq:03d}{c}' for c in '0123456789X') if ok(x))


def test_big_pool_keeps_only_useful_people(tmp_path):
    """云搜名单几千人:只列疑似近亲属和在流水、寄递里也出现过的,其余只写人数,不进任何一张表。"""
    import random
    import time
    from fac import assets as A, info_extract as IE, profile as P
    me = fake_id('110101', '19850101', 2)
    d, out, who, rnd = tmp_path / 'in', tmp_path / 'out', f'王小芳_{me}', random.Random(7)
    head = ['被查询人姓名', '姓名', '身份证号', '综合评分', '婚姻', '同户号', '同住址', '铁路同乘车', '背景']
    rows = [['王小芳', '李大明', fake_id('110101', '19830101', 1), 38, 1, 1, 1, 0, ''],
            ['王小芳', '王老汉', fake_id('110101', '19580101', 1), 20, 0, 1, 1, 0, ''],
            ['王小芳', '王小宝', fake_id('110101', '20120101', 1), 19, 0, 1, 1, 0, ''],
            ['王小芳', '周小五', fake_id('320101', '19900101', 1), 2, 0, 0, 0, 1, ''],          # 寄递里有
            ['王小芳', '钱对手', fake_id('330101', '19900101', 1), 2, 0, 0, 0, 1, '']]          # 流水里有
    for i in range(4000):
        rows.append(['王小芳', '赵钱孙吴郑冯陈褚卫蒋'[i % 10] + chr(0x4e00 + i % 3000) + chr(0x5e00 + i // 10),
                     fake_id(f'{rnd.choice((13, 21, 32, 37, 44, 51))}0{rnd.randint(1, 9)}{rnd.randint(10, 29)}', f'{rnd.randint(1950, 2005)}0{rnd.randint(1, 9)}1{rnd.randint(0, 9)}', i % 999),
                     2, 0, 0, 0, 1, ''])
    book(d / f'云搜-综合分析-王小芳-{me}.xlsx', {'Sheet1': [head] + rows})
    book(d / '王小芳寄递信息.xlsx', {'Sheet1': [['发货人姓名', '发货人手机', '发货人地址', '收货人姓名', '收货人手机', '收货人地址', '运单号', '物品名称', '揽件时间'],
                                      ['周小五', '13900000005', '甲市某路5号', '王小芳', '13800000001', '乙市某路2号', 'SF2', '书', '2025-01-06']]})
    book(d / f'建设银行交易流水_王小芳_{me}.xlsx', {'交易流水': [['本方账号', '借贷标志', '交易金额', '交易余额', '交易时间', '交易对方名称', '交易对方账号'],
                                             ['6217000000000000019', '进', '100', '100', '20240101100000', '钱对手', '6217000000000000027'],
                                             ['6217000000000000019', '出', '30', '70', '20240102100000', '某超市', '6217000000000000035']]})
    run(d, out)
    t = time.time()
    said = []
    IE.run(str(out), log=said.append)
    assert time.time() - t < 60
    wb = openpyxl.load_workbook(out / '人员信息表_软件生成.xlsx')
    rel = [[str(c or '') for c in r] for r in wb['关联人'].iter_rows(min_row=2, values_only=True)]
    pool = [r for r in rel if '评分' in r[6]]
    assert [r[3] for r in pool][:3] and {r[3] for r in pool} == {'李大明', '王老汉', '王小宝', '周小五', '钱对手'}, [r[3] for r in pool][:20]
    by = {r[3]: r for r in pool}
    assert '疑似配偶' in by['李大明'][2] and '父母辈' in by['王老汉'][2] and '子女辈' in by['王小宝'][2]
    assert '依据' in by['王老汉'][6] and '寄递' in by['周小五'][6] and '流水对手(仅同名,待核实)' in by['钱对手'][6]
    tip = next(r[0] for r in rel if '名单共' in r[0])
    assert '名单共 4005 人' in tip and '的 5 人,其余 4000 人' in tip and any('名单共 4005 人' in x for x in said)
    assert wb['按人汇总'].max_row < 12 and wb['逐条明细'].max_row < 12
    items = A.collect(str(out))
    facts = A.facts_of(items)
    ix = P.Index(facts)
    assert '云搜关系人名单里有同名的' in ix.look(who, {'counterpart': rows[50][1]}) and ix.look(who, {'counterpart': '某超市'}) == ''
    assert sum(len(r) for _t, _h, r in P.sections(items, facts, who)) < 50
    # 整份名单照样逐行进数据包,给 Case Intel 存成底册
    assert sum(1 for r in A.csv_rows(items) if r[2] == '关系人评分') == 4005


def test_header_words_are_not_people():
    from fac.claim import _good_name
    assert _good_name('性别') == '' and _good_name('王小芳') == '王小芳'


def test_card_number_is_not_a_holder_name(tmp_path):
    from fac.accounts import summarize
    p, card = tmp_path / '光大银行交易流水.xlsx', '6226620000000000019'
    book(p, {'交易流水': [['查询对象名称', '本方账号', '本方卡号', '借贷标志', '交易金额', '交易余额', '交易时间', '交易对方名称'],
                      [card, card, card, '进', '100', '100', '20240101100000', '李大明'], [card, card, card, '出', '30', '70', '20240102100000', '李大明']]})
    accts = summarize([str(p)], who_name='王小芳')['accounts']
    assert [(a['name'], a['bank']) for a in accts] == [('王小芳', '光大银行')]
