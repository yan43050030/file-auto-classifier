# -*- coding: utf-8 -*-
"""文件名里有身份证号就要归到人(写得不规整的也认);不同银行的「没数据」反馈不算重复。号码都是编造的。"""
import csv
import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fac import claim  # noqa: E402
from fac.idcard import check_digit, find_ids, tidy_name_ids, valid_id18  # noqa: E402
from fac.library import Library  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402

Q = lambda *a: None  # noqa: E731


def _id(d17):
    return d17 + check_digit(d17)


A = _id('11010119900101123')
B = _id('32010219851212456')
X = next(_id(f'11010119900101{i:03d}') for i in range(999) if _id(f'11010119900101{i:03d}')[-1] == 'X')
WRONG = A[:-1] + str((int(A[-1]) + 1) % 10)


@pytest.mark.parametrize('name,want', [
    (f'{A}.xlsx', A), (f'20261201{A}.xls', A), (f'{A}20261201.xls', A), (f'{A}3.xls', A), (f'{A}{A}.xls', A),
    (f'{A[:6]} {A[6:14]} {A[14:]}.xls', A), (f'{A[:6]}-{A[6:14]}-{A[14:]}.pdf', A),
    (A.translate(str.maketrans('0123456789', '０１２３４５６７８９')) + '.jpg', A),
    (X[:-1] + '×.pdf', X), (X.lower() + '.pdf', X), (X + '20261201.pdf', X), (A[:17] + '.xls', A),
])
def test_untidy_ids(name, want):
    assert find_ids(tidy_name_ids(name)[0]) == [want]


def test_typo_and_masked_need_a_known_id():
    assert find_ids(tidy_name_ids(WRONG + '.xls', [A, B])[0]) == [A] and tidy_name_ids(WRONG + '.xls', [A])[1]
    assert tidy_name_ids(WRONG + '.xls')[2] == WRONG
    masked = f'{A[:6]}********{A[-4:]}.xls'
    assert find_ids(tidy_name_ids(masked, [A, B])[0]) == [A] and tidy_name_ids(masked)[0] == masked
    # 规整的、不是证号的都不动
    for n in (f'张三_{A}.xls', '6222021234567890123.xls', '20261201153000123456.xls', '工商银行 2026-12-01.xls'):
        assert tidy_name_ids(n, [A, B]) == (n, '', '')


def test_other_residence_ids():
    assert valid_id18(_id('83000019900101123'))              # 台湾居民居住证
    assert valid_id18(_id('91115619900101123'))              # 外国人永久居留身份证


def _run(src, out, **kw):
    res = {}
    opts = dict(intelligent=True, content_match=True, auto_id=True, unit_mode='category', empty_detect=True,
                short_names=True, kick_dups=True, auto_claim=True)
    opts.update(kw)
    run_job(JobOptions([str(src)], str(out), Roster([]), **opts), log=Q, progress=Q,
            ask_password=lambda n, a: None, done_cb=res.update)
    return res


def test_files_with_id_in_name_leave_unclassified(tmp_path):
    src = tmp_path / 'in'
    src.mkdir()
    for i, n in enumerate((f'20261201{A}.pdf', f'{B[:6]} {B[6:14]} {B[14:]}.jpg', f'{WRONG}车辆.txt', f'{A}.dat')):
        (src / n).write_bytes(f'材料 {i} 的内容,各不相同'.encode())
    out = tmp_path / 'out'
    res = _run(src, out)
    assert not res['unclassified'], res['stats']
    assert set(res['stats']) == {A, B} and res['stats'][A] == 3
    assert any('有误' in d['reason'] for d in res['doubts'])


def test_id_in_name_beats_folder_name(tmp_path):
    src = tmp_path / 'in' / '张三'
    src.mkdir(parents=True)
    (src / f'{B}车辆.txt').write_text('某材料内容', encoding='utf-8')
    res = {}
    run_job(JobOptions([str(tmp_path / 'in')], str(tmp_path / 'out'), Roster.from_text(f'张三,{A}'),
                       unit_mode='category', auto_id=True), log=Q, progress=Q, ask_password=lambda n, a: None,
            done_cb=res.update)
    assert set(res['stats']) == {B}


def test_old_unclassified_claimed_by_name(tmp_path):
    """旧版本留在「未分类」的(图片、PDF 也算):认领时按文件名里的证号放到人;下次归档也会自动带走。"""
    src = tmp_path / 'in'
    src.mkdir()
    (src / f'{A}户籍.jpg').write_bytes(b'\xff\xd8 fake')
    (src / f'{A}{B}合影.jpg').write_bytes(b'\xff\xd8 two')
    out = tmp_path / 'out'
    res = _run(src, out, auto_id=False, intelligent=False)
    assert res['id_off'] >= 1 and res['unclassified'] == 2
    pl = claim.plan(str(out), log=Q)
    assert [(i['folder'], i['by_name']) for i in pl['items']] == [(A, True)]
    src2 = tmp_path / 'in2'
    src2.mkdir()
    (src2 / f'{B}车辆.txt').write_text('某材料内容', encoding='utf-8')
    res = _run(src2, out)
    assert res['claimed'] == 1 and [p.name for p in (out / A / '其他数据').iterdir()]
    assert len([p for p in (out / '未分类').rglob('*') if p.is_file()]) == 1      # 两个证号的不猜
    st = [s for s in Library(str(out)).current_files().values() if s['folder'] == A]
    assert len(st) == 1 and st[0]['category'] == '其他数据'


