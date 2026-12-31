# -*- coding: utf-8 -*-
"""协查平台统一格式(线上)的反馈:归人、拆分、补全、去币种后缀、资产信息表、案件数据包(数据全是编造的)。"""
import csv
import io
import json
import os

import openpyxl
import pytest

from fac import accounts as A
from fac import fillin as FI
from fac import subject as SB
from fac.idcard import check_digit, find_content_ids
from fac.info_extract import _kind_of
from fac.pipeline import JobOptions, run_job
from fac.roster import Roster


def pid(s):
    return s + check_digit(s)


ZS, LS = pid('11010119900101123'), pid('11010119910202456')
Z1, Z2, L1, X9 = '6222020000000000001', '1202020209900012345', '6222030000000000009', '6217000000000000777'
FLOW = ['查询对象名称', '证照号码', '本方账号', '本方卡号', '交易时间', '交易类型', '借贷标志', '交易金额', '交易余额', '交易对方名称',
        '交易对方账号', '交易对方账号开户行', '交易摘要']


def book(path, **sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for n, rows in sheets.items():
        ws = wb.create_sheet(n)
        for r in rows:
            ws.append([str(x) for x in r])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)
    return path


def tx(name, code, acct, card, day, dc, amt, bal, cp='', cpa='', cpb='', memo='转账'):
    return [name, code, acct, card, f'2024-01-{day:02d} 10:00:0{day % 10}', '转账', dc, f'{amt}.00', f'{bal}.00', cp, cpa, cpb, memo]


def go(src, out, **kw):
    logs, res = [], {}
    run_job(JobOptions([str(src)], str(out), Roster.from_text(''), unit_mode='category', account_summary=True, tidy_flows=True,
                       extract_info=True, case_package=True, **kw), log=logs.append,
            progress=lambda *a: None, ask_password=lambda n, a: None, done_cb=res.update)
    assert not [x for x in logs if 'Traceback' in str(x)], logs
    return res


def rows_of(path, sheet):
    rs = list(openpyxl.load_workbook(path)[sheet].iter_rows(values_only=True))
    return rs[0], [r for r in rs[1:] if any(v is not None for v in r)]


def table(path, sheet):
    head, rows = rows_of(path, sheet)
    return [dict(zip(head, r)) for r in rows]


def package(out, name):
    with open(os.path.join(out, '案件数据包', name), encoding='utf-8-sig') as fp:
        return list(csv.DictReader(fp))


# ---------- 文件名 ----------

@pytest.mark.parametrize('name,want', [
    (f'张三_{ZS}_某查【2021】第000001号_保险信息.xlsx', {'name': '张三', 'code': ZS}),
    ('某公司_12345678-9_某查【2021】第000001号_账户信息.xlsx', {'name': '某公司', 'number': '12345678-9'}),
    ('13800000001_某查【2021】第000001号_话单.xlsx', {'phone': '13800000001'}),
    ('商户代码_821400000000001_某查【2021】第000001号_商户信息.xlsx', {'object': '商户代码', 'name': ''}),
])
def test_subject_from_name(name, want):
    got = SB.from_name(name)
    assert {k: got[k] for k in want} == want


def test_plain_name_is_not_a_platform_name():
    assert SB.from_name('张三_流水.xlsx') is None


def test_merchant_numbers_are_not_ids():
    old = '110101900101123'
    assert not find_content_ids(f'商户号 {old} IMSI 460001234567890')
    assert find_content_ids(f'身份证号:{old}')


def test_masked_id_kind():
    assert _kind_of('张xx', '1101011990010XXXXX') == '个人'
    assert _kind_of('编造拍卖有限公司ABC(脱敏)', '12345678-9') == '单位'


# ---------- 汇总表按人拆 ----------

