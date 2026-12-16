# -*- coding: utf-8 -*-
"""流水识别缓存:同一份文件第二次直接取缓存,结果一样;程序版本变了不用旧缓存;坏了照常重新识别。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
pytest.importorskip('pandas')


@pytest.fixture
def cache(tmp_path, monkeypatch):
    from fac import parse_cache as PC
    monkeypatch.setenv('FAC_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.delenv('FAC_NO_CACHE', raising=False)
    PC.stats.update(hit=0, miss=0)
    return PC


def test_second_parse_hits_cache(cache):
    from flow_samples import icbc_csv
    b = icbc_csv()
    p1 = cache.parse_flow('a.csv', b)
    assert cache.stats == {'hit': 0, 'miss': 1}
    p2 = cache.parse_flow('b.csv', b)
    assert cache.stats['hit'] == 1 and p2.filename == 'b.csv'
    assert len(p1.res.records) == len(p2.res.records) > 0
    assert p1.res.records[0]['amount'] == p2.res.records[0]['amount']
    # 改动取出来的结果不影响缓存
    p2.res.records.clear()
    assert len(cache.parse_flow('c.csv', b).res.records) == len(p1.res.records)


def test_summary_same_with_cache(cache, tmp_path):
    from flow_samples import ccb_xlsx, opening_xlsx
    from fac import accounts as A
    d = tmp_path / '张三' / '银行流水'; d.mkdir(parents=True)
    (d / '建行流水.xlsx').write_bytes(ccb_xlsx())
    (d / '开户信息.xlsx').write_bytes(opening_xlsx())
    r1 = A.summarize(A.flow_files(str(d)))
    hits0 = cache.stats['hit']
    r2 = A.summarize(A.flow_files(str(d)))
    assert cache.stats['hit'] >= hits0 + 2
    assert r1['total'] == r2['total']
    assert [a.get('account') for a in r1['accounts']] == [a.get('account') for a in r2['accounts']]


def test_new_engine_ignores_old_and_broken_file_reparsed(cache, monkeypatch):
    from flow_samples import icbc_csv
    b = icbc_csv()
    cache.parse_flow('a.csv', b)
    monkeypatch.setattr(cache, '_tag', 'other')
    cache.parse_flow('a.csv', b)
    assert cache.stats['hit'] == 0 and cache.stats['miss'] == 2
    import hashlib
    p = cache._path('flow', hashlib.sha1(b).hexdigest())
    with open(p, 'wb') as fp:
        fp.write(b'garbage')
    assert cache.parse_flow('a.csv', b).res.records
    cache.prune()
    assert not os.path.isdir(os.path.join(cache.cache_dir(), cache.__dict__.get('_old', 'x')))


def test_no_cache_env(cache, monkeypatch):
    from flow_samples import icbc_csv
    monkeypatch.setenv('FAC_NO_CACHE', '1')
    cache.parse_flow('a.csv', icbc_csv())
    cache.parse_flow('a.csv', icbc_csv())
    assert cache.stats['hit'] == 0
    assert not os.path.isdir(cache.cache_dir())
