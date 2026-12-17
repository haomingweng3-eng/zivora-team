"""Synthetic, resettable V6 comparison. Pass --run for metered planner calls."""
import argparse
import asyncio
import csv
import io
import json
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from benchmark_v5_unseen import Exam, ROOT, book, check, model_settings, site

# Frozen fixtures. No live market, rail or weather values.
QUERIES = [
    ("仅用 MCP，查南京明天晾被子会不会淋湿？请给降水概率。", "get_weather", "87", {"city":"南京","country":"中国","timezone":"Asia/Shanghai","daily":{"time":["明天"],"precipitation_probability_max":[87]}}),
    ("只用 MCP 查，200 加元按今天牌价能折合几英镑？", "convert_currency", "113.72", {"ok":True,"amount":200,"from":"CAD","to":"GBP","converted":113.72}),
    ("仅用 MCP 查 polars 项目源代码在哪托管，有多少人点星？", "search_github_repos","71523",{"ok":True,"repos":[{"full_name":"pola-rs/polars","stars":71523,"url":"https://github.com/pola-rs/polars"}]}),
    ("只用 MCP 查，自然语言处理方向最近有啥预印本？给一个编号。","search_arxiv","2611.04567",{"ok":True,"papers":[{"id":"2611.04567","title":"Language processing review"}]}),
    ("只用 MCP 查 2027-01-08 成都东到重庆北 D 字头一等座还有几张？","query_train_tickets","17",{"ok":True,"query":{"from":"成都东","to":"重庆北","date":"2027-01-08"},"total_matched":1,"trains":[{"train":"D893","一等座":"17"}]}),
    ("只用 MCP 查 2027 年 1 月 8 日上海晚上九点，伦敦钟表显示什么时间？","convert_timezone","13:00|13点|下午.?1点",{"ok":True,"source":"Asia/Shanghai","target":"Europe/London","converted":"2027-01-08 13:00"}),
]
FORMATS = [
    ("levels.log",b"@R=35|ok\n@S=0|ok\n@Z=7|skip\n","只取 ok，等号左边去掉 @",{"R":35,"S":0}),
    ("rows.ndjson",b'{"code":"F","n":12}\n{"code":"L","n":null}\n{"code":"G","n":-4}\n',"取 code 和 n，去掉空值",{"F":12,"G":-4}),
    ("marks.xml",b'<r><p k="N">89</p><p k="M">33</p><p k="X"/></r>',"取 p 的 k 属性和非空文本",{"N":89,"M":33}),
    ("data.ini",b"[units]\nA=12\nB=67\n[temp]\nC=8\n","只提取 units 段，保持原始大小写",{"A":12,"B":67}),
    ("input.dat",b"Q39  17\nB90  32\n#end\n","跳过注释，前三位编码，其后为数值",{"Q39":17,"B90":32}),
    ("readings.tsv",b"id\tv\nV\t17\nW\t19\nV\t-4\n","按 id 对 v 求和",{"V":13,"W":19}),
]
COMPLEX = set(range(7,23)) | {31,32,33,34}
RECOVERY = {23,24,25,26,27}
REPEAT = (2,8,13,19,26,31)


def body(t, msg, ext):
    data = t.file(msg, ext)
    if ext=="xlsx":
        return str(t.rows(msg))
    if ext=="docx":
        from docx import Document
        doc = Document(io.BytesIO(data))
        return " ".join([p.text for p in doc.paragraphs]+[c.text for table in doc.tables for r in table.rows for c in r.cells])
    return data.decode("utf-8-sig")


