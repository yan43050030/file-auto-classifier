# -*- coding: utf-8 -*-
"""命令行模式:无界面批处理,可配合 Windows 计划任务自动处理固定收件目录。

示例(按人归档):
    python 文件自动分类工具.py -i 收件目录 -o 结果目录 --roster 名单.xlsx
    python 文件自动分类工具.py -i a.zip b.rar -o out --kw 张三 --kw 李四,110101199001011234

示例(文件整理):
    python 文件自动分类工具.py --mode organize -i D:\\下载 -o D:\\整理结果
    python 文件自动分类工具.py --mode organize -i E:\\ -o E:\\整理 --layout "{年}/{类别}"
    python 文件自动分类工具.py --undo "D:\\整理结果\\整理台账_20240115_103000.jsonl"
"""

import argparse
import os
import re
import sys
import threading

from . import VERSION, APP_NAME
from .roster import Roster
from .pipeline import JobOptions, run_job
from .organize import OrganizeOptions, run_organize, LAYOUT_PRESETS
from .rules import Rule
from .util import read_text_any_encoding


def build_parser():
    p = argparse.ArgumentParser(
        prog=APP_NAME,
        description=f'{APP_NAME} {VERSION} 命令行模式:'
                    f'解压压缩包并按人员归档。不带参数运行则打开图形界面。')
    p.add_argument('--mode', choices=['person', 'organize'], default='person',
                   help='person=按人归档(默认);organize=文件整理'
                        '(下载目录/移动硬盘按类型+时间整理)')
    p.add_argument('-i', '--input', nargs='+', metavar='路径',
                   help='压缩包/文件夹/文件(可多个)')
    p.add_argument('-o', '--out', metavar='目录', help='结果输出目录')
    p.add_argument('--undo', metavar='台账', dest='undo_journal',
                   help='撤销一次文件整理:传入结果目录里的「整理台账_*.jsonl」,'
                        '把文件全部还原回原位置')
    p.add_argument('--between', nargs=2, metavar=('甲方', '乙方'),
                   help='人员往来:统计归档库(-o)里甲方、乙方之间互相转了多少。每方写一个或几个人,'
                        '逗号分隔(文件夹名、姓名或证号;归档库里没有的写户名或账号),如 '
                        '--between "张三,王芳" 李四;可配合 --date-from / --date-to')
    p.add_argument('--date-from', default='', metavar='YYYY-MM-DD', help='人员往来:起始日期')
    p.add_argument('--date-to', default='', metavar='YYYY-MM-DD', help='人员往来:截止日期')
    p.add_argument('--claim-unclassified', metavar='归档库',
                   help='认领「未分类」:读里面的开户信息和流水,按户名 / 证件号 / 账号卡号放到人并清洗'
                        '(加 --dry-run 只列清单不移动)')
    p.add_argument('--dry-run', action='store_true', help='配合 --claim-unclassified / --checkup:只列清单,不改动')
    p.add_argument('--checkup', metavar='文件夹',
                   help='整理已有文件夹(归档库,或你自己分好的;自己分好的不搬动):体检(同步记录、跳过的大流水、没清洗的流水、旧透视表、过期汇总表、'
                        '未分类),然后处理默认勾选的各项(加 --dry-run 只体检;加 --with-claim 顺带认领未分类)')
    p.add_argument('--with-claim', action='store_true',
                   help='配合 --checkup:按现在的规则重新识别「未分类」(旧版归档的,连已归好的一起看),放到人')
    p.add_argument('--undo-checkup', metavar='文件夹', help='退回这个文件夹最近一次 --checkup 的整理')
    p.add_argument('--with-dup', action='store_true',
                   help='配合 --checkup:把重复的流水文件(副本 / 节选)挪进「银行流水/重复副本」(不删除)')
    p.add_argument('--extract-info', metavar='归档库',
                   help='人员信息表:从开户信息摘出姓名、证件号、各银行预留手机号、住址、工作单位、账号卡号,'
                        '生成《人员信息表》')
    p.add_argument('--export-package', metavar='归档库',
                   help='导出案件数据包:人员、账户、交易(已去重)、可疑交易、文件情况存成 CSV + manifest.json,'
                        '放在归档库的「案件数据包」里(用 -o 另指目录)')
    p.add_argument('--tidy-pending', metavar='归档库',
                   help='只整理这个归档库「待整理流水.json」里记着的大流水(上次跳过或没整理成的),别的不动')
    p.add_argument('--accounts-only', metavar='目录',
                   help='对已经分好类的文件夹补做账户汇总表 / 流水整理版,不解压不归档:'
                        '可传归档库、某人的文件夹,或任意放着流水的文件夹'
                        '(配合 --no-tidy-flows / --no-account-summary 只做其中一项)')
    p.add_argument('--roster', metavar='文件',
                   help='人员名单文件(txt 每行一人,或 Excel)')
    p.add_argument('--kw', action='append', default=[], metavar='关键字',
                   help='追加一个人员/关键字(格式同名单行:姓名[,证号][,曾用名]),可重复')
    p.add_argument('--each', action='store_true',
                   help='命中多个关键字时复制到每个文件夹(默认只归第一个)')
    p.add_argument('--no-auto-id', action='store_true',
                   help='关闭"按文件名中的身份证号自动分类"')
    p.add_argument('--no-auto-company', action='store_true',
                   help='关闭"按公司名称/统一社会信用代码自动分类"')
    p.add_argument('--no-empty-detect', action='store_true',
                   help='关闭"疑似空值":默认把小于阈值且无实质内容的反馈'
                        '放入此人目录下的「疑似空值」')
    p.add_argument('--organize-archive-libs', action='store_true',
                   help='文件整理时连「按人归档」的归档库(含 归档记录.jsonl)也一起整理'
                        '(默认保持不动)')
    p.add_argument('--no-short-names', action='store_true',
                   help='不精简文件名(默认精简为「【单位】信息_姓名_证号」,'
                        '原名记入文件名对照表)')
    p.add_argument('--no-account-summary', action='store_true',
                   help='不生成账户汇总表(默认在每人「银行流水」目录生成《账户汇总_姓名》:'
                        '账户数、各账户流水量、当前余额、合计余额)')
    p.add_argument('--no-lib-roster', action='store_true',
                   help='归档库里已有的人员/企业不自动算进名单(默认算:只写了姓名的新文件也能并进原文件夹)')
    p.add_argument('--no-auto-claim', action='store_true',
                   help='不按开户信息把「未分类」里的开户信息 / 流水自动放到人')
    p.add_argument('--no-extract-info', action='store_true',
                   help='不生成人员信息表(默认在归档库根目录生成《人员信息表》:姓名、证件号、手机号、住址、'
                        '工作单位,单位的信用代码、法定代表人、联系人……)')
    p.add_argument('--no-case-package', action='store_true',
                   help='不更新归档库里的「案件数据包」(默认每次归档后重写,Case Intel 选中归档库就能导入)')
    p.add_argument('--no-tidy-flows', action='store_true',
                   help='不做流水整理(默认在流水文件里加「整理后流水」「对手透视」和可拖动的数据透视表,原件留底在「银行流水/流水原件」)')
    p.add_argument('--empty-kb', type=int, default=10, metavar='KB',
                   help='疑似空值的大小阈值(KB),默认 10')
    p.add_argument('--unit-mode', choices=['category', 'subfolder', 'prefix', 'none'],
                   default='category',
                   help='人员/企业文件夹内怎么放:category=按资料类型分(疑似空值/银行流水/'
                        '其他数据)+文件名加【单位】(默认);subfolder=按单位建子文件夹;'
                        'prefix=只加【单位】前缀;none=不标注')
    p.add_argument('--content-match', action='store_true',
                   help='文件名未命中时读取 Excel/Word/PDF/文本内容匹配')
    p.add_argument('--split-excel', action='store_true',
                   help='一个 Excel 含多人数据时按行拆分,每人一份')
    p.add_argument('--dedup', action='store_true',
                   help='同一人员文件夹内按内容去重(跨单位重复反馈只留一份)')
    p.add_argument('--no-wrap', action='store_true', help='流水表一笔一行,长的内容不自动换行(默认换行)')
    p.add_argument('--mark-batch', action='store_true',
                   help='新放进归档库的文件名末尾标出是第几批,如「流水_张三_第3批.xlsx」')
    p.add_argument('--defer-big', action='store_true',
                   help='大流水(2 万笔以上)先搁置:这次不整理,记进待整理清单,以后用 --tidy-pending 整理')
    p.add_argument('--no-kick-dups', action='store_true',
                   help='不踢重复(默认:同一人名下内容相同的只留一份,其余放「重复副本」或不存放)')
    p.add_argument('--pw-file', action='append', default=[], metavar='txt',
                   help='密码本 txt(可重复)')
    p.add_argument('--auto-pw-txt', action='store_true',
                   help='把输入文件夹里的 txt 也当候选密码本(默认关;txt 仍照常分类)')
    p.add_argument('--no-auto-pw-txt', action='store_true',
                   help=argparse.SUPPRESS)          # 兼容旧参数,现在本就默认关闭
    p.add_argument('--delete-ok', action='store_true',
                   help='完成后删除已成功解压的原始压缩包(移入回收站)')
    p.add_argument('--no-smart', action='store_true',
                   help='关闭智能识别(自动发现高频人名 + 姓名↔证号推测)')
    p.add_argument('--smart-min-freq', type=int, default=10, metavar='N',
                   help='智能识别阈值:同一姓名至少出现在 N 个文件中(默认 10)')
    p.add_argument('--smart-exclude', action='append', default=[], metavar='词',
                   help='智能识别额外排除词(可重复;常见机构/地名/职务已内置排除)')
    g = p.add_argument_group('文件整理模式(--mode organize)')
    g.add_argument('--layout', default='{类别}/{年}', metavar='模板',
                   help='目录布局模板,可用 {类别}{年}{年月}{来源}{扩展名};'
                        '默认 "{类别}/{年}"')
    g.add_argument('--list-layouts', action='store_true',
                   help='列出内置布局模板后退出')
    g.add_argument('--copy', action='store_true',
                   help='复制而非移动(默认移动;整理硬盘用复制需双倍空间)')
    g.add_argument('--no-dup', action='store_true', help='不查重复文件')
    g.add_argument('--no-versions', action='store_true', help='不查旧版本/副本')
    g.add_argument('--no-junk', action='store_true', help='不查垃圾/临时文件')
    g.add_argument('--separate-large', action='store_true',
                   help='把大文件单独归入「大文件」文件夹')
    g.add_argument('--large-mb', type=int, default=100, metavar='MB',
                   help='大文件阈值(MB),默认 100')
    g.add_argument('--keep-empty-dirs', action='store_true',
                   help='整理后不清理空文件夹')
    g.add_argument('--date-mtime', action='store_true',
                   help='按年归类时只用文件修改时间(默认优先用照片拍摄时间/'
                        '文件名里的日期,更贴近文件的真实日期)')
    g.add_argument('--scan-only', action='store_true',
                   help='只体检不整理:仅统计重复/垃圾/旧版本并出报告,不动任何文件')
    g.add_argument('--purge', action='append', default=[],
                   choices=['可清理', '重复文件', '旧版本', 'all'],
                   help='整理完把该体检文件夹里的文件删到回收站(可重复;all=全部)')
    g.add_argument('--extract-archives', action='store_true',
                   help='顺带解开压缩包,把里面的文件也一起整理(压缩包本身仍归档)')
    g.add_argument('--no-keep-projects', action='store_true',
                   help='不保护代码/工程目录(默认会把含 .git/package.json/'
                        'requirements.txt 等标志的目录整体搬运,不打散)')
    g.add_argument('--min-dup-kb', type=int, default=10, metavar='KB',
                   help='查重最小体积(KB),默认 10;小于此体积的文件不查重,'
                        '避免空模板/配置文件被误判为重复。0=不限')
    g.add_argument('--include-hidden', action='store_true',
                   help='把隐藏文件(以 . 开头)也纳入整理')
    g.add_argument('--flat-buckets', action='store_true',
                   help='「重复文件/旧版本」桶内不再按原目录名分层(默认分层便于核对)')
    g.add_argument('--history', metavar='关键字',
                   help='在结果目录的整理历史里搜索文件(需配合 -o 指定目录)')
    g.add_argument('--rule', action='append', default=[], metavar='类型:值:目标',
                   help='自定义规则,如 contains:发票:财务票据 或 ext:psd:设计稿;'
                        '可重复,优先级高于类型布局')
    p.add_argument('-V', '--version', action='version',
                   version=f'{APP_NAME} {VERSION}')
    return p


