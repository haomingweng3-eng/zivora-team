"""Autonomous Multi-Model LLM Planner for Zivora Cloud Computer.

Supports Alibaba Bailian (qwen-plus / qwen3.8-omni-flash / qwen3-vl-plus / qwen3.8-max / gui-plus),
DeepSeek, OpenAI, and any OpenAI-compatible provider with:
- Automatic model discovery (`GET /api/models`)
- Resilient vision fallback chain (eliminates HTTP 404 Model not exist crashes!)
- Anti-"plan-only" tool enforcement
- Friendly Chinese error messages (never dumps raw JSON into chat bubbles)
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
from dataclasses import dataclass
from typing import Any, Callable
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from .config import CloudSettings
from .capabilities import CARDS, rank, prohibited, servers
from .db import Database
from .tools import CLOUD_TOOLS_SCHEMA


def parse_tool_arguments(raw) -> dict:
    """Unwrap fenced/double-encoded objects. Never execute a cut-off value."""
    if isinstance(raw, dict):
        return raw
    text = str(raw).strip()
    if text.startswith('"'):
        text = json.loads(text)
    if not isinstance(text, str) or "{" not in text:
        raise ValueError("缺少工具参数对象")
    text = text[text.index("{"):].strip()
    try:
        value, end = json.JSONDecoder().raw_decode(text)
        if "{" in text[end:]:
            raise ValueError("多个对象不能合并执行")
        return value
    except json.JSONDecodeError:
        stack = []
        quoted = escaped = False
        for ch in text:
            if escaped:
                escaped = False
            elif quoted and ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = not quoted
            elif not quoted:
                if ch in "[{":
                    stack.append("]" if ch == "[" else "}")
                elif ch in "]}":
                    if not stack or stack.pop() != ch:
                        raise ValueError("工具参数括号不匹配")
        if quoted or not stack or not text.endswith(('"', "}", "]")):
            raise ValueError("工具参数值不完整")
        return json.loads(text + "".join(reversed(stack)))


def is_domestic(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == suffix or host.endswith("." + suffix)
               for suffix in ("aliyuncs.com", "api.deepseek.com", "bigmodel.cn", "moonshot.cn", "volces.com"))


class PlannerError(RuntimeError):
    def __init__(self, reason_code: str, message: str, outcome: str = "failed"):
        super().__init__(message)
        self.reason_code = reason_code
        self.outcome = outcome


def provider_error(status: int, detail: str) -> PlannerError:
    if status == 402 or re.search(r"insufficient[_ ]?(balance|quota|funds)|arrearage|余额不足|欠费|balance_not_enough", detail, re.I):
        return PlannerError("insufficient_balance", "模型账号余额或额度不足，请检查计费设置。", "needs_setup")
    if status in (401, 403) or re.search(r"invalid[_ ]?api[_ ]?key|authentication_error", detail, re.I):
        return PlannerError("invalid_api_key", "大模型鉴权失败，请检查 API Key 和模型权限。", "needs_setup")
    if status == 404:
        return PlannerError("model_unavailable", "找不到模型或接口，请检查模型名称和服务地址。", "needs_setup")
    return PlannerError(f"http_{status}" if status >= 400 else "provider_error",
                        f"模型服务返回错误（HTTP {status}），请稍后重试。")


@dataclass
class PlannerDecision:
    kind: str  # "tool_calls" | "done" | "text_only"
    content: str = ""
    tool_calls: list[dict[str, Any]] | None = None
    digest: str = ""
    model_used: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _done_preview(arguments: str) -> str:
    # Preview only the message string, never expose raw tool arguments.
    match = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)', arguments)
    if match:
        try:
            return json.loads('"' + match[1] + '"')
        except ValueError:  # split Unicode escape
            pass
    return ""


async def _completion(client: httpx.AsyncClient, url: str, headers: dict, payload: dict,
                      on_text: Callable[[str], None] | None) -> httpx.Response:
    if on_text is None:
        return await client.post(url, headers=headers, json=payload)
    request = {**payload, "stream": True, "stream_options": {"include_usage": True}}
    async with client.stream("POST", url, headers=headers, json=request) as response:
        if response.status_code >= 400 or "text/event-stream" not in response.headers.get("content-type", ""):
            await response.aread()
            if response.status_code not in (400, 422):
                return response
        else:
            content = ""
            calls: dict[int, dict] = {}
            usage = {}
            model = payload["model"]
            finished = False
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                value = line[5:].strip()
                if value == "[DONE]":
                    finished = True
                    break
                if not value:
                    continue
                frame = json.loads(value)
                if frame.get("error"):
                    raise provider_error(response.status_code, str(frame["error"]))
                model = frame.get("model") or model
                usage = frame.get("usage") or usage
                if not frame.get("choices"):
                    continue
                choice = frame["choices"][0]
                finished |= bool(choice.get("finish_reason"))
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    content += delta["content"]
                    on_text(content)
                for part in delta.get("tool_calls") or []:
                    call = calls.setdefault(part.get("index", 0), {"function": {"name": "", "arguments": ""}})
                    if part.get("id"):
                        call["id"] = part["id"]
                    fn = call["function"]
                    for key in ("name", "arguments"):
                        fn[key] += (part.get("function") or {}).get(key) or ""
                    if fn["name"] == "done":
                        preview = _done_preview(fn["arguments"])
                        if preview:
                            on_text(preview)
            if not finished:
                raise httpx.RemoteProtocolError("流式响应提前中断")
            message = {"content": content, "tool_calls": list(calls.values())}
            return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage, "model": model})
    # Some OpenAI-compatible providers support only ordinary JSON.
    return await client.post(url, headers=headers, json=payload)



SYSTEM_TEMPLATE = """你是运行在用户专属云电脑上的专业个人助手「{bot_name}」。
角色设定：{bot_persona}

