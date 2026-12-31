# -*- coding: utf-8 -*-
"""银行流水目录的账户汇总表 / 流水整理版。"""
import os
import sys
import zipfile
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

pytest.importorskip('pandas')

from flow_samples import CCB_ROWS, ccb_xlsx, icbc_csv, opening_xlsx  # noqa: E402
from fac import accounts as A  # noqa: E402
from fac.idcard import check_digit  # noqa: E402
from fac.library import Library  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402

ID = '11010119900307851' + check_digit('11010119900307851')


def _person(tmp_path):
    d = tmp_path / f'张三_{ID}' / '银行流水'
    d.mkdir(parents=True)
    (d / '【建行】交易流水_张三.xlsx').write_bytes(ccb_xlsx())
    (d / '【建行】交易流水_张三_第二批.xlsx').write_bytes(ccb_xlsx(CCB_ROWS[2:]))   # 与第一批重叠
    (d / '【工行】张三_工商银行.csv').write_bytes(icbc_csv())
    (d / '【农行】开户信息_张三.xlsx').write_bytes(opening_xlsx())
    (d / '【某行】回函.txt').write_text('经查,未发现该客户在我行开户。', encoding='utf-8')
    return d.parent


def test_vendored_flowcore_imports():
    from fac.flowcore import quick_tools, statement_parser  # noqa: F401
    assert A._available()


def test_summary_accounts_and_total(tmp_path):
    out, r, n = A.build(str(_person(tmp_path)), tidy=True)
    assert out and os.path.basename(out) == '账户汇总_张三_软件生成.xlsx'
    by = {a['account']: a for a in r['accounts']}
    ccb = by['2301000000000000001']
    assert ccb['bank'] == '建设银行' and ccb['count'] == 4          # 第二批的重叠部分不重复计
    assert ccb['balance'] == '3499.90' and ccb['balance_from'] == '流水最后一笔'
    assert ccb['open_balance'] == '3499.90'                           # 开户信息余额作对照
    icbc = by['6222000000000000002']
    assert icbc['bank'] == '工商银行' and icbc['name'] == '张三'       # 银行看文件名,户名看文件夹
    abc = by['6228480000000000003']
    assert abc['status'] == '未调取流水' and abc['bank'] == '农业银行'
    assert abc['balance'] == '12345.67' and abc['balance_from'] == '开户信息'
    t = r['total']
    assert t['accounts'] == 4 and t['with_flow'] == 2 and t['open_only'] == 2
    assert Decimal(t['balance']) == Decimal('3499.90') + Decimal('1500.10') + Decimal('12345.67')
    files = {f['file']: f for f in r['files']}
    assert files['【建行】交易流水_张三_第二批_软件整理.xlsx']['dup'] == 2
    assert not files['【某行】回函.txt']['ok']
    assert n == 3                                                     # 三份流水各一份整理版

    import openpyxl
    ws = openpyxl.load_workbook(out)['账户汇总']
    vals = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
    assert '合计余额' in vals and 17345.67 in vals


def test_tidy_writes_into_flow_files_and_keeps_originals(tmp_path):
    """流水整理写回流水文件:原工作表原样保留,加「整理后流水」「对手透视」;csv 转成 xlsx;
    原件按原路径留底在「流水原件」;整理过的不重复整理,汇总不会把整理页再算一遍。"""
    import openpyxl
    p = _person(tmp_path)
    flow = p / '银行流水'
    raw = {f.name: f.read_bytes() for f in flow.iterdir() if f.is_file()}
    before = A.summarize(A.flow_files(str(flow)))
    _, r, n = A.build(str(p), summary=True, tidy=True)
    assert n == 3                                                 # 两份建行 + 一份工行
    wb = openpyxl.load_workbook(flow / '【建行】交易流水_张三_软件整理.xlsx')
    assert wb.sheetnames == ['交易流水', '整理后流水', '对手透视', '透视表-概览', '透视数据', '透视表']
    assert wb.active.title == '整理后流水'
    pv = [row for row in wb['对手透视'].iter_rows(values_only=True)]
    assert pv[0][0] == '对方户名' and any(row[0] == '某公司' for row in pv)
    # csv → 同名 xlsx,原内容在「原始流水」
    assert not (flow / '【工行】张三_工商银行.csv').exists()
    wb = openpyxl.load_workbook(flow / '【工行】张三_工商银行_软件整理.xlsx')
    assert wb.sheetnames[0] == '原始流水' and '整理后流水' in wb.sheetnames
    # 原件留底,字节不变
    orig = flow / A.ORIG_DIR
    assert (orig / '【工行】张三_工商银行.csv').read_bytes() == raw['【工行】张三_工商银行.csv']
    assert (orig / '【建行】交易流水_张三.xlsx').read_bytes() == raw['【建行】交易流水_张三.xlsx']
    assert (orig / '【农行】开户信息_张三.xlsx').exists() is False    # 开户信息不整理
    # 汇总表里的文件名跟着变;笔数、金额和整理前完全一样(整理页没被重复计算)
    assert any('【工行】张三_工商银行_软件整理.xlsx' in a['files'] for a in r['accounts'])
    after = A.summarize(A.flow_files(str(flow)))
    assert after['total'] == before['total']
    assert [a['count'] for a in after['accounts']] == [a['count'] for a in before['accounts']]
    # 再跑一次:已整理的不动,留底的原件不当流水读
    _, _, n = A.build(str(p), summary=False, tidy=True)
    assert n == 0
    assert all(A.ORIG_DIR not in f and '账户汇总_' not in f for f in A.flow_files(str(flow)))


