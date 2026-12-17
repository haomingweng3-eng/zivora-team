"""Normalize only envelopes owned by the bundled adapters. Page bodies are data."""
import json
import re
import sys

from .orchestration import READ_MCP


def bundled(server, sid):
    module = {"time_utils":"time", "sqlite_data":"sqlite"}.get(sid,sid)
    return bool(server and server.builtin and server.enabled and server.command == sys.executable
                and server.args == ["-m", f"app.mcp_{module}_server"])


def _failure(kind, reason, protocol=True):
    return {"ok":False, "protocol_ok":protocol, "outcome":kind, "error":reason}


def interpret(server, sid, tool, args, response, text):
    if getattr(response,"is_error",False) or getattr(response,"isError",False):
        return _failure("protocol_error",text[:400] or "MCP 调用失败",False)
    success = {"protocol_ok":True,"ok":True,"outcome":"success"}
    if not bundled(server,sid) or sid=="fetch" or tool=="get_current_date" or (
            tool not in READ_MCP.get(sid,set()) and sid!="calendar"):
        return success if text else _failure("insufficient","来源未返回内容")
    payload = getattr(response,"structuredContent",None) or getattr(response,"structured_content",None)
    try:
        if not payload:
            payload = json.loads(text)
        if isinstance(payload,dict) and set(payload)=={"result"}:
            payload = payload["result"]
        if isinstance(payload,str):
            payload = json.loads(payload)
    except ValueError:
        return _failure("invalid_response","内置工具返回数据不完整，无法验证。")
    if not isinstance(payload,dict) or not payload:
        return _failure("insufficient","未取得可核实的数据，请换来源或说明缺失。")
    if payload.get("ok") is False:
        error = str(payload.get("error") or "来源返回业务失败")[:400]
        if re.search(r"视频 ID|有效 BV|日期格式|未找到出发站|未找到到达站|参数",error):
            return _failure("invalid_args",error+"。请核对原始输入，缺少时只问必要参数。")
        return _failure("business_error",error)
    if tool=="get_weather":
        zone = {"东京":"Asia/Tokyo","日本东京":"Asia/Tokyo","伦敦":"Europe/London","巴黎":"Europe/Paris",
                "纽约":"America/New_York","悉尼":"Australia/Sydney","首尔":"Asia/Seoul"}.get(args.get("city"))
        if zone and payload.get("timezone") and zone!=payload["timezone"]:
            return _failure("wrong_object","同名城市时区不符，丢弃该结果，补充国家或地区后重查。")
        if not (payload.get("daily") or {}).get("time"):
            return _failure("insufficient","未取得预报日期，请更换来源核对。")
    for key in ("trains","results","items","papers","repos","quotes","rows","events","tables"):
        rows = payload.get(key)
        if not isinstance(rows,list):
            continue
        success["record_count"] = len(rows)
        if not rows:
            query = payload.get("query")
            if (tool=="query_train_tickets" and payload.get("ok") is True and payload.get("total_matched")==0
                    and isinstance(query,dict) and all(query.get(k) for k in ("from","to","date"))
                    and query["date"]==args.get("date",query["date"])):
                success.update(outcome="verified_zero",note="该区间和日期没有匹配车次，保留查询范围，不换日期。")
            elif tool in ("query_sqlite","list_sqlite_tables","calendar_list"):
                success.update(outcome="verified_zero")
            else:
                success.update(_failure("insufficient","未检出有效记录，不能断言不存在。换独立来源交叉核对。"))
        break
    return success
