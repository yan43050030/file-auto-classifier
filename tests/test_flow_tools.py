# -*- coding: utf-8 -*-
"""看流水的工具:提示标记、概览、流水总表、几个人一起看、共同对手、资料对照。数据全是编的。"""
import csv
import io
import json
import os
import sys
from decimal import Decimal

import openpyxl
import pytest

pytest.importorskip('pandas')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fac import accounts as A  # noqa: E402
from fac import export_pkg, flow_book as FB, flow_tags as FT, flow_view as FV, profile  # noqa: E402
from fac.library import LEDGER_NAME, Library, parse_folder  # noqa: E402

HEAD = ['本方户名', '本方账号', '交易时间', '借贷标志', '交易金额', '账户余额', '对方户名', '对方账号', '摘要']
WIFE, HUSB, CARD2 = '6222020200011112222', '6217000010022223333', '6228480402564890018'


def book(rows):
    wb = openpyxl.Workbook()
    for r in [HEAD] + rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def person(lib, folder, rows, name='工商银行流水.xlsx'):
    d = lib / folder / '银行流水'
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(book(rows))
    return d


def make_lib(tmp_path):
    lib = tmp_path / 'lib'
    lib.mkdir()
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    person(lib, '王小芳_110101198501010021', [
        ['王小芳', WIFE, '2024-01-05 09:00:00', '贷', '80000.00', '90000.00', '某贸易公司', '1202020209000099999', '货款'],
        ['王小芳', WIFE, '2024-01-05 10:00:00', '借', '78000.00', '12000.00', '李大明', HUSB, '转账'],
        ['王小芳', WIFE, '2024-02-06 23:30:10', '借', '3000.00', '9000.00', '赵中介', '6222000011112222333', '好处'],
        ['王小芳', WIFE, '2024-02-07 12:00:00', '借', '500.00', '8500.00', '财付通', '243300133', '微信支付'],
        ['王小芳', WIFE, '2024-02-08 12:00:00', '借', '600.00', '7900.00', '李大明', '6222999988887777666', '生活费']])
    person(lib, '李大明_110101198301010019', [
        ['李大明', HUSB, '2024-01-05 10:00:00', '贷', '78000.00', '79000.00', '王小芳', WIFE, '转账'],
        ['李大明', HUSB, '2024-01-20 10:00:00', '借', '20000.00', '59000.00', '赵中介', '6222000011112222333', '咨询费'],
        ['李大明', CARD2, '2024-03-01 11:00:00', '贷', '1000.00', '1000.00', '某贸易公司', '1202020209000099999', '工资']])
    return lib


@pytest.fixture
def lib(tmp_path):
    return make_lib(tmp_path)


def test_period_band_and_type():
    assert FT.period('00:00:00') == FT.period('') == '未写时间'
    assert FT.period('23:00:00') == FT.period('05:59:59') == FT.PERIODS[0] and FT.period('06:00:00') == FT.PERIODS[1]
    assert FT.band(Decimal('999.99')) == '1千以下' and FT.band(Decimal(50000)) == '5万-10万' and FT.band(Decimal(10**7)) == '100万以上'
    t = FT.cp_type
    assert t('张三', '', '') == '个人' and t('某某有限公司', '', '') == '单位' and t('财付通', '1', '') == '支付平台'
    assert t('', '', '结息') == '银行内部' and t('', '6222', '转账') == '只有账号' and t('', '', '转账') == '未写对方'
    assert t('张三', '', '', holders={'张三'}) == '本人账户'