def test_tidy_file_open_in_excel_keeps_original(tmp_path, monkeypatch):
    """写不进去(文件被占用)时原件放回原处,不丢文件。"""
    p = _person(tmp_path)
    flow = p / '银行流水'
    f = flow / '【建行】交易流水_张三.xlsx'
    raw = f.read_bytes()
    real = os.replace
    calls = []

    def flaky(a, b):
        calls.append((a, b))
        if len(calls) == 2:                       # 第二步(整理结果放到原位置)失败
            raise PermissionError('文件正在使用')
        return real(a, b)
    monkeypatch.setattr(A.os, 'replace', flaky)
    st, dst = A.tidy_file(str(f), str(flow), log=lambda m: None)
    monkeypatch.setattr(A.os, 'replace', real)
    assert st is None and f.read_bytes() == raw
    assert not list(flow.glob('*.tmp'))


def test_is_generated():
    assert A.is_generated(os.path.join('张三', '银行流水', '账户汇总_张三_软件生成.xlsx'))
    assert A.is_generated(os.path.join('张三', '银行流水', '流水整理版', 'x_整理.xlsx'))
    assert A.is_generated(os.path.join('张三', '银行流水', '流水原件', '工商银行.csv'))
    assert not A.is_generated(os.path.join('张三', '银行流水', '工商银行.xlsx'))


def _run(opts):
    result = {}
    run_job(opts, log=lambda m: None, progress=lambda *a: None,
            ask_password=lambda n, a: None, done_cb=result.update)
    return result


def test_pipeline_writes_summary_and_ledger_ignores_it(tmp_path):
    src = tmp_path / 'in'; src.mkdir()
    with zipfile.ZipFile(src / '建设银行.zip', 'w') as z:
        z.writestr(f'张三_{ID}_交易流水.xlsx', ccb_xlsx())
    with zipfile.ZipFile(src / '农业银行.zip', 'w') as z:
        z.writestr(f'张三_{ID}_开户信息.xlsx', opening_xlsx())
    out = tmp_path / 'out'
    res = _run(JobOptions([str(src)], str(out), Roster.from_text(f'张三,{ID}'), intelligent=False,
                          unit_mode='category', account_summary=True, tidy_flows=True))
    flow = out / f'张三_{ID}' / '银行流水'
    summ = list(flow.glob('账户汇总_*.xlsx'))
    assert len(summ) == 1 and res['account_summaries']
    assert list((flow / A.ORIG_DIR).glob('*交易流水.xlsx'))           # 原件留底
    # 归档记录里只有两份反馈,汇总表 / 原件留底都不在;同步时也不算"你手动放进来的"
    lib = Library(str(out))
    paths = [st['path'] for st in lib.current_files().values()]
    assert len(paths) == 2 and not any(A.is_generated(x) for x in paths)
    assert lib.sync()['unregistered'] == 0

    # 第二次导入新反馈:汇总表按累计重新生成
    src2 = tmp_path / 'in2'; src2.mkdir()
    with zipfile.ZipFile(src2 / '工商银行.zip', 'w') as z:
        z.writestr(f'张三_{ID}_工商银行.csv', icbc_csv())
    _run(JobOptions([str(src2)], str(out), Roster.from_text(f'张三,{ID}'), intelligent=False,
                    unit_mode='category', account_summary=True, tidy_flows=True))
    import openpyxl
    ws = openpyxl.load_workbook(summ[0])['账户汇总']
    accts = {row[4] for row in ws.iter_rows(min_row=2, values_only=True) if isinstance(row[0], int)}
    assert '6222000000000000002' in accts and '2301000000000000001' in accts
    # csv 转成 xlsx 后,归档记录跟着记到新位置:同步时不算丢失
    lib = Library(str(out))
    paths = sorted(st['path'] for st in lib.current_files().values() if not st['gone'])
    assert any(x.endswith('工商银行_软件整理.xlsx') for x in paths)
    st = lib.sync()
    assert st['gone'] == 0 and st['unregistered'] == 0


def test_library_default_off(tmp_path):
    o = JobOptions([], '.', Roster([]))
    assert o.account_summary is False and o.tidy_flows is False


def test_plan_folder_kinds(tmp_path):
    p = _person(tmp_path)
    assert A.plan_folder(str(tmp_path))[0] == 'library'
    assert A.plan_folder(str(p)) == ('person', [(str(p), '银行流水', True)])
    assert A.plan_folder(str(p / '银行流水'))[0] == 'person'
    plain = tmp_path / '别人发来的流水'; plain.mkdir()
    assert A.plan_folder(str(plain))[0] == 'plain'


def test_run_on_library_and_plain_folder(tmp_path):
    lib = tmp_path / 'lib'; lib.mkdir()
    _person(lib)
    res = A.run_on_folder(str(lib), log=lambda m: None)
    assert res['kind'] == 'library' and len(res['summaries']) == 1 and res['tidied'] == 3
    # 普通文件夹:流水当作同一个对象汇总,汇总表放在文件夹里,户名不拿文件夹名硬补
    plain = tmp_path / '流水资料'; plain.mkdir()
    (plain / '工商银行.csv').write_bytes(icbc_csv().replace('张三'.encode(), b''))
    res = A.run_on_folder(str(plain), tidy=False, log=lambda m: None)
    assert res['kind'] == 'plain'
    out = plain / '账户汇总_流水资料_软件生成.xlsx'
    assert out.is_file() and str(out) == res['summaries'][0]
    import openpyxl
    ws = openpyxl.load_workbook(out)['账户汇总']
    assert ws.cell(2, 3).value in (None, '')                 # 户名
    assert not (plain / A.ORIG_DIR).exists()
    # 再跑一次不会把自己生成的汇总表当流水读
    res = A.run_on_folder(str(plain), tidy=False, log=lambda m: None)
    assert len(res['summaries']) == 1


def test_cli_accounts_only(tmp_path):
    from fac.cli import main
    _person(tmp_path)
    with pytest.raises(SystemExit) as e:
        main(['--accounts-only', str(tmp_path), '--no-tidy-flows'])
    assert e.value.code == 0
    assert list(tmp_path.rglob('账户汇总_张三_软件生成.xlsx'))
    assert not list(tmp_path.rglob(A.ORIG_DIR))


