# -*- coding: utf-8 -*-
"""配置持久化:记住上次的输出目录、选项、人员名单;支持保存/加载任务模板。"""

import json
import os

CONF_DIR = os.path.join(os.path.expanduser('~'), '.file_auto_classifier')
CONF_FILE = os.path.join(CONF_DIR, 'config.json')
TEMPLATE_DIR = os.path.join(CONF_DIR, 'templates')

DEFAULTS = {
    'out_dir': '',
    'roster_text': '',
    'multi_hit': 'first',        # first | each
    'auto_id': True,
    'auto_company': True,        # 按公司名称/统一社会信用代码自动归档
    'empty_detect': True,        # 小且无实质内容的反馈 → 此人目录/疑似空值
    'empty_max_kb': 10,
    'unit_mode': 'category',     # category | subfolder | prefix | none
    'out_fixed': False,          # 输出目录固定为归档库
    'short_names': True,         # 精简文件名(【单位】信息_姓名_证号)
    'account_summary': True,     # 银行流水目录生成《账户汇总_姓名》
    'tidy_flows': True,          # 流水文件里加整理后流水 / 对手透视(原件留底在 流水原件)
    'lib_roster': True,          # 归档库里已有的人自动算进名单
    'org_out_dir': '',           # 文件整理的结果目录(和归档库分开记)
    'org_out_fixed': False,
    'layout_v46': True,          # 已完成 V4.6 布局迁移的标记
    'pw_txt_v502': True,         # 已完成 V5.0.2 "txt 不默认当密码本" 迁移的标记
    'preview': True,             # 试运行预览(先看清单再执行),默认开更稳妥
    'content_match': False,
    'split_excel': False,
    'dedup': False,
    'kick_dups': True,           # 重复的踢出去(同一人名下内容相同的只留一份,其余进「重复副本」)
    'batch_mark': False,         # 新放进来的文件名末尾标「_第3批」
    'wrap_v516': True,           # 自动换行改成默认打开(V5.15.0 默认关),已迁移的标记
    'wrap_text': True,          # 流水表里长的内容自动换行(见 screen)
    'defer_big': False,          # 大流水先搁置(归档时不整理,记进待整理清单)
    'auto_pw_txt': False,        # txt 也当候选密码本(默认关:txt 常常就是反馈材料)
    'pw_file': '',
    'delete_ok': False,
    'rules': [],                 # [{'rule_type':...,'value':...,'target':...,'enabled':...},...]
    'intelligent': True,         # 智能识别高频人名 + 姓名-证号关联
    'intelligent_min_freq': 10,  # 同一姓名至少出现在多少个文件中才算候选人名
    'intelligent_exclude': '',   # 用户自定义排除词(逗号分隔,如项目名/专案名)
    # ---- 「文件整理」模式 ----
    'work_mode': 'person',       # person=按人归档 | organize=文件整理
    'org_layout': '{类别}/{年}',
    'org_op_mode': 'move',       # move | copy
    'org_large_mb': 100,
    'org_dup': True,
    'org_versions': True,
    'org_junk': True,
    'org_empty': True,
    'org_large': False,
    'org_preview': True,
    'org_smart_date': True,
    'org_scan_only': False,
    'org_extract': False,
    'org_keep_proj': True,
    'org_hidden': False,
    'org_min_dup_kb': 10,
    'extract_limits': {},      # 解压上限(空 = 默认值,见 extract_limits.DEFAULTS)
    'sus_rules': {},           # 可疑交易粗筛门槛(空 = 默认值,见 suspicious.DEFAULTS)
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONF_FILE, 'r', encoding='utf-8') as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            for k in DEFAULTS:
                if k in saved:
                    cfg[k] = saved[k]
            # V4.6 起推荐「按资料类型分」;老配置里的旧默认值迁移一次
            if 'layout_v46' not in saved and saved.get('unit_mode') == 'subfolder':
                cfg['unit_mode'] = 'category'
            # V5.0.2 起 txt 不再默认当密码本;老配置里的旧默认值迁移一次
            if 'wrap_v516' not in saved:
                cfg['wrap_text'] = True
            if 'pw_txt_v502' not in saved:
                cfg['auto_pw_txt'] = False
    except Exception:
        pass
    return cfg


LOCKED = False      # Case Intel 打开的这一次不改平时的设置(见 gui_link)


def save_config(cfg: dict):
    if LOCKED:
        return
    try:
        os.makedirs(CONF_DIR, exist_ok=True)
        with open(CONF_FILE, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def template_dir() -> str:
    os.makedirs(TEMPLATE_DIR, exist_ok=True)
    return TEMPLATE_DIR


def save_template(path: str, cfg: dict):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def load_template(path: str) -> dict:
    with open(path, 'r', encoding='utf-8') as f:
        d = json.load(f)
    return d if isinstance(d, dict) else {}
