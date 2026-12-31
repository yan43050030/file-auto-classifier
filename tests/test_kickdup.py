# -*- coding: utf-8 -*-
"""重复的踢出去:一个文件夹里收了好几套材料,归档时同一人名下内容相同的只留一份。"""
import io
import os
import sys
import zipfile

import pytest

pytest.importorskip('pandas')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flow_samples import simple_csv  # noqa: E402
from test_dupfiles import ACCT, _marked_xlsx, _rows  # noqa: E402
from fac import checkup as CK  # noqa: E402
from fac.pipeline import JobOptions, run_job  # noqa: E402
from fac.roster import Roster  # noqa: E402

Q = lambda m: None  # noqa: E731
HUJI = '姓名:张三 性别:男 住址:某省某市某区某街道 1 号 户主:张三'.encode('utf-8')


def _xlsx(rows, marked=False):
    import openpyxl
    from openpyxl.comments import Comment
    from openpyxl.styles import PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    if marked:
        for c in ws[2]:
            c.fill = PatternFill('solid', fgColor='FFFF00')
        ws['A2'].comment = Comment('重点', 'x')
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


HOUSE = [['姓名', '证件号码', '房屋坐落', '面积'], ['张三', '110101199001012336', '某市某区某路 8 号', 120.5],
         ['张三', '110101199001012336', '某市某区某路 9 号', 88]]


def _run(inputs, out, kick=True):
    res = {}
    run_job(JobOptions([str(x) for x in inputs], str(out), Roster.from_text('张三'), intelligent=False,
                       content_match=False, auto_id=False, unit_mode='category', account_summary=True,
                       tidy_flows=True, short_names=False, kick_dups=kick),
            log=Q, progress=lambda *a: None, ask_password=lambda n, a: None, done_cb=res.update)
    return res


def _person(out):
    return next(p for p in out.iterdir() if p.name.startswith('张三'))


def test_several_sets_in_one_folder(tmp_path):
    src = tmp_path / '案件材料'
    house = _xlsx(HOUSE)                       # 只存一次:xlsx 里写着保存时间,存两次跨了秒就不是一字不差的同一份
    for i, files in enumerate([
            {'张三_户籍.txt': HUJI, '张三_房产.xlsx': house},
            {'户籍信息_张三.txt': HUJI, '张三_房产.xlsx': house},               # 改名的完全相同 + 同名同内容
            {'张三_房产(已标注).xlsx': _xlsx(HOUSE, marked=True)},                    # 内容相同,加了颜色批注
            {'张三_车辆.txt': '张三 名下车辆:某A12345 小型轿车 2020 年登记'.encode('utf-8')}], 1):
        d = src / f'第{i}套'
        d.mkdir(parents=True)
        for n, b in files.items():
            (d / n).write_bytes(b)
    out = tmp_path / 'lib'
    res = _run([src], out)
    other = _person(out) / '其他数据'
    names = sorted(p.name for p in other.iterdir() if p.is_file())
    assert len([n for n in names if '户籍' in n]) == 1, names
    assert len([n for n in names if '房产' in n]) == 1, names
    assert any('车辆' in n for n in names), names
    copies = [p.name for p in (other / '重复副本').iterdir()]
    assert copies == ['张三_房产(已标注).xlsx'] or copies == ['【第3套】张三_房产(已标注).xlsx'], copies
    # 同名同内容的按「已导入过」跳过,改了名的按「重复」不再存放
    assert res.get('kicked') == 1 and res.get('reimport_skipped') == 1 and res.get('kicked_copy') == 1, res
    import openpyxl
    rows = list(openpyxl.load_workbook(out / '重复资料清单_软件生成.xlsx').active.iter_rows(min_row=2, values_only=True))
    rows = [r for r in rows if r[0] and r[1]]
    assert len(rows) == 2, rows
    # 体检:没有要再踢的
    k = {i['key']: i['n'] for i in CK.inspect(str(out))['items'] if i['n']}
    assert 'dup' not in k, k


def test_flow_copies_kicked_and_only_original_tidied(tmp_path):
    src = tmp_path / 'in'
    src.mkdir()
    full = _rows(0, 20)
    with zipfile.ZipFile(src / '工商银行反馈.zip', 'w') as z:
        z.writestr('张三_工行流水.csv', simple_csv('张三', ACCT, full))
    with zipfile.ZipFile(src / '同事甲那套.zip', 'w') as z:
        z.writestr('张三工行流水(已核).xlsx', _marked_xlsx(full))
        z.writestr('张三_大额筛选.csv', simple_csv('张三', ACCT, full[3:10]))
    out = tmp_path / 'lib'
    res = _run([src], out)
    flow = _person(out) / '银行流水'
    cp = flow / '重复副本'
    assert sorted(p.name for p in cp.iterdir()) and len(list(cp.iterdir())) == 2, list(flow.rglob('*'))
    assert res.get('kicked_flow') == 2, res
    import openpyxl
    summ = next(flow.glob('账户汇总_*.xlsx'))
    wb = openpyxl.load_workbook(summ, read_only=True)
    listed = [r[0] for r in wb['文件情况'].iter_rows(min_row=2, values_only=True) if r and r[0]]
    wb.close()
    assert len(listed) == 1 and '工行流水' in listed[0], listed
    k = {i['key']: i['n'] for i in CK.inspect(str(out))['items'] if i['n']}
    assert not k.keys() & {'dup', 'stale', 'untidied'}, k


def test_checkup_kicks_dups_in_old_library(tmp_path):
    src = tmp_path / 'in'
    (src / 'a').mkdir(parents=True)
    (src / 'b').mkdir()
    (src / 'a' / '张三_户籍.txt').write_bytes(HUJI)
    (src / 'b' / '张三户籍(另一份).txt').write_bytes(HUJI)
    out = tmp_path / 'lib'
    _run([src], out, kick=False)
    other = _person(out) / '其他数据'
    assert len([p for p in other.iterdir() if p.is_file()]) == 2
    scan = CK.inspect(str(out))
    it = {i['key']: i for i in scan['items']}
    assert it['dup']['n'] == 1 and not it['dup']['on']
    CK.run(scan, {'dup'}, log=Q, workers=1)
    assert len([p for p in other.iterdir() if p.is_file()]) == 1
    assert len(list((other / '重复副本').iterdir())) == 1
    assert (out / '重复资料清单_软件生成.xlsx').is_file()
    assert 'dup' not in {i['key'] for i in CK.inspect(str(out))['items'] if i['n']}
