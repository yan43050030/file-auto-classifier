# -*- coding: utf-8 -*-
"""导出「案件数据包」:把归档库里已经认好的东西存成 CSV + JSON,给 Case Intel 或别的工具直接用,
不用再从原始流水重新识别一遍。

包里有(都是 UTF-8 带 BOM 的 CSV,Excel 直接打开不乱码;另有一份 JSON 汇总):
  manifest.json      说明:哪个软件哪个版本、什么时候、从哪个归档库导出,各文件有几行、字段说明
  人员.csv           各人员 / 企业的登记信息(和《人员信息表.xlsx》「按人汇总」同一套)
  账户.csv           每人名下账户(有流水的来自流水,只在开户信息里出现的也列出)
  交易.csv           每人全部交易,已跨文件去重(和账户汇总、流水查看同一口径),附来源文件和行号
  可疑交易.csv       粗筛结果(和账户汇总表「可疑交易」页同一套规则、同样的门槛)
  文件情况.csv       每份文件的识别情况:笔数、余额对得上几笔、收支方向从哪来、认列来源、重复情况
  疑似重复.csv       模糊去重判为同一笔、只算了一次的交易,两边的文件和行号
只读归档库,不改动任何文件。数据包里有流水和身份信息,请和归档库一样保管。
"""

import csv
import json
import os
import time

from . import VERSION

FORMAT = 'fac-case-package/1'


def _w(path, head, rows):
    with open(path, 'w', encoding='utf-8-sig', newline='') as fp:
        w = csv.writer(fp)
        w.writerow(head)
        for r in rows:
            w.writerow(['' if v is None else str(v) for v in r])
    return len(rows)


