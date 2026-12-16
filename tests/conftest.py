# -*- coding: utf-8 -*-
"""测试用的流水识别缓存放在临时目录,不碰本机 ~/.file_auto_classifier。"""
import os
import tempfile

os.environ.setdefault('FAC_CACHE_DIR', tempfile.mkdtemp(prefix='fac_cache_test_'))