def _blank():
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.append(['查询结果', '姓名', '证件号码', '账号', '交易日期', '交易金额', '余额'])
    wb.active.append(['查无记录', '', A])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _kept(out):
    return [p for p in (out / f'张三_{A}').rglob('*') if p.is_file()]


@pytest.mark.parametrize('dedup', [False, True])
def test_no_data_from_two_banks_is_not_duplicate(tmp_path, dedup):
    src = tmp_path / 'in'
    raw = _blank()
    for d, n in (('a', f'张三_{A}_交通银行流水.xlsx'), ('b', f'张三_{A}_营业银行流水.xlsx'),
                 ('交通银行', f'张三_{A}_交通银行流水 - 副本.xlsx')):
        (src / d).mkdir(parents=True)
        (src / d / n).write_bytes(raw)
    out = tmp_path / 'out'
    res = {}
    opts = JobOptions([str(src)], str(out), Roster.from_text(f'张三,{A}'), unit_mode='category', empty_detect=True,
                      short_names=True, kick_dups=not dedup, dedup=dedup)
    run_job(opts, log=Q, progress=Q, ask_password=lambda n, a: None, done_cb=res.update)
    names = [p.name for p in _kept(out)]
    assert len(names) == 2 and any('交通' in n or '交行' in n for n in names) and any('营业' in n for n in names), names
    # 体检也不再报重复
    from fac import checkup
    assert not [i for i in checkup.inspect(str(out))['items'] if i['key'] == 'dup' and i['n']]


def test_no_data_from_two_units_same_name(tmp_path):
    import zipfile
    src = tmp_path / 'in'
    src.mkdir()
    for u in ('交通银行', '建设银行'):
        with zipfile.ZipFile(src / f'{u}.zip', 'w') as z:
            z.writestr(f'张三_{A}_流水.xlsx', _blank_same)
    out = tmp_path / 'out'
    _r = {}
    run_job(JobOptions([str(src)], str(out), Roster.from_text(f'张三,{A}'), unit_mode='category', empty_detect=True,
                       short_names=True, kick_dups=True), log=Q, progress=Q, ask_password=lambda n, a: None,
            done_cb=_r.update)
    assert len(_kept(out)) == 2, _kept(out)


_blank_same = _blank()


def test_package_file_list(tmp_path):
    from flow_samples import opening_xlsx, simple_csv
    from fac import export_pkg
    src = tmp_path / 'in'
    src.mkdir()
    pid = '110101199001012336'
    rows = [(f'2024-01-0{i}', '10:00:00', '100', '', str(100 * i), '李四', '6222', '转账') for i in range(1, 6)]
    (src / f'张三_{pid}_工商银行流水.csv').write_bytes(simple_csv('张三', '6222020000000000001', rows))
    (src / f'张三_{pid}_农业银行开户信息.xlsx').write_bytes(opening_xlsx())
    (src / f'张三_{pid}_交通银行流水.xlsx').write_bytes(_blank_same)
    (src / f'张三_{pid}_车辆.txt').write_text('某材料内容', encoding='utf-8')
    out = tmp_path / 'out'
    _run(src, out, account_summary=True, tidy_flows=True)
    pkg = export_pkg.export(str(out), str(tmp_path / 'pkg'), log=Q)['out']

    def read(n):
        with open(os.path.join(pkg, n), encoding='utf-8-sig', newline='') as fp:
            return list(csv.DictReader(fp))
    files = read('归档文件.csv')
    assert sorted(f['情况'] for f in files) == sorted(['已计入流水', '开户信息', '疑似空值', '其他资料']), files
    led = {r['id']: r for r in map(json.loads, open(out / '软件记录' / '归档记录.jsonl', encoding='utf-8')) if r['type'] == 'file'}
    assert all(led[f['归档编号']]['sha1'] == f['sha1'] and (out / f['归档路径']).is_file() for f in files)
    man = json.load(open(os.path.join(pkg, 'manifest.json'), encoding='utf-8'))
    det = read('登记明细.csv')
    assert det and list(det[0]) == man['columns']['登记明细.csv'] and man['files']['登记明细.csv'] == len(det)
    assert man['files']['归档文件.csv'] == 4 and list(files[0]) == man['columns']['归档文件.csv']
    assert {r['人员文件夹'] for r in det} <= {r['人员文件夹'] for r in files}


def test_pivot_rows_two_sheets_same_time():
    from types import SimpleNamespace
    from fac import pivot
    recs = [{'tx_date': '2024-01-01', 'tx_time': '', 'row_no': n, 'amount': '1.00'} for n in ('卡二!10', '卡二!9', 3, 2)]
    got = pivot.rows_from_records(SimpleNamespace(records=recs, meta={}), raw_cols=['x'])
    assert [r[len(pivot.FIELDS)] for r in got] == ['2', '3', '卡二!9', '卡二!10']