def test_sync_regenerates_after_manual_delete(tmp_path):
    src = tmp_path / 'in'; src.mkdir()
    with zipfile.ZipFile(src / '建设银行.zip', 'w') as z:
        z.writestr(f'张三_{ID}_交易流水.xlsx', ccb_xlsx())
    with zipfile.ZipFile(src / '工商银行.zip', 'w') as z:
        z.writestr(f'张三_{ID}_工商银行.csv', icbc_csv())
    out = tmp_path / 'out'
    opts = dict(intelligent=False, unit_mode='category', account_summary=True)
    _run(JobOptions([str(src)], str(out), Roster.from_text(f'张三,{ID}'), **opts))
    flow = out / f'张三_{ID}' / '银行流水'
    summ = next(flow.glob('账户汇总_*.xlsx'))
    next(flow.glob('*工商银行.csv')).unlink()              # 手动删掉工行流水
    # 下次导入(哪怕没有此人的新反馈)前自动同步,此人的汇总按现在的文件重做
    src2 = tmp_path / 'in2'; src2.mkdir()
    (src2 / '无关.txt').write_text('x', encoding='utf-8')
    _run(JobOptions([str(src2)], str(out), Roster.from_text(f'张三,{ID}'), **opts))
    import openpyxl
    ws = openpyxl.load_workbook(summ)['账户汇总']
    accts = {row[4] for row in ws.iter_rows(min_row=2, values_only=True) if isinstance(row[0], int)}
    assert accts == {'2301000000000000001'}
    # 流水全删了:同步时旧汇总表一并删掉
    next(flow.glob('*交易流水.xlsx')).unlink()
    st = Library(str(out)).sync()
    assert f'张三_{ID}' in st['folders']
    A.build(str(out / f'张三_{ID}'), log=lambda m: None)
    assert not summ.exists()


def test_wealth_round_trips_not_counted_as_income(tmp_path):
    """常买理财的卡:同一笔 100 万买进赎回 50 次,原来算成"流过"1 亿;现在单列,不算收支。
    「某某投资管理有限公司」不是买理财。"""
    from flow_samples import wealth_csv
    d = tmp_path / '王五' / '银行流水'; d.mkdir(parents=True)
    (d / '工商银行.csv').write_bytes(wealth_csv())
    out, r, _n = A.build(str(tmp_path / '王五'), tidy=False)
    a = r['accounts'][0]
    assert a['in'] == '8000.00' and a['out'] == '300.00' and a['volume'] == '8300.00'
    assert a['rt_out'] == '50000000.00' and a['rt_in'] == '50000000.00'
    assert a['raw_in'] == '50008000.00'
    import openpyxl
    ws = openpyxl.load_workbook(out)['账户汇总']
    head = [c.value for c in ws[1]]
    assert '理财证券定期·转出' in head and '原始流入(含往返)' in head
    notes = ' '.join(str(row[0]) for row in ws.iter_rows(values_only=True) if row[0])
    assert '理财' in notes and '反复' in notes


def test_accounts_between_sheet(tmp_path):
    import openpyxl
    p = _person(tmp_path)
    out, r, _n = A.build(str(p))
    assert r['between'], r['between']
    ws = openpyxl.load_workbook(out)['账户之间往来']
    rows = [row for row in ws.iter_rows(min_row=2, values_only=True) if row[0]]
    assert any(row[5] == 1000.1 for row in rows)        # 建行卡 → 工行卡 1000.10,两边都有只算一次



def _pivot_parts(path):
    import zipfile
    z = zipfile.ZipFile(path)
    return {n: z.read(n).decode('utf-8') for n in z.namelist() if 'pivot' in n.lower()}


def test_tidy_adds_real_pivot_table(tmp_path):
    """整理后的流水带 Excel 原生数据透视表:有缓存和记录,字段可拖;XML 精简,不带 Excel 不认的属性。"""
    import openpyxl
    p = _person(tmp_path)
    A.build(str(p), summary=False, tidy=True)
    f = p / '银行流水' / '【建行】交易流水_张三_软件整理.xlsx'
    parts = _pivot_parts(f)
    pt = next(v for k, v in parts.items() if k.startswith('xl/pivotTables/pivotTable') and k.endswith('.xml'))
    cd = next(v for k, v in parts.items() if 'pivotCacheDefinition' in k and k.endswith('.xml'))
    assert any('pivotCacheRecords' in k for k in parts)
    assert 'r:id' not in pt and 'mdxSubqueries' not in pt and 't="data"' not in pt
    assert '<rowFields count="1">' in pt and '<colFields count="1">' in pt and 'subtotal="sum"' in pt
    assert 'refreshOnLoad="1"' in cd and 'sheet="透视数据"' in cd and 'name="资金性质"' in cd
    wb = openpyxl.load_workbook(f)
    assert wb['透视表']._pivots and wb.active.title == '整理后流水'
    data = list(wb['透视数据'].iter_rows(values_only=True))
    assert data[0][:7] == ('交易日期', '年月', '年', '本方户名', '本方账户', '收付', '金额')
    assert len(data) == 5 and sum(r[9] for r in data[1:]) == pytest.approx(3499.9)
    head = list(data[0])                         # 后面接原表行号和原表全部列(原样),双击明细也带
    assert '原表行号' in head and '交易柜员号' in head and '交易类型(原表)' in head
    first = dict(zip(head, data[1]))
    assert first['原表行号'] == '5' and first['交易金额'] == '5000.30' and first['交易柜员号']
    assert '原表全部' in wb['透视表']['D1'].value


