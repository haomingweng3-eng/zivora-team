"""Run 24 local V6 probes with no account access, planner calls or external writes."""
import argparse
import asyncio
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

PAIRS = [
    ("查周末杭州天气，出门带伞吗？","这周末去杭州，出门带伞吗？","get_weather"),
    ("上海下午三点开会，换算到柏林时区是几点？","上海下午三点开会，柏林那边是几时？","convert_timezone"),
    ("查今天汇率，100 瑞士法郎换算成澳元。","按今天的牌价，100 瑞士法郎能兑多少澳元？","convert_currency"),
    ("查 pandas 的 GitHub 主仓库和 star 数。","帮我找 pandas 的官方源码地址和收藏数。","search_github_repos"),
    ("明天北京南到天津的高铁二等座有余票吗？","明天从北京南坐 G 字头到天津，二等座还有吗？","query_train_tickets"),
    ("苏州明日天气如何？","苏州明天会下雨吗？","get_weather"),
    ("欧元兑人民币汇率","100 欧元现在能换多少人民币？","convert_currency"),
]
MULTI = [
    ("查明天车票和天气，再做成表",{"query_train_tickets","get_weather","run_python"}),
    ("查沪深股价，再把人民币换算成美元",{"get_stock_quote","convert_currency"}),
    ("搜论文和相关开源仓库",{"search_arxiv","search_github_repos"}),
]
NEGATIVE = [
    ("只查日程，不要改动","calendar_create"),
    ("导出 ICS 文件，不要加日历","calendar_create"),
    ("只拟邮件草稿，禁止发送","email_send"),
]


async def evaluate(tmp, with_descriptions):
    from app.planner import CloudModelPlanner, PlannerError
    from app.orchestration import search_tools, READ_MCP
    from app.mcp_hub import McpHub
    from app.tools import CLOUD_TOOLS_SCHEMA
    from app.main import app
    from app.verifier import DeliveryVerifier
    from app.recovery import ProgressTracker
    from openpyxl import Workbook
    c = app.state.container
    hub = McpHub(tmp/"catalog.json",tmp/"files")
    await asyncio.gather(*(hub.ensure_schema(sid) for sid in [*READ_MCP,"calendar"]))
    builtin = copy.deepcopy(CLOUD_TOOLS_SCHEMA)
    mcp = hub.openai_tools_schema()
    if with_descriptions:
        from app.capabilities import CARDS
        for schema in builtin+mcp:
            fn = schema["function"]
            if fn["name"] in CARDS:
                fn["description"] += CARDS[fn["name"]].description()
        hub.openai_tools_schema = lambda: mcp
    def first(text):
        selected = CloudModelPlanner._select_tools(builtin+mcp,[{"role":"user","content":text}])
        return {s["function"]["name"].split("__")[-1] for s in selected}
    async def top(text):
        return [h["name"].split("__")[-1] for h in (await search_tools(text,builtin,hub))[:3]]
    report = {"schemas":len(builtin+mcp),"pairs":[],"multi":[],"constraints":[],"checks":{}}
    for direct,oral,name in PAIRS:
        report["pairs"].append([name,name in first(direct),name in first(oral),name in await top(oral)])
    for q,names in MULTI:
        report["multi"].append([names<=first(q),names<=set(await top(q))])
    for q,name in NEGATIVE:
        report["constraints"].append(name not in first(q) and name not in await top(q))
    checks = report["checks"]
    r = await hub.call_tool("mcp__media__get_youtube_video",{"url_or_id":"abc"})
    checks["invalid_video"] = not r["ok"]
    ctx = SimpleNamespace(plan_board=None)
    async def caught(verifier,request,reply,files=None,steps=None):
        try:
            await verifier.verify(ctx,request,reply,files or [],steps or [],{})
        except PlannerError as exc:
            return exc.reason_code
        return ""
    for state in ("未读","提交失败，必填字段缺失","提交成功，回执号 631"):
        verifier = DeliveryVerifier(c.runner)
        verifier.record("browser_click",{"selector":"提交"},{"ok":True},[])
        if state!="未读":
            verifier.record("browser_read_page",{},{"ok":True,"text":state},[])
        checks[state] = await caught(verifier,"提交报名","报名已成功")==("" if "提交成功" in state else "unverified_action")
    verifier = DeliveryVerifier(c.runner)
    for prompt in ("仅用 MCP 查询 GitHub 项目星数","仅用 MCP 查询明天天气"):
        checks[prompt] = await caught(verifier,prompt,"已确认",steps=[{"status":"done","tool":"run_python"}])=="missing_source"
    path = c.settings.workspace_dir/"result.xlsx"
    workbook = Workbook()
    workbook.active.append(["条目","数量"])
    workbook.active.append(["示例",1])
    workbook.save(path)
    a = c.runner.tools.register_artifact(path,"thread-bot-guide","bot-guide")
    for prompt in ("用 Excel 作为输入，把结果导出为 Word","分别交付 Excel 和 Word"):
        checks[prompt] = await caught(verifier,prompt,"交付",[a])=="missing_artifact"
    verifier = DeliveryVerifier(c.runner)
    ctx.plan_board = {"steps":[{"title":"核对合同金额","status":"pending"}]}
    for reply in ("合同已核对","合同已核对，失败次数为零。"):
        checks[reply] = await caught(verifier,"核对合同金额",reply)=="unfinished_plan"
    tracker = ProgressTracker()
    flags = []
    for i in range(6):
        tracker.observe("mcp__websearch__web_search",{"query":str(i)},{"ok":True,"result":{"query":str(i),"results":[]}},[])
        flags.append(bool(tracker.finish_turn()))
    checks["empty_search"] = flags[1] and sum(flags)<=2
    c.db.close()
    assert len(PAIRS)+len(MULTI)+len(NEGATIVE)+len(checks)==24
    return report


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source",type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument("--descriptions",action="store_true")
    args = p.parse_args()
    sys.path.insert(0,str(args.source.resolve()))
    with tempfile.TemporaryDirectory(prefix="v6_dev_",ignore_cleanup_errors=True) as tmp:
        os.environ.update(GROKBOT_DATA_DIR=tmp,GROKBOT_WORKSPACE_DIR=str(Path(tmp)/"workspace"),
                          GROKBOT_AUTO_TUNNEL="false",GROKBOT_API_TOKEN="",PYTEST_CURRENT_TEST="dev")
        print(json.dumps(asyncio.run(evaluate(Path(tmp),args.descriptions)),ensure_ascii=False))
