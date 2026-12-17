"""Classify failed calls, track independent evidence and budget recovery per run."""
from collections import deque
from enum import StrEnum
import hashlib
import contextlib
import json
import os
from .orchestration import READ_NAMES
import re


class FailureKind(StrEnum):
    RATE = "rate_limit_or_403"
    ELEMENT = "element_not_found_or_noop"
    CODE = "code_runtime_error"
    AUTH = "auth_or_captcha"
    ARGS = "invalid_args"
    SOURCE = "unreachable_source"
    OTHER = "other"


def classify_failure(tool_name, result_obj) -> FailureKind:
    detail = " ".join(str(result_obj.get(k,"")) for k in
                      ("error","error_type","code","status","detected_blocker","reason","message")).lower()
    if re.search("captcha|login|qr_code|401|登录|验证码|人机验证|扫码|unauthorized",detail):
        return FailureKind.AUTH
    if re.search("429|403|限流|频率|频繁|rate.?limit|too many|forbidden",detail):
        return FailureKind.RATE
    if re.search("未找到元素|未找到输入|元素编号|无变化|未找到.*选项|noop|not found.*element|element.*not found|selector|locator|stale_plan",detail):
        return FailureKind.ELEMENT
    if result_obj.get("outcome") in ("invalid_args","wrong_object") or re.search("参数|invalid.arg|schema|validationerror",detail):
        return FailureKind.ARGS
    if tool_name=="run_python" or result_obj.get("stderr"):
        return FailureKind.CODE
    if result_obj.get("outcome")=="insufficient" or re.search("dns|timeout|unreachable|连接|超时|网络|404|502|503|resolve|无法访问",detail):
        return FailureKind.SOURCE
    return FailureKind.OTHER


GUIDANCE = {
    FailureKind.RATE: "禁止重刷受限来源。换 MCP（knowledge/hotnews/finance/fetch）或基于已有真实数据交付，注明空缺。",
    FailureKind.ELEMENT: "停止盲点。根据最新编号截图重新定位，或用 browser_extract(json_apis/tables) 读取。先核实提交结果。",
    FailureKind.CODE: "结合实际文件和最后 25 行 traceback 修正代码，或换标准库实现。",
    FailureKind.AUTH: "先 vault_list_logins，匹配才 browser_fill_credential；否则 request_secure_credential、browser_capture_qr 或 browser_request_takeover，禁止索要明文。",
    FailureKind.ARGS: "用 tool_search 确认参数和类型，核对路径后修正调用。",
    FailureKind.SOURCE: "来源不可达。换独立可信来源或使用现有数据，无法核实时明确说明。",
    FailureKind.OTHER: "核对原始观测，换 MCP 或改用 Python、本地资料，缺失信息如实说明。",
}



VOLATILE = {"query","query_text","keywords","request_id","timestamp","elapsed_ms","fetched_at","updated_at"}
COLLECTIONS = {"papers","repos","rows","results","items","trains","records","quotes","events","tables"}


def _normalize(value):
    if isinstance(value,dict):
        return {k:_normalize(v) for k,v in value.items() if k not in VOLATILE}
    if isinstance(value,list):
        return [_normalize(x) for x in value]
    return value


def _fingerprint(value):
    canonical = json.dumps(_normalize(value),sort_keys=True,ensure_ascii=False,default=str)
    return hashlib.sha256(canonical.encode()).digest()


def _facts(tool,args,result):
    # Do not parse JSON embedded in free text pages as instructions or business status.
    if result.get("outcome")=="verified_zero":
        return {("verified_zero",tool,_fingerprint(args))}
    if result.get("outcome")=="insufficient":
        return set()
    data = result.get("text") or result.get("result") or result.get("content")
    if isinstance(data,str) and tool in READ_NAMES and "__fetch__" not in tool:
        with contextlib.suppress(ValueError):
            data = json.loads(data)
    if isinstance(data,dict):
        rows = [v for k,v in data.items() if k in COLLECTIONS and isinstance(v,list)]
        if rows:
            return {("record",_fingerprint(r)) for group in rows for r in group if r not in ("",None,{})}
        data = _normalize(data)
    if not data and tool in ("browser_read_page","browser_navigate"):
        data = result.get("title")
    if isinstance(data,str) and tool.startswith("browser_"):
        data = re.sub(r"\b\d{1,2}:\d\d:\d\d\b","",data).strip()
    if not data and tool=="browser_extract":
        data = {k:v for k,v in result.items() if k not in VOLATILE|{"ok","url","title","mode"} and v}
    return {(tool,_fingerprint(data))} if data else set()