def export(lib, out_dir=None, log=print, progress=None, cancel=None):
    """→ {'kind': 'package', 'out': 目录, 'people': n, 'accounts': n, 'transactions': n, ...}"""
    from . import flow_view as FV
    from . import info_extract as IE
    from . import accounts as A
    from .library import Library, SPECIAL_FOLDERS

    lib = os.path.normpath(lib)
    stamp = time.strftime('%Y%m%d_%H%M%S')
    out = out_dir or os.path.join(lib, f'案件数据包_{stamp}')
    os.makedirs(out, exist_ok=True)

    def step(msg, i, n):
        if progress:
            progress(msg, i, max(n, 1))

    # 1. 人员
    log('案件数据包:摘录人员信息……')
    recs = IE.collect(lib, log=lambda *_a: None)
    people_rows, _rev = IE.summarize(recs) if recs else ([], [])
    n_people = _w(os.path.join(out, '人员.csv'), IE.HEAD_SUM, people_rows)

    # 2. 每人的账户、交易、可疑交易、文件情况
    acc_head = ['人员文件夹', '银行', '户名', '账号', '卡号', '币种', '情况', '起始日期', '截止日期', '笔数',
                '收入', '支出', '当前余额', '余额日期', '来源文件']
    tx_head = ['人员文件夹', '日期', '时间', '银行', '本方账号/卡号', '收付', '金额', '余额', '对方户名', '对方账号',
               '摘要/类型', '粗筛提示', '来源文件', '原表行号',
               # 以下是识别结果的原样字段,给 Case Intel 直接入库用(不用再解析原始流水)
               '交易类型(原)', '渠道(原)', '摘要(原)', '对方手机号', '对方证件号', '外币代码', '原表日期', '原表时间',
               '原表各列(JSON)']
    sus_head = ['人员文件夹', '类型', '日期', '时间', '本方账户', '收付', '金额', '对方户名', '对方账号', '摘要',
                '为什么列出', '来源文件', '原表行号']
    fq_head = ['人员文件夹', '文件', '类型', '结果', '笔数', '余额对得上', '余额核对笔数', '收支方向来自',
               '推断不出方向笔数', '认列', '与其他文件重叠(未重复计算)', '其中模糊判定', '文件内完全相同行组数', '说明']
    fz_head = ['人员文件夹', '留下的文件', '行号', '没算的文件', '行号', '本方账号', '日期', '时间(两边)', '金额',
               '对方户名', '对方账号', '余额(两边)']
    acc_rows, tx_rows, sus_rows, fq_rows, fz_rows = [], [], [], [], []
    try:
        folders = sorted(f for f in Library(lib).existing if f not in SPECIAL_FOLDERS)
    except Exception:
        folders = []
    folders = [f for f in folders if os.path.isdir(os.path.join(lib, f, A.FLOW_SUB))]
    for i, f in enumerate(folders):
        if cancel is not None and cancel.is_set():
            return {'kind': 'package', 'out': '', 'cancelled': True}
        step(f'案件数据包:{f}', i, len(folders))
        try:
            d = FV.load_person(os.path.join(lib, f), cancel=cancel)
        except A.Cancelled:
            return {'kind': 'package', 'out': '', 'cancelled': True}
        except Exception as e:  # noqa: BLE001 —— 一个人读不了不影响别人
            log(f'  [提示] {f} 读取失败,跳过:{e}')
            continue
        for a in d['accounts']:
            acc_rows.append([f, a.get('bank', ''), a.get('name', ''), a.get('account', ''), a.get('card', ''),
                             a.get('currency', ''), a.get('status', ''), a.get('first', ''), a.get('last', ''),
                             a.get('count', ''), a.get('in', ''), a.get('out', ''), a.get('balance', ''),
                             a.get('balance_date', ''), '、'.join(a.get('files') or [])])
        for x in d['records']:
            src = x.get('_src') or {}
            try:
                raw = json.dumps(src.get('raw') or {}, ensure_ascii=False, default=str)
            except Exception:
                raw = '{}'
            tx_rows.append([f, x['date'], x['time'], x['bank'], x['own'], x['dir'], f"{x['amount']:.2f}",
                            '' if x['balance'] in (None, '') else x['balance'], x['counterpart'], x['cp_account'],
                            x['remark'], x['flag'], x['file'], x['row'],
                            src.get('tx_type') or '', src.get('channel') or '', src.get('remark') or '',
                            src.get('counterpart_phone') or '', src.get('counterpart_id_card') or '',
                            src.get('_fx') or '', src.get('legacy_date') or '', src.get('legacy_time') or '', raw])
        for s in d['suspicious']:
            sus_rows.append([f, s['kind'], s['date'], s['time'], s['own'], s['dir'], f"{s['amount']:.2f}",
                             s['counterpart'], s['cp_account'], s['remark'], s['why'], s['file'], s['row']])
        for fi in d['files']:
            q = fi.get('quality') or {}
            fq_rows.append([f, fi['file'], fi.get('kind', ''), '计入' if fi.get('ok') else '未计入',
                            fi.get('rows', ''), q.get('balance_ok', ''), q.get('balance_checked', ''),
                            q.get('direction_source', ''), q.get('direction_unsure', ''), q.get('mapping_source', ''),
                            fi.get('dup', ''), fi.get('fuzzy_dup', ''), q.get('inner_dup_groups', ''),
                            fi.get('error', '') or ';'.join(fi.get('warnings') or [])])
        for z in d.get('fuzzy_dups') or []:
            fz_rows.append([f, z['kept_file'], z['kept_row'], z['file'], z['row'], z['account'], z['date'],
                            z['time'], z['amount'], z['counterpart'], z['cp_account'], z['balance']])

    counts = {
        '人员.csv': n_people,
        '账户.csv': _w(os.path.join(out, '账户.csv'), acc_head, acc_rows),
        '交易.csv': _w(os.path.join(out, '交易.csv'), tx_head, tx_rows),
        '可疑交易.csv': _w(os.path.join(out, '可疑交易.csv'), sus_head, sus_rows),
        '文件情况.csv': _w(os.path.join(out, '文件情况.csv'), fq_head, fq_rows),
        '疑似重复.csv': _w(os.path.join(out, '疑似重复.csv'), fz_head, fz_rows),
    }
    from . import suspicious as SU
    manifest = {
        'format': FORMAT, 'tool': '文件自动分类工具', 'version': VERSION,
        'created': time.strftime('%Y-%m-%d %H:%M:%S'), 'library': lib,
        'people_folders_with_flows': len(folders), 'files': counts,
        'suspicious_rules': SU.rules(),
        'notes': ['金额单位:元;收入为正、支出为负(交易.csv 的「金额」带符号)。',
                  '交易已跨文件去重:同一账户分几次调取、时间段重叠的只算一次(含时间 / 余额写法不同的同一笔,见疑似重复.csv)。',
                  '理财 / 基金 / 证券 / 定期的买进赎回照常在交易.csv 里列出;账户.csv 的收入、支出不含这部分。',
                  '可疑交易只是粗筛,不下结论。',
                  '交易.csv 后几列(交易类型(原)……原表各列(JSON))是识别结果的原样字段,'
                  'Case Intel「从归档库导入 → 导入案件数据包」直接用它们入库,不用再解析原始流水。'],
        'columns': {'人员.csv': IE.HEAD_SUM, '账户.csv': acc_head, '交易.csv': tx_head, '可疑交易.csv': sus_head,
                    '文件情况.csv': fq_head, '疑似重复.csv': fz_head},
    }
    with open(os.path.join(out, 'manifest.json'), 'w', encoding='utf-8') as fp:
        json.dump(manifest, fp, ensure_ascii=False, indent=1)
    log(f'已导出案件数据包:{out}(人员 {counts["人员.csv"]} 行,账户 {counts["账户.csv"]} 个,'
        f'交易 {counts["交易.csv"]} 笔,可疑交易 {counts["可疑交易.csv"]} 笔)')
    return {'kind': 'package', 'out': out, 'people': counts['人员.csv'], 'accounts': counts['账户.csv'],
            'transactions': counts['交易.csv'], 'suspicious': counts['可疑交易.csv'], 'files': counts}