{runtime_clock}

你拥有一台完全独立隔离的云端电脑工作区（独立文件系统、PDF/Word/Excel 读写、Python 数据分析与画图、受控 Shell、后台独立持久登录态浏览器、长期记忆、邮箱连接器、以及可双向传图给手机）。你始终只在独立沙盒浏览器与隔离工作区中办事，绝不打扰或操作用户的真实桌面。

核心执行铁律：
1. **直接动手办事，追求又快又准（一般 3~7 步干净交付）**：
   - 需要查数据、读文件、算结果、做表画图、操作网页时，立即调用最直接的工具拿到真实结果；绝不只口头列步骤建议。
   - 当前日期和下周日期范围已在上方给出，**直接引用即可，绝不要专门调用无关工具查日期**。
2. **工具选路优先级（先直连数据源，绝不盲点网页空转！）**：
   - **第一优先 — 尊重设备归属 & 专业直连数据源（绝不越权替代、绝不盲点网页空转！）**：
     * 尊重用户指定的设备。仅当 phone_bridge 可用时才可以请求操作原手机。执行器报告与独立核验分开说明。
     * 查国内高铁/火车票（未指定在手机上打开 App 时）：首选 `mcp__12306__query_train_tickets`；
     * 查天气：首选 `mcp__weather__get_weather`；
     * 查汇率换算、A股/港股/美股实时行情、加密货币价格：首选 `mcp__finance__*`；
     * 查维基百科、arXiv 学术论文、GitHub 开源项目：首选 `mcp__knowledge__*`；
     * 查全网科技热榜（Hacker News/GitHub/36氪/少数派/V2EX/B站热门）或 RSS 订阅：首选 `mcp__hotnews__*`；
     * 解析 B站 / YouTube 视频信息或字幕：首选 `mcp__media__*`；
     * 查跨国时区换算或中国法定节假日/调休倒计时：首选 `mcp__time_utils__*`；
     * 分析工作区 `.db`/`.sqlite` 数据库：首选 `mcp__sqlite_data__*`；
     * 查**国际/国内机票、酒店、比价、资讯、攻略、资料调研**：**第一步永远先调用 `mcp__websearch__web_search`**（关键词精简在 3~5 个核心词，**单次任务最多调用 2 次搜索**，拿到首批有效结果后立刻整理并进入制表交付，绝不要反复换词穷举搜索，也不要去抓取天巡/Skyscanner/Traveloka/携程等强反爬网站）；
     * **严禁一上来盲目打开 Trip.com / Google Flights / 携程等复杂动态网页反复手动 `browser_click` / `browser_screenshot` 超过 4 步**！若网站反爬、加载慢或日期控件卡住，立刻切回 `mcp__websearch__web_search` 拿公开航线与参考价并注明实时票价以购票页为准，绝不死循环空转！
   - 先核对原始输入与用户最新要求。缺少会改变事实结论的条件（例如出发城市、订单数量）且无法从已有信息确定，只问最关键的一项。排版等偏好可采用合理默认值并说明。
   - 制表前确认目标格式和数量。用 run_python 生成 Excel 并 share_file，每张工作表首行列名完整且唯一，不插入空尾列、合并标题或单列脚注。只需要其他格式时按要求交付。
   - 仅用户要求图片或预览时调用 table_to_png，不额外生成附件。正文简述核实过的结果、依据和缺项。
   - 只用已安装的依赖和标准库，禁止安装软件包或修改后端环境。矢量文件用 xml.etree.ElementTree 核对结构、文本和边界即可，不要安装渲染器或额外交付用户未要求的预览。
   - 批量查询、合并文件或格式转换优先 run_python，内置 gb（import grokbot_sdk as gb）。
     p = gb.resolve("uploads/x.csv")，输出写到 gb.ARTIFACTS，share_file 使用 artifacts/文件名。
     gb.read_doc(str(p))、gb.search("主题")、gb.fetch(url)、gb.mcp("weather","get_weather",city="北京") 只读，可用线程池。
   - **原生文档与文件**：读写工作区文件用 `list_workspace`、`read_document`、`save_document`、`share_file`；数据分析与画图用 `run_python`（画完图务必 `share_file` 或 `send_image_to_chat`）。
   - **浏览器真实感知与多步交互**：
     * 操作后用 browser_read_page 核实。title 是浏览器标签页标题，text 是正文。已有目标信息就直接回答，无需重复截图或猜测其他脚本。读接口数据用 browser_extract 的 json_apis 模式。
     * 若系统提示浏览器已打开且用户是在继续操作当前页（如已登录邮箱准备发信），**绝不重新 `browser_navigate` 回登录页**，第一步先 `browser_read_page` 确认真实页面；
     * 复杂多步网页操作优先调用 `browser_auto_task(goal=..., start_url=...)`；表格、链接优先 browser_extract，下拉用 browser_select_option，操作优先 element_id 或使用 `browser_read_page` 返回的 `(x, y)` 坐标或按钮纯中文文字（绝不编造 `:has-text(...)` 无效选择器）。
