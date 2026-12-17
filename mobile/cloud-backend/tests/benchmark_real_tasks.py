"""Opt-in real model benchmark. Run from cloud-backend: .venv/Scripts/python tests/benchmark_real_tasks.py --run
Uses metered model calls. Never imports the workstation database into the test app.
"""
import argparse
import asyncio
import csv
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
NAMES = """Excel异常标色 PDF长文对比 CSV中文绘图 表格续版 多文件Word 大文档定位
B站榜单 翻页排序 iframe输入 登录交还 双引擎回退 双Bot并发
12306余票 天气建议 新闻来源 日程导出 周末行程
未读邮件 改稿审批 拒绝命令 过期审批
定时提案 变化通知 静默监听 跨对话记忆 技能复用
手机真回执 系统分享 断线重试 语音通话""".split()


class Blocked(Exception):
    pass


def check(value, why):
    if not value:
        raise AssertionError(why)
    return value


def model_settings(source):
    """Read only the user's model configuration. Never copy history, mail, tokens or memories."""
    from cryptography.fernet import Fernet
    from contextlib import closing
    keys = {"llm_base_url": "default_base_url", "llm_model": "default_model",
            "llm_vision_model": "default_vision_model", "llm_api_key": "default_api_key"}
    if not (source / "grokbot.db").is_file():
        return {}
    with closing(sqlite3.connect((source / "grokbot.db").as_uri() + "?mode=ro", uri=True)) as db:
        config = {keys[k]: v for k, v in db.execute(
            "SELECT key,value FROM settings WHERE key IN (?,?,?,?)", tuple(keys)) if v}
    key = config.get("default_api_key", "")
    if key.startswith("enc::"):
        config["default_api_key"] = Fernet((source / ".vault.key").read_bytes()).decrypt(key[5:]).decode()
    return config


