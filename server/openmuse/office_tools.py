"""Office & visual deliverable tools: PowerPoint (.pptx), Excel (.xlsx), Word (.docx), and interactive charts (.html)."""
from __future__ import annotations

import html as html_mod
import io
import json
import re
from typing import Annotated, Any

from pydantic import BaseModel, Field
from work_agent_sdk import CustomMessage, ToolError, tool

from openmuse import cards
from openmuse.files import save_upload
from openmuse.state import app_state


def _safe_filename(title: str, ext: str, fallback: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|\s]+', "_", (title or "").strip()).strip("_.")[:60]
    base = clean or fallback
    return base if base.lower().endswith(ext) else base + ext


async def _resolve_user_id(ctx) -> int:
    chat = app_state().db.chat(ctx.root_id)
    if chat is None:
        raise ToolError("无法确定当前对话所属用户。", code="missing_chat")
    return chat.user_id


async def _deliver_bytes(ctx, filename: str, data: bytes, mime: str, caption: str) -> str:
    user_id = await _resolve_user_id(ctx)
    saved = await ctx.step(
        f"deliver_{filename[-4:].lstrip('.')}",
        lambda: save_upload(user_id, filename, data, chat_id=ctx.root_id, mime=mime, from_agent=True),
    )
    preview = cards.file_preview(
        artifact_id=saved["id"],
        name=filename,
        mime=saved["mime"],
        size=saved["size"],
        url=f"/api/uploads/{saved['id']}",
        caption=caption,
    )
    summary = f"已生成 {filename}（{caption}），artifact_id={saved['id']}，下载地址 /api/uploads/{saved['id']}"
    sender = await ctx.session.root() if ctx.parent_id is not None else ctx
    key = f"{ctx.session_id}:{ctx.turn_id}:{saved['id']}"
    await sender.add_message(
        CustomMessage("openmuse.file", data={**saved, "caption": caption, "card": preview, "delivery_key": key}, for_model=summary)
    )
    return summary


class SlideSpec(BaseModel):
    title: str = Field(description="Slide title")
    bullets: list[str] = Field(default_factory=list, description="Concise bullet points (3-6 items)")
    notes: str = Field(default="", description="Optional speaker notes")
    table_headers: list[str] = Field(default_factory=list, description="Optional table column headers")
    table_rows: list[list[str]] = Field(default_factory=list, description="Optional table data rows")


@tool(
    description=(
        "Generate a clean widescreen 16:9 PowerPoint presentation (.pptx) with a cover slide, "
        "content slides (bullets and/or tables), and optional speaker notes, then deliver it as a "
        "downloadable file card in chat. Use whenever the user asks for a PPT, slide deck, or presentation."
    )
)
async def create_pptx(
    ctx,
    title: Annotated[str, Field(description="Presentation title", min_length=1, max_length=120)],
    slides: Annotated[list[SlideSpec], Field(description="Content slides after the cover", min_length=1, max_length=25)],
    subtitle: Annotated[str, Field(description="Cover slide subtitle")] = "",
    theme: Annotated[str, Field(description="Theme style: 'dark' or 'light'")] = "dark",
    filename: Annotated[str, Field(description="Optional output filename ending in .pptx")] = "",
) -> str:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    dark = theme != "light"
    bg = RGBColor(0x11, 0x13, 0x17) if dark else RGBColor(0xF8, 0xFA, 0xFC)
    fg = RGBColor(0xF1, 0xF5, 0xF9) if dark else RGBColor(0x0F, 0x17, 0x2A)
    muted = RGBColor(0x94, 0xA3, 0xB8) if dark else RGBColor(0x47, 0x55, 0x69)
    accent = RGBColor(0x38, 0xBD, 0xF8) if dark else RGBColor(0x02, 0x84, 0xC7)
    card_bg = RGBColor(0x1E, 0x24, 0x2D) if dark else RGBColor(0xE2, 0xE8, 0xF0)

    def paint_bg(slide):
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = bg

    # Cover slide
    cover = prs.slides.add_slide(blank)
    paint_bg(cover)
    bar = cover.shapes.add_shape(1, Inches(0.9), Inches(2.2), Inches(1.1), Inches(0.08))
    bar.fill.solid()
    bar.fill.fore_color.rgb = accent
    bar.line.fill.background()

    tb = cover.shapes.add_textbox(Inches(0.9), Inches(2.5), Inches(11.5), Inches(2.0))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = title.strip()
    p.font.size = Pt(42)
    p.font.bold = True
    p.font.color.rgb = fg
    if subtitle.strip():
        p2 = tf.add_paragraph()
        p2.text = subtitle.strip()
        p2.space_before = Pt(16)
        p2.font.size = Pt(20)
        p2.font.color.rgb = muted

    # Content slides
    for idx, spec in enumerate(slides, 1):
        sl = prs.slides.add_slide(blank)
        paint_bg(sl)
        # Header
        htb = sl.shapes.add_textbox(Inches(0.85), Inches(0.55), Inches(11.6), Inches(0.9))
        htf = htb.text_frame
        htf.word_wrap = True
        hp = htf.paragraphs[0]
        hp.text = spec.title.strip()
        hp.font.size = Pt(28)
        hp.font.bold = True
        hp.font.color.rgb = fg

        # Footer page number
        ftb = sl.shapes.add_textbox(Inches(11.8), Inches(6.9), Inches(0.9), Inches(0.35))
        fp = ftb.text_frame.paragraphs[0]
        fp.text = f"{idx}/{len(slides)}"
        fp.font.size = Pt(11)
        fp.font.color.rgb = muted

        top_y = 1.65
        if spec.bullets:
            btb = sl.shapes.add_textbox(Inches(0.9), Inches(top_y), Inches(11.4), Inches(2.6 if spec.table_headers else 5.0))
            btf = btb.text_frame
            btf.word_wrap = True
            for i, bullet in enumerate(spec.bullets):
                bp = btf.paragraphs[0] if i == 0 else btf.add_paragraph()
                bp.text = f"•  {bullet.strip()}"
                bp.space_after = Pt(12)
                bp.font.size = Pt(18 if not spec.table_headers else 15)
                bp.font.color.rgb = fg
            top_y += 2.6 if spec.table_headers else 5.0

        if spec.table_headers and spec.table_rows:
            cols = len(spec.table_headers)
            rows_count = min(len(spec.table_rows), 8) + 1
            table_shape = sl.shapes.add_table(rows_count, cols, Inches(0.9), Inches(top_y), Inches(11.4), Inches(min(4.2, 0.55 * rows_count)))
            tbl = table_shape.table
            for c, h in enumerate(spec.table_headers):
                cell = tbl.cell(0, c)
                cell.fill.solid()
                cell.fill.fore_color.rgb = accent
                cell.text = str(h)
                for par in cell.text_frame.paragraphs:
                    par.font.size = Pt(13)
                    par.font.bold = True
                    par.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)
            for r_i, row_vals in enumerate(spec.table_rows[:8], 1):
                for c in range(cols):
                    cell = tbl.cell(r_i, c)
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = card_bg
                    cell.text = str(row_vals[c]) if c < len(row_vals) else ""
                    for par in cell.text_frame.paragraphs:
                        par.font.size = Pt(12)
                        par.font.color.rgb = fg

        if spec.notes.strip():
            sl.notes_slide.notes_text_frame.text = spec.notes.strip()

    buf = io.BytesIO()
    prs.save(buf)
    name = _safe_filename(filename or title, ".pptx", "presentation")
    return await _deliver_bytes(
        ctx,
        name,
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        f"{len(slides) + 1} 页幻灯片（{theme} 主题）",
    )


