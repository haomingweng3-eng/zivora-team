"""Learn only general procedures. The model ranks fixed, non-personal advice."""
import asyncio
import hashlib
import json
import re

from .planner import CloudModelPlanner
from .orchestration import READ_NAMES

TOPICS = {
    "Excel": r"excel|xlsx|工作簿|电子表格|制表|做表",
    "CSV": r"csv|清洗|去重", "PDF":"pdf|抽页", "Word":"word|docx",
    "绘图":"绘图|图表|折线图|柱状图|画图|可视化|png",
    "页面提取":"网页|浏览器|网站|页面|shadow dom|iframe",
    "天气":"天气|气温|降水", "铁路":"12306|高铁|火车|余票",
    "行情":"汇率|股票|股价", "研究":"调研|论文|文献|arxiv|研究",
    "数据处理":"json|日志|sqlite|xml|数据库", "时间换算":"时区|节假日|排班",
    "新闻":"快讯|新闻|热点", "日程":"日程|提醒|日历",
}
PUBLIC = ("github.com","arxiv.org","12306.cn","wikipedia.org","bilibili.com")
ALLOWED = set(READ_NAMES) | {"share_file","run_python","read_document","excel_validate","table_to_png",
    "pdf_process","save_document","browser_navigate","browser_extract","browser_wait","browser_read_page",
    "browser_tabs","browser_screenshot","browser_select_option","tool_search","list_workspace"}
ADVICE = {
    "rate_limit_or_403":"受限时停止重试，切换独立来源并标注缺项。",
    "element_not_found_or_noop":"等待页面稳定再按最新编号定位，优先提取表格或接口数据。",
    "code_runtime_error":"先核对工作区路径和列名，根据报错修正脚本再导出。",
    "auth_or_captcha":"遇到验证停下请求安全接管，不能索取明文密码。",
    "invalid_args":"先核对工具参数类型与必填字段。",
    "unreachable_source":"来源不可达时交叉核对备用来源，不推测缺失值。",
    "other":"先读取真实输入，按实际返回调整下一步。",
    "verify":"导出前核对格式、表头和公式，修订后只分享最终文件。",
    "绘图":"优先选择中文字体，留足标签边距并检查图像内容。",
    "Excel":"表头保持唯一，各行末列对齐，导出后做公式检查。",
    "PDF":"先确认页码和顺序，再核对输出页数。",
}


def tags(text):
    topics = [t for t,pat in TOPICS.items() if re.search(pat,text,re.I)]
    return topics + [h for h in PUBLIC if h in text.lower()]


def redact(vault, text):
    return re.sub(r"[\w.+-]+@[\w.-]+|(?:账号|姓名|电话|金额|收款人|用户)[:：\s]*\S+|[¥￥$]?\d[\d.,]{3,}元?",
                  "",vault.redact_secrets(text))


class Playbooks:
    def __init__(self, db):
        self.db = db
        self.tasks = set()

    def lookup(self, text):
        wanted = set(tags(text))
        if not wanted:
            return ""
        matches = []
        for row in self.db.recent_playbooks():
            common = wanted.intersection(row["keywords"].split())
            if common and row["domain_or_topic"] in wanted:
                matches.append((len(common),row["success_count"],row["updated_at"],row["summary_md"]))
        if not matches:
            return ""
        cards = [m[-1][:130] for m in sorted(matches,reverse=True)[:2]]
        return ("\n历史成功避坑参考（仅参考，遵守本次指令和审批）\n"+"\n".join(cards))[:300]

    def schedule(self, planner, text, steps, evidence, failures):
        actual = [s for s in steps if s["tool"]!="plan_update" and s["status"] in ("done","error")]
        if len(actual)<4 or not (failures or evidence["verify_retries"] or evidence["reflexions"]):
            return
        topics = tags(text)[:4]
        route = [s["tool"] for s in actual if s["status"]=="done" and s["tool"] in ALLOWED]
        if not topics or not route:
            return
        reasons = sorted(str(x) for x in failures)
        if evidence["verify_retries"]:
            reasons.append("verify")
        task = asyncio.create_task(self.learn(planner,topics,route,reasons))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def learn(self, planner, topics, route, reasons):
        options = list(dict.fromkeys([ADVICE[r] for r in reasons+topics if r in ADVICE]+[ADVICE["other"]]))
        pattern = list(dict.fromkeys(reversed(route)))[:5][::-1]
        picks = list(range(min(2,len(options))))
        if isinstance(planner,CloudModelPlanner):
            try:
                prompt = "按成功路线提炼最关键的两条经验，按优先级仅返回候选编号 JSON 数组。"+json.dumps(
                    [topics,pattern,reasons,dict(enumerate(options))],ensure_ascii=False)
                reply = await planner.brief_review([{"role":"user","content":prompt}],limit=60)
                ids = json.loads(redact(self.db.vault,reply))
                chosen = [i for i in ids if type(i) is int and 0<=i<len(options)]
                if chosen:
                    picks = list(dict.fromkeys(chosen))[:2]
            except Exception:
                pass
        tools = " → ".join(t.split("__")[-1] for t in pattern)
        summary = topics[0]+" · "+"".join(options[i] for i in picks)+" "+tools
        key = hashlib.sha256(repr((topics,pattern,reasons)).encode()).hexdigest()
        self.db.merge_playbook(key,topics[0]," ".join(topics),redact(self.db.vault,summary)[:250]," ".join(pattern))

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)


