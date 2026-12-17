"""Small, deterministic subset of task constraints. No raw request persisted here."""
import re
from pathlib import Path

MCP_ONLY = re.compile(r"(?:仅(?:允许|能)?|只(?:允许|能)?|必须)(?:使|采|通过)?用?\s*MCP",re.I)
FORMATS = {
    "excel":(".xlsx",".xlsm",".xls"), "word":(".docx",".doc"), "ppt":(".pptx",".ppt"),
    "图片":(".png",".jpg",".jpeg",".gif",".webp",".svg",".bmp"),
    "markdown":(".md",".markdown"), "日历文件":(".ics",), "文件":(),
}
ALIASES = {"表格":"excel","做表":"做表","工作簿":"excel","图像":"图片","截个图":"图片",
           "截图":"图片","海报":"图片","配图":"图片","幅图":"图片","张图":"图片","出图":"图片","画图":"图片",
           "文档":"文件","图表":"文件","可编辑明细":"excel","日历文件":"日历文件"}
TOKEN = re.compile(r"(?<![a-z])(?:excel|word|xlsx?|xlsm|docx?|csv|pdf|pptx?|png|jpe?g|markdown|md|ics|wav)(?![a-z])"
                   r"|表格|工作簿|做表|图片|图像|截图|截个图|海报|配图|幅图|张图|出图|画图|图表|文档|文件|日历文件",re.I)
VERB = re.compile(r"生成|交付|导出|制作|做(?:一|个|份|成|张|出|表|图|excel)|写(?:一|成|份|入)|保存|创建|发我|发给我|给我一|输出|另存|画|绘制|截个图|下载|转(?:为|成|换为)|改为|改成|create|export|generate",re.I)
NUM = {"一":1,"二":2,"两":2,"三":3,"四":4,"五":5,"六":6,"七":7,"八":8,"九":9,"十":10}


def outputs(request):
    wanted = {}
    # Delivery verbs apply to their sentence. Later background facts can mention
    # input formats without requesting another output.
    for text in re.split(r"[。！？\n]|(?<=[.!?])\s+", request.split("以下为外部事件数据")[0]):
        if re.search(r"如何|怎么|怎样|教程|how to",text,re.I) and not re.search(r"交付|导出为|并生成",text):
            continue
        if re.search(r"(?:做|交付|生成|给我).{0,16}明细",text) and re.search(r"(?:再|另|一份).{0,10}(?:说明|简报)",text) and not re.search(r"excel|word|csv|pdf|xlsx|docx|markdown|\.md",text,re.I):
            wanted.update(excel=1,word=1)
            continue
        verb = VERB.search(text)
        if not verb and not re.match(r"^(?:帮我|请)?截图",text):
            continue
        if verb and re.search(r"不要|无需|不用|不必|禁止",text[max(0,verb.start()-3):verb.start()]):
            continue
        start = verb.start() if verb else 0
        portion = text[start:].lower()
        if re.search(r"改[成为].{0,4}只交|不再要",portion):
            wanted.clear()
        matches = list(TOKEN.finditer(portion))
        if not matches and re.search(r"(?:画|出|做|生成|绘制)\w{0,6}图",portion):
            wanted["图片"] = 1
        for m in matches:
            before, after = portion[:m.start()], portion[m.end():]
            if re.search(r"(?:不再要|不要|无需|不用|不必|禁止|原始|源|原|输入|读取|附件|上传的)(?:生成|交付|输出|的)?\s*$",before):
                continue
            if re.match(r"\s*(?:作为输入|为输入|转(?:换)?[为成]|出图|导出为)",after):
                continue
            kind = ALIASES.get(m.group(),m.group())
            if kind in ("文件","做表") and any(ALIASES.get(x.group(),x.group()) not in ("文件","做表") for x in matches):
                continue
            if m.group() in ("图表","表格") and re.search("在.{0,6}(?:工作簿|excel|文档|word)中",portion):
                continue
            if kind=="excel" and m.group()=="表格" and re.search(r"word|docx|pdf|csv|markdown|png",portion):
                continue
            count = re.search(r"(\d{1,2}|[一二两三四五六七八九十])\s*[份个张幅]\s*(?:独立的?|不同的?)?\s*$",before)
            n = count[1] if count else "一"
            wanted[kind] = max(wanted.get(kind,0),int(n) if n.isdigit() else NUM[n])
    return wanted


def missing_outputs(wanted, files):
    missing = []
    for name,n in wanted.items():
        suffixes = FORMATS.get(name,() if name=="做表" else ("."+name,))
        ids = {a.get("sha256") or a["id"] for a in files if not suffixes or Path(a["name"]).suffix.lower() in suffixes}
        if len(ids)<n:
            label = {"excel":"Excel","word":"Word","文件":"文件或文档"}.get(name,name)
            missing.append(f"{label}（缺少 {n-len(ids)} 份）")
    return missing


def sources(steps,version):
    valid = set()
    for s in steps:
        if s["status"]=="done" and s.get("version",1)==version:
            if s["tool"].startswith("mcp__"):
                valid.add(s["tool"])
            if s["tool"]=="run_python":
                valid.update(s.get("mcp_sources",()))
    return valid


def missing_sources(request,required,steps,version):
    actual = sources(steps,version)
    missing = required-actual
    # An explicitly permitted fallback may replace only a source tried without success.
    if missing and re.search("首选|备用|备选|若.{0,8}(?:空|失败|不可用)|不行就",request):
        attempted = {s["tool"] for s in steps if s.get("version",1)==version and
                     s.get("outcome") in ("insufficient","business_error","timeout","protocol_error")}
        if actual & {"mcp__websearch__web_search","mcp__fetch__fetch_webpage"}:
            missing -= attempted
    return missing