def test_split_by_person_keeps_every_row(tmp_path):
    a, b = '1101011990010XXXXX', '1101011990010XXXXX'          # 打码后一样的两个人,姓名不同
    rows = [tx('周xx', a, Z2, '', i, '贷', 100, i * 100) for i in range(1, 5)]
    rows += [tx('王xx', b, X9, '', i, '贷', 100, i * 100) for i in range(1, 4)]
    p = book(str(tmp_path / 'in' / '银行数据.xlsx'), Sheet1=[FLOW] + rows[:4] + [FLOW] + rows[4:])
    parts, lost = SB.split(p, str(tmp_path / 'o'))
    assert lost == 0 and len(parts) == 2
    n = {k.split('_')[0]: len([r for r in rows_of(v, 'Sheet1')[1] if r[0] != FLOW[0]]) for k, v in parts.items()}
    assert n == {'周xx': 4, '王xx': 3}


# ---------- 补全 ----------

def test_fill_levels_and_conflict():
    f = FI.Facts()
    f.add('name', X9, '别处写的', FI.CP)
    f.add('name', X9 + '_156_1', '王五', FI.OPEN)
    assert f.find('name', X9) == ('王五', '开户登记')
    f.add('name', L1, '甲', FI.CP)
    f.add('name', L1, '乙', FI.CP)
    assert f.find('name', L1) == ('', '')
    f.add('name', Z1, '张*', FI.CP)
    f.add('name', Z1, '张三', FI.CP)
    assert f.find('name', Z1)[0] == '张三'
    f.add('name', '6222****0001', '李四', FI.OPEN)
    assert f.find('name', '6222****0001') == ('', '')


@pytest.mark.parametrize('v,want', [(X9 + '_156', (X9, 'CNY')), (X9 + '_156_1', (X9, 'CNY')), (X9 + '_840', (X9, 'USD')), (X9, (X9, ''))])
def test_currency_suffix(v, want):
    assert FI.clean_acct(v) == want


@pytest.fixture(scope='module')
def lib(tmp_path_factory):
    """一批编造的协查反馈:两人银行流水 + 汇总表、保险、房产、车辆、话单、商户。"""
    t = tmp_path_factory.mktemp('tpl')
    src, out = t / '收件', t / '归档库'
    no = '某查【2021】第000001号'
    acc_head = ['查询对象名称', '证件号码', '户名', '卡号', '账号', '开户行', '账户余额', '账户状态']
    m_head = ['名称', '证件号码', '措施序号', '账号', '冻结开始日', '冻结截止日', '冻结机关']
    book(str(src / f'张三_{ZS}_{no}_银行交易流水.xlsx'),
         账户信息=[acc_head, ['张三', ZS, '张三', Z1, Z2, '工商银行编造支行', '900.00', '正常']],
         交易明细=[FLOW, tx('张三', ZS, Z2 + '_156', '', 1, '贷', 1000, 1000, '李四', L1 + '_156', '建设银行'),
               tx('张三', ZS, Z2 + '_156', Z1, 2, '借', 100, 900, '', L1 + '_156', '')],
         强制措施信息=[m_head, ['张三', ZS, '1', Z2, '2024-01-01', '2024-07-01', '编造法院']])
    book(str(src / f'李四_{LS}_{no}_银行交易流水.xlsx'),
         交易流水=[FLOW, tx('李四', LS, L1, '', 1, '借', 1000, 0, '张三', Z2, '工商银行')])
    book(str(src / f'张三_{ZS}_{no}_不动产信息.xlsx'),
         房地产权=[['名称', '证件号码', '房地坐落', '建筑面积(平方米)', '不动产权证号', '规划用途'],
               ['张三', ZS, '某市某区编造路1号', '88.50', '编不动产权第0001号', '住宅']])
    book(str(src / f'张三_{ZS}_{no}_机动车信息.xlsx'),
         Sheet1=[['号牌号码', '品牌型号', '车辆识别代号', '机动车所有人', '身份证明号码'],
                 ['京A00001', '编造牌', 'LAAAAAAAAAAAAAAA1', '张三', ZS]])
    book(str(src / f'商户代码_821400000000001_{no}_商户信息.xlsx'),
         Sheet1=[['商户代码', '商户名称', '商户通讯地址'], ['821400000000001', '编造商店', '某市某路2号']])
    return src, out, go(src, out)