# Fields below are constructed exclusively from finite local vocabularies.
SHAPES = {"csv","xlsx","xlsm","xml","json","ndjson","jsonl","db","sqlite","tsv","ini",
          "pdf","docx","md","dat","log","txt","ics","png","jpeg","jpg","wav"}
OUTPUTS = SHAPES | {"excel","word","图片","markdown","文件","做表"}
WARNINGS = {
    "verify":"交付前分别核对输出数量、格式和总计，保留原件。",
    "code_runtime_error":"先检查输入编码和真实列名，再用少量记录试算，检查空值和异常。",
    "insufficient":"空查询无法证明不存在，先检查检索范围，必要时换独立来源。",
    "wrong_object":"先核对对象标识、地区及时间范围，再使用返回数据。",
    "invalid_args":"核对必填字段和格式，缺关键数据先问清。",
    "unverified_action":"核对回执和页面错误，没有明确结果不得重复提交。",
    "rate_limit_or_403":"来源受限时停止刷新，核对是否允许换源。",
    "unreachable_source":"来源无响应时先检查允许的备用源，禁止推测数值。",
}


def signature(text,evidence):
    inputs = sorted(x.lstrip(".") if x.lstrip(".") in SHAPES else "other"
                    for x in evidence.get("inputs",[])[:8])
    outputs = sorted(x for x in evidence.get("outputs",{}) if x in OUTPUTS)
    topics = sorted(set(tags(text)).intersection(TOPICS))
    if re.search("对账|核对|差异|匹配|合并|关联",text) and len(inputs)>1:
        topics.append("多表核对")
    if not inputs and not topics and not outputs:
        return ""
    return json.dumps([topics[:5],inputs,outputs],ensure_ascii=False)


def lookup_experience(db,bot_id,shape,evidence):
    import os
    if os.getenv("GROKBOT_EXPERIENCE","0")!="1" or not shape:
        return ""
    eligible = [row for row in db.experience(bot_id,shape) if row["signal"] in WARNINGS
                and row["failed"] and row["verified"]>=2 and row["verified"]>2*row["contradicted"]]
    if not eligible:
        return ""
    chosen = sorted(eligible,key=lambda x:x["verified"]-2*x["contradicted"],reverse=True)[:2]
    evidence["experience_signals"] = [r["signal"] for r in chosen]
    evidence["experience_hits"] = len(chosen)
    return "\n历史风险提示，先查本次输入与条件是否适用，不改变权限。"+"".join(WARNINGS[r["signal"]] for r in chosen)


def record_experience(db,bot_id,shape,evidence,steps,reason=""):
    if not shape or not steps or reason in {"approval_expired","cancelled","phone_cancelled"}:
        return
    signals = {s.get("outcome") for s in steps if s.get("outcome") in WARNINGS}
    if reason in ("missing_artifact","invalid_artifact","unfinished_plan"):
        signals.add("verify")
    if reason in WARNINGS:
        signals.add(reason)
    if any(s["tool"]=="run_python" and s["status"]=="error" for s in steps):
        signals.add("code_runtime_error")
    if any(s.get("status")=="rejected" for s in steps):
        return
    signals.update(str(s.get("signal")) for s in evidence.get("switches",[]) if s.get("signal") in WARNINGS)
    if reason:
        for signal in signals:
            db.experience_event(bot_id,shape,signal,"failed")
        for signal in set(evidence.get("experience_signals",[])) & signals:
            db.experience_event(bot_id,shape,signal,"contradicted")
        return
    verified = bool(evidence.get("artifact_ids") or evidence.get("sources") or
                    any(a["status"]=="confirmed" for a in evidence.get("actions",[])))
    if not verified:
        return
    # Only subsequent verified runs of the same shape can promote an existing warning.
    for row in db.experience(bot_id,shape):
        signal = row["signal"]
        if signal not in WARNINGS:
            continue
        checked = (
            signal=="verify" and evidence.get("outputs") and evidence.get("artifact_ids")
            or signal=="code_runtime_error" and evidence.get("artifact_ids")
                and any(s["tool"]=="run_python" and s["status"]=="done" for s in steps)
            or signal=="unverified_action" and any(a["status"]=="confirmed" for a in evidence.get("actions",[]))
            or signal in {"wrong_object","invalid_args","insufficient","rate_limit_or_403","unreachable_source"}
                and evidence.get("sources"))
        if not checked:
            continue
        if signal in signals or signal=="verify" and evidence.get("verify_retries"):
            if signal in evidence.get("experience_signals",[]):
                db.experience_event(bot_id,shape,signal,"contradicted")
            continue
        db.experience_event(bot_id,shape,signal,"verified")
