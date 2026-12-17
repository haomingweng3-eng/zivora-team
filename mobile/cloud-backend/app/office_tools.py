"""Office operations on paths resolved by CloudToolExecutor."""
import csv
from datetime import date
from itertools import islice
from pathlib import Path
import re
from threading import Lock

from PIL import Image, ImageDraw, ImageFont

_pdf_lock = Lock()


def pdf_process(paths, mode, pages, folder):
    from pypdf import PdfReader, PdfWriter

    if not paths or any(p.suffix.lower() != ".pdf" for p in paths):
        raise ValueError("请提供 PDF 文件")
    if mode != "merge" and len(paths) != 1:
        raise ValueError("拆分或转图每次处理一个 PDF")
    if mode == "merge" and (len(paths) < 2 or pages):
        raise ValueError("合并需按顺序提供至少两个 PDF，不能指定页码")
    readers = [PdfReader(str(p)) for p in paths]
    if any(r.is_encrypted for r in readers):
        raise ValueError("请先在本机解密 PDF")
    count = len(readers[0].pages)
    selected = pages or list(range(1, count + 1))
    if not selected or any(type(i) is not int or not 1 <= i <= count for i in selected):
        raise ValueError(f"页码应在 1 到 {count} 之间")
    if mode == "reorder":
        output = folder / "重排文档.pdf"
        writer = PdfWriter()
        for i in selected:
            writer.add_page(readers[0].pages[i-1])
        writer.write(str(output))
        return [output]
    if mode == "merge":
        output = folder / "合并文档.pdf"
        writer = PdfWriter()
        for reader in readers:
            writer.append(reader)
        writer.write(str(output))
        return [output]
    if mode not in ("split", "images") or len(selected) > 60:
        raise ValueError("请选择拆分或转图片，每次最多 60 页")
    results = []
    if mode == "split":
        for i in dict.fromkeys(selected):
            output = folder / f"第{i:03d}页.pdf"
            writer = PdfWriter()
            writer.add_page(readers[0].pages[i-1])
            writer.write(str(output))
            results.append(output)
    else:
        import pypdfium2 as pdfium
        with _pdf_lock, pdfium.PdfDocument(str(paths[0])) as document:
            for i in dict.fromkeys(selected):
                output = folder / f"第{i:03d}页.png"
                page = document[i-1]
                try:
                    scale = min(2.5, 3600 / max(page.get_size()))
                    bitmap = page.render(scale=scale)
                    try:
                        bitmap.to_pil().save(output, dpi=(72*scale,)*2)
                    finally:
                        bitmap.close()
                finally:
                    page.close()
                results.append(output)
    return results


def _formula_issue(formula, names):
    from openpyxl.formula.tokenizer import Tokenizer, TokenizerError
    try:
        tokens = Tokenizer(formula).items
    except (TokenizerError, IndexError):
        return "公式语法异常"
    stack = []
    for i,token in enumerate(tokens):
        if (token.subtype == "NUMBER" and i and tokens[i-1].value == "/" and float(token.value)==0
                and not any(name in formula.upper() for name in ("IFERROR(", "IF("))):
            return "公式存在除零 #DIV/0!"
        if token.subtype == "OPEN":
            stack.append(token.type)
        elif token.subtype == "CLOSE":
            if not stack or stack.pop() != token.type:
                return "括号不匹配"
        elif token.subtype == "ERROR":
            return "公式包含错误值 " + token.value
        elif token.subtype == "RANGE" and "!" in token.value:
            sheet = token.value.rsplit("!", 1)[0].strip("'").replace("''", "'")
            if "[" in sheet:
                return "外部工作簿引用，需人工核对"
            if any(part.casefold() not in names for part in sheet.split(":")):
                return "引用不存在的工作表"
    if stack or not tokens or tokens[-1].type == "OPERATOR-INFIX":
        return "公式不完整"
    return ""


