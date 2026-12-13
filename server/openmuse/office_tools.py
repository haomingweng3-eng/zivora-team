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
    summary = f"已生成 {filename}（{caption}），可直接下载查看。"
    await ctx.add_message(
        CustomMessage("openmuse.file", data={**saved, "caption": caption, "card": preview}, for_model=summary)
    )
    return summary + f" File URL: /api/uploads/{saved['id']}"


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


class SheetSpec(BaseModel):
    name: str = Field(description="Worksheet tab name (max 31 chars)")
    headers: list[str] = Field(min_length=1, description="Column headers")
    rows: list[list[Any]] = Field(default_factory=list, description="Data rows; Excel formulas like '=SUM(B2:B5)' are supported")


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
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(bold=True, color="F8FAFC", size=11)
    body_font = Font(size=11)

    total_rows = 0
    for idx, spec in enumerate(sheets):
        ws = wb.active if idx == 0 else wb.create_sheet()
        ws.title = re.sub(r"[\[\]:*?/\\]+", "_", spec.name.strip())[:31] or f"Sheet{idx + 1}"
        ws.append(spec.headers)
        for col_i in range(1, len(spec.headers) + 1):
            cell = ws.cell(row=1, column=col_i)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for row in spec.rows:
            ws.append(list(row))
            total_rows += 1
        for r in ws.iter_rows(min_row=2):
            for cell in r:
                cell.font = body_font
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(width + 4, 12), 45)
        ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    name = _safe_filename(filename or title, ".xlsx", "workbook")
    return await _deliver_bytes(
        ctx,
        name,
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        f"{len(sheets)} 个工作表，共 {total_rows} 行数据",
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
        chrome_bin = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        import os
        launch_kwargs: dict[str, Any] = {}
        if os.path.exists(chrome_bin):
            launch_kwargs["executable_path"] = chrome_bin
        browser = await pw.chromium.launch(**launch_kwargs)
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
