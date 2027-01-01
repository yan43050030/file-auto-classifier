# -*- coding: utf-8 -*-
"""从 Case Intel 仓库同步流水识别核心到 fac/flowcore/。

文件自动分类工具的「账户汇总」「流水整理」用的是 Case Intel 同一套流水识别代码
(各银行格式、借贷方向、余额、本方账号……),这里原样拷过来,只改 import 路径,
并把依赖数据库的部分换成从源文件里摘出的纯函数。Case Intel 改了识别规则后,
在本仓库根目录运行:

    python scripts/sync_flowcore.py /path/to/case-intel

会重新生成 fac/flowcore/ 下的文件,并把来源提交号写进 SOURCE.txt。
只想看看 Case Intel 那边的识别规则变没变(不改文件):

    python scripts/sync_flowcore.py --check /path/to/case-intel
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DST = ROOT / "fac" / "flowcore"
HEADER = "# -*- coding: utf-8 -*-\n# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;\n# 需要改识别规则请改 Case Intel 再同步。\n"


def _extract(src: str, start_pat: str, end_pat: str) -> str:
    s = re.search(start_pat, src, re.M)
    e = re.search(end_pat, src[s.start():], re.M)
    part = src[s.start(): s.start() + e.start()] if e else src[s.start():]
    return re.sub(r"(?:\n@[^\n]*)+\s*$", "\n", part)          # 下一个函数的装饰器不属于这一段


def main(ci: Path) -> None:
    svc = ci / "backend" / "services"
    DST.mkdir(parents=True, exist_ok=True)

    sp = (svc / "statement_parser.py").read_text("utf-8")
    sp = sp.replace("from backend.services import acct_norm as _acct_norm",
                    "from . import acct_norm as _acct_norm")
    sp = sp.replace("from backend.services.acct_norm import", "from .acct_norm import")
    sp = sp.replace("from backend.services.branch_lib import canonical_bank",
                    "from .bankname import canonical_bank")
    sp = sp.replace("from backend.services.fund_review import rules as R",
                    "from . import names as R")
    assert "backend." not in sp, "statement_parser 里还有未替换的 backend 依赖"
    (DST / "statement_parser.py").write_text(HEADER + sp, "utf-8")

    mt = (svc / "materials.py").read_text("utf-8")
    mt = mt.replace("from backend.services import statement_parser as SP", "from . import statement_parser as SP")
    mt = mt.replace("from backend.services.acct_norm import", "from .acct_norm import")
    assert "backend." not in mt, "materials 里还有未替换的 backend 依赖"
    (DST / "materials.py").write_text(HEADER + mt, "utf-8")

    an = (svc / "acct_norm.py").read_text("utf-8")
    assert "backend." not in an
    (DST / "acct_norm.py").write_text(HEADER + an, "utf-8")

    tm = (svc / "tx_merge.py").read_text("utf-8")
    tm = tm.replace("from backend.services.acct_norm import", "from .acct_norm import")
    assert "backend." not in tm, "tx_merge 里还有未替换的 backend 依赖"
    (DST / "tx_merge.py").write_text(HEADER + tm, "utf-8")

    fl = (svc / "flow_layout.py").read_text("utf-8")
    assert "backend." not in fl
    (DST / "flow_layout.py").write_text(HEADER + fl, "utf-8")

    # 存取现判断;支付平台后面的实际对手(数据库行用的两个函数不带)
    ck = (svc / "cash_kind.py").read_text("utf-8")
    assert "backend." not in ck
    (DST / "cash_kind.py").write_text(HEADER + ck, "utf-8")
    rc = (svc / "real_cp.py").read_text("utf-8")
    db = _extract(rc, r"^@lru_cache\(maxsize=20000\)\ndef _plat", r"^def to_person")
    rc = rc.replace(db, "").replace("from backend.services.fund_review import rules as R", "from . import names as R")
    assert "backend." not in rc, "real_cp 里还有未替换的 backend 依赖"
    (DST / "real_cp.py").write_text(HEADER + rc, "utf-8")

    ki = (svc / "known_info.py").read_text("utf-8")
    ki = ki.replace("from backend.services.acct_norm import", "from .acct_norm import")
    assert "backend." not in ki, "known_info 里还有未替换的 backend 依赖"
    (DST / "known_info.py").write_text(HEADER + ki, "utf-8")

    bl = (svc / "branch_lib.py").read_text("utf-8")
    part = _extract(bl, r"^_BANKS = \[", r"^def norm_name")
    (DST / "bankname.py").write_text(
        HEADER + '"""银行名称归一(摘自 Case Intel branch_lib.canonical_bank,不含数据库部分)。"""\n'
        "from __future__ import annotations\n\nimport re\nimport unicodedata\nfrom functools import lru_cache\nfrom typing import Optional\n\n"
        + part.rstrip() + "\n", "utf-8")

    rl = (svc / "fund_review" / "rules.py").read_text("utf-8")
    part = _extract(rl, r"^_ORG_WORDS = ", r"^# 企业名称")
    (DST / "names.py").write_text(
        HEADER + '"""人名 / 单位名判断(摘自 Case Intel fund_review.rules)。"""\n'
        "from __future__ import annotations\n\nimport re\nfrom functools import lru_cache\n\n" + part.rstrip() + "\n", "utf-8")

    # 农历换算 + 特殊日期 / 特定金额(账户汇总「可疑交易」页粗筛节日转账用,与资金审查同一套)
    lu = (svc / "lunar.py").read_text("utf-8")
    assert "backend." not in lu
    (DST / "lunar.py").write_text(HEADER + lu, "utf-8")
    part = _extract(rl, r"^LOVE_AMOUNTS: ", r"^_ORG_WORDS = ")
    part = re.sub(r"\n# ═+\n# 三、[^\n]*\n# ═+\n*$", "\n", part.rstrip() + "\n")
    part = part.replace("from backend.services import lunar as _L", "from . import lunar as _L")
    assert "backend." not in part
    (DST / "festivals.py").write_text(
        HEADER + '"""特定金额、特殊日期(摘自 Case Intel fund_review.rules)。"""\n'
        "from __future__ import annotations\n\nfrom datetime import date\nfrom typing import Optional\n\n"
        "# ═══════════════════════════════════════════════════════════\n# 一、特定金额\n"
        "# ═══════════════════════════════════════════════════════════\n"
        "# 金额以\"分\"为单位。\n" + part.rstrip() + "\n", "utf-8")

    # 理财 / 证券 / 定期 往返判断:关键词摘自资金审查(money_follow,那里还依赖数据库,只取词表)
    mf = (svc / "flow_analysis" / "money_follow.py").read_text("utf-8")
    part = _extract(mf, r"^_KW_FEE = ", r"^def _norm_name")
    (DST / "fundwords.py").write_text(
        HEADER + '"""资金性质关键词(摘自 Case Intel flow_analysis.money_follow,不含数据库部分)。"""\n'
        "from __future__ import annotations\n\nimport re\nfrom functools import lru_cache\nfrom typing import Optional\n\n"
        "from . import acct_norm as _acct_norm\n\n" + part.rstrip() + "\n", "utf-8")
    fk = (svc / "fund_kinds.py").read_text("utf-8")
    fk = fk.replace("from backend.services.flow_analysis.money_follow import", "from .fundwords import")
    assert "backend." not in fk, "fund_kinds 里还有未替换的 backend 依赖"
    (DST / "fund_kinds.py").write_text(HEADER + fk, "utf-8")

    qt = (svc / "quick_tools.py").read_text("utf-8")
    qt = qt.replace("from backend.services import statement_parser as SP",
                    "from . import statement_parser as SP")
    qt = qt.replace("from backend.services import cash_kind", "from . import cash_kind")
    qt = qt.replace("from backend.services import fund_kinds as FK",
                    "from . import fund_kinds as FK")
    qt = qt.replace("from backend.services import flow_layout as FL",
                    "from . import flow_layout as FL")
    qt = qt.replace("from backend.services.acct_norm import", "from .acct_norm import")
    qt = qt.replace("from backend.services.known_info import", "from .known_info import")
    # 只冻结表头行,左边的列不冻结(用户要求)
    good = "ws.freeze_panes = ws.cell(row=header_row + 1, column=1)"
    assert good in qt, "quick_tools._style 冻结的写法变了,请更新 sync_flowcore.py"
    # tidy_one 保存前留一个钩子:本工具在同一个工作簿里加数据透视表,省一次读写
    t = ("def tidy_one(fname: str, b: bytes, drop_mode: str = \"delete\", sort_time: bool = False,\n"
         "             known: Optional[Known] = None) -> ")
    assert t in qt, "quick_tools.tidy_one 的签名变了,请更新 sync_flowcore.py"
    qt = qt.replace(t, "def tidy_one(fname: str, b: bytes, drop_mode: str = \"delete\", sort_time: bool = False,\n"
                       "             known: Optional[Known] = None, on_book: Optional[Callable] = None, on_tables: Optional[Callable] = None) -> ")
    i = qt.index("def tidy_one(")
    j = qt.index("    return _save(wb), report\n", i)
    qt = qt[:j] + "    if on_book is not None:\n        on_book(wb)\n" + qt[j:]
    # on_tables:整理之前改各张流水表的列(补本方账号、卡号)
    a = "    if not tables:\n        return None, [{"
    k = qt.index(a, i)
    qt = qt[:k] + "    if on_tables is not None:\n        tables = on_tables(tables)\n" + qt[k:]
    # 钩子已经挑出流水表、补好了列(跨文件的依据更全),Case Intel 自带的挑表和补全就不再做一遍
    for a, b in (("        if r.records and not any(_n(h) in _NOT_FLOW for h in t[2]):\n",
                  "        if r.records and (on_tables is not None or not any(_n(h) in _NOT_FLOW for h in t[2])):\n"),
                 ("    tables = _fill_known(_with_own(tables, b, fname), parsed, known)\n",
                  "    if on_tables is None:\n        tables = _fill_known(_with_own(tables, b, fname), parsed, known)\n")):
        assert qt.count(a) == 1, "quick_tools.tidy_one 的写法变了,请更新 sync_flowcore.py"
        qt = qt.replace(a, b)
    # 拆出 stats_from_parsed:本工具自己读文件、跨文件去重后再统计
    a = ("def account_stats(files: list[tuple[str, bytes]]) -> dict:\n"
         "    parsed = parse_all(files)\n")
    assert a in qt, "quick_tools.account_stats 的开头变了,请更新 sync_flowcore.py"
    qt = qt.replace(a, "def account_stats(files: list[tuple[str, bytes]]) -> dict:\n"
                       "    return stats_from_parsed(parse_all(files))\n\n\n"
                       "def stats_from_parsed(parsed: list[Parsed]) -> dict:\n")
    assert "backend." not in qt
    (DST / "quick_tools.py").write_text(HEADER + qt, "utf-8")

    (DST / "__init__.py").write_text(
        '# -*- coding: utf-8 -*-\n"""Case Intel 的流水识别核心(同步副本,见 scripts/sync_flowcore.py)。"""\n', "utf-8")
    try:
        rev = subprocess.check_output(["git", "-C", str(ci), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        rev = "unknown"
    (DST / "SOURCE.txt").write_text(f"case-intel {rev}\n", "utf-8")
    print(f"已同步到 {DST}(case-intel {rev[:7]})")


def check(ci: Path) -> int:
    """生成到临时目录和现有的比;有不一样的返回 1。"""
    global DST
    cur = DST
    with tempfile.TemporaryDirectory() as d:
        DST = Path(d)
        try:
            main(ci)
            diff = [p.name for p in sorted(DST.glob("*.py"))
                    if not (cur / p.name).is_file() or p.read_bytes() != (cur / p.name).read_bytes()]
        finally:
            DST = cur
    print("需要重新同步:" + "、".join(diff) if diff else "识别代码一致,不用同步")
    return 1 if diff else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--check":
        sys.exit(check(Path(args[1])))
    if len(args) != 1:
        sys.exit("用法: python scripts/sync_flowcore.py [--check] /path/to/case-intel")
    main(Path(args[0]))