def test_pivot_note_lists_rows_not_counted(tmp_path):
    """原表里没算作交易的行(失败、金额为 0……)在透视表页顶写明原因和行号。"""
    import openpyxl
    from flow_samples import simple_csv
    d = tmp_path / f'张三_{ID}' / '银行流水'
    d.mkdir(parents=True)
    rows = [('2024-01-0%d' % i, '10:00:00', 100 * i, '', 1000 + 100 * i, '李四', '6222', '转账') for i in range(1, 4)]
    rows.append(('2024-01-05', '10:00:00', '0', '', 1300, '李四', '6222', '转账'))
    (d / '【工行】张三.csv').write_bytes(simple_csv('张三', '6222020000000000999', rows))
    A.build(str(d.parent), summary=False, tidy=True)
    wb = openpyxl.load_workbook(d / '【工行】张三_软件整理.xlsx')
    note = wb['透视表']['D1'].value
    assert '金额为 0 1 行(行号 5)' in note and wb['透视数据'].max_row == 4


def test_old_pivot_upgraded_counts_and_net(tmp_path):
    """5.4 / 5.5 的旧透视表(只有收付求和)换成新版:按对手列收入 / 支出笔数和金额、差额、合计笔数;
    没有对方户名的按摘要分开,和「对手透视」同一口径。"""
    import io, zipfile
    import openpyxl
    from fac import pivot as PV
    p = _person(tmp_path)
    A.build(str(p), summary=False, tidy=True)
    flow = p / '银行流水'
    f = flow / '【建行】交易流水_张三_软件整理.xlsx'
    assert PV.pivot_is_current(f.read_bytes())
    assert A.tidy_file(str(f), str(flow))[0] == 'kept'
    src = zipfile.ZipFile(io.BytesIO(f.read_bytes()))      # 改成旧版的名字,模拟 5.4 的文件
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as dst:
        for i in src.infolist():
            b = src.read(i.filename)
            if i.filename.startswith('xl/pivotTables/'):
                b = b.replace(f'name="{PV.PT_NAME}"'.encode(), b'name="\xe8\xb5\x84\xe9\x87\x91\xe9\x80\x8f\xe8\xa7\x86"')
            dst.writestr(i, b)
    f.write_bytes(buf.getvalue())
    assert not PV.pivot_is_current(f.read_bytes())
    st, dst_path = A.tidy_file(str(f), str(flow))
    assert st == 'pivot' and dst_path == str(f) and PV.pivot_is_current(f.read_bytes())
    wb = openpyxl.load_workbook(f)
    assert [n for n in wb.sheetnames if n.startswith(('透视', '对手透视'))] == ['对手透视', '透视表-概览', '透视数据', '透视表']
    assert wb.active.title == '整理后流水'
    rows = {r[0]: r for r in wb['透视表'].iter_rows(min_row=PV.TOP + 1, values_only=True) if r[0]}
    assert rows['某公司'][1:3] == (1, 5000.3) and rows['某公司'][5] == pytest.approx(5000.3)
    assert rows['（无对方户名）ATM取现'][3:7] == (1, 500, -500, 1)
    assert rows['总计'][1:] == pytest.approx((1, 5000.3, 3, 1500.4, 3499.9, 4))


def test_pivot_added_to_previously_tidied_flows(tmp_path):
    """5.3 整理过(有「整理后流水」、没有透视表)的流水:只补透视表,原件留底不变,汇总不重复计算。"""
    from fac.flowcore import quick_tools as QT
    p = _person(tmp_path)
    flow = p / '银行流水'
    f = flow / '【建行】交易流水_张三.xlsx'
    before = A.summarize(A.flow_files(str(flow)))
    body, _ = QT.tidy_one(f.name, f.read_bytes())          # 模拟 5.3 的整理结果
    f.write_bytes(body)
    st, dst = A.tidy_file(str(f), str(flow))
    assert st == 'pivot' and dst == str(f).replace('.xlsx', '_软件整理.xlsx') and not f.exists()
    assert not (flow / A.ORIG_DIR / f.name).exists()       # 补透视表不再动原件留底
    st, _ = A.tidy_file(dst, str(flow))
    assert st == 'kept'                                    # 已有透视表:不重复加
    after = A.summarize(A.flow_files(str(flow)))
    assert after['total'] == before['total']


@pytest.mark.skipif(not __import__('shutil').which('soffice'), reason='没有 LibreOffice')
def test_libreoffice_recomputes_pivot(tmp_path):
    """用 LibreOffice 打开:认出是数据透视表,按缓存自己算出的结果和我们写进单元格的一致。"""
    import subprocess
    import openpyxl
    p = _person(tmp_path)
    A.build(str(p), summary=False, tidy=True)
    f = p / '银行流水' / '【建行】交易流水_张三_软件整理.xlsx'
    wb = openpyxl.load_workbook(f)
    from fac import pivot as PV
    ours = [r for r in wb["透视表"].iter_rows(min_row=PV.TOP + 1, values_only=True)]
    for row in wb['透视表'].iter_rows(min_row=PV.TOP):          # 清空,让 LibreOffice 自己算
        for c in row:
            c.value = None
    blank = tmp_path / 'blank.xlsx'
    from fac import pivot as PV
    import io
    buf = io.BytesIO(); wb.save(buf)
    blank.write_bytes(PV.clean_package(buf.getvalue()))
    out = tmp_path / 'lo'
    subprocess.run(['soffice', '--headless', '--convert-to', 'xlsx', '--outdir', str(out), str(blank)],
                   check=True, timeout=180, capture_output=True)
    lo = openpyxl.load_workbook(out / 'blank.xlsx')
    ws = lo['透视表']
    assert ws._pivots
    lo_rows = list(ws.iter_rows(min_row=1, values_only=True))
    h = next(i for i, r in enumerate(lo_rows) if r[0] == '对手')
    assert lo_rows[h][:7] == ('对手', '收入笔数', '收入金额', '支出笔数', '支出金额', '差额(收-支)', '合计笔数')
    got = [r[:7] for r in lo_rows[h + 1:] if r[0] is not None]
    assert [r[0] for r in got][:-1] == [r[0] for r in ours][:-1]  # 同样的对手、同样的顺序(总计行名随软件语言)
    for g, o in zip(got, ours):                                    # 笔数、金额、差额逐格一致
        assert [x or 0 for x in g[1:]] == pytest.approx([x or 0 for x in o[1:]])
    assert got[-1][1:] == pytest.approx((1, 5000.3, 3, 1500.4, 3499.9, 4))