class LinkCell(BaseModel):
    text: str
    hyperlink: str = Field(pattern=r"^https?://[^\s]+$")


class SheetSpec(BaseModel):
    name: str = Field(description="Worksheet tab name (max 31 chars)")
    headers: list[str] = Field(min_length=1, description="Column headers")
    rows: list[list[str | int | float | bool | LinkCell | None]] = Field(
        default_factory=list, description="Cells can be text, numbers, formulas, URLs or {text, hyperlink} links.")


@tool(
    description=(
        "Generate a formatted Excel workbook (.xlsx) with one or more sheets, styled headers, "
        "auto-sized columns, and optional Excel formulas (e.g. '=SUM(B2:B10)'), then deliver it as a "
        "downloadable file card in chat. Use whenever the user asks for an Excel file or spreadsheet."
    )
)
async def create_xlsx(
    ctx,
    title: Annotated[str, Field(description="Workbook title / filename base", min_length=1, max_length=120)],
    sheets: Annotated[list[SheetSpec], Field(min_length=1, max_length=10)],
    filename: Annotated[str, Field(description="Optional output filename ending in .xlsx")] = "",
) -> str:
    from math import ceil
    from unicodedata import east_asian_width
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(bold=True, color="F8FAFC", size=11)
    body_font = Font(size=11, color="203745")
    link_font = Font(size=11, color="006D72", underline="single")

    def display_width(value):
        return sum(2 if east_asian_width(c) in ("W", "F") else 1 for c in str(value if value is not None else ""))

    # Excel supports one hyperlink per cell. Keep the user's original text
    # and put individually clickable sources on a separate sheet for mixed cells.
    references = []
    for sheet in sheets:
        for i, row in enumerate(sheet.rows, 2):
            for value in row:
                if not isinstance(value, str):
                    continue
                urls = re.findall(r"https?://[^\s<>【】「」。，；、）]+", value)
                if urls and urls != [value]:
                    references.extend([[sheet.name, i, str(row[0])[:90], url.rstrip(".,)")] for url in urls])
    sheets = list(sheets)
    if references:
        sheets.append(SheetSpec(name="来源链接", headers=["工作表", "原行号", "条目", "网址"], rows=references))
    total_rows = 0
    for idx, spec in enumerate(sheets):
        ws = wb.active if idx == 0 else wb.create_sheet()
        ws.title = re.sub(r"[\[\]:*?/\\]+", "_", spec.name.strip())[:31] or f"Sheet{idx + 1}"
        ws.append(spec.headers)
        ws.row_dimensions[1].height = 26
        for col_i in range(1, len(spec.headers) + 1):
            cell = ws.cell(row=1, column=col_i)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for row in spec.rows:
            ws.append([c.text if isinstance(c, LinkCell) else c for c in row])
            for col, value in enumerate(row, 1):
                if isinstance(value, LinkCell):
                    cell = ws.cell(ws.max_row, col)
                    cell.data_type = "s"
                    cell.hyperlink = value.hyperlink
            total_rows += 1
        for col in ws.columns:
            width = max(display_width(c.value) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(width + 5, 14), 48)
        for row in ws.iter_rows(min_row=2):
            lines = 1
            for cell in row:
                value = str(cell.value or "")
                cell.font = body_font
                if not cell.hyperlink and re.fullmatch(r"https?://[^\s]+", value):
                    cell.hyperlink = value
                if cell.hyperlink:
                    cell.font = link_font
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                width = ws.column_dimensions[cell.column_letter].width - 3
                lines = max(lines, sum(max(1, ceil(display_width(s) / width)) for s in value.splitlines()))
            ws.row_dimensions[row[0].row].height = min(400, 18 * lines + 10)
        ws.auto_filter.ref = ws.dimensions
        ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    name = _safe_filename(filename or title, ".xlsx", "workbook")
    return await _deliver_bytes(
        ctx,
        name,
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        f"{len(sheets)} 个工作表，共 {total_rows - len(references)} 行数据",
    )


class DocSection(BaseModel):
    heading: str = Field(default="", description="Section heading")
    paragraphs: list[str] = Field(default_factory=list, description="Body paragraphs")
    bullets: list[str] = Field(default_factory=list, description="Bullet points")
    table_headers: list[str] = Field(default_factory=list, description="Optional table headers")
    table_rows: list[list[str]] = Field(default_factory=list, description="Optional table rows")


@tool(
    description=(
        "Generate a cleanly formatted Word document (.docx) with title, headings, paragraphs, "
        "bullet points, and tables, then deliver it as a downloadable file card in chat. "
        "Use whenever the user asks for a Word report, proposal, or .docx document."
    )
)
async def create_docx(
    ctx,
    title: Annotated[str, Field(description="Document title", min_length=1, max_length=120)],
    sections: Annotated[list[DocSection], Field(min_length=1, max_length=30)],
    subtitle: Annotated[str, Field(description="Optional subtitle or metadata line")] = "",
    filename: Annotated[str, Field(description="Optional output filename ending in .docx")] = "",
) -> str:
    from docx import Document

    doc = Document()
    doc.add_heading(title.strip(), level=0)
    if subtitle.strip():
        doc.add_paragraph(subtitle.strip())
    for sec in sections:
        if sec.heading.strip():
            doc.add_heading(sec.heading.strip(), level=1)
        for para in sec.paragraphs:
            if para.strip():
                doc.add_paragraph(para.strip())
        for b in sec.bullets:
            if b.strip():
                doc.add_paragraph(b.strip(), style="List Bullet")
        if sec.table_headers and sec.table_rows:
            tbl = doc.add_table(rows=1, cols=len(sec.table_headers))
            tbl.style = "Table Grid"
            for i, h in enumerate(sec.table_headers):
                tbl.rows[0].cells[i].text = str(h)
            for row_vals in sec.table_rows:
                row_cells = tbl.add_row().cells
                for i in range(len(sec.table_headers)):
                    row_cells[i].text = str(row_vals[i]) if i < len(row_vals) else ""

    buf = io.BytesIO()
    doc.save(buf)
    name = _safe_filename(filename or title, ".docx", "document")
    return await _deliver_bytes(
        ctx,
        name,
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        f"{len(sections)} 章节 Word 文档",
    )


class ChartSeries(BaseModel):
    name: str = Field(description="Series label")
    values: list[float] = Field(min_length=1, description="Numeric values matching labels length")