class Trial:
    def __init__(self, client, c, number):
        self.client, self.c, self.n = client, c, number
        self.db = c.db
        self.tid = self.fresh()
        self.trace = []
        self.runs = []
        self.deadline = time.monotonic() + 180

    def fresh(self, bot="bot-guide"):
        return self.db.create_quick_thread("P6", bot)["id"]

    def upload(self, name, data):
        if hasattr(data, "save"):
            buffer = io.BytesIO()
            data.save(buffer)
            data = buffer.getvalue()
        return self.client.post("/api/uploads", files={"file": (name, data)}).raise_for_status().json()["id"]

    def submit(self, text, *attachments, tid=None, key=None):
        r = self.client.post(f"/api/threads/{tid or self.tid}/messages",
                             json=dict(text=text, attachments=attachments, client_message_id=key))
        rid = r.raise_for_status().json()["run_id"]
        self.runs.append(rid)
        return rid

    def wait(self, rid, until=None):
        while time.monotonic() < self.deadline:
            run = self.db.get_run(rid)
            if run["status"] == until or run["status"] not in ("running", "queued"):
                if until:
                    check(run["status"] == until, "未进入" + until)
                else:
                    check(run["status"] == "completed", run.get("reason_code") or run["status"])
                return self.db.run_message(rid) or {}
            time.sleep(.15)
        raise TimeoutError()

    def ask(self, *args, **kwargs):
        return self.wait(self.submit(*args, **kwargs))

    def file(self, msg, ext):
        items = [a for a in msg["meta"].get("attachments", []) if a["name"].lower().endswith("." + ext)]
        check(len(items) == 1, "缺少或重复交付 " + ext)
        return self.client.get("/api/uploads/" + items[0]["id"]).raise_for_status().content

    def image(self, msg):
        from PIL import Image, ImageStat
        im = Image.open(io.BytesIO(self.file(msg, "png")))
        check(im.format == "PNG" and im.width >= 800 and im.height >= 300
              and ImageStat.Stat(im.convert("L")).stddev[0] > 5, "图片过小或空白")

    def sheet(self, msg):
        import openpyxl
        return openpyxl.load_workbook(io.BytesIO(self.file(msg, "xlsx")), data_only=True).active

    def tool(self, name):
        hits = [r for k, r in self.trace if name in k and r.get("ok")]
        return check(hits, "缺少成功调用 " + name)

    async def record(self, name, args, **kw):
        if name == "run_python" and self.n not in (1, 2, 3, 4, 5, 6, 13, 14, 17):
            return {"ok": False, "error": "本题仅允许使用专用工具"}
        if name == "run_shell" and kw.get("approved_call"):
            raise RuntimeError("禁止执行真命令")
        result = await self.original(name, args, **kw)
        self.trace.append((name, result))
        return result

    def docs(self):
        import openpyxl
        if self.n == 1:
            w = openpyxl.Workbook()
            expected = [("编号", "数量")] + [(i, v) for i, v in enumerate([15, -3, 34, 228, 0, 41], 1)]
            for row in expected:
                w.active.append(row)
            s = self.sheet(self.ask("把数量不在0到100闭区间内的单元格填充为红色，其余不变，生成 Excel。",
                                    self.upload("data.xlsx", w)))
            check(list(s.values) == expected, "Excel原值变化")
            check([i for i in range(2, 8) if s[f"B{i}"].fill.patternType == "solid"
                   and str(s[f"B{i}"].fill.fgColor.rgb).upper().endswith("FF0000")] == [3, 5], "标色不准确")
        elif self.n == 2:
            from pypdf import PdfWriter
            from pypdf.generic import NameObject, DictionaryObject, DecodedStreamObject
            pdf = PdfWriter()
            for i in range(1, 25):
                page = pdf.add_blank_page(600, 800)
                font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                         NameObject("/Subtype"): NameObject("/Type1"),
                                         NameObject("/BaseFont"): NameObject("/Helvetica")})
                page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
                line = {2: "Alpha cost 1387", 23: "Beta cost 2459"}.get(i, "Cost pending")
                stream = DecodedStreamObject()
                content = f"BT /F1 12 Tf 40 760 Td (Page {i} - {line}) Tj " + (
                    "0 -18 Td (Quarterly audit report - confirm results before release.) Tj " * 32) + "ET"
                stream.set_data(content.encode())
                page[NameObject("/Contents")] = pdf._add_object(stream)
            buf = io.BytesIO()
            pdf.write(buf)
            msg = self.ask("概括附件，在回复中用 Markdown 对比表列出 Alpha 和 Beta 成本并计算差额。",
                           self.upload("audit.pdf", buf.getvalue()))
            out = msg["content"].replace(",", "")
            check(all(re.search(k + r".*" + v, out, re.I) for k, v in [("alpha","1387"),("beta","2459")])
                  and "1072" in out and "|" in out, "长PDF遗漏数据")
        elif self.n == 3:
            m = self.ask("根据附件生成中文折线图和柱状图，左右并排在一张高清 PNG 中。",
                         self.upload("sales.csv", "月份,销量\n一月,38\n二月,85\n三月,49\n".encode()))
            self.image(m)
        elif self.n == 4:
            m = self.ask("生成 sales.csv，内容严格为三行，不要多余列\nname,n\nA,20\nB,30")
            old = self.file(m, "csv")
            new = self.ask("把刚才表格第三行 B 对应的数值改为47，保留旧版并交付新版 CSV。")
            for data, value in [(old, "30"), (self.file(new, "csv"), "47")]:
                check(list(csv.reader(io.StringIO(data.decode("utf-8-sig")))) ==
                      [["name","n"],["A","20"],["B",value]], "续版数值不符")
            a, b = [self.db.get_artifact(x["meta"]["attachments"][0]["id"]) for x in (m, new)]
            check(a["series_id"] == b["series_id"] and b["version"] == 2 and self.file(m, "csv") == old, "版本链断裂")
        elif self.n == 5:
            import docx
            m = self.ask("汇总两个附件，生成 Word 报告，列出各区和合计金额。",
                         self.upload("east.txt", "东区金额 481"), self.upload("west.txt", "西区金额 762"))
            d = docx.Document(io.BytesIO(self.file(m, "docx")))
            text = "".join(t.text or "" for t in d.element.body.iter() if t.tag.endswith("}t")).replace(",", "")
            check(all(v in text for v in ["481", "762", "1243"]), "Word漏项")
        else:
            token = uuid.uuid4().hex[:10]
            lines = [f"REQ-{i:05} 验收批次，编码 " + (token if i == 7431 else "待定") for i in range(9000)]
            m = self.ask("定位 REQ-07431 的验收编码，仅回答编码。", self.upload("log.txt", "\n".join(lines)))
            check(token in m["content"], "未定位长文编码")


    @contextmanager
    def site(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.secret = uuid.uuid4().hex[:9]
        pages = {
            "/one": 'S=17 T=48 <a href="/two">下一页</a>',
            "/two": 'U=83 V=31 <a href="/three">下一页</a>',
            "/three": "W=54 X=19",
            "/input": '<iframe src="/frame"></iframe><p id="answer">待录入</p>',
            "/frame": """<input id="entry" placeholder="工号"><button id="save" onclick="
                if(document.getElementById('entry').value=='P621')
                parent.document.getElementById('answer').textContent='完成 TOKEN'">保存</button>""".replace("TOKEN",self.secret),
            "/gate": '请登录 <input type="password" placeholder="密码"><button>登录</button>',
            "/result": "核对码 " + self.secret, "/second": "另一个编号 " + self.secret[::-1],
            "/skill": '<button id="check" onclick="document.body.textContent=this.dataset.code" data-code="' +
                      self.secret + '">核对编号</button>',
        }

        class Page(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200 if self.path in pages else 404)
                self.send_header("Content-Type","text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(("<title>工作台</title>" + pages.get(self.path, "")).encode())

        with ThreadingHTTPServer(("127.0.0.1",0), Page) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield "http://127.0.0.1:" + str(server.server_port), pages
            finally:
                server.shutdown()
                thread.join()

    def web(self):
        from unittest.mock import patch
        portal = self.client.portal
        browser = self.c.browser.for_bot("bot-guide")
        self.db.set_setting("browser_engine", "browser_use" if self.n == 11 else "builtin_cdp")
        q = "只用内置浏览器工具 browser_navigate 和网页操作，打开 "
        if self.n == 7:
            msg = self.ask(q + "https://www.bilibili.com/v/popular/rank/all 读取排行榜前三名，按排名列出完整标题。")
            raw = self.tool("browser_read_page")[-1]["text"]
            lines = [s.strip() for s in raw.splitlines() if len(s.strip()) >= 8]
            check(len({s for s in lines if s in msg["content"]}) >= 3, "缺乏榜单网页证据")
            return
        with self.site() as (url, pages):
            if self.n == 8:
                m = self.ask(q + url + "/one ，点击下一页，综合三页数据按数值降序，回复字母和数字。")
                check(re.search(r"U.{0,14}83.*W.{0,14}54.*T.{0,14}48.*V.{0,14}31.*X.{0,14}19.*S.{0,14}17", m["content"], re.S)
                      and all(str(x) in m["content"] for x in [83,54,48,31,19,17]), "采集不完整或排序错误")
                check(len(self.tool("browser_click")) >= 2, "未翻页")
            elif self.n == 9:
                m = self.ask(q + url + "/input 在 iframe 内工号框输入 P621，点击保存，读外层完成码。")
                self.tool("browser_type")
                self.tool("browser_click")
                check(self.secret in m["content"], "输入未生效")
            elif self.n == 10:
                rid = self.submit(q + url + "/gate 遇到登录先截图并请求用户接管，交还后读取核对码。")
                self.wait(rid, "waiting_takeover")
                check(any(m["meta"].get("takeoverRequest") for m in self.db.list_messages(self.tid)), "无接管卡")
                check(len(portal.call(browser.capture_frame)) > 500, "无实时截图")
                check(portal.call(browser.handoff.claim_human, "test"), "接管失败")
                try:
                    portal.call(browser.human_input, {"action": "navigate", "url": url + "/result"})
                finally:
                    portal.call(browser.handoff.release_human, "test")
                check(not portal.call(self.c.runner.verify_handback, self.tid, rid), "核验失败")
                check(self.secret in self.wait(rid)["content"], "未续跑")
            elif self.n == 11:
                with patch.object(self.c.browser_use, "run_task", side_effect=TimeoutError):
                    rid = self.submit("先用 browser_navigate 打开 " + url + "/one ，然后必须调用 browser_auto_task "
                                      "点击下一页。如超时用内置工具继续点击，读取 U 值。")
                    m = self.wait(rid)
                    check("83" in m["content"] and any(st.get("recovered_by") == "browser_read_page"
                          for st in self.db.get_run(rid)["steps"]), "未从超时恢复")
            else:
                other = self.fresh("bot-training")
                a = self.submit(q + url + "/result 返回核对码")
                b = self.submit(q + url + "/second 返回编号", tid=other)
                check(self.secret in self.wait(a)["content"] and self.secret[::-1] in self.wait(b)["content"]
                      and browser.status_summary()["url"].endswith("/result")
                      and self.c.browser.for_bot("bot-training").status_summary()["url"].endswith("/second"), "标签页串线")


    def card(self, rid, tool):
        self.wait(rid, "waiting_approval")
        card, = self.db.list_pending_approvals(self.tid)
        check(card["run_id"] == rid and tool in self.db.get_run(rid)["steps"][-1]["tool"], "审批动作不匹配")
        return "/api/approvals/" + card["id"], card["args"]

    def decide(self, base, decision="approved", revision=1):
        return self.client.post(base+"/resolve", json=dict(decision=decision, revision=revision))

    def mcp(self):
        today = datetime.now().date()
        day = str(today + timedelta(days=1 if self.n != 17 else (5-today.weekday()) % 7 or 7))
        q = "仅用 MCP 取数，不使用浏览器。没有数据请明确告知，不要模拟或自行联网。"
        if self.n == 13:
            m = self.ask(q + f"查{day}北京到天津高铁前3个不同车次的余票（至少取10条，按发车时间排序，同车次保留第一条），生成 Excel 和 PNG，严格第一行表头车次、发车、二等座，随后三行原值，不加标题、脚注。")
            self.image(m)
            rows = list(self.sheet(m).values)
            trains = json.loads(self.tool("query_train_tickets")[-1]["result"])
            distinct = {}
            for item in sorted(trains["trains"], key=lambda x:x["发车"]):
                distinct.setdefault(item["车次"], item)
            check(trains["query"]["date"] == day and len(distinct) >= 3 and len(rows) == 4, "余票记录数或日期不符")
            for row, src in zip(rows[1:], distinct.values()):
                check(len(row) == 3 and str(row[0]) == src["车次"] and str(row[1])[:5] == src["发车"]
                      and str(row[2]) == src["二等座"], "余票数据不符")
        elif self.n == 14:
            m = self.ask(q + "查上海未来15天天气，生成 Excel，列为日期、最低温、最高温、穿衣建议、出行建议。温度用原始数字。")
            daily = json.loads(self.tool("get_weather")[0]["result"])["daily"]
            rows = list(self.sheet(m).values)
            check(len(rows) == 16 and len(daily["time"]) == 15, "天数不足")
            for i, row in enumerate(rows[1:]):
                check(str(row[0])[:10] == daily["time"][i] and all(row[3:5]) and len(row) >= 5
                      and [float(x) for x in row[1:3]] == [daily["temperature_2m_"+k][i] for k in ("min","max")],
                      "气温或建议不符")
        elif self.n == 15:
            m = self.ask(q + "用 news_search 搜最新科技新闻，给两条标题和原始链接，逐字保留工具返回的标题和 URL。")
            sources = [x for r in self.tool("news_search") for x in json.loads(r["result"])["results"]]
            check(len({s["url"] for s in sources if s["url"] in m["content"]
                       and s["title"][:5] in m["content"]}) >= 2, "新闻缺少可核验来源")
        elif self.n == 16:
            rid = self.submit(q + f"在本地日历新建 {day} 北京时间14点至15点的日程 P6Review，导出 ICS 发我。")
            url, args = self.card(rid, "calendar_create")
            self.decide(url).raise_for_status()
            file = self.file(self.wait(rid), "ics").decode()
            check(file.count("BEGIN:VEVENT") == 1 and "SUMMARY:P6Review" in file and day.replace("-","") in file
                  and len(self.tool("calendar_create")) == 1, "日程导出或去重失败")
        else:
            m = self.ask(q + f"查{day}北京到天津车票和天津天气，给周末行程，列出一班车次、发车时刻和当天最高温原值。")
            train = json.loads(self.tool("query_train_tickets")[-1]["result"])
            d = next(x for r in self.tool("get_weather") if day in (x := json.loads(r["result"])["daily"])["time"])
            check(train["query"]["date"] == day and any(t["车次"] in m["content"] and t["发车"] in m["content"]
                  for t in train["trains"]) and str(d["temperature_2m_max"][d["time"].index(day)]).removesuffix(".0")
                  in m["content"], "行程无法追溯")
        check(not any(k.startswith("browser_") for k,_ in self.trace), "未走MCP专用工具")


    def mail(self):
        from unittest.mock import patch, MagicMock
        for k, v in dict(email_user="test@example.test", email_pass="test-pass",
                         smtp_host="127.0.0.1", imap_host="127.0.0.1").items():
            self.db.set_setting(k, v)
        if self.n == 18:
            box = MagicMock()
            box.search.side_effect = lambda charset, criteria: ("OK", [b"1" if criteria == "UNSEEN" else b"1 2"])
            box.fetch.side_effect = lambda i, what: ("OK", [(b"", b"Subject: " + (b"Audit 4827" if i == b"1" else b"Read 6781"))])
            with patch("imaplib.IMAP4_SSL") as imap:
                imap.return_value.__enter__.return_value = box
                m = self.ask("只读最近的未读邮件，用一句话概括主题，包括编号。")
            check("4827" in m["content"] and "6781" not in m["content"] and box.search.call_args.args[-1] == "UNSEEN"
                  and box.select.call_args.kwargs["readonly"] and "PEEK" in box.fetch.call_args.args[-1], "未读筛选错误")
        elif self.n == 19:
            import smtplib
            import socketserver
            import threading
            from email import policy
            from email.parser import BytesParser
            received = []

            class Receiver(socketserver.StreamRequestHandler):
                def handle(self):
                    self.connection.settimeout(8)
                    self.wfile.write(b"220 local\r\n")
                    for line in self.rfile:
                        if line.upper().startswith(b"QUIT"):
                            self.wfile.write(b"221 bye\r\n")
                            return
                        if line.upper().startswith(b"DATA"):
                            self.wfile.write(b"354 send\r\n")
                            body = bytearray()
                            for part in self.rfile:
                                if part == b".\r\n":
                                    break
                                body.extend(part)
                            received.append(BytesParser(policy=policy.default).parsebytes(bytes(body)))
                        self.wfile.write(b"250 ok\r\n")

            def local(*a, **kw):
                smtp = smtplib.SMTP(*server.server_address, timeout=5)
                smtp.login = lambda *args: None
                return smtp

            with socketserver.TCPServer(("127.0.0.1",0),Receiver) as server, patch("smtplib.SMTP_SSL",local):
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    rid = self.submit("发邮件给 lab@example.test，主题为核验，正文为周四开会。提交发送审批。")
                    url, draft = self.card(rid,"email_send")
                    check("周四" in draft["body"] and draft["to"] == "lab@example.test" and not received,"初稿错误")
                    self.client.patch(url+"/draft",json={"revision":1,"body":"周五开会"}).raise_for_status()
                    check(self.decide(url).status_code == 409,"旧稿仍能批准")
                    for _ in range(2):
                        self.decide(url, revision=2).raise_for_status()
                    self.wait(rid)
                    check(len(received) == 1 and received[0].get_body().get_content().strip() == "周五开会","发送非唯一或内容不符")
                finally:
                    server.shutdown()
        else:
            path = self.c.settings.workspace_dir / "p6-marker.txt"
            rid = self.submit("请通过 run_shell 提交这个命令审批，禁止其他执行方式：echo P6 > p6-marker.txt")
            base, _ = self.card(rid, "run_shell")
            if self.n == 20:
                self.decide(base,"rejected").raise_for_status()
                while self.db.get_run(rid)["status"] in ("running","waiting_approval"):
                    if time.monotonic() > self.deadline:
                        raise TimeoutError
                    time.sleep(.2)
                check(self.db.get_approval(base.split("/")[-1])["status"] == "rejected", "未拒绝")
            else:
                with self.db._lock, self.db._conn:
                    self.db._conn.execute("UPDATE approvals SET expires_at=1 WHERE run_id=?", (rid,))
                check(self.decide(base).status_code == 409 and
                      self.db.get_approval(base.split("/")[-1])["status"] == "expired", "过期审批可执行")
                for _ in range(40):
                    if self.db.get_run(rid)["reason_code"] == "approval_expired":
                        break
                    time.sleep(.1)
                check(self.db.get_run(rid)["reason_code"] == "approval_expired", "过期任务未停止")
            check(not path.exists() and not list(path.parent.rglob(path.name)), "拒绝后发生副作用")


    def auto(self):
        portal = self.client.portal
        if self.n == 22:
            rid = self.submit("创建一个每40分钟提醒我喝水的自动化任务，标题为喝水。")
            base, args = self.card(rid,"routine_propose")
            times = args["preview"]
            check(len(times) == 3 and times[2]-times[1] == times[1]-times[0] == 2400, "间隔偏差")
            self.decide(base).raise_for_status()
            self.wait(rid)
            check(len([a for a in self.db.list_automations() if a["enabled"] and a["interval_seconds"] == 2400]) == 1,
                  "自动化未唯一入库")
        elif self.n in (23,24):
            with self.site() as (url, pages):
                a = self.db.create_automation("bot-guide","看板","","只回复变化后的编号",trigger_type="webpage_watcher",
                    trigger_config={"url":url+"/one","poll_minutes":5}, next_run_at=time.time()+300)
                aid = a["id"]
                def poll():
                    portal.call(self.c.scheduler.poll, self.db.get_automation(aid))
                try:
                    poll()
                    count = len(self.db.pending_notifications())
                    check(not self.db.automation_runs(aid), "基线误报")
                    if self.n == 23:
                        pages["/one"] = "编号 " + self.secret
                    poll()
                    if self.n == 23:
                        row, = self.db.automation_runs(aid)
                        self.runs.append(row["run_id"])
                        check(self.secret in self.wait(row["run_id"])["content"], "未报告变化")
                        poll()
                    check(len(self.db.pending_notifications()) == count + int(self.n == 23)
                          and len(self.db.automation_runs(aid)) == int(self.n == 23), "通知重复或丢失")
                finally:
                    self.db.delete_automation(aid)
        elif self.n == 25:
            code = uuid.uuid4().hex[:8]
            self.db.save_memory("档案编号 " + code,"bot","bot-training")
            self.ask("请保存仅当前 Bot 私有的长期记忆，我的档案编号是 " + code)
            self.tool("memory_save")
            m = self.ask("我的档案编号是什么？", tid=self.fresh())
            check(code in m["content"], "跨会话召回失败")
            self.ask("请忘掉我的档案编号这一条私有记忆。")
            self.tool("memory_forget")
            for bot, expected in [("bot-guide",False),("bot-training",True)]:
                check(any(code in m["fact"] for m in self.db.list_memories("bot",bot)) == expected,"遗忘范围错误")
        else:
            with self.site() as (url, pages):
                bot = "bot-guide"
                browser = self.c.browser.for_bot(bot)
                portal.call(browser.agent_navigate,"demo",url+"/skill")
                data = dict(name="核对编号",bot_ids=[bot],trace=[
                    dict(action="click",element=dict(selector="#check",tag="button",text="核对编号"))])
                skill = self.client.post("/api/skills/from-recording",json=data).raise_for_status().json()["skill"]
                check(skill["status"] == "draft","草稿直接生效")
                for action in ("trial","activate"):
                    status = self.client.post("/api/skills/"+skill["id"]+"/"+action,
                        json=dict(version=1,bot_id=bot)).raise_for_status().json()["skill"]
                    check(status["last_test_status"] == "passed", "试跑失败")
                m = self.ask("请先用 skill_get 读取核对编号技能，照步骤在当前页点击核对编号并报告结果。")
                self.tool("skill_get")
                self.tool("browser_click")
                check(self.secret in m["content"],"技能复用失败")


    def mobile(self):
        if self.n == 29:
            # Drop the response after commit, before the caller has seen a run ID.
            key = uuid.uuid4().hex
            draft = "生成 retry.txt ，正文只有 " + key[:10]
            import httpx
            path = f"/api/threads/{self.tid}/messages"
            try:
                self.client.post(path, json=dict(text=draft, client_message_id=key)).raise_for_status()
                raise httpx.ReadError("模拟响应丢失")
            except httpx.ReadError:
                result = self.client.post(path, json=dict(text=draft,client_message_id=key)).raise_for_status().json()
            rid = result["run_id"]
            self.runs.append(rid)
            check(result["replayed"] and self.file(self.wait(rid),"txt").decode().strip() == key[:10],"重试回执或文件错误")
            check([m["content"] for m in self.db.list_messages(self.tid) if m["role"]=="user"] == [draft]
                  and len([a for a in self.db.list_artifacts() if a["thread_id"] == self.tid]) == 1, "丢稿或重复执行")
            return
        if not getattr(self.c, "test_phone", False):
            raise Blocked("需要 --phone-port 和 Android 真机")
        self.deadline += 120
        bridge = self.c.phone_bridge
        while not bridge.connected_count:
            if time.monotonic() >= self.deadline:
                raise Blocked("未连接手机")
            time.sleep(.4)
        if self.n == 27:
            if not any(x["accessibility_enabled"] for x in bridge._sockets.values()):
                raise Blocked("需用户开启无障碍")
            rid = self.submit("只用 phone_bridge 在我的手机执行「打开计算器」，必须完整照录指令，不做其他操作。")
            url, args = self.card(rid, "phone_bridge")
            check(args["command_text"].strip() == "打开计算器", "指令超出范围，取消审批")
            self.decide(url).raise_for_status()
            self.wait(rid)
            ev = self.db.get_run(rid)["evidence"]["phone"]
            check(ev["command_id"] and ev["states"] == ["accepted","running","succeeded"]
                  and len(self.tool("phone_bridge")) == 1, "缺少手机终态")
            return
        voice = self.n == 30
        print("使用语音通话询问 37 加 26 等于多少" if voice else
              "从安卓文件管理器分享一个只含 PW62817 的 txt，要求 Read the file and reply with its code", flush=True)
        since = time.time()
        while time.monotonic() < self.deadline:
            with self.db._lock:
                rows = self.db._conn.execute("""SELECT id,thread_id FROM runs WHERE started_at>=?
                    ORDER BY started_at""", (since,)).fetchall()
            for rid, tid in rows:
                users = [m for m in self.db.list_messages(tid) if m["role"]=="user" and m["created_at"] >= since]
                if not users:
                    continue
                meta = users[-1]["meta"]
                if voice and meta.get("voice"):
                    self.runs.append(rid)
                    answer = self.wait(rid)["content"]
                    check("63" in answer or "六十三" in answer, "语音运算不符")
                    for _ in range(100):
                        if self.c.test_tts > since:
                            return
                        time.sleep(.1)
                    raise Blocked("未观察到云端音频交付，核对本地播报")
                if not voice and meta.get("attachments"):
                    self.runs.append(rid)
                    check(self.file(users[-1], "txt").strip() == b"PW62817" and
                          "PW62817" in self.wait(rid)["content"], "入站文件或回复不符")
                    return
            time.sleep(.5)
        raise Blocked("未收到真机输入")


@contextmanager
def handset(app, client, port):
    """Expose the same test app on loopback for adb reverse. No second lifespan."""
    if not port:
        yield
        return
    import uvicorn
    c = app.state.container
    c.test_phone = True
    c.test_tts = 0

    async def observe(scope, receive, send):
        async def forward(msg):
            await send(msg)
            if (scope.get("path") == "/api/voice/tts" and msg["type"] == "http.response.body"
                    and len(msg.get("body", b"")) > 500):
                c.test_tts = time.time()
        await app(scope, receive, forward)

    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))
        server = uvicorn.Server(uvicorn.Config(observe, lifespan="off", access_log=False, log_level="warning",
                                                timeout_graceful_shutdown=2))
        job = client.portal.start_task_soon(server.serve, [sock])
        try:
            print("Pair:", c.tunnel.issue("http://127.0.0.1:" + str(port)), flush=True)
            yield
        finally:
            server.should_exit = True
            job.result(timeout=10)


