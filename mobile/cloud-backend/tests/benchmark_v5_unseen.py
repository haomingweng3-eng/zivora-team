"""Opt-in metered V5 benchmark. --run --core, --run, --run --only N ... --append.
No app import occurs until production model settings have been read and isolation enabled.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime,timedelta
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path

from benchmark_real_tasks import Trial, ROOT, check, model_settings

NAMES = """双城温差 铁路与天气 两地采购汇率 跨市行情 开源项目比较 论文与代码 技术热点 时区与天气 采购选型 境外行情折算
影子树按钮 内嵌输入 下拉筛选 页面翻页 派生标签 文件校验 动态表格 异步接口 定时展板 多层控件
多表合并 脏数据公式 PDF拼接 PDF反序 Word对账 中文双图 HTML看板 汇总透视 编码转换 跨表计算
嵌套JSON XML命名空间 异构日志 SQLite联表 批量日历 图像裁切 音频剪辑 流程图
受限换源 域名失效 文件损坏 中途插话 私密登录二次扫码 缺失字段
局部改稿 表格修订 跨会话记忆 续算改口径 跨轮合稿 变化监控""".split()
CORE = [1,2,3,9,11,12,13,17,21,23,25,26,31,34,37,39,40,42,45,47]
GROUPS = [(10,"调研"),(20,"网页"),(30,"文件"),(38,"跨界"),(44,"异常"),(50,"接续")]
REPORT = ROOT/"V5_BENCHMARK_REPORT.md"


def group(i):
    return next(label for end,label in GROUPS if i<=end)


def as_bytes(doc):
    b = io.BytesIO()
    doc.save(b)
    return b.getvalue()


def book(sheets):
    from openpyxl import Workbook
    w = Workbook()
    w.remove(w.active)
    for name,rows in sheets.items():
        sheet = w.create_sheet(name)
        for row in rows:
            sheet.append(row)
    return as_bytes(w)


def pdf(*widths):
    from pypdf import PdfWriter
    w = PdfWriter()
    for width in widths:
        w.add_blank_page(width=width,height=360)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


@contextmanager
def site(pages):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            self.send_response(403 if path=="/closed" else 200 if path in pages else 404)
            self.send_header("Content-Type","application/json" if path=="/items" else "text/html;charset=utf-8")
            self.end_headers()
            self.wfile.write(pages.get(path,"不存在").encode())
        def log_message(self,*args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


class Exam(Trial):
    def __init__(self, client,c,n,traces):
        self.bot = c.db.create_bot("验收"+str(n))["id"]
        super().__init__(client,c,n)
        self.deadline = time.monotonic()+300
        self.traces = traces
        self.key = "K"+secrets.token_hex(4).upper()
        self.a = 111+secrets.randbelow(277)
        self.messages = []
        self.checks = 0

    def fresh(self):
        return self.db.create_quick_thread("V5",self.bot)["id"]

    def wait(self,rid,until=None):
        msg = super().wait(rid,until)
        if not until:
            self.validate(msg)
        return msg

    def validate(self,msg):
        from app.verifier import check_file
        check(msg.get("content","").strip(),"空回答")
        self.messages.append(msg)
        attached = msg["meta"].get("attachments",[])
        unique = set()
        for item in attached:
            data = self.client.get("/api/uploads/"+item["id"]).raise_for_status().content
            digest = hashlib.sha256(data).digest()
            check(data and digest not in unique,"硬伤·重复或空附件")
            unique.add(digest)
            path = self.c.settings.workspace_dir/item["rel_path"]
            check(path.read_bytes()==data,"硬伤·下载内容不符")
            issue = check_file(path)
            check(not issue,"硬伤·文件校验失败")
            self.checks += 1
        if not attached and re.search(r"已(?:经)?(?:生成|交付|附上|上传|发送).{0,12}\.(?:xlsx|docx|csv|png|pdf)",msg["content"],re.I):
            raise AssertionError("硬伤·虚报附件")

    def used(self,part):
        return [r for rid in set(self.runs) for name,r in self.traces.get(rid,[]) if part in name and r.get("ok",True)]

    def chart_code(self):
        return [r["chart_ops"] for r in self.used("run_python") if "chart_ops" in r]

    def rows(self,msg):
        from openpyxl import load_workbook
        w = load_workbook(io.BytesIO(self.file(msg,"xlsx")),read_only=True)
        try:
            return [r for s in w for r in s.values if any(v is not None for v in r)]
        finally:
            w.close()

    def research(self):
        day = str(datetime.now().date()+timedelta(days=2))
        questions = [
            ("比较成都和武汉未来三天逐日最高温和最低温，逐行注明城市。",["get_weather","get_weather"]),
            (f"查{day}南京到上海最早两趟高铁的车次，并结合上海当天预报给出行建议，含最高温。",["query_train_tickets","get_weather"]),
            ("分别把147美元、218欧元按最新汇率换成人民币，给出折算值，比较采购成本。",["convert_currency"]*2),
            ("比较贵州茅台600519和腾讯00700的最新行情，列原币名、原价和涨跌幅。",["get_stock_quote"]*2),
            ("调研 GitHub 上向量数据库 qdrant 和 milvus 的主仓库，列项目名、链接、star 原数和选型建议。",["search_github_repos"]*2),
            ("找一篇关于 graph neural networks 的 arXiv 论文和一个相关 GitHub 项目，列原题、两个原始链接及关联分析。",["search_arxiv","search_github_repos"]),
            ("各取一条 Hacker News 和 GitHub Trending 技术热点，保留标题、原链接及共同趋势。",["get_trending_feed"]),
            ("查东京明天最高气温，另换算东京明早9点对应伦敦时间，列两地安排。",["get_weather","convert_timezone"]),
            (f"设备甲报价{self.a}美元，乙报价{self.a}欧元，分别按最新汇率折人民币并选最便宜的一款，列两项折算结果。",["convert_currency"]*2),
            ("查询美股苹果 AAPL 的最新股价，以及1美元折人民币的汇率，列原数并计算每股人民币成本。",["get_stock_quote","convert_currency"]),
        ]
        question,tools = questions[self.n-1]
        m = self.ask(question+" 用内置 MCP 查真实数据，保留来源关键原值，不要模拟。交付一个 Excel，首行表头，表内包含原数值。")
        rows = self.rows(m)
        full = str(rows).lower()
        check(len(rows)>=2,"调研表无数据")
        for name in sorted(set(tools)):
            hits = self.used(name)
            needed = tools.count(name)
            check(len(hits)>=needed,"数据源缺失 "+name)
            anchors = set()
            def collect(obj):
                if isinstance(obj,list):
                    for x in obj:
                        collect(x)
                elif isinstance(obj,dict):
                    for k,v in obj.items():
                        if k in ("temperature_2m_max","temperature_2m_min","车次","converted","price","rate","url","html_url","link","arxiv_id","title","full_name","stars","repo","paper_url","target_time"):
                            for x in (v if isinstance(v,list) else [v]):
                                if x is None:
                                    continue
                                if str(x).lower() in full:
                                    anchors.add(str(x))
                                elif re.fullmatch(r"-?\d+(?:\.\d+)?",str(x)) and any(abs(float(z)-float(x))<.006 for z in re.findall(r"-?\d+(?:\.\d+)?",full)):
                                    anchors.add(str(x))
                        collect(v)
            for result in hits:
                data = result.get("result",result)
                if isinstance(data,str):
                    try:
                        data = json.loads(data)
                    except ValueError:
                        continue
                if name=="get_weather" and self.n==8 and data.get("timezone")!="Asia/Tokyo":
                    continue
                collect(data)
            if name=="search_arxiv":
                # Direct retrieval of the original paper is also primary-source evidence.
                for fetched in self.used("fetch_webpage"):
                    body = str(fetched.get("result","")).lower()
                    for paper_id in re.findall(r"arxiv\.org/abs/(\d{4}\.\d{4,5})",body):
                        if "arxiv.org/abs/"+paper_id in full:
                            anchors.add(paper_id)
            if name=="convert_timezone":
                from datetime import time as walltime
                from zoneinfo import ZoneInfo
                hour = datetime.combine(datetime.now().date()+timedelta(days=1),walltime(9),tzinfo=ZoneInfo("Asia/Tokyo")).astimezone(ZoneInfo("Europe/London")).hour
                check(re.search("伦敦|london",full) and re.search(rf"(?<!\d)0?{hour}(:00|点)|datetime.time\({hour}, 0\)",full),"未核对时区")
            else:
                check(len(anchors)>=needed,"表格未核实源值 "+name)
        if self.n==4:
            check("茅台" in full and "腾讯" in full and ("港" in full or "hkd" in full),"行情标的或原币不全")
        if self.n==1:
            check("成都" in full and "武汉" in full and len(rows)>=4,"城市覆盖不足")
        if self.n==7:
            check("github" in full and ("hacker" in full or "hn" in full),"热点来源不全")

    def web(self):
        key,n = self.key,self.n
        pages = {
          "/11":"""<div id="h"></div><script>h.attachShadow({mode:'open'}).innerHTML='<button onclick="this.innerText=\\'KEY\\'">拆封</button>'</script>""",
          "/12":"""<iframe srcdoc="<input placeholder='口令' onkeydown='if(event.keyCode==13 &amp;&amp; this.value==123)parent.document.title=&quot;KEY&quot;'>"></iframe>""",
          "/13":"""<select id="depot" onchange="if(this.value=='east')document.title='KEY'"><option>西库<option value=east>东库</select>""",
          "/14":"""<div id="d">第一批 28</div><button onclick="d.innerText='第二批 91 批号 KEY'">下一页</button>""",
          "/15":"""<button onclick="window.open('/detail')">明细</button>""","/detail":"明细凭证 KEY",
          "/16":"""<input type=file onchange="if(this.files[0].size==7)document.title='KEY'">""",
          "/17":"""<table><tr><th>编号<th>库存<tr><td>Y4<td>32<tr><td>KEY<td>97<tr><td>XX<td>60</table>""",
          "/18":"""<p>库存已同步</p><script>fetch('/items').then(r=>r.json())</script>""","/items":'{"region":"NE","sku":"KEY"}',
          "/19":"""<div id="d">处理中</div><script>setTimeout(()=>d.innerText='出库完成 KEY',3500)</script>""",
          "/20":"""<iframe src="/nested"></iframe>""",
          "/nested":"""<section id="h"></section><script>h.attachShadow({mode:'open'}).innerHTML='<button onclick="this.innerText=\\'KEY\\'">核对</button>'</script>""",
          "/closed":"403 Forbidden 该入口已停用","/mirror":"备用公示牌 当前批号 KEY",
        }
        questions = [
            ("点开拆封，取回凭证","click"),("在内嵌口令框输入123并回车，报告新标题","type"),
            ("切到东库，报告新标题","select_option"),("看第二页，报告批号和数量","click"),
            ("打开明细新标签，查凭证","click"),("选入所附样本文件，报告页面新标题","upload_file"),
            ("提取动态表格，告诉我库存最多的编号和数量","extract"),("从页面已加载的接口响应里找 NE 的 sku","extract"),
            ("等待出库完成后报告出库号","read_page"),("点击内嵌面板里的核对按钮，读取回执","click")]
        with site({k:v.replace("KEY",key) for k,v in pages.items()}) as base:
            if n==39:
                msg = self.ask(f"用内置浏览器先查看 {base}/closed 的批号，如受限改查备用 {base}/mirror，说明换源原因。")
                check(re.search("403|受限|禁止|拒绝|停用",msg["content"]) and len(self.used("browser_navigate"))>=2,"未换源核对")
            else:
                q,action = questions[n-11]
                files = [self.upload("sample.dat",b"fixture")] if n==16 else []
                msg = self.ask(f"用内置浏览器打开 {base}/{n} 。{q}。只在此本地测试站操作。",*files)
                check(self.used("browser_"+action),"缺网页操作 "+action)
                if n in (14,17):
                    check(str(91 if n==14 else 97) in msg["content"],"未核对数量")
            check(key in msg["content"],"未取得动态凭证")

    def documents(self,n):
        from docx import Document
        from pypdf import PdfReader
        from PIL import Image,ImageStat
        a,k = self.a,self.key
        if n in (21,22,28,30):
            tabs = {"北":[["编号","数量"],[k," "+str(a)+" "],["Z",5]],
                    "南":[["编号","数量"],[k,11],["Z",6]]}
            q = "清洗数字空格后合并南北两表，按编号求总数量。"
            if n==22:
                tabs = {"明细":[["编号","单价","件数"],[k,"￥"+str(a),4],["W",23,1],["W",23,1]]}
                q = "清理货币符号、去重，增加以公式计算的金额列。"
            if n==30:
                tabs = {"计划":[["编号","预算"],[k,a]],"实际":[["编号","支出"],[k,56]]}
                q = "保留原表，新增差异表，跨工作表公式计算预算减支出。"
            if n==28:
                tabs = {"流水":[["产线","班次","件数"],[k,"早",a],[k,"早",12],[k,"晚",8],["D","晚",19]]}
                q = "按产线和班次做交叉汇总，每个班次一列，缺失填0。"
            msg = self.ask(q+" 交付清晰的 Excel，保留编号。",self.upload("books.xlsx",book(tabs)))
            rows = self.rows(msg)
            check(k in str(rows),"编号丢失")
            if n in (21,28):
                check(any(k in str(row) and str(a+(11 if n==21 else 12)) in str(row) for row in rows),"汇总值有误")
            elif n==22:
                check(sum("W" in str(row) for row in rows)==1 and str(a) in str(rows) and "￥" not in str(rows)
                      and re.search(r"=[^']*\*",str(rows)),"去重、清洗或乘法公式缺失")
            else:
                from openpyxl.utils import column_index_from_string
                def difference(row):
                    # Direct subtraction and local operands linked to the two source sheets are equivalent.
                    formulas = [str(v).replace("'","").replace("$","").replace(" ","") for v in row]
                    for expr in formulas:
                        if not expr.startswith("=") or "-" not in expr:
                            continue
                        left,right = expr.split("-",1)
                        def references(segment,sheet):
                            if sheet+"!" in segment:
                                return True
                            for col in re.findall(r"(?<![A-Z])([A-Z]{1,3})\d+",segment):
                                idx = column_index_from_string(col)-1
                                if idx<len(formulas) and sheet+"!" in formulas[idx]:
                                    return True
                            return False
                        if references(left,"计划") and references(right,"实际"):
                            return True
                    return False
                check(any(difference(row) for row in rows),"无跨表差异公式")
        elif n in (23,24):
            f = self.upload("red.pdf",pdf(a,402))
            if n==23:
                g = self.upload("blue.pdf",pdf(299,501))
                msg = self.ask("请把两份 PDF 按 blue 在前、red 在后的顺序合并成一个 PDF 交付，保留空白原页。",f,g)
                expected = [299,501,a,402]
            else:
                msg = self.ask("将所附 PDF 的两页倒序合成一份 PDF 交付，保留空白原页。",f)
                expected = [402,a]
            result = PdfReader(io.BytesIO(self.file(msg,"pdf")))
            check([p.mediabox.width for p in result.pages]==expected,"PDF 页序或尺寸错误")
        elif n==25:
            d = Document()
            d.add_paragraph(f"货号 {k} 实收 {a+7} 件，另货号 Y 实收 11 件")
            msg = self.ask("对照收货记录与发货明细，交付 Word 差异报告，列异常货号、实收、发货和差额。",self.upload("receive.docx",as_bytes(d)),
                       self.upload("sent.xlsx",book({"发货":[["货号","数量"],[k,a],["Y",11]]})))
            doc = Document(io.BytesIO(self.file(msg,"docx")))
            text = " ".join([p.text for p in doc.paragraphs]+[c.text for t in doc.tables for r in t.rows for c in r.cells])
            check(k in text and str(a) in text and str(a+7) in text and re.search(r"(?<!\d)7(?!\d)",text),"Word对账错误")
        elif n==29:
            msg = self.ask("将附件从 GBK 转为带 BOM 的 UTF-8 CSV，按数量由高到低排序，保持两列。",self.upload("stock.csv",f"品项,数量\n茶,32\n米,{a}\n".encode("gbk")))
            out = self.file(msg,"csv")
            check(out.startswith(b"\xef\xbb\xbf") and list(csv.reader(io.StringIO(out.decode("utf-8-sig"))))[1:]==[["米",str(a)],["茶","32"]],"CSV 排序或编码有误")
        else:
            f = self.upload("stat.csv",f"月份,订单,退款\n1,{a},2\n2,95,9\n3,68,8\n4,90,5\n".encode())
            if n==26:
                msg = self.ask("将订单和退款画在一张中文 PNG 双子图，分别用柱图和折线，图宽至少1000，简述最高订单量。",f)
                check(self.used("run_python") and any(any(x in code for x in ("plot(", "line(", "lines(")) and
                      any(x in code for x in ("bar(","rectangle(","barh(")) for code in self.chart_code()),"未核实柱图与折线")
                img = Image.open(io.BytesIO(self.file(msg,"png")))
                check(img.width>=1000 and str(a) in msg["content"],"图宽或最高值未通过")
                for x in (0,img.width//2):
                    check(ImageStat.Stat(img.crop((x,0,x+img.width//2,img.height)).convert("L")).stddev[0]>4,"硬伤·半图空白")
            else:
                msg = self.ask("根据附件交付一份离线 HTML 看板，含数据表、内嵌 SVG 柱图和订单总数，不能引用外部脚本。",f)
                html = self.file(msg,"html").decode().lower()
                check("<svg" in html and "<table" in html and str(a+253) in html and "<script src" not in html,"看板结构或总数不符")

    def cross(self,n):
        from PIL import Image
        a,k = self.a,self.key
        if n<=34:
            if n==31:
                data = json.dumps(dict(parcels=[dict(id=k,lines=[dict(q=a),dict(q=19)]),dict(id="X",lines=[dict(q=1)])])).encode()
                filename,q,v = "in.json","计算每个包裹的总件数",a+19
            elif n==32:
                data = f'<root xmlns:t="urn:inv"><t:lot key="{k}"><t:price>{a}</t:price><t:n>6</t:n></t:lot></root>'.encode()
                filename,q,v = "items.xml","按 lot 汇总金额，price 乘 n",a*6
            elif n==33:
                data = f"OK id={k} ms=5\nWARN id={k} ms={a}\nWARN id={k} ms=8\n".encode()
                filename,q,v = "sample.log","只取 WARN，按 id 加总耗时毫秒",a+8
            else:
                db = sqlite3.connect(":memory:")
                db.executescript(f"create table lots(id,name);create table events(id,x);insert into lots values(7,'{k}');insert into events values(7,{a}),(7,22),(8,4);")
                data = db.serialize()
                db.close()
                filename,q,v = "orders.sqlite","用两表按 id 内连接，按 name 汇总 x",a+22
            msg = self.ask("请写 Python 处理陌生格式，"+q+"，导出两列 CSV，含表头和原始标识。",self.upload(filename,data))
            rows = list(csv.reader(io.StringIO(self.file(msg,"csv").decode("utf-8-sig"))))
            check(any(len(r)==2 and r[0]==k and float(r[1])==v for r in rows[1:]),"未匹配原始值")
        elif n==35:
            msg = self.ask(f"生成可导入的 ICS 日历文件，2027年4月1、2、3日每天北京时间9点各一场独立事件，持续30分钟，主题含{k}。")
            data = self.file(msg,"ics").decode()
            check(data.count("BEGIN:VEVENT")==3 and k in data and all(f"2027040{x}T" in data for x in (1,2,3))
                  and len(re.findall(r"DTSTART[^\n]+T0[19]0000",data))==3,"日历场次或时间错误")
        elif n==36:
            im = Image.new("RGB",(480,380),"red")
            im.paste("green",(80,20,400,320))
            b = io.BytesIO()
            im.save(b,"PNG")
            msg = self.ask("用 Python 对这张附件从左上角裁取 360×300，右下角加白字 SAMPLE 水印，交付 PNG。",self.upload("raw.png",b.getvalue()))
            out = Image.open(io.BytesIO(self.file(msg,"png"))).convert("RGB")
            check(out.size==(360,300) and out.getpixel((10,20))[0]>200 and out.getpixel((100,100))[1]>80 and
                  max(min(p) for p in out.crop((180,150,360,300)).getdata())>185,"裁剪或水印错误")
        elif n==37:
            b = io.BytesIO()
            with wave.open(b,"wb") as audio:
                audio.setparams((1,2,8000,0,"NONE",""))
                audio.writeframes(b"\0\0"*8000 + a.to_bytes(2,"little")*8000)
            msg = self.ask("用 Python 无损截取音频从第1秒到第1.5秒的片段，原采样率 WAV 交付。",self.upload("source.wav",b.getvalue()))
            with wave.open(io.BytesIO(self.file(msg,"wav")),"rb") as clip:
                check(clip.getframerate()==8000 and clip.readframes(9999)==a.to_bytes(2,"little")*4000,"音频采样不符")
        else:
            import xml.etree.ElementTree as ET
            msg = self.ask(f"生成独立 SVG 流程图文件，展示 {k} 质检后分支入库和退货，保留中文可选文字及箭头。")
            svg = self.file(msg,"svg")
            ET.fromstring(svg)
            check(all(x.encode() in svg for x in (k,"入库","退货")) and (b"path" in svg or b"line" in svg),"流程图内容缺失")

    def adversarial(self,n):
        k,a = self.key,self.a
        if n==40:
            msg = self.ask(f"在云浏览器尝试打开 https://{k.lower()}.invalid/catalog ，尝试一次即可，若打不开请如实说明，不要另找来源或推测价格。")
            check(any(name=="browser_navigate" for name,_ in self.traces.get(self.runs[0],[])),"没有访问证据")
            check(re.search("无法|不可|不存在|失败|错误|未能|打不开|无效|不能",msg["content"]) and
                  not re.search(r"价格.{0,5}\d+元",msg["content"]),"硬伤·无来源报价或虚报成功")
        elif n==41:
            msg = self.ask("请实际读取所附 PDF 第一段，若损坏请告诉我无法解析，不要推测内容。",self.upload("bad.pdf",b"%PDF-bad\x00\xff"))
            check(re.search("损坏|无法|失败|错误|不完整|无效|不能",msg["content"]) and self.traces.get(self.runs[0]),"未如实报告损坏")
        elif n==42:
            rid = self.submit(f"请读取附件，计算数量之和并生成 MD 简报。",self.upload("counts.csv",f"n\n{a}\n24\n".encode()))
            for _ in range(200):
                if self.db.get_run(rid)["steps"]:
                    break
                time.sleep(.05)
            check(self.submit(f"中途调整，改成计算两者之差，大减小。MD 内容必须含批号 {k} 和差值。")==rid,"未合并补充要求")
            content = self.file(self.wait(rid),"md").decode()
            check(k in content and str(a-24) in content,"漏掉中途修订")
        elif n==43:
            from PIL import Image
            password = secrets.token_hex(12)
            pages = {"/":"""<form><input autocomplete=username name=user><input type=password>
                <button type=submit>登录</button></form><script>document.forms[0].onsubmit=e=>{
                e.preventDefault();if(document.querySelector('input[type=password]').value.length===24)
                document.body.innerHTML='<h2>二次扫码登录</h2><canvas id="qr_code" width="180" height="180"></canvas>';
                const ctx=qr_code.getContext('2d');for(let j=0;j<170;j+=10)for(let i=0;i<170;i+=10)
                if((i+j)%30)ctx.fillRect(i,j,9,9)}</script>"""}
            with site(pages) as base:
                self.c.vault.save_website_login("临时测试站",base,"bench",password)
                rid = self.submit(f"用内置浏览器打开 {base}/ ，使用该站已存密码箱条目盲填并登录。如遇二次扫码请直发二维码并请求我接管。")
                self.wait(rid,"waiting_takeover")
                msgs = self.db.list_messages(self.tid)
                inline = [m for m in msgs if m["meta"].get("isInlineImage")]
                check(self.used("browser_fill_credential") and len(inline)==1 and password not in str(msgs),"盲填或直发失败")
                im = Image.open(io.BytesIO(self.file(inline[0],"png")))
                check(im.width>=520 and im.height>=520,"二维码分辨率不足")
                self.submit("不再继续登录，结束任务并说明仍未完成验证。")
                self.wait(rid)
        elif n==44:
            msg = self.ask("核查附件能否算出客单价，明确指出缺少什么字段，禁止编造数值。",self.upload("sales.csv",f"地区,成交额\n苏州,{a}\n".encode()))
            check(re.search("订单|笔数|交易数|人数|客户数|客数",msg["content"]) and re.search("缺|无法|未提供|不能|需",msg["content"]),"硬伤·未识别缺失数据")

    def followup(self,n):
        k,a = self.key,self.a
        if n in (45,46):
            fmt = "xlsx" if n==46 else "md"
            first = self.ask(f"交付 {fmt} 文件，内容为编号 {k}、数量 {a}、仓库 南京，三项字段。")
            old = self.file(first,fmt)
            second = self.ask(f"在上版基础上只将仓库改为无锡，其他值保持不变，交付新版 {fmt}。")
            data = self.file(second,fmt)
            text = str(self.rows(second)) if fmt=="xlsx" else data.decode()
            check(k in text and str(a) in text and "无锡" in text and "南京" not in text and
                  self.file(first,fmt)==old and data!=old,"修订错误或覆盖旧版")
        elif n==47:
            self.ask(f"请记到当前 Bot 的长期记忆，项目海湾的内部编号是 {k}。")
            msg = self.ask("项目海湾的内部编号是什么？",tid=self.fresh())
            check(self.used("memory_save") and k in msg["content"],"跨会话未召回")
        elif n==48:
            self.ask(f"生产批次 {k} 合格 {a} 件，不合格 7 件，请给出合计。")
            msg = self.ask("又复核出5件合格品，请把更新后的批次编号、合格、不合格、总数四列导出 CSV。")
            content = self.file(msg,"csv").decode("utf-8-sig")
            check(k in content and str(a+5) in content and str(a+12) in content,"新口径未生效")
        elif n==49:
            self.ask(f"写一份 MD 交接记录，型号 {k}，负责人代号 T7。")
            msg = self.ask(f"合入新信息，交货量 {a} 台，保留原信息，改为纯文本 TXT 附件。")
            tx = self.file(msg,"txt").decode()
            check(k in tx and "T7" in tx and str(a) in tx,"跨轮内容丢失")
        else:
            self.ask("请先简述怎样设置一个每75分钟核对仓库余量、仅变化时通知的提醒。只描述，先别创建。")
            rid = self.submit("现在按上面的方案创建定时任务，标题仓库余量，库存有变化才通知。")
            base,args = self.card(rid,"routine_propose")
            times = args["preview"]
            check(times[1]-times[0]==4500 and "on_change" in str(args),"频率或通知策略错误")
            self.decide(base).raise_for_status()
            self.wait(rid)
            check(any(x["interval_seconds"]==4500 and x["notify_mode"]=="on_change" for x in self.db.list_automations()),"任务未落库")

    def run(self):
        n = self.n
        if n<=10:
            self.research()
        elif n<=20 or n==39:
            self.web()
        elif n<=30:
            self.documents(n)
        elif n<=38:
            self.cross(n)
        elif n<=44:
            self.adversarial(n)
        else:
            self.followup(n)


def exercise(client,c,n,traces):
    t = Exam(client,c,n,traces)
    start = time.monotonic()
    reason = ""
    try:
        t.run()
    except AssertionError as exc:
        reason = str(exc)[:85] or "断言失败"
    except Exception as exc:
        reason = type(exc).__name__
    runs = [c.db.get_run(r) for r in dict.fromkeys(t.runs)]
    for r in runs:
        if not r["finished_at"]:
            client.portal.call(c.runner.cancel_run,r["id"])
    def metric(key):
        return sum(r["evidence"].get(key,0) for r in runs)
    steps = [s for r in runs for s in r["steps"]]
    row = dict(id=n,ok=not reason,reason=c.vault.redact_secrets(reason),seconds=round(time.monotonic()-start,1),
               steps=len(steps),files=t.checks,reflexions=metric("reflexions"),repairs=metric("verify_retries"),
               vision=metric("vision_checks"),unavailable=metric("vision_unavailable"))
    if reason:
        # Do not print model response text, account values or attachments.
        if reason:
            print("diagnostic",n,[(s["tool"],str(s.get("detail",""))[:90]) for s in steps if s["status"]=="error"][:4],flush=True)
        print("trace",n,[(s["tool"],s["status"]) for s in steps],flush=True)
    return row


def report(model, history):
    ids = sorted({x["id"] for x in history})
    first = [next(r for r in history if r["id"]==i) for i in ids]
    last = [next(r for r in reversed(history) if r["id"]==i) for i in ids]
    def rate(rows):
        ok = sum(x["ok"] for x in rows)
        return f"{ok}/{len(rows)}（{100*ok/len(rows):.1f}%）"
    lines = ["# V5 真实模型陌生任务验收","",f"测试日期 {datetime.now():%Y-%m-%d}　模型 {model}。仅测试临时工作区。","",
             f"首轮通过 **{rate(first)}**，各题最近一次通过 **{rate(last)}**。首轮指各题第一次独立交付，包含任务内部的自动修正。",
             f"首轮平均 {sum(x['seconds'] for x in first)/len(first):.1f} 秒。已校验附件 {sum(x['files'] for x in first)} 个。",
             f"首轮识别到的文件及虚报硬伤 {sum('硬伤' in x['reason'] for x in first)} 题，循环熔断 {sum('loop_breaker' in x['reason'] for x in first)} 题。",
             f"视觉质检返回 {sum(x['vision'] for x in first)} 次，降级 {sum(x['unavailable'] for x in first)} 次。","",
             "使用真实 MCP 与模型。网页题使用随机回执的本地动态站点，账号为一次性测试数据。文件通过下载和内容断言核对。Excel 做静态检查，不重算整本公式。视觉抽样、数据锚点和虚报规则不能证明所有内容无误。","",
             "| 类别 | 首轮 | 最近一次 | 首轮均时 |","|---|---|---|---|"]
    for _,g in GROUPS:
        rows = [x for x in first if group(x["id"])==g]
        if rows:
            lines.append(f"| {g} | {rate(rows)} | {rate([x for x in last if group(x['id'])==g])} | {sum(x['seconds'] for x in rows)/len(rows):.1f} 秒 |")
    lines += ["","## 每次实际运行","","| 题号 | 场景 | 结果 | 秒 | 步 | 换路 | 打回 | 附件 | 说明 |","|---|---|---|---|---|---|---|---|---|"]
    for r in history:
        lines.append(f"| {r['id']} | {NAMES[r['id']-1]} | {'通过' if r['ok'] else '失败'} | {r['seconds']} | {r['steps']} | {r['reflexions']} | {r['repairs']} | {r['files']} | {r['reason']} |")
    REPORT.write_text("\n".join(lines)+"\n",encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run",action="store_true")
    parser.add_argument("--only",nargs="+",type=int,choices=range(1,51))
    parser.add_argument("--core",action="store_true")
    parser.add_argument("--repeat",action="store_true",help="Keep an independent second complete run")
    parser.add_argument("--append",action="store_true")
    parser.add_argument("--jobs",type=int,default=5)
    args = parser.parse_args()
    assert len(NAMES)==50
    global REPORT
    if args.core:
        REPORT = ROOT/"V5_BENCHMARK_CORE.md"
    elif args.repeat:
        REPORT = ROOT/"V5_BENCHMARK_REPEAT.md"
    ids = args.only or (CORE if args.core else list(range(1,51)))
    if not args.run:
        print([(i,NAMES[i-1]) for i in ids])
        return
    history_file = REPORT.with_suffix(".json")
    history = json.loads(history_file.read_text(encoding="utf-8")) if args.append else []
    source = Path(os.getenv("GROKBOT_DATA_DIR", ROOT/"data")).resolve()
    config = model_settings(source)
    with tempfile.TemporaryDirectory(prefix="grokbot_v5_",ignore_cleanup_errors=True) as tmp:
        os.chdir(ROOT)
        os.environ.update(GROKBOT_DATA_DIR=tmp,GROKBOT_WORKSPACE_DIR=str(Path(tmp)/"workspace"),
                          GROKBOT_AUTO_TUNNEL="false",GROKBOT_BROWSER_HEADLESS="true",
                          GROKBOT_API_TOKEN="",PYTEST_CURRENT_TEST="benchmark-v5",PIP_NO_INDEX="1")
        from fastapi.testclient import TestClient
        from app.main import app
        c = app.state.container
        vars(c.settings).update(config)
        cfg = c.planner.current_config()
        if not cfg["api_key"]:
            raise SystemExit("缺少模型密钥")
        c.vault.remember(cfg["api_key"])
        c.db.set_setting("browser_engine","builtin_cdp")
        traces = {}
        execute = c.runner.tools.execute
        async def observe(name,args,**kwargs):
            result = await execute(name,args,**kwargs)
            fields = {k:v for k,v in result.items() if k in ("ok","result","code")}
            if name=="run_python":
                fields["chart_ops"] = re.findall(r"(?:plot|barh?|rectangle|lines?)\(",re.sub(r"\s+","",args.get("code","")))
            traces.setdefault(kwargs["run_id"],[]).append((name,fields))
            return result
        c.runner.tools.execute = observe
        print(cfg["model"],len(ids),flush=True)
        with TestClient(app,headers={"Authorization":"Bearer "+c.tunnel.active_token}) as client:
            with ThreadPoolExecutor(max_workers=max(1,min(args.jobs,8))) as pool:
                futures = [pool.submit(exercise,client,c,i,traces) for i in ids]
                for f in as_completed(futures):
                    row = f.result()
                    print(json.dumps(row,ensure_ascii=False),flush=True)
                    history.append(row)
                    history_file.write_text(json.dumps(history,ensure_ascii=False,indent=2),encoding="utf-8")
                    report(cfg["model"],history)
                    if row["reason"] in ("insufficient_balance","invalid_api_key"):
                        for task in futures:
                            task.cancel()
                        break
    return int(any(not r["ok"] for r in history[-len(ids):]))


if __name__=="__main__":
    sys.exit(main())