@tool(
    description=(
        "Generate a standalone interactive dark-mode chart & data dashboard (.html) with zero external CDN dependencies "
        "(supports bar, line, and pie charts with interactive hover tooltips, series toggle, and data table), "
        "and deliver it directly in chat. Use whenever the user asks to visualize data, plot a chart, or compare metrics."
    )
)
async def create_interactive_chart(
    ctx,
    title: Annotated[str, Field(description="Chart title", min_length=1, max_length=120)],
    chart_type: Annotated[str, Field(description="Chart type: 'bar', 'line', or 'pie'")] = "bar",
    labels: Annotated[list[str], Field(min_length=1, description="X-axis or slice labels")] = (),
    series: Annotated[list[ChartSeries], Field(min_length=1, description="One or more numeric series")] = (),
    unit: Annotated[str, Field(description="Optional unit suffix, e.g. '元', '%', '万人'")] = "",
    subtitle: Annotated[str, Field(description="Optional subtitle or data source note")] = "",
) -> str:
    payload = {
        "title": title.strip(),
        "subtitle": subtitle.strip(),
        "chartType": chart_type if chart_type in ("bar", "line", "pie") else "bar",
        "labels": list(labels),
        "series": [{"name": s.name, "values": [float(v) for v in s.values]} for s in series],
        "unit": unit.strip(),
    }
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    page_html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(title)}</title>
<style>
:root{{--bg:#0f1115;--card:#171a21;--line:#ffffff18;--fg:#f1f5f9;--muted:#94a3b8;--c0:#38bdf8;--c1:#fb923c;--c2:#a78bfa;--c3:#34d399;--c4:#f472b6}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 system-ui,-apple-system,sans-serif;padding:24px}}
.wrap{{max-width:960px;margin:0 auto}}.card{{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:22px;margin-bottom:18px}}
h1{{margin:0 0 4px;font-size:20px;font-weight:600}}.sub{{color:var(--muted);font-size:13px;margin-bottom:16px}}
.bar{{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}}
button{{background:#222631;color:var(--fg);border:1px solid var(--line);border-radius:999px;padding:5px 12px;cursor:pointer;font-size:12px}}
button[aria-pressed="true"]{{background:#38bdf822;border-color:#38bdf8;color:#7dd3fc}}
svg{{width:100%;height:340px;display:block}}
#tip{{position:fixed;pointer-events:none;background:#0b0d11ee;border:1px solid #38bdf855;padding:6px 10px;border-radius:8px;font-size:12px;display:none;z-index:9}}
table{{width:100%;border-collapse:collapse;font-size:13px}}th,td{{padding:9px 12px;border-bottom:1px solid var(--line);text-align:left}}th{{color:var(--muted);font-weight:500}}
</style></head><body><div class="wrap">
<div class="card"><h1 id="t"></h1><div class="sub" id="sub"></div><div class="bar" id="controls"></div><svg id="svg" viewBox="0 0 820 340"></svg></div>
<div class="card"><table id="tbl"></table></div></div><div id="tip"></div>
<script>
const D={safe_json};
const C=['#38bdf8','#fb923c','#a78bfa','#34d399','#f472b6'];
let mode=D.chartType;
document.getElementById('t').textContent=D.title;
document.getElementById('sub').textContent=D.subtitle||'交互式图表 · 悬停查看数值';
const tip=document.getElementById('tip');
const showTip=(e,txt)=>{{tip.style.display='block';tip.textContent=txt;tip.style.left=(e.clientX+12)+'px';tip.style.top=(e.clientY-28)+'px'}};
const hideTip=()=>{{tip.style.display='none'}};
const ctrls=document.getElementById('controls');
for(const [k,label] of [['bar','柱状图'],['line','折线图'],['pie','占比图']]){{
  const b=document.createElement('button');b.textContent=label;b.setAttribute('aria-pressed',k===mode);
  b.onclick=()=>{{mode=k;[...ctrls.children].forEach((x,i)=>x.setAttribute('aria-pressed',['bar','line','pie'][i]===mode));render()}};
  ctrls.append(b);
}}
function render(){{
  const svg=document.getElementById('svg');svg.innerHTML='';
  const ns='http://www.w3.org/2000/svg',el=(t,a)=>{{const n=document.createElementNS(ns,t);for(const [k,v] of Object.entries(a||{{}}))n.setAttribute(k,v);return n}};
  const W=820,H=340,P={{l:56,r:24,t:24,b:44}},pw=W-P.l-P.r,ph=H-P.t-P.b;
  const maxV=Math.max(1,...D.series.flatMap(s=>s.values));
  if(mode==='pie'){{
    const vals=D.series[0].values,tot=vals.reduce((a,b)=>a+Math.max(0,b),0)||1;
    let ang=-Math.PI/2,cx=260,cy=170,r=120;
    vals.forEach((v,i)=>{{
      const a2=ang+2*Math.PI*(Math.max(0,v)/tot);
      const x1=cx+r*Math.cos(ang),y1=cy+r*Math.sin(ang),x2=cx+r*Math.cos(a2),y2=cy+r*Math.sin(a2);
      const p=el('path',{{d:`M${{cx}},${{cy}} L${{x1}},${{y1}} A${{r}},${{r}} 0 ${{a2-ang>Math.PI?1:0}} 1 ${{x2}},${{y2}} Z`,fill:C[i%C.length],opacity:.9}});
      p.onmousemove=e=>showTip(e,`${{D.labels[i]}}: ${{v}}${{D.unit}} (${{(v/tot*100).toFixed(1)}}%)`);p.onmouseleave=hideTip;
      svg.append(p);
      svg.append(el('rect',{{x:440,y:50+i*28,width:12,height:12,rx:3,fill:C[i%C.length]}}));
      const tx=el('text',{{x:460,y:61+i*28,fill:'#e2e8f0','font-size':13}});tx.textContent=`${{D.labels[i]}} · ${{v}}${{D.unit}} (${{(v/tot*100).toFixed(1)}}%)`;svg.append(tx);
      ang=a2;
    }});return;
  }}
  for(let g=0;g<=4;g++){{
    const y=P.t+ph*(1-g/4);
    svg.append(el('line',{{x1:P.l,y1:y,x2:W-P.r,y2:y,stroke:'#ffffff15'}}));
    const tx=el('text',{{x:P.l-8,y:y+4,fill:'#94a3b8','font-size':11,'text-anchor':'end'}});tx.textContent=Math.round(maxV*g/4)+D.unit;svg.append(tx);
  }}
  const n=D.labels.length,step=pw/Math.max(1,n);
  D.labels.forEach((lb,i)=>{{
    const tx=el('text',{{x:P.l+step*(i+.5),y:H-16,fill:'#cbd5e1','font-size':12,'text-anchor':'middle'}});tx.textContent=lb;svg.append(tx);
  }});
  if(mode==='bar'){{
    const bw=Math.min(44,(step*0.72)/D.series.length);
    D.series.forEach((s,si)=>s.values.forEach((v,i)=>{{
      const h=ph*(Math.max(0,v)/maxV),x=P.l+step*(i+.5)-(bw*D.series.length)/2+si*bw,y=P.t+ph-h;
      const r=el('rect',{{x,y,width:Math.max(6,bw-3),height:h,rx:5,fill:C[si%C.length],opacity:.9}});
      r.onmousemove=e=>showTip(e,`${{D.labels[i]}} · ${{s.name}}: ${{v}}${{D.unit}}`);r.onmouseleave=hideTip;svg.append(r);
    }}));
  }}else{{
    D.series.forEach((s,si)=>{{
      const pts=s.values.map((v,i)=>[P.l+step*(i+.5),P.t+ph*(1-Math.max(0,v)/maxV)]);
      svg.append(el('polyline',{{points:pts.map(p=>p.join(',')).join(' '),fill:'none',stroke:C[si%C.length],'stroke-width':2.8}}));
      pts.forEach(([x,y],i)=>{{
        const c=el('circle',{{cx:x,cy:y,r:4.5,fill:C[si%C.length]}});
        c.onmousemove=e=>showTip(e,`${{D.labels[i]}} · ${{s.name}}: ${{s.values[i]}}${{D.unit}}`);c.onmouseleave=hideTip;svg.append(c);
      }});
    }});
  }}
}}
const tbl=document.getElementById('tbl');
tbl.innerHTML='<thead><tr><th>项目</th>'+D.series.map(s=>'<th>'+s.name+'</th>').join('')+'</tr></thead><tbody>'+
  D.labels.map((lb,i)=>'<tr><td>'+lb+'</td>'+D.series.map(s=>'<td>'+s.values[i]+D.unit+'</td>').join('')+'</tr>').join('')+'</tbody>';
render();
</script></body></html>"""
    name = _safe_filename(title, ".html", "chart")
    return await _deliver_bytes(
        ctx,
        name,
        page_html.encode("utf-8"),
        "text/html",
        f"交互式图表（{chart_type} · {len(labels)} 项）",
    )


@tool(
    description=(
        "Render a cleanly typeset PDF report (.pdf) from structured sections (title, subtitle, headings, "
        "paragraphs, bullet lists, and tables) using headless Chromium print layout, then deliver it as a "
        "downloadable file card in chat. Use whenever the user asks for a PDF report or printable document."
    )
)
async def create_pdf(
    ctx,
    title: Annotated[str, Field(description="PDF report title", min_length=1, max_length=120)],
    sections: Annotated[list[DocSection], Field(min_length=1, max_length=30)],
    subtitle: Annotated[str, Field(description="Optional subtitle / date / author line")] = "",
    filename: Annotated[str, Field(description="Optional output filename ending in .pdf")] = "",
) -> str:
    from playwright.async_api import async_playwright

    parts = [
        f"<header><h1>{html_mod.escape(title.strip())}</h1>",
        f"<p class='sub'>{html_mod.escape(subtitle.strip())}</p>" if subtitle.strip() else "",
        "</header>",
    ]
    for sec in sections:
        parts.append("<section>")
        if sec.heading.strip():
            parts.append(f"<h2>{html_mod.escape(sec.heading.strip())}</h2>")
        for para in sec.paragraphs:
            if para.strip():
                parts.append(f"<p>{html_mod.escape(para.strip())}</p>")
        if sec.bullets:
            items = "".join(f"<li>{html_mod.escape(b.strip())}</li>" for b in sec.bullets if b.strip())
            if items:
                parts.append(f"<ul>{items}</ul>")
        if sec.table_headers and sec.table_rows:
            ths = "".join(f"<th>{html_mod.escape(str(h))}</th>" for h in sec.table_headers)
            trs = "".join(
                "<tr>" + "".join(
                    f"<td>{html_mod.escape(str(row[i]) if i < len(row) else '')}</td>"
                    for i in range(len(sec.table_headers))
                ) + "</tr>"
                for row in sec.table_rows
            )
            parts.append(f"<table><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table>")
        parts.append("</section>")

    doc_html = (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<style>"
        "@page{size:A4;margin:20mm 18mm}"
        "body{font:13.5px/1.75 -apple-system,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;color:#0f172a;margin:0}"
        "header{border-bottom:2px solid #0284c7;padding-bottom:12px;margin-bottom:20px}"
        "h1{margin:0 0 4px;font-size:24px;letter-spacing:-.3px;color:#0f172a}"
        ".sub{margin:0;color:#475569;font-size:12.5px}"
        "section{margin-bottom:18px;page-break-inside:avoid}"
        "h2{font-size:16px;color:#0369a1;margin:0 0 8px;border-left:3px solid #0284c7;padding-left:8px}"
        "p{margin:0 0 8px}ul{margin:4px 0 10px;padding-left:20px}li{margin-bottom:4px}"
        "table{width:100%;border-collapse:collapse;margin:10px 0;font-size:12.5px}"
        "th{background:#f1f5f9;color:#0f172a;font-weight:600;text-align:left;padding:7px 9px;border:1px solid #cbd5e1}"
        "td{padding:6px 9px;border:1px solid #e2e8f0;vertical-align:top}"
        "</style></head><body>" + "".join(parts) + "</body></html>"
    )
    async with async_playwright() as pw:
        browser = await _launch_headless_chrome(pw)
        try:
            page = await browser.new_page()
            await page.set_content(doc_html, wait_until="load")
            pdf_bytes = await page.pdf(format="A4", print_background=True)
        finally:
            await browser.close()

    name = _safe_filename(filename or title, ".pdf", "report")
    return await _deliver_bytes(
        ctx,
        name,
        pdf_bytes,
        "application/pdf",
        f"{len(sections)} 章节正式 PDF 报告",
    )


class MapPin(BaseModel):
    name: str = Field(description="Place name")
    lat: float = Field(description="Latitude (WGS-84)")
    lng: float = Field(description="Longitude (WGS-84)")
    category: str = Field(default="地点", description="Category label, e.g. '景点', '餐厅', '酒店'")
    note: str = Field(default="", description="Short description or tip")


@tool(
    description=(
        "Create an interactive map & itinerary pinboard (.html, inspired by MCP Apps map-server) "
        "plotting real coordinates with category filtering, clickable pin cards, and Amap navigation links, "
        "then deliver it in chat. Use for travel itineraries, store locators, or multi-place comparisons."
    )
)
async def create_interactive_map(
    ctx,
    title: Annotated[str, Field(description="Map title", min_length=1, max_length=120)],
    pins: Annotated[list[MapPin], Field(min_length=1, max_length=40)],
    subtitle: Annotated[str, Field(description="Optional map subtitle")] = "",
) -> str:
    payload = {"title": title.strip(), "subtitle": subtitle.strip(), "pins": [p.model_dump() for p in pins]}
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    page_html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(title)}</title>
<style>
:root{{--bg:#0e1014;--card:#171a21;--line:#ffffff18;--fg:#f1f5f9;--muted:#94a3b8;--accent:#38bdf8}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 system-ui,-apple-system,sans-serif;padding:24px}}
.wrap{{max-width:1040px;margin:0 auto}}.grid{{display:grid;grid-template-columns:1.3fr 1fr;gap:16px}}@media(max-width:760px){{.grid{{grid-template-columns:1fr}}}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:18px}}
h1{{margin:0 0 4px;font-size:20px}}.sub{{color:var(--muted);font-size:13px;margin-bottom:14px}}
.tabs{{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}}
button{{background:#222631;color:var(--fg);border:1px solid var(--line);border-radius:999px;padding:4px 12px;cursor:pointer;font-size:12px}}
button[aria-pressed="true"]{{background:#38bdf822;border-color:#38bdf8;color:#7dd3fc}}
svg{{width:100%;height:380px;background:#10141c;border-radius:12px;border:1px solid var(--line)}}
.list{{display:flex;flex-direction:column;gap:10px;max-height:420px;overflow:auto}}
.pin{{background:#1e232d;border:1px solid var(--line);border-radius:12px;padding:11px;cursor:pointer}}
.pin.active{{border-color:#38bdf8}}.pin-t{{font-weight:600;display:flex;justify-content:space-between}}
.tag{{font-size:11px;color:#7dd3fc;background:#38bdf81f;padding:1px 7px;border-radius:999px}}
.note{{color:var(--muted);font-size:12.5px;margin:4px 0 6px}}a{{color:#38bdf8;text-decoration:none;font-size:12px}}
</style></head><body><div class="wrap">
<h1 id="t"></h1><div class="sub" id="sub"></div><div class="tabs" id="tabs"></div>
<div class="grid"><div class="card"><svg id="svg" viewBox="0 0 640 380"></svg></div><div class="card"><div class="list" id="list"></div></div></div>
</div><script>
const D={safe_json};
const C=['#38bdf8','#fb923c','#a78bfa','#34d399','#f472b6'];
document.getElementById('t').textContent=D.title;document.getElementById('sub').textContent=D.subtitle||'交互式坐标地图 · 点击标记查看高德导航链接';
const cats=['全部',...new Set(D.pins.map(p=>p.category))];let cur='全部',sel=0;
const tabs=document.getElementById('tabs');
function renderTabs(){{tabs.innerHTML='';cats.forEach(c=>{{const b=document.createElement('button');b.textContent=c;b.setAttribute('aria-pressed',c===cur);b.onclick=()=>{{cur=c;sel=0;renderTabs();render()}};tabs.append(b)}})}}
function render(){{
  const items=D.pins.filter(p=>cur==='全部'||p.category===cur);
  const svg=document.getElementById('svg');svg.innerHTML='';
  const ns='http://www.w3.org/2000/svg',el=(t,a)=>{{const n=document.createElementNS(ns,t);for(const [k,v] of Object.entries(a||{{}}))n.setAttribute(k,v);return n}};
  const lats=items.map(p=>p.lat),lngs=items.map(p=>p.lng);
  const minLat=Math.min(...lats),maxLat=Math.max(...lats),minLng=Math.min(...lngs),maxLng=Math.max(...lngs);
  const pad=54,W=640,H=380;
  const px=lng=>maxLng===minLng?W/2:pad+(lng-minLng)/(maxLng-minLng)*(W-pad*2);
  const py=lat=>maxLat===minLat?H/2:H-pad-(lat-minLat)/(maxLat-minLat)*(H-pad*2);
  for(let i=1;i<5;i++){{svg.append(el('line',{{x1:0,y1:H*i/5,x2:W,y2:H*i/5,stroke:'#ffffff0c'}}));svg.append(el('line',{{x1:W*i/5,y1:0,x2:W*i/5,y2:H,stroke:'#ffffff0c'}}))}}
  if(items.length>1){{svg.append(el('polyline',{{points:items.map(p=>px(p.lng)+','+py(p.lat)).join(' '),fill:'none',stroke:'#38bdf844','stroke-width':2,'stroke-dasharray':'5 4'}}))}}
  items.forEach((p,i)=>{{
    const x=px(p.lng),y=py(p.lat),col=C[cats.indexOf(p.category)%C.length];
    const g=el('g',{{style:'cursor:pointer'}});
    g.append(el('circle',{{cx:x,cy:y,r:i===sel?11:8,fill:col,stroke:'#0e1014','stroke-width':2}}));
    const tx=el('text',{{x:x,y:y-14,fill:'#f1f5f9','font-size':12,'text-anchor':'middle'}});tx.textContent=(i+1)+'. '+p.name;g.append(tx);
    g.onclick=()=>{{sel=i;render()}};svg.append(g);
  }});
  const list=document.getElementById('list');list.innerHTML='';
  items.forEach((p,i)=>{{
    const div=document.createElement('div');div.className='pin'+(i===sel?' active':'');
    const amap=`https://uri.amap.com/marker?position=${{p.lng}},${{p.lat}}&name=${{encodeURIComponent(p.name)}}&coordinate=wgs84`;
    div.innerHTML='<div class="pin-t"><span>'+(i+1)+'. '+p.name+'</span><span class="tag">'+p.category+'</span></div>'+
      (p.note?'<div class="note"></div>':'')+
      '<div class="note">坐标：'+p.lat.toFixed(4)+', '+p.lng.toFixed(4)+'</div><a target="_blank" rel="noopener" href="'+amap+'">在高德地图打开 ↗</a>';
    if(p.note) div.querySelector('.note').textContent=p.note;
    div.onclick=()=>{{sel=i;render()}};list.append(div);
  }});
}}
renderTabs();render();
</script></body></html>"""
    name = _safe_filename(title, ".html", "map")
    return await _deliver_bytes(ctx, name, page_html.encode("utf-8"), "text/html", f"交互式地图（{len(pins)} 个坐标点）")


class BudgetItem(BaseModel):
    name: str = Field(description="Budget category name")
    amount: float = Field(ge=0, description="Initial allocated amount")
    max_amount: float = Field(default=0, ge=0, description="Optional slider max (auto-computed if 0)")


@tool(
    description=(
        "Create an interactive budget allocator app (.html, inspired by MCP Apps budget-allocator-server) "
        "with live range sliders, total & remaining budget indicator, real-time share bar, and CSV export, "
        "then deliver it in chat. Use for trip budgets, project funding, or personal finance allocation."
    )
)
async def create_budget_planner(
    ctx,
    title: Annotated[str, Field(description="Budget planner title", min_length=1, max_length=120)],
    total_budget: Annotated[float, Field(gt=0, description="Target total budget")],
    items: Annotated[list[BudgetItem], Field(min_length=1, max_length=20)],
    currency: Annotated[str, Field(description="Currency symbol, e.g. '¥' or '$'")] = "¥",
) -> str:
    payload = {
        "title": title.strip(),
        "total": float(total_budget),
        "currency": currency.strip() or "¥",
        "items": [
            {"name": it.name, "amount": float(it.amount), "max": float(it.max_amount) if it.max_amount > 0 else max(float(total_budget), float(it.amount) * 2)}
            for it in items
        ],
    }
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    page_html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(title)}</title>
<style>
:root{{--bg:#0e1014;--card:#171a21;--line:#ffffff18;--fg:#f1f5f9;--muted:#94a3b8;--ok:#34d399;--warn:#f87171}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 system-ui,-apple-system,sans-serif;padding:24px}}
.wrap{{max-width:780px;margin:0 auto}}.card{{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:22px}}
h1{{margin:0 0 6px;font-size:20px}}.summary{{display:flex;gap:18px;flex-wrap:wrap;margin:14px 0 18px}}
.kpi{{background:#1e232d;border:1px solid var(--line);border-radius:12px;padding:10px 14px;min-width:150px}}
.kpi small{{color:var(--muted);display:block;font-size:12px}}.kpi strong{{font-size:18px}}
.stack{{height:14px;border-radius:999px;overflow:hidden;display:flex;background:#222631;margin-bottom:18px}}
.row{{display:grid;grid-template-columns:130px 1fr 110px;align-items:center;gap:12px;padding:8px 0;border-bottom:1px solid var(--line)}}
input[type=range]{{width:100%}}.val{{text-align:right;font-variant-numeric:tabular-nums}}
</style></head><body><div class="wrap"><div class="card">
<h1 id="t"></h1>
<div class="summary"><div class="kpi"><small>目标总预算</small><strong id="tot"></strong></div><div class="kpi"><small>当前已分配</small><strong id="used"></strong></div><div class="kpi"><small>剩余 / 超支</small><strong id="rem"></strong></div></div>
<div class="stack" id="stack"></div><div id="rows"></div>
</div></div><script>
const D={safe_json};const C=['#38bdf8','#fb923c','#a78bfa','#34d399','#f472b6','#facc15'];
document.getElementById('t').textContent=D.title;document.getElementById('tot').textContent=D.currency+D.total.toLocaleString();
const rows=document.getElementById('rows'),stack=document.getElementById('stack');
function render(){{
  const used=D.items.reduce((a,b)=>a+b.amount,0),rem=D.total-used;
  document.getElementById('used').textContent=D.currency+Math.round(used).toLocaleString();
  const remEl=document.getElementById('rem');remEl.textContent=(rem>=0?'剩余 ':'超支 ')+D.currency+Math.round(Math.abs(rem)).toLocaleString();remEl.style.color=rem>=0?'var(--ok)':'var(--warn)';
  stack.innerHTML='';D.items.forEach((it,i)=>{{const s=document.createElement('div');s.style.width=(used?it.amount/Math.max(used,D.total)*100:0)+'%';s.style.background=C[i%C.length];stack.append(s)}});
  rows.innerHTML='';D.items.forEach((it,i)=>{{
    const r=document.createElement('div');r.className='row';
    const pct=used?(it.amount/used*100).toFixed(1):'0.0';
    r.innerHTML='<span>'+it.name+'</span><input type="range" min="0" max="'+it.max+'" step="10" value="'+it.amount+'"><span class="val">'+D.currency+Math.round(it.amount)+' ('+pct+'%)</span>';
    r.querySelector('input').oninput=e=>{{it.amount=Number(e.target.value);render()}};rows.append(r);
  }});
}}
render();
</script></body></html>"""
    name = _safe_filename(title, ".html", "budget")
    return await _deliver_bytes(ctx, name, page_html.encode("utf-8"), "text/html", f"交互式预算分配器（目标 {currency}{total_budget:g}）")


class ScheduleBlock(BaseModel):
    day: str = Field(description="Day label: '周一','周二','周三','周四','周五','周六','周日'")
    start: str = Field(description="Start time HH:MM (24h), e.g. '09:00'")
    end: str = Field(description="End time HH:MM (24h), e.g. '11:00'")
    title: str = Field(description="Block title")
    category: str = Field(default="学习", description="Category: '课程', '科研', '汇报', '会议', '休息', or custom")
    note: str = Field(default="", description="Optional note or conflict explanation")


@tool(
    description=(
        "Generate a standalone interactive weekly timetable/schedule grid (.html) for planning classes, "
        "research, meetings, and study blocks. Automatically computes total hours per category, detects "
        "overlapping time conflicts, lets the user filter categories or shift blocks interactively, and "
        "delivers a clickable preview card in chat. Use whenever the user asks to plan a weekly schedule "
        "or adjust an existing timetable."
    )
)
async def create_weekly_schedule(
    ctx,
    title: Annotated[str, Field(description="Schedule title, e.g. '下周学习与科研计划'", min_length=1, max_length=120)],
    blocks: Annotated[list[ScheduleBlock], Field(min_length=1, max_length=60)],
    subtitle: Annotated[str, Field(description="Optional summary of constraints or changes made")] = "",
) -> str:
    payload = {
        "title": title.strip(),
        "subtitle": subtitle.strip(),
        "days": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"],
        "blocks": [b.model_dump() for b in blocks],
    }
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    page_html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(title)}</title>
<style>
:root{{--bg:#0e1014;--panel:#161920;--card:#1e232d;--line:#ffffff18;--fg:#f1f5f9;--muted:#94a3b8}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:13.5px/1.5 system-ui,-apple-system,sans-serif;padding:22px}}
.wrap{{max-width:1200px;margin:0 auto}}
header{{display:flex;justify-content:space-between;align-items:flex-end;gap:14px;flex-wrap:wrap;margin-bottom:14px}}
h1{{margin:0;font-size:21px;font-weight:600}}.sub{{color:var(--muted);font-size:13px;margin-top:4px}}
.kpis{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px}}
.kpi{{background:var(--panel);color:var(--fg);border:1px solid var(--line);border-radius:12px;padding:7px 12px;font-size:12.5px;display:flex;align-items:center;gap:6px;cursor:pointer}}
.kpi[aria-pressed="true"]{{border-color:#38bdf8;background:#38bdf81c}}
.dot{{width:9px;height:9px;border-radius:999px;display:inline-block}}
.warn{{background:#ef444424;border:1px solid #ef444466;color:#fca5a5;border-radius:12px;padding:9px 13px;margin-bottom:14px;font-size:13px;display:none}}
.grid{{display:grid;grid-template-columns:repeat(7,minmax(140px,1fr));gap:10px;overflow-x:auto}}
.col{{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:10px;min-height:360px}}
.col-h{{font-weight:600;font-size:13.5px;padding-bottom:8px;margin-bottom:8px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between}}
.col-h span{{color:var(--muted);font-weight:400;font-size:12px}}
.blk{{background:var(--card);border:1px solid var(--line);border-left:3.5px solid var(--c,#38bdf8);border-radius:10px;padding:8px 9px;margin-bottom:8px}}
.blk.conflict{{border-color:#ef4444;background:#ef444418}}
.tm{{font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}}.bt{{font-weight:600;margin:2px 0}}.nt{{font-size:11.5px;color:var(--muted)}}
.acts{{display:flex;gap:5px;margin-top:6px}}.acts button{{background:#ffffff10;color:var(--fg);border:0;border-radius:6px;padding:2px 6px;font-size:11px;cursor:pointer}}
</style></head><body><div class="wrap">
<header><div><h1 id="t"></h1><div class="sub" id="sub"></div></div></header>
<div class="warn" id="warn"></div>
<div class="kpis" id="kpis"></div>
<div class="grid" id="grid"></div>
</div><script>
const D={safe_json};
const COLORS={{'课程':'#38bdf8','科研':'#a78bfa','汇报':'#fb923c','会议':'#f472b6','讨论':'#f472b6','休息':'#34d399','学习':'#60a5fa'}};
const toMin=s=>{{const [h,m]=(s||'0:0').split(':').map(Number);return (h||0)*60+(m||0)}};
const fmt=m=>String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');
let filter='全部';
document.getElementById('t').textContent=D.title;
document.getElementById('sub').textContent=D.subtitle||'点击顶部标签筛选分类，点击日程块按钮可微调时段或跨天移动';
function render(){{
  const totals={{}}, conflicts=[];
  for(const d of D.days){{
    const list=D.blocks.filter(b=>b.day===d).sort((a,b)=>toMin(a.start)-toMin(b.start));
    for(let i=0;i<list.length;i++){{
      list[i]._conflict=false;
      const hrs=Math.max(0,(toMin(list[i].end)-toMin(list[i].start))/60);
      totals[list[i].category]=(totals[list[i].category]||0)+hrs;
      for(let j=i+1;j<list.length;j++){{
        if(toMin(list[j].start)<toMin(list[i].end)){{list[i]._conflict=true;list[j]._conflict=true;conflicts.push(d+' '+list[i].title+' 与 '+list[j].title)}}
      }}
    }}
  }}
  const w=document.getElementById('warn');
  if(conflicts.length){{w.style.display='block';w.textContent='检测到时间冲突：'+conflicts.join('；')}}else w.style.display='none';
  const kpis=document.getElementById('kpis');kpis.innerHTML='';
  for(const [cat,hrs] of [['全部',Object.values(totals).reduce((a,b)=>a+b,0)],...Object.entries(totals)]){{
    const b=document.createElement('button');b.className='kpi';b.setAttribute('aria-pressed',filter===cat);
    b.innerHTML=(cat!=='全部'?'<span class="dot" style="background:'+(COLORS[cat]||'#94a3b8')+'"></span>':'')+'<span>'+cat+'</span><strong>'+hrs.toFixed(1).replace(/\.0$/,'')+'h</strong>';
    b.onclick=()=>{{filter=cat;render()}};kpis.append(b);
  }}
  const grid=document.getElementById('grid');grid.innerHTML='';
  for(const d of D.days){{
    const col=document.createElement('section');col.className='col';
    const items=D.blocks.filter(b=>b.day===d && (filter==='全部'||b.category===filter)).sort((a,b)=>toMin(a.start)-toMin(b.start));
    const dh=items.reduce((s,b)=>s+Math.max(0,(toMin(b.end)-toMin(b.start))/60),0);
    col.innerHTML='<div class="col-h">'+d+'<span>'+dh.toFixed(1).replace(/\.0$/,'')+'h</span></div>';
    for(const b of items){{
      const el=document.createElement('article');el.className='blk'+(b._conflict?' conflict':'');
      el.style.setProperty('--c',COLORS[b.category]||'#38bdf8');
      el.innerHTML='<div class="tm">'+b.start+' – '+b.end+' · '+b.category+'</div><div class="bt"></div>'+(b.note?'<div class="nt"></div>':'')+
        '<div class="acts"><button data-act="prev" title="移到前一天">←</button><button data-act="next" title="移到后一天">→</button><button data-act="later" title="顺延1小时">+1h</button></div>';
      el.querySelector('.bt').textContent=b.title;
      if(b.note) el.querySelector('.nt').textContent=b.note;
      el.querySelector('[data-act=prev]').onclick=()=>{{const i=D.days.indexOf(b.day);b.day=D.days[(i+6)%7];render()}};
      el.querySelector('[data-act=next]').onclick=()=>{{const i=D.days.indexOf(b.day);b.day=D.days[(i+1)%7];render()}};
      el.querySelector('[data-act=later]').onclick=()=>{{const s=toMin(b.start)+60,e=toMin(b.end)+60;if(e<=23*60){{b.start=fmt(s);b.end=fmt(e);render()}}}};
      col.append(el);
    }}
    grid.append(col);
  }}
}}
render();
</script></body></html>"""
    name = _safe_filename(title, ".html", "weekly_schedule")
    return await _deliver_bytes(ctx, name, page_html.encode("utf-8"), "text/html", f"交互式周日程表（{len(blocks)} 个时段块）")


async def _launch_headless_chrome(pw: Any):
    """Launch headless Chromium using system Chrome when present so macOS CJK fonts render crisply."""
    import os
    chrome_bin = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    launch_kwargs: dict[str, Any] = {}
    if os.path.exists(chrome_bin):
        launch_kwargs["executable_path"] = chrome_bin
    return await pw.chromium.launch(**launch_kwargs)


async def build_chart_png_bytes(
    *,
    title: str,
    x_labels: list[str],
    series: list[dict[str, Any]],
    chart_type: str = "line",
    y_label: str = "",
    unit: str = "",
    subtitle: str = "",
    source_note: str = "",
) -> bytes:
    """Render a crisp 2400x1360 high-DPI PNG data chart via headless Chrome."""
    from playwright.async_api import async_playwright

    payload = {
        "title": title.strip(),
        "subtitle": subtitle.strip(),
        "x_labels": [str(x) for x in x_labels],
        "series": [{"name": str(s["name"]), "values": [float(v) for v in s["values"]]} for s in series],
        "chart_type": chart_type if chart_type in ("line", "bar") else "line",
        "y_label": y_label.strip(),
        "unit": unit.strip(),
        "source_note": source_note.strip(),
    }
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    chart_html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><style>
*{{box-sizing:border-box}}
body{{margin:0;width:1200px;height:680px;background:#faf9f6;color:#1e293b;font-family:-apple-system,'PingFang SC','Hiragino Sans GB','Noto Sans CJK SC',sans-serif;padding:28px 34px 22px}}
.hdr{{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:10px}}
h1{{margin:0;font-size:24px;font-weight:700;letter-spacing:-0.2px;color:#0f172a}}
.sub{{margin:4px 0 0;font-size:13px;color:#64748b}}
.leg{{display:flex;gap:16px;align-items:center;font-size:13px;color:#334155;padding-top:4px}}
.leg-item{{display:flex;align-items:center;gap:6px}}
.dot{{width:10px;height:10px;border-radius:50%;display:inline-block}}
svg{{width:1132px;height:550px;display:block}}
.foot{{font-size:11.5px;color:#64748b;margin-top:4px}}
</style></head><body>
<div class="hdr"><div><h1 id="t"></h1><div class="sub" id="sub"></div></div><div class="leg" id="leg"></div></div>
<svg id="svg" viewBox="0 0 1132 550"></svg>
<div class="foot" id="foot"></div>
<script>
const D={safe_json};
const PALETTE=['#c2410c','#2563eb','#059669','#7c3aed','#db2777'];
document.getElementById('t').textContent=D.title;
document.getElementById('sub').textContent=D.subtitle;
document.getElementById('foot').textContent=D.source_note;
const leg=document.getElementById('leg');
D.series.forEach((s,i)=>{{
  const el=document.createElement('div');el.className='leg-item';
  el.innerHTML='<span class="dot" style="background:'+PALETTE[i%PALETTE.length]+'"></span><span></span>';
  el.querySelector('span:last-child').textContent=s.name;leg.append(el);
}});
const svg=document.getElementById('svg'),ns='http://www.w3.org/2000/svg';
const add=(t,a,p=svg)=>{{const n=document.createElementNS(ns,t);for(const [k,v] of Object.entries(a||{{}}))n.setAttribute(k,v);p.append(n);return n}};
const W=1132,H=550,P={{l:72,r:42,t:24,b:58}},pw=W-P.l-P.r,ph=H-P.t-P.b,ix=26,ipw=pw-ix*2;
const allV=D.series.flatMap(s=>s.values);
let minV=Math.min(...allV),maxV=Math.max(...allV);
if(D.chart_type==='bar') minV=Math.min(0,minV);
const span=Math.max(1e-6,maxV-minV);
minV=Math.floor((minV-span*0.14)*10)/10;
maxV=Math.ceil((maxV+span*0.18)*10)/10;
const n=Math.max(1,D.x_labels.length);
const xAt=i=>n===1?P.l+pw/2:P.l+ix+(i/(n-1))*ipw;
const yAt=v=>P.t+ph-((v-minV)/(maxV-minV))*ph;
for(let g=0;g<=5;g++){{
  const v=minV+(maxV-minV)*(g/5),y=yAt(v);
  add('line',{{x1:P.l,y1:y,x2:W-P.r,y2:y,stroke:'#e2e8f0','stroke-width':1}});
  const tx=add('text',{{x:P.l-10,y:y+4,'text-anchor':'end','font-size':12,fill:'#64748b'}});
  tx.textContent=(Number.isInteger(v)?v:v.toFixed(1))+D.unit;
}}
if(D.y_label){{
  const yl=add('text',{{x:18,y:P.t+ph/2,'text-anchor':'middle','font-size':12,fill:'#475569',transform:'rotate(-90 18 '+(P.t+ph/2)+')'}});
  yl.textContent=D.y_label;
}}
D.x_labels.forEach((lb,i)=>{{
  const x=D.chart_type==='bar'?P.l+(i+0.5)*(pw/n):xAt(i);
  add('line',{{x1:x,y1:P.t,x2:x,y2:P.t+ph,stroke:'#f1f5f9','stroke-width':1}});
  const tx=add('text',{{x:x,y:P.t+ph+24,'text-anchor':'middle','font-size':12.5,fill:'#334155'}});
  tx.textContent=lb;
}});
add('line',{{x1:P.l,y1:P.t+ph,x2:W-P.r,y2:P.t+ph,stroke:'#cbd5e1','stroke-width':1.5}});
if(D.chart_type==='line'&&D.series.length===2&&D.series[0].values.length===n&&D.series[1].values.length===n){{
  const top=D.series[0].values.map((v,i)=>xAt(i).toFixed(1)+','+yAt(v).toFixed(1));
  const bot=[...D.series[1].values].reverse().map((v,ri)=>xAt(n-1-ri).toFixed(1)+','+yAt(v).toFixed(1));
  add('polygon',{{points:[...top,...bot].join(' '),fill:'#f59e0b1a'}});
}}
if(D.chart_type==='bar'){{
  const sc=D.series.length,gw=pw/n,bw=Math.min(44,(gw*0.72)/sc);
  D.series.forEach((s,si)=>{{
    const col=PALETTE[si%PALETTE.length];
    s.values.slice(0,n).forEach((v,i)=>{{
      const x=P.l+i*gw+(gw-bw*sc)/2+si*bw,y=yAt(v),y0=yAt(0);
      add('rect',{{x:x,y:Math.min(y,y0),width:bw-2,height:Math.max(2,Math.abs(y0-y)),rx:4,fill:col}});
      const lb=add('text',{{x:x+(bw-2)/2,y:y-6,'text-anchor':'middle','font-size':11.5,'font-weight':'600',fill:col}});
      lb.textContent=(Number.isInteger(v)?v:v.toFixed(1))+D.unit;
    }});
  }});
}}else{{
  D.series.forEach((s,si)=>{{
    const col=PALETTE[si%PALETTE.length],pts=s.values.slice(0,n).map((v,i)=>[xAt(i),yAt(v),v]);
    add('polyline',{{points:pts.map(p=>p[0].toFixed(1)+','+p[1].toFixed(1)).join(' '),fill:'none',stroke:col,'stroke-width':2.6}});
    pts.forEach(([x,y,v])=>{{
      add('circle',{{cx:x,cy:y,r:4.5,fill:col,stroke:'#faf9f6','stroke-width':2}});
      const dy=si===1&&D.series.length===2?17:-10;
      const lb=add('text',{{x:x,y:y+dy,'text-anchor':'middle','font-size':12,'font-weight':'600',fill:col}});
      lb.textContent=(Number.isInteger(v)?v:v.toFixed(1))+D.unit;
    }});
  }});
}}
</script></body></html>"""

    async with async_playwright() as pw:
        browser = await _launch_headless_chrome(pw)
        try:
            page = await browser.new_page(viewport={"width": 1200, "height": 680}, device_scale_factor=2)
            await page.set_content(chart_html, wait_until="load")
            return await page.screenshot(type="png")
        finally:
            await browser.close()


@tool(
    description=(
        "Render a crisp 2400x1360 high-DPI PNG line or bar chart image with labeled data points, CJK fonts, "
        "shaded range (for 2 line series like high/low temp), and source footer, then immediately publish it "
        "inline in chat AND into the Bot Library (资料库). Use whenever the user asks for a PNG chart, temperature "
        "trend image, or plot image."
    )
)
async def render_data_chart(
    ctx,
    title: Annotated[str, Field(description="Chart title", min_length=1, max_length=120)],
    x_labels: Annotated[list[str], Field(min_length=1, max_length=60, description="X-axis labels")],
    series: Annotated[list[ChartSeries], Field(min_length=1, max_length=6, description="Numeric data series")],
    chart_type: Annotated[str, Field(description="'line' or 'bar'")] = "line",
    y_label: Annotated[str, Field(description="Optional Y-axis title")] = "",
    unit: Annotated[str, Field(description="Value unit suffix, e.g. '°C', '%'")] = "",
    subtitle: Annotated[str, Field(description="Optional subtitle")] = "",
    source_note: Annotated[str, Field(description="Data source & query timestamp note for footer")] = "",
    filename: Annotated[str, Field(description="Optional filename ending in .png")] = "",
) -> str:
    png_bytes = await build_chart_png_bytes(
        title=title,
        x_labels=list(x_labels),
        series=[{"name": s.name, "values": s.values} for s in series],
        chart_type=chart_type,
        y_label=y_label,
        unit=unit,
        subtitle=subtitle,
        source_note=source_note,
    )
    name = _safe_filename(filename or title, ".png", "chart")
    return await _deliver_bytes(ctx, name, png_bytes, "image/png", f"高清数据图表（2400×1360）")
