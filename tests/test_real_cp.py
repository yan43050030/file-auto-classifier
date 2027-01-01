# -*- coding: utf-8 -*-
"""银联、支付宝、财付通后面的实际对手单独认出来,不当成同一个大对手。数据全部编造。"""
from decimal import Decimal

from fac import flow_book as FB
from fac import flow_tags as FT
from fac import pivot


def rec(cp, memo, amt, acct='', day='2026-03-01', who='甲', **raw):
    r = {'tx_date': day, 'tx_time': '10:00:00', 'amount': Decimal(amt), 'own_account': '62220000' + str(ord(who)),
         'counterpart': cp, 'counterpart_account': acct, 'remark': memo, 'raw': raw}
    return r


def annotated(rs, holders=('甲某',)):
    return FT.annotate([dict(FT.of_record(r), file='a.xlsx', row=2, balance=None) for r in rs], (), holders)


def test_platform_is_not_one_big_counterpart():
    recs = annotated([
        rec('财付通', '微信转账-孙七', '-100', '243300133'),
        rec('中国银联', '消费', '-200', 备注='消费；某某大药房连锁有限公司'),
        rec('支付宝', '快捷支付', '-300'),
        rec('孙七', '还款', '50', '6217000000001234567'),
    ])
    assert [x['counterpart'] for x in recs] == ['财付通', '中国银联', '支付宝', '孙七']      # 原来的不改
    assert [x['cptype'] for x in recs][:3] == [FT.PAY] * 3
    assert recs[0]['real'] == '孙七（经财付通（微信））'
    assert recs[1]['real_name'] == '某某大药房连锁有限公司' and recs[1]['real_type'] == FT.SHOP
    assert recs[2]['real'] == '经支付宝，商户不明' and not recs[2]['real_name']
    assert recs[3]['real'] == ''
    rows = {r[0]: r for r in FT.by_counterpart(recs)}
    assert set(rows) == {'孙七', '某某大药房连锁有限公司', '经支付宝，商户不明'}
    assert rows['孙七'][3] == 50 and rows['孙七'][5] == 100
    assert rows['孙七'][10] == '6217000000001234567'                 # 平台的账号不算他的


def test_scan_pay_to_shop_and_own_wallet():
    x, y, z = annotated([rec('李小红', '扫二维码付款-给某某小吃店', '-20'), rec('财付通', '转账给赵一', '-20'),
                         rec('李小红', '扫二维码付款-给某某小吃店', '20')], holders=('赵一',))
    assert x['real_name'] == '某某小吃店' and x['cptype'] == FT.PERSON
    assert y['real_name'] == '' and y['real_type'] == FT.SELF           # 转到自己的钱包
    assert z['real'] == ''                                           # 收进来的不算付给店铺


def test_common_counterparts_skip_platforms():
    c = FB.Common()
    for who in ('甲', '乙'):
        recs = annotated([rec('支付宝', '快捷支付', '-300', '2088', who=who), rec('财付通', '转账给孙七', '-100', '2433', who=who)], ())
        c.add(who, {'name': who, 'records': recs, 'accounts': []})
    top, _det = c.rows()
    assert [r[0] for r in top] == ['孙七'] and top[0][1] == FT.PERSON
    assert '2433' not in top[0][13]


def test_cash_is_really_cash():
    got = [x['cash'] for x in annotated([
        rec('', '现金支取', '-100'), rec('', '转账支取', '-100'), rec('', '非现金', '-100'), rec('王五', '现金', '-100'),
        rec('甲某', '现金', '-100'), rec('', '现金存入', '100'), rec('王五', 'ATM取款', '-100', '6217000000001234567')])]
    assert got == ['取现', '', '', '', '取现', '存现', '']


def test_total_sheet_keeps_original_and_adds_column():
    x = dict(annotated([rec('财付通', '转账给孙七', '-100')])[0], person='甲', holder='甲', bank='某银行')
    row = dict(zip(FB._FIELDS, FB._row(x)))
    assert row['对方户名'] == '财付通' and row['实际对手'].startswith('孙七')
    assert '实际对手' in FB.HEAD and len(FB.HEAD) == len(FB._FIELDS)


def test_seen_looks_up_real_person():
    class Index:
        def look(self, folder, x):
            return '查了' + x['counterpart']
    a, b, c = annotated([rec('财付通', '转账给孙七', '-100'), rec('支付宝', '快捷支付', '-1'), rec('孙七', '还款', '5')])
    assert [FT.seen(Index(), '甲', x) for x in (a, b, c)] == ['查了孙七', '', '查了孙七']


def test_pivot_label():
    class Res:
        meta = {}
        records = [rec('财付通', '转账给孙七', '-100'), rec('支付宝', '快捷支付', '-1')]
    for r in Res.records:
        r['row_no'] = 2
    rows = pivot.rows_from_records(Res())
    assert [r[10] for r in rows] == ['孙七', '经支付宝，商户不明'] and [r[11] for r in rows] == ['财付通', '支付宝']