def validate_excel(path):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        raise ValueError("请提供 xlsx 或 xlsm 工作簿")
    book = load_workbook(path, read_only=True, data_only=False)
    sheets, issues = [], []
    total = 0

    def flag(cell, message):
        nonlocal total
        total += 1
        if len(issues) < 100:
            issues.append({"sheet": ws.title, "cell": cell, "message": message})

    try:
        names = {name.casefold() for name in book.sheetnames}
        for ws in book.worksheets:
            if (ws.max_row or 0) * (ws.max_column or 0) > 2_000_000:
                raise ValueError("工作表过大，请拆分后再检查")
            headers, formulas, width, height, first = set(), 0, 0, 0, None
            for number, row in enumerate(ws.iter_rows(), 1):
                used = [i for i,c in enumerate(row,1) if c.value is not None]
                if not used:
                    continue
                height = number
                if first is None:
                    width, first = used[-1], number
                    for i, cell in enumerate(row[:width], 1):
                        label = str(cell.value if cell.value is not None else "").strip().casefold()
                        if not label or label in headers:
                            flag(get_column_letter(i)+str(number), "重复表头" if label else "表头为空")
                        headers.add(label)
                elif used[-1] != width:
                    flag(str(number), f"末列与表头不一致（{used[-1]} / {width}）")
                for cell in row:
                    if cell.data_type == "e":
                        flag(cell.coordinate, "单元格错误 " + str(cell.value))
                    elif cell.data_type == "f":
                        formulas += 1
                        value = getattr(cell.value, "text", cell.value)
                        reason = _formula_issue(str(value), names)
                        if reason:
                            flag(cell.coordinate, reason)
            if first is None:
                flag("A1", "空工作表")
            sheets.append({"sheet": ws.title, "rows": height, "columns": width, "formulas": formulas})
    finally:
        book.close()
    return {"ok": True, "valid": not total, "sheets": sheets, "issues": issues, "issue_count": total,
            "scope": "首个非空行视作表头。静态检查公式和表结构，不计算公式值，最多展示 100 条问题。"}


def _read_rows(path: Path, sheet):
    if path.suffix.lower() in (".csv", ".tsv"):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return list(islice(csv.reader(stream, delimiter="\t" if path.suffix.lower()==".tsv" else ","), 102))
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        raise ValueError("仅支持 xlsx、xlsm、UTF-8 CSV 或 TSV")
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True)
    try:
        ws = book[sheet] if sheet else book.active
        return [list(row) for row in islice(ws.values, 102)]
    finally:
        book.close()


_EMOJI_FALLBACK = {
    "✅": "✓", "☑️": "✓", "✔️": "✓", "✔": "✓",
    "❌": "×", "✖️": "×", "✖": "×", "❎": "×",
    "⚠️": "[注意]", "⚠": "[注意]",
    "⭐": "★", "🌟": "★", "🔥": "[热门]",
    "💰": "¥", "💵": "¥", "✈️": "[航班]", "✈": "[航班]",
    "🚄": "[高铁]", "🚅": "[高铁]", "🚆": "[高铁]",
    "👍": "[推荐]", "👎": "[不推荐]", "📌": "·", "👉": "→",
    "–": "-", "—": "-", "−": "-",
}


def _sanitize_table_text(text: str) -> str:
    s = str(text)
    for src, dst in _EMOJI_FALLBACK.items():
        if src in s:
            s = s.replace(src, dst)
    # Strip zero-width joiners, variation selectors, and astral-plane emoji glyphs unsupported by CJK TTF fonts
    cleaned = "".join(
        ch for ch in s
        if ord(ch) <= 0xFFFF and ch not in ("\ufe0f", "\ufe0e", "\u200d", "\u200b")
    )
    return cleaned.strip()


def _font_path(chars):
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font
    preferred = ["Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", "SimHei", "SimSun"]
    available = sorted(font_manager.fontManager.ttflist, key=lambda f: (
        preferred.index(f.name) if f.name in preferred else len(preferred), f.weight != 400, f.style != "normal"))
    best_face = None
    best_missing = None
    for candidate in available:
        try:
            face = FT2Font(candidate.fname)
            missing = [c for c in chars if not c.isspace() and not face.get_char_index(ord(c))]
            if not missing:
                return candidate.fname, set()
            if candidate.name in preferred and (best_missing is None or len(missing) < len(best_missing)):
                best_face = candidate.fname
                best_missing = set(missing)
        except (RuntimeError, OSError):
            continue
    if best_face is not None and best_missing is not None and len(best_missing) <= 12:
        return best_face, best_missing
    raise ValueError("没有覆盖全部字符的字体，请安装微软雅黑或 Noto Sans CJK，并检查特殊符号")