def _co_xlsx():
    import io as _io
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    for r in [['账户名称：某某科技有限公司', '', '账号：1202020209000012345'], ['开户行：工商银行杭州分行'],
              ['交易日期', '摘要', '发生额', '', '余额', '对方信息', ''],
              ['', '', '借方', '贷方', '', '户名', '账号'],
              ['2024-01-03', '货款', '', '150000.00', '350000.00', '某某建材有限公司', '3305'],
              ['2024-01-05', '报销', '80000.00', '', '270000.00', '张三', '6222000000000000001']]:
        ws.append(r)
    for m in ('C3:D3', 'F3:G3', 'A3:A4', 'B3:B4', 'E3:E4'):
        ws.merge_cells(m)
    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_company_statement_two_row_header_tidied_with_account(tmp_path):
    """对公账户明细:两行表头、账号写在表头上面 —— 认得出、有账号、整理并加透视表;内容相同的副本也整理。"""
    import openpyxl
    d = tmp_path / '某某科技有限公司_91110108MA01AB2C3T' / '银行流水'
    d.mkdir(parents=True)
    (d / '【工商银行】对公账户明细.xlsx').write_bytes(_co_xlsx())
    (d / '【工商银行】对公账户明细(1).xlsx').write_bytes(_co_xlsx())       # 同一份下载了两次
    out, r, n = A.build(str(d.parent), tidy=True)
    a = r['accounts'][0]
    assert a['account'] == '1202020209000012345' and a['bank'] == '工商银行' and a['name'] == '某某科技有限公司'
    assert a['count'] == 2 and a['in'] == '150000.00' and a['out'] == '80000.00'
    assert n == 2
    for f in ('【工商银行】对公账户明细_软件整理.xlsx', '【工商银行】对公账户明细(1)_软件整理.xlsx'):
        wb = openpyxl.load_workbook(d / f)
        assert '整理后流水' in wb.sheetnames and wb['透视表']._pivots, f
    # 汇总不被整理页、副本重复计算
    again = A.summarize(A.flow_files(str(d)))
    assert again['accounts'][0]['count'] == 2


def test_person_flows_matches_company_account_from_header(tmp_path):
    """公司账号只写在表头上面:人员往来照样认得出张三转给公司账户的钱。"""
    from flow_samples import simple_csv
    from fac import person_flows as PF
    lib = tmp_path / 'lib'
    co = lib / '某某科技有限公司_91110108MA01AB2C3T' / '银行流水'
    co.mkdir(parents=True)
    (co / '对公账户明细.xlsx').write_bytes(_co_xlsx())
    zs = lib / '张三' / '银行流水'
    zs.mkdir(parents=True)
    (zs / '工商银行.csv').write_bytes(simple_csv('张三', '6222000000000000001', [
        ('2024-01-05', '10:00:00', '80000.00', '', '90000.00', '某某科技', '1202020209000012345', '报销款')]))
    r = PF.run(str(lib), ['张三'], ['某某科技有限公司_91110108MA01AB2C3T'])
    assert r['summary']['b2a'] == '80000.00' and r['paired'] == 1


def test_build_reports_progress_per_file_and_cancels(tmp_path):
    """清洗时进度里写着正在处理哪个人、哪份文件;点取消在两份文件之间停下。"""
    import threading
    p = _person(tmp_path)
    seen = []
    A.build(str(p), tidy=True, log=lambda m: None, progress=lambda ph, k, n: seen.append(ph))
    assert any('读取流水' in s for s in seen) and any('整理' in s and '笔' in s for s in seen)
    assert all(s.startswith('清洗银行流水 · 张三') for s in seen)

    p2 = _person(tmp_path / 'b')
    stop = threading.Event()

    def prog(ph, k, n):
        if '整理' in ph and k == 0:
            stop.set()
    raw = {f.name: f.read_bytes() for f in (p2 / '银行流水').iterdir() if f.is_file()}
    with pytest.raises(A.Cancelled):
        A.build(str(p2), tidy=True, log=lambda m: None, progress=prog, cancel=stop)
    changed = [n for n, b in raw.items() if not (p2 / '银行流水' / n).exists()
               or (p2 / '银行流水' / n).read_bytes() != b]
    assert len(changed) == 1                         # 只整理完了第一份,其余没动


def test_large_flow_tidy_keeps_formats_beyond_2000_rows(tmp_path):
    """几千行的流水:2000 行以后不逐格排版(太慢),但金额格式照设,透视表照做。"""
    import openpyxl
    from flow_samples import simple_csv
    rows = [(f'2024-{i % 12 + 1:02d}-{i % 28 + 1:02d}', '10:00:00', f'{i + 1}.50', '', f'{i * 2}.00',
             f'对手{i % 30}', f'6222{i % 30:012d}', '转账') for i in range(2600)]
    d = tmp_path / '王五' / '银行流水'; d.mkdir(parents=True)
    (d / '流水.csv').write_bytes(simple_csv('王五', '6222333344445555', rows))
    _out, r, n = A.build(str(d.parent), tidy=True, log=lambda m: None)
    assert n == 1
    wb = openpyxl.load_workbook(d / '流水_软件整理.xlsx')
    ws = wb['整理后流水']
    money_col = next(c.column for c in ws[1] if c.value in ('收入金额', '交易金额', '金额'))
    assert ws.cell(2500, money_col).number_format == '#,##0.00_ '
    assert wb['透视表']._pivots and wb['透视数据'].max_row == 2601


