# -*- coding: utf-8 -*-
"""保密检查:仓库里不许提交真实数据文件(流水、名单、密码本、归档记录、压缩包……)。

只看 git 跟踪的文件。测试样例等确需入库的,放在 tests/fixtures/ 或 e2e/fixtures/ 下,或写进 ALLOW(路径里含这些片段即放行)。
本地提交前也可以跑:python scripts/check_no_data.py
"""
import re
import subprocess
import sys

# 数据类文件:表格、压缩包、文档、数据库、归档 / 整理台账
DATA_EXT = re.compile(r'\.(xlsx|xlsm|xls|et|csv|zip|rar|7z|tar|gz|tgz|pdf|docx|doc|wps|db|sqlite|sqlite3|enc|jsonl)$',
                      re.I)
# 本工具 / 办案中产生、可能含个人信息的文件名
DATA_NAME = re.compile(r'名单|密码|归档记录|分类日志_|整理台账_|整理报告|整理历史|反馈核对表|文件名对照表|'
                       r'账户汇总_|流水总表_|共同对手\.|补充调取线索\.|流水组合\.json|人员往来_|原文件备份_|流水原件')
ALLOW = ('/e2e/fixtures/', 'tests/fixtures/', 'backend/services/identity_lookup/data/')


def main():
    files = subprocess.check_output(['git', 'ls-files', '-z'], text=True).split('\0')
    bad = [f for f in files if f and not any(a in '/' + f for a in ALLOW)
           and (DATA_EXT.search(f) or DATA_NAME.search(f.rsplit('/', 1)[-1]))]
    if bad:
        print('仓库里有数据类文件(可能含个人信息 / 案件材料),请移出仓库;'
              '确属测试样例的,加到 scripts/check_no_data.py 的 ALLOW:')
        for f in bad:
            print('  ' + f)
        sys.exit(1)
    print(f'保密检查通过:{len(files)} 个文件里没有数据类文件。')


if __name__ == '__main__':
    main()