def test_tidy_page_side_and_tips(lib):
    d = lib / '王小芳_110101198501010021' / '银行流水'
    A.build(str(d.parent), summary=True, tidy=True, log=lambda *_a: None)
    wb = openpyxl.load_workbook(d / '工商银行流水_软件整理.xlsx')
    ws = wb['整理后流水']
    head = [c.value for c in ws[1]]
    col = lambda t: [r[head.index(t)] for r in ws.iter_rows(min_row=2, values_only=True)]     # noqa: E731
    assert col(FT.SIDE) == ['收', '付', '付', '付', '付']
    assert col(FT.TIPS)[0] == '大额、整万、当天大额进出' and col(FT.TIPS)[2] == '深夜' and not col(FT.TIPS)[3]
    assert len(ws.conditional_formatting) >= 2
    ov = wb['透视表-概览']
    text = ' '.join(str(c.value) for r in ov.iter_rows() for c in r if c.value is not None)
    assert '按月收支' in text and '赵中介' in text and ov._charts
    data = list(wb['透视数据'].iter_rows(values_only=True))
    assert {'对手类型', '时段', '金额档', '提示'} <= set(data[0])
    # 再读一遍:生成的页都不当流水
    assert A.summarize(A.flow_files(str(d)))['total']['count'] == 5
    s = openpyxl.load_workbook(d / '账户汇总_王小芳_软件生成.xlsx')
    assert [r[1] for r in s['按月收支'].iter_rows(min_row=2, max_row=3, values_only=True)] == ['2024-01', '2024-02']
    assert s['对手合计']['A2'].value in ('某贸易公司', '李大明')


def test_group_inner_transfers_and_cards(lib):
    g = {'name': '一家', 'members': [{'folder': '王小芳_110101198501010021', 'accounts': []},
                                    {'folder': '李大明_110101198301010019', 'accounts': [HUSB]}]}
    path, got = FB.write_group(str(lib), g)
    recs = got['records']
    assert len(recs) == 7                                      # 李大明只选了一张卡
    inner = [x for x in recs if x.get('inner')]
    assert len(inner) == 2 and all(FT.GROUP in x['tags'] for x in inner)
    (_c, n, i, o, sn, si, so, _ri, _ro), = FB.totals(recs)
    assert (n, i, o, sn, si, so) == (7, Decimal(80000), Decimal(24100), 2, Decimal(78000), Decimal(78000))
    other = next(x for x in recs if x['amount'] == -600)       # 转给李大明没选的卡:照常算支出,提醒一句
    assert '组内人员的其他账户' in other['tags'] and FT.outside(other)
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ['流水总表说明', '包含的账户', '流水总表', '按月收支', '对手合计']
    ws = wb['流水总表']
    assert [c.value for c in ws[1]] == FB.HEAD and ws.max_row == 8 and ws['A2'].value == '王小芳'
    at = os.stat(path).st_mtime_ns
    assert FB.write_group(str(lib), g)[0] == path and os.stat(path).st_mtime_ns == at     # 没变化不重写


def test_same_account_in_two_folders_counted_once(lib):
    person(lib, '赵代持_110101199001012336', [
        ['李大明', CARD2, '2024-03-01 11:00:00', '贷', '1000.00', '1000.00', '某贸易公司', '1202020209000099999', '工资'],
        ['李大明', CARD2, '2024-03-02 11:00:00', '借', '10.00', '990.00', '某超市', '', '消费']])
    ms = [(f, FV.load_person(str(lib / f)), None) for f in ('李大明_110101198301010019', '赵代持_110101199001012336')]
    assert len(FB.merge(ms)['records']) == 4


def test_groups_saved_renamed_and_dropped(lib):
    root = str(lib)
    assert FB.load_groups(root) == []
    FB.put_group(root, '一家/人', [{'folder': '王小芳', 'accounts': []}])
    assert FB.write_groups(root) == 1 and os.path.isfile(lib / '流水总表_一家_人_软件生成.xlsx')      # 只有姓名也找得到
    os.rename(lib / '王小芳_110101198501010021', lib / '重点_王小芳_110101198501010021')
    FB.put_group(root, '改名', [{'folder': '王小芳_110101198501010021', 'accounts': [WIFE]}])
    assert FB._find_folder(root, '王小芳_110101198501010021') == '重点_王小芳_110101198501010021'
    FB.drop_group(root, '一家/人')
    assert [g['name'] for g in FB.load_groups(root)] == ['改名'] and not os.path.exists(lib / '流水总表_一家_人_软件生成.xlsx')
    (lib / '软件记录' / FB.GROUPS).write_text('坏了', encoding='utf-8')
    assert FB.load_groups(root) == []


