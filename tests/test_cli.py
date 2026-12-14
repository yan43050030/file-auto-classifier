

def test_selftest_writes_ok(tmp_path):
    """打包后的自检(构建流程里启动 exe 时用):依赖、界面、解压、认流水、并行工作进程都通过才写 OK。"""
    import pytest
    pytest.importorskip('pandas')
    from fac import selftest
    out = tmp_path / 'st.txt'
    assert selftest.run(str(out)) == 0
    assert out.read_text(encoding='utf-8').splitlines()[0] == 'OK'
