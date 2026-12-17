# -*- coding: utf-8 -*-
"""测试用的流水识别缓存放在临时目录,不碰本机 ~/.file_auto_classifier。"""
import os
import tempfile

os.environ.setdefault('FAC_CACHE_DIR', tempfile.mkdtemp(prefix='fac_cache_test_'))
os.environ.setdefault('FAC_TEMPLATE_FILE', os.path.join(tempfile.mkdtemp(prefix='fac_tpl_test_'), 'flow_templates.json'))