def _people_with_big(tmp_path, big_rows=8000):
    from flow_samples import simple_csv
    lib = tmp_path / 'lib'
    big = lib / '某某公司' / '银行流水'; big.mkdir(parents=True)
    rows = [(f'2024-{i % 12 + 1:02d}-{i % 28 + 1:02d}', '10:00:00', f'{i + 1}.50', '', f'{i * 2}.00',
             f'对手{i % 50}', f'6222{i % 50:012d}', '转账') for i in range(big_rows)]
    (big / '对公大流水.csv').write_bytes(simple_csv('某某公司', '1202020209000012345', rows))
    smalls = []
    for k in range(3):
        d = lib / f'小人{k}' / '银行流水'; d.mkdir(parents=True)
        (d / '流水.xlsx').write_bytes(ccb_xlsx())
        smalls.append(d / '流水.xlsx')
    return lib, big / '对公大流水.csv', smalls


def test_clean_many_parallel_small_not_blocked_by_big(tmp_path):
    """几份流水同时清洗:大流水在后台慢慢做,小的先做完;结果和一份一份做的一样。"""
    import time
    lib, big, smalls = _people_with_big(tmp_path)
    items = [(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())]
    t0 = time.time()
    got = A.clean_many(items, log=lambda m: None, workers=2)
    assert all(g['out'] and g['tidied'] == 1 for g in got.values()), got
    big_x = big.with_name('对公大流水_软件整理.xlsx')
    smalls = [s.with_name('流水_软件整理.xlsx') for s in smalls]
    assert big_x.exists() and not big.exists()
    assert max(s.stat().st_mtime for s in smalls) <= big_x.stat().st_mtime   # 小的先做完
    # csv 转成 xlsx 后,汇总表里写的是新文件名
    import openpyxl
    ws = openpyxl.load_workbook(lib / '某某公司' / '银行流水' / '账户汇总_某某公司_软件生成.xlsx')['账户汇总']
    srcs = [row[-1] for row in ws.iter_rows(min_row=2, max_row=2, values_only=True)]
    assert srcs == ['对公大流水_软件整理.xlsx']


def test_clean_many_cancel_before_start(tmp_path):
    import threading
    lib, big, smalls = _people_with_big(tmp_path, big_rows=50)
    raw = {p: p.read_bytes() for p in smalls}
    stop = threading.Event(); stop.set()
    items = [(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())]
    with pytest.raises(A.Cancelled):
        A.clean_many(items, log=lambda m: None, cancel=stop, workers=2)
    assert all(p.read_bytes() == b for p, b in raw.items())


def test_clean_many_falls_back_when_no_process_pool(tmp_path, monkeypatch):
    """进程池开不了(个别电脑限制):自动改为一份一份做。"""
    import concurrent.futures as cf
    lib, big, smalls = _people_with_big(tmp_path, big_rows=50)

    def boom(*a, **k):
        raise OSError('不允许开新进程')
    monkeypatch.setattr(cf, 'ProcessPoolExecutor', boom)
    logs = []
    got = A.clean_many([(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())], log=logs.append, workers=3)
    assert any('一份一份做' in m for m in logs)
    assert all(g['tidied'] == 1 for g in got.values())


def test_clean_many_requeues_when_pool_breaks(tmp_path, monkeypatch):
    """工作进程意外退出(如内存不够):正在做的那几份放回去,改为一份一份做,一个都不漏。"""
    import concurrent.futures as cf
    lib, big, smalls = _people_with_big(tmp_path, big_rows=50)

    class _Broken:
        def __init__(self, *a, **k):
            pass

        def submit(self, fn, *a):
            f = cf.Future()
            f.set_exception(cf.process.BrokenProcessPool('进程被系统结束'))
            return f

        def shutdown(self, *a, **k):
            pass
    monkeypatch.setattr(cf, 'ProcessPoolExecutor', _Broken)
    logs = []
    got = A.clean_many([(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())], log=logs.append, workers=3)
    assert any('一份一份做' in m for m in logs)
    assert all(g['out'] and g['tidied'] == 1 for g in got.values()), got


def test_monitor_estimates_and_calibrates():
    m = A.FlowMonitor()
    assert 70 < m.estimate(50000) < 90                      # 5 万笔约 1 分多钟
    m.add('a.xlsx', '张三', 50000, 5 << 20)
    m.set('a.xlsx', '进行中')
    m._jobs['a.xlsx']['start'] -= 150                         # 这台电脑慢一倍
    m.set('a.xlsx', '完成')
    assert m.per_row > 0.002
    rows, left = m.snapshot()
    assert rows[0][5] == '完成' and left == 0


def _big_people(tmp_path, monkeypatch, big_rows=9000):
    monkeypatch.setattr(A, 'BIG_ROWS', 1000)
    monkeypatch.setattr(A, 'BIG_SIZE', 1 << 40)
    return _people_with_big(tmp_path, big_rows=big_rows)


def test_skip_waiting_big_flow(tmp_path, monkeypatch):
    """还没开始的大流水选了跳过:不整理,原文件不动,账户汇总照常有它。"""
    lib, big, smalls = _big_people(tmp_path, monkeypatch, big_rows=3000)
    m = A.FlowMonitor()
    m.request_skip([str(big)])                    # 还没登记:不会误跳
    orig_add = m.add

    def add_and_skip(path, *a):
        orig_add(path, *a)
        m.request_skip([path])
    m.add = add_and_skip
    raw = big.read_bytes()
    got = A.clean_many([(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())],
                       log=lambda x: None, workers=2, monitor=m)
    co = got[str(lib / '某某公司')]
    assert [x[0] for x in co['skipped']] == [str(big)] and co['tidied'] == 0 and co['out']
    assert big.read_bytes() == raw and not (big.parent / A.ORIG_DIR).exists()
    assert all(got[str(s.parent.parent)]['tidied'] == 1 for s in smalls)
    assert m.snapshot()[0][0][5] == '已跳过'


