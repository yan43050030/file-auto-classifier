# -*- coding: utf-8 -*-
# 本文件由 scripts/sync_flowcore.py 从 Case Intel 同步生成,请勿手改;
# 需要改识别规则请改 Case Intel 再同步。
# -*- coding: utf-8 -*-
"""协查反馈资料的识别：房产、车辆、保险、信托理财、企业登记、税务、征信、通信、出行、银联……

一个文件里的每张表按**列名**认类型（不看文件名、不看表名），逐行读成记录；再从记录里得出
「谁名下有什么财产、和谁什么关系、去过哪里、电话住址单位是什么」。

  read_book(内容, 文件名)  → Book：records 逐行记录、unknown 没认出的表、bank 交给流水 / 开户链路的表
  from_row(类型, 表, 行号, 内容) → 同样的记录（案件数据包「协查资料.csv」用）
  facts(records)          → {assets, limits, relations, trips, info, sends, pool, queries}
  pool_pick(pool, others) → 关系人名单里值得列出来的人（疑似近亲属、别处也出现过的）

记录的标识只按「类型 + 这一行的内容」算，查询文书号、反馈单位、反馈时间不算在内：同一行放在哪个文件里、
从哪条路导入，标识都一样，导入时据此不重复。同一文件里真有几行一模一样的，按第几次出现区分。

本文件会被「文件自动分类工具」整份同步过去，只依赖 statement_parser，不碰数据库。原表的值不改写。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from functools import lru_cache
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable, Optional

from . import statement_parser as SP
from .acct_norm import drop_mark

G_HOUSE, G_CAR, G_INS, G_TRUST, G_CORP, G_TAX, G_CREDIT, G_PHONE, G_CDR, G_TRIP, G_UPAY, G_BANK, G_ID, G_SEND, G_OTHER = (
    "房产土地", "车辆", "保险", "理财信托证券", "企业登记", "税务发票", "征信", "通信登记", "话单", "出行住宿",
    "银联", "银行附加信息", "户籍婚姻社保", "寄递外卖", "其他")
GROUPS = (G_ID, G_HOUSE, G_CAR, G_INS, G_TRUST, G_CORP, G_TAX, G_CREDIT, G_PHONE, G_CDR, G_TRIP, G_SEND, G_UPAY, G_BANK, G_OTHER)


@dataclass(frozen=True)
class T:
    """一种表。need：必须都有的列（一项里几个写法任一即可）；name / id：这一行说的是谁；
    link：靠哪一列挂到同文件的上级表；inherit：从上级表带过来的列（下级表自己没写是谁、哪张保单）。"""
    key: str
    name: str
    group: str
    need: tuple
    who: tuple = ()
    who_id: tuple = ()
    link: str = ""
    parent: str = ""
    inherit: tuple = ()


_Q, _QID = ("名称",), ("证件号码",)          # 协查平台每行开头的查询对象
_DOC = ("身份证号", "身份证号码", "公民身份号码", "证件号码")            # 「证件号码」可能是护照号，先认身份证
_PLATE = ("号牌号码", "车牌号码", "车牌号", "号牌", "机动车号牌号码")
_HOTEL = ("旅馆名称", "酒店名称", "宾馆名称", "旅店名称", "住宿场所名称")
_VIN = ("车辆识别代号", "车架号", "车辆识别代码", "车架号码", "VIN", "识别代码")
_NAME = ("姓名", "名称", "人员姓名", "对象名称")
_ID = ("证件号码", "身份证号", "身份证号码", "公民身份号码", "证件号", "身份号码")

TYPES: tuple[T, ...] = (
    # 房产土地
    T("land_owner", "土地所有权", G_HOUSE, ("不动产单元号", "宗地面积", "权利性质"), _Q, _QID),
    T("land_use", "土地使用权", G_HOUSE, ("不动产单元号", ("使用权面积(平方米)", "使用权面积")), _Q, _QID),
    T("house", "房地产权", G_HOUSE, (("房地坐落", "坐落", "房屋坐落", "房产地址", "房屋地址", "不动产坐落"),
                                 ("建筑面积(平方米)", "建筑面积", "房屋面积", "面积"),
                                 ("不动产权证号", "产权证号", "房产证号", "不动产单元号", "权利人", "产权人", "规划用途", "房屋性质", "合同编号")),
      ("名称", "权利人", "权利人名称", "产权人", "所有权人", "买受人", "姓名"),
      ("证件号码", "权利人证件号码", "权利人证件号", "产权人证件号码", "身份证号", "买受人证件号码")),
    T("mortgage", "不动产抵押", G_HOUSE, ("抵押人", ("被担保主债权数额", "债权数额", "抵押方式"), ("坐落", "不动产单元号")), _Q, _QID),
    T("seizure", "不动产查封", G_HOUSE, ("查封机关", ("查封文号", "查封类型"), ("坐落", "不动产单元号")), _Q, _QID),
    # 车辆
    T("vehicle", "机动车登记", G_CAR, (_PLATE, ("车辆品牌", "品牌型号", "中文品牌", "车辆型号", "厂牌型号", "品牌", *_VIN, "发动机号")),
      ("机动车所有人", "所有人", "车主", "车主姓名", "所有权人", "名称", "姓名"),
      ("所有人证件号码", "身份证明号码", "车主证件号码", "证件号码", "身份证号", "身份证号码")),
    T("driver", "驾驶证", G_CAR, ("准驾车型", ("初次领证日期", "有效期止", "驾驶证状态")), ("姓名",), _ID),
    T("violation", "交通违章", G_CAR, (("违法时间", "违章时间"), ("违法行为", "违章行为"), ("违法地址", "违法地点", "违章地点", "违章地址")),
      ("当事人", "驾驶人", "姓名"), ("驾驶证号", *_ID)),
    # 保险
    T("policy", "保险保单", G_INS, ("保单号", "保险公司名称", ("保险产品名称", "险种名称")),
      ("自然人对象名称", "机构名称", "投保人", "投保人名称"), ("自然人证件号码", "统一社会信用代码", "投保人证件号码")),
    T("policy_person", "保单人员", G_INS, ("保单序号", "人员类别", "人员证件号码"), ("投保人名称", "被保险人名称", "受益人名称"),
      ("人员证件号码",), "保单序号", "policy", ("保单号", "保险公司名称", "保险产品名称")),
    T("claim", "保险理赔", G_INS, ("赔案号", ("赔付金额", "出险时间")), (), (), "保单序号", "policy",
      ("自然人对象名称", "自然人证件号码", "保单号", "保险公司名称")),
    T("policy_target", "保险标的", G_INS, ("订单号", "订单来源", "航班号")),
    # 理财信托证券
    T("trust_contract", "信托合同", G_TRUST, ("信托登记系统产品编码", "信托合同编号", ("委托人全称", "初始委托人全称"), "受益人全称"),
      ("委托人全称", "初始委托人全称"), ("委托人证件号码", "委托人证件号码(产品登记号/备案号)", "初始委托人证件号码",
                               "初始委托人证件号码(产品登记号/备案号)"),
      "信托登记系统产品编码", "trust_product", ("信托机构名称", "信托产品名称")),
    T("trust_end", "信托终止", G_TRUST, ("信托登记系统产品编码", "清算日期"), (), (), "信托登记系统产品编码", "trust_product",
      ("信托机构名称", "信托产品名称")),
    T("trust_right", "信托受益权结构", G_TRUST, ("信托登记系统产品编码", "受益权序号"), (), (), "信托登记系统产品编码",
      "trust_product", ("信托产品名称",)),
    T("trust_bank", "信托银行账户", G_TRUST, ("信托登记系统产品编码", "银行账户账号")),
    T("trust_sec", "信托证券账户", G_TRUST, ("信托登记系统产品编码", "证券资金账户账号")),
    T("trust_product", "信托产品", G_TRUST, ("信托登记系统产品编码", "信托产品名称", "信托机构名称")),
    T("wealth_hold", "理财持有", G_TRUST, ("产品登记编码", "持有日期", "持有金额"), (), (), "产品登记编码", "wealth_product",
      ("名称", "证件号码", "机构名称", "机构证件号码", "产品名称", "发行机构")),
    T("wealth_invest", "理财产品投向", G_TRUST, ("产品登记编码", "投资资产名称"), (), (), "产品登记编码", "wealth_product", ("产品名称",)),
    T("wealth_product", "理财产品", G_TRUST, ("产品登记编码", "产品名称", "发行机构"), ("名称", "机构名称"), ("证件号码", "机构证件号码")),
    T("bank_wealth", "银行金融理财", G_TRUST, ("金融理财名称", ("资产总数额", "数量/份额/金额")), _Q, _QID),
    T("bank_wealth_acct", "银行理财账户", G_TRUST, ("理财账号", "理财卡号", "账户状态"), _Q, _QID),
    T("securities", "证券持仓", G_TRUST, (("证券代码", "股票代码"), ("持有数量", "持仓数量", "证券余额", "股份余额", "持股数量", "证券数量")),
      ("客户姓名", "账户名称", "持有人名称", "股东姓名", *_NAME), _ID),
    # 企业登记
    T("corp", "企业基本信息", G_CORP, ("主体身份代码", "注册号", "成立日期", "经营范围"), _Q, _QID),
    T("corp_code", "统一社会信用代码登记", G_CORP, ("统一社会信用代码", "机构名称", "机构类型", "登记机关"), _Q, _QID),
    T("holder", "自然人出资", G_CORP, ("自然人姓名", "自然人证件号码", ("认缴出资额(万元)", "认缴出资额")), ("自然人姓名",), ("自然人证件号码",)),
    T("holder_corp", "非自然人出资", G_CORP, ("投资人/主管部门名称", "证照编号"), ("投资人/主管部门名称",), ("证照编号",)),
    T("officer", "主要人员", G_CORP, ("主要人员姓名", "职务"), ("主要人员姓名",), ("证件号码/代表证编号",)),
    T("finance_head", "财务负责人", G_CORP, ("财务负责人姓名",), ("财务负责人姓名",), ("财务负责人证件号码",)),
    T("liaison", "联络员", G_CORP, ("联络员姓名",), ("联络员姓名",), ("联络员证件号码",)),
    T("corp_change", "变更备案", G_CORP, ("变更事项", "变更前内容", "变更后内容"), _Q, _QID),
    T("corp_permit", "许可信息", G_CORP, ("许可文件编号", "许可内容"), _Q, _QID),
    T("corp_branch", "分支机构", G_CORP, ("分支机构名称",), _Q, _QID),
    T("corp_liq_member", "清算成员", G_CORP, ("清算组成员", "清算信息编号"), _Q, _QID),
    T("corp_liq", "清算信息", G_CORP, ("清算信息编号", "清算完结情况"), _Q, _QID),
    T("corp_revoke", "吊销信息", G_CORP, ("吊销日期", "吊销机关"), _Q, _QID),
    T("corp_cancel", "注销信息", G_CORP, ("注销日期", "注销原因", "公告日期"), _Q, _QID),
    T("corp_foreign", "外资补充信息", G_CORP, ("主体身份代码", "投资总额(万元)"), _Q, _QID),
    T("corp_farm", "农专补充信息", G_CORP, ("主体身份代码", "农民成员数"), _Q, _QID),
    T("corp_domestic", "内资补充信息", G_CORP, ("主体身份代码", "隶属关系", "经营方式"), _Q, _QID),
    # 税务发票
    T("tax", "税务缴纳", G_TAX, ("税种名称", "应纳税额"), ("纳税人名称",), ("社会信用代码", "纳税人识别号")),
    T("invoice_goods", "发票货物", G_TAX, ("发票序号", "货物金额"), (), (), "发票序号", "invoice", ("发票代码", "发票号码", "销货方名称", "购货方名称")),
    T("invoice", "增值税发票", G_TAX, ("发票代码", "发票号码", "价税合计"), ("纳税人名称",), ("社会信用代码", "纳税人识别号")),
    T("tax_person", "税务登记", G_TAX, ("姓名", "纳税人识别号", "居住地址"), ("姓名",), ("证件号码",)),
    T("tax_job", "税务任职", G_TAX, ("单位名称", "职务名称")),
    # 通信
    T("phone_reg", "手机号登记", G_PHONE, (("号码", "电话号码", "手机号码"), "使用人姓名", "使用人证件号码"), ("使用人姓名",), ("使用人证件号码",)),
    T("cdr", "话单", G_CDR, (("本机号码", "本方号码", "用户号码"), ("对方号码", "对端号码"), ("呼叫开始时间", "通话开始时间", "开始时间", "通话时间"))),
    # 出行住宿
    T("flight_log", "航班进出港", G_TRIP, (("旅客中文姓名", "旅客姓名"), "航班号", "起飞机场三字码", "到达机场三字码"), ("旅客中文姓名", "旅客姓名"),
      ("旅客证件号", "旅客证件号码", "证件号码")),
    T("flight_leave", "民航离港", G_TRIP, (("旅客中文姓名", "旅客姓名"), "航班号", "起飞港站", "到达航站"), ("旅客中文姓名", "旅客姓名"), _DOC),
    T("flight_book", "民航订票", G_TRIP, (("旅客中文名", "旅客中文姓名"), "航班号", "起飞机场", "到达机场", "客票状态"), ("旅客中文名", "旅客中文姓名"), _DOC),
    T("rail_sale", "铁路售票", G_TRIP, ("姓名", ("车号", "车次"), "发站", "到站", "车票状态"), ("姓名",), _DOC),
    T("exit_doc", "出入境证件", G_TRIP, ("姓名", "证件种类", "签发日期", ("前往地国家/地区", "签发机关"), ("截止日期", "有效期至")), ("姓名",), _DOC),
    T("flight", "航班", G_TRIP, (("乘机人中文名", "旅客姓名", "乘机人"), ("承运航班号", "市场航班号", "航班号")), ("乘机人中文名", "旅客姓名", "乘机人"),
      ("乘机人证件号码", "证件号码", "旅客证件号码")),
    T("train_with", "铁路同行客票", G_TRIP, ("同行人姓名", "同行车次"), ("同行人姓名",), ("证件号码",)),
    T("train_mate", "铁路同行人", G_TRIP, ("同行人序号", "同行人姓名", "手机号码"), ("同行人姓名",), ("证件号码",)),
    T("train", "铁路客票", G_TRIP, ("乘车人姓名", "列车车次"), ("乘车人姓名",), ("证件号码",)),
    T("train_pay", "铁路购票支付", G_TRIP, ("车票序号", "交易订单号"), (), (), "车票序号", "train", ("乘车人姓名", "证件号码", "票号")),
    T("rail_reg", "12306 注册", G_TRIP, ("注册人姓名", "手机号码"), ("注册人姓名",), ("证件号码",)),
    T("rail_contact", "12306 常用联系人", G_TRIP, ("注册序号", "乘客姓名"), ("乘客姓名",), ("证件号码",), "注册序号", "rail_reg", ("注册人姓名",)),
    T("border", "出入境", G_TRIP, (("出入境日期", "出入境时间", "出境时间"), ("口岸", "出入口岸", "出入境口岸", "前往国家地区", "前往地")), _NAME, _ID),
    T("hotel", "住宿", G_TRIP, (_HOTEL, ("入住时间", "入住日期")), _NAME, _DOC),
    # 寄递、外卖：表里不写查的是谁，按文件名
    T("express", "寄递", G_SEND, (("运单号", "快递单号", "邮件号"), ("收货人姓名", "收件人姓名", "收件姓名", "收件人"), ("收货人地址", "收件人地址", "收件地址"))),
    T("takeout", "外卖订单", G_SEND, (("外卖订单号", "订单号", "虚拟身份类型"), ("收货人", "收货人姓名"), "收货地址", ("商家名称", "卖家名称"))),
    # 银联
    T("upay_tx", "银联交易", G_UPAY, ("受理机构代码", "系统跟踪号", "交易金额", "商户代码")),
    T("upay_card", "银联卡", G_UPAY, ("银行卡号", "所属发卡银行", "卡属性")),
    T("upay_merchant", "银联商户", G_UPAY, ("商户代码", "商户名称", "商户通讯地址")),
    # 银行附加信息
    T("bank_customer", "银行客户信息", G_BANK, ("客户名称", ("联系手机", "住宅地址"), ("代办人姓名", "法人代表")), ("客户名称", "查询对象名称", "名称"),
      ("证件号码_2", "证件号码", "证照号码")),          # 前一个「证件号码」是查询条件，按卡号查时空着
    T("bank_measure", "账户强制措施", G_BANK, ("措施序号", "冻结开始日"), ("查询对象名称", "名称"), _QID),
    T("bank_right", "账户共有权优先权", G_BANK, ("权利序号", "权利人姓名"), ("查询对象名称", "名称"), _QID),
    T("bank_sub", "关联子账户", G_BANK, ("子账户序号", "子账户账号"), ("查询对象名称", "名称"), _QID),
    # 公安电子档案、关系人评分
    T("profile", "人员电子档案", G_ID, ("人员电子档案",), ("姓名",), ("身份证号码", "身份证号", "公民身份号码")),
    T("closeness", "关系人评分", G_ID, ("姓名", "综合评分", ("同住址", "同户号", "铁路同乘车", "同乘机", "同住宿")), ("姓名",), _DOC),
    T("degree", "学历学位", G_ID, ("姓名", "最高学历", "最高学位"), ("姓名",), _DOC),
    # 户籍婚姻社保（户籍基本信息在公安电子档案第一页，走 profile；单独反馈的户籍表和社保、公积金没有拿到过样表，按常见列名认）
    T("hukou", "户籍", G_ID, (("姓名", "人员姓名"), _ID, ("户籍地址", "户籍所在地", "户籍地", "户口所在地", "住址", "户号", "与户主关系"), ("民族", "与户主关系", "出生日期", "户号")),
      _NAME, _ID),
    T("marriage", "婚姻登记", G_ID, (("男方姓名", "男方"), ("女方姓名", "女方"), ("登记日期", "登记时间", "结婚登记日期", "业务类型"))),
    T("social", "社保", G_ID, (("参保单位", "缴费单位", "单位名称"), ("缴费基数", "险种类型", "参保险种", "险种")), _NAME, _ID),
    T("housing_fund", "公积金", G_ID, (("公积金账号", "个人公积金账号", "公积金余额", "缴存基数", "月缴存额"),), _NAME, _ID),
    # 协查平台的查询清单：查了哪些单位、哪些反馈了、有没有结果
    T("query_list", "查询情况汇总", G_OTHER, (("协查单位", "查询单位"), "查询项", ("查询状态", "是否有结果")), ("名称", "姓名", "查询对象名称", "查询主体名称"),
      ("查询号码", "证件号码")),
    # 征信（分段报告，另走 _credit）
    T("credit_base", "征信基本情况", G_CREDIT, ("性别", "学历", "就业状况")),
    T("credit_phone", "征信手机号", G_CREDIT, ("手机号码", "信息更新日期")),
    T("credit_marriage", "征信婚姻", G_CREDIT, ("婚姻状况", "配偶姓名")),
    T("credit_home", "征信居住", G_CREDIT, ("居住状况", "居住地址")),
    T("credit_job", "征信职业", G_CREDIT, ("工作单位", "单位性质")),
    T("credit_loan", "征信借贷账户", G_CREDIT, (("账户编号", "借贷账户编号"), ("业务种类", "借贷业务种类大类"), "开立日期")),
    T("credit_line", "征信授信", G_CREDIT, ("授信协议编号", "授信额度", "生效日期")),
    T("credit_guarantee", "征信担保责任", G_CREDIT, ("相关还款责任人类型", "相关还款责任金额")),
    T("credit_member", "征信主要人员", G_CREDIT, ("姓名", "证件号码", "职位")),
    T("credit_owner", "征信出资人控制人", G_CREDIT, (("实际控制人名称", "上级机构名称", "出资人名称"),)),
    T("credit_query", "征信查询记录", G_CREDIT, (("查询日期", "查询时间"), "查询原因")),
    T("credit_other", "征信其他", G_CREDIT, ()),
    T("other", "其他表格", G_OTHER, ()),
)
BY_KEY = {t.key: t for t in TYPES}
BY_NAME = {t.name: t for t in TYPES}
_CREDIT_KEYS = [t for t in TYPES if t.group == G_CREDIT and t.need]
_PLAIN = [t for t in TYPES if t.group != G_CREDIT and t.need]

# 交给流水、开户链路的表
_BANK_ACCT = ({"账号", "账户状态", "开户网点"}, {"账号", "开户日期", "账户余额"}, {"账号", "开户网点", "开户日期"})

_ADMIN = {"反馈单位", "审批表", "查询反馈结果原因", "查询反馈结果", "反馈人", "反馈时间", "反馈日期", "反馈录入时间",
          "数据提取日期", "序号", "是否有财产"}
_LINKS = {t.link for t in TYPES if t.link} | {"同行人序号", "主体身份代码"} - {"信托登记系统产品编码", "产品登记编码"}
_LINKS -= {"信托登记系统产品编码", "产品登记编码", "主体身份代码"}
_EMPTY = {"", "/", "-", "--", "—", "空", "无", "null", "none", "nan", "?", "？", "\\"}


def _h(s) -> str:
    return SP._norm(s)


def _empty(v) -> bool:
    return str(v or "").strip().lower() in _EMPTY


def _has(heads: set, need) -> bool:
    return any(_h(x) in heads for x in ((need,) if isinstance(need, str) else need))


def match_type(headers: Iterable[str], pool=None) -> Optional[T]:
    """按列名认类型：要求的列都在，取要求最多的那个。"""
    heads = {_h(x) for x in headers if str(x or "").strip()}
    got = [t for t in (pool or _PLAIN) if all(_has(heads, n) for n in t.need)]
    return max(got, key=lambda t: len(t.need), default=None)


@lru_cache(maxsize=20_000)
def _names(names: tuple) -> tuple:
    return tuple(_h(n) for n in names)


@dataclass
class Record:
    type: str
    sheet: str
    row: int
    data: dict                      # 原表头 → 原值（空的不留；从上级表带来的列也在里面）
    name: str = ""                  # 这一行说的是谁
    id_no: str = ""
    file_name: str = ""             # 表里没写是谁时，从文件名看出来的
    file_id: str = ""
    key: str = ""

    @property
    def spec(self) -> T:
        return BY_KEY.get(self.type, BY_KEY["other"])

    def get(self, *names) -> str:
        ix = self.__dict__.get("_idx")
        if ix is None:
            ix = self._idx = {}
            for k, v in self.data.items():
                v = str(v).strip()
                if v and v.lower() not in _EMPTY:          # 空的不记；同名列以先出现的为准，哪怕它是空的
                    ix.setdefault(_h(k), v)
                else:
                    ix.setdefault(_h(k), "")
        for n in _names(names):
            v = ix.get(n)
            if v:
                return v
        return ""


@dataclass
class Book:
    records: list[Record] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)      # 有内容、没认出的表
    bank: list[str] = field(default_factory=list)         # 流水、账户表：走流水导入
    empty: list[str] = field(default_factory=list)        # 认出了类型，但没有数据行
    empty_types: list[str] = field(default_factory=list)  # 上面这些表是什么类型：反馈了、查无记录
    subject: tuple[str, str] = ("", "")                   # 这份反馈查的是谁（名称，证件号）

    @property
    def types(self) -> dict[str, int]:
        return dict(Counter(r.spec.name for r in self.records))


def content_key(type_key: str, data: dict) -> str:
    skip = {_h(x) for x in _ADMIN | _LINKS}
    pairs = sorted((_h(k), str(v).strip()) for k, v in data.items() if _h(k) not in skip and not _empty(v))
    return hashlib.sha1(json.dumps([type_key, pairs], ensure_ascii=False).encode("utf-8")).hexdigest()


def number_keys(records: list[Record]) -> None:
    """同一文件里几行一模一样的，按第几次出现编号；不同文件里的同一行编号一致。"""
    seen: Counter = Counter()
    for r in records:
        k = content_key(r.type, r.data)
        seen[k] += 1
        r.key = k if seen[k] == 1 else f"{k}#{seen[k]}"


def _fill_who(r: Record) -> None:
    t = r.spec
    r.name = r.get(*t.who) if t.who else ""
    r.id_no = clean_id(r.get(*t.who_id)) if t.who_id else ""
    if t.key == "query_list" and not re.fullmatch(r"\d{15}|[0-9A-Z*]{18}", r.id_no):
        r.id_no = ""                                         # 按手机号、账号查的，号码不是证件号
    if t.parent and not r.name and not r.id_no:
        r.name = r.get("自然人对象名称", "名称", "机构名称", "乘车人姓名", "注册人姓名")
        r.id_no = clean_id(r.get("自然人证件号码", "证件号码", "机构证件号码"))
    if t.group == G_SEND and not r.file_name:
        who = r.get("收货人", "收货人姓名") if t.key == "takeout" else ""
        r.name = who if len(who) >= 2 and not re.search(r"先生|女士|小姐|同学|老师", who) else ""
    if t.group == G_CREDIT or t.key == "tax_job":
        r.name = r.get("被查询者姓名", "企业名称", "税务登记人")
        r.id_no = clean_id(r.get("被查询者证件号码", "税务登记人证件号码"))


def clean_id(v: str) -> str:
    return re.sub(r"\s+", "", str(v or "")).upper()


def from_row(type_name: str, sheet: str, row, data: dict, file_name: str = "", file_id: str = "") -> Record:
    t = BY_NAME.get(type_name) or BY_KEY.get(type_name) or BY_KEY["other"]
    try:
        n = int(row)
    except (TypeError, ValueError):
        n = 0
    r = Record(t.key, sheet, n, {str(k): str(v) for k, v in data.items() if str(v or "").strip()}, file_name=file_name, file_id=file_id)
    _fill_who(r)
    return r


_DOC_WORDS = re.compile(r"美团|外卖|饿了么|京东|快递|寄递|物流|微信|支付宝|信息|记录|订单|数据|资料|流水|反馈|查询|明细|的")


@lru_cache(maxsize=10_000)
def name_from_file(filename: str) -> tuple[str, str]:
    """文件名里写的查询对象（名称，证件号）。对象是号码、编码的不当姓名。

    协查平台：对象_证件号或查询条件_文书号_资料类型；公安档案：姓名_证件号；关系人评分：云搜-综合分析-姓名-证件号；
    寄递、外卖常是「姓名 + 资料名」。
    """
    stem = re.sub(r"\.\w+$", "", drop_mark(filename).replace("\\", "/").split("/")[-1])
    for m in re.finditer(r"(?:^|(?<=[-_ ]))([\u4e00-\u9fa5·]{2,15})[-_ ]([1-9]\d{13,20}[\dXx])(?=$|[-_ (（])", stem):
        if not re.search(r"银行|平台|查询", m[1]):
            return m[1], clean_id(m[2]) if len(m[2]) in (15, 18) else ""     # 位数不对的号码不拿来认人
    if _DOC_WORDS.search(stem) and "_" not in stem:
        left = [x for x in re.split(r"[-\s()（）\d]+", _DOC_WORDS.sub(" ", stem)) if re.fullmatch(r"[\u4e00-\u9fa5·]{2,4}", x)]
        return (left[0], "") if len(left) == 1 else ("", "")
    parts = stem.split("_")
    if len(parts) < 3:
        return "", ""
    name, code = parts[0].strip(), clean_id(parts[1])
    if name.startswith("【") or re.search(r"^.{2,8}银行$|\d{5,}|编码|代码|单号|卡号|签购单|号$", name) or not re.search(r"[\u4e00-\u9fa5A-Za-z]", name):
        return "", ""
    return name, code if re.fullmatch(r"[0-9A-Z\-]{8,20}", code) and not re.fullmatch(r"1\d{10}", code) else ""


def _dedupe_heads(cells: list[str]) -> list[str]:
    seen: Counter = Counter()
    out = []
    for j, c in enumerate(cells):
        c = c or f"列{j + 1}"
        seen[c] += 1
        out.append(c if seen[c] == 1 else f"{c}_{seen[c]}")
    return out


def _rows(df) -> list[tuple[int, list[str]]]:
    return [(int(i) + 1, [str(c).strip() for c in row.tolist()]) for i, row in df.iterrows()]


def _profile(name: str, rows) -> Optional[Record]:
    """一人一页的电子档案：「标签：」后面一格是值。"""
    data: dict[str, str] = {}
    first = 0
    for no, cells in rows[:60]:
        for k, v in zip(cells, cells[1:]):
            m = re.fullmatch(r"([\u4e00-\u9fa5/（）()]{2,12})[:：]", k)
            if m and v and not re.search(r"[:：]$", v):
                data.setdefault(m[1], v)
                first = first or no
    if len(data) >= 5 and "姓名" in data and any(x in data for x in ("身份证号码", "身份证号", "公民身份号码")):
        return Record("profile", name, first, {k: v for k, v in data.items() if not v.startswith("=")})
    return None


_QUERY_WHO = {_h(x) for x in ("审批单", "审批单号", "查询主体类别", "名称", "姓名", "查询对象名称", "查询主体名称", "证件类型", "查询号码", "证件号码")}
_QUERY_NAME = {_h(x) for x in ("名称", "姓名", "查询对象名称", "查询主体名称", "查询号码", "证件号码")}
_ANY = lambda *g: tuple(t.key for t in TYPES if t.group in g)  # noqa: E731
# 查询清单里「协查单位 查询项」对应哪类资料（material_guide 的 key）、内容会落在哪几种表里；从上往下先对上的算
QUERY_ITEMS: tuple[tuple[str, str, tuple], ...] = (
    (r"财付通|微信", "wechat", ()),
    (r"支付宝", "alipay", ()),
    (r"社保|社会保险|公积金|养老", "social", ("social", "housing_fund")),
    (r"征信", "credit", _ANY(G_CREDIT)),
    (r"税|发票", "tax", _ANY(G_TAX)),
    (r"信托", "trust", tuple(k for k in _ANY(G_TRUST) if k.startswith("trust"))),
    (r"理财", "wealth", ("bank_wealth", "bank_wealth_acct", "wealth_hold", "wealth_product", "wealth_invest")),
    (r"证券|股票|中登|中证登", "securities", ("securities",)),
    (r"保险|银保信|保单|理赔", "insurance", _ANY(G_INS)),
    (r"银联", "unionpay", _ANY(G_UPAY)),
    (r"(银行|信用社|农商|农信).*(账户|账号|交易|流水|明细|存款|余额)", "bank", ()),
    (r"美团|饿了么|外卖", "takeout", ("takeout",)),
    (r"话单|通话|短信", "cdr", ("cdr",)),
    (r"(电信|移动|联通|广电|运营商|通信).*(登记|机主|实名|号码)", "cdr", ("phone_reg",)),
    (r"(铁路|12306).*同.*行", "rail", ("train_with", "train_mate")),
    (r"(铁路|12306).*(注册|用户|联系人)", "rail", ("rail_reg", "rail_contact")),
    (r"铁路|12306|火车", "rail", ("train", "rail_sale", "train_pay")),
    (r"航空|航班|民航|机票|进出港", "flight", ("flight", "flight_log", "flight_leave", "flight_book")),
    (r"旅馆|旅店|住宿|酒店", "hotel", ("hotel",)),
    (r"出入境|护照|通行证", "border", ("border", "exit_doc")),
    (r"驾驶|违章|交通违法", "driving", ("driver", "violation")),
    (r"机动车|车辆|车管", "vehicle", ("vehicle",)),
    (r"不动产|房产|房屋|土地", "house", _ANY(G_HOUSE)),
    (r"企业登记|工商登记|市场监管|社会信用代码|股东|股权", "corp", _ANY(G_CORP)),
    (r"婚姻", "marriage", ("marriage",)),
    (r"寄递|快递|物流|邮政", "express", ("express",)),
    (r"关系人|云搜", "relation", ("closeness",)),
    (r"户籍|人口|户口", "person", ("profile", "hukou")),
)
Q_HIT, Q_NONE, Q_BACK, Q_WAIT, Q_BLANK = "有结果", "无结果", "已反馈", "等反馈", "没写"


def query_item(unit: str, item: str) -> tuple[str, tuple]:
    s = f"{unit} {item}"
    return next(((k, ts) for pat, k, ts in QUERY_ITEMS if re.search(pat, s)), ("", ()))


def query_state(status: str, result: str, replied: str = "", applied: str = "") -> str:
    """查到没有。空着的不猜。"""
    r, s = _h(result), _h(status)
    no = r"没有?结果|无结果|无记录|没有记录|查无|未查到|没有?查到|无数据|无信息"
    if re.search(no, r) or r in ("无", "否", "没有", "空") or (not r and re.search(no, s)):
        return Q_NONE
    if re.search(r"有结果|有记录|有数据|有信息|查到", r) or r in ("有", "是") or (not r and "有结果" in s):
        return Q_HIT
    if re.search(r"未反馈|没反馈|待反馈|部分反馈|等待|查询中|处理中|未完成|未返回|退回|失败", s):
        return Q_WAIT
    if replied or re.search(r"反馈|完成|返回|办结", s):
        return Q_BACK
    return Q_WAIT if s or applied else Q_BLANK


def _plain_sheet(name: str, rows) -> tuple[list[Record], Optional[T], bool]:
    """普通表：一张表里可以上下叠几段，各有各的表头。返回 (记录, 首个类型, 是不是银行流水 / 账户表)。"""
    out, first, heads, cur = [], None, [], None
    person: dict = {}
    above: dict = {}                                         # 查询清单：同一个人只在头一行写名字，下面空着
    for i, (no, cells) in enumerate(rows):
        filled = [c for c in cells if c]
        t = match_type(cells) if len(filled) >= 2 and not any(re.fullmatch(r"\d{11,}", c) for c in filled) else None
        if t is not None and sum(bool(re.search(r"[\u4e00-\u9fa5]", c)) for c in filled) >= max(2, len(filled) * 0.6):
            cur, heads, first = t, _dedupe_heads(cells), first or t
            continue
        if cur is None:
            heads_here = {_h(c) for c in filled}
            if i < 15 and any({_h(x) for x in need} <= heads_here for need in _BANK_ACCT):
                return [], None, True
            continue
        if not filled or (len(filled) == 1 and re.search(r"无记录|未查到|没有查到|无数据|查无", filled[0])):
            continue
        data = {h: c for h, c in zip(heads, cells) if c}
        if all(_h(k) in {_h(x) for x in _ADMIN} | {_h("名称"), _h("证件类型"), _h("证件号码"), _h("查询对象名称"), _h("查询卡号")}
               or _empty(v) for k, v in data.items()):
            continue                                     # 只有查询信息：查无
        if cur.key == "query_list":
            mine = {h: data[h] for h in heads if h in data and _h(h) in _QUERY_WHO}
            if any(_h(h) in _QUERY_NAME for h in mine):
                above = mine
            elif above and all(above.get(h) == v for h, v in mine.items()):      # 审批单写了别的又没写名字：说不清是谁，不接
                data = {**above, **data}
        if cur.key == "tax_person":
            person = {"税务登记人": data.get("姓名", ""), "税务登记人证件号码": data.get("证件号码", "")}
        elif cur.key == "tax_job":
            data.update({k: v for k, v in person.items() if v})
        out.append(Record(cur.key, name, no, data))
    return out, first, False


_TITLE = re.compile(r"^(?:[一二三四五六七八九十]+|[(（]?\d+[)）]?)[、.．]")


def _credit(sheets) -> list[Record]:
    """人民银行征信报告的 Excel：每张表分单元、分段，段里先一行列名、再若干行内容，「/」表示没有。"""
    base: dict[str, str] = {}
    blocks: list[tuple[str, str, list[str], list[tuple[int, list[str]]]]] = []
    for name, df in sheets:
        title, heads, body = "", None, []

        def close():
            if heads and body:
                blocks.append((name, title, heads, list(body)))
        for no, cells in _rows(df):
            filled = [c for c in cells if c]
            if not filled:
                continue
            if len(filled) == 1 and (_TITLE.match(filled[0]) or filled[0] == name):
                close()
                title, heads, body = _TITLE.sub("", filled[0]), None, []
            elif filled == ["/"]:
                continue
            elif heads is None:
                heads = _dedupe_heads(cells)
            else:
                body.append((no, cells))
        close()
    for _, _, heads, body in blocks:
        d = {h: c for h, c in zip(heads, body[0][1]) if not _empty(c)}
        for k in ("被查询者姓名", "被查询者证件号码", "企业名称", "报告时间", "报告生成时间"):
            if d.get(k):
                base.setdefault("报告时间" if k == "报告生成时间" else k, d[k])
    # 借贷账户的「最新表现」段不写账户编号，和「基本信息」段逐行对应；行数一致才能合
    latest: dict[str, tuple] = {}
    for n, title, heads, body in blocks:
        if "最新表现" in title:
            latest.setdefault(n, (heads, body))
    out = []
    for n, title, heads, body in blocks:
        if all(re.search(r"个数|数目|笔数$|^更新日期$", h) or h.startswith("列") for h in heads):
            continue
        t = match_type(heads, _CREDIT_KEYS) or BY_KEY["credit_other"]
        if n in ("报告头", "声明及标注信息", "其他标注及声明信息") or "标注及声明" in title:
            continue
        extra = latest.get(n) if t.key == "credit_loan" else None
        if extra and len(extra[1]) != len(body):
            extra = None
        for i, (no, cells) in enumerate(body):
            data = {h: c for h, c in zip(heads, cells) if not _empty(c) and not re.fullmatch(r"列\d+", h)}
            if not data:
                continue
            if extra:
                data.update({f"最新{h}": c for h, c in zip(extra[0], extra[1][i][1]) if not _empty(c) and not re.fullmatch(r"列\d+", h)})
            if t.key == "credit_other":
                data = {"栏目": title or n, **data}
            out.append(Record(t.key, n, no, {**data, **base}))
    return out


def read_sheets(sheets, filename: str = "") -> Book:
    book = Book()
    names = {n for n, _ in sheets}
    if "报告头" in names and any(re.search(r"信贷交易|借贷交易|借贷账户", n) for n in names):
        book.records = _credit(sheets)
    else:
        maybe: list[str] = []
        for name, df in sheets:
            if df is None or df.empty or SP.is_generated_sheet(name):
                continue
            rows = _rows(df)
            page = _profile(name, rows)
            if page is not None:
                book.records.append(page)
                continue
            recs, t, bank = _plain_sheet(name, rows)
            if t is None and (bank or SP._is_flow_sheet(df)):
                book.bank.append(name)
            elif t is None:
                maybe.append(name)
            elif recs:
                book.records += recs
            else:
                book.empty.append(name)
                book.empty_types.append(t.key)
        # 协查平台的反馈里没见过的新表：原样收下，不丢
        by = dict(sheets)
        for name in maybe:
            rows = _rows(by[name])
            head = {_h(c) for c in rows[0][1]} if rows else set()
            if {_h("反馈单位"), _h("审批表")} <= head and len(rows) > 1:
                heads = _dedupe_heads(rows[0][1])
                book.records += [Record("other", name, no, {"表名": name, **{h: c for h, c in zip(heads, cells) if c}})
                                 for no, cells in rows[1:] if any(cells)]
            else:
                book.unknown.append(name)
        _inherit(book.records)
    fn, fid = name_from_file(filename)
    for r in book.records:
        r.file_name, r.file_id = fn, fid
        _fill_who(r)
    number_keys(book.records)
    who = Counter((r.get("名称"), clean_id(r.get("证件号码"))) for r in book.records if r.get("审批表") and r.get("名称"))
    if who:
        book.subject = who.most_common(1)[0][0]
    elif fn:
        book.subject = (fn, fid)
    else:
        who = Counter((r.name, r.id_no) for r in book.records if r.name)
        book.subject = next(iter(who)) if len(who) == 1 else ("", "")
    return book


def _inherit(records: list[Record]) -> None:
    ups: dict[tuple, dict[str, list[Record]]] = defaultdict(lambda: defaultdict(list))
    for r in records:
        for t in {(x.parent, x.link) for x in TYPES if x.parent == r.type}:
            v = r.get(t[1])
            if v:
                ups[t][v].append(r)
    for r in records:
        t = r.spec
        if not t.parent:
            continue
        got = ups[(t.parent, t.link)].get(r.get(t.link), [])
        if not got:
            continue
        for col in t.inherit:
            vals = {g.get(col) for g in got} - {""}
            if len(vals) == 1 and not r.get(col):       # 上级有几条、写得不一样：分不清是哪条，不带
                r.data[col] = vals.pop()
        if hasattr(r, "_idx"):
            del r._idx


def read_book(content: bytes, filename: str = "") -> Book:
    sheets, _ = SP.read_sheets(content, filename)
    return read_sheets(sheets, filename)


# ═══════════ 由记录得出的事实 ═══════════

_SEX = {"1": "男", "2": "女", "男": "男", "女": "女", "男性": "男", "女性": "女", "M": "男", "F": "女"}
_MARRY = {"10": "未婚", "20": "已婚", "21": "已婚", "22": "已婚", "23": "已婚", "30": "丧偶", "40": "离婚"}
_LOAN = {"11": "个人住房商业贷款", "12": "个人商用房贷款", "13": "个人住房公积金贷款", "21": "个人汽车消费贷款"}
_ROLE = ("投保人", "被保险人", "受益人")


def _day(v: str) -> str:
    return (SP.parse_datetime(v)[0] or str(v or "").strip()) if v else ""


def _moment(*vals) -> str:
    """日期和时刻常分两列；时刻列自己也可能带日期。"""
    day = tm = ""
    for v in vals:
        if not v:
            continue
        hm = re.fullmatch(r"([01]?\d|2[0-3])([0-5]\d)", v)      # 时刻写成 0830、930
        if day and hm:
            tm = f"{int(hm[1]):02d}:{hm[2]}"
            continue
        d, t = SP.parse_datetime(v)
        day, tm = day or d or "", tm or t or ""
    return f"{day} {tm[:5]}".strip() or next((v for v in vals if v), "")


def _num(v: str) -> str:
    return re.sub(r"\.0+$", "", str(v or ""))


def _flight_no(airline: str, no: str) -> str:
    """有的写 CA1362，有的航空公司和号分两列（CA、1362）。"""
    no = re.sub(r"\s", "", no).upper()
    return f"{airline.strip().upper()}{no}" if re.fullmatch(r"\d{2,4}[A-Z]?", no) and re.fullmatch(r"[0-9A-Za-z]{2}", airline.strip()) else no


def _late(start: str, end: str) -> str:
    e = _moment(end)
    return e if e >= start[:10] else ""                 # 有的表进港时间写成了订票时间，比航班日期还早


_CLOSE = ("同住址", "同户号", "婚姻", "邻居", "同机构", "铁路同乘车", "同乘机", "同出入境", "同车违章", "同案人员", "同住宿", "在逃同案人员", "在逃同撤销",
          "同订票", "同值机")


def about(r: Record) -> tuple[str, str]:
    """这一行归在谁名下。关系人评分是一份名单，归查询对象，不归名单里的人。"""
    if r.type != "closeness":
        return r.name, r.id_no
    who = r.get("被查询人姓名") or r.file_name
    return who, r.file_id if r.file_name and who == r.file_name else ""


def closeness_ties(r: Record) -> dict[str, str]:
    """关系人评分里不是 0 的各项：{同住宿: 5, ……}。表里有、这里没列出的新项目也带上。"""
    seen = False
    out = {}
    for k, v in r.data.items():
        if _h(k) == _h("综合评分"):
            seen = True
            continue
        if (k in _CLOSE or seen) and re.fullmatch(r"\d+(\.\d+)?", str(v).strip()) and float(v):
            out[k] = _num(v)
    return out


def _unit(header_has: str, v: str) -> str:
    return f"{v}{header_has}" if v and re.fullmatch(r"-?[\d.,]+", v) else v


def _born(id_no: str) -> Optional[date]:
    m = re.fullmatch(r"[\d*]{6}(\d{8})[\d*]{3}[\dX*]", id_no) or re.fullmatch(r"[\d*]{6}(\d{6})[\d*]{3}", id_no)
    if not m:
        return None
    try:
        return datetime.strptime(m[1] if len(m[1]) == 8 else f"19{m[1]}", "%Y%m%d").date()
    except ValueError:
        return None


def _male(id_no: str, sex: str = "") -> Optional[bool]:
    """证件号优先，没有再看性别列。"""
    c = id_no[16:17] if len(id_no) == 18 else id_no[14:15] if len(id_no) == 15 else ""
    return int(c) % 2 == 1 if c.isdigit() else True if "男" in sex else False if "女" in sex else None


_COMPOUND = ("欧阳", "司马", "上官", "诸葛", "皇甫", "尉迟", "公孙", "慕容", "令狐", "宇文", "长孙", "司徒", "夏侯", "轩辕", "端木", "东方", "南宫", "独孤", "百里", "呼延")
_surname = lambda n: n[:2] if n[:2] in _COMPOUND and len(n) > 2 else n[:1]  # noqa: E731
CROWD = 15                                  # 同户、同住址超过这么多人的，当集体户、宿舍看，单凭这一项不算


def mark_kin(pool: list[dict]) -> list[dict]:
    """关系人名单里疑似近亲属的，标上称呼和依据（kin、kin_why、kin_rank：1 把握较大、2 一般、3 较弱、0 不是）。只是推测，要人核实。

    只同姓、只同籍贯、只同住址、只一起坐过车的都不算：名单常有几千人，绝大部分没有用。
    """
    crowd: Counter = Counter()
    for x in pool:
        for k in ("同户号", "同住址"):
            if x["ties"].get(k):
                crowd[(x["name"], x["id_no"], k)] += 1
    for x in pool:
        x.update(kin="", kin_why="", kin_rank=0)
        ties, me, he = x["ties"], x["id_no"], x["other_id"]
        house = "同户号" in ties
        packed = {k: crowd[(x["name"], x["id_no"], k)] > CROWD for k in ("同户号", "同住址")}
        fam = bool(x["name"] and x["other"]) and _surname(x["name"]) == _surname(x["other"])
        area = len(me) >= 15 and len(he) >= 15 and me[:6].isdigit() and me[:6] == he[:6]
        together = [k for k in ("同住宿", "同订票", "同车违章") if ties.get(k)]
        why = []
        if ties.get("婚姻"):
            rank = 1
            why.append("公安登记有婚姻关系")
        elif house and not packed["同户号"]:
            rank = 1
            why.append("同一户号")
        elif (house or "同住址" in ties) and fam and area:
            rank = 2
        elif "同住址" in ties and not packed["同住址"] and (fam or area):
            rank = 2
        elif fam and area and together:
            rank = 3
        else:
            continue
        if rank > 1 or not ties.get("婚姻"):
            why += [f"同户的有 {crowd[(x['name'], x['id_no'], '同户号')]} 人，像集体户"] if house and packed["同户号"] else []
            why += ["同住址"] if "同住址" in ties else []
            why += [k.replace("同", "一起", 1) if k != "同车违章" else k for k in together] if rank == 3 else []
        why += ["同姓"] if fam else []
        why += ["证件号前 6 位相同（原户籍同县区）"] if area else []
        a, b = _born(me), _born(he)
        gap = round((b - a).days / 365.25, 1) if a and b else None          # 正数：对方年纪小
        if gap is not None:
            why.append(f"对方{'小' if gap > 0 else '大'} {abs(gap):.0f} 岁" if abs(gap) >= 1 else "年龄相仿")
        sa, sb = _male(me), _male(he, x["gender"])
        if ties.get("婚姻"):
            kin = "疑似配偶或前配偶"
        elif gap is None:
            kin = "同户，关系不明" if house else "疑似亲属，关系不明"
        elif abs(gap) < 16:
            kin = "疑似兄弟姐妹" if fam else "疑似配偶" if None not in (sa, sb) and sa != sb else "疑似同辈亲属"
        elif abs(gap) <= 45:
            kin = "疑似子女辈" if gap > 0 else "疑似父母辈"
        else:
            kin = "疑似孙辈" if gap > 0 else "疑似祖辈"
        x.update(kin=kin, kin_why="，".join(why), kin_rank=rank)
    return pool


def _same_id(a: str, b: str) -> Optional[bool]:
    """两个证件号是不是同一个；看不出来（有一边没写、打码露得太少）返回 None。"""
    if not a or not b:
        return None
    if "*" not in a + b:
        return a == b if len(a) == len(b) else None
    if len(a) != len(b):
        return None
    seen = [(x, y) for x, y in zip(a, b) if "*" not in (x, y)]
    return False if any(x != y for x, y in seen) else True if len(seen) >= 6 else None


def pool_hits(pool: list[dict], others: Iterable[dict]) -> None:
    """名单里的人在别的资料里出现过的，写上 hits：[{src, by}]，by 是 证件号 / 电话 / 仅同名。证件号对不上的同名不算。

    others：[{name, id_no, phone, src}]，不要把名单自己放进来。
    """
    clean = lambda v: re.sub(r"\s", "", str(v or ""))  # noqa: E731
    by_name: dict[str, list] = {}
    by_id: dict[str, list] = {}
    by_phone: dict[str, list] = {}
    for o in others:
        o = {"name": clean(o.get("name")), "id_no": clean_id(o.get("id_no") or ""), "phone": clean(o.get("phone")), "src": o.get("src") or ""}
        for idx, k in ((by_name, o["name"]), (by_id, o["id_no"] if "*" not in o["id_no"] else ""), (by_phone, o["phone"])):
            if k:
                idx.setdefault(k, []).append(o)
    # 同名的按证件号归好：一个名字在几十万条里出现几千次，证件号只用比一次
    names = {n: {} for n in by_name}
    for n, os in by_name.items():
        for o in os:
            names[n].setdefault(o["id_no"], {})[o["src"]] = 1
    shared: dict[tuple, list] = {}                        # 同名、对上的来源也一样的，几千行共用一份（一行一份要占十几 GB）
    for x in pool:
        hits: dict[str, str] = {}
        nm, idn, ph = clean(x["other"]), x["other_id"], clean(x["phone"])
        for o in by_id.get(idn, ()) if idn else ():
            hits[o["src"]] = "证件号"
        for o in by_phone.get(ph, ()) if ph else ():
            if _same_id(idn, o["id_no"]) is not False:
                hits.setdefault(o["src"], "电话")
        same_as = names.get(nm, {})
        got = [(same, srcs, i) for i, srcs in same_as.items() if (same := _same_id(idn, i)) is not False]
        k = None if hits else (nm, tuple((same, i) for same, _, i in got))
        if k in shared:
            x["hits"] = shared[k]
            continue
        for same, srcs, _ in sorted(got, key=lambda g: not g[0]):            # 证件号对得上的先记
            for s in srcs:
                hits.setdefault(s, "证件号" if same else "仅同名")
        x["hits"] = [{"src": s, "by": b} for s, b in sorted(hits.items(), key=lambda h: (("证件号", "电话", "仅同名").index(h[1]), h[0]))]
        if k:
            shared[k] = x["hits"]


def pool_pick(pool: list[dict], others: Iterable[dict]) -> dict:
    """关系人名单里值得列出来的人：kin 疑似近亲属；seen 其余在别处也出现过的。没列的只留在原文件和底册里。"""
    pool_hits(pool, others)
    kin = [x for x in pool if x["kin"]]
    seen = [x for x in pool if not x["kin"] and x["hits"]]
    kin.sort(key=lambda x: (x["name"], x["kin_rank"], -len(x["hits"]), -x["score"], x["other"]))
    sure = lambda x: x["hits"][0]["by"] == "仅同名"  # noqa: E731
    seen.sort(key=lambda x: (sure(x), -len(x["hits"]), -x["score"], x["name"], x["other"]))
    return {"total": len(pool), "kin": kin, "seen": seen}


def facts(records: Iterable[Record]) -> dict[str, list[dict]]:
    """assets 财产、limits 抵押查封、relations 人和人 / 人和企业、trips 行程、info 电话住址单位等、sends 寄递和外卖。每条带记录标识 key 和来源。

    pool 是关系人评分名单，常有几千人、多数没用，单独一组：不要当成 relations 用，用 pool_pick 挑。
    """
    out: dict[str, list[dict]] = {"assets": [], "limits": [], "relations": [], "trips": [], "info": [], "sends": [], "pool": [], "queries": []}
    recs = list(records)
    policies: dict[str, Record] = {r.get("保单号"): r for r in recs if r.type == "policy" and r.get("保单号")}
    corps = {r.get("主体身份代码"): r.get("统一社会信用代码") for r in recs if r.type == "corp" and r.get("统一社会信用代码")}
    ended = {r.get("信托登记系统产品编码"): r for r in recs if r.type == "trust_end"}

    for r in recs:
        g, t = r.get, r.type
        name, idn = r.name or r.file_name, r.id_no or (r.file_id if not r.name else "")
        src = {"key": r.key, "type": r.spec.name, "sheet": r.sheet, "row": r.row}

        def asset(kind, title, **k):
            if title:
                d = {"kind": kind, "title": title, "owner": name, "owner_id": idn, "no": "", "place": "", "quantity": "", "amount": "",
                     "currency": "", "start": "", "end": "", "status": "", "note": "", "reg": "", "estate": "", **src}
                d.update({a: b for a, b in k.items() if b})
                out["assets"].append(d)

        def rel(who, who_id, relation, other, other_id="", phone="", note="", company=False):
            if (who or who_id) and other and other != who:
                out["relations"].append({"name": who, "id_no": clean_id(who_id), "relation": relation, "other": other,
                                         "other_id": clean_id(other_id), "phone": phone, "note": note, "company": company, **src})

        def info(who=None, who_id=None, date="", **k):
            if not (name if who is None else who) and not (idn if who_id is None else who_id):
                return                          # 不知道说的是谁
            for f, v in k.items():
                if v and not _empty(v):
                    out["info"].append({"name": name if who is None else who, "id_no": idn if who_id is None else clean_id(who_id),
                                        "field": f, "value": v, "date": date, **src})

        def trip(kind, no, frm, to, start, end="", **k):
            if end and end[:10] < start[:10]:
                end = ""                        # 到达写得比出发还早：表里写错了，不带
            out["trips"].append({"kind": kind, "name": name, "id_no": idn, "no": no, "from": frm, "to": to, "start": start, "end": end,
                                 "seat": k.get("seat", ""), "status": k.get("status", ""), "note": k.get("note") or "", "place": k.get("place", ""), **src})

        if t == "query_list":
            unit, item = g("协查单位", "查询单位"), g("查询项")
            status, result = (next((str(v) for k, v in r.data.items() if _h(k) == _h(c)), "") for c in ("查询状态", "是否有结果"))   # 「无」也是内容，不能当空
            applied, replied = _moment(g("申请时间", "查询时间")), _moment(g("反馈时间"))
            if unit or item:
                out["queries"].append({"name": name, "id_no": idn, "doc": g("审批单", "审批单号"), "number": g("查询号码", "证件号码"), "unit": unit, "item": item,
                                       "status": status, "result": result, "applied": applied, "replied": replied, "start": _day(g("交易开始时间")),
                                       "end": _day(g("交易结束时间")), "guide": query_item(unit, item)[0], "state": query_state(status, result, replied, applied), **src})
        elif t == "house":
            asset("house", g("房地坐落", "坐落", "房屋坐落", "不动产坐落", "房产地址", "房屋地址") or f"坐落未写（{g('不动产权证号', '不动产单元号') or '也没有证号'}）", no=g("不动产权证号", "产权证号", "房产证号", "合同编号"),
                  unit_no=g("不动产单元号"), quantity=_unit("平方米", g("建筑面积(平方米)", "建筑面积", "房屋面积", "面积")),
                  model=" ".join(x for x in (g("规划用途", "用途"), g("房屋性质")) if x), start=_day(g("购买日期", "签订日期", "合同签订日期", "网签日期", "签约日期")),
                  reg=_day(g("登记时间", "登记日期")), estate=g("小区名称", "楼盘名称", "项目名称", "小区"),
                  amount=g("成交价格", "交易价格", "合同金额", "购买价格", "成交金额"),
                  note="；".join(x for x in (g("竣工时间") and f"竣工 {g('竣工时间')}", g("登记机构") and f"登记机构 {g('登记机构')}") if x))
        elif t in ("land_owner", "land_use"):
            asset("land", g("坐落") or f"坐落未写（{g('不动产权证号', '不动产单元号') or '也没有证号'}）", no=g("不动产权证号"), unit_no=g("不动产单元号"),
                  quantity=_unit(g("面积单位") or "平方米", g("使用权面积(平方米)", "使用权面积", "宗地面积")),
                  model=" ".join(x for x in (g("用途"), g("权利性质")) if x), start=_day(g("使用权起始时间")), end=_day(g("使用权结束时间")), reg=_day(g("登记时间", "登记日期")),
                  note=g("登记机构") and f"登记机构 {g('登记机构')}")
        elif t in ("mortgage", "seizure"):
            what = "抵押" if t == "mortgage" else "查封"
            text = "，".join(x for x in ([g("抵押方式"), g("被担保主债权数额", "债权数额") and f"担保主债权 {g('被担保主债权数额', '债权数额')}",
                                        f"{_day(g('债务履行起始时间'))} 至 {_day(g('债务履行结束时间'))}" if g("债务履行起始时间", "债务履行结束时间") else ""]
                                       if t == "mortgage" else
                                       [g("查封机关"), g("查封类型"), g("查封文号"),
                                        f"{_day(g('查封起始时间'))} 至 {_day(g('查封结束时间'))}" if g("查封起始时间", "查封结束时间") else ""]) if x)
            out["limits"].append({"what": what, "owner": name, "owner_id": idn, "unit_no": g("不动产单元号"), "place": g("坐落"), "text": text, **src})
        elif t == "vehicle":
            asset("vehicle", g(*_PLATE), no=g(*_VIN), model=g("品牌型号", "厂牌型号", "车辆品牌", "中文品牌", "品牌", "车辆型号"),
                  start=_day(g("初次登记日期", "注册登记日期", "登记日期", "购买日期")), status=g("机动车状态", "车辆状态", "状态"),
                  amount=g("购置价格", "成交价格", "销售价格"), note="；".join(x for x in (g("车辆类型"), g("车身颜色"), g("抵押标记", "抵押状态", "是否抵押/质押")) if x))
            info(phone=g("手机号码", "联系电话"), address=g("住所地址", "联系地址", "住址"))
        elif t == "policy":
            asset("insurance", g("保险产品名称", "险种名称"), no=g("保单号"), place=g("保险公司名称"), amount=g("保险账户价值") or g("累计缴纳保费"),
                  amount_name="账户价值" if g("保险账户价值") else "累计保费", premium=g("累计缴纳保费"), currency=g("币种"), model=g("险种名称"),
                  start=_day(g("保单生效日期", "购买日期")), end=_day(g("保单终止日期")), note=g("保险标的名称") and f"标的 {g('保险标的名称')}")
        elif t == "policy_person":
            role, p = g("人员类别"), policies.get(g("保单号"))
            role = next((x for x in _ROLE if role.startswith(x)), "") or next((x for x in _ROLE if g(f"{x}名称")), role)
            who = g(f"{role}名称") or name
            info(who=who, who_id=g("人员证件号码"), phone=g("人员联系电话"), address=g("人员联系地址"))
            if p is not None:
                rel(p.name or p.file_name, p.id_no, f"保单{role}", who, g("人员证件号码"), g("人员联系电话"), f"保单 {g('保单号')}")
        elif t == "trust_contract":
            end = ended.get(g("信托登记系统产品编码"))
            asset("trust", g("信托产品名称") or f"信托 {g('信托登记系统产品编码')}", no=g("信托合同编号"), place=g("信托机构名称"),
                  amount=g("当期持有受益权金额", "合同初始金额", "初始委托资金金额", "当期委托资金金额"), quantity=g("当期持有受益权份额", "合同初始份额"),
                  currency=g("资金结算币种"), start=_day(g("受益权起始日", "份额变动日期")), end=_day(g("受益权计划到期日")),
                  status=f"已清算（{_day(end.get('清算日期'))}）" if end is not None and end.get("清算日期") else g("受益权状态"),
                  note=g("受益人全称") and f"受益人 {g('受益人全称')}")
            if g("受益人全称") != name:
                rel(name, idn, "信托受益人", g("受益人全称"), g("受益人证件号码", "受益人证件号码(产品登记号/备案号)"), note=g("信托产品名称"))
        elif t == "wealth_hold":
            asset("wealth", g("产品名称") or f"理财 {g('产品登记编码')}", no=g("产品登记编码"), place=g("发行机构"),
                  amount=g("折算人民币金额", "持有金额"), quantity=g("持有份额"), currency="人民币" if g("折算人民币金额") else g("币种"),
                  as_of=_day(g("持有日期")), note=g("理财收益") and f"收益 {g('理财收益')}")
        elif t == "wealth_product":
            info(phone=g("手机号码"), tel=g("固定电话"), email=g("电子邮箱"), address=g("联系地址"), gender=_SEX.get(g("性别"), ""))
            rel(name, idn, "紧急联系人", g("紧急联系人"), g("紧急联系人证件号码"), g("紧急联系人联系方式"))
        elif t == "bank_wealth":
            asset("wealth", g("金融理财名称"), no=g("金融产品编号"), place=g("反馈单位", "资产管理人"), amount=g("资产总数额"),
                  quantity=g("数量/份额/金额"), currency=g("币种"), start=_day(g("成立日")), end=_day(g("赎回日")), status=g("产品状态"),
                  note="；".join(x for x in (g("质押权人") and f"质押权人 {g('质押权人')}", g("理财账号") and f"理财账号 {g('理财账号')}") if x))
        elif t == "securities":
            asset("securities", g("证券名称", "股票名称") or g("证券代码", "股票代码"), no=g("证券代码", "股票代码"), place=g("证券公司名称", "开户证券公司", "托管券商"),
                  quantity=g("持有数量", "持仓数量", "证券余额", "股份余额", "持股数量", "证券数量"), amount=g("市值", "持仓市值", "证券市值"),
                  as_of=_day(g("持有日期", "持仓日期", "日期", "数据日期")))
        elif t in ("holder", "holder_corp"):
            corp = g("企业(机构)名称", "企业名称") or g("名称")
            wan = "万元" if g("认缴出资额(万元)", "实缴出资额(万元)") else ""
            uscc = g("统一社会信用代码") or corps.get(g("主体身份代码"), "")
            asset("equity", corp, no=uscc, quantity=_unit("%", g("认缴出资比例")),
                  amount=_unit(wan, g("认缴出资额(万元)", "认缴出资额")), currency=g("币种"),
                  start=_day(g("认缴出资期限", "认缴出资时间")) if t == "holder_corp" else "",
                  note="；".join(x for x in (g("实缴出资额(万元)") and f"实缴 {_unit('万元', g('实缴出资额(万元)'))}", g("认缴出资方式")) if x))
            rel(name, idn, "股东", corp, uscc, note=_unit("%", g("认缴出资比例")), company=True)
            if t == "holder":
                info(address=g("住址"), phone=g("电话"), gender=_SEX.get(g("性别"), ""))
        elif t == "corp":
            corp = g("企业(机构)名称")
            info(who=corp, who_id=g("统一社会信用代码"), address=g("住所"), legal=g("法定代表人"))
            if g("法定代表人"):
                rel(g("法定代表人"), idn if name == g("法定代表人") else "", "法定代表人", corp, g("统一社会信用代码"), note=g("登记状态"), company=True)
        elif t == "corp_code":
            info(who=g("机构名称"), who_id=g("统一社会信用代码"), address=g("机构地址"), legal=g("法定代表人"))
            rel(g("法定代表人"), "", "法定代表人", g("机构名称"), g("统一社会信用代码"), note=g("经营状态"), company=True)
        elif t in ("officer", "finance_head", "liaison"):
            corp = g("企业(机构)名称") or g("名称")
            job = g("职务") if t == "officer" else "财务负责人" if t == "finance_head" else "联络员"
            rel(name, idn, job or "主要人员", corp, corps.get(g("主体身份代码"), ""), note="；".join(x for x in (_day(g("代表证期限自/任职起始日期")), g("法定代表人标志/首席代表标志/负责人标识")) if x),
                phone=g("移动电话", "联系电话"), company=True)
            info(phone=g("移动电话", "联系电话"), tel=g("固定电话"), email=g("电子邮箱"), address=g("住址"), gender=_SEX.get(g("性别"), ""))
        elif t == "tax_person":
            info(address=g("居住地址"), email=g("电子邮箱"), phone=g("电话号码"))
        elif t == "tax_job":
            info(work_unit=g("单位名称"), occupation=g("职务名称"))
            rel(name, idn, g("职务名称") or "任职", g("单位名称"), note="税务登记", company=True)
        elif t == "phone_reg":
            num = g("号码", "电话号码", "手机号码")
            info(phone=num, address=g("使用人证件地址"), mail_address=g("通信地址", "使用人通讯地址"), email=g("电子邮箱", "使用人邮件地址"),
                 birthdate=_day(g("使用人生日")), gender=_SEX.get(g("使用人性别"), ""), date=_day(g("入网时间", "受理时间")))
            for who, lab in (("代办人", "手机号代办人"), ("经办人", "手机号经办人"), ("责任人", "手机号责任人")):
                rel(name, idn, lab, g(f"{who}姓名"), g(f"{who}证件号码"), g(f"{who}电话"), f"号码 {num}")
            if g("单位名称"):
                rel(name, idn, "手机号登记单位", g("单位名称"), g("单位证件号码"), note=f"号码 {num}", company=True)
        elif t == "flight":
            trip("航班", g("承运航班号", "市场航班号", "航班号"), g("起飞机场", "出发地", "起飞城市"), g("到达机场", "目的地", "到达城市"),
                 _moment(g("预计起飞日期", "起飞日期", "航班日期"), g("预计起飞时间", "起飞时间")), _moment(g("预计到达日期", "到达日期"), g("预计到达时间", "到达时间")),
                 seat=g("座位号"), note=g("行李总重(kg)") and f"行李 {g('行李总数')} 件 {g('行李总重(kg)')} 公斤")
        elif t == "flight_log":
            done = "未成行" not in r.sheet
            trip("航班", _flight_no(g("航空公司"), g("航班号")), g("起飞机场", "起飞机场三字码"), g("到达机场", "到达机场三字码"),
                 _moment(g("起飞日期"), g("起飞时间")), _moment(g("到达日期"), g("到达时间")), seat=f"{g('座位行号')}{g('座位号')}",
                 status="已成行" if done else "未成行", note="；".join(x for x in (g("票面总价") and f"票价 {g('票面总价')}", g("行李件数") not in ("", "0") and f"行李 {g('行李件数')} 件",
                                                                       g("订票处名字", "出票处office")) if x))
            info(phone=g("手机号"))
            if g("关联目标人"):
                rel(name, idn, g("同行人类别") or "同机", g("关联目标人"), note=f"{_flight_no(g('航空公司'), g('航班号'))} {_day(g('起飞日期'))}")
        elif t == "flight_leave":
            trip("航班", _flight_no(g("航空公司"), g("航班号")), g("起飞港站"), g("到达航站"), _moment(g("航班日期"), g("离港时间")),
                 _late(_moment(g("航班日期"), g("离港时间")), g("进港时间")), seat=g("旅客座位"), status="已成行")
        elif t == "flight_book":
            trip("航班", _flight_no(g("承运航空公司"), g("航班号")), g("起飞机场"), g("到达机场"), _moment(g("出发日期时间") or g("出发日期"), g("出发时间")),
                 _moment(g("到达日期"), g("到达时间")), status="订票取消" if "取消" in g("客票状态") else "已订票",
                 note=g("证件类型") not in ("", "居民身份证") and f"用{g('证件类型')} {g('证件号码')} 订票")
        elif t == "rail_sale":
            st = g("车票状态")
            trip("铁路", g("车号", "车次"), g("发站"), g("到站"), _moment(g("发车日期")), seat=" ".join(x for x in (g("车厢号"), g("座位号")) if x),
                 status="已退票" if "退" in st else "已改签" if "改" in st else "")
        elif t == "exit_doc":
            info(doc=" ".join(x for x in (g("证件种类"), g("证件号码"), _day(g("截止日期", "有效期至")) and f"有效期至 {_day(g('截止日期', '有效期至'))}") if x),
                 date=_day(g("签发日期")))
        elif t in ("train", "train_with"):
            trip("铁路", g("列车车次", "同行车次"), g("发站", "乘车起始站"), g("到站", "乘车终止站"),
                 _moment(g("发车日期", "乘车时间"), g("发车时间")), seat=" ".join(x for x in (g("车厢号"), g("席位号"), g("席别")) if x),
                 status="已退票" if g("退票日期") else "已改签" if g("改签时间") else "", note=g("购票人") and f"购票人 {g('购票人')}")
            if g("购票人") and g("购票人") != name:
                rel(g("购票人"), g("购票人证件号码"), "代买车票", name, idn, note=f"{g('列车车次', '同行车次')} {_day(g('发车日期', '乘车时间'))}")
            if t == "train_with" and r.file_name:
                rel(r.file_name, r.file_id, "铁路同行", name, idn, note=f"{g('同行车次')} {_day(g('乘车时间'))}")
        elif t == "train_mate":
            info(phone=g("手机号码"), tel=g("固定电话"), email=g("电子邮箱"))
            if r.file_name:
                rel(r.file_name, r.file_id, "铁路同行", name, idn, g("手机号码"))
        elif t == "rail_reg":
            info(phone=g("手机号码"), tel=g("固定电话"), email=g("电子邮箱"))
        elif t == "rail_contact":
            info(phone=g("手机号码"), tel=g("固定电话"), email=g("电子邮箱"), address=g("地址"))
            if g("注册人姓名"):
                rel(g("注册人姓名"), "", "12306 常用联系人", name, idn, g("手机号码"))
        elif t == "border":
            trip("出入境", g("航班号", "交通工具", "证件号"), g("口岸", "出入口岸", "出入境口岸"), g("前往国家地区", "前往地"),
                 _moment(g("出入境日期", "出入境时间", "出境时间")), status=g("出入境类型", "出入境状态", "出入标识"))
        elif t == "hotel":
            trip("住宿", g("房间号", "房间号码", "房号"), "", g(*_HOTEL), _moment(g("入住时间", "入住日期")), _moment(g("退房时间", "离店时间", "退房日期")),
                 place=g("旅店地址", "旅馆地址", "酒店地址", "地址") or g("旅店区划", "旅馆区划"))
        elif t == "driver":
            info(address=g("登记住所详址", "登记住址"), mail_address=g("联系住所详址", "联系地址"), phone=g("手机号码", "联系电话"), date=_day(g("初次领证日期")))
        elif t == "violation":
            trip("交通违章", g(*_PLATE), "", g("违法地址", "违法地点", "违章地点", "违章地址"), _moment(g("违法时间", "违章时间")), note=g("违法行为", "违章行为"),
                 place=g("违法地址", "违法地点", "违章地点", "违章地址"), status=g("处理机关"))
            info(car=g(*_PLATE), date=_day(g("违法时间", "违章时间")))
        elif t == "profile":
            info(phone=g("手机号码", "电话号码", "联系电话"), address=g("户籍地址"), mail_address=g("其它地址", "其他地址", "现住址"), work_unit=g("从业单位", "工作单位"),
                 occupation=g("职业"), gender=_SEX.get(g("性别"), ""), birthdate=_day(g("出生日期")), marriage=g("婚姻状况"), degree=g("最高学历"),
                 politics=g("政治面貌"), ethnic=g("民族"), native=g("籍贯"), birthplace=g("出生地区划", "出生地"), army=g("兵役状况", "兵役情况"), alias="、".join(x for x in (g("曾用名"), g("别名绰号")) if x), tag=g("行为标签"))
        elif t == "degree":
            info(degree=" ".join(x for x in (g("最高学历"), g("最高学位")) if x))
        elif t == "closeness":
            who, who_id = about(r)
            ties = closeness_ties(r)
            if r.name and not (name == who and idn in ("", who_id)):
                sc = re.match(r"\d+", g("综合评分"))
                out["pool"].append({"name": who, "id_no": clean_id(who_id), "other": name, "other_id": idn, "phone": re.sub(r"\.0$", "", g("手机号码", "联系电话", "手机号")),
                                    "gender": g("性别"), "score": int(sc[0]) if sc else 0, "ties": ties, "bg": g("背景"), **src})
        elif t == "express":
            me = r.file_name
            phone_ = lambda v: re.sub(r"\.0$", "", v)  # noqa: E731
            # 有的平台另给「规整」「智能补全」列：地址用规整过的，姓名、号码缺了才用补全的
            send = {"name": g("发货人姓名", "发件人姓名", "寄件人姓名", "寄件姓名", "寄件人", "智能补全发件人姓名"),
                    "phone": phone_(g("发货人手机", "发件人手机", "寄件人手机", "寄件手机", "寄件人电话", "发货人电话", "智能补全发件人手机")),
                    "address": g("规整发件人地址", "发货人地址", "发件人地址", "寄件人地址", "寄件地址")}
            recv = {"name": g("收货人姓名", "收件人姓名", "收件姓名", "收件人", "智能补全收件人姓名"),
                    "phone": phone_(g("收货人手机", "收件人手机", "收件手机", "收件人电话", "收货人电话", "智能补全收件人手机")),
                    "address": g("规整收件人地址", "收货人地址", "收件人地址", "收件地址")}
            when = _day(g("揽件时间", "寄件时间", "发货时间", "收件时间", "下单时间", "事件发生时间", "签收时间", "预计到达时间"))
            out["sends"].append({"kind": "寄递", "name": me, "id_no": r.file_id, "time": when, "from": send, "to": recv, "no": g("运单号", "快递单号", "邮件号"),
                                 "item": " ".join(x for x in (g("物品名称", "寄递物品", "内件品名"), g("物品数量") not in ("", "1", "1.0") and f"{_num(g('物品数量'))} 件") if x),
                                 "company": g("公司名称", "快递公司", "寄递企业", "虚拟身份类型"), "amount": "", "status": "",
                                 "insured": g("保价金额", "声明价值", "保价"), "extra": "；".join(f"{k} {v}" for k, v in (("保价", g("保价金额", "声明价值", "保价")), ("重量", g("物品重量", "重量")), ("寄件网点", g("寄件网点"))) if v), **src})
            ids_ = (clean_id(g("寄件人证件号码", "发件人证件号码")), clean_id(g("收件人证件号码", "收货人证件号码")))
            for p_, id_ in zip((send, recv), ids_):
                if p_["name"]:
                    info(who=p_["name"], who_id=id_, phone=p_["phone"], mail_address=p_["address"], date=when)
            if send["name"] and recv["name"]:
                rel(send["name"], ids_[0], "寄递", recv["name"], ids_[1], recv["phone"], f"{when} {g('物品名称', '寄递物品', '内件品名')}".strip())
        elif t == "takeout":
            clean = lambda v: re.sub(r"^[`^\s]+|[`^\s]+$", "", v)  # noqa: E731
            when = _moment(g("支付时间", "创建订单时间", "下单时间"))
            to = {"name": g("收货人", "收货人姓名"), "phone": g("收货手机号", "收货人手机号"), "address": clean(g("收货地址"))}
            city = "".join(dict.fromkeys(x for x in (g("省份"), g("城市")) if x))
            pos = "".join(dict.fromkeys(x for x in (g("定位省份"), g("定位城市"), g("定位区县")) if x))
            out["sends"].append({"kind": "外卖", "name": name, "id_no": idn, "time": when, "from": {"name": g("商家名称", "卖家名称"), "phone": g("商家电话"), "address": g("商家地址"), "city": city},
                                 "to": to, "no": clean(g("外卖订单号", "订单号")), "item": g("菜品", "商品", "物品内容"), "company": g("app", "虚拟身份类型") or "外卖",
                                 "amount": g("实付金额", "订单金额"), "status": g("订单状态"), "at": pos,
                                 "extra": "；".join(x for x in (g("设备型号") and f"设备 {g('设备型号')}", g("下单IP") and f"IP {g('下单IP')}", pos and f"下单定位 {pos}") if x), **src})
            info(phone=g("绑定手机号"), date=when[:10])
        elif t == "bank_customer":
            info(phone="、".join(x for x in (g("联系手机"), g("联系电话")) if x), address=g("住宅地址"), work_unit=g("工作单位"), email=g("邮箱地址"),
                 tel=g("住宅电话"))
            rel(name, idn, "开户代办人", g("代办人姓名"), g("代办人证件号码"), note=g("反馈单位"))
            if g("法人代表"):
                rel(g("法人代表"), g("法人代表证件号码"), "法定代表人", name, idn, note=g("反馈单位"), company=True)
        elif t == "bank_right":
            rel(name, idn, "账户共有权 / 优先权人", g("权利人姓名"), g("证件号码_2"), g("权利人联系方式"), f"账号 {g('账号')}")
        elif t == "hukou":
            info(address=g("户籍地址", "户籍所在地", "户籍地", "户口所在地", "住址"), work_unit=g("服务处所", "工作单位"), occupation=g("职业"),
                 gender=_SEX.get(g("性别"), ""), birthdate=_day(g("出生日期")), phone=g("手机号码", "联系电话"))
            if g("户主姓名") and g("与户主关系") not in ("户主", "本人", ""):
                rel(name, idn, f"户主的{g('与户主关系')}", g("户主姓名"), g("户主证件号码", "户主身份证号"))
        elif t == "marriage":
            st = g("业务类型", "登记类型", "婚姻状态")
            rel(g("男方姓名", "男方"), g("男方证件号码", "男方身份证号", "男方证件号", "男方公民身份号码"), "前配偶" if "离" in st else "配偶", g("女方姓名", "女方"),
                g("女方证件号码", "女方身份证号", "女方证件号", "女方公民身份号码"), note=f"{st} {_day(g('登记日期', '登记时间', '结婚登记日期'))}".strip())
        elif t == "social":
            info(work_unit=g("参保单位", "缴费单位", "单位名称"), date=_day(g("缴费年月", "缴费月份", "起始日期")))
        elif t == "housing_fund":
            info(work_unit=g("缴存单位", "单位名称"), phone=g("手机号码", "联系电话"))
            if g("公积金余额", "账户余额", "余额"):
                asset("fund", "住房公积金", no=g("公积金账号", "个人公积金账号"), place=g("缴存单位", "单位名称"), amount=g("公积金余额", "账户余额", "余额"))
        elif t == "credit_base":
            info(gender=_SEX.get(g("性别"), ""), birthdate=_day(g("出生日期")), email=g("电子邮箱"), mail_address=g("通讯地址"),
                 address=g("户籍地址"), date=_day(g("报告时间")))
        elif t == "credit_phone":
            info(phone=g("手机号码"), date=_day(g("信息更新日期")))
        elif t == "credit_marriage":
            info(marriage=_MARRY.get(g("婚姻状况"), ""))
            rel(name, idn, "配偶" if _MARRY.get(g("婚姻状况")) != "离婚" else "前配偶", g("配偶姓名"), g("配偶证件号码"), g("配偶联系电话"), g("配偶工作单位"))
        elif t == "credit_home":
            info(mail_address=g("居住地址"), tel=g("住宅电话"), date=_day(g("信息更新日期")))
        elif t == "credit_job":
            info(work_unit=g("工作单位"), date=_day(g("信息更新日期")))
        elif t == "credit_loan":
            code = g("业务种类")
            loan = _LOAN.get(code, "") if r.get("被查询者姓名") else ""
            if loan:
                out["info"].append({"name": name, "id_no": idn, "field": "loan", "value": f"{loan} {g('借款金额')} {g('币种')}，"
                                    f"{_day(g('开立日期'))} 开立" + (f"，余额 {g('最新余额')}" if g("最新余额") else ""), "date": _day(g("开立日期")), **src})
        elif t == "credit_member":
            rel(g("姓名"), g("证件号码"), "主要人员", g("企业名称"), note="征信报告", company=True)
        elif t == "credit_owner":
            rel(g("企业名称"), "", "实际控制人" if g("实际控制人名称") else "上级机构" if g("上级机构名称") else "出资人",
                g("实际控制人名称", "上级机构名称", "出资人名称"), g("实际控制人身份标识号码", "上级机构身份标识号码"), note="征信报告", company=True)
    # 理财持有按日列出很多条：同一产品只留最后一天
    last: dict[tuple, dict] = {}
    keep = []
    for a in out["assets"]:
        if a["kind"] == "wealth" and a.get("as_of"):
            k = (a["owner_id"] or a["owner"], a["no"], a["title"])
            if k not in last or last[k]["as_of"] < a["as_of"]:
                last[k] = a
        else:
            keep.append(a)
    out["assets"] = keep + list(last.values())
    mark_kin(out["pool"])
    return out
