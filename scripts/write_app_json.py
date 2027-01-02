# -*- coding: utf-8 -*-
"""便携版文件夹里的 app.json:Case Intel 靠它认出本软件(见 联动协议.md)。用法:python scripts/write_app_json.py 路径"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fac import VERSION  # noqa: E402
from fac.handoff import APP  # noqa: E402

if __name__ == '__main__':
    Path(sys.argv[1]).write_text(json.dumps({'app': APP, 'version': VERSION, 'handoff': 1, 'exe': '文件自动分类工具.exe'},
                                            ensure_ascii=False, indent=1), 'utf-8')