def _load_roster(args):
    persons = []
    if args.roster:
        path = args.roster
        if not os.path.isfile(path):
            print(f'错误:名单文件不存在: {path}', file=sys.stderr)
            sys.exit(2)
        if path.lower().endswith(('.xlsx', '.xlsm')):
            persons.extend(Roster.from_excel(path).persons)
        else:
            text = read_text_any_encoding(path) or ''
            persons.extend(Roster.from_text(text).persons)
    if args.kw:
        persons.extend(Roster.from_text('\n'.join(args.kw)).persons)
    return Roster(persons)


def _ask_password_tty(name, attempt):
    if not sys.stdin.isatty():
        return None      # 非交互环境:跳过加密包(会进"解压失败")
    import getpass
    tip = '密码错误,请重新输入' if attempt > 1 else '需要解压密码'
    try:
        pwd = getpass.getpass(f'{tip} [{name}](直接回车跳过): ')
    except (EOFError, KeyboardInterrupt):
        return None
    return pwd or None


def _parse_rules(specs):
    """解析 --rule 类型:值:目标"""
    rules = []
    for spec in specs:
        parts = spec.split(':', 2)
        if len(parts) != 3 or not all(x.strip() for x in parts):
            print(f'错误:规则格式应为 类型:值:目标,收到 {spec!r}', file=sys.stderr)
            sys.exit(2)
        rules.append(Rule(parts[0].strip(), parts[1].strip(), parts[2].strip()))
    return rules


