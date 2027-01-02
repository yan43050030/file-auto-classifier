# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""经第三方支付的实际对手：银行流水里对方是"财付通""支付宝""网联清算"，真正收付钱的人写在摘要 / 附言里：

    转给 孙七 / 转账给孙七 / 向孙七转账          → 孙七
    支付宝转账-周八 / 微信转账—周八 / 财付通-京东商城 → 周八 / 京东商城
    来自孙七的转账 / 孙七向你转账                  → 孙七
    吴九 借款归还（附言开头是名字、后面隔空格）       → 吴九

    消费；某某大药房连锁有限公司 / 抖音支付-某某服饰  → 店名
    消费 学业水平考试报名费                       → 只有缴费项目，没有商户名，写「经银联，缴费：……」
    扫二维码付款-给某某小吃店（对方写的是店主姓名）   → 买东西，不是给个人转账

认不出就不认（返回 ""），宁缺毋滥：只有对方是支付平台 / 清算机构时才找，个人姓名要以常见姓氏开头。
"""
from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache

PLATFORM_RE = re.compile(r"财付通|支付宝|网联|银联|云闪付|拉卡拉|快钱|易宝|京东支付|网银在线|通联支付|连连|汇付|宝付|"
                         r"翼支付|美团支付|抖音支付|度小满|百度钱包|清算|备付金|微信支付|微信|壹钱包|苏宁支付|随行付|乐刷|合利宝|盛付通|付临门|杉德|收钱吧|收单|商户消费款")
_PLAT_SHORT = (("财付通", "财付通（微信）"), ("微信", "财付通（微信）"), ("支付宝", "支付宝"), ("网联", "网联"),
               ("银联", "银联"), ("云闪付", "银联"))
# 不是对方名字的词：渠道、业务种类、平台本身
_STOP = re.compile(r"转账|支付|红包|提现|充值|还款|借款|代付|代收|收款|付款|消费|理财|零钱|余额|退款|网联|银联|财付通|"
                   r"支付宝|微信|清算|备付金|快捷|扫码|二维码|商户|客户|本人|自己|他人|对方|交易|跨行|手机|网银|"
                   r"转入|转出|汇款|入账|批量|代发|工资|分账|结算|在线|平台|钱包|账户|充提|备注|附言|摘要|用途|"
                   r"云闪付|信用卡|花呗|借呗|京东|美团|拼多多|淘宝|天猫|抖音")
_STOP_ORG = re.compile(r"转账|支付|红包|提现|充值|还款|代付|代收|收款|付款|消费|零钱|余额|退款|快捷|扫码|二维码")
# 以姓氏用字开头、但其实是用途的词：房租、水电费、车位款、金店、高考补课……
_PURPOSE = re.compile(r"(?:费|款|租|贷|税|债|票|券|奖金|押金|定金|订金|保证金|年金|佣金|现金|奖学金)$|"
                      r"^(?:水电|安装|车位|车辆|车险|金店|金额|高考|花店|花卉|米面|毛坯|汤药|包装|包车|石材|商品|商务|应付|应收|"
                      r"白酒|牛奶|沙发|全款|全额|经营|宣传|单位|门票|门面|温泉|封口|路桥|卫生|文具|文印|家具|家电|装修|施工|项目|"
                      r"年终|年货|双方|强制)|"
                      # 这些也可能是人名的前两个字（高中华、高铁军），只有整个词就是它时才算
                      r"^(?:高中|高铁|安全|文化|平安|元旦|成本|方案|时间|计划|全年|管理|常规|左右|房产|房屋|车款)$")
_TAIL = re.compile(r"^(?:借款|还款|货款|欠款|房租|租金|红包|转账|付款|收款|往来|归还|项目|工程|生活费|学费|钱|$)")
_ORG_END = r"(?:有限公司|公司|商城|商行|商店|超市|门市|店|厂|中心|部|酒店|医院|学校)"
_NAME = "[\u4e00-\u7683\u7685-\u9fa5\u00b7]{2,5}"          # 不含"的"（"来自李明的转账"）
_ORG = r"[一-龥A-Za-z0-9（）()]{2,30}?" + _ORG_END
_PATTERNS = [
    re.compile(rf"(?:转给|转账给|付款给|支付给|汇给|转至|转到)\s*[:：]?\s*({_ORG}|{_NAME})"),
    re.compile(rf"向\s*({_NAME})\s*(?:转账|付款|汇款)"),
    re.compile(rf"(?:来自|收到)\s*({_ORG}|{_NAME})\s*(?:的)?(?:转账|红包|付款|汇款)"),
    re.compile(rf"({_NAME})\s*(?:向你|向您)(?:转账|付款)"),
    re.compile(rf"(?:支付宝|微信|财付通|零钱|云闪付|网联|银联)\s*(?:转账|付款|收款|代付|支付|消费)?\s*[-—_－:：/]+\s*({_ORG}|{_NAME})"),
]
_LEAD = re.compile(rf"^({_NAME})\s+\S")


def is_platform(name: str) -> bool:
    return bool(name) and bool(PLATFORM_RE.search(name))


def platform_short(name: str) -> str:
    for k, v in _PLAT_SHORT:
        if k in (name or ""):
            return v
    m = PLATFORM_RE.search(name or "")
    return m.group(0) if m else ""


def _ok(cand: str) -> bool:
    from . import names as R
    c = cand.strip("·")
    if len(c) < 2:
        return False
    if re.search(_ORG_END + "$", c):
        core = re.sub(_ORG_END + "$", "", c)
        return len(core) >= 2 and not _STOP_ORG.search(core) and not PLATFORM_RE.search(c)
    if _STOP.search(c) or _PURPOSE.search(c):
        return False
    return len(c) <= 4 and R.is_person_name(c)


# 店铺、单位名的结尾，比 _ORG_END 宽：附言里的商户多半只写招牌
_SHOP_END = re.compile(r"(?:公司|集团|商城|商场|商行|商贸|商店|商铺|超市|便利|便利店|门市|百货|购物|广场|市场|菜场|店|厂|铺|坊|馆|楼|厅|阁|轩|吧|屋|中心|经营部|服务部|批发部|营业部|酒店|宾馆|旅馆|民宿|客栈|"
                       r"药房|药业|医院|诊所|门诊|卫生院|学校|大学|学院|中学|小学|幼儿园|培训|火锅|烧烤|小吃|快餐|早餐|面馆|餐饮|餐厅|饭店|食堂|烘焙|蛋糕|奶茶|咖啡|水果|生鲜|海鲜|熟食|烟酒|茶叶|茶业|"
                       r"服饰|服装|鞋业|珠宝|眼镜|数码|电器|家居|家具|建材|五金|文具|书城|书店|图文|打印|影院|影城|剧院|景区|公园|美容|美发|理发|造型|养生|足浴|洗浴|健身|俱乐部|会所|"
                       r"加油站|加气站|充电站|停车场|汽修|汽配|洗车|物业|合作社|工作室|事务所|驿站|工会|协会|基金会|管理局|管理处|管理所|委员会)$")
# 通道和业务种类：写在商户前面，去掉才是商户
_HEAD = re.compile(r"^(?:[（(【\[]?(?:特约|特约商户|商户|签约)[）)】\]]?|中国银联|银联在线|银联商务|银联|网联平台|网联|财付通支付|财付通|微信支付|微信|支付宝支付|支付宝|云闪付|京东支付|抖音支付|美团支付|拉卡拉|通联支付|快钱|易宝支付|易宝|度小满|翼支付|"
                   r"POS机?|pos机?|网上消费|消费支出|消费|快捷支付|快捷|网上支付|网关支付|无卡支付|无卡|手机支付|在线支付|支付|付款|代付|代收|转账|扫码付|扫码|跨行|境内|线上|线下|自助|二维码|有限公司|付?给(?=[\u4e00-\u9fa5]{3}))(?P<sep>[\s\-—_－–:：/,，.·*]*)")
_TRAIL = re.compile(r"(?:[\s\-—_－:：/,，]*(?:订单号?|单号|编号|NO\.?|流水)?[\s:：]*[A-Za-z]*\d{4,}.*|业务|平台商户|特约商户|商户)$")
_BRAND = ("美团外卖", "美团", "大众点评", "饿了么", "拼多多", "京东商城", "京东", "淘宝", "天猫", "抖音电商", "抖音", "快手", "小红书", "得物", "唯品会", "苏宁易购", "苏宁", "滴滴出行", "滴滴", "高德打车", "携程", "去哪儿", "飞猪", "同程",
          "铁路12306", "12306", "中国石化", "中石化", "中国石油", "中石油", "壳牌", "盒马", "山姆", "沃尔玛", "永辉", "大润发", "麦当劳", "肯德基", "星巴克", "瑞幸", "蜜雪冰城", "中国移动", "中国联通", "中国电信", "国家电网", "南方电网",
          "苹果", "华为", "小米", "顺丰", "哈啰", "青桔", "货拉拉", "盒马鲜生")
_FEE = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9（）()]{2,24}(?:费|税|缴款|学杂|报名|充值|缴存|罚款|保证金))$")
_NOT_FEE = re.compile(r"^(?:消费|付费|收费|手续费|话费充值消费)$|消费$|转账$")
_LABEL = re.compile(r"^(?:商户|特约商户|收单商户|商家|店铺|门店)(?:名称|全称|简称)?\s*[:：]\s*")
# 扫收款码付钱、到店消费：买东西，不是转账
SCAN_RE = re.compile(r"扫二维码|扫码付款|扫码支付|扫码收款|二维码付款|二维码收款|二维码支付|收款码|付款码|商户消费|商家消费|经营码|面对面收款|当面付")
_GIVE = re.compile(r"(?:付款|收款|支付|消费|二维码|扫码)\s*[-—_－:：]*\s*(?:付?给|收款方\s*[:：]?|至)\s*[:：]?\s*([^；;|,，\n]{2,40})")
_SEND = re.compile(r"转账|红包|转给|汇款|转入|转出")


@dataclass(frozen=True)
class Real:
    """kind：person 实际是个人；shop 店铺、单位；fee 只写了缴费项目；scan 扫码付给个人（小摊小店）；unknown 看不出；"" 对方就是本来写的那个。"""
    name: str = ""
    via: str = ""
    kind: str = ""
    fee: str = ""
    scan: bool = False

    @property
    def label(self) -> str:
        if self.kind == "fee":
            return f"经{self.via}，缴费：{self.fee}"
        if self.kind == "unknown":
            return f"经{self.via}，商户不明" if not self.fee else f"经{self.via}，对方不明"
        return f"{self.name}（经{self.via}）" if self.name and self.via else self.name


def _segs(text: str) -> list[str]:
    """带标签的备注（"附言：转给 孙七；用途：…"）按段看，去掉"列名："前缀。"""
    return [s for x in re.split(r"[；;|\n]", text or "") if (s := re.sub(r"^[一-龥/ ]{1,8}[:：]\s*", "", x).strip())]


def _bare(seg: str) -> tuple[str, bool]:
    """去掉前面的通道、业务种类和后面的订单号。第二个值：去掉的部分和剩下的之间有短横、冒号（「抖音支付-某某服饰」）。"""
    s, dash = seg.strip(), False
    for _ in range(6):
        m = _HEAD.match(s)
        if not m or m.end() >= len(s):
            break
        dash = bool(re.search(r"[-—_－–:：*]", m.group("sep")))
        s = s[m.end():]
    return _TRAIL.sub("", s).strip(" -—_－:：,，.*"), dash


def is_shop(name: str) -> bool:
    c = (name or "").strip()
    if len(re.sub(r"[^\u4e00-\u9fa5A-Za-z]", "", c)) < 2 or PLATFORM_RE.search(c) and not c.startswith(_BRAND):
        return False
    return c.startswith(_BRAND) or bool(_SHOP_END.search(re.sub(r"[（(][^（）()]*[）)]$", "", c)))


def _shop(text: str) -> str:
    for x in re.split(r"[；;|\n]", text or ""):
        m = _LABEL.match(x.strip())
        if m:
            c, _ = _bare(x.strip()[m.end():])
            if len(c) >= 2 and not is_platform(c) and not re.fullmatch(r"[\d\W]+", c):
                return c
    loose = ""
    for s in _segs(text):
        c, dash = _bare(s)
        for y in (c, *c.split()):                      # 「消费 某某药店 北京」：一段里空格隔开的也看
            y, d2 = _bare(y)
            if (len(y) >= 3 or y in _BRAND) and len(y) <= 40 and is_shop(y) and not _FEE.search(y):
                return y
        if dash and not loose and 2 <= len(c) <= 20 and re.search("[\u4e00-\u9fa5]{2}", c) and not _STOP.search(c) and not _PURPOSE.search(c) and not _FEE.search(c) and not is_platform(c):
            loose = c
    return loose


def _fee(text: str) -> str:
    for s in _segs(text):
        for y in (_bare(s)[0], *s.split()):
            m = _FEE.search(y)
            if m and not _NOT_FEE.search(m.group(1)):
                return m.group(1)
    return ""


@lru_cache(maxsize=60000)
def who(cp_name: str, text: str) -> Real:
    """这笔钱实际和谁来往。对方是通道的从摘要、附言里找；扫码付款的看「给」后面是店铺还是人。原始内容不改。"""
    cp, text = (cp_name or "").strip(), text or ""
    plat = is_platform(cp)
    via = platform_short(cp) if plat else ""
    if SCAN_RE.search(text):
        m = _GIVE.search(text)
        to = _bare(m.group(1))[0] if m else ""
        if to and to != cp and (is_shop(to) or not (_ok(to) or "*" in to) and len(to) > 2 and re.search("[\u4e00-\u9fa5]{2}", to)):
            return Real(to, via, "shop", scan=True)
        if not plat:
            return Real("", "", "scan", scan=True)
        if to:
            return Real(to, via, "person", scan=True)
    if not plat:
        return Real()
    n = _named(_segs(text))
    if n:
        return Real(n, via, "shop" if is_shop(n) else "person")
    n = _shop(text)
    if n:
        return Real(n, via, "shop")
    for s in _segs(text):                                # 「财付通-微信转账-王小明」
        c, dash = _bare(s)
        if dash and _ok(c):
            return Real(c, via, "person")
    n = _fee(text)
    if n:
        return Real("", via, "fee", n)
    return Real("", via, "unknown", "send" if _SEND.search(text) else "", scan=bool(SCAN_RE.search(text)))


def extract(cp_name: str, text: str) -> str:
    """对方是支付平台时，从摘要 / 附言里找实际对手；找不到返回 ""。"""
    r = who(cp_name or "", text or "")
    return r.name if r.via else ""


def to_person(cp_name: str, text: str) -> str:
    """寓意金额、节日这类只看个人之间的转账、红包：yes 是个人；maybe 看不准；no 买东西、缴费、付给单位。"""
    from . import names as R
    r = who(cp_name or "", text or "")
    if r.scan or r.kind in ("shop", "fee"):
        return "no"
    n = r.name or ("" if r.kind == "unknown" else (cp_name or "").strip())
    if r.kind == "person" or R.is_person_name(n):
        return "yes"
    if r.kind == "unknown":
        return "maybe" if r.fee else "no"
    if n and (is_shop(n) or R.is_org(n)):
        return "no"
    return "no" if re.search("消费|购物|缴费", text or "") and not _SEND.search(text or "") else "maybe"


def _named(segs: list[str]) -> str:
    """写明转给谁、谁转来的。"""
    for s in segs:
        for p in _PATTERNS:
            for m in p.finditer(s):
                c = m.group(1)
                # "转给孙七借款"：名字后面黏着别的词时，从长到短试，剩下的要像"借款 / 货款"这类说明
                for n in range(len(c), 1, -1):
                    if _ok(c[:n]) and _TAIL.match(c[n:]):
                        return c[:n]
    for s in segs:
        m = _LEAD.match(s)
        if m and _ok(m.group(1)):
            return m.group(1)
        # "网联代付 吴九 借款归还"：空格隔开的一段是人名、后面紧跟"借款 / 还款 / 货款……"
        toks = s.split()
        for a, b in zip(toks, toks[1:]):
            if _ok(a) and _TAIL.match(b) and b:
                return a
    return ""
