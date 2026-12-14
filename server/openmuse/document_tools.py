"""Native workspace document tools, shared by every planner provider."""
import asyncio
import csv
import json
from io import BytesIO, StringIO
from pathlib import PurePosixPath
from typing import Annotated

from pydantic import Field
from work_agent_sdk import ToolError, tool


MAX_DOCUMENT_BYTES = 20 * 1024 * 1024


def document_text(data: bytes, path: str, page_start: int = 1, page_end: int | None = None) -> str:
    """Extract document content, keeping source locations and partial-read limits."""
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("PDF is password protected; provide an unlocked copy.")
        total = len(reader.pages)
        end = min(page_end if page_end is not None else page_start + 19, total)
        if page_start < 1 or page_start > end:
            raise ValueError(f"Invalid PDF page range; document has {total} pages.")
        parts = [f"[PDF text layer: pages {page_start}-{end} of {total}]"]
        readable = False
        for index in range(page_start - 1, end):
            text = (reader.pages[index].extract_text(extraction_mode="layout", layout_mode_space_vertically=False) or "").strip()
            if text:
                readable = True
            parts.append(f"[Page {index + 1}]\n" + (text or "[No text extracted: image-only or blank page; inspect or use OCR.]"))
        if not readable:
            raise ValueError("No PDF text layer found in the selected pages. They may be scanned or blank; OCR or visual inspection is required. No content was read.")
        if end < total:
            parts.append(f"[Partial document: call read_document with page_start={end + 1} to continue.]")
        return "\n\n".join(parts)

    if page_start != 1 or page_end is not None:
        raise ValueError("Page ranges apply only to PDF files.")
    if suffix == ".docx":
        from docx import Document
        from docx.table import Table

        document = Document(BytesIO(data))
        parts = ["[DOCX body paragraphs and tables; not a rendered layout.]"]
        has_content = False
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                rows = [" | ".join(cell.text.replace("\n", " / ") for cell in row.cells) for row in block.rows]
                text = "[Table]\n" + "\n".join(rows)
            else:
                text = block.text
            if text.strip():
                has_content = True
                parts.append(text)
        if not has_content:
            raise ValueError("No DOCX body text or tables found; image text requires OCR.")
        if document.inline_shapes:
            parts.append("[This DOCX includes inline images; image text was not extracted.]")
        extra_parts = {part.partname for part in document.part.package.parts}
        if any(str(name) in ("/word/footnotes.xml", "/word/endnotes.xml") for name in extra_parts):
            parts.append("[Footnotes/endnotes exist and were not extracted by this body-text reader.]")
        if document.element.xpath(".//w:ins | .//w:del"):
            parts.append("[Tracked changes exist; this extraction is not a complete revision review.]")
        return "\n\n".join(parts)
    if suffix == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            lines = []
            for sheet in wb:
                lines.append(f"[Worksheet: {sheet.title}]")
                for i, row in enumerate(sheet.iter_rows(values_only=True), 1):
                    if any(value is not None for value in row):
                        lines.append(f"{i}\t" + json.dumps(row, ensure_ascii=False, default=str))
            return "\n".join(lines)
        finally:
            wb.close()
    if suffix == ".pptx":
        from pptx import Presentation
        lines = []
        for index, slide in enumerate(Presentation(BytesIO(data)).slides, 1):
            lines.append(f"[Slide {index}]")
            for shape in slide.shapes:
                if shape.has_text_frame:
                    lines.append(shape.text)
                if shape.has_table:
                    lines.extend(" | ".join(c.text for c in row.cells) for row in shape.table.rows)
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame
                if notes and notes.text:
                    lines.append("[Notes] " + notes.text)
        return "\n".join(lines)
    if suffix in {".doc", ".ppt", ".xls", ".odt", ".rtf"}:
        raise ValueError(f"{suffix} is not supported by read_document; provide PDF, DOCX or UTF-8 text.")
    return data.decode("utf-8")