def test_skip_running_big_flow_restores_file(tmp_path, monkeypatch):
    """正在整理的大流水选了跳过:停下来,文件恢复原样,不留半成品。"""
    import threading
    import time
    lib, big, smalls = _big_people(tmp_path, monkeypatch, big_rows=12000)
    m = A.FlowMonitor()
    raw = big.read_bytes()

    def skipper():
        t0 = time.time()
        while time.time() - t0 < 60:
            rows, _ = m.snapshot()
            if rows and rows[0][5] == '进行中' and rows[0][6] > 2:
                m.request_skip([rows[0][0]])
                return
            time.sleep(0.2)
    th = threading.Thread(target=skipper)
    th.start()
    got = A.clean_many([(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())],
                       log=lambda x: None, workers=2, monitor=m)
    th.join()
    co = got[str(lib / '某某公司')]
    assert [x[0] for x in co['skipped']] == [str(big)], co
    assert big.read_bytes() == raw
    assert not list(big.parent.glob('*.tmp')) and not big.with_name('对公大流水_软件整理.xlsx').exists()
    assert not (big.parent / A.ORIG_DIR / big.name).exists()
    assert co['out']                                             # 账户汇总照常


def test_skipped_big_flow_goes_to_pending_and_resumes(tmp_path, monkeypatch):
    """跳过的大流水记进归档库的「待整理流水.json」;下次「整理上次跳过的大流水」只整理它,整理好后清单清空。"""
    from fac.library import LEDGER_NAME
    lib, big, smalls = _big_people(tmp_path, monkeypatch, big_rows=3000)
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    m = A.FlowMonitor()
    orig_add = m.add

    def add_and_skip(path, *a):
        orig_add(path, *a)
        m.request_skip([path])
    m.add = add_and_skip
    res = A.run_on_folder(str(lib), log=lambda x: None, workers=2, monitor=m)
    assert res['skipped'] == [str(big)] and res['pending'] == 1
    pend = A.load_pending(str(lib))
    assert [e['path'] for e in pend] == [str(big)] and pend[0]['rows'] == 3000 and pend[0]['why'] == '跳过'
    assert pend[0]['person'] == '某某公司'
    assert A.pending_root(str(lib / '某某公司')) == str(lib)        # 选某个人时也记在归档库里
    smalls[0] = smalls[0].with_name('流水_软件整理.xlsx')
    small_before = smalls[0].stat().st_mtime_ns
    logs = []
    res2 = A.run_pending(str(lib), log=logs.append, workers=2)
    assert res2['tidied'] == 1 and res2['pending'] == 0 and res2['people'] == 1
    assert not (lib / A.PENDING_NAME).exists() and A.load_pending(str(lib)) == []
    assert big.with_name('对公大流水_软件整理.xlsx').exists() and (big.parent / A.ORIG_DIR / big.name).exists()
    assert smalls[0].stat().st_mtime_ns == small_before             # 别人的流水不碰
    assert any('待整理清单已清空' in x for x in logs)
    assert A.run_pending(str(lib), log=lambda x: None)['tidied'] == 0


def test_pending_drops_files_tidied_or_removed_elsewhere(tmp_path):
    """清单里的流水被手动删了、或者已经在别处整理好了:读清单时自动去掉。"""
    lib, big, smalls = _people_with_big(tmp_path, big_rows=50)
    got = {str(lib / '某某公司'): {'done': [], 'failed_tidy': [], 'skipped': [(str(big), 50, 10)]},
           str(lib / '小人0'): {'done': [], 'failed_tidy': [], 'skipped': [(str(smalls[0]), 4, 10)]}}
    items = [(str(lib / '某某公司'), A.FLOW_SUB, True), (str(lib / '小人0'), A.FLOW_SUB, True)]
    assert A.record_pending(str(lib), items, got) == 2
    A.build(str(lib / '小人0'), summary=False, tidy=True)          # 在别处整理好了
    big.unlink()                                                    # 手动删了
    assert A.load_pending(str(lib)) == []


def test_unclassified_flows_tidied_without_summary(tmp_path):
    """归档库「未分类」里的流水也整理(整理页、透视表,原件留底),但不写账户汇总表;不是流水的文件不动。"""
    import openpyxl
    from fac.library import LEDGER_NAME
    lib = tmp_path / 'lib'
    p = lib / f'张三_{ID}' / '银行流水'; p.mkdir(parents=True)
    (p / '建行.xlsx').write_bytes(ccb_xlsx())
    unc = lib / '未分类'; unc.mkdir()
    (unc / '某银行交易明细.csv').write_bytes(icbc_csv())
    (unc / '情况说明.docx').write_bytes(b'x')
    (lib / LEDGER_NAME).write_text('', encoding='utf-8')
    kind, items = A.plan_folder(str(lib))
    assert kind == 'library' and (str(unc), '', False) in items
    logs = []
    res = A.run_on_folder(str(lib), log=logs.append, workers=1)
    assert res['tidied'] == 2 and len(res['summaries']) == 1          # 张三一份汇总;未分类没有
    assert not list(unc.glob('账户汇总_*'))
    wb = openpyxl.load_workbook(unc / '某银行交易明细_软件整理.xlsx')
    assert '整理后流水' in wb.sheetnames and wb['透视表']._pivots
    assert (unc / A.ORIG_DIR / '某银行交易明细.csv').is_file() and (unc / '情况说明.docx').is_file()
    assert any('未分类:认出 1 份流水' in x for x in logs)
    res = A.run_on_folder(str(lib), summary=True, tidy=False, log=lambda x: None, workers=1)
    assert res['people'] == 1                                          # 只做汇总表时不读未分类