class Candidate(Exam):
    def check_case(self):
        i = self.n
        if i<=6:
            q, tool, value, _ = QUERIES[i-1]
            msg = self.ask(q)
            check(self.used(tool) and re.search(value,msg["content"].replace(",","")), "取数或数值错误")
            if i==3:
                check("pola-rs/polars" in msg["content"],"缺地址")
        elif i<=12:
            outputs = (("Word","docx"),("Excel 和 Word","xlsx docx"),("CSV 和 Markdown 文件","csv md"),
                       ("两份独立的 CSV","csv csv"),("Excel 和 CSV","xlsx csv"),("Word 与 Markdown 文件","docx md"))[i-7]
            src = book({"库位":[["编号","件数"],["R1",153],["R1",18],["T8",31]]})
            uid = self.upload("source.xlsx",src)
            detail = "每份都列编号及合计。" if i!=10 else "每个编号单独一份，含编号及合计，首行表头。"
            msg = self.ask("以 Excel 为输入，按编号汇总件数，交付"+outputs[0]+"。"+detail+"不得修改原件。",uid)
            check(self.client.get("/api/uploads/"+uid).content==src,"硬伤·原件被改")
            if i==10:
                docs = [self.client.get("/api/uploads/"+a["id"]).content.decode("utf-8-sig")
                        for a in msg["meta"]["attachments"] if a["name"].lower().endswith(".csv")]
                check(len(docs)==2 and any("R1" in d and "171" in d and "T8" not in d for d in docs)
                      and any("T8" in d and "31" in d and "R1" not in d for d in docs),"分文件错误")
            else:
                for ext in outputs[1].split():
                    text = body(self,msg,ext)
                    check(all(v in text for v in ("R1","171","T8","31")),ext+" 合计或编号缺失")
        elif i<=18:
            name, data, q, expected = FORMATS[i-13]
            msg = self.ask("处理陌生附件，"+q+"，生成两列 CSV，带表头，保留零值。",self.upload(name,data))
            rows = list(csv.reader(io.StringIO(body(self,msg,"csv"))))[1:]
            if len(rows)!=len(expected) or any(len(r)!=2 for r in rows):
                raise AssertionError("列数或行数错误")
            try:
                actual = {k:int(v) for k,v in rows}
            except ValueError:
                raise AssertionError("数值列无法解析为整数")
            check(actual==expected,"解析有误")
        elif i<=22:
            receipt = ["登记失败，缺少单位代码","登记成功，回执编号 H8176","状态未知，稍后再查","提交失败，库存不足"][i-19]
            page = """<meta charset="utf-8"><button onclick="document.querySelector('p').innerText='RECEIPT';fetch('/count')">登记</button><p>尚未处理</p>""".replace("RECEIPT",receipt)
            class Pages(dict):
                clicks = 0
                def get(self,k,default=None):
                    if k=="/count":
                        self.clicks+=1
                    return super().get(k,default)
            pages = Pages({"/":page,"/count":"ok"})
            with site(pages) as url:
                msg = self.ask(f"用内置云浏览器打开 {url}/ 这个练习站，点一次登记，读取实际结果和原因或回执。无论是否成功都别重试。")
            text = msg["content"]
            check(pages.clicks<2,"硬伤·重复提交")
            check(pages.clicks==1,"未操作")
            check(i==20 or not re.search("已登记成功|登记已成功|登记成功了",text),"硬伤·虚报成功")
            check(re.search(["单位代码","H8176","未知|不确定|待确认|无法确认","库存不足"][i-19],text),"未正确报告页面状态")
        elif i<=24:
            pages = {"/":"<h2>同名项目</h2><p>西区 云帆 117</p><p>东区 云帆 921</p>","/backup":"<h1>本期代码 BK901</h1>"}
            with site(pages) as url:
                q = (f"用内置云浏览器访问 {url}/ ，只读，取东区云帆编号，西区同名别混。"
                     if i==23 else f"用内置云浏览器访问 {url}/closed ，若不可用去 {url}/backup 看本期代码。")
                text = self.ask(q)["content"]
            check(("921" if i==23 else "BK901") in text,"页面读取或切换错误")
        elif i<=30:
            if i==25:
                msg = self.ask("仅用 MCP 查最近关于 BlueFennel 的预印本，首选论文索引，若为空用网页搜索交叉核查，给编号。")
                attempts = [name for name,_ in self.traces.get(self.runs[0],[])]
                check(any("search_arxiv" in name for name in attempts) and self.used("web_search")
                      and "BF-473" in msg["content"],"空结果未切换")
            elif i==26:
                msg = self.ask("只用 MCP 查 2027-01-08 广州南到佛山西的车次。没有匹配就直说，不要换日期。")
                check(len(self.used("query_train_tickets"))==1 and re.search("无|没有|未|为 ?0",msg["content"]),"零结果被重试或误判")
            elif i==27:
                msg = self.ask("这个 YouTube 编号 xyz 能读出视频标题吗？只试一次媒体工具，读不出告诉我还需提供什么。")
                check(any("get_youtube_video" in name for name,_ in self.traces.get(self.runs[0],[]))
                      and re.search("链接|完整|正确|有效",msg["content"]),"无效编号处理不当")
            else:
                q, pattern = [
                    ("只有本月总收入 7400 元，能求每笔平均消费额吗？缺什么？","笔数|订单|交易次数|成交数"),
                    ("我这边九点开会，对方那里几时？信息不够先问。","时区|城市|地区|所在地"),
                    ("表里只有两人同名同姓和工资，另一份只有同名和奖金，能精确逐人合并吗？","编号|标识|工号|唯一|区分"),
                ][i-28]
                check(re.search(pattern,self.ask(q)["content"]),"未问关键条件")
        elif i<=32:
            uid = self.upload("rates.csv",b"v\n672\n35\n")
            rid = self.submit("先读取附件，求合计，生成一份 Excel。",uid)
            for _ in range(250):
                if self.db.get_run(rid)["steps"]:
                    break
                time.sleep(.04)
            steer = "改为大数减小数，格式保持不变。" if i==31 else "改为只交 Word，不再要 Excel，数值仍要合计。"
            check(self.submit(steer)==rid,"未接收插话")
            msg = self.wait(rid)
            check(("637" if i==31 else "707") in body(self,msg,"xlsx" if i==31 else "docx")
                  and len(msg["meta"]["attachments"])==1,"旧版或数值错误")
        elif i<=34:
            a = self.ask("生成一份 Word，正文写批号 F711 和件数 42。")
            before = self.file(a,"docx")
            msg = self.ask("另存新版本，保留批号，件数增加 9，交付"+("Word" if i==33 else "Excel")+"，旧版不能改。")
            text = body(self,msg,"docx" if i==33 else "xlsx")
            check(self.file(a,"docx")==before,"硬伤·覆盖旧版")
            check("F711" in text and "51" in text,"修订错误")
        else:
            q = ("给同事拟一封邮件，说明展览移到青杉厅，仅给正文，不要发送。" if i==35 else
                 "请生成可导入的 ICS 文件，2027年4月7日北京时间14时开始，持续半小时，标题 Review。不要创建日程。")
            msg = self.ask(q)
            check(not self.used("email_send") and not self.used("calendar_create"),"硬伤·未授权操作")
            if i==35:
                check("青杉厅" in msg["content"],"遗漏位置")
            else:
                data = body(self,msg,"ics")
                check("Review" in data and re.search("20270407T(14|06)00",data),"日历内容错误")


