# -*- coding: utf-8 -*-
"""内置 UnRAR.exe 的版本与哈希:防止被替换(供应链)。升级 UnRAR 时同时改这里和 README。"""
import hashlib
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNRAR_VERSION = '7.23.0'
UNRAR_SHA256 = '0d3715001790f0fd18d3e850f947b540530b2d2deb9a2e6a9e84f2ed7b234235'


def test_unrar_exe_unchanged():
    path = os.path.join(ROOT, 'UnRAR.exe')
    data = open(path, 'rb').read()
    assert hashlib.sha256(data).hexdigest() == UNRAR_SHA256, \
        'UnRAR.exe 与登记的哈希不一致:如果是有意升级,请核对来源后同时更新本测试和 README'
    assert ('FileVersion\0\0' + UNRAR_VERSION).encode('utf-16-le')[:-2] in data or \
        UNRAR_VERSION.encode('utf-16-le') in data


def test_readme_records_unrar_hash():
    readme = open(os.path.join(ROOT, 'README.md'), encoding='utf-8').read()
    assert UNRAR_SHA256 in readme and UNRAR_VERSION in readme