def flow_of(out, who):
    d = out / who / '银行流水'
    p = next(p for p in d.glob('*.xlsx') if '银行交易流水' in p.name or '银行交易' in p.name or '信息' in p.name)
    return openpyxl.load_workbook(p)


def test_filed_by_person(lib):
    _s, out, _r = lib
    dirs = {p.name for p in out.iterdir() if p.is_dir()}
    assert {f'张三_{ZS}', f'李四_{LS}', '未分类', '案件数据包'} <= dirs
    assert not [d for d in dirs if '8214' in d]                  # 商户号不当成人


def test_only_flow_sheets_are_tidied(lib):
    wb = flow_of(lib[1], f'张三_{ZS}')
    made = [s for s in wb.sheetnames if s.startswith('整理后流水')]
    assert len(made) == 1 and {'账户信息', '交易明细', '强制措施信息'} <= set(wb.sheetnames)
    head, rows = [list(x) if i == 0 else x for i, x in enumerate(rows_of_wb(wb, made[0]))]
    r = [dict(zip(head, x)) for x in rows]
    assert not any('_156' in str(v) for x in rows for v in x)
    assert {x['本方账号'] for x in r} == {Z2} and {x['本方卡号'] for x in r} == {Z1}
    assert [x['交易对方名称'] for x in r] == ['李四', '李四']
    assert '补' in r[1]['补全说明'] and '交易对方名称' in r[1]['补全说明']
    raw = list(wb['交易明细'].iter_rows(values_only=True))
    assert raw[2][9] in (None, '') and raw[1][2].endswith('_156')      # 原工作表不动


def rows_of_wb(wb, s):
    rs = list(wb[s].iter_rows(values_only=True))
    return rs[0], [r for r in rs[1:] if any(v is not None for v in r)]


def test_asset_workbook(lib):
    rows = table(lib[1] / '资产信息表_软件生成.xlsx', '财产明细')
    kinds = {r['类别']: r for r in rows}
    assert '房产' in kinds and '车辆' in kinds
    assert '编造路1号' in kinds['房产']['名称 / 坐落 / 号牌'] and '京A00001' in kinds['车辆']['名称 / 坐落 / 号牌']
    assert all(r['人员 / 企业'] == f'张三_{ZS}' for r in (kinds['房产'], kinds['车辆']))


def test_asset_notes_survive(lib):
    from fac import info_extract as IE
    p = lib[1] / '资产信息表_软件生成.xlsx'
    wb = openpyxl.load_workbook(p)
    ws = wb['财产明细']
    j = [c.value for c in ws[1]].index('备注') + 1
    ws.cell(2, j).value = '已核实'
    key = ws.cell(2, 3).value
    wb.save(p)
    IE.run(str(lib[1]), log=lambda *a: None)
    assert [r['备注'] for r in table(p, '财产明细') if r['名称 / 坐落 / 号牌'] == key] == ['已核实']


def test_case_package(lib):
    out = lib[1]
    man = json.load(open(out / '案件数据包' / 'manifest.json', encoding='utf-8'))
    assert man['format'] == 'fac-case-package/1' and '协查资料.csv' in man['files']
    assert len(package(out, '交易.csv')) == 3
    m = package(out, '协查资料.csv')
    assert {'房地产权', '机动车登记', '账户强制措施'} <= {r['资料类型'] for r in m}
    house = next(r for r in m if r['资料类型'] == '房地产权')
    assert json.loads(house['内容'])['建筑面积(平方米)'] == '88.50'
    ids = [r['标识'] for r in m]
    assert all(ids) and len(set(ids)) == len(ids)


def test_reimport_and_refresh_add_nothing(lib):
    src, out, _r = lib
    key = ['交易.csv', '协查资料.csv']
    before = [sorted(map(str, (r.get('标识') or r for r in package(out, k)))) for k in key]
    go(src, out)
    assert [sorted(map(str, (r.get('标识') or r for r in package(out, k)))) for k in key] == before
    assert len([p for p in out.iterdir() if p.name.startswith('案件数据包')]) == 1