def test_package_books_and_common(lib):
    root = str(lib)
    FB.put_group(root, '夫妻', [{'folder': '王小芳_110101198501010021', 'accounts': []},
                              {'folder': '李大明_110101198301010019', 'accounts': [HUSB]}])
    res = export_pkg.export(root, log=lambda *_a: None)
    assert (lib / '王小芳_110101198501010021' / '银行流水' / '流水总表_王小芳_软件生成.xlsx').is_file() and (lib / '流水总表_夫妻_软件生成.xlsx').is_file()
    ws = openpyxl.load_workbook(lib / '共同对手_软件生成.xlsx')['共同对手']
    rows = {r[0]: r for r in ws.iter_rows(min_row=2, values_only=True) if r[0]}
    assert rows['赵中介'][1:4] == ('个人', 2, '李大明、王小芳') and rows['赵中介'][5] == '有相同账号'
    assert '财付通' not in rows and rows['某贸易公司'][2] == 2
    got = list(csv.reader(open(os.path.join(res['out'], '流水组合.csv'), encoding='utf-8-sig')))
    assert got == [FB.GROUP_HEAD, ['夫妻', '王小芳_110101198501010021', '', ''],
                   ['夫妻', '李大明_110101198301010019', *next(r[1:] for r in got[2:] if HUSB in r)[1:]]]
    man = json.load(open(os.path.join(res['out'], 'manifest.json'), encoding='utf-8'))
    assert man['columns']['流水组合.csv'] == FB.GROUP_HEAD and man['files']['交易.csv'] == 8
    # 生成的表不当流水、不当手动放进来的材料
    assert export_pkg.export(root, log=lambda *_a: None)['transactions'] == 8
    from fac import checkup
    assert not {i['key']: i['n'] for i in checkup.inspect(root)['items'] if i['n']}.get('loose')
    # 导到别处:不在归档库里写东西
    os.remove(lib / '共同对手_软件生成.xlsx')
    export_pkg.export(root, out_dir=str(lib.parent / '别处'), log=lambda *_a: None)
    assert not (lib / '共同对手_软件生成.xlsx').exists()


def test_masked_id_folder():
    m = '110101********0021'
    assert parse_folder(f'王小芳_{m}') == ('王小芳', m) and parse_folder('王小芳_2024') == ('王小芳_2024', '')


def test_masked_ids_of_two_people_not_merged(tmp_path):
    # 「*」落盘时换成「_」,Windows 不允许「*」
    (tmp_path / '王小芳_110101________0021').mkdir()
    lib = Library(str(tmp_path))
    assert lib.resolve('李小红_110101********0021') != '王小芳_110101________0021'
    assert lib.resolve('王小芳_110101********0021') == '王小芳_110101________0021'
    for n in ('王小芳_110101________0021', '王小芳_110101********0021'):
        assert parse_folder(n) == ('王小芳', '110101********0021')
    assert parse_folder('王xx_1101011990010XXXXX') == ('王xx', '1101011990010XXXXX')
    assert parse_folder('张三_20240101') == ('张三_20240101', '')


def test_profile_index_and_briefs():
    facts = {'assets': [], 'limits': [], 'trips': [], 'info': [], 'relations': [
        {'person': '王小芳_1', 'name': '王小芳', 'id_no': '1', 'relation': '同行人', 'other': '赵中介', 'other_id': '', 'phone': '13800000001',
         'note': '', 'type': '铁路同行人', 'file': 'a', 'sheet': 's', 'row': 2}]}
    ix = profile.Index(facts, [('李大明_2', '李大明')])
    assert '同行人' in ix.look('王小芳_1', {'counterpart': '赵中介'})
    assert '同名' in ix.look('王小芳_1', {'counterpart': '李大明'}) and ix.look('李大明_2', {'counterpart': '李大明'}) == ''
    assert '同行人' in ix.look('别人', {'counterpart': '', '_src': {'counterpart_phone': '13800000001'}})
    assert ix.look('王小芳_1', {'counterpart': '某超市'}) == ''


