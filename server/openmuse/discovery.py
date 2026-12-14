"""Progressive tool disclosure for providers without native search."""
import re

from work_agent_sdk.core.messages import ToolResultMessage, UserMessage
from work_agent_sdk.runtime.turn.catalog import schema_of
from work_agent_sdk.runtime.turn.tool_search import ToolSearch
from openmuse.api.connectors import tool_connector

_INTENT_HINTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("weather", re.compile(r"天气|气温|温度|下雨|降水|台风|穿衣|冷不冷|热不热|weather|forecast", re.I)),
    ("transport", re.compile(r"航班|机票|飞往|直飞|高铁|火车|动车|车次|余票|酒店|住宿|民宿|订房|订票|flight|hotel|train", re.I)),
    ("email", re.compile(r"邮件|写信|发信|回复邮件|草稿|email|mail", re.I)),
    ("calendar", re.compile(r"日程|日历|会议|纪要|约会|安排|计划|课表|下周|周日程|ics|calendar|meeting|schedule", re.I)),
    ("maps", re.compile(r"地图|路线|怎么去|导航|附近|餐厅|景点|美食|商圈|route|place|map", re.I)),
    ("routines", re.compile(r"定时|提醒|每天|每周|每月|例行|监控|网页变化|自动化|重复劳动|webhook|routine|schedule|scout", re.I)),
    ("canvas", re.compile(r"画布|看板|互动页|页面|主页|持久化|仪表盘|图表|可视化|柱状图|折线图|走势图|温度图|饼图|预算|分配|高清图|canvas|page|board|chart|budget|png", re.I)),
    ("office", re.compile(r"ppt|pptx|幻灯片|演示文稿|excel|xlsx|电子表格|word|docx|pdf|zip|压缩|打包|文档|报告", re.I)),
    ("todos", re.compile(r"待办|清单|todo|任务列表|记一下要做", re.I)),
    ("visual", re.compile(r"深度研究|调研|对比分析|选购|推荐|路线|行程|周末|旅游|找图|搜图|配图|图片|照片|实拍|论文|文献|github\.com|开源|仓库|star|commit|许可证|arxiv|paper|image|research", re.I)),
    ("learn", re.compile(r"学习技能|记住|分析套路|固定流程|以后每次|沉淀技能|新技能|创建伙伴|新建伙伴|创建bot|模板|skill|partner", re.I)),
    ("mcp", re.compile(r"mcp|ext-apps|ui://|远程工具|连接器", re.I)),
    ("video", re.compile(r"b站|bilibili|视频|热榜|up主", re.I)),
)


def enabled(name, user):
    connector = tool_connector(name)
    return not connector or bool(user and user.settings.get(connector, True))


def _prewarm_tools(groups: dict[str, list], messages: list) -> set[str]:
    text = ""
    for msg in reversed(messages):
        if isinstance(msg, UserMessage):
            content = getattr(msg, "content", None)
            if isinstance(content, list):
                text = "".join(getattr(p, "text", "") for p in content)
            else:
                text = getattr(msg, "text", "") or str(content or "")
            break
    if not text:
        return set()
    warmed: set[str] = set()
    for prefix, pattern in _INTENT_HINTS:
        if not pattern.search(text):
            continue
        for label, tools in groups.items():
            if label.lower().startswith(prefix):
                warmed.update(t.name for t in tools)
    return warmed


class Discovery:
    def __init__(self, groups):
        self.groups = groups
        self.names = {tool.name for tools in groups.values() for tool in tools}
        self.search = ToolSearch(self.candidates)
        self.search.description = (
            "Discover specialized tools by capability. Search in English or Chinese. "
            "Matching tools become callable on the next step. Available categories: "
            + " / ".join(groups)
        )

    async def candidates(self, ctx):
        from openmuse.agent import user_of
        user = await user_of(ctx)
        sources = []
        for label, tools in self.groups.items():
            schemas = [await schema_of(t, ctx) for t in tools
                       if enabled(t.name, user) and all(ctx.has_resource(r) for r in t.requires)]
            if schemas:
                sources.append((label, label, schemas))
        return sources, []

    def select(self, request, user, turn_id):
        # Use persisted search results + lightweight Turn-1 intent pre-warming
        # so obvious Chinese queries don't waste an extra tool_search round-trip.
        loaded = {name for m in request.messages if isinstance(m, ToolResultMessage)
                  and m.turn_id == turn_id and m.tool_name == self.search.name and not m.error for name in m.loaded_tools}
        loaded |= _prewarm_tools(self.groups, request.messages)
        request.tools = [t for t in request.tools if enabled(t["name"], user)
                         and (t["name"] not in self.names or t["name"] in loaded)]
        visible = {t["name"] for t in request.tools} & loaded
        if visible & {"search_flights", "search_hotels", "search_trains", "train_price_live", "show_flights"}:
            request.system += ("\n确认日期与人数后调用对应实时查询。高铁优先 train_price_live，超过14天或失败再 search_trains。"
                               "完整呈现官方车次。仅用实查价格，失败明确未取到，禁止估价或占位卡片。")
        if "manage_routine" in visible:
            request.system += "\n条件提醒用 create + schedule + trigger.watch；仅提醒设 notify_only=true。数值用 numeric、number_pattern 和 number，跌破设 above=false。"
        if visible & {"draft_email", "revise_email", "export_calendar_file"}:
            request.system += "\n邮件用 draft_email，修改用 revise_email 保留原事实。下载 ICS 用 export_calendar_file，修订传原上传 ID 为 revises。"