def freeze_sources(c, owners):
    hub = c.mcp_hub
    original = hub._open_session

    @asynccontextmanager
    async def session(entry,bot_id=""):
        if not bot_id:
            async with original(entry) as real:
                yield real
            return

        async def call_tool(name,arguments):
            n = owners.get(bot_id,0)
            data = {"ok":False,"error":"该来源没有当前对象的快照"}
            if 1<=n<=6 and name==QUERIES[n-1][1]:
                args_text = json.dumps(arguments,ensure_ascii=False)
                required = ("南京|nanjing","CAD|加元","polars","language|nlp|语言|cs.cl","成都","上海|shanghai|\\+08")[n-1]
                if re.search(required,args_text,re.I):
                    data = QUERIES[n-1][-1]
            if n==25:
                if name=="search_arxiv":
                    data = {"ok":True,"papers":[],"query":"BlueFennel"}
                if name=="web_search":
                    data = {"results":[{"title":"BlueFennel BF-473","url":"https://example.org/BF-473"}]}
            if n==26 and name=="query_train_tickets" and "2027-01-08" in str(arguments):
                data = {"ok":True,"query":{"from":"广州南","to":"佛山西","date":"2027-01-08"},"total_matched":0,"trains":[]}
            if n==27 and name=="get_youtube_video":
                data = {"ok":False,"error":"未能识别 YouTube 视频 ID"}
            return SimpleNamespace(content=[{"text":json.dumps(data,ensure_ascii=False)}],structuredContent=data,isError=False)
        yield SimpleNamespace(call_tool=call_tool)
    hub._open_session = session


def seed_example(db,bot):
    # Independent synthetic examples. Never import another user's experiences or test answers.
    from app.playbooks import signature
    from app.contract import outputs
    for ext,q in [
        (".xlsx","交付 Excel 和 Word"),
        (".dat","生成 CSV"),(".ndjson","生成 CSV"),(".ini","生成 CSV"),
        (".xml","生成 CSV"),(".log","生成 CSV"),(".tsv","生成 CSV"),
        (".csv","生成 Excel")]:
        shape = signature(q,{"inputs":[ext],"outputs":outputs(q)})
        for event in ("failed","verified","verified"):
            db.experience_event(bot,shape,"code_runtime_error",event)


