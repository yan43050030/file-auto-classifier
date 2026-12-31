# -*- coding: utf-8 -*-
"""需要核对:不是靠名单或文件名里的证号直接认出来的,醒目列出,不拦流程。"""
import os
import sys
import zipfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fac.idcard import check_digit
from fac.roster import Roster
from fac.pipeline import JobOptions, run_job

ID_A = '11010119900307851' + check_digit('11010119900307851')
ID_B = '32010219851212001' + check_digit('32010219851212001')


def run(opts, confirm=None):
    logs, result = [], {}
    run_job(opts, log=logs.append, progress=lambda *a: None,
            ask_password=lambda n, a: None, done_cb=result.update, confirm_cb=confirm)
    return logs, result


def _zips(tmp_path):
    src = tmp_path / '收件'
    (src / '张三').mkdir(parents=True)
    with zipfile.ZipFile(src / '公安局反馈.zip', 'w') as z:
        z.writestr('张三_户籍.txt', 'a')                       # 名单 + 文件名:不用核对
        z.writestr(f'{ID_B}_流水.txt', 'b')                    # 文件名证号:不用核对
        z.writestr('张三李四合同.txt', 'c')                    # 同时两个人:只放第一个,要核对
    (src / '张三' / '工商银行查询结果.txt').write_text('d', encoding='utf-8')  # 按文件夹名推测
    return src


def test_doubts_listed_in_summary_log_and_report(tmp_path):
    src = _zips(tmp_path)
    out = tmp_path / '结果'
    opts = JobOptions([str(src)], str(out),
                      Roster.from_text(f'张三,{ID_A}\n李四,{ID_B}\n'), unit_mode='subfolder')
    logs, res = run(opts)
    assert not res['cancelled'] and res['files'] == 4
    reasons = {d['fname']: d['reason'] for d in res['doubts']}
    assert set(reasons) == {'张三李四合同.txt', '工商银行查询结果.txt'}, reasons
    assert '只放到了第一个' in reasons['张三李四合同.txt']
    assert '文件夹' in reasons['工商银行查询结果.txt']
    # 不拦流程:照常归档
    assert (out / f'张三_{ID_A}' / '公安局反馈' / '张三李四合同.txt').exists()
    text = '\n'.join(logs)
    assert '需要核对 2 个' in text and '[需核对] 张三李四合同.txt' in text
    import openpyxl
    wb = openpyxl.load_workbook(out / '反馈核对表_软件生成.xlsx')
    assert wb.sheetnames[:2] == ['反馈核对表', '本次需要核对']
    ws = wb['本次需要核对']
    assert '需要核对 2 个' in ws['A1'].value and '未分类 0 个' in ws['A1'].value
    names = {ws.cell(r, 1).value for r in range(5, ws.max_row + 1)}
    assert {'张三李四合同.txt', '工商银行查询结果.txt'} <= names


def test_manual_fix_in_preview_removes_doubt_and_is_counted(tmp_path):
    src = _zips(tmp_path)
    out = tmp_path / '结果'

    def confirm(plan):
        for pi in plan:
            if pi.fname == '张三李四合同.txt':
                pi.targets = [f'李四_{ID_B}']
                pi.via += '·手改'
        # 需要核对的排在预览最前由界面负责,这里只看标记
        assert sum(1 for pi in plan if pi.doubt) == 2
        return True
    opts = JobOptions([str(src)], str(out), Roster.from_text(f'张三,{ID_A}\n李四,{ID_B}\n'),
                      unit_mode='subfolder', preview=True)
    _logs, res = run(opts, confirm)
    assert res['manual'] == 1
    assert [d['fname'] for d in res['doubts']] == ['工商银行查询结果.txt']


def test_name_only_merge_into_library_is_flagged(tmp_path):
    out = tmp_path / '结果'
    first = tmp_path / '第一批'
    first.mkdir()
    (first / f'王五_{ID_A}_户籍.txt').write_text('a', encoding='utf-8')
    run(JobOptions([str(first)], str(out), Roster.from_text(f'王五,{ID_A}'), unit_mode='subfolder'))
    second = tmp_path / '第二批'
    second.mkdir()
    (second / '王五_房产.txt').write_text('b', encoding='utf-8')
    (second / f'王五_{ID_A}_车辆.txt').write_text('c', encoding='utf-8')
    _logs, res = run(JobOptions([str(second)], str(out), Roster.from_text(''),
                                unit_mode='subfolder', lib_roster=True))
    flagged = {d['fname']: d['reason'] for d in res['doubts']}
    assert '王五_房产.txt' in flagged and '按姓名并入' in flagged['王五_房产.txt']
    assert f'王五_{ID_A}_车辆.txt' not in flagged


def test_pw_book_inside_library_or_inputs_is_warned(tmp_path):
    from fac.pipeline import pw_book_risk
    lib = tmp_path / '归档库'
    mat = tmp_path / '材料'
    lib.mkdir(); mat.mkdir()
    assert '归档库' in pw_book_risk(str(lib / '密码.txt'), str(lib), [str(mat)])
    assert '材料文件夹' in pw_book_risk(str(mat / 'sub' / '密码.txt'), str(lib), [str(mat)])
    assert pw_book_risk(str(tmp_path / '个人' / '密码.txt'), str(lib), [str(mat)]) == ''
    # 名字相近的兄弟目录不算"在里面"
    assert pw_book_risk(str(tmp_path / '材料2' / '密码.txt'), str(lib), [str(mat)]) == ''
    # 跑一次:日志和结果里都有提醒
    (mat / '张三.txt').write_text('a', encoding='utf-8')
    pw = mat / '密码.txt'
    pw.write_text('123', encoding='utf-8')
    logs, res = run(JobOptions([str(mat)], str(lib), Roster.from_text('张三'), pw_files=[str(pw)]))
    assert res.get('pw_risk') and any('[提醒] 密码.txt' in l for l in logs)