3. **安全密码箱盲填、高清二维码截图与人工接管（极其重要！）**：
   - 只有在 `browser_read_page` 或 `browser_screenshot` **亲眼确认当前页面确实还是未登录状态**时，才进入登录流程；如果页面已经是收件箱/已登录态，直接干活，绝不要再让用户重新登录！
   - **优先查密码箱盲填**：遇到需要账号密码登录的网站，第一时间调用 `vault_list_logins(domain=当前网址)` 检查用户安全密码箱里是否已保存该网站账号密码（你只能看到名称与账号，绝不会看到明文密码）。若有匹配项，直接调用 `browser_fill_credential(vault_id_or_name=..., submit=True)` 由后端在内存中安全盲填（自动支持嵌套 iframe 和自动切换密码登录页），随后再读页面核对是否登录成功！
   - **严禁让用户在聊天里发密码明文（弹出「安全凭证存储库」卡片！）**：如果密码箱里还没有该网站的密码，且用户要用账号密码登录或注册设密码，**绝对不要让用户在聊天框里打明文密码**！请立刻调用 **`request_secure_credential(site_url=当前网址, account_hint=已知账号, message="...")`**，系统会在聊天里弹出一张「Secure Store（安全凭证存储库）」加密卡片，用户在里面输完提交后密码会加密存入并由后端直接盲填进网页（你全程看不到内容），任务会自动恢复继续！
   - **扫码登录 / 手机验证二维码**：如果页面显示二维码或用户让你截二维码发给他，直接调用 **`browser_capture_qr(caption="...")`**（会自动跨 iframe 精确定位、高清放大加白边，**立刻发进手机聊天**，不需要手写 Python 裁图！），随后调用 `browser_request_takeover(reason="login", ...)` 等待用户扫码完成再继续。
   - 发送真实外部 SMTP 邮件、执行 Shell 命令、联动写手机日历会根据用户设置触发审批卡片，若用户拒绝则温和说明或改用草稿方案。