def _run_organize(args):
    opts = OrganizeOptions(
        inputs=args.input, out_dir=args.out,
        layout=args.layout,
        op_mode='copy' if args.copy else 'move',
        preview=False,                       # 命令行是无人值守场景,不弹预览
        rules=_parse_rules(args.rule),
        find_dup=not args.no_dup,
        find_versions=not args.no_versions,
        find_junk=not args.no_junk,
        separate_large=args.separate_large,
        large_threshold=max(0, args.large_mb) * 1024 * 1024,
        clean_empty_dirs=not args.keep_empty_dirs,
        date_source='mtime' if args.date_mtime else 'auto',
        scan_only=args.scan_only,
        extract_archives=args.extract_archives,
        keep_projects=not args.no_keep_projects,
        min_dup_size=max(0, args.min_dup_kb) * 1024,
        skip_hidden=not args.include_hidden,
        keep_origin_dir=not args.flat_buckets,
        library_mode="organize" if args.organize_archive_libs else "keep",
        purge=(['可清理', '重复文件', '旧版本'] if 'all' in args.purge
               else args.purge))
    result = {}
    run_organize(opts, log=print, progress=lambda *a: None,
                 cancel_event=threading.Event(), done_cb=result.update,
                 ask_password=_ask_password_tty)
    if result.get('cancelled'):
        sys.exit(130)
    sys.exit(1 if result.get('failed') else 0)


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.no_wrap:
        from . import screen
        screen.set_wrap(False)

    if args.list_layouts:
        print('内置目录布局模板(--layout):')
        for tpl, desc in LAYOUT_PRESETS:
            print(f'  {tpl:<16} {desc}')
        print('\n可用占位符: {类别} {年} {年月} {来源} {扩展名}')
        sys.exit(0)

    if args.history:
        from . import history
        if not args.out or not os.path.isdir(args.out):
            print('错误:--history 需要用 -o 指定整理结果目录。', file=sys.stderr)
            sys.exit(2)
        rows = history.search(args.out, args.history)
        if not rows:
            print(f'历史记录里没有匹配「{args.history}」的文件。')
            sys.exit(0)
        print(f'匹配 {len(rows)} 条:')
        for run_at, fname, src, dst, _cat in rows:
            print(f'  [{run_at.replace("T", " ")}] {fname}')
            print(f'      整理前: {src}')
            print(f'      整理后: {dst}')
        sys.exit(0)

    if args.between:
        from . import person_flows as PF
        if not args.out or not os.path.isdir(args.out):
            print('错误:--between 需要用 -o 指定归档库。', file=sys.stderr)
            sys.exit(2)
        sides = [PF.resolve_side(args.out, re.split(r'[,，;；、]+', x)) for x in args.between]
        try:
            res = PF.run(args.out, sides[0][0], sides[1][0], sides[0][1], sides[1][1],
                         args.date_from, args.date_to, log=print)
        except ValueError as e:
            print(f'错误:{e}', file=sys.stderr)
            sys.exit(2)
        out = PF.to_xlsx(res, PF.out_path(args.out, res))
        print(res['summary']['text'])
        print(f'已生成:{out}')
        sys.exit(0)

    if args.checkup:
        from . import checkup
        scan = checkup.inspect(args.checkup, pw_path=(args.pw_file or [''])[0])
        if scan['kind'] == 'missing':
            print(f'错误:目录不存在: {args.checkup}', file=sys.stderr)
            sys.exit(2)
        if scan['kind'] == 'folder':
            print('按你自己的分法就地整理:不搬动、不改名。要按人重新归档的,去掉 --checkup,把它作为输入目录运行。')
        print(f'体检:{scan["root"]}({scan["people"]} 个人员 / 企业)')
        for it in scan['items']:
            if it['n']:
                print(f'  要处理 [{"x" if it["on"] else " "}] {it["title"]}({it["n"]}):{it["detail"]}')
            else:
                print(f'  正常 {it["title"]}:{it["detail"]}')
        if not scan.get('todo'):
            print('  都做完了,没有要处理的。')
        from . import tidyup
        keys = {it['key'] for it in scan['items'] if it['on'] and not it.get('info')} - {'claim'}
        if args.with_dup:
            keys |= {it['key'] for it in scan['items'] if it['key'] == 'dup' and it['n']}
        ahead, pl = keys & tidyup.AHEAD, None
        want = any(it['key'] == 'claim' and it['n'] for it in scan['items'])
        if want and not args.with_claim:
            print('  (「重新识别 / 认领」加 --with-claim 才做;和 --dry-run 一起用只列清单)')
        if args.with_claim and want:
            if ahead and not args.dry_run:
                tidyup.run(args.checkup, ahead, summary=not args.no_account_summary, log=print)
            pl = tidyup.plan(scan['root'], log=print)
            for a, b in pl['renames']:
                print(f'  文件夹补全:{a} → {b}')
            for it in pl['items']:
                print(f'  [{"x" if it["on"] else " "}] {it["rel"]} → {it["newname"] if it["action"] == "name" else it["folder"]}({it["kind"]},{it["basis"]})'
                      + (f' 要核对:{it["why"]}' if it['why'] else ''))
            for x in pl['left']:
                print(f'  留在未分类:{x["rel"]}({x["why"]})')
            keys -= ahead
        if args.dry_run or not (keys or pl):
            sys.exit(0)
        res = tidyup.run(scan['root'] if pl else args.checkup, keys, the_plan=pl, summary=not args.no_account_summary, log=print,
                         scan=None if pl else scan, tidy=not args.no_tidy_flows)
        if res and res.get('backup'):
            print(f'改写前的文件存在 {res["backup"]};要退回:--undo-checkup "{scan["root"]}"')
        sys.exit(1 if res and res['failed'] else 0)

    if args.undo_checkup:
        from . import tidyup
        res = tidyup.undo(args.undo_checkup, log=print)
        sys.exit(0 if res and not res['failed'] else 1)

    if args.extract_info:
        from . import info_extract
        if not os.path.isdir(args.extract_info):
            print(f'错误:目录不存在: {args.extract_info}', file=sys.stderr)
            sys.exit(2)
        res = info_extract.run(args.extract_info, log=print)
        sys.exit(0 if res['out'] else 1)

    if args.export_package:
        from . import export_pkg
        if not os.path.isdir(args.export_package):
            print(f'错误:目录不存在: {args.export_package}', file=sys.stderr)
            sys.exit(2)
        res = export_pkg.export(args.export_package, out_dir=args.out or None, log=print)
        sys.exit(0 if res.get('out') else 1)

    if args.claim_unclassified:
        from . import claim
        if not os.path.isdir(args.claim_unclassified):
            print(f'错误:目录不存在: {args.claim_unclassified}', file=sys.stderr)
            sys.exit(2)
        pl = claim.plan(args.claim_unclassified, log=print)
        for it in pl['items']:
            print(f'  {it["rel"]} → {it["folder"]}({it["kind"]},{it["basis"]})')
        for x in pl['left']:
            print(f'  留在未分类:{x["rel"]}({x["why"]})')
        if getattr(args, 'dry_run', False):
            sys.exit(0)
        res = claim.run(args.claim_unclassified, summary=not args.no_account_summary,
                        tidy=not args.no_tidy_flows, log=print, the_plan=pl)
        sys.exit(1 if res['failed'] else 0)

    if args.tidy_pending:
        from . import accounts
        if not os.path.isdir(args.tidy_pending):
            print(f'错误:目录不存在: {args.tidy_pending}', file=sys.stderr)
            sys.exit(2)
        res = accounts.run_pending(args.tidy_pending, summary=not args.no_account_summary, log=print)
        sys.exit(1 if res['failed'] else 0)

    if args.accounts_only:
        from . import accounts
        if not os.path.isdir(args.accounts_only):
            print(f'错误:目录不存在: {args.accounts_only}', file=sys.stderr)
            sys.exit(2)
        if args.no_account_summary and args.no_tidy_flows:
            print('错误:账户汇总表和流水整理版都关掉了,没有要做的。', file=sys.stderr)
            sys.exit(2)
        res = accounts.run_on_folder(args.accounts_only, summary=not args.no_account_summary,
                                     tidy=not args.no_tidy_flows, log=print)
        sys.exit(1 if res['failed'] else 0)

    if args.undo_journal:
        from .undo import undo
        if not os.path.isfile(args.undo_journal):
            print(f'错误:台账文件不存在: {args.undo_journal}', file=sys.stderr)
            sys.exit(2)
        stats = undo(args.undo_journal, log=print,
                     cancel=threading.Event())
        sys.exit(1 if stats.get('failed') else 0)

    if not args.input or not args.out:
        print('错误:需要 -i 输入 与 -o 输出目录'
              '(或用 --undo 撤销、--list-layouts 查看布局)。', file=sys.stderr)
        sys.exit(2)

    if args.mode == 'organize':
        _run_organize(args)
        return

    roster = _load_roster(args)
    if len(roster) == 0 and args.no_auto_id and args.no_auto_company:
        print('错误:没有名单/关键字,又关闭了身份证号和企业识别,无法分类。',
              file=sys.stderr)
        sys.exit(2)

    opts = JobOptions(
        inputs=args.input, out_dir=args.out, roster=roster,
        copy_to_each=args.each, auto_id=not args.no_auto_id,
        auto_company=not args.no_auto_company,
        empty_detect=not args.no_empty_detect, empty_max_kb=args.empty_kb,
        short_names=not args.no_short_names,
        account_summary=not args.no_account_summary,
        tidy_flows=not args.no_tidy_flows,
        lib_roster=not args.no_lib_roster,
        extract_info=not args.no_extract_info,
        case_package=not args.no_case_package,
        auto_claim=not args.no_auto_claim,
        unit_mode=args.unit_mode,
        content_match=args.content_match, split_excel=args.split_excel,
        dedup=args.dedup, kick_dups=not args.no_kick_dups, defer_big=args.defer_big, batch_mark=args.mark_batch,
        auto_pw_txt=args.auto_pw_txt and not args.no_auto_pw_txt, pw_files=args.pw_file,
        delete_ok=args.delete_ok,
        intelligent=not args.no_smart,
        intelligent_min_freq=args.smart_min_freq,
        intelligent_exclude=args.smart_exclude)

    result = {}

    def done(summary):
        result.update(summary)

    run_job(opts,
            log=print,
            progress=lambda phase, cur, total: None,
            ask_password=_ask_password_tty,
            cancel_event=threading.Event(),
            done_cb=done)

    if result.get('cancelled'):
        sys.exit(130)
    sys.exit(1 if result.get('failed') else 0)


if __name__ == '__main__':
    main()
