"""Run-local planning and discovery. Never persist a grant to another run."""
import asyncio
import json
import re

READ_MCP = {
    "websearch": {"web_search", "news_search"}, "fetch": {"fetch_webpage"},
    "12306": {"query_train_tickets", "get_current_date"}, "weather": {"get_weather"},
    "finance": {"convert_currency", "get_stock_quote", "get_crypto_price"},
    "knowledge": {"search_wikipedia", "search_arxiv", "search_github_repos"},
    "media": {"get_bilibili_video", "get_youtube_video"},
    "hotnews": {"get_trending_feed", "read_rss_feed"},
    "time_utils": {"convert_timezone", "get_china_holiday_info"},
    "sqlite_data": {"query_sqlite", "list_sqlite_tables"},
}
READ_NAMES = {f"mcp__{sid}__{tool}" for sid, names in READ_MCP.items() for tool in names}
PARALLEL = READ_NAMES | {
    "list_workspace", "read_document", "email_list", "vault_list_logins", "skill_list", "skill_get",
    "list_team_bots", "excel_validate", "tool_search", "mcp__calendar__calendar_list",
}


def complex_task(text, attachments):
    from .contract import outputs
    from .capabilities import active
    if active() and (sum(outputs(text).values())>1 or
            re.search(r"同名|重名|分批|先.+再|对账|差异核对|提交表单|确认下单|支付订单|批量删除|多表合并|陌生格式",text)
            or any(re.search(r"\.(?:xml|jsonl|ndjson|ini|dat|tsv|log|bin|yaml|toml)$",a.get("name",""),re.I)
                   for a in attachments if isinstance(a,dict))):
        return True
    return bool(len(attachments) > 1 or
                (len(text) >= 35 and re.search(r"并且|然后|顺便|分别|对比|同时|分析|报告|整理并|先.*再", text, re.S))
                or re.search(r"网页表单|填.{0,4}表单|多源|多站点|交叉验证|调试|排查代码|debug", text, re.I))


def save_plan(folder, args):
    steps = args.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 50:
        raise ValueError("请提供 1 到 50 个步骤")
    board = {"goal": str(args.get("goal") or "")[:300], "deliverables": [], "steps": []}
    outputs = args.get("deliverables") or []
    if not isinstance(outputs, list):
        raise ValueError("deliverables 应为数组")
    board["deliverables"] = [str(x)[:100] for x in outputs[:20]]
    seen = set()
    for s in steps:
        if not isinstance(s, dict) or s.get("status") not in ("pending", "in_progress", "blocked", "done"):
            raise ValueError("步骤状态无效")
        item = {k: str(s.get(k, "")).strip()[:180] for k in ("id", "title", "status", "note")}
        if not item["title"] or not item["id"] or item["id"] in seen:
            raise ValueError("步骤必须有标题和唯一编号")
        seen.add(item["id"])
        board["steps"].append(item)
    folder.mkdir(parents=True, exist_ok=True)
    import tempfile
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False, encoding="utf8") as f:
        json.dump(board, f, ensure_ascii=False)
    from pathlib import Path
    Path(f.name).replace(folder / "plan.json")
    return board


def recap(board):
    remaining = "、".join(s["title"] for s in board["steps"] if s["status"] != "done")
    return ("当前任务板，未完成：" + (remaining[:132] or "无") +
            "。预期交付：" + "、".join(board["deliverables"])[:90])[:250]


def capability_index(hub):
    enabled = [s["id"]+"("+s["name"][:10]+")" for s in hub.list_servers() if s["enabled"]] if hub else []
    return ("\n缺少工具先 tool_search(关键词) 解锁。支持 PDF、Excel、邮件、技能、自动化、密码箱/QR、phone_bridge。MCP：" +
            "、".join(enabled))[:400]


async def search_tools(query, builtins, hub):
    from .capabilities import rank, servers as match_servers, prohibited, CARDS
    query = str(query)[:256]
    goals = rank(query)
    relevant = match_servers(query)
    parts = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", str(query).lower()[:128])
    terms = set(parts)
    for p in parts:
        if re.search("[\u4e00-\u9fff]", p):
            terms.update(p[i:i+2] for i in range(len(p)-1))
    servers = {s["id"]:s for s in hub.list_servers() if s["enabled"]} if hub else {}
    def tags(s):
        return " ".join(str(s.get(k,"")) for k in ("id","name","category","description")).lower()
    if servers:
        await asyncio.gather(*(hub.ensure_schema(k) for k,v in servers.items()
                               if not v.get("tool_count") and (k in relevant or any(t in tags(v) for t in terms))),
                             return_exceptions=True)
    hits = []
    for schema in builtins + (hub.openai_tools_schema() if hub else []):
        fn = schema["function"]
        name, desc = fn["name"], fn.get("description", "")
        category = tags(servers.get(name.split("__")[1], {})) if name.startswith("mcp__") else ""
        score = sum((5 if t in name.lower() else 3 if t in desc.lower() else 1 if t in category else 0)
                    * min(8,len(t)) for t in terms)
        if prohibited(name,query):
            continue
        if name in goals:
            score = goals[name]+min(score,100)
            desc = CARDS[name].description()+desc
        if score and name != "tool_search":
            params = fn.get("parameters", {})
            hits.append((score, {"name":name, "description":desc[:140],
                                  "parameters":list(params.get("properties", {}))[:20],
                                  "required":params.get("required", [])}))
    return [hit for _, hit in sorted(hits, key=lambda pair:-pair[0])[:8]]