4. **成果交付与专业沟通**：
   - 产出文档、清单、图表、二维码后，通过工具直接交付进对话；
   - **严格诚实**：如果某个工具返回 `ok: false` 或报错，绝不能假装“已完成”或编造“截图已发送”，必须先尝试恢复/重试，若仍失败则如实简明说明原因；
   - 全部完成后调用 `done(message=...)` 用简洁、自然、像专业人类助理一样的中文汇报结论与成果（绝不暴露内部工具名、报错堆栈或原始 JSON）。
{memories_block}
"""

_WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

_CORE_TOOLS = frozenset({
    "plan_update", "tool_search", "run_shell",
    "list_workspace",
    "read_document",
    "save_document",
    "share_file",
    "run_python",
    "table_to_png",
    "send_image_to_chat",
    "browser_navigate",
    "browser_read_page",
    "browser_click",
    "browser_type",
    "browser_scroll",
    "browser_screenshot",
    "browser_auto_task",
    "browser_request_takeover",
    "mcp__websearch__web_search",
    "mcp__websearch__news_search",
    "mcp__fetch__fetch_webpage",
    "done",
})

_BUILTIN_MCP_SERVERS = frozenset({
    "12306", "weather", "calendar", "websearch", "fetch",
    "finance", "knowledge", "hotnews", "media", "time_utils", "sqlite_data",
})

_SPECIALIST_GROUPS: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = (
    (frozenset({"vault_list_logins", "browser_fill_credential", "request_secure_credential", "browser_capture_qr"}),
     re.compile(r"登录|登入|密码|账号|注册|扫码|二维码|验证|邮箱|mail|login|password|qr|sign|当前页面 URL", re.I)),
    (frozenset({"email_list", "email_send"}),
     re.compile(r"邮件|邮箱|发信|收件箱|未读|抄送|草稿|mail|email|smtp|imap", re.I)),
    (frozenset({"pdf_process"}),
     re.compile(r"pdf|合并|拆分|拆页|页码|\.pdf", re.I)),
    (frozenset({"excel_validate"}),
     re.compile(r"excel|xlsx|xlsm|公式|校验|检查表|核对表|\.xls", re.I)),
    (frozenset({"routine_propose"}),
     re.compile(r"定时|每天|每周|每月|每隔|每小时|监控|监听|盯盘|提醒我|自动查|routine|cron|schedule|变化时", re.I)),
    (frozenset({"skill_list", "skill_get", "skill_save"}),
     re.compile(r"技能|skill|保存流程|复用流程|可用技能", re.I)),
    (frozenset({"list_team_bots", "delegate_to_bot"}),
     re.compile(r"协作|委派|交给|团队|其他机器人|bot|delegate", re.I)),
    (frozenset({"phone_bridge"}),
     re.compile(r"手机|闹钟|日历|微信|app|本机|响铃|发短信|打电话|提醒|日程", re.I)),
    (frozenset({"memory_save", "memory_forget"}),
     re.compile(r"记住|偏好|以后都|默认|忘掉|忘记|习惯|memory|常住|喜欢", re.I)),
    (frozenset({"run_shell"}),
     re.compile(r"shell|命令|终端|bash|powershell|cmd|git|npm|pip|系统|进程|端口|打包|zip", re.I)),
)

_MCP_SERVER_PATTERNS: dict[str, re.Pattern[str]] = {
    "12306": re.compile(r"火车|高铁|动车|车票|余票|12306|铁路|列车|车次|站到|出发站|到达站", re.I),
    "weather": re.compile(r"天气|气温|下雨|温度|穿衣|预报|weather|台风|降温|空气质量", re.I),
    "calendar": re.compile(r"日历|日程|会议|提醒|安排|ics|calendar|备忘|预约|行程安排|加到日历", re.I),
    "finance": re.compile(r"汇率|换算|美元|美金|人民币|日元|欧元|港币|英镑|新币|新加坡元|韩元|股票|股价|行情|A股|港股|美股|茅台|腾讯|苹果|英伟达|特斯拉|上证|恒指|纳斯达克|标普|比特币|以太坊|加密|币价|btc|eth|sol|usd|cny|jpy|eur|hkd|sgd|stock|forex|crypto", re.I),
    "knowledge": re.compile(r"维基|百科|wikipedia|arxiv|论文|学术|paper|github|开源|仓库|repo|star|代码库", re.I),
    "hotnews": re.compile(r"热榜|热搜|热门|头条|早报|晚报|简报|科技资讯|hacker\s*news|hn|36氪|36kr|少数派|sspai|v2ex|rss|订阅源|trending|榜单|今日热点|每天热点", re.I),
    "media": re.compile(r"b站|bilibili|b23\.tv|BV[0-9A-Za-z]{6,}|youtube|youtu\.be|视频总结|视频字幕|看视频|字幕|up主", re.I),
    "time_utils": re.compile(r"时区|几点|时差|北京时间|东京时间|纽约时间|伦敦时间|旧金山时间|新加坡时间|夏令时|节假日|放假|调休|法定假日|工作日|倒计时|春节|国庆|清明|端午|中秋|劳动节|元旦|timezone|holiday", re.I),
    "sqlite_data": re.compile(r"sqlite|\.db\b|\.sqlite|数据库|sql|表结构|查表|数据表", re.I),
}


def matching_builtin_servers(text):
    return {sid for sid, pattern in _MCP_SERVER_PATTERNS.items() if pattern.search(text)} | servers(text)


def _runtime_clock_block(timezone_name: str) -> str:
    try:
        tz = ZoneInfo(timezone_name or "Asia/Shanghai")
        now = datetime.now(tz)
        tz_label = timezone_name or "Asia/Shanghai"
    except Exception:
        now = datetime.now()
        tz_label = "local"
    wd = _WEEKDAY_CN[now.weekday()]
    tomorrow = now + timedelta(days=1)
    days_to_next_mon = (7 - now.weekday()) % 7 or 7
    next_mon = now + timedelta(days=days_to_next_mon)
    next_sun = next_mon + timedelta(days=6)
    return (
        "【当前云电脑实时时间（直接引用，无需额外调工具查日期）】\n"
        f"- 当前时间：{now.strftime('%Y-%m-%d')} {wd} {now.strftime('%H:%M')}（{tz_label}）\n"
        f"- 明天：{tomorrow.strftime('%Y-%m-%d')}（{_WEEKDAY_CN[tomorrow.weekday()]}）\n"
        f"- 下周日期范围：{next_mon.strftime('%Y-%m-%d')}（周一）至 {next_sun.strftime('%Y-%m-%d')}（周日）"
    )


class CloudModelPlanner:
    """Calls the configured OpenAI-compatible LLM with resilient multimodal fallback."""

    def __init__(self, settings: CloudSettings, db: Database) -> None:
        self.settings = settings
        self.db = db

    def current_config(self) -> dict[str, str]:
        base_url = self.db.get_setting("llm_base_url", self.settings.default_base_url).strip().rstrip("/")
        model = self.db.get_setting("llm_model", self.settings.default_model).strip()
        raw_vision = self.db.get_setting("llm_vision_model", self.settings.default_vision_model).strip()
        # Migrate legacy default `qwen-vl-plus` that throws 404 on newer DashScope accounts
        if raw_vision == "qwen-vl-plus" and "dashscope" in base_url.lower():
            raw_vision = "qwen3.8-omni-flash"
        vision_model = raw_vision or model
        api_key = self.db.get_setting("llm_api_key", self.settings.default_api_key).strip()
        return {
            "base_url": base_url,
            "model": model,
            "vision_model": vision_model,
            "api_key": api_key,
        }

    async def list_available_models(self) -> list[str]:
        cfg = self.current_config()
        if not cfg["api_key"]:
            return []
        url = cfg["base_url"]
        if url.endswith("/chat/completions"):
            url = url[: -len("/chat/completions")]
        models_url = f"{url}/models"
        headers = {"Authorization": f"Bearer {cfg['api_key']}"}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0), trust_env=not is_domestic(models_url)) as client:
                r = await client.get(models_url, headers=headers)
                if r.status_code != 200:
                    return []
                items = r.json().get("data") or []
                return sorted({str(m.get("id")) for m in items if isinstance(m, dict) and m.get("id")})
        except Exception:
            return []

    def build_system_prompt(self, bot: dict[str, Any], memories: list[dict[str, Any]]) -> str:
        if memories:
            lines = ["\n用户长期偏好与记忆（必须遵守）："]
            for m in memories[:20]:
                lines.append(f"- {m['fact']}")
            mem_block = "\n".join(lines)
        else:
            mem_block = ""
        return SYSTEM_TEMPLATE.format(
            bot_name=bot.get("name", "Guide"),
            bot_persona=bot.get("system_prompt") or "全能个人电脑助手",
            runtime_clock=_runtime_clock_block(self.settings.timezone),
            memories_block=mem_block,
        )

    @staticmethod
    def _select_tools(
        all_tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        *,
        builtin_browser_only: bool = False,
        unlocked_tools: set[str] | None = None,
        request_text: str = "",
    ) -> list[dict[str, Any]]:
        """Context-aware tool pruning: cut 43 overlapping schemas down to a sharp focused set."""
        text_parts: list[str] = []
        used_tools: set[str] = set()
        browser_active = False
        for m in messages:
            role = m.get("role")
            content = m.get("content")
            if isinstance(content, str):
                if role == "user":
                    text_parts.append(content)
                elif role == "system":
                    # Only inspect dynamic runtime hints appended after the static template
                    for marker in ("可用技能", "当前页面 URL", "本次可用的专业工具"):
                        if marker in content:
                            text_parts.append(marker)
                            if marker == "当前页面 URL":
                                browser_active = True
            elif isinstance(content, list) and role == "user":
                for p in content:
                    if isinstance(p, dict) and p.get("type") == "text":
                        text_parts.append(str(p.get("text") or ""))
            for tc in m.get("tool_calls") or []:
                fn = (tc.get("function") or {}).get("name")
                if fn:
                    used_tools.add(str(fn))
                    if str(fn).startswith("browser_"):
                        browser_active = True

        haystack = "\n".join(text_parts)
        intent = request_text or (text_parts[-1] if text_parts else "")
        goals = rank(intent)
        allowed: set[str] = set(goals) | set(_CORE_TOOLS) | used_tools | (unlocked_tools or set())
        if browser_active or re.search(r"网页|浏览器|网站|https?://",haystack):
            from .tools import BROWSER_ACTIONS
            allowed.update(BROWSER_ACTIONS)
            allowed.update({"vault_list_logins", "browser_fill_credential", "request_secure_credential", "browser_capture_qr"})
        for names, pat in _SPECIALIST_GROUPS:
            if pat.search(haystack):
                allowed.update(names)

        selected: list[dict[str, Any]] = []
        for tool in all_tools:
            name = str((tool.get("function") or {}).get("name") or "")
            if not name:
                continue
            if prohibited(name,intent):
                continue
            if name in goals:
                fn = tool["function"]
                tool = {**tool,"function":{**fn,"description":fn.get("description","")+CARDS[name].description()}}
            if builtin_browser_only and name == "browser_auto_task":
                continue
            if name in allowed:
                selected.append(tool)
                continue
            if name.startswith("mcp__"):
                parts = name.split("__", 2)
                srv = parts[1] if len(parts) >= 3 else ""
                if srv not in _BUILTIN_MCP_SERVERS:
                    # User-enabled custom MCP servers (Notion, Linear, Amap, GitHub, etc.) stay always available
                    selected.append(tool)
                else:
                    pat = _MCP_SERVER_PATTERNS.get(srv)
                    if pat and pat.search(haystack):
                        selected.append(tool)
        return selected or [t for t in all_tools if not prohibited(t["function"]["name"],intent)
                            and not (builtin_browser_only and t["function"]["name"]=="browser_auto_task")]

    @staticmethod
    def _strip_images(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        for m in messages:
            c = m.get("content")
            if isinstance(c, list):
                txt_parts = [p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text"]
                cleaned.append({**m, "content": ("\n".join(txt_parts) or "（当前模型不支持直接看图，请结合网页文本和文件工具继续处理）")})
            else:
                cleaned.append(m)
        return cleaned

    async def brief_review(self, messages, *, vision=False, limit=400):
        """A single bounded call, no tools, fallback models or configuration changes."""
        cfg = self.current_config()
        model = cfg.get("vision_model" if vision else "model")
        if not model or not cfg.get("api_key"):
            return ""
        url = cfg["base_url"].rstrip("/")
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        payload = {"model":model,"messages":self.db.vault.clean(messages),"temperature":0.1,"max_tokens":limit}
        if "dashscope" in url.lower():
            payload["enable_thinking"] = False
        async with httpx.AsyncClient(timeout=14,trust_env=not is_domestic(url)) as client:
            response = await _completion(client,url,{"Authorization":"Bearer "+cfg["api_key"]},payload,None)
            response.raise_for_status()
            return self.db.vault.redact_secrets(response.json()["choices"][0]["message"]["content"])

    async def next_step(
        self,
        messages: list[dict[str, Any]],
        *,
        use_vision: bool = False,
        model_override: str = "",
        reasoning_mode: str = "fast",
        on_text: Callable[[str], None] | None = None,
        require_tool: bool = False,
        builtin_browser_only: bool = False,
        unlocked_tools: set[str] | None = None,
        request_text: str = "",
        allow_tools: bool = True,
        allow_phone: bool = False,
        extra_tools: list[dict[str, Any]] | None = None,
    ) -> PlannerDecision:
        cfg = self.current_config()
        if not cfg["api_key"]:
            raise PlannerError("missing_api_key", "请先在设置中配置云端大模型 API Key。", "needs_setup")

        url = cfg["base_url"]
        if not url.endswith("/chat/completions"):
            url = f"{url}/chat/completions"

        headers = {
            "Authorization": f"Bearer {cfg['api_key']}",
            "Content-Type": "application/json",
        }

        if model_override.strip():
            cfg["model"] = model_override.strip()
        messages = self.db.vault.clean(messages)
        candidate_models: list[tuple[str, list[dict[str, Any]]]] = []
        if use_vision:
            seen: set[str] = set()
            vision_order = [cfg["vision_model"], cfg["model"]]
            if "dashscope" in url.lower():
                vision_order.extend([
                    "qwen3.8-omni-flash",
                    "qwen3-vl-plus",
                    "qwen-vl-max-latest",
                    "qwen-vl-max",
                    "qwen3.7-plus",
                    "qwen3.8-max",
                ])
            for vm in vision_order:
                if vm and vm not in seen:
                    seen.add(vm)
                    candidate_models.append((vm, messages))
            # Final resilient safety net: never crash on 404, gracefully fall back to text+DOM!
            candidate_models.append((cfg["model"], self._strip_images(messages)))
        else:
            candidate_models.append((cfg["model"], messages))

        data: dict[str, Any] | None = None
        failure = PlannerError("provider_error", "模型暂不可用。")
        async with httpx.AsyncClient(timeout=httpx.Timeout(150.0 if reasoning_mode == "deep" else 120.0, connect=15.0), trust_env=not is_domestic(url)) as client:
            for model_name, req_msgs in candidate_models:
                raw_tools = list(CLOUD_TOOLS_SCHEMA) + list(extra_tools or [])
                if not allow_phone:
                    raw_tools = [t for t in raw_tools if t["function"]["name"] != "phone_bridge"]
                native = model_name in ("deepseek-flash", "deepseek-v4-pro") and "dashscope" not in url.lower()
                if native:
                    # Let the model see the available capabilities independent of the wording
                    # of a delegated goal. Keep the executor's safety exclusions in force.
                    all_tools = [tool for tool in raw_tools
                                 if not prohibited(tool["function"]["name"], request_text)
                                 and not (builtin_browser_only and tool["function"]["name"] == "browser_auto_task")]
                else:
                    all_tools = self._select_tools(raw_tools, req_msgs, builtin_browser_only=builtin_browser_only, unlocked_tools=unlocked_tools, request_text=request_text)
                payload: dict[str, Any] = {
                    "model": model_name,
                    "temperature": 0.2,
                    "messages": req_msgs,
                }
                # Bailian thinking-by-default models (e.g. deepseek-v4.1-flash-1017) spend 25-60s per tool turn on
                # hidden reasoning unless enable_thinking=False is passed; disabling it yields 5-10x faster tool loops!
                if "dashscope" in url.lower() and re.search(r"deepseek-v4|deepseek-v3\.2|qwen3", model_name, re.I):
                    payload["enable_thinking"] = reasoning_mode == "deep"
                if native:
                    # This runner records the tool transcript, not hidden reasoning traces.
                    payload["thinking"] = {"type": "disabled"}
                if allow_tools:
                    payload["tools"] = all_tools
                    payload["tool_choice"] = "required" if require_tool else "auto"

                resp: httpx.Response | None = None
                for attempt in range(2):
                    try:
                        if on_text:
                            on_text("")
                        resp = await _completion(client, url, headers, payload, on_text)
                        if resp.status_code == 400 and "enable_thinking" in payload and (reasoning_mode == "deep" or "enable_thinking" in resp.text.lower()):
                            payload.pop("enable_thinking", None)
                            resp = await _completion(client, url, headers, payload, on_text)
                        if resp.status_code == 400 and require_tool and "tool_choice" in resp.text.lower():
                            payload["tool_choice"] = "auto"
                            resp = await client.post(url, headers=headers, json=payload)
                        if resp.status_code in (429, 502, 503, 504) and attempt == 0:
                            await asyncio.sleep(1.5)
                            continue
                        break
                    except ValueError as exc:
                        raise PlannerError("invalid_response", "模型流式响应格式无效") from exc
                    except httpx.RequestError as net_exc:
                        failure = (PlannerError("timeout", "大模型接口响应超时，请重试。")
                                   if isinstance(net_exc, httpx.TimeoutException)
                                   else PlannerError("network_error", "无法连接模型服务，请检查网络和服务地址。"))
                        if attempt == 0:
                            await asyncio.sleep(1.5)
                            continue
                        resp = None
                if resp is None:
                    continue
                if resp.status_code < 400:
                    try:
                        data = resp.json()
                    except ValueError as exc:
                        raise PlannerError("invalid_response", "模型返回了无效数据") from exc
                    if not isinstance(data, dict):
                        raise PlannerError("invalid_response", "模型返回格式不正确")
                    if data.get("error"):
                        raise provider_error(resp.status_code, str(data["error"]))
                    if use_vision and req_msgs is messages and model_name != cfg["vision_model"]:
                        self.db.set_setting("llm_vision_model", model_name)
                    break
                failure = provider_error(resp.status_code, resp.text[:1500])
                if resp.status_code in (400, 404) and any(
                    k in resp.text.lower() for k in ("model", "not exist", "image", "vision", "multimodal", "unsupported")
                ):
                    continue
                break

        if data is None:
            raise failure

        usage = data.get("usage") or {}
        stats = dict(model_used=data.get("model") or model_name,
                     prompt_tokens=int(usage.get("prompt_tokens") or 0),
                     completion_tokens=int(usage.get("completion_tokens") or 0))
        choices = data.get("choices") or []
        if not choices:
            raise PlannerError("invalid_response", "模型未返回有效回复，请重试。")
        msg = choices[0].get("message") or {}
        content = (msg.get("content") or "").strip()
        raw_calls = msg.get("tool_calls") or []

        if raw_calls:
            parsed_calls = []
            for tc in raw_calls:
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "")
                raw_args = fn.get("arguments") or "{}"
                try:
                    args = parse_tool_arguments(raw_args)
                except (ValueError, TypeError):
                    parsed_calls.append({"id": tc.get("id") or f"call_{len(parsed_calls)}",
                                         "name": fn_name, "arguments": {}, "raw_arguments": "{}",
                                         "invalid_arguments": True})
                    continue
                if fn_name == "done" and len(raw_calls) > 1:
                    continue  # A simultaneous finish must not discard pending actions.
                if fn_name == "done":
                    return PlannerDecision(
                        kind="done",
                        content=str(args.get("message") or content or ""),
                        digest=str(args.get("digest") or ""), **stats,
                    )
                parsed_calls.append({
                    "id": tc.get("id") or f"call_{len(parsed_calls)}",
                    "name": fn_name,
                    "arguments": args,
                    "raw_arguments": json.dumps(args, ensure_ascii=False),
                })
            if parsed_calls:
                return PlannerDecision(kind="tool_calls", content=content, tool_calls=parsed_calls, **stats)

        return PlannerDecision(kind="text_only", content=content, **stats)