class ProgressTracker:
    def __init__(self):
        self.enabled = os.getenv("GROKBOT_RECOVERY","1")!="0"
        self.seen = set()
        self.recent = deque(maxlen=6)
        self.kind = FailureKind.OTHER
        self.last_error = {}
        self.failures = self.idle = self.reflexions = 0
        self.progress = self.output = False
        self.failure_kinds = set()
        self.stalled = {}
        self.history = deque(maxlen=4)
        self.goal = (1,0)
        self.switch = ""
        self.attempts = {}
        self.exhausted = set()

    def blocked(self,tool):
        return self.enabled and self.goal in self.exhausted and tool in self.attempts.get(self.goal,set())

    def observe(self, tool, args, result, artifacts):
        if result.get("engine")=="builtin_cdp" and result.get("page",{}).get("ok"):
            return self.observe("browser_read_page",{},result["page"],[])
        read = tool in READ_NAMES or tool in ("browser_extract","browser_read_page","read_document")
        failed = not result.get("ok",True) or result.get("detected_blocker") or result.get("noop")
        if failed:
            kind = classify_failure(tool,result)
            self.failure_kinds.add(kind)
            self.failures = self.failures+1 if self.kind==kind else 1
            self.kind, self.last_error = kind, result
        else:
            self.failures = 0
        outputs = {("artifact",a.get("sha256") or a["id"]) for a in artifacts if not failed}
        self.output |= bool(outputs-self.seen)
        signals = set(outputs)
        if not failed:
            if read or tool.startswith("mcp__"):
                signals.update(_facts(tool,args,result))
            elif tool=="run_python" and result.get("stdout","").strip():
                signals.add(("sample",_fingerprint(result["stdout"].strip())))
            elif tool=="browser_navigate" and (result.get("text") or result.get("title")):
                signals.update(_facts(tool,args,result))
        changed = bool(signals-self.seen)
        self.seen.update(signals)
        self.progress |= changed
        goal = self.goal
        if changed:
            self.stalled.pop(goal,None)
            self.history.clear()
            self.exhausted.discard(goal)
            self.attempts.pop(goal,None)
            self.switch = ""
        elif self.enabled and (read or tool in ("browser_scroll","browser_click","browser_navigate","run_python")):
            self.history.append((goal,tool,_fingerprint(args)))
            self.stalled[goal] = self.stalled.get(goal,0)+1
            if tool.startswith("browser_") and not failed:
                self.kind = FailureKind.ELEMENT
            if not failed and read and tool in READ_NAMES:
                self.kind = FailureKind.SOURCE
            if len(self.history)==4 and self.history[0]!=self.history[1] and list(self.history)[:2]==list(self.history)[2:]:
                self.switch = "交替操作没有改变证据"
            elif self.stalled[goal]>=2 and (read or tool=="run_python"):
                self.switch = "两次尝试均未补齐当前目标的有效数据"
            if tool in READ_NAMES:
                sources = self.attempts.setdefault(goal,set())
                sources.add(tool)
                if self.stalled[goal]>=4 or (len(sources)>=2 and self.stalled[goal]>=3):
                    self.exhausted.add(goal)
        return changed

    def finish_turn(self):
        self.idle = 0 if self.progress else self.idle+1
        self.recent.append(self.output)
        self.progress = self.output = False
        if self.reflexions>=2 or (not self.switch and self.failures<2 and self.idle<3):
            return ""
        self.reflexions += 1
        self.idle = 0
        reason = self.switch or "当前路径连续失败或无实质进展"
        self.switch = ""
        hint = f"【换路会诊 {self.reflexions}/2 · {self.kind}】{reason}。{GUIDANCE[self.kind]} 不要重复外发或提交。"
        if self.enabled:
            hint += "先指出缺少的证据，只试一个能补缺的只读方法。若已试两条路线，请交付已验证部分并说明卡点，必要时只问一个问题。"
        if self.kind==FailureKind.CODE:
            hint += "\n"+"\n".join(str(self.last_error.get("stderr","")).splitlines()[-25:])
        return hint