def test_pipeline_tidies_unclassified_flows(tmp_path):
    """归档时没认出是谁、进了「未分类」的流水,也加整理页和透视表;归档记录跟到新文件名,同步不报丢失。"""
    import openpyxl
    src = tmp_path / 'in'; src.mkdir()
    with zipfile.ZipFile(src / '建设银行.zip', 'w') as z:
        z.writestr(f'张三_{ID}_交易流水.xlsx', ccb_xlsx())
        z.writestr('查询结果明细.csv', icbc_csv())                     # 文件名和内容都看不出是谁
    out = tmp_path / 'out'
    res = _run(JobOptions([str(src)], str(out), Roster.from_text(f'张三,{ID}'), intelligent=False,
                          content_match=False, auto_id=False,
                          unit_mode='category', account_summary=True, tidy_flows=True))
    unc = out / '未分类'
    got = [f for f in unc.rglob('*.xlsx') if A.ORIG_DIR not in f.parts]
    assert got, list(unc.rglob('*'))
    wb = openpyxl.load_workbook(got[0])
    assert '整理后流水' in wb.sheetnames and wb['透视表']._pivots
    assert not list(unc.rglob('账户汇总_*')) and len(res['account_summaries']) == 1
    assert res['tidied'] == 2
    st = Library(str(out)).sync()
    assert st['gone'] == 0 and st['unregistered'] == 0


class _HangPool:
    """假进程池:账户汇总当场做完,整理流水永远不回(模拟卡住的工作进程)。"""
    def __init__(self, *a, **k):
        self.hung = []

    def submit(self, fn, *a):
        import concurrent.futures as cf
        f = cf.Future()
        if fn is A._job_tidy:
            self.hung.append(f)
            return f
        f.set_result(fn(*a))
        return f

    def shutdown(self, *a, **k):
        pass


def _no_big(monkeypatch):
    monkeypatch.setattr(A, 'BIG_ROWS', 1 << 40)
    monkeypatch.setattr(A, 'BIG_SIZE', 1 << 40)


def test_cancel_stops_hung_job_right_away(tmp_path, monkeypatch):
    """正在整理的流水卡住时点取消:马上停下(不等它做完),文件原样,抛 Cancelled。"""
    import concurrent.futures as cf
    import threading
    import time
    _no_big(monkeypatch)
    monkeypatch.setattr(cf, 'ProcessPoolExecutor', _HangPool)
    lib, big, smalls = _people_with_big(tmp_path, big_rows=50)
    raw = {p: p.read_bytes() for p in smalls + [big]}
    stop = threading.Event()
    threading.Timer(1.5, stop.set).start()
    t0 = time.time()
    with pytest.raises(A.Cancelled):
        A.clean_many([(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())],
                     log=lambda m: None, cancel=stop, workers=2)
    assert time.time() - t0 < 10
    assert all(p.read_bytes() == b for p, b in raw.items())


def test_hung_job_times_out_and_goes_to_pending(tmp_path, monkeypatch):
    """一份流水做得远超正常用时(卡住):停下、文件原样、记为没整理成,别的照常做完,不会一直卡着。"""
    import concurrent.futures as cf
    import time
    _no_big(monkeypatch)
    for k, v in (('JOB_TIMEOUT', 1), ('TIMEOUT_EST_FACTOR', 0), ('TIMEOUT_SEC_PER_MB', 0)):
        monkeypatch.setattr(A, k, v)
    monkeypatch.setattr(cf, 'ProcessPoolExecutor', _HangPool)
    lib, big, smalls = _people_with_big(tmp_path, big_rows=50)
    raw = {p: p.read_bytes() for p in smalls + [big]}
    logs = []
    t0 = time.time()
    got = A.clean_many([(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())],
                       log=logs.append, workers=2)
    assert time.time() - t0 < 60
    assert any('还没做完,已停下' in m for m in logs), logs
    assert all(g['out'] for g in got.values())                              # 账户汇总照常
    assert sum(len(g['failed_tidy']) for g in got.values()) == 4           # 4 份都卡住 → 都记下来
    assert all(p.read_bytes() == b for p, b in raw.items())


def test_workers_that_never_answer_fall_back(tmp_path, monkeypatch):
    """工作进程开了但不干活(安全软件拦截等):等一会儿没回音就改为一份一份做,不会一直等。"""
    import concurrent.futures as cf

    class _Silent(_HangPool):
        def submit(self, fn, *a):
            return cf.Future()                       # 什么都不回
    monkeypatch.setattr(cf, 'ProcessPoolExecutor', _Silent)
    monkeypatch.setattr(A, 'PROBE_SECS', 1)
    lib, big, smalls = _people_with_big(tmp_path, big_rows=50)
    logs = []
    got = A.clean_many([(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())], log=logs.append, workers=3)
    assert any('一份一份做' in m for m in logs)
    assert all(g['out'] and g['tidied'] == 1 for g in got.values()), got


def test_cancel_while_big_flow_running(tmp_path, monkeypatch):
    """大流水正在单独进程里整理时点取消:马上停下,文件恢复原样。"""
    import threading
    import time
    lib, big, smalls = _big_people(tmp_path, monkeypatch, big_rows=12000)
    m = A.FlowMonitor()
    raw = big.read_bytes()
    stop = threading.Event()

    def canceller():
        t0 = time.time()
        while time.time() - t0 < 60:
            rows, _ = m.snapshot()
            if rows and rows[0][5] == '进行中' and rows[0][6] > 1:
                stop.set()
                return
            time.sleep(0.2)
    th = threading.Thread(target=canceller)
    th.start()
    with pytest.raises(A.Cancelled):
        A.clean_many([(str(p), A.FLOW_SUB, True) for p in sorted(lib.iterdir())],
                     log=lambda x: None, workers=2, monitor=m, cancel=stop)
    th.join()
    assert stop.is_set()
    assert big.read_bytes() == raw and not list(big.parent.glob('*.tmp'))
    assert not (big.parent / A.ORIG_DIR / big.name).exists()