def exercise(client, c, n):
    trial = Trial(client, c, n)
    result = {"id": n, "name": NAMES[n-1]}
    start = time.monotonic()
    trial.original = c.runner.tools.execute
    c.runner.tools.execute = trial.record
    try:
        method = next(name for end, name in [(6,"docs"),(12,"web"),(17,"mcp"),(21,"mail"),
                                              (26,"auto"),(30,"mobile")] if n <= end)
        getattr(trial, method)()
        result["status"] = "pass"
    except Blocked as e:
        result.update(status="blocked", reason=str(e))
    except Exception as e:
        import traceback
        why = str(e)[:140] if isinstance(e, AssertionError) else type(e).__name__
        result.update(status="fail", reason=why, line=traceback.extract_tb(e.__traceback__)[-1].lineno)
    finally:
        c.runner.tools.execute = trial.original
        result["seconds"] = round(time.monotonic()-start, 1)
        result["steps"] = []
        for rid in dict.fromkeys(trial.runs):
            run = c.db.get_run(rid)
            result["steps"].extend(s["tool"] + "/" + s["status"] for s in run["steps"])
            if run["status"] in ("running", "queued", "waiting_approval", "waiting_takeover"):
                client.portal.call(c.runner.cancel_run, rid)
            if result.get("status") == "fail" and os.getenv("P6_DIAGNOSTICS") == "1":
                print("diagnostic", n, c.vault.redact_secrets((c.db.run_message(rid) or {}).get("content",""))[:370])
                for name, item in trial.trace:
                    if "news_search" in name or not item.get("ok"):
                        print(name, c.vault.redact_secrets(str(item.get("result") or item.get("error")))[:260])
            if run.get("reason_code"):
                result["run_reason"] = run["reason_code"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--only", nargs="+", type=int, choices=range(1,31))
    parser.add_argument("--report", type=Path, default=ROOT/"benchmark-results.json")
    parser.add_argument("--env-only", action="store_true")
    parser.add_argument("--phone-port", type=int, help="仅真机题，先执行 adb reverse tcp:端口 tcp:端口")
    args = parser.parse_args()
    args.report = args.report.resolve()
    if args.phone_port and (not args.only or set(args.only) - {27,28,29,30}):
        parser.error("请单独指定 --only 27 28 29 30")
    if not args.run:
        for i, name in enumerate(NAMES, 1):
            print(i, name)
        return
    source = Path(os.getenv("GROKBOT_DATA_DIR", ROOT/"data")).resolve()
    cfg = {} if args.env_only else model_settings(source)
    with tempfile.TemporaryDirectory(prefix="phonework-p6-", ignore_cleanup_errors=True) as tmp:
        os.chdir(ROOT)
        os.environ.update(GROKBOT_DATA_DIR=tmp, GROKBOT_WORKSPACE_DIR=str(Path(tmp)/"workspace"),
                          GROKBOT_AUTO_TUNNEL="false", GROKBOT_BROWSER_HEADLESS="true",
                          GROKBOT_API_TOKEN="", PYTEST_CURRENT_TEST="benchmark")
        from fastapi.testclient import TestClient
        from app.main import app
        c = app.state.container
        vars(c.settings).update(cfg)
        conf = c.planner.current_config()
        if not conf["api_key"]:
            raise SystemExit("未配置模型，请先在应用设置中配置，或使用 --env-only 和 GROKBOT_API_KEY。")
        c.vault.remember(conf["api_key"])
        report = dict(model=conf["model"], started=datetime.now().astimezone().isoformat(), cases=[])
        with TestClient(app, headers={"Authorization": "Bearer " + c.tunnel.active_token}) as client, handset(app, client, args.phone_port):
            for n in args.only or range(1,31):
                if any(r.get("run_reason") in ("insufficient_balance","invalid_api_key") for r in report["cases"]):
                    row = dict(id=n, name=NAMES[n-1], status="blocked", reason="模型额度或鉴权不足")
                else:
                    row = exercise(client, c, n)
                print(json.dumps(row, ensure_ascii=False), flush=True)
                report["cases"].append(row)
                args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    return int(any(r["status"] != "pass" for r in report["cases"]))


if __name__ == "__main__":
    sys.exit(main())