@tool(description="Read workspace text, JSON, PDF, DOCX, XLSX sheets/formulas or PPTX slides/notes. For large tool results use the saved .tool-outputs path and json_pointer, search or offset without calling the external service again. PDF defaults to 20 pages.", requires=["workspace"], annotations={"read_only": True})
async def read_document(
    ctx,
    path: Annotated[str, Field(description="Relative workspace path")],
    page_start: Annotated[int, Field(ge=1, description="First PDF page (1-based)")] = 1,
    page_end: Annotated[int | None, Field(ge=1, description="Last PDF page; default reads up to 20 pages")] = None,
    json_pointer: Annotated[str, Field(description="Select an object field or list element by JSON Pointer, e.g. /data/items/0")] = "",
    search: Annotated[str, Field(description="Find literal text and show context from its first match at or after offset")] = "",
    offset: Annotated[int, Field(ge=0, description="Character position, starting at zero")] = 0,
    limit: Annotated[int, Field(ge=1, le=10000)] = 9000,
) -> str:
    data = await ctx.workspace.files.read_file(path, MAX_DOCUMENT_BYTES)
    text = await asyncio.to_thread(document_text, data, path, page_start, page_end)
    if json_pointer:
        if not json_pointer.startswith("/"):
            raise ToolError("A JSON pointer must start with /.", code="invalid_arguments")
        try:
            value = json.loads(text)
            for token in json_pointer[1:].split("/"):
                key = token.replace("~1", "/").replace("~0", "~")
                value = value[int(key)] if isinstance(value, list) and key.isdigit() else value[key]
            text = json.dumps(value, ensure_ascii=False, indent=2)
        except (ValueError, TypeError, KeyError, IndexError):
            raise ToolError("Invalid JSON or missing pointer. Inspect the parent object first.", code="not_found") from None
    if search:
        pos = text.find(search, offset)
        if pos < 0:
            return f"No match at or after character {offset}."
        offset = max(offset, pos - min(250, limit // 4))
    if not offset and not search and not json_pointer:
        return text
    if not offset and len(text) <= limit:
        return text
    end = min(len(text), offset + limit)
    return f"[characters {offset}:{end} of {len(text)}]\n{text[offset:end]}"


@tool(description="Save a UTF-8 text or Markdown file, verify it, and deliver it to the original conversation. Use save_csv to create a table. Set share=false only for intermediate files. Do not share an already delivered file again.", requires=["workspace"])
async def save_document(
    ctx,
    path: Annotated[str, Field(description="Relative workspace path")],
    content: str,
    share: Annotated[bool, Field(description="Attach the verified file to the original conversation and save it in the library")] = True,
    revision_of: Annotated[str, Field(description="For changes to an earlier deliverable, provide its original artifact ID, even if renamed")] = "",
) -> str:
    if PurePosixPath(path).suffix.lower() == ".csv":
        try:
            rows = list(csv.reader(StringIO(content, newline=""), strict=True))
        except csv.Error as error:
            raise ToolError("Invalid CSV. Use save_csv with structured cells.", code="invalid_csv") from error
        if not rows or not rows[0] or any(len(row) != len(rows[0]) for row in rows):
            raise ToolError("CSV rows have different widths. Use save_csv with structured cells.", code="invalid_csv")
    await ctx.workspace.files.write(path, content.encode("utf-8"))
    saved = await ctx.workspace.files.read_file(path, 1024 * 1024)
    if saved.decode("utf-8") != content:
        raise RuntimeError("Saved document did not match the intended content")
    if share:
        from openmuse.agent import share_file

        return await share_file.function(ctx, path, revision_of=revision_of)
    return f"Saved and read back {len(saved)} bytes: {path}"


@tool(description="Create a UTF-8 CSV from a header and rows of cells. It handles quoting and delivers the verified file to the original conversation by default.", requires=["workspace"])
async def save_csv(
    ctx,
    path: Annotated[str, Field(description="Relative workspace path ending in .csv")],
    header: Annotated[list[str], Field(min_length=1)],
    rows: list[list[str]],
    share: bool = True,
    revision_of: Annotated[str, Field(description="For changes to an earlier deliverable, provide its original artifact ID, even if renamed")] = "",
) -> str:
    if PurePosixPath(path).suffix.lower() != ".csv" or any(len(row) != len(header) for row in rows):
        raise ToolError("Use a .csv path and give every row the same number of cells as the header.", code="invalid_csv")
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    return await save_document.function(ctx, path, buffer.getvalue(), share=share, revision_of=revision_of)


@tool(description="Build a standalone interactive HTML file from a complete public CSV or workspace CSV. Supply original offline HTML/CSS/JS with the literal token __DATA__ once, e.g. const rows=__DATA__; rows are objects keyed by CSV headers with string values. Never transcribe records. Cite the source. No external dependencies. Automatically delivers the file.", requires=["workspace"])
async def publish_data_app(
    ctx,
    source: Annotated[str, Field(description="Public HTTPS CSV URL or relative workspace CSV path")],
    path: Annotated[str, Field(description="Output filename ending in .html")],
    html: Annotated[str, Field(description="Complete responsive standalone HTML including __DATA__ once in script. Render data as text, handle missing values.")],
    revision_of: str = "",
) -> str:
    import json
    if not path.lower().endswith(".html") or html.count("__DATA__") != 1:
        raise ToolError("Use an .html filename and exactly one __DATA__ placeholder.", code="invalid_template")
    final, fields, rows = await _csv_source(ctx, source)
    data = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    page = html.replace("__DATA__", data)
    if len(page.encode()) > 1024 * 1024:
        raise ToolError("Expanded page exceeds 1 MiB.", code="output_size")
    from openmuse.app_preview import review_page
    preview = await asyncio.wait_for(review_page(page), timeout=25)
    result = await save_document.function(ctx, path, page, revision_of=revision_of)
    return json.dumps(dict(delivery=result, preview=preview, source=final, rows=len(rows), columns=fields), ensure_ascii=False)


async def _csv_source(ctx, source):
    from openmuse.web_search_tools import _read_public

    if source.startswith("https://"):
        final, raw, charset = await asyncio.to_thread(_read_public, source)
    else:
        final, charset = source, "utf-8"
        raw = await ctx.workspace.files.read_file(source, 512 * 1024 + 1)
    if len(raw) > 512 * 1024:
        raise ToolError("CSV exceeds 512 KiB. Select a smaller source.", code="source_size")
    reader = csv.DictReader(StringIO(raw.decode(charset).lstrip("\ufeff"), newline=""), strict=True)
    fields = reader.fieldnames or []
    rows = list(reader)
    if (not rows or len(fields) < 2 or len(set(fields)) != len(fields)
            or any(None in row or None in row.values() for row in rows)):
        raise ToolError("Expected CSV with unique headers and consistent row widths.", code="invalid_csv")
    return final, fields, rows


@tool(description="Inspect a complete public HTTPS CSV or workspace CSV for offline analysis. Returns real row count, headers, samples and missing counts. Use the same source URL directly with publish_data_app, without copying rows.", requires=["workspace"])
async def inspect_csv(ctx, source: str) -> str:
    import json

    final, fields, rows = await _csv_source(ctx, source)
    missing = {k: sum(row[k].strip().lower() in ("", "na", "n/a", "null", "nan")
                      for row in rows) for k in fields}
    return json.dumps(dict(source=final, rows=len(rows), columns=fields, missing=missing,
                           sample=rows[:3]), ensure_ascii=False)


@tool(description="Inspect or precisely edit a saved offline HTML work without copying its large data. First call with artifact_id and no edits to inspect source. Then supply unique exact before/after text pairs. Edits create a private preview only. Review it, then call this tool with artifact_id and publish_draft set to its draft hash (omit edits) exactly once to deliver.", requires=["workspace"])
async def edit_saved_page(ctx, artifact_id: str, edits: list[dict[str, str]] | None = None,
                          find: str = "", publish_draft: str = "") -> str:
    import hashlib
    from work_agent_sdk.core.messages import ToolResultMessage
    import json
    from openmuse.agent import user_of
    from openmuse.app_preview import review_page
    from openmuse.files import upload_path
    from openmuse.state import app_state

    user = await user_of(ctx)
    row = app_state().db.artifact_for_chat(user.id, ctx.root_id, artifact_id) if user else None
    if not row or row["mime"] != "text/html" or not user.settings.get("workspace", True):
        raise ToolError("HTML source unavailable.", code="not_found")
    if row["size"] > 1024 * 1024:
        raise ToolError("Page exceeds 1 MiB.", code="output_size")
    filename = PurePosixPath(row["name"]).name
    directory = f"revisions/{artifact_id}/{ctx.turn_id}"
    for result in reversed(await ctx.session.history()):
        if (not isinstance(result, ToolResultMessage) or result.turn_id != ctx.turn_id
                or result.tool_name != "edit_saved_page" or result.error):
            continue
        earlier = json.loads(result.text) if result.text.startswith("{") else {}
        if earlier.get("parent") != artifact_id:
            continue
        if earlier.get("delivery"):
            return result.text
        if publish_draft and earlier.get("draft") == publish_draft:
            path = f"{directory}/{publish_draft}/{filename}"
            raw = await ctx.workspace.files.read_file(path, 1024 * 1024)
            if hashlib.sha256(raw).hexdigest() != publish_draft:
                raise ToolError("Preview changed. Create a new preview.", code="changed_preview")
            delivery = await save_document.function(ctx, path, raw.decode(), revision_of=artifact_id)
            return json.dumps(dict(delivery=delivery, parent=artifact_id), ensure_ascii=False)
    if publish_draft:
        raise ToolError("Use a preview hash from this turn for this exact source.", code="missing_preview")
    page = await asyncio.to_thread(upload_path(user.id, artifact_id).read_text, encoding="utf-8")
    if not edits:
        if find:
            pos = page.find(find)
            if pos < 0:
                return "No exact match in source."
            fragment = page[max(0, pos-400):pos+1800]
        else:
            fragment = "\n".join(line if len(line) < 4000 else line[:200] + "…[omitted]…" + line[-120:]
                                 for line in page.splitlines())
        return json.dumps(dict(revision=row["revision"], source_for_reference_only=fragment[:20000],
                               edit_format=[{"before":"unique existing text","after":"replacement"}]), ensure_ascii=False)
    for edit in edits:
        before = edit.get("before")
        if not before or page.count(before) != 1 or "after" not in edit:
            raise ToolError("Use exact unique before/after pairs. Inspect with find first.", code="ambiguous_edit")
        page = page.replace(before, edit["after"], 1)
    if len(page.encode()) > 1024 * 1024:
        raise ToolError("Page exceeds 1 MiB.", code="output_size")
    views = await asyncio.wait_for(review_page(page), timeout=25)
    draft = hashlib.sha256(page.encode()).hexdigest()
    await ctx.workspace.files.write(f"{directory}/{draft}/{filename}", page.encode())
    return json.dumps(dict(draft=draft, parent=artifact_id, preview=views,
                           next_step="Not delivered. Review then call edit_saved_page with this artifact_id and publish_draft=draft hash."), ensure_ascii=False)