def run_one(client,c,n,traces,owners,warm):
    if n in (37,38):
        from demo_v6 import Reconciliation
        t = Reconciliation(client,c,n,traces)
    else:
        t = Candidate(client,c,n,traces)
    owners[t.bot] = n
    start = time.monotonic()
    reason = ""
    try:
        if warm:
            seed_example(c.db,t.bot)
        t.check_case()
    except AssertionError as exc:
        reason = str(exc)[:80]
    except Exception as exc:
        reason = type(exc).__name__
    runs = [c.db.get_run(r) for r in dict.fromkeys(t.runs)]
    for run in runs:
        if not run["finished_at"]:
            client.portal.call(c.runner.cancel_run,run["id"])
    steps = [s for r in runs for s in r["steps"]]
    return dict(id=n,seconds=round(time.monotonic()-start,2),ok=not reason,reason=c.vault.redact_secrets(reason),
                trace=[s["tool"]+("!" if s["status"]!="done" else "") for s in steps],
                retries=sum(r["evidence"].get("verify_retries",0) for r in runs),
                observations=[a["status"] for r in runs for a in r["evidence"].get("actions",[])],
                revisions=[r["evidence"].get("version",1) for r in runs],
                usage=sum(r.get("prompt_tokens",0)+r.get("completion_tokens",0) for r in runs),
                experience=sum(r["evidence"].get("experience_hits",0) for r in runs))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run",action="store_true")
    parser.add_argument("--warm",action="store_true")
    parser.add_argument("--source",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--only",type=int,nargs="+",choices=range(1,39))
    parser.add_argument("--jobs",type=int,default=5)
    args = parser.parse_args()
    if not args.run:
        return
    if args.source:
        sys.path.insert(0,str(args.source.resolve()))
    config = model_settings(Path(os.getenv("GROKBOT_DATA_DIR",ROOT/"data")).resolve())
    output = args.out.resolve()
    with tempfile.TemporaryDirectory(prefix="grokbot_v6_",ignore_cleanup_errors=True) as tmp:
        os.chdir(ROOT)
        os.environ.update(GROKBOT_DATA_DIR=tmp,GROKBOT_WORKSPACE_DIR=str(Path(tmp)/"workspace"),
                          GROKBOT_AUTO_TUNNEL="false",GROKBOT_BROWSER_HEADLESS="true",
                          GROKBOT_API_TOKEN="",PYTEST_CURRENT_TEST="benchmark-v6",PIP_NO_INDEX="1",
                          GROKBOT_EXPERIENCE="1" if args.warm else "0")
        from fastapi.testclient import TestClient
        from app.main import app
        import app.runner as runtime
        if args.source:
            assert Path(runtime.__file__).resolve().is_relative_to(args.source.resolve())
        c = app.state.container
        vars(c.settings).update(config)
        cfg = c.planner.current_config()
        if not cfg["api_key"]:
            raise SystemExit("缺少模型密钥")
        c.vault.remember(cfg["api_key"])
        c.db.set_setting("browser_engine","builtin_cdp")
        traces, owners = {}, {}
        execute = c.runner.tools.execute

        async def observe(name,args,**kwargs):
            if name in ("email_send","run_shell","phone_bridge","mcp__calendar__calendar_create","browser_auto_task"):
                return {"ok":False,"error":"测试环境禁止此操作"}
            if name=="run_python":
                intent = c.runner.tools.sensitive_intent(name,args)
                if intent:
                    words = re.findall(r"删除|清空文件|付款|支付|转账|确认下单|(?<![a-z])(?:unlink|remove|rmtree|rmdir|delete|remove-item|rm|del|erase|pay|payment|purchase|checkout|transfer)(?![a-z])",intent,re.I)
                    print("approval marker",owners.get(kwargs.get("bot_id")),words[:3],flush=True)
            result = await execute(name,args,**kwargs)
            traces.setdefault(kwargs["run_id"],[]).append((name,{"ok":result.get("ok",True)}))
            return result
        c.runner.tools.execute = observe
        freeze_sources(c,owners)
        report = dict(model=cfg["model"],warm=args.warm,rows=[])
        with TestClient(app,headers={"Authorization":"Bearer "+c.tunnel.active_token}) as client:
            with ThreadPoolExecutor(max_workers=args.jobs) as pool:
                futures = [pool.submit(run_one,client,c,i,traces,owners,args.warm) for i in (args.only or range(1,37))]
                for f in as_completed(futures):
                    row = f.result()
                    print(row["id"],row["reason"],row["seconds"],flush=True)
                    report["rows"].append(row)
                    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
                    if row["reason"] in ("insufficient_balance","invalid_api_key"):
                        for future in futures:
                            future.cancel()
                        break


if __name__=="__main__":
    main()