# ---------- 线上、线下两套 ----------

def test_online_and_offline_counted_once(tmp_path):
    """同一账户:协查平台导出一份,银行自己又给了一份(列名不同、时间只到日期或到秒、金额带正负号)。"""
    days = [(1, '贷', 1000, 1000), (2, '借', 100, 900), (3, '借', 50, 850)]
    book(str(tmp_path / '线上.xlsx'), 交易流水=[FLOW] + [tx('张三', ZS, Z2 + '_156', Z1, d, dc, a, b, '李四', L1) for d, dc, a, b in days])
    book(str(tmp_path / '线下.xlsx'), 明细=[['户名', '账号', '卡号', '交易日期', '交易时间', '借贷标志', '交易金额', '账户余额', '对方户名', '对方账号', '摘要']]
         + [['张三', Z2, Z1, f'2024-01-{d:02d}', f'10:00:0{d}', dc, f'{a}.00', f'{b}.00', '李四', L1, '网转'] for d, dc, a, b in days]
         + [['张三', Z2, Z1, '2024-01-04', '10:00:04', '贷', '7.00', '857.00', '李四', L1, '网转']])
    r = A.summarize([str(tmp_path / '线上.xlsx'), str(tmp_path / '线下.xlsx')], who_name='张三')
    assert len(r['accounts']) == 1
    a = r['accounts'][0]
    assert a['count'] == 4 and a['in'] == '1007.00' and a['out'] == '150.00'


def test_offline_card_only_counted_once(tmp_path):
    """线下账单只写卡号、只有日期,线上写了账号和卡号。"""
    days = [(1, '贷', 1000, 1000), (2, '借', 100, 900), (3, '借', 50, 850)]
    book(str(tmp_path / '线上.xlsx'), 交易流水=[FLOW] + [tx('张三', ZS, Z2, Z1, d, dc, a, b, '李四', L1) for d, dc, a, b in days])
    book(str(tmp_path / '线下.xlsx'), 明细=[['卡号', '交易日期', '借贷标志', '交易金额', '余额', '对方户名', '摘要']]
         + [[Z1, f'2024-01-{d:02d}', dc, f'{a}.00', f'{b}.00', '李四', '网转'] for d, dc, a, b in days])
    r = A.summarize([str(tmp_path / '线上.xlsx'), str(tmp_path / '线下.xlsx')], who_name='张三')
    assert [a['count'] for a in r['accounts']] == [3]


def test_claim_by_account_in_file_name(lib):
    """后来的文件只写了卡号:开户登记里有这张卡的,认领给这个人。"""
    from fac import claim
    out = lib[1]
    p = out / '未分类' / f'{Z1}_某查【2021】第000002号_账户信息.xlsx'
    book(str(p), Sheet1=[['卡号', '备用'], [Z1, 'x']])
    got = claim.plan(str(out), log=lambda *a: None)
    p.unlink()
    hit = [x for x in got['items'] if Z1 in x['rel']]
    assert hit and hit[0]['folder'] == f'张三_{ZS}'


def test_blank_account_placeholder(tmp_path):
    """账号写着「空」、只有卡号:几张卡是几个账户,不能都算成账号「空」。"""
    head = ['户名', '证件号码', '卡号', '账号', '开户行', '账户余额', '账户状态']
    p = book(str(tmp_path / '开户信息.xlsx'), 账户信息=[head, ['张三', ZS, Z1, '空', '工商银行', '1.00', '正常'],
                                              ['张三', ZS, X9, '空', '建设银行', '2.00', '正常']])
    r = A.summarize([p], who_name='张三')
    assert sorted((a['account'], a['card']) for a in r['accounts']) == [('', Z1), ('', X9)] or \
        {a['account'] or a['card'] for a in r['accounts']} == {Z1, X9}