def _wrap(value, font, cap):
    lines = []
    for paragraph in value.split("\n"):
        line = ""
        for ch in paragraph:
            if line and font.getlength(line+ch) > cap:
                lines.append(line)
                line = ""
            line += ch
        lines.append(line)
    return lines


def table_png(output, rows, title="数据表", *, path=None, sheet=None):
    if path:
        rows = _read_rows(path, sheet)
    if not rows or not all(isinstance(r, (list,tuple)) for r in rows):
        raise ValueError("请提供含表头的二维表格")
    cols = len(rows[0])
    if not 1 <= cols <= 16 or len(rows) > 101 or any(len(row)!=cols for row in rows):
        raise ValueError("各行列数须一致，最多 16 列、100 行数据和一行表头")
    def fmt(value):
        if value is None:
            return ""
        if isinstance(value, date):
            return value.strftime("%Y-%m-%d")
        return _sanitize_table_text(str(value).strip().replace("\r", "").replace("\t", " "))
    title = _sanitize_table_text(title or "数据表") or "数据表"
    cells = [[fmt(c) for c in row] for row in rows]
    if len(title)>100 or any(len(c)>400 for row in cells for c in row):
        raise ValueError("标题或单元格过长，请先精简后出图")
    footer = f"{len(rows)-1} 行数据   /   {cols} 列"
    face, missing_glyphs = _font_path(set(title + footer + "".join(c for row in cells for c in row)))
    if missing_glyphs:
        def drop_missing(s: str) -> str:
            return "".join("" if ch in missing_glyphs else ch for ch in s)
        title = drop_missing(title) or "数据表"
        cells = [[drop_missing(c) for c in row] for row in cells]
    font, heading, small = [ImageFont.truetype(face, n) for n in (32, 48, 24)]
    pad, margin = 28, 54
    widths = [min(740, max(150, int(max(font.getlength(c) for c in col)) + 2*pad+4)) for col in zip(*cells)]
    extra = max(0, 1280-sum(widths))
    widths = [w+extra//cols for w in widths]
    width = sum(widths)+2*margin
    title_lines = _wrap(title, heading, sum(widths)-10)
    top = 84 + 68*len(title_lines)
    wrapped = [[_wrap(c, font, widths[i]-2*pad) for i,c in enumerate(row)] for row in cells]
    heights = [40 + 48*max(map(len,row)) for row in wrapped]
    height = top+sum(heights)+100
    if width*height > 32_000_000:
        raise ValueError("图片过大，请分段出图")
    img = Image.new("RGB", (width,height), "#f2f6fa")
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((margin,34,margin+84,43),radius=4,fill="#087e85")
    for i,line in enumerate(title_lines):
        draw.text((margin,64+i*68),line,font=heading,fill="#112f46",anchor="lt",stroke_width=1)
    align = [all(not v or re.fullmatch(r"[-+¥￥$.,% 0-9]+",v) for v in col)
             for col in zip(*cells[1:])] if len(cells)>1 else [False]*cols
    y = top
    for i,row in enumerate(wrapped):
        bg = "#173b52" if not i else ("white" if i%2 else "#e6eff4")
        draw.rectangle((margin,y,width-margin,y+heights[i]),fill=bg)
        x = margin
        for j,lines in enumerate(row):
            pos = x+widths[j]-pad if align[j] else x+pad
            ink = "white" if not i else ("#006967" if align[j] else "#142e42")
            for k,line in enumerate(lines):
                draw.text((pos,y+heights[i]//2+(k-(len(lines)-1)/2)*48),line, font=font,
                          anchor="rm" if align[j] else "lm",fill=ink)
            x += widths[j]
        y += heights[i]
    draw.text((width-margin, y+43),footer,anchor="rm",font=small,fill="#516979")
    img.save(output,dpi=(200,200))
    return {"width":width, "height":height, "column_widths":widths, "font":font.getname()[0]}
