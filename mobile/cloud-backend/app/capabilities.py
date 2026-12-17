"""Compact, local capability retrieval. Ranking never grants authorization."""
import os
import re
from dataclasses import dataclass

from .contract import MCP_ONLY
from .orchestration import READ_NAMES


@dataclass(frozen=True)
class Card:
    name: str
    examples: str
    aliases: str
    avoid: str
    inputs: str
    proof: str
    external_write: bool = False

    def description(self):
        return (f" 适用{self.examples}。区别于{self.avoid}。输入{self.inputs}。核对{self.proof}。"
                + ("会改变外部状态。" if self.external_write else "不改外部状态。"))


CARDS = {c.name:c for c in (
    Card("mcp__weather__get_weather","天气预报、降水、带伞、晾晒","天气|气温|降水|下雨|雨具|带.{0,2}伞|淋湿|晾晒|晾被|下雪|刮风|冷不冷|穿衣|预报","历史气候","城市和天数","地点、日期、摄氏度及降雨概率%"),
    Card("mcp__time_utils__convert_timezone","跨城时差、那边几时","时区|时差|那边.{0,4}几|几时|当地.{0,4}几点|钟表显示|夏令时|换算.{0,8}时间","新建会议","两地和具体时间","当地日期、时间与时区"),
    Card("mcp__time_utils__get_china_holiday_info","法定假日、补班","法定假|调休|放假|补班|节假日|工作日","时差","日期或年份","节日及工作状态"),
    Card("mcp__finance__convert_currency","汇率换算、牌价、兑换","汇率|牌价|兑换|折合|换汇|能兑|能换.{0,10}(?:元|币|镑)|欧元|法郎|澳元|人民币|美元|英镑","股价","金额和币种对","报价日期、币种与金额"),
    Card("mcp__finance__get_stock_quote","股票行情、股价","股票|股价|港股|美股|沪深|A股|收盘价","换汇","证券代码","证券市场和报价单位"),
    Card("mcp__finance__get_crypto_price","数字货币价格","加密货币|比特币|以太坊|币价|\\bbtc\\b","股票","代币代码","计价币种及价格"),
    Card("mcp__12306__query_train_tickets","列车余票、二等座、G 字头","12306|[gdc]\\s*字头|高铁|动车|车次|[一二]等座|硬卧|软卧|余票|车票|列车","航班","起止站和日期","站点、席别、车次及余票"),
    Card("mcp__knowledge__search_github_repos","GitHub 仓库、官方源码地址、收藏数","github|开源|代码库|仓库|源码|源代码|点星|star数|收藏数","网页摘要","项目名","官方组织、仓库地址和星数"),
    Card("mcp__knowledge__search_arxiv","论文与预印本","arxiv|论文|预印本|学术文献","百科","研究主题","论文编号、标题、日期"),
    Card("mcp__knowledge__search_wikipedia","维基百科词条","维基|百科|wikipedia","论文","名称与语言","词条链接"),
    Card("mcp__media__get_youtube_video","YouTube 视频字幕","youtube|youtu\\.be","B站","链接或视频 ID","视频编号、标题及可用字幕"),
    Card("mcp__media__get_bilibili_video","B站视频详情","b站|哔哩哔哩|bilibili|bv号","YouTube","链接或 BV 号","BV 号、标题及分集"),
    Card("mcp__calendar__calendar_list","查询已有日历事件","日程|日历|会议安排|哪天有空","新建事件","日期区间","事件编号和起止时间"),
    Card("mcp__calendar__calendar_create","创建日历事件","(?:新建|创建|添加|写入|加到|安排).{0,6}(日程|日历|事件|会议)","仅导出 ICS","标题和起止时间","审批后的事件编号",True),
    Card("mcp__calendar__calendar_export_ics","导出已有日程","(?:已有|现有|该).{0,4}(日程|事件).{0,6}(导出|ics)","生成独立文件","已存在的事件 ID","ICS 附件"),
    Card("mcp__sqlite_data__query_sqlite","数据库只读汇总","sqlite|\\.db\\b|数据库|sql查询","更新记录","文件路径和查询语句","列名及行数"),
    Card("run_python","制表、格式转换、核算、生成 ICS","做成表|做表|制表|excel|xlsx|对账|合计|汇总|\\.?(?:ics|ndjson)|日历文件|解析|可编辑.{0,4}明细","新建在线日程","工作区输入和目标格式","试算与总数，文件需分享"),
    Card("pdf_process","PDF 拆分、拼接、转图片","pdf|拆页|抽页","文字编辑","路径和页码","交付页数与顺序"),
    Card("mcp__websearch__web_search","网页搜索、公开信息","网页搜索|全网搜索|公开信息|网上搜","指定专用来源","查询词","原始网址及标题"),
    Card("mcp__fetch__fetch_webpage","读取网址正文","网页正文|抓取网页|获取网页","交互式表单","公开网址","实际返回正文"),
)}


def active():
    return os.getenv("GROKBOT_CAPABILITIES","1")!="0"


def prohibited(name,text):
    if not active():
        return False
    readonly = re.search(r"只读|只(?:能|要|需)?(?:查看|查询|读|查|看)|仅(?:查看|查询|查|看|浏览)|不要改动|禁止写入",text)
    if name=="mcp__calendar__calendar_create":
        return bool(readonly or re.search(r"(?:不要|禁止|不能|无需|不用).{0,5}(?:日历|日程|事件)",text)
                    or (re.search(r"ics|日历文件|时区|时差|几时",text,re.I)
                        and not re.search(CARDS[name].aliases,text)))
    if name=="email_send":
        return bool(readonly or re.search(r"仅草拟|只拟|拟.{0,4}草稿|草稿(?!.*(?:并发送|再发送))|仅拟|只写|只给正文|(?:不|禁止|无需|别).{0,3}(?:发送|发出|外发)",text))
    if name in ("browser_auto_task","browser_click","browser_type","browser_press_key",
                "browser_select_option","browser_upload_file","browser_fill_credential"):
        return bool(readonly and not re.search(r"翻页|下一页|展开|点开",text))
    if name.startswith("mcp__") and readonly:
        return name not in READ_NAMES | {"mcp__calendar__calendar_list","mcp__calendar__calendar_export_ics"}
    if name in ("routine_propose","phone_bridge","delegate_to_bot","run_shell","memory_save","memory_forget","skill_save"):
        return bool(readonly)
    return False


def rank(text):
    if not active():
        return {}
    ranked = {}
    for name, card in CARDS.items():
        if prohibited(name,text):
            continue
        hits = {m.group() for m in re.finditer(card.aliases,text,re.I)}
        if hits:
            ranked[name] = 200 + min(40,len(hits)*5)
    return ranked


def servers(text):
    return {n.split("__")[1] for n in rank(text) if n.startswith("mcp__")}


def required_tools(text):
    if not MCP_ONLY.search(text):
        return set()
    return {name for name in rank(text) if name in READ_NAMES and not name.startswith(("mcp__websearch__","mcp__fetch__"))}


def need_details(text):
    if re.search(r"客单价|每笔平均|平均每笔",text) and re.search(r"只有|仅有|仅知道|缺少|没有",text):
        return "核对是否有订单数或交易笔数，只有总金额不能推算均值。"
    if re.search(r"我这边|对方那里|那边几点",text):
        return "先核对两地、日期和时区，关键条件不明确时只追问缺失项。"
    return ""