def test_big_book_split_by_year(monkeypatch):
    monkeypatch.setattr(FB, 'PER_SHEET', 3)
    rows = [[f'{y}-01-01'] for y in (2022, 2022, 2023, 2023, 2023)]
    assert [(t, len(r)) for t, r in FB._pages(rows)] == [('流水总表-2022', 2), ('流水总表-2023', 3)]
    assert FB._pages(rows[:3])[0][0] == '流水总表'


def test_counterpart_type_masked_names_and_shops():
    t = FT.cp_type
    for n in ('张*', '李xx', '王x伟', '孙xxxxxxxx', '赵某某'):
        assert t(n, '', '') == '个人', n
    assert t('余额宝', '', '') == '支付平台'
    for n in ('3-某某咖啡', '某某宠物医院', '某某水果店', '某某县财政局工资专户'):
        assert t(n, '', '') == '单位', n


def _rec(d, amount, balance):
    return {'date': d, 'amount': Decimal(amount), 'balance': balance}


def test_balance_gaps_by_day():
    from fac.leads import gaps
    ok = [_rec('2024-01-01', 100, '100'), _rec('2024-01-02', -30, '70'), _rec('2024-01-05', 5, '75')]
    assert gaps(ok) == []
    # 同一天里先后写乱了,不算接不上
    assert gaps([ok[0], _rec('2024-01-02', 10, '80'), _rec('2024-01-02', -30, '70'), ok[2]]) == []
    # 1 月 2 日收尾 70,1 月 5 日却从 270 开始:中间少了一笔 200
    assert gaps(ok[:2] + [_rec('2024-01-05', 5, '275')]) == [('2024-01-02', Decimal(70), '2024-01-05', Decimal(270))]
    assert gaps([ok[0], _rec('2024-01-02', 1, None)]) is None
    bad = [_rec(f'2024-01-{i:02d}', 1, str(i * 1000)) for i in range(1, 12)]
    assert gaps(bad) is None                    # 余额列不可靠,不逐条报


def test_leads_workbook(lib):
    d = lib / '王小芳_110101198501010021' / '银行流水'
    # 转给写着本人姓名、但没有流水的账号;另一个账户两笔之间余额断开
    (d / '建设银行流水.xlsx').write_bytes(book([
        ['王小芳', '6217001112223334445', '2024-06-01 09:00:00', '贷', '500.00', '500.00', '某贸易公司', '1202020209000099999', '货款'],
        ['王小芳', '6217001112223334445', '2024-06-03 09:00:00', '借', '100.00', '400.00', '王小芳', '6230520001112223334', '转账'],
        ['王小芳', '6217001112223334445', '2024-06-09 09:00:00', '借', '100.00', '900.00', '某超市', '', '消费']]))
    export_pkg.export(str(lib), log=lambda *_a: None)
    wb = openpyxl.load_workbook(lib / '补充调取线索_软件生成.xlsx')
    assert wb.sheetnames == ['可能没调取的账户', '余额接不上', '起止时间不齐']
    rows = list(wb['可能没调取的账户'].iter_rows(min_row=2, values_only=True))
    hit = [r for r in rows if r[1] == '6230520001112223334']
    assert len(hit) == 1 and hit[0][3] == '本人互转' and hit[0][4] == 1 and hit[0][6] == 100
    assert not any(r[1] == '6217001112223334445' for r in rows)
    gap = [r for r in wb['余额接不上'].iter_rows(min_row=2, values_only=True) if r[3] == '2024-06-03']
    assert len(gap) == 1 and (gap[0][4], gap[0][6], gap[0][7]) == (400, 1000, 600)


def test_prompt_lines_are_not_people(tmp_path):
    from fac import info_extract as IE
    d = tmp_path / '王小芳_110101198501010021' / '其他数据'
    d.mkdir(parents=True)
    wb = openpyxl.Workbook()
    for r in (['姓名', '证件号码', '工作单位', '联系电话'], ['王小芳', '110101198501010021', '某学校', '13800000001'],
              ['配偶信息正处在异议处理期。', '', '某公司', '13800000002'], ['数据发生机构名称', '', '某银行', '13800000003']):
        wb.active.append(r)
    wb.save(d / '个人信息.xlsx')
    recs = IE.collect(str(tmp_path), log=lambda *_a: None)
    assert [r['name'] for r in recs] == ['王小芳']
